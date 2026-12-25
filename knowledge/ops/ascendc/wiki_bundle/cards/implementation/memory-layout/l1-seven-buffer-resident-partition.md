---
title: L1 七缓冲常驻切分：QP 区常驻复用，KV 区三路旋转
summary: Cube 核的 GM 到 L1 到 L0 流水把 512KB L1 静态切成 7 块 72KB：QP 区 4 块常驻，N 方向只在首轮从 GM 加载，搬运次数从 O(N_loops) 降到 O(1)；KV 区 3 块轮转，加载、消费、预加载三阶段重叠。切分尺寸按 headDim 特化，换 shape 要重算分区，7 个缓冲要占 7 个 MTE1_MTE2 事件 id。
use_when:
  - Cube 核里 Q、P 这类数据在每个 N 迭代里被重复从 GM 搬进 L1
  - 双缓冲的 KV 轮转里，预加载要等 L1 到 L0 的消费彻底排空才能开始
  - L1 里要同时放多组数据，总量逼近 512KB 容量
  - 手写的 MTE1_MTE2 事件 id 数量接近每类 8 个的池上限
platforms: [a2]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/memory-layout, mechanism/buffer-reuse, mechanism/double-buffer, technique/keep-resident, api/InitBuffer, api/SetFlag, api/WaitFlag]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p18_l1_7buf_resident_partition.md
---

# L1 七缓冲常驻切分：QP 区常驻复用，KV 区三路旋转

## 适用条件

- Cube 核上 GM、L1、L0、Cube 的多级搬运流水，L1 里要同时容纳多组操作数且有明显的重复加载。配方源自 FIA（Fused Infer Attention）MLA 高性能模板，按 headDim=512 加 rope=64（总 576）的 MLA 场景设计。
- 来源平台字段标注 a2（910B 系列），是方案卡，未附单次实测数字；收益判断（搬运次数降为 O(1)、三级流水重叠）来自方案的机制设计，上板前用成对实测确认。
- 不覆盖 UB 的分区与复用，不覆盖跨核同步；MLA 以外的 headDim 与非常规 shape 先按常驻区加轮转区的通用判定重新推导块数与块大小，不要直接照搬 7 块。

## 要点

**布局。** L1 总容量 512KB，静态切成 7 个等大块，每块 72KB（样例按 `M×K×sizeof(Q_T) = 128×288×2 = 73728` 字节）：

| 区 | 块数 | 布局 | 存放 | 策略 |
| --- | --- | --- | --- | --- |
| QP 区 | 4 | 2×2 矩阵 | Query、Softmax-P | 常驻 |
| KV 区 | 3 | 三路轮转 | Key、Value | 轮转 |

**QP 区常驻。** N 方向首次迭代从 GM 加载，之后各轮 N 迭代直接复用 L1 中已有数据，GM 到 L1 的搬运次数从 O(N_loops) 降为 O(1)。2×2 索引映射保证同一 M 块的两个 K 半块地址连续（样例 `idxMap = {0, 2}`，block 0、1 连续，block 2、3 连续），L1 内按 `块号 × 块偏移` 取视图：

```cpp
pipe->InitBuffer(bufQPL1, L1_BLOCK_SIZE * 4);      // 288KB
l1QPTensor = bufQPL1.Get<Q_T>();
// N 方向循环内：
if (nL1 == 0) {
    WaitFlag<HardEvent::MTE1_MTE2>(mte21QPIds[ka]);
    copyQueryGmToL1(dstTensor, queryGmTensor, gmCoord);
    copyQueryGmToL1(dstRopeTensor, queryRopeGmTensor, gmCoordQRope);  // Q_rope 紧接 Q_nope 之后
    SetFlag<HardEvent::MTE2_MTE1>(mte21QPIds[ka]);
    WaitFlag<HardEvent::MTE2_MTE1>(mte21QPIds[ka]);
}
// nL1 > 0：直接复用 L1 已有数据，零搬运
```

**KV 区三路轮转。** 比双缓冲多一个空闲槽位，使 GM 到 L1 加载、L1 到 L0 消费、下一轮预加载三个阶段完全重叠；同一套结构也支持 MTE2、L1、L0、Mmad 的三级全流水调度。

**配对事件要按块数备足。** 7 个缓冲各自需要独立的 MTE1_MTE2 事件 id 做同步管理；每核每类事件 id 的池很小，动手前核对 id 数量与轮转规则，超池会静默挂死。

**先判常驻是否成立。** 常驻只对跨轮复用的操作数划算：判别问题是这份数据被更多轮使用，还是只把多次请求合成一次。只合并请求、复用次数不变时，常驻不产生收益，反而可能拆掉原有的流水重叠。单块数据只需跨迭代复用、无需多块分区时，用更轻的单缓冲复用变体即可。

## 验证与边界

- 全部内容来自方案卡（evolution_strategies 系列），平台字段标注 a2，未附可核对的实测数字；收益与三阶段重叠是机制设计结论，需上板 A/B 验证后再当事实使用。
- L1 占用 504KB/512KB，几乎没有剩余空间：需要额外 L1 临时缓冲的场景不适用本配方。
- 切分尺寸（M=128、K=288、N=128）为 MLA headDim=576 特化；换 headDim 或换场景要重算块数与块大小，块大小变化会同步改变事件 id 需求。
- 7 个缓冲的事件 id 需求逼近每类 8 个的池上限，加缓冲或加同步时先数 id；用超了会静默挂死，不是报错。
- 常驻区与轮转区的通用判定（块数不固定）适用于非常规 shape；本卡只是该判定在 MLA 场景的一个已写出的具体配方。

## 来源与关联

- 来源：p18_l1_7buf_resident_partition.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持七块布局、QP 常驻与 KV 三路轮转的全部配方与陷阱。
- 事件 id 池的超额后果见 [事件 id 池耗尽的静默挂死](../../debugging/runtime-faults/event-id-pool-exhaustion-hang.md)。
- 事件方向与引擎配对规则见 [HardEvent 按生产者到消费者方向选](../sync-and-pipeline/event-direction-producer-consumer.md)。
- UB 侧的常驻与复用见 [UB 分区按占用比例选收缩动作](ub-partitioning-resident-buffers.md)。
