---
title: 多 vendor 共存时先判加载源：同 hash kernel、同名 libcust_opapi、LD 路径选错
summary: 多个自定义算子 vendor 共存时，同名 kernel 二进制与同 SONAME 的 libcust_opapi.so 可以并存且不报冲突，进程实际加载哪份由加载顺序决定。先用体积普查、LD_DEBUG 与改名实验回答"加载了哪份"，再决定清理；冲突存在不等于它是当前故障根因。
use_when:
  - kernel 行为与源码不符，怀疑执行了别的 vendor 里的旧版或存根二进制
  - "编译链接成功，运行却报 symbol lookup error: undefined symbol: aclnnXxxGetWorkspaceSize"
  - LD_DEBUG 输出里 libcust_opapi.so 的 trying file= 落在别人的 vendor 路径
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/package-install, domain/build, symptom/link-error, symptom/env-error, mechanism/vendor-shadowing, mechanism/stale-artifact, technique/probe, technique/pin-path, api/LD_LIBRARY_PATH, api/LD_DEBUG, tool/ld]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/dual_vendor_same_hash_kernel_conflict.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ld_debug_libcust_opapi_same_soname_multi_vendor.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/multi_vendor_ld_path_wrong_lib.md
---

# 多 vendor 共存时先判加载源：同 hash kernel、同名 libcust_opapi、LD 路径选错

## 适用条件

- 一台 CANN 安装树下共存多个自定义算子 vendor（实测环境有 6 到 13 个以上），排查对象是 kernel 行为与源码不符或 `libcust_opapi.so` 加载源不明。单 vendor 环境无此歧义。
- 三个结论都在 Ascend950PR 上实测：同 hash kernel 冲突与改名实验用 CANN 9.1.0，同名库加载判定用 CANN 9.2.0，LD 路径选错用 CANN 9.1.0。其他 CANN 版本的目录结构与 config.ini 机制未验证。
- 不覆盖一次进程同时调用多个自定义算子、需同时加载多份 vendor lib 的场景（未验证）。

## 要点

**同名 kernel 跨 vendor 并存且无告警。** 每个注册了该算子的 vendor 在 `op_impl/ai_core/tbe/kernel/ascend950/<op>_apt/` 下可以各有一套同名同哈希文件名的 `.o`，内容却完全不同；测试工具和 aclnn 每次运行加载全部 vendor 的 op info，实际执行哪份由 vendor 加载顺序决定，全程不报冲突。判别四步：

```bash
# 1) 体积与时间戳普查：KB 级 .o 是构建/安装留下的占位存根，真实 kernel 通常数十至数百 KB
ls -la --time-style=+%Y-%m-%d_%H:%M $V0/op_impl/ai_core/tbe/kernel/ascend950/<op>_apt/*.o | head -3
# 2) 哈希集合比对：确认是"同 hash 双份"而非"各装各的"
comm -3 <(ls $V0/.../<op>_apt | grep '\.o$' | sort) <(ls $V1/.../<op>_apt | grep '\.o$' | sort) && echo "IDENTICAL HASH SETS"
# 3) 哪些 vendor 注册了该算子
find $ASCEND_OPP_PATH/vendors -name 'aic-ascend950-ops-info.json' | while read f; do grep -q <OpType> "$f" && echo "HAS OP: $f"; done
# 4) 改名实验定位实际加载来源（可逆，务必恢复）
mv "$V0" "${V0}_disabled_test"   # 重跑最小用例，看日志 Kernel Name 的哈希指认哪份；随后 mv 回原位
```

实测案例：两个 vendor 各 10 个同名 `.o`，一侧 6208 字节存根、另一侧 358088 到 386352 字节真实产物，`comm -3` 证明哈希集合完全一致；改名禁用存根 vendor 后日志加载的是真实 kernel，故障依旧，说明冲突真实存在但不是该故障的根因。

