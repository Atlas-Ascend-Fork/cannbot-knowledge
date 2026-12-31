---
title: VF 栈超限：从 6144 编译报错到分阶段最小复现
summary: 在 Ascend 950（dav-3510）上排查 bisheng 的 VF 栈预算失败。以实际 stderr、CANN/bisheng 版本和固定构建命令为证据，区分 6144 字节现场信号、UB 预留机制与一般寄存器 spill，再验证阶段拆分和资源水位。
use_when:
  - 目标为 Ascend 950（dav-3510），实际 stderr 含 stack size exceeds 6144、total stack object size 与 vf stack，或相近版本文本
  - 失败发生在 __simd_vf__ 编译阶段，且需要区分 VF 栈预算、UB 容量和运行期 kernel 栈
  - 需要用固定构建命令、资源报告和最小用例复现寄存器存活或展开量导致的编译失败
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel, toolchain]
tags: [domain/build, domain/compute-regbase, symptom/compile-error, mechanism/register-residency, mechanism/ub-capacity, mechanism/compile-support, technique/bisect, tool/bisheng]
status: stable
sources:
  - https://gitcode.com/cann/asc-devkit/blob/f0163f918570fe7d3d63c034ce28b80ade33bf08/docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_3510.md
  - https://gitcode.com/cann/asc-devkit/blob/f0163f918570fe7d3d63c034ce28b80ade33bf08/docs/zh/guide/programming_guide/compilation_and_execution/operator_compilation/ai_core_operator_compilation.md
---

# VF 栈超限：从 6144 编译报错到分阶段最小复现

## 适用条件

- 在 Ascend 950（`dav-3510`）的指定 CANN/bisheng 版本中，实际 stderr 出现 `stack size exceeds 6144`、`total stack object size ... exceeded vf stack size` 或相近文本。报错文本是版本敏感的现场信号，不把 `6144` 单独当作通用签名。
- 失败发生在编译阶段，涉及 `__simd_vf__`、大局部对象、模板展开或寄存器存活范围；没有用户源码行号时先固定完整首错。
- 本卡只处理编译期 VF 栈预算。运行期 kernel 栈、UB 越界、主机段错误和 AIC/AIV 错误码转到对应卡片。

## 要点

**先固定证据。** 保存完整构建命令、CANN/bisheng 版本、目标架构、源码提交、完整 stderr、资源报告和最小输入。确认原始配方能稳定复现，再一次只改变一个结构因素。若只有概括性日志，没有版本和原始 stderr，结论保持“待核实”。

**理解 3510 的 6144 机制。** 官方架构文档将每个 AIV 的物理 UB 记为 256 KiB，`ASC_UB_SIZE = 248 × 1024 + BISHENG_VF_STACK + ASC_UB_RESERVE`。默认物理 UB 中有 6 KiB（`BISHENG_VF_STACK`）用于编译器缓存 SIMD VF 寄存器溢出，另有 2 KiB 预留给部分 API。开启 `--cce-disable-vf-stack-reserved-ubuf` 后，6 KiB 可作为普通 UB 使用，但编译器不能再用它缓存寄存器溢出，必须保证不发生溢出。`6 KiB / 256 B = 24` 是排查水位的推导值，`<=24` 不是编译器硬阈值；物理矢量寄存器上限为 32 个、每个 256 B，也不能把寄存器数量直接等同于 VF 栈预算。

**取证资源水位。** 在目标工具链支持时加入 `--cce-res-usage`，保存资源报告并比较 `Stack size`、寄存器使用和代码体积。该报告用于定位寄存器溢出或资源变化，不能单独证明就是 6144 字节 VF 栈错误。固定目标架构、优化级别和模板参数，避免把普通 UB 容量变化误判为编译栈修复。

**按 VF 阶段缩小同时存活集合。** 将加载、计算和写回按数据流拆成独立阶段，释放不再使用的局部数组和临时对象，降低同时存活的寄存器、局部缓冲、模板宽度和展开量。每次只改一个阶段边界或一档展开量，保留可比较的编译日志。

**把编译与运行分开验证。** 编译通过后，仍用原始输入完成精度、同步、尾块和边界回归。若 stderr 没有 6144 相关实际文本，转到[编译失败诊断流程](../diagnosis-methods/compile-failure-diagnosis-flow.md)，不要凭标题套用本卡。

## 验证与边界

- 用原始命令和同一目标架构复测，记录版本、完整 stderr、资源报告和是否消失了原始首错。
- 用触发错误的最小用例和完整算子输入各跑一轮，分别记录编译与运行结果。编译通过不等于算子正确。
- 关于 `__simd_vf__` 拆分、寄存器存活区间、展开和 spill 控制，见[设备侧展开与 VF spill 控制](../../optimization/compute-efficiency/compiler-vf-inline-spill-controls.md)。

## 来源与关联

- [NPU 架构版本 3510](https://gitcode.com/cann/asc-devkit/blob/f0163f918570fe7d3d63c034ce28b80ade33bf08/docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_3510.md)固定了 UB、寄存器和 VF 预留机制。
- [AI Core 算子编译](https://gitcode.com/cann/asc-devkit/blob/f0163f918570fe7d3d63c034ce28b80ade33bf08/docs/zh/guide/programming_guide/compilation_and_execution/operator_compilation/ai_core_operator_compilation.md)固定了 `--cce-disable-vf-stack-reserved-ubuf` 的语义。
- [编译失败诊断流程](../diagnosis-methods/compile-failure-diagnosis-flow.md)固定首错、最小复现和版本记录纪律。
- 编译器前端段错误、`INFERCHANNEL` 栈破坏或后端 `Cannot select` 选指失败见 [bisheng 前端段错误与后端 ICE 排查](bisheng-ice-segfault-triage.md)。
