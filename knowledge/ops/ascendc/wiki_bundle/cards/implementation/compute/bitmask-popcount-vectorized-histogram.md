---
title: 标量直方图向量化：Compare 位掩码加按字节 popcount 计数，Gather 查逆索引
summary: 直方图与查表类 kernel 的标量计数循环可换成 Duplicate 广播值加 Compare 产 bit-packed mask，再按字节 popcount 累加，用 (R+1) 乘 n/8 次字节读替代 n 乘 3 次标量 UB 访问；查表逆索引用 Adds 产桶号、Muls 乘 4 产字节偏移、Gather 一次查 rank 表。N=4096、R=15 实测净 kernel 从 300us 降到 180us。
use_when:
  - profiling 显示 SCALAR 流水接近打满，kernel 时间随 n 线性增长，每次迭代含两三次标量 UB 访问
  - Compare 的标量操作数报只支持 half，int32 的比较值传不进去
  - 直方图、bincount、小值域编码，桶数 R 不超过 16 且 n 很大
  - n 不是 64 的整数倍时尾部计数出错，n=264、288 实测踩过
platforms: [a2, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, mechanism/scalar-bound, mechanism/repeat-mask, technique/vectorize-scalar, api/Duplicate, api/Compare, api/Gather, api/TQueSync, api/Adds]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/bitmask_popcount_gather_vectorized_histogram.md
---

# 标量直方图向量化：Compare 位掩码加按字节 popcount 计数，Gather 查逆索引

## 适用条件

- "少量桶乘大量元素"的计数与映射类 kernel：直方图、unique、bincount、小值域编码。三段 O(n) 标量循环里，计数与查表两段可向量化。
- 实测环境为 2201 架构（dav_c220，A2/A3 同代，具体型号没有记录）；Gather 的 int32 支持、A2 的 ReduceMax 不支持 int32 按 A2 记录。数据类型与 n 的适用边界见下。
- 不适用桶数多的场景（popcount 侧成本随桶数 R 线性增长）与 int64 输入（Gather 偏移 32bit，可先 Cast 降宽但多一遍）。

## 要点

**判别：标量循环是不是主成本。** 三个信号：profiling 里 SCALAR 流水接近 100%、kernel 时间随 n 线性增长、每次迭代含两三次标量 UB 访问。单次标量 UB 访问实测约 15 cycles（依赖链加地址计算）。桶数少、n 大、桶内重复高时收益最大，盈亏平衡条件是 (R+1) 乘 n/8 次字节读小于 n 乘 3 次标量访问。

**计数的原理是"bit-packed mask 是特性不是缺陷"。** Compare 的比较结果按位打包：8 个比较结果占 1 字节，对字节做 popcount 直接得到桶计数，读 n/8 字节替代 n 次标量读。计数循环三步：`Duplicate` 把待比较值广播成 tensor，`Compare` 产 mask，标量按字节 popcount 累加到 hist。

**逆索引一次查全。** 桶号用 `Adds(x, mn, -mn, n)` 得到，乘 4 得字节偏移（`Gather` 的 srcOffset 单位是字节），`Gather` 按偏移查 rank 表一次产出全部逆索引，读出的值就是表值不需要再缩放，最后 `Cast` 从 int32 宽化到 int64。

**实测踩过的写法红线。**

| 写法 | 后果 | 处理 |
| --- | --- | --- |
| Compare 直接传 int32 标量操作数 | 标量操作数只支持 half | int32 值先 Duplicate 成 tensor，再 Compare(tensor, tensor) |
| 原地向量运算（dst 与 src 同一 tensor） | vector core exception，MTE bus error | dst 与 src 分开，用三数组接力等源用完 |
| Vector 写 UB 后 MTE3 读缺同步 | DataCopyPad 抢读未写完的 UB，输出全垃圾 | 显式 `TQueSync<PIPE_V, PIPE_MTE3>`；枚举名是全局 PIPE_V 与 PIPE_MTE3 |
| count 版接口的 n 非 64 倍数 | 尾部 mask 与计数错（n=264、288 实测） | 门控含 (n%64)==0，尾部走标量回退 |
| Gather 的 dst、src、off 与在飞访问重叠 | 数据竞争 | 三者不与任何在飞访问重叠 |
| int64 直接用减法向量指令 | 该指令 3510 专属 | 用 `Adds(dst, src, -scalar, n)`，dst 与 src 同类型 |

**实施顺序。** 标量求 min/max 与值域（比较按无符号处理）→ 计数循环 → 非零桶压缩并让 rank 原地覆写 hist → 逆索引三步 → 输出前插 `TQueSync<PIPE_V, PIPE_MTE3>`。

## 验证与边界

- N=4096、int32、R=15 的净 kernel 300 到 180us 为单次实测；15 cycles 的单次标量访问成本与 (R+1) 乘 n/8 的盈亏模型来自同批测量。
- 精度用例必须覆盖非 64 倍数的 n（255、264、288、300、4095 走标量回退）与负值域；min/max 段保持标量：A2 的 ReduceMax 不支持 int32，走 f32 中转会破坏超过 2 的 24 次方的值域。
- 桶数上限约 16 是盈亏平衡点附近的经验值，桶数增大时 popcount 侧按桶扫描的成本线性上升；换平台或换数据类型前先复算平衡条件。
- 本卡全部红线在同一 2201 架构联调中实际触发过；3510 上的行为差异（如 int64 减法指令可用）只影响 int64 分支的写法。

## 来源与关联

- 来源：bitmask_popcount_gather_vectorized_histogram.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持计数与逆索引机制、全部红线与实测数字。
- Gather 按整条 256B 读 offset 缓冲的越界边界见 [Gather offset 缓冲越界](../../debugging/runtime-faults/err-507035-gather-256b-overread.md)。
- 标量循环改向量的一般做法与退化边界见 [标量循环改向量](scalar-loops-vector-ops.md)。
- 逐元素标量乘除的广播改法见 [标量广播与批量向量运算](brcb-scalar-batched-vector.md)。