**同名 libcust_opapi.so 由 LD_LIBRARY_PATH 顺序裁决。** 所有 vendor 的 `op_api/lib/libcust_opapi.so` 同名同 SONAME，各自只导出本算子的 aclnn 符号，没有版本化名字可区分。判定加载源用 `LD_DEBUG=libs`，`trying file=` 逐行列出搜索顺序，第一个命中的路径就是实际加载的库：

```bash
LD_DEBUG=libs ./test_aclnn 2>&1 | grep -A2 "find library=libcust_opapi.so"
export LD_LIBRARY_PATH=$ASCEND_HOME_PATH/opp/vendors/<本算子vendor>/op_api/lib:$LD_LIBRARY_PATH  # 前置而非追加
```

除链接期解析外，`libnnopbase.so` 运行期还会读 `opp/vendors/config.ini` 的 `load_priority`，对每个 vendor 拼 `<vendor>/op_api/lib/libcust_opapi.so` 逐个 dlopen；SONAME 相同时先加载者占据进程内的库名身份。这一运行期行为的完整规则（顺序、失败处理）仅经 strings 佐证，未逐项实验。

**运行期符号缺失多由选错目录引起。** 编译期 CMake 按头文件名精确命中本算子 vendor，运行期脚本却用 `find ... -path "*/op_api/lib" | head -1` 通配注入 `LD_LIBRARY_PATH`，字母序靠前的别的 vendor（如 custom_ops）抢到第一位，叠加 `CMAKE_SKIP_RPATH=TRUE` 后运行期完全不看链接期选择，报 `symbol lookup error: undefined symbol: aclnnXxxGetWorkspaceSize`。修法是直接写死本算子 vendor 路径，find 只作存在性兜底；脚本里出现对 op_api/lib 的通配 find 在多 vendor 环境必错。

**冲突查到之后必须归因。** 禁用可疑 vendor 重跑最小用例，行为不变就把排查方向从二进制解析移开；改名实验要在无并发任务时执行并尽快恢复，共享 vendor 目录常被其他算子使用。存根判定基于体积指纹，两个 vendor 都是真实但版本不同的二进制时改用时间戳或内容 diff 判新旧。

## 验证与边界

- 同 hash 冲突的普查、改名实验与"冲突非根因"的结论来自 950 上一次 scatter 算子故障排查的完整对照（CANN 9.1.0）；双 vendor 并存时加载顺序的规则未查证。
- 外来路径抢占、目标 vendor 前置后解析正确、config.ini 的 load_priority 列表均来自共享环境实测（CANN 9.2.0）；libnnopbase.so 的逐 vendor dlopen 行为经 strings 佐证，未实验验证。
- LD 路径选错的修复在 950 上前后对照实测：修正 `VENDOR_LIB_DIR` 指向本算子 vendor 后示例输出正确，`run.sh --clean` 重建复跑仍 PASS（CANN 9.1.0）。
- 加载路径正确不等于问题解决：一次排查中纠正路径后 ST 的 double free 崩溃依旧，另有独立根因；不要把"路径已纠正"当成修复完成。
- 只看 `ldd` 的静态视图不可靠，它不反映运行期 dlopen 与当条 shell 的 `LD_LIBRARY_PATH` 差异。

## 来源与关联

- 来源：dual_vendor_same_hash_kernel_conflict.md（`ops/ascendc/runbooks/runtime/`），支持同 hash kernel 的普查与改名实验。
- 来源：ld_debug_libcust_opapi_same_soname_multi_vendor.md（`ops/ascendc/runbooks/compilation/`），支持同 SONAME 加载判定与 config.ini 机制。
- 来源：multi_vendor_ld_path_wrong_lib.md（`ops/ascendc/runbooks/runtime/`），支持运行期符号缺失的根因与修法。
- vendor 落点与 `_custom` 目录名契约见 [custom_opp 包的 vendors 布局](vendor-install-layout.md)；构建工具只同步部分子目录留下的旧 op_tiling 库见 [安装目录遮蔽新构建](stale-installed-artifacts-shadow-build.md)。
