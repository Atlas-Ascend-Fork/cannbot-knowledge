---
title: SetL2CacheHint 按场景选方向：驱逐与超容量禁用，复用场景常驻，fp16/bf16 输入不得标 PERSISTENT
summary: 默认 CACHE_MODE_NORMAL 的写分配会挤出近驻留输入行，多核争用和数据量远超 L2 时禁用该缓冲的 L2，跨 launch 复用反而要常驻。950 上在 kernel Init 的 GM buffer 设置处打 hint，输出写旁路对所有 dtype 生效，输入 PERSISTENT 只给 fp32；fp16/bf16 标 PERSISTENT 实测回退 18.4%。
use_when:
  - 多核加载同一份权重，带宽上不去，怀疑 L2 行被反复驱逐
  - KV cache 类推理，数据总量远超 L2 容量，性能随 launch 抖动
  - 想给输出写加 CACHE_MODE_DISABLE 写旁路，或给输入标 CACHE_MODE_PERSISTENT
  - fp16/bf16 输入标 PERSISTENT 后有效读带宽从 4.56 TB/s 掉到 2.87 TB/s
platforms: [950, a2]
exec_model: []
scope: [kernel, host]
tags: [domain/memory-layout, symptom/perf-regression, mechanism/cache-thrashing, mechanism/cache-reuse, technique/evict-cache, technique/ab-compare, api/SetL2CacheHint, api/SetGlobalBuffer, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p52_l2_cache_hint.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p52_l2_cache_hint.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p74_selective_l2_cache_disable.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p74_selective_l2_cache_disable.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p61_l2_cache_optimization.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/l2_cache_hint_dtype_conditional.md
---

# SetL2CacheHint 按场景选方向：驱逐与超容量禁用，复用场景常驻，fp16/bf16 输入不得标 PERSISTENT

## 适用条件

- kernel 的 GM 访问已确认是瓶颈：多核争用同一批数据导致 L2 行反复失效，或数据量与 L2 容量的比例失衡引起性能抖动。默认 CACHE_MODE_NORMAL 是写分配，输出行会填入 L2 挤出近驻留的输入行。
- API 机制在 950（arch3510，CANN 9.1.0）经 `kernel_tensor.h` 的 `GlobalTensor::SetL2CacheHint(CacheMode)` 确认，并有 ABBA 配对实测；共享权重与 KV 场景的结论来自 a2 平台的策略素材，收益数字多为预期值。
- 不覆盖 host 侧缓存配置与片上 L1/UB 布局优化。

## 要点

**先判断场景，方向相反。** 同一个 hint 接口服务三类场景，选错方向会变慢：

| 场景 | 判别信号 | hint 动作 |
| --- | --- | --- |
| 多核加载同一份权重（如 blockDimM==1 的逐核广播） | L2 行被多核反复驱逐，有效带宽下降 | 对该 GM 缓冲禁用 L2，直接走 DDR |
| KV cache 推理，数据总量远超 L2（约 1.2 倍容量以上） | 长序列下性能抖动，cache line 替换开销大 | host tiling 条件禁用，防抖动 |
| PageAttention 类跨 launch 复用 KV | KV 每次都从 GM 读，无缓存命中 | 开启 L2（`l2CacheOffFlag = false`），KV 驻留缓存 |

**多核驱逐场景：对共享权重禁用。** 预期带宽提升 15-25%（预期值，非实测）。小数据量禁用后依赖 DDR 带宽，可能反而变慢，需按数据量是否超过 L2 容量条件化：

```cpp
if (blockDimM == 1) {
    weightGmLocal.SetL2CacheHint(CacheMode::CACHE_MODE_DISABLE);
}
```

**KV 超容量场景：host 端按 layout 与数据量判定。** 禁用后所有 DMA 走 DDR 到 L1，短序列会损失 L2 命中收益，条件判断要区分长短序列：

```cpp
bool GetL2CacheOffFlag() {
    if (kvLayout == BNSD || kvLayout == BnNBsD) {
        return true;  // 连续访存不需要 L2 预取
    }
    uint64_t kvDataSize = batchSize * kvHeadNum * seqLen * headDim * sizeof(half);
    if (kvDataSize > L2_CAPACITY * 1.2) {
        return true;  // 超过 L2 容量 1.2 倍，禁用防抖动
    }
    return false;
}
```

**复用场景反向：开启 L2。** PageAttention 场景下关闭双页表让 KV 进入 L2，后续访问命中缓存，单次数字为 250us 降到 210us，约 16%。它与前两类方向相反，成立条件是数据被跨次访问复用且总量能被 L2 容住。

**950 上的写法：Init 里按 dtype 条件化。** hint 打在 kernel `Init()` 的 GM buffer 设置处（`SetGlobalBuffer` 调用之后），不改 tiling、队列、同步与数值路径。底层经 L2CacheAlter 以地址 bit60-62 编码：CACHE_MODE_NORMAL（0b000）、PERSISTENT（0b010）、DISABLE（0b100）：

```cpp
// 四个 SetGlobalBuffer 之后
yGM_.SetL2CacheHint<WRITE>(CacheMode::CACHE_MODE_DISABLE);   // 输出写旁路，所有 dtype
if constexpr (IsSameType<dataType, float>::value) {
    xGM_.SetL2CacheHint<READ>(CacheMode::CACHE_MODE_PERSISTENT);  // 仅 fp32 输入
}
```

**收益归属要按 dtype 分别核对。** 一个 elementwise 算子（fp32 读集 201MB、fp16/bf16 读集 100.7MB，aiv_mte2 主导）上的隔离结果：单做输出写旁路只降 2.0%；dtype 条件化组合降 6.6%，进入同 shape ABBA 配对后 geomean 42.137us 降到 39.241us（1.0738 倍），其中 fp32 侧降 17.7%，fp16/bf16 侧约降 1%。机制拆解：写旁路使 fp32 的 mte3 从 22.5us 降到 13.4us，fp32 输入 PERSISTENT 使 mte2 从 77.6us 降到 66.6us。

**负边界：PERSISTENT 不是普适的。** fp16/bf16 输入标 PERSISTENT 会把约 100.7MB 的近驻留读集打穿，有效读带宽从 4.56 TB/s 掉到 2.87 TB/s，合并策略整体回退 18.4% geomean。fp16/bf16 输入一律保持 CACHE_MODE_NORMAL，PERSISTENT 只给读集能被 L2 容住的 fp32 实例。

**验收与回滚。** 收益依赖 L2 状态：实测场景对同一批张量重复 launch、跨迭代存在输入复用，部署场景没有这种复用时 PERSISTENT 侧收益缩水。用同 shape ABBA 配对加外层 msprof device Task Duration 验收；回滚信号：mte2 相关均值变化小于 1%（噪声级）或出现超过 2% 的回归，fp32 侧收益消失或反转。

## 验证与边界

- 实测：950（arch3510，CANN 9.1.0）elementwise 算子，dtype 条件化组合 1.0738 倍，结论基于 2 对 ABBA 配对，精度 20/20；机制经三轮隔离拆解。
- 15-25%（多核驱逐）与 16%（PageAttention 复用）是策略素材上的预期或单次数值，来源未附实测细节，采纳前自行 A/B。
- DISABLE 位在 MTE3 写通道上是否等价于 no-allocate、PERSISTENT 标记跨 launch 的保持语义，来源列为未知，换后端版本后先实测闭环。
- CacheMode 的 bit60-62 编码来自 CANN 9.1.0 头文件（kernel_utils_macros.h），换版本先核对。
- 禁用 L2 的失效条件：小数据量（依赖 DDR 带宽反而变慢）、短序列（损失 L2 命中）、DDR 带宽本身不足。

## 来源与关联

- 来源：p52_l2_cache_hint.md 与 p52_l2_cache_hint.md 卡片（`contrib/ascendc/runbooks/performance/`、`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持多核驱逐禁用方向与写法；p74_selective_l2_cache_disable.md 与同名卡片（同目录），支持 KV 超容量的 host 条件禁用；p61_l2_cache_optimization.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持复用场景开启 L2 的反向结论；l2_cache_hint_dtype_conditional.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 950 上的 dtype 条件化写法、收益归属与 PERSISTENT 负边界。
- 测量纪律与噪声地板见 [A/B 测量纪律](../profiling/ab-measurement-discipline.md)；带宽读数口径见 [带宽口径](../profiling/bandwidth-metrics-caliber.md)。
- 片上存储层次的全景见 [片上存储复用层次](onchip-memory-reuse-hierarchy.md)。
