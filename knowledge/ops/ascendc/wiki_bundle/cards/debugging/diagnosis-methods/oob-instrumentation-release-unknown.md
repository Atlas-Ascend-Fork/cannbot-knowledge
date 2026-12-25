---
title: 越界检测插桩是编译期的：release 套件里 OOB 为 UNKNOWN 表示无证据
summary: op_debug_config=oom 的内存越界检测在 kernel 动态编译时注入，release 套件复用未插桩二进制，结果列必然是 UNKNOWN。内存结论只能来自单独执行的动态插桩套件；UNKNOWN 当 PASS 是把没检测当成没越界。
use_when:
  - release 结果行里 memory_oob_status=PASS 但 dyn_oob_result=UNKNOWN
  - 把 op_debug_config=oom 追加到 release 命令后，结果列仍是 UNKNOWN
  - 动态插桩套件里个别用例 UNKNOWN，要区分 tiling 拒收与插桩失败
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/verification, symptom/test-false-pass, symptom/oob, mechanism/compile-support, technique/probe, api/op_debug_config]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/oom_debug_config_compile_time_instrumentation.md
---

# 越界检测插桩是编译期的：release 套件里 OOB 为 UNKNOWN 表示无证据

## 适用条件

- 判读"release 精度套件加动态越界插桩套件"双套件的白盒评测结果，或要把内存越界检测纳入算子验收时使用。
- 实测环境为 Ascend950PR 加 CANN 9.0.0-beta.2，对象是 vendor 部署的单个 AscendC 自定义算子、30 条用例的双套件对账。其他平台、CANN 版本与评测工具版本未验证，命令与判读规则按算子无关推断可迁移。
- 只覆盖越界检测（`op_debug_config=oom`）；该编译选项的其他取值（如 overflow 检测）未验证。评测工具 aclnn 模式的子命令与结果形态不同，不覆盖。

## 要点

**release 结果里的 UNKNOWN 是无证据，先认清这一点。** release 精度命令（`-d false -b release`，复用已编译二进制）的单例试跑结果为 `memory_oob_status=PASS`、`dyn_oob_result=UNKNOWN`、`bin_oob_result=UNKNOWN`：内存列看似通过，实际没有任何动态越界检测证据。把"没检测"当"没越界"是这类结果最危险的误读。

**机制：检测代码在编译期注入。** `op_debug_config=oom` 的越界检测针对访存越界，与耗尽 HBM 的 Out-of-Memory 无关。检测代码在 kernel 动态编译时插桩进二进制；release 套件用的二进制未插桩，动态 shape 编译又被 `-d false` 关闭，运行期不可能产生动态越界数据，结果列只能是 UNKNOWN。把 `op_debug_config=oom` 追加到 release 命令上，不会让已编译二进制带上检测，只会制造"已检测"的假象。

**内存证据单独跑动态插桩套件。** 对同一用例表执行动态编译一路：`-d true -c false -b false --compile-opts op_debug_config=oom`。`-c false` 与 `-b false` 关闭 const 和 release 二进制，结果里只保留动态插桩一路，避免其他路径的 UNKNOWN 与真失败混杂。实测 30 条用例中 29 条可执行用例全部拿到完整证据（`memory_oob_status=PASS` 且 `dyn_oob_result` 的六项证据全为 `OK`），0 条越界；剩余 1 条的 UNKNOWN 另有成因，见下。

**两套结果各司其职。**

| 结论 | 唯一依据 |
| --- | --- |
| 精度 | release 套件结果表的 `precision_status` |
| 内存 | 动态 OOM 套件结果表：每条 `memory_oob_status=PASS` 且 `dyn_oob_result` 证据全为 `OK` 或 `PASS` |

OOM 套件的精度列不作数，它的编译产物与交付形态不同。内存判读要求缺列、空值、`UNKNOWN`、其他未知值、`FAIL`、缺行或多行都不通过；判读脚本应把 `UNKNOWN` 显式判为无效而非通过，缺证据即失败，逐条回执行日志查成因。

**OOM 套件里的 UNKNOWN 分两种成因。** 查执行日志区分：tiling 拒收型，日志出现 `OPTILING_FAILURE`、`dyn_precision=INVALID_TILING`，kernel 根本没执行，没有可插桩对象，按负向用例豁免，豁免要登记可审计，不允许口头放行；插桩或执行失败型，必须重跑排查。不区分成因直接豁免，会把插桩失败误放行。

**内存门是硬门。** 内存越界属安全问题，不适用精度失败那种重试耗尽后放行的处理；超大 shape 用例隔离在旁表不执行，避免把 HBM 耗尽与访存越界混为一谈。

## 验证与边界

- 全部判据来自 Ascend950PR、CANN 9.0.0-beta.2 单算子 30 条用例的双套件对账：release 侧 PASS 加双 UNKNOWN、动态侧 29 条六项证据全 `OK`、0 条越界 FAIL、唯一 UNKNOWN 为 tiling 拒收的负向探针用例；两套结果的用例集合与输入用例表精确一致。
- 执行成本仅作参考：release 全量约 46 秒、动态插桩全量约 79 秒，同一平台单次实测，不构成通用预期。
- UNKNOWN 的两种成因靠"套件来源加执行日志"区分；换评测工具或版本后列名与日志签名要先确认再套用。
- `op_debug_config=oom` 只检测访存越界，不覆盖资源类问题。

## 来源与关联

- 来源：oom_debug_config_compile_time_instrumentation.md（`ops/ascendc/runbooks/validations/`），支持编译期插桩机制、双套件命令组合、判读规则与两种 UNKNOWN 的区分。
- 用例有效性（哨兵取值、空输出用例、代算）见[红基线必须失败](../../precision/verification/red-baseline-must-fail.md)。
- 另一类假通过（内部同步吞掉错误码）见[ST 假通过](../../precision/verification/st-false-pass-swallowed.md)。
- 真发生越界时设备侧报错的取证见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
