---
title: SIMD 计算链迁到 RegTensor 驻留：先看每次 VF 调用的工作量，高频浅链会变慢
summary: 950 上两个以上有依赖的向量 op 组成的 SIMD 计算链默认写 RegBase：Membase 写法每个中间结果落 UB 再读回，还每步插屏障。RegTensor 驻留把 UB 往返消掉，但每次 __VEC_SCOPE__ 调用有约 0.42us 固定开销，只在深链或大量 tile 摊得开时划算；高频小 tile 场景实测变慢 1.27 倍。
use_when:
  - Membase 写法的 N 步链每步都把中间结果 store 回 UB 再 reload
  - profiling 里 MTE2 往返占比偏高，VEC 管被标量读回占据
  - 相对同 shape 的其他路由有 2 到 5 倍的结构性差距
  - 把 Membase 循环改成 RegBase 后 kernel 反而变慢了
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, domain/compute-vector, mechanism/register-residency, mechanism/scalar-bound, technique/regtensor-chain, technique/ab-compare, api/RegTensor, api/LoadAlign, api/StoreAlign, api/Duplicate, api/DIST_UNPACK_B16, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_245_simd_chains_regbase_vs_membase.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/ub_compute_chain_regtensor_residency.md
---

# SIMD 计算链迁到 RegTensor 驻留：先看每次 VF 调用的工作量，高频浅链会变慢

## 适用条件

- Ascend 950（3510 架构）上 SIMD 计算链（两个以上有依赖的向量 op）的载体选型与改写。摊销边界、单次调用开销与加速比为 Ascend950PR 上实测（CANN 9.1.0.B060），其余平台未测。
- A3 只有低层 intrinsics，没有 3510 的 MicroAPI RegTensor 接口面，本卡 API 不适用于 A3。
- 不覆盖纯搬移或拷贝类 kernel（没有 UB 计算链）；不改算子语义、不改 tiling 与切分的正确性契约；跨 tile、跨 core 必须交接的中间结果不在本卡范围。

## 要点

**判别：数链条的依赖深度和 UB 往返次数。** 检查每一步是否把中间结果写回 UB 再读回（Membase 的 `Add(dst, a, b, count)` 每步一次 UB store 加一次 reload），数每步之间的屏障条数。N 步链约等于 N 次冗余 UB 往返。msprof 信号：MTE2 往返占比偏高、VEC 管被标量读回或低效组装占据、目标路由相对同 shape 路由有 2 到 5 倍结构性差距，这是载体错位而非算法错位。

**改写按三个分片做，可独立采用。**

```cpp
// RegBase 形态：链头载入一次，链尾写回一次
AscendC::MicroAPI::RegTensor<float> r0, r1;
MicroAPI::LoadAlign(r0, srcA);
MicroAPI::LoadAlign(r1, srcB);
MicroAPI::Add(r0, r0, r1, mask);
MicroAPI::StoreAlign(dst, r0, mask);
```

第一分片，中间结果驻留 `RegTensor`，在寄存器内跨步、跨迭代复用，不落 UB；第二分片，可归约标量（内维 stride 为 0 的长段、每 256-slice 至少量不同值）用不超过两条基址对齐的 `Duplicate` 寄存器广播替代标量读回；第三分片，半精度数据的 fp32 中转 staging 改 `DIST_UNPACK_B16` 半精度拆包，在寄存器内完成，省掉 UB 往返与带宽放大，须单独核对精度、端序与等价性门槛，不满足时回退 fp32 staging。

**先量每次调用的摊销量再改，这是本卡的决策核心。** 每次 `__VEC_SCOPE__` 或 `__simd_vf__` 调用有入口出口固定开销，950 上实测约 0.42us（Ascend950PR，CANN 9.1.0.B060）。收益只在固定开销被深链或大量 tile 摊掉时成立。

| 每次调用的形状 | 实测结论 |
| --- | --- |
| 一次调用跑 8 个 op 的 fp32 深链（多 tile） | RegBase 快 1.26 倍，depth-2 链快 2.4 倍，输出与 Membase 逐位一致 |
| 一次调用跑 3 个 op 的浅链 64-tile 小块（约 3 万次调用） | 变慢 1.27 倍（40282us 到 51007us），应回退 |

收益机制是 UB 操作数搬运成本下降（标量占比从 2.9% 降到 0.1%、vec_time 降 16%），不是屏障消除：对照实验里去掉屏障的 Membase 与带屏障的 Membase 同为 7940us，该解释被否证。

**收益上限约等于该循环占 kernel 时间的比例。** 改写收益受被改循环的 kernel 时间占比封顶。实测一处本地估计约 8.5% 的改写，按真实 per-kernel device-time 做 A/B 只有约 1%（fp32 +1.21%、fp16 +0.92%、bf16 +1.10%），因为该循环只占约 7.1ms kernel 的小头，本地估计高估约 8 倍。铺开到多处之前，先按 per-kernel device-time 实测一处。

**跨边界不驻留。** 归约、扫描等需要跨 tile 或跨 core 经 UB 交接的中间结果保留 UB 交接，寄存器无法跨边界；不可归约的逐元素不同值不得强套 Duplicate 广播，否则重新引入 bank 冲突或退化。

## 验证与边界

- 摊销边界、0.42us、1.26 倍与 1.27 倍为 950 实测（同 NPU 背靠背，msprof op_summary 口径，CANN 9.1.0.B060）；输出逐位一致。收益约 1% 的 per-kernel A/B 同在 950 实测。
- Duplicate 广播与 DIST_UNPACK_B16 两个分片在另一算子迭代中验证有效，属于经验聚合，没有独立的对照数字。
- 0.42us 与各倍数绑定当时的 CANN 与 bisheng 版本，换版本重新测； Membase 的高成本结论来自一次"全 Membase 距 roofline 约 33 倍"的单次观测（2490us 对约 75us 理论下限），不是普遍倍数。
- 寄存器驻留路径必须与 UB 版数值语义一致（对齐、lane 数、舍入模式）；尾块与 mask 的处理不当会越界，改写后逐 case 核对精度与稳定性。

## 来源与关联

- 来源：ol_245_simd_chains_regbase_vs_membase.md（`ops/ascendc/optimizations/`），支持 RegBase 默认选型、0.42us 摊销边界与 1.26 倍、1.27 倍实测；ub_compute_chain_regtensor_residency.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持三个分片机制、问题模式与正确性红线。
- 向量指令本身的吞吐分级见 [向量指令吞吐分级](../../optimization/compute-efficiency/vec-instruction-throughput-tiers.md)。
- VF 双发条件与寄存器上限见 [VF 双发与寄存器上限](../../optimization/compute-efficiency/regbase-dual-dispatch-limits.md)。
