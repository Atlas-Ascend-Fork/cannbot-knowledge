---
type: Optimization
title: 两段 GEMM 之间中间结果 NZ 直连（第一段写 NZ workspace、第二段按 A 直读）
description: 两段 GEMM 串联且第一段的 C 只被第二段当 A 消费时，第一段把 C 以 NZ 布局写进 workspace、第二段按 A 的 NZ 装载路径直读，省掉 ND 往返与 GM→L1 重排。A3 上 MlaEpilogue 在 T=96/1024/4096 的 cold-L2 配对差为 −5.98/−18.64/−311.10 us（T=4096 为 −8.0%），GM→L1 字节数与 MTE2 指令数不变。
tags:
- task.optimization
- topic.data_movement.layout_transform
- topic.programming_model.execution_unit.cube
- topic.tiling
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm_large.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_host/arch22/mla_epilogue_tiling.cpp
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/docs/operators/models/deepseek_v4_1/mla_epilogue_a3.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T06:36:00Z'
updated_at: '2026-12-24T06:36:00Z'
platforms:
- a3
---

# 两段 GEMM 之间中间结果 NZ 直连

## 结论

两段 GEMM 串联、第一段的 C 只被第二段当 A 消费时，让第一段把 C 以 NZ 布局直接写进 workspace，第二段按 A 的 NZ 装载路径直读，比“第一段写 ND、第二段再从 ND 搬进 L1 并转成 NZ”少一次 ND 往返和一次 GM→L1 重排。

MlaEpilogue（MLA decode 尾部融合：partial interleave RoPE + 8 批 GEMM1 + 一次 B 转置 GEMM2，arch22 单次 MIX launch）在 Atlas A3 上这样做，cold-L2 配对差为 T=96 −5.98 us、T=1024 −18.64 us、T=4096 −311.10 us（−8.0%）。搬运字节数和 MTE2 指令数都没有变，收益来自连续布局的搬运效率。

## 做法

| 环节 | ND 中转 | NZ 直连 |
| --- | --- | --- |
| 第一段 GEMM 的 C | 写 ND 到 workspace | 按 NZ 布局写 workspace |
| 第二段 GEMM 的 A | 从 ND 搬进 L1 并转 NZ | 直接按 NZ 搬进 L1 |
| workspace 行距 | `T` | `paddedM = align16(T)`，计算仍用 `T` |

`paddedM` 只用于物理 stride：非 16 对齐的 `T` 靠 pad 行补齐到 16 的倍数，pad 行不参与计算。

## 收益来源

ND 中转时，第二段取 A 要把 GM 里行主序的 ND 结果按分形重排进 L1；行数多、每行短时搬运很碎。NZ 直连后第二段取到的已经是分形好的块。prod 形状上 GM→L1 字节数与 MTE2 指令数与 ND 版相同，MTE2 时间 −5.17 us：指令数没少，少的是每条搬运的等待与重排。

## 实测

| T | 配对差（cold-L2） | 最终版绝对耗时 融合 / 未融合链（µs） |
| ---: | ---: | ---: |
| 96 | −5.98 us | 161.266 / 170.607 |
| 1024 | −18.64 us | 731.309 / 798.592 |
| 4096 | −311.10 us（−8.0%） | 2496.940 / 2447.778 |

口径：同输入、同协议 AB/BA 配对；逐项数据见关联 Issue 的“逐例数据与测量口径”。绝对耗时取自 MR !174（2026-12-01/02 采集于调换入参顺序之前的 kernel，计算逻辑相同）。配对差相对上一交付态；上一版的绝对耗时和基准脚本没有随 MR 提交。

## 适用条件与失效边界

- 适用：两段 GEMM 串联，中间结果只被下一段消费，不需要以 ND 形式交给外部；下一段的 A 装载能直接吃 NZ。
- 物理 stride 必须用 `paddedM` 而不是 `T`。用 `T` 会让非 16 对齐的 `T` 在分形边界上错位；MlaEpilogue 在 T=131071 上单独验证过输出。
- 收益随 M 增大而增大；小 M 上搬运本来就短，收益有限。
- 只在 Atlas A3（Ascend 910_9382）上测过。A2 与 A3 共用 arch22 源码，但单项收益没有在 A2 上测。
- 这里转换的是每次调用产生的中间结果，不是权重；权重的 ND→NZ 见相关知识。

## 验证方法

- 先逐位比对再读计时：ND 版与 NZ 版的输出应逐位相同。
- 非 16 对齐的 `T` 单独验证。
- 确认输入不变性：workspace 是内部缓冲，不应改动输入。

## 相关知识

- [Cube 分形（Fractal）与 ZN/NZ 布局概念](../../../../ops/ascendc/concepts/memory_hierarchy/cube_fractal_and_layout_concepts.md)：NZ 布局本身的定义。
- [矩阵乘结果随路转换直出](../../../../ops/ascendc/optimizations/ascendc_performance_strategy/cv_a3/result_pipe_cast_direct.md)：写回路径上的 dtype 转换，与本卡的布局直连可以同时用。
- [权重 ND→NZ 每调用内核内转换的门控](weight_nd_to_nz_per_call_gating.md)：同一算子里权重的转换门控。
- [MlaEpilogue 尾部融合的 A3 调优](../../runbooks/performance/mla_epilogue_fusion_tuning.md)：本卡所在的调优案例。
