---
title: 标量读 GM 数据的同步规则：kernel 自己搬的要 MTE2 到 S 的序，host 预写的不用
summary: GetValue、SetValue 和裸 __gm__ 指针读走标量管，DataCopy 落地走 MTE2 管；MTE2_V 事件只序到向量管，约束不了标量管。kernel 自己 DMA 进 UB 的数据被标量读消费前要建 MTE2 到 S 的跨管序；host 或前序算子写好、kernel 未对它做 DMA 的元数据直接读是安全的。
use_when:
  - DataCopy 搬入索引或元数据后立刻 GetValue，读到看似合理但错误的值，或读恒为 0
  - 据错误索引算出的 GM 偏移越界，设备静默挂死，无 fault 也无 507035
  - 输出全零或上一轮残留，拷贝终态经 D2H 导出核对却逐位正确
  - 拿不准索引张量要不要先搬进 UB 再读
platforms: [310p, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, domain/data-movement, symptom/wrong-result, symptom/hang, symptom/oob, mechanism/pipe-dependency, technique/probe, api/DataCopyPad, api/GetValue, api/PipeBarrier, api/SetFlag, api/WaitFlag]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ec_73_a_scalar_read_getvalue_raw_gm_deref_of_data_just_d.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_409_index_metadata_stable_at_kernel_launch_host_writ.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/scalar_metadata_table_needs_256b_copy_and_barrier.md
---

# 标量读 GM 数据的同步规则：kernel 自己搬的要 MTE2 到 S 的序，host 预写的不用

## 适用条件

- kernel 里 DMA 落地后的数据被标量侧消费的阶段：gather、scatter、采样、变形注意力、动态 shape 的元数据读取都属这一类。
- 两条实测线都在 310P：CANN 9.1.0 复现拷贝后标量读竞速并验证 PipeBarrier 生效，CANN 9.0.0 验证 host 预写元数据免栅栏（12/12 位相同）；950 一侧是 CANN 9.1.T500 的历史记录（MTE2_S 路线），本批未复验。其他代际未测。
- 只覆盖拷贝到标量读这个方向；标量写到拷贝的方向需要另一类事件，本卡不覆盖。纯向量消费、无标量读的链路不受这些约束。

## 要点

**先分清数据从哪来，再决定要不要栅栏。**

| 数据来源 | 标量读前需要什么 |
| --- | --- |
| host 写好或同一 stream 前序算子写好的 GM 元数据，kernel 未对它做 DMA | 不需要核内栅栏，裸 `__gm__` 指针读是安全的：launch 前生产者已完成，核内没有 DMA 可竞争（310P 实测 12/12 位相同） |
| kernel 自己 DataCopy 或 DataCopyPad 进 UB 再 GetValue | 必须建 MTE2 到 S 的跨管序：950 历史记录用 `HardEvent::MTE2_S` 的 SetFlag/WaitFlag，310P 实测生效的是 `PipeBarrier<PIPE_ALL>()` |
| 310P 上小标量表逐单元搬入后读 | 栅栏之外还有两条：每单元垫齐 256B 用 8 块整拷（单块 32B 拷贝在 310P 多次实测不落地），表总量落到 32KB 以上的常规大分配 |

拿不确定哪种情形时，安全默认是加栅栏。host 预写豁免只在 kernel 未对该缓冲做 DMA 时成立；一旦先搬进 UB，豁免失效。

**机制。** DataCopy 的落地在 MTE2 管，GetValue、SetValue 和裸 `__gm__` 读在标量管。`HardEvent::MTE2_V` 只建立 MTE2 到向量管的顺序，标量管不在覆盖范围内，标量读仍可与在途 DMA 竞速。310P 上的实测修法：

```cpp
DataCopy(metaUb, gmMeta[base], DataCopyParams(8, 1, 0, 0));
SetFlag<HardEvent::MTE2_V>(evM2);
WaitFlag<HardEvent::MTE2_V>(evM2);   // 覆盖向量消费者
PipeBarrier<PIPE_ALL>();             // 补标量管的序
int32_t len = metaUb.GetValue(7);    // 已有序
```

**用指纹探针分流三种成因。** 现象相同时成因可能完全不同，先取证再改代码：host 在表的未使用位写一个可识别魔数并落盘同一份 `.bin`；kernel 把实际读到的字段回写探针槽位，随数据 D2H 导出。三方比对：字段、指纹全空是拷贝没落地（粒度或分配问题）；字段和指纹都对而业务仍错，去查计算；字段是零而指纹在位，才是读序问题。只 dump 终态验证不出这类故障，终态永远是对的，必须留读的那一刻的值。

**不要给屏障定罪。** 实测中出现过两次把别的故障算到同步头上：加 `PipeBarrier<PIPE_ALL>` 后 kernel 异常终止，真因是零有效行时的越界写，屏障只是让偶发问题稳定暴露；换 `MTE2_S` 没修好就断定它无效，当时真正的拦路故障是拷贝不落地。两次都靠指纹探针分流后澄清。

## 验证与边界

- 310P、CANN 9.1.0：加 PIPE_ALL 前，拷贝终态逐位正确而业务按有效行数 0 走、输出全零或残留；加后同一单元读到正确长度、存储循环进入。单次观测，标量读早是行为级推断，无指令级取证。
- 310P、CANN 9.0.0：host 预写的 mask 与 indice 用裸 `__gm__` 读、无栅栏、无 DMA，12/12 位相同（max_abs_diff=0.0）。该豁免是 stream 序加每管 DMA 语义的逻辑推论，950 与 910 系列未复测，跨平台采用前先确认。
- 950 的 MTE2_S 路线来自 CANN 9.1.T500 的历史记录；MTE2_S 在 310P 是否足够未定，当时的实验与拷贝不落地混淆，要下结论需在拷贝确认落地的前提下重做干净 A/B。
- PIPE_ALL 每个单元排空一次流水线，单元数很多时的成本未量化，实测只在单元入口用一次。
- 换用前先确认拷贝确实落地：与拷贝不落地故障混在一起时，任何同步改动都修不好，也判不了谁的无效。

## 来源与关联

- 来源：ec_73_a_scalar_read_getvalue_raw_gm_deref_of_data_just_d.md（`ops/ascendc/runbooks/compilation/`），支持 MTE2_V 不序标量管的机制与两平台的修法；ol_409_index_metadata_stable_at_kernel_launch_host_writ.md（`ops/ascendc/runbooks/performance/`），支持 host 预写元数据的豁免与范围边界；scalar_metadata_table_needs_256b_copy_and_barrier.md（`ops/ascendc/runbooks/runtime/`），支持 256B 整拷、大分配与指纹探针分流。
- TBuf 流水上跨管序的显式事件模板见 [TBuf 流水必须用显式事件建跨管序](manual-tbuf-pipeline-explicit-events.md)。
- DataCopyPad 在 310P 上的替代决策见 [310P 没有 DataCopyPad 时的替代](../data-movement/datacopypad-fallback-replacement.md)。
- 探针末尾同步与 stream 同步的边界见 [kernel 末尾的 MTE2_S、MTE3_S 同步不可由 stream 同步代替](kernel-exit-sync-before-return.md)。
