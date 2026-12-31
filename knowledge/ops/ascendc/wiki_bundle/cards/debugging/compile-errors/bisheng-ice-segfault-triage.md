---
title: bisheng 前端段错误、stack smashing 与后端 Cannot select ICE 排查
summary: Ascend 950 上 bisheng 编译出现无行号崩溃（Segmentation fault、INFERCHANNEL stack smashing 或 backend Cannot select / exit code 70）属编译器 ICE。先固定版本与最小复现，再按跨字宽模板拆类、VF 循环扁平化、if constexpr 剔除或位运算改写分型绕过。
use_when:
  - stderr 出现 clang frontend command failed due to signal 或 Segmentation fault (core dumped)
  - 构建在 CompileStage.INFERCHANNEL 报 *** stack smashing detected ***: terminated
  - 后端报 fatal error: error in backend: Cannot select（如 setcc setuo/seto）或 LLVM ERROR
  - 编译以 exit code 70 退出且无普通语法错误，或 --enable-simt 触发 select i1 选指失败
platforms: [950]
exec_model: [simd, regbase, simt]
scope: [kernel, toolchain]
tags: [domain/build, domain/compute-regbase, symptom/compile-error, symptom/crash, symptom/build-failure, mechanism/compile-support, mechanism/platform-capability, technique/bisect, technique/probe, tool/bisheng]
status: stable
sources:
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/bisheng_segfault.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/vf_bisheng_stack_smashing_ice.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/if_constexpr_excludes_unsupported_bf16_compare.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/scalar_nan_self_compare_seto_bitwise.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/bisheng_extern_c_dtype_dynamic_shape_segfault.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/pb_39_bisheng_enable_simt_codegen_select_i1_on_dav_c310.md
---

# bisheng 前端段错误、stack smashing 与后端 Cannot select ICE 排查

## 适用条件

- Ascend 950（`dav-3510`）CANN 9.x 下 `bisheng` 编译内核时自身崩溃且无常规语法/链接诊断（前端 `Segmentation fault`、`INFERCHANNEL` 栈破坏或后端 `Cannot select` / `exit code 70`）。
- 仅处理编译期工具链内部崩溃。普通编译错误走 [编译失败诊断流程](../diagnosis-methods/compile-failure-diagnosis-flow.md)；VF 6144 编译栈超限转 [VF 栈超限排查](vf-stack-limit-triage.md)；运行期崩溃转运行期排障，切勿对编译器崩溃调 `mssanitizer`。

## 要点

**先固定工具链现场，区分 ICE 与普通编译失败。** 留存完整构建命令、CANN/`bisheng --version`、目标架构和完整 stderr 首错；动态 shape 阶段 TBE 子进程消失时用 `dmesg | grep bisheng` 核实前端段错误。

**按已实测 ICE 签名对照绕过：**

| 编译输出签名 | 触发形态 | 已验证绕过或定界做法 |
| --- | --- | --- |
| `Segmentation fault (core dumped)` / `clang frontend command failed due to signal` | 单模板类承载跨字宽不可隐式转换类型（`int8_t` 与 `bfloat16_t`），含 `std::conditional`/`if constexpr`/`ReinterpretCast`/`GetPhyAddr` 桥接 | 拆为类型一致的独立 kernel 类，Host 按模式分发（CANN 9.1.0） |
| `CompileStage.INFERCHANNEL` + `*** stack smashing detected ***: terminated` | `__simd_vf__` 内嵌套多层 `while` 且内层调 MicroAPI 原语（`Duplicate`/`LoadAlign`/`StoreAlign`） | 扁平化为单层 `while`，内层仅保留标量 mask 运算（CANN 9.1.0） |
| `fatal error: error in backend: Cannot select`（`setcc ... setuo`）+ `exit code 70` | 模板内普通 `if` 隔开不支持的 `bfloat16_t`/`half` 标量比较或算术分支，实例化仍进后端 | 改为 `if constexpr` 编译期剔除不支持分支（CANN 9.0.1） |
| `Cannot select: ... setcc ... seto` + `exit code 70` | 标量路径 `x != x` 判 NaN（先转 `float` 再自比较仍崩） | 改 fp32 位判定 `(bits & 0x7FFFFFFF) > 0x7F800000` 或向量 `Compare`（CANN 9.1.0） |
| 动态 shape 报 `main process disappeared`（静态 PASS、清缓存后动态 `-1`/`-2` 崩） | `extern "C"` + `DTYPE_*` 宏入口在动态 shape 触发 TBE 重编译段错误 | 静态/清缓存/`dmesg` 对照定界为动态重编译故障（CANN 9.2.0） |
| `--enable-simt` 报 `Copy one register into another with a different width` 或 `HiTPE DAG->DAG` 崩 | LLVM `select i1` 谓词跨宽搬移（共享条件三目或 `assert` 短路 `&&`） | 降谓词扇出并缩减最小复现，核对当前 CANN 版本是否修复（CANN 9.0.0–9.1.0） |

**未收录 `Cannot select` / `LLVM ERROR` 的二分止损。** 遇新标量选指失败时，按函数或循环二分定位触发语句，尝试拆复杂模板与嵌套循环、改等价位操作或向量原语，或用 `-O0` 排查优化 pass。同一错误指纹最多 1 轮最小复现与 2 轮结构改写即止损上报。

## 验证与边界

- 前四项绕过已在 Ascend 950（CANN 9.0.1、9.1.0）原构建命令下复测编译通过；动态 shape 与 `--enable-simt` 记录于 CANN 9.2.0 与 9.0.0–9.1.0，升级工具链后须先重跑最小复现再定去留。
- 单模板拆类结论限定跨字宽组合（`int8_t` 与 `bfloat16_t`），未验证同字宽类型；所有绕过编译通过后均须回归功能与精度。

## 来源与关联

- 来源：bisheng_segfault.md、vf_bisheng_stack_smashing_ice.md、if_constexpr_excludes_unsupported_bf16_compare.md、scalar_nan_self_compare_seto_bitwise.md、bisheng_extern_c_dtype_dynamic_shape_segfault.md、pb_39_bisheng_enable_simt_codegen_select_i1_on_dav_c310.md。
- 关联：[950 bisheng exit70 ICE 规避与 mix12 WY/UT 四段扁平化](bisheng-exit70-wy-ut-flatten.md)、[VF 栈超限排查](vf-stack-limit-triage.md)、[低精度标量类型转换报错](low-prec-scalar-cast.md)、[编译失败诊断流程](../diagnosis-methods/compile-failure-diagnosis-flow.md)。
