---
title: 标量流水占比最高：循环内 GetValue 改批量预载或 Gather 广播，入口标量面瘦身
summary: SIMD kernel 数据面贴顶而标量流水占比最高时，瓶颈在标量面：GlobalTensor 的 GetValue 读 GM 每次约 100 周期，顺序访问改 UB 批量预载，逐 token 广播改全零偏移表 Gather；入口的 tiling 逐字节复制改字粒度有界复制，装载宽度不超过 4 字节。
use_when:
  - msprof 里 aiv_scalar 或 aic_scalar 排第一，mte 与 vec 的绝对时间不再下降
  - 循环体里写着 indexGm.GetValue(i) 这类逐元素 GM 标量读，还要配 MTE2_S 事件
  - 逐 token 取标量后 Muls 广播，每读一次标量就配一对 SetFlag/WaitFlag
  - Init 里把整个 tiling 结构体从 GM 逐字节标量复制进 kernel
platforms: [950, 310p]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/compute-vector, domain/profiling, symptom/perf-regression, mechanism/scalar-bound, mechanism/launch-overhead, technique/batch-copy, technique/vectorize-scalar, api/GetValue, api/Gather, api/Muls, api/DataCopyPad, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p29_batch_preload_cache_eliminating_scalar_gm_read_b.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/hot_loop_getvalue_zero_offset_gather_broadcast.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/kernel_init_metadata_diet.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/control_plane_dequeuing_and_batched_poll.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/mechanisms/api_usage.md
---

# 标量流水占比最高：循环内 GetValue 改批量预载或 Gather 广播，入口标量面瘦身

## 适用条件

- SIMD 向量 kernel 的性能问题：数据面（vec、mte、mac）绝对时间已贴顶，标量流水成为占比最高或增长最快的项。判别靠 msprof 流水占比，处理手段落在 kernel 循环体与 Init/entry 的标量面，兼及 host 侧建表与 tiling 字段。
- 平台与版本：单次 GM 标量读约 100 周期与批量预载配方来自 Ascend 950 的观测；全零偏移表 Gather 广播在 310P（Ascend310P3，CANN 9.1.0，另有一条 9.0.0 的归约结果广播应用）验证；入口元数据瘦身与控制面削减在 Ascend 950 实测，来源未注明 CANN 版本号。
- 不覆盖结果错误与崩溃类问题。标量参与分支控制（if/while 条件）的热循环无法改成向量广播，只能按每 launch 低频读取设计；SIMT 直访 GM 的写法见关联卡。

## 要点

**先确认标量面是节拍源。** msprof 显示 scalar 流水占比排第一、vec 与 mte 的绝对时间不再下降时，瓶颈在标量面；一个反向算子实测 scalar 占 42%，主要来自循环内的 GetValue GM 读。scalar 占比超过 90% 且 vec、mte 都低时，主导因素多半是指针运算与分支，先查地址计算。Task Duration 减去最大流水项后仍占 30% 以上，说明数据量太小或核数太多，先减核。再用静态搜索定位写法：

```bash
grep -n "GetValue\|SetValue" <kernel>.cpp   # 命中落在 tile 循环体内的是改写对象
```

循环内逐元素读与每 launch 少量低频读要区分开：读张量尾部几项这类低频读不在改写范围，逐 token、逐元素读才是。

**区分两种 GetValue。** GlobalTensor 的 GetValue 直接读 GM，单次约 100 周期；LocalTensor 的 GetValue 从 UB 取标量，约 1 周期。循环里逐元素读 GM 的解法是把数据整块搬进 UB 再按下标取。

**顺序访问改批量预载。** 循环按递增下标读 index、weight、offset 这类小标量时，miss 时整块搬进 UB 缓存：

```cpp
static constexpr uint32_t CACHE_SIZE = 1024;
pipe_.InitBuffer(idxCacheBuf_, CACHE_SIZE * sizeof(int32_t));

__aicore__ inline int32_t GetIndexCached(int64_t idx, int64_t endIdx) {
  if (idx >= idxCacheBase_ + idxCacheLen_) {
    uint32_t copyLen = min(endIdx - idx, CACHE_SIZE);
    DataCopyPad(cache, indexGm_[idx], {1, copyLen * sizeof(int32_t), 0, 0}, padNone);
    idxCacheBase_ = idx; idxCacheLen_ = copyLen;
    event_t ev = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::MTE2_S));
    SetFlag<HardEvent::MTE2_S>(ev);
    WaitFlag<HardEvent::MTE2_S>(ev);
  }
  return cache.GetValue(idx - idxCacheBase_);  // UB 命中约 1 周期
}
```

一批 1024 个元素一次 DMA 摊到每元素约 0.1 周期。命中率取决于循环访问的下标是否落在同一缓存块；访问下标必须递增，间接索引这类非递增访问不适用。CACHE_SIZE 取 1024 是经验值，过大浪费 UB、过小抬高 miss 频率，按 UB 余量与 top_k 调整。

**逐 token 广播改 Gather 向量广播。** 整条向量乘同一个标量写成循环内 GetValue 取标量再 Muls 时，每次读都要配一对 MTE2 到标量的事件，热循环每轮卡在标量可见性上。改法：host 预先下发一张全零偏移表，核内用 Gather 取整条同值向量，再用 Mul：

```cpp
Gather(egV, egT, tabZ, static_cast<uint32_t>(tt * 4), VK);  // srcBaseOffset 单位是字节
Mul(state, state, egV, VK);
```

偏移表逐 lane 为 0、基址按 token 步进；srcBaseOffset 写 `tt * 4` 而不是 `tt`，因为单位是字节。launch 参数恒定的标量保留 Muls 即可，按 token 变化的才需要广播。归约结果的整行广播走同一配方：ReduceMax 结果写到 32B 对齐的 slot（每 8 个 float 一个），再用零偏移表按 slot 起点 `t*8*4` 字节广播，替代 GetValue 加 Duplicate。

