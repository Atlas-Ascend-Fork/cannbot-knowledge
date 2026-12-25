---
title: 多 vendor 同名 TilingFunc 符号互抢致 561002，TilingFunc 加 static 自愈
summary: 共享 CANN 安装下多个 vendor 的 liboptiling.so 都导出 optiling::TilingFunc 时，后加载算子的注册被动态链接解析到先加载库的定义，tiling 调进别的算子源码，对外报 OPTILING_FAILURE 或 561002。plog 里出现别的算子工程的 tiling 源文件路径是指纹；治本修复是 TilingFunc 加 static 改内部链接，改 load_priority 会被并发安装重写。
use_when:
  - "aclnn 用例全部报 561002 Failed to execute tiling function，单独跑一个用例却能 PASS"
  - "plog 报错行落在另一个算子工程的 *_tiling_arch35.cpp，被编译执行的却是当前算子"
  - "全量 dyn_precision=INVALID_TILING 批量失败，config.ini 的 load_priority 里别的 vendor 在前"
platforms: [950]
exec_model: []
scope: [host, toolchain]
tags: [domain/build, domain/tiling-data, symptom/device-error, symptom/nondeterministic, mechanism/vendor-shadowing, mechanism/namespace-lookup, technique/probe, api/IMPL_OP_OPTILING, tool/plog, error/561002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/561002_multi_vendor_tilingfunc_symbol_collision.md
---

# 多 vendor 同名 TilingFunc 符号互抢致 561002，TilingFunc 加 static 自愈

## 适用条件

- 同一 CANN 安装（`$ASCEND_OPP_PATH/vendors/`）下共存多个自定义算子 vendor 的共享开发机；算子 op_host tiling 经 `npu_op_library(cust_optiling TILING)` 编入 liboptiling.so，注册用 `IMPL_OP_OPTILING(<OpType>)` 加 `Tiling(TilingFunc)`。单 vendor 独占安装不会触发。
- 在 950（Ascend950PR_9579）加 CANN 9.2.0 上复现并修复闭环（AdamW 与 Softmax 两个 vendor 互抢）。tiling 代码自身返回 GRAPH_FAILED 的真实缺陷、para_check 的参数类型报错是另类问题，不在本卡范围。
- 软链接、静态合入等其他链接形态未验证。

## 要点

**判别指纹：报错的源文件是别人的。** plog 里 tiling 失败的报错行落在另一个算子工程的 tiling 源文件，比如给 AdamW 做 tiling 时执行的是 Softmax 工程的 TilingFunc，报出按错语义解析的垃圾值（`dim=4568451461268312687 out of range`），随后一行 `Op BenchHarnessApplyAdamW tiling failed`。伴随形态：全量失败而单例通过、近期提交只改了 kernel 侧、连全默认属性的用例也失败。用符号表确诊：

```bash
nm -D $ASCEND_OPP_PATH/vendors/<VendorA>/op_impl/ai_core/tbe/op_tiling/liboptiling.so | grep TilingFunc
nm -D $ASCEND_OPP_PATH/vendors/<VendorB>/op_impl/ai_core/tbe/op_tiling/liboptiling.so | grep TilingFunc
cat $ASCEND_OPP_PATH/vendors/config.ini
```

两个 .so 输出同一个 mangled 符号 `_ZN8optiling10TilingFuncEPN4gert13TilingContextE`（T，全局导出），且 load_priority 里对方在前，即确诊。

**机制。** 每个算子的 arch35 tiling 胶水按模板写 `namespace optiling` 的 `TilingFunc`，外部链接、符号名相同；`IMPL_OP_OPTILING(<Op>)` 展开为静态初始化对象，构造时把 TilingFunc 的函数指针写进注册表。进程按 config.ini 的 load_priority 依次 dlopen 各 vendor 的 liboptiling.so，后加载 .so 里对该符号的引用被动态链接解析到先加载的定义，被测算子于是注册了别人的 tiling 函数。

**治本修复：TilingFunc 加 static。** 声明与定义都加，改为内部链接：

```cpp
// op_host/arch35/<op>_tiling_arch35.h 与 .cpp 同步修改
static ge::graphStatus TilingFunc(gert::TilingContext* context);
```

框架经注册的函数指针回调 tiling，不做 dlsym 按名查找，内部链接不影响注册与调用。重编安装后验证符号：`nm -D <自家 liboptiling.so> | grep -c TilingFunc` 必须为 0，同时 `OpImplRegisterV2` 相关注册符号仍在。不需要修改冲突方，static 自愈不依赖加载顺序，实测 config.ini 仍是对方在前时全量恢复基线。改名（如 `<OpType>TilingFunc`）同样消除冲突，但要同时改声明、定义、注册点三处，static 侵入最小。

**临时手段仅限无法改源码时。** 把自家 vendor 挪到 load_priority 第一位可临时恢复，但 vendor 安装脚本会把正在安装的 vendor 前插回 load_priority，实测两次被并发的对方任务改回。操作要点：改前备份，改后 `cat` 确认内容真的变了（编辑器报成功但内容没变时直接用重定向重写），每次运行前复查，测完恢复并删除备份。

**误诊方向先排除。** 见到 INVALID_TILING 或 561002 就重装 CANN、重编自家 tiling、checkout 旧版 kernel 二分，都改变不了符号解析结果；清动态编译缓存也只是伴随操作。先查 plog 里有没有别人的工程路径。

## 验证与边界

- 修复前（950，CANN 9.2.0）：全量 32 例 2 PASS、30 FAIL（INVALID_TILING），aclnn 用例全部 561002；workaround 生效期间一度恢复 19 PASS（其余为真实精度失败）。修复后自家符号计数归零，全量恢复 29 PASS、3 FAIL，TilingUT 37/37，aclnn ST 41/41。
- static 只保证自家符号不被抢注也不去抢人；冲突是对称的，对方被更早加载的第三方抢注时仍会挂。`optiling::TilingParse`、infershape 同名函数的同类冲突推断同理可用内部链接消除（推断，未逐一验证）。
- LD_PRELOAD 自家 liboptiling.so 强改符号解析无效：tiling 经 Python op_tiling.py 路径调用，preload 不覆盖该路径（实测）。
- 后续 CANN 版本若把 tiling 注册改为按名 dlsym，static 方案需重新评估（本版本注册走函数指针）。
- 改写 load_priority 的确切进程未定位，任何并发 vendor 安装都可能重写该文件，手工改它不能作为持久修复。

## 来源与关联

- 来源：561002_multi_vendor_tilingfunc_symbol_collision.md（`ops/ascendc/runbooks/compilation/`），支持判别指纹、机制链、static 修复与 load_priority 失效证据。
- 多 vendor 共存的其他冲突形态见 [多 vendor 库冲突](../../environment/build-and-package/multi-vendor-library-conflicts.md)。
- 全量失败而单例通过的其他成因见 [单跑通过、批跑失败](err-161002-batch-run-failure.md)。
