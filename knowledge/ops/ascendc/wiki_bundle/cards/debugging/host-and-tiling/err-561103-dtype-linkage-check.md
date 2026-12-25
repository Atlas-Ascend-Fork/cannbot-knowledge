---
title: 新增输入 dtype 的五处联动清单：def、模板注册、tiling、kernel、aclnn 白名单
summary: 自定义算子新增输入 dtype 时，支持列表分散在五处，漏改任何一处都在不同阶段以不同签名暴露：opbuild 阶段构建失败、UT tiling 早退、上板 561103、L2 校验拒绝 161002、精度失配。def 列表按索引 zip 成组合、须跨端口等长；binList 由 def 推导，与模板注册无关。
use_when:
  - "构建报 opbuild ops error: The dtype size of input[0] of op X is 0."
  - "新 dtype 的 UT 用例 ExecuteTiling Actual: false，同维度其他 dtype 全过"
  - "ST 上板 GetWorkspaceSize 失败: 561103，或 op_api UT 断言 ret != 161002 失败"
  - "构建成功但 .o 计数与 binList 里没有新 dtype，安装后该 dtype 无核"
platforms: [950, a2]
exec_model: []
scope: [host, toolchain]
tags: [domain/build, domain/tiling-data, symptom/compile-error, symptom/test-false-pass, mechanism/compile-support, technique/guard-check, technique/probe, api/ASCENDC_TPL_ARGS_SEL, api/AICORE_DTYPE_SUPPORT_LIST, tool/opbuild, error/561103, error/161002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/add_input_dtype_five_place_linkage_checklist.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/def_dtype_set_must_match_tpl_instantiation.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/opbuild_dtype_lists_must_be_equal_length.md
---

# 新增输入 dtype 的五处联动清单：def、模板注册、tiling、kernel、aclnn 白名单

## 适用条件

- 用 ASCENDC_TPL 模板（ASCENDC_TPL_DATATYPE_DECL / ASCENDC_TPL_ARGS_SEL）做 TilingKey 多 dtype 分发、op_api 两段式封装的自定义算子仓，新增输入/输出 dtype 或扩展 dtype×模式矩阵。非模板算子、复合格式不适用。
- 五处联动与漏改签名在 950（Ascend950PR，CANN 9.1.0，TopK 类算子五 dtype 扩到七 dtype）全程实测闭环；def 三个列表的等长约束另在 a2（ascend910b）构建复验。其他 CANN 版本先重核 opbuild 行为。
- 中间精度为 fp32/fp16 的 Cast 设计；其他中间类型的 buffer 尺寸按实际类型重算。

## 要点

**五处改动点与漏改签名对照（每处漏改均已实测复现）。**

| # | 改动点 | 漏改签名 |
| --- | --- | --- |
| 1 | op_host `<op>_def.cpp` 的 DataType 注册（含 op_graph proto 的 TensorType） | def 声明了模板未实例化的 dtype：opbuild 阶段报 The dtype size of input[0] is 0；模板扩了 def 没扩：构建成功但缺 .o 与 binList 条目 |
| 2 | op_kernel `<op>_tiling_key.h` 的 DECL/SEL 注册 | dtype×模式组合未注册，tilingKey 无法路由，tiling 显式拒绝 |
| 3 | op_host tiling 分发链（枚举、GetDTypeGroup、尺寸表、isCast、拒绝分支、UB 计算） | UT `ExecuteTiling Actual: false`（UNSUPPORTED 早退） |
| 4 | op_kernel 的 Cast 路径（IsCastDType 特化、buffer 尺寸、int 到 float 转换、pad 值） | kernel 编译失败或运行期越界、精度错误 |
| 5 | op_api 的 AICORE_DTYPE_SUPPORT_LIST（L0 与 L2 是两张独立白名单） | L0 漏配：ST 报 561103；L2 漏配：CheckParams 拒绝 161002，根本不进 kernel |

**def 与模板实例化双向同步，binList 只认 def。** 生成哪些 kernel 二进制由 def 的 DataType 列表推导，与 ASCENDC_TPL_SEL 无关：只扩 tiling_key.h 不扩 def，构建无 error 无告警，`--make_clean` 全量重建后新 dtype 依然静默缺核。反过来 def 声明了未实例化的 dtype，opbuild 直接失败，报错信息短且不指向源码行。"实现多少声明多少"，未支持 dtype 的运行时拦截交给 op_api 层参数校验。构建后固定核对：

```bash
ls build/op_kernel/ascendc_kernels/binary/ascend950/<op>/*.o | wc -l
python3 -c "import json;d=json.load(open('build/op_kernel/ascendc_kernels/binary/config/ascend950/<op>.json'));print(len(d['binList']))"
```

二进制个数不随 dtype×mode 线性增长（binList 按 simplifiedKey 合并），不能用个数反推注册是否生效，以 ST 能否执行为准。

**def 的三个列表按索引 zip，须跨端口等长。** 各输入/输出的 DataType、Format、UnknownShapeFormat 列表按索引一一对齐成 dtype 组合（第 i 项元素们构成第 i 种组合），列表长度等于生成的 kernel 变体数；dtype 之间的约束（如 x 与 y 同 dtype）不在 def 表达，下沉到 L2 的 CheckDtypeValid。任一端口任一列表不等长都报同一个 dtype size 0，且报错指向的端口往往不是真正"短"的那个，正解是逐端口数三个列表的条目数。固定 dtype 端口（int32 索引、bool 掩码、固定 int64 输出）用重复枚举补齐；嵌套 `{{...},{...}}` 编译直接失败（DataType 只有一维 vector 重载）。探针：autogen 的 `aic-*-ops-info.ini` 里 inputN 段缺 dtype/format 行，即注册信息解析为空。

**tiling 分发链逐处补。** UT 出现 ExecuteTiling false 时，在 tiling 函数各 OP_CHECK_IF 后插 fprintf 探针跑单用例，看停在哪个检查。枚举、GetDTypeGroup、GetSortDTypeSize、isCast 是显式 switch/if 链，新增枚举值逐一检查；UB 计算随 buffer 字节变化（int64 输入 8 字节大于排序类型 4 字节时按较大者分配）。

**aclnn 两张白名单分别补。** L2 漏配的信号是 op_api UT 接受性用例 `Expected: (ret) != (161002), actual: 161002`；L0 漏配在 ST 上板以 561103 呈现，且安装链路核对正常（binList 齐全、md5 一致）。原来断言"新 dtype 应被拒绝"的负向用例要换成仍不支持的 dtype（如 DT_BOOL），并补正向接受性用例（断言 ret 不等于 161002，不驱动真实计算）。错误文案同步更新，陈旧文案会把排查引向"安装旧库"。

**数据域约束。** int dtype 经 fp32 Cast 时，ST/UT 数据须在 fp32 精确表示域内（|v| 不超过 2^24，工程取 ±2^23），否则整数精确比对必失配。

## 验证与边界

- 五处联动全部落地后（950，CANN 9.1.0）：UT 74/74、C++ ST 110/110、PyTorch ST 577/577；每个漏改签名都有修复前后对照（561103 计数归零、161002 用例转过、.o 从 5 变 7）。
- 列表等长与"binList 按 def 推导"是 opbuild 行为的经验结论（多工程实验闭环，未读源码），9.1.0 验证；等长约束在 a2 复验成立。CANN 升级后先重验。
- 161002 也覆盖 k、dim、shape 等其它参数错误；561103 也有二进制缺失、tiling 库旧版等成因。先排除这些，再落到白名单与注册表根因。
- 组合数按多输入 dtype 笛卡尔积展开时列表随维度数增长（3×2=6 项起），上百组合时显式枚举冗长但机制不变。

## 来源与关联

- 来源：add_input_dtype_five_place_linkage_checklist.md（`ops/ascendc/runbooks/compilation/`），支持五处清单与漏改签名；def_dtype_set_must_match_tpl_instantiation.md（同目录），支持 def 与模板实例化双向同步；opbuild_dtype_lists_must_be_equal_length.md（同目录），支持等长约束与 autogen ini 探针。
- TilingKey 与函数入口的注册映射见 [361001：tilingKey 与 funcEntry 的映射](err-361001-tilingkey-funcentry.md)。
- 构建成功但产物陈旧或缺核的排查见 [改了 kernel 却测旧行为](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