三个边界：偏移表必须是 host 侧常量且与 UB 装载长度一致，srcBaseOffset 超出已装载范围会读到相邻 tile；标量参与分支控制时无法这样替代；全零偏移表语义是广播标量，恒等字节表语义是复制向量，混用数值错但不报错，实测过约 6% 的分母偏差。

**收益方向要看清。** 310P 上同一算子成对实测，改成 Gather 广播后几何平均为改造前的 0.93 倍，略慢：每 token 多出的一次 Gather 是纯向量开销，这条改写的直接收益是去掉逐元素标量读与配套事件。另一算子与行批处理叠加观测到 +44.2%，未拆单变量，不能当作广播本身的收益。

**入口标量面瘦身。** kernel Init 每核每 launch 从 GM 逐字节标量复制整个 tiling 结构体时，复制载荷按各 kernel 实际消费的字段裁剪：

| 手段 | 做法 |
| --- | --- |
| 有界字粒度复制 | 按 offsetof 定字节上限，改 uint32 字循环；实测 828B 全量复制收缩到 16B 与 60B 两档，52 次逐字节装载换成 13×uint32 |
| host 预计算 | kernel 片上重算的派生量改由 host 用同一公式算好写进 tiling |
| 片上同式重导出 | 可由已装载字段决定的表在片上用与 host 逐字相同的表达式推导，删掉逐元素 GM 表装载循环 |
| tiling POD 块搬 | 几十次标量读改一到两笔 MTE2 块搬进 TBuf 再读字段，只在 AIV 侧可行 |
| 入口代码收缩 | 模板扇出收敛，实测 emission 链 28 条收到 4 条，短 case icache_miss 0.168 降到 0.003 |

两条硬约束。其一，plain `__gm__` 标量装载宽度不超过 4 字节：8B 装载形态实测精度 0/20，kernel 静默提前退出，表观的 -64% 是工作被跳过的假象。其二，片上重导出的表达式与 host 逐字一致，简化 ceil 或 `max(ew-sw, 1)` 一类公式会在部分 shape 上破坏逐位一致。AIC 核没有可用的 MTE2 GM 到 UB 通路，AIC 侧尝试块搬会在 Init 阶段 aicore timeout，AIC 侧保持标量拷贝。

**队列簿记与轮询也是标量面。** 稳态内层循环每轮固定次数的 AllocTensor/EnQue/DeQue/FreeTensor（实测一个内核每轮 10 次）换成循环前预分配的槽位视图加最小显式 set/wait flag，定序语义逐对保留、预取时序不动；逐 flag 顺序轮询改 32B 块批量轮询，一次读 8 个 flag 加位掩码判定，尾批单独处理，保留 write-once、有界等待与生产侧 dcci 可见性契约。收益归因看两条：scalar 绝对占用下降，且 mte2、mac 绝对时间不变。

**通用削减手段。** 缩小 TilingData、循环不变量外提（外提前逐字段确认作用域，误提会改数据地址或尾段长度）、TPipe 对象外置避免核内初始化、常量标量改 Muls 或广播、地址计算简化，都是低风险的标量面削减。数据量小时减少核数也省固定开销，方向与切核不足时增核相反，按瓶颈判定二选一。

## 验证与边界

- 实测（Ascend 950）：eluadaptiveavgpool3d 入口瘦身后 geomean 8.859 降到 2.830us（3.13 倍），继续削 Init 重算再得 1.15 倍；avgpool1d 仅 1.03 倍，零工作探针证明每 launch 约 8.7us 的固定截距大部分落在 launch 机制内，代码镜像瘦身在这类形态的上界就是约 1.03 倍。控制面槽位化在两个算子实测 1.14 倍（aic_scalar 绝对占用降 59%）与 1.03 倍。
- 实测（310P，CANN 9.1.0）：Gather 广播后精度与改造前逐位一致，双跑位级一致；时延 0.93 倍，略慢。约 100 周期的 GM 标量读开销出自 Ascend 950 的观测记录。
- 标量削减六法与 30% 头开销占比出自机制整理，未附逐条实测数字。
- 失效与回退条件：访问下标非递增；被裁掉的 tiling 字段后来又被消费，会读到未初始化字段，须同步抬高该调用点的字节上限；改后 scalar 占比不降，或 mte2、mac 绝对时间跟着变，说明收益无法归因到标量面；性能停在约 1.0 倍说明固定成本不在代码镜像内。

## 来源与关联

- 来源：p_p29_batch_preload_cache_eliminating_scalar_gm_read_b.md（`ops/ascendc/optimizations/`），支持约 100 周期读开销、批量预载配方与命中率条件；hot_loop_getvalue_zero_offset_gather_broadcast.md（`ops/ascendc/runbooks/performance/`），支持全零偏移表 Gather 广播、0.93 倍实测与表语义边界；kernel_init_metadata_diet.md、control_plane_dequeuing_and_batched_poll.md（`ops/ascendc/optimizations/ascendc_performance_strategy/`），支持入口瘦身手段、4 字节装载宽度与控制面削减；api_usage.md（`ops/ascendc/optimizations/opstune/mechanisms/`），支持判别阈值与通用削减手段。
- 标量读进 UB 后的同步规则见[标量读 GM 的同步规则](../../implementation/sync-and-pipeline/scalar-read-dma-sync.md)。
- scalar 流水的分层诊断见 [SIMD 退化为标量的诊断](../profiling/scalar-rmw-latency-diagnosis.md)。
- 指令吞吐分级见[向量指令吞吐相差约 16 倍](vec-instruction-throughput-tiers.md)。
