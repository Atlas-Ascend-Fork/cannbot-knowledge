---
title: A2 上 L0C 只有 GM 与量化 L1 两个出口，fp32 中间量直送 UB 或直存 L1 都不可行
summary: 想在 CV 融合环里把 fp32 中间量从 L0C 直接送 UB 或 L1，在 A2（910B3/DAV2201）上撞两层硬墙：平台能力表没有 l0c2ub，L0C 到 L1 的 Fixpipe 只接受量化通路，拒绝 f32 转 f32。保持 fp32 的中间量只能走 GM workspace 往返；直接调 L0C2UB 在 release 下可能是静默 no-op。
use_when:
  - 想省掉 Cube 中间量经 GM workspace 的往返，把 L0C 结果直接交给向量侧或下一个 Mmad
  - Fixpipe(ubTensor, l0cTensor, params) 编译报 the 1st parameter maybe need a type '__cbuf__ half *'
  - 直接调 FixpipeL0C2UBImpl 编译通过，release 下目标 UB 却始终没被写入
  - 在 Ascend910B3.ini 里搜 Intrinsic_fix_pipe_*，只看到 l0c2l1 与 l0c2out
platforms: [a2]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/memory-layout, symptom/wrong-result, mechanism/platform-capability, mechanism/compile-support, technique/probe, api/Fixpipe, api/FixpipeL0C2UBImpl, api/FixpipeL0C2L1Impl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x147.md
---

# A2 上 L0C 只有 GM 与量化 L1 两个出口，fp32 中间量直送 UB 或直存 L1 都不可行

## 适用条件

- 适用于 A2（910B3 / DAV2201）上设计 CV 融合环时想消掉中间量 GM 往返的场景，例如 FlashAttention 的 P 矩阵、indexer 的 S 矩阵、topk 的 score 矩阵。
- 结论针对 A2 与对应的 CANN 版本；A3 或更新的架构必须重新查平台能力表，不能直接套用。不含 L0C 读出时机与分形解码问题。

## 要点

**两个出口的事实。** A2 上 L0C 到 UB 没有硬件通路，平台能力表里没有对应 intrinsic；L0C 到 L1 只有量化通路：f32 转 int8、uint8、fp16、bf16，s32 转 int8、uint8、fp16，没有 f32 转 f32。fp32 中间量想留在片上喂下一个 Mmad，必须先降到不超过 2 字节；要保持 fp32 就只能走 GM workspace 往返。

**用三重证据确认通路不存在。** 平台能力表：在 CANN 的 platform_config/Ascend910B3.ini 一类文件里搜 Intrinsic_fix_pipe_*，预期只看到 l0c2l1、l0c2out，没有 l0c2ub。头文件 allow-list：asc/impl/basic_api/dav_c220/kernel_operator_fixpipe_v2_impl.h 里 FixpipeL0C2UBImpl 直接 ReportNotSupport；FixpipeL0C2L1Impl 的 dtype 断言只允许 float 转 int8、uint8、half、bfloat16 与 int32 转 int8、uint8、half。编译与运行形态：写 `Fixpipe(ubTensor, l0cTensor, params)` 时如果目的位置分派是运行时 if，L1 分支也会被实例化，可能报 `the 1st parameter maybe need a type '__cbuf__ half *'`；直接调 FixpipeL0C2UBImpl 可能编译通过，但 release 下是静默 no-op，只有加 -DASCENDC_DEBUG 才有断言。静默 no-op 是最危险的形态，用哨兵值确认目标 buffer 是否真的被写。

**降比特之前先过精度门。** 中间量降到不超过 2 字节才能走 L1 时，先验证目标算子的精度：低精度中间量在长归约、大动态范围下可能通不过精度门；通不过就说明这条路不可用，不要继续在调度层尝试。

**workspace 收窄的可行域。** 优先收窄 AIV 写、combine 重复读的中间量（如 partial O），fp32 转 fp16 可省一半读写且精度门通过，实测 +4.75%；不要先动 cube C2 侧的 score、O 交换缓冲。两个硬边界：Fixpipe F322F16 在 mSize=16 时存在确定性误映射行，会挡住 cube C2 侧的收窄；score、logits 的收窄受值域约束限制，fp16 舍入进入 max/exp 链后精度不足，matched_ratio 掉到 0.84 量级。收窄前先证明该量在数学上有界：running-max 下 P 不超过 1 的 O 有界，score、logits 通常无界。

## 验证与边界

- 通路不存在由平台能力表、头文件 allow-list、编译错误三重确认；量化通路的 dtype 白名单抄自 dav_c220 的 kernel_operator_fixpipe_v2_impl.h，其他 CANN 版本先核对。
- 静默 no-op 是 release 配置下的观测；开发期加 -DASCENDC_DEBUG 可以让断言暴露。
- partial O 收窄 +4.75% 为实测；F322F16 在 mSize=16 的误映射行与 matched_ratio 0.84 为同族算子复核时观测。
- 值域论证（running-max 下 P 有界、score 无界）是数学推导加实测边界，换算子要重新论证，不能照搬。

## 来源与关联

- 来源：disc_x147.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持两个出口的事实、三重确认方法、静默 no-op 形态与 workspace 收窄可行域。
- L0C 读出的排空时机与 16x16 分形解码见 [手写 Cube 读 L0C](../../debugging/runtime-faults/l0c-mmad-drain-fractal.md)。
- L1 的常驻切分与缓冲规划见 [L1 七缓冲常驻切分](../../implementation/memory-layout/l1-seven-buffer-resident-partition.md)。
