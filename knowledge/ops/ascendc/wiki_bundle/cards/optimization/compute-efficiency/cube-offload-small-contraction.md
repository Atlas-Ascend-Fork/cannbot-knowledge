---
title: 小收缩维卸载到 Cube 反而慢：IterateAll 每次约 44 到 69us 地板，tile 填不满
summary: SIMD kernel 瓶颈在向量管而 Cube 空闲时，把扫描类算子的外积构造或按 l 的批量点积卸载给 Cube 是反模式：收缩维 N 约 16 时 16x16x16 最小 tile 填不满，单核吞吐约 0.002 TFLOPS，每次 IterateAll 另有 44 到 69us 固定地板，最好假设下投影也比向量归约慢至少 65 倍。Cube 只在 N 不小于 128 且操作数常驻时才划算。
use_when:
  - SIMD 扫描或状态空间 kernel 瓶颈在 vec、Cube 单元闲着，想卸载矩阵乘形状的段
  - 收缩维 N 只有 16 上下，权重如逐 l 不同的 C 无法在 l 间共享
  - 想用 Cube 算 rank-1 外积或逐元素 Hadamard 积
  - 评估 Cube 卸载收益，需要 IterateAll 单次调用的地板数字
platforms: [950]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/compute-vector, symptom/perf-regression, mechanism/launch-overhead, api/MatmulImpl, api/IterateAll]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_246_cube_offload_loses_small_contraction_dim.md
---

# 小收缩维卸载到 Cube 反而慢：IterateAll 每次约 44 到 69us 地板，tile 填不满

## 适用条件

- scan/SSM 类 SIMD kernel（small-N 状态空间，如 selective_scan）的卸载选型：vec 受限、Cube 空闲，想把矩阵乘形状的计算段交给 Cube。dtype 覆盖 fp16、bf16、fp32。
- 判据与微基准在 Ascend 950PR（CANN 9.1.0.B060）实测，微基准为单 Cube 核 blockDim=1、MatmulImpl 加 KFC 引导的形态。
- 不覆盖精度问题：Cube matmul 位精确（fp16 maxerr 1e-4），这里是纯性能损失。A3（910_V220）未验证，Cube tile 粒度与 KFC 往返成本随架构不同；结论只针对 small-N 扫描家族，GEMM 形矩阵乘不适用。

## 要点

**先判形状，再写原型。** 收缩维在 16 上下时，三个条件通常直接否决卸载：

- 计算本身不是 GEMM 形。扫描的收缩 `y[l] = sum_n x[l,n] * C[l,n]` 是批量点积，等价于 GEMM 的对角线：当整 GEMM 算是 256 倍 tile 浪费（算 65536 个输出留 256 个），逐 l 发微小 Mmad 是 256 倍 tile 空填（每个只填 16x16 tile 的 1 行 1 列）。
- 没有可摊薄的共享操作数。逐 l 的权重 C 不可共享，每次调用的固定开销摊不到真实计算上。
- 构造段本就不是 Cube 运算。`dA[l,n] = delta[l] * A[n]` 是 k=1 的 rank-1 外积，fp16/bf16 的 Cube k-tile 为 16，白付 16 倍 k 空填；`dBu = (delta*u) * B` 是逐元素 Hadamard 积，Cube 表达不了。

**每次调用的固定地板。** MatmulImpl 的 IterateAll 每次调用含 KFC 请求应答往返、SetOrgShape 与 SetTensor、L1/L0 装载、L0C 到 GM 的 fixpipe，约 44 到 69us，且 K 小于约 128 时与 K 无关。单 Cube 核微基准：

| 形态 (M, K, N) | 单次 IterateAll |
| --- | --- |
| (256, 16, 16) | 69.5us |
| (256, 1, 16) | 68.7us |
| (256, 256, 256) | 190.3us |

K 扫描（M=N=256，K 从 16 到 128）全部约 114us；M 扫描（K=N=16）拟合为每 M 行 0.1142us 加 44us 地板。K=N=16 时单核吞吐约 0.002 TFLOPS，约为 373 TFLOPS fp16 峰值的 0.0005%；16x16x16 是最小 tile 粒度，N=16 恰好只占一个 tile 列，没有可填的宽度。

**量化对比。** 786 万个 l 位置的收缩，即使按不可能更好的假设（权重可共享、28 个 AIC 完美线性扩展）投影约 32ms，同一收缩的向量归约实测 489us，慢至少 65 倍；计入逐 l 不同的 C 的 256 倍浪费与 UB 到 GM 到 Cube 到 GM 到 UB 的往返后，实际差距更大。

**Cube 划算的正边界。** 需要同时满足两个条件：真正的收缩填满 m、k、n tile（N 不小于 128，填满至少 8 个 Cube k-tile），且操作数常驻 Cube（共享权重被很多个 l 复用，每次调用的固定开销摊得掉）。不满足就留在向量管。

## 验证与边界

- 实测（Ascend950PR_957b，CANN 9.1.0.B060，单 Cube 核 blockDim=1 微基准）：三种形态的 IterateAll 地板、K 与 M 扫描曲线如上表；MatmulImpl 加 KFC 引导在该平台编译干净。
- 推断：65 倍结论按最好假设投影得出，是下界估计，实际差距更大；373 TFLOPS 峰值与 0.002 TFLOPS 的对比出自同一环境的观测与换算。
- 失效与范围条件：跨架构（如 A3）先重测 tile 粒度与 KFC 往返成本再用；GEMM 形的大收缩矩阵乘不适用本卡；N 增大到能填满 tile 且有权重可共享时，按正边界重新评估。

## 来源与关联

- 来源：ol_246_cube_offload_loses_small_contraction_dim.md（`ops/ascendc/optimizations/`），支持三个否决条件、IterateAll 地板表、量化对比与正边界。
- Matmul API 层的固定开销与旋钮见 [MatmulImpl 的固定开销与调优旋钮](matmulimpl-overhead-tuning-knobs.md)。
- MIX 形态下 AIV 的启用比例见[纯向量 kernel 声明 AIV_ONLY](../tiling-and-dispatch/kernel-ratio-aiv-utilization.md)。
- Cube 化的平台陷阱见 [910B2C 上 Cube 化的四个陷阱](../../migration/platform-capabilities/plat-a2-cube-traps.md)。
