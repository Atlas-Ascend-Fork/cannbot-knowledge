---
title: scatter 累加四件事：SetAtomicAdd 契约、GM 清零、低精度升 fp32、排序减原子
summary: 散写累加类算子的契约与改法：SetAtomicAdd 是通路状态开关，累加段结束必须 DisableDmaAtomic；GM 不自动清零，从零求和与累加已有结果两种语义分开处理；fp16/bf16 直接原子累加按存储 dtype 逐次舍入不达标，须 fp32 工作区一次舍回；高 fan-in 用排序加寄存器累加把原子数降到唯一目标数。950 实测单核逐元素 RMW 每元素 149 到 355 ns。
use_when:
  - 写 GM 前调了 SetAtomicAdd，后面的普通 DataCopy 结果莫名翻倍
  - scatter-add 的实测耗时随 update 数线性增长，每元素折算几百纳秒
  - fp16 输出走原子累加，重复索引多时精度比对不过
  - profiling 里 aiv_vec_ratio 接近 1.0 而 HBM 利用率不到 1%
platforms: [a2, a3, 950]
exec_model: [simd, simt]
scope: [kernel, cross-core]
tags: [domain/data-movement, domain/synchronization, mechanism/pipe-dependency, mechanism/accumulator-precision, mechanism/scalar-bound, api/SetAtomicAdd, api/DisableDmaAtomic, api/DataCopy, api/DataCopyPad, api/SyncAll, api/atomicAdd, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/scatter_scalar_rmw_per_element_latency.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/vector/atomic_gm_writeback_event_contract.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/mte3_atomic_scatter_add.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/low_precision_atomic_accumulation_precision_loss.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p21_scatter_add_sort_register_accumulation_reduce_at.md
---

# scatter 累加四件事：SetAtomicAdd 契约、GM 清零、低精度升 fp32、排序减原子

## 适用条件

- 散写累加类算子（scatter-add、UnsortedSegmentSum、split-K 聚合、梯度 scatter）的实现与调优。原子通路契约按官方 API 语义与 CANN 内核源码整理，覆盖 950、a2、a3（通路差异见要点）；全部性能数字来自 950（CANN 9.1.0）实测。
- 不覆盖 mul、max、min 等非加法原子；确定性有硬要求的取舍见来源与关联的确定性归约卡。

## 要点

**先折算每元素时延，判别瓶颈在哪条路径。** 取设备侧 AiCore 任务时长（profiling 表的 `<Op>_AiCore` Avg，或采集结果的 op_perf_us 字段），不要用 host 侧 aclnn API 时长（api_perf_us），异步 launch 下后者可远小于前者。每元素 ns = AiCore 时长 × 1000 / prod(indices.shape)。

| 每元素时延特征 | 结论 |
| --- | --- |
| 数百 ns 且随 update 数线性增长 | 标量逐元素读改写主导（单核串行 RMW） |
| 1 ns 以内、随字节数增长 | 接近搬运带宽 bound |
| 与 update 数无关、随 data 体量增长 | data 全量拷贝主导 |

950（CANN 9.1.0）实测签名：5 条 shape 每元素 149 到 355 ns；两条同路径 shape 的 update 数 4:1，总时延比 3.99:1，每元素 355 与 356 ns 几乎相等。相对按向量化带宽 roofline 估的理论目标慢 65 倍到 2.1 万倍，说明目标口径偏乐观；别拿 roofline 当散写算子的达标线。归因依据是每元素折算加线性性对照，该采集路径下 msprof 逐 pipe 占比不产出。

**SetAtomicAdd 的五条契约。**

1. 通路状态开关：官方语义是对后续所有搬出到 GM 的数据开启原子累加，影响后续全部 UB/L0C 到 GM 搬出直至关闭。累加段结束必须 `DisableDmaAtomic()`（旧名 SetAtomicNone 已更名，源码样例两个名字都有）；泄漏后普通 `DataCopy` 全部变成累加写，无报错的静默数据错误。
2. 模板参数即数据类型（已集成 SetAtomicType 功能），类型与实际搬运 dtype 不一致时累加语义错乱。原子加白名单没有 int64，模板代码必须用 if constexpr 在编译期消隐不支持的 dtype，不能只靠运行期条件。
3. 原子开关不提供流水依赖，开原子前按数据生产流水建立事件对：V 计算生成数据用 V_MTE3，MTE2 搬入用 MTE2_MTE3；否则等待期间乱序进入的搬出落入累加段。
4. GM 不自动清零。从零求和语义必须在首个累加前完成清零（host 预清零或首个写入者清）；累加到已有结果（梯度累加、跨阶段部分和）则保留初值、不得清零。两种语义由算法决定，接口不代判。
5. 原子只解决多核同时写同一地址的丢失更新；写后读的跨核可见性仍需 `SyncAll` 或跨核事件，漏同步时原子写出完整但读核可能读到旧值。通路边界：950 支持 UB/L0C 到 GM，a2 与 a3 额外含 L1 到 GM。

```cpp
event_t ev = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::V_MTE3));
SetFlag<HardEvent::V_MTE3>(ev);
WaitFlag<HardEvent::V_MTE3>(ev);
SetAtomicAdd<float>();
DataCopy(gmOut[base], ubResult, len);   // 搬出即原子累加，不再读目标旧值
DisableDmaAtomic();
```

机制收益（950 实测）：消掉目标值读（流量减半）与逐行事件，同步降为每 tile 一次 MTE3 到 MTE2 排空，前置契约是输出预置 0。UnsortedSegmentSum 的 fp32/int32 用例 13.6 到 16.3 倍；Scatter fp32-add 单 case 1543.6→26.4us（58.4 倍）。

**低精度累加必须升 fp32。** fp16/bf16 直接 SetAtomicAdd 会按存储 dtype 在每次更新后舍入，误差随更新次数、动态范围和归并顺序累积，即使每段仅 1 到 2 次累加也常不达标。改法：UB 局部或 GM fp32 工作区累加，更新地址映射不变，所有更新完成并可见后只在最终输出阶段转换回低精度 dtype。例外：最坏输入下已证明低精度满足精度契约，或硬件原子内部精度更高。fp32 工作区的容量、初始化成本、写后可见性与最终转换开销都要计入端到端。

**减少原子数：排序加寄存器累加。** SIMT 实现里每边一次 `atomicAdd`、高 fan-in 时原子串行成为瓶颈，`aiv_vec_ratio=1.0` 而 HBM 利用率不到 1% 是判别签名。把边按目标预排序使同目标连续，寄存器累加到目标切换时才发一次 `atomicAdd`，原子数从边数降到唯一目标数，平均 fan-in 100 时约 100 倍。950 实测：pooling backward 100.53→14.53ms（降 86%），forward 15.66→11.29ms（降 28%）。三条细节：float 寄存器累加顺序与逐边原子不同，实测 61/61 在 atol 内；维度超过 128 时每线程剩余的索引线程太少反而变慢，回退模板排序加小块方案；多维累加的循环必须索引在外、embedding 在内，反过来会重复发原子并多读索引数组。排序是一次性预处理（host std::sort 1147ms，NPU counting sort 405ms），图结构不变时无需重排。

**单核串行 RMW 是确定性路线的已知代价。** 重复索引聚合要确定性时，单核逐元素"MTE2 经 `DataCopyPad` 读目标旧值、S 管标量归约、MTE3 写回"夹显式事件同步的每元素数百 ns 是设计代价，归因时当已知代价而非实现失误；改原子或分桶去重会失去确定性，按确定性合同裁决。

**验证方式。** 双核同地址累加对拍：GM 初值 0、核 A 加 2、核 B 加 3 应得 5（从零求和，须先清零）；初值 10 应得 15（累加已有结果，须保留初值）；两组都不能拿"清零与不清零结果一致"当判据。静态检查每个 SetAtomicAdd 之后、下一段普通 DataCopy 之前存在 DisableDmaAtomic。跨核读侧先 SyncAll 再取值。

## 验证与边界

- 实测（950，CANN 9.1.0）：原子散射的 13.6 到 16.3 倍与 58.4 倍两组数字；单核逐元素 RMW 的每元素 149 到 355 ns 及线性性对照；排序加寄存器累加的降 86% 与降 28%。低精度升 fp32 是机制结论（负边界类），未附具体算子实测数字。
- 每元素数百 ns 的签名限 950 与 CANN 9.1.0 单卡；其他芯片机制量级可迁移，具体数值未验证。kernel 混合向量化与标量路径时每元素折算失真，先按 shape 分组。
- 原子吞吐在高冲突（热点地址）分布下会降低，性能测量要分低冲突与高冲突两组。
- 排序加寄存器累加的前向收益依赖 fan-in 分布；维度 128 的回退阈值是实测归纳，换形状先复核。
- nan、inf 输入在原子路径的饱和与非饱和行为按所用 CANN 版本的原子操作边界值说明核对。

## 来源与关联

- 来源：scatter_scalar_rmw_per_element_latency.md（`ops/ascendc/runbooks/performance/`），支持每元素时延折算、三类判别与 RMW 签名；atomic_gm_writeback_event_contract.md（`ops/ascendc/guides/vector/`），支持 SetAtomicAdd 五条契约、事件骨架与验证方式；mte3_atomic_scatter_add.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持原子散射机制、白名单与收益；low_precision_atomic_accumulation_precision_loss.md（同目录），支持低精度升 fp32；p_p21_scatter_add_sort_register_accumulation_reduce_at.md（`ops/ascendc/optimizations/`），支持排序加寄存器累加及其细节与实测。
- 确定性要求下的多核归约形态见[确定性多核归约](deterministic-multi-core-reduction.md)；稀疏不规则输出下标量退化的诊断见[稀疏不规则输出下 SIMD 退化为标量的诊断](../../optimization/profiling/scalar-rmw-latency-diagnosis.md)；逐元素随机读的替代路线见[随机 gather 的逐元素 DMA 开销主导，改 SIMT 直访 GM](../../optimization/memory-and-cache/random-gather-simt-gm.md)；fp16/bf16 计算链升精度的通用做法见[半精度算子的升精度、计算、回退链](../../precision/conversion-and-rounding/low-prec-chain-fp32.md)。
