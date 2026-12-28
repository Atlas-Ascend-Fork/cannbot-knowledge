---
type: Optimization
title: 权重 ND→NZ 每调用内核内转换的门控与 AIC/AIV 重叠
description: 权重以 ND 传入、每次调用只读一次、而 B 侧按 NZ 装载更快时，按 token 数门控内核内的 ND→NZ 转换，并让 AIC 在等 AIV 时转换自己那份权重。A3 上 MlaEpilogue 的门界为 T ≥ 481 启用 W1-only、T ≥ 16385 启用 W1+W2；AIV 全量转换（W1+W2）成本约 468 us，只在 T ≥ 16385 启用，AIC 自转换与 RoPE 重叠再降 3.1%~4.5%。
tags:
- task.optimization
- topic.data_movement.layout_transform
- topic.implementation.pipeline
- topic.tiling
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_nzconv.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm_large.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_host/arch22/mla_epilogue_tiling.cpp
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_tiling_data.h
  role: constraint
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T06:36:00Z'
updated_at: '2026-12-28T07:01:21Z'
platforms:
- a3
---

# 权重 ND→NZ 每调用内核内转换的门控与 AIC/AIV 重叠

## 结论

权重以 ND 传入、每次调用只读一次、而 B 侧按 NZ 装载更快时，问题不是“要不要转 NZ”，而是“转换的固定成本能不能被 B 的重用摊掉”。做法是：

1. 先在最大的 T 上打开转换，确认收益方向；
2. 按 token 数二分门界，转换放进内核并由门界控制；
3. 能重叠就重叠：让 AIC 在等 AIV 的同时转换自己那份权重。

MlaEpilogue 在 Atlas A3（24 AIC）上的最终分档是 T ≤ 96 小 ND、97–480 大 ND、481–16384 W1-only、T ≥ 16385 W1+W2（`mla_epilogue_tiling.cpp` 第 386–395、486–490 行）。门界是 cold-L2 配对得到的常量，换平台必须重测。

## 判断依据：转换成本与 T 无关，B 的重用随 T 增长

- AIV 全量转换 W1+W2 的成本约 468 us，与 T 无关。
- T 越大，每次调用里 B 被 GEMM 复用的次数越多，ND 装载的劣势越大。
- 所以小 T 转换亏、大 T 转换赚，中间存在门界。外部预打包给出的上限是 T=96 −27.16 us、T=1024 −128.32 us、T=4096 −466.96 us（−13.1%），说明收益方向成立。

## 做法

- **门界搜索**：先在单个大 T 上验证收益方向，再逐步下调门界。MlaEpilogue 从 8192 依次试 2048、1536、1024、768、512、481，每档独立做 cold-L2 配对；最终分档以固定提交的 host tiling 为准（W1-only 481、full-NZ 16385）。逐档的胜负数据没有随卡保留，门界两侧建议在目标平台复测。
- **AIV 全量转换**：AIV 用 32 B strided DataCopy 搬 ND→NZ，不做向量转置，UB 用 2×16 KiB 双缓冲。
- **AIC 自转换与 AIV 重叠**：AIC 在等 AIV 的 RoPE 时先转换自己的 W1 panel（每核只转自己那份），转换完再等 flag。相对 AIV 全量转换，T=4096 −4.46%、T=4095 −4.21%、T=8190 −3.14%（均 3/3 胜）。
- **不跨调用缓存**：权重指针不能静默缓存，同一地址的不同内容会命中旧布局。

## 实测

| 方案 | T=96 | T=1024 | T=4096 | 备注 |
| --- | ---: | ---: | ---: | --- |
| 外部预打包 NZ（上限） | −27.16 us | −128.32 us | −466.96 us（−13.1%） | 需要 prepare API，不是 drop-in |
| 每调用内核内转换（AIV 全量 W1+W2） | 不启用 | 不启用 | 不启用 | 候选方案成本约 468 us，与 T 无关；最终版只在 T ≥ 16385 的 mode2 启用 |
| AIC 自转换 W1 与 RoPE 重叠 | — | — | 相对上一版 −4.46% | T=4095 −4.21%、T=8190 −3.14%，均 3/3 胜 |

口径：同输入、同协议 AB/BA 配对；逐项数据见关联 Issue 的“逐例数据与测量口径”。同形状的最终版绝对耗时（融合 / 未融合链，MR !174，2026-12-01/02 采集）：T=96 161.266 / 170.607 µs、T=1024 731.309 / 798.592 µs、T=4096 2496.940 / 2447.778 µs。表中配对差相对上一交付态，上一版的绝对耗时和基准脚本没有随 MR 提交。

## 适用条件与失效边界

- 门界 481 / 16385 只对 Atlas A3（24 AIC / 48 AIV、192 MB L2）成立；换平台、核数或 L2 容量必须重测。
- AIC 做 ND→NZ 比 AIV 慢（32 B 粒度估算约 930 us，对比 AIV 468 us）。优先 AIV 全量转换，或“AIC 自转换 + 与 AIV 工作重叠”。
- AIC 自转换要求每核 panel 宽度放得进 L1（MlaEpilogue 为 512 列且 nSplit ≥ 2），不满足时回退 ND 档位。L1 双槽按 `K_CHUNK × 最大 panel × 2 B × 2 槽 ≤ L1 容量` 定尺（MlaEpilogue 取 K_CHUNK=256、panel 上限 512 列，双槽占满 512 KiB L1）。
- 外部预打包需要调用方改接口（prepare API），不是 drop-in；调用方不能改时只能走每调用内核内转换。
- 481–16384 的 W1-only 还要求 `nSplit ≥ 2` 且单核 panel 不超过槽宽上限，否则该 T 段保持 ND 档位 1（`mla_epilogue_tiling.cpp` 第 386–392 行）。
- 门界两侧（T=480/481、16384/16385）只差几十行 token，建议在目标平台作为复测点各自做配对；本卡不引用这两点的逐点胜负数据。

## 验证方法

- 门界候选先用哨兵形状（一个大 T、门界两侧各一个）看 3/3 胜，再扩到全形状。
- 门界用二分法；每次记录显式否掉的方向。
- 转换前后输出逐位相同。

## 相关知识

- [跨调用缓存不变操作数的预打包结果](../../../../ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/cross_call_prepack_cache.md)：950 草案，方向相反（跨调用缓存），需要接口配合。
- [复用型矩阵操作数常驻 L1](../../../../ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/l1_resident_reused_operand_tile.md)
- [两段 GEMM 之间中间结果 NZ 直连](intermediate_nz_direct_between_two_gemms.md)
- [MlaEpilogue 尾部融合的 A3 调优](../../runbooks/performance/mla_epilogue_fusion_tuning.md)
