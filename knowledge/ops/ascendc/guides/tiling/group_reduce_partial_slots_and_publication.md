---
type: Guide
title: Group Reduce 跨核部分结果的槽距与交接
description: 从每个部分结果的写者与寻址公式求 workspace 容量，检查归约分段、完成信号及最终写者。
tags:
- task.design
- topic.compute.reduction
- topic.implementation.tiling
- topic.memory
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/reduction/patterns.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/vector-recipes.md
created_at: '2026-11-27T01:56:27Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# Group Reduce 跨核部分结果的槽距与交接

以下推导适用于有独立写者、可合并状态和阶段交接的实现。实际同步原语及可见范围须由目标平台保证。

独立输出域很少且单域 R 很长时，可比较按输出分核与跨核拆 R 的成本。以 `M` 个独立输出域各拆成 `S` 个非空片为例，第一阶段有 `M*S` 个 partial，最终仍有 `M` 个结果。Host 为每片指定唯一的 `(outputId,splitId)` 与有效 `[rBegin,rEnd)`，每域诸片合起来恰好覆盖完整 R。一个核在本地循环处理多个片时仍需按最终读者的实际寻址方式组织结果。[核内分段的容量与尾长](ar_full_row_capacity_and_column_tail.md)

## 从读写地址求 workspace

设每个独立写者发表一组 `n` 个保留列的部分结果，列内有两项 int32 状态，布局要求每个槽起点按 `a` 字节对齐。对于从对齐基址开始、每个写者独占等长槽的布局，

```text
payloadBytes = n * 2 * sizeof(int32)
slotStride   = align_up(payloadBytes, a)
slotOffset(p) = p * slotStride
workspaceBytes = slotCount * slotStride
```

来源中的具体协议为 `coreNum*align_up(outAAlign*2*sizeof(int32),256)`。它假设一核一个槽。核可处理多个独立 partial 时，按仍需由下游读取的逻辑槽数建立映射；重用同一物理槽须等上次消费者结束。多字段分区、不同 dtype、workspace 子区前缀或二级归并还要按各自真实起点和跨度累计。[已有 fallback 的分组与容量反例](../reductions/reduction_fallback_capacity_units_and_group_workspace.md)

**逐槽对齐反例。** 取 `n=8,a=256,slotCount=3`，每槽有效 64 B。三位写者从 0、256、512 B 写入，预留等距槽共 768 B。把整批有效字节合起来向上取整只得到 `align_up(3*64,256)=256 B`，第三个写者会从分配区之外开始写。若某个独立实现按更紧凑的布局发布结果，应重新证明每个起点满足该搬运 API，并让消费者采用同一组偏移。

## 发布、合并和输出

| 阶段 | 可验证的约定 |
| --- | --- |
| 局部 | Sum 保存段和，Max 保存段极值；带索引的极值保存全局位置，Welford 保存 `(count,mean,M2)`。有尾片时 mean 的分母采用实际 count。无贡献槽位采用合同认可的空状态或从有效列表排除。 |
| 发布 | 生产者完成 partial 的 GM 写入后，参与者按目标执行模型完成跨核可见性与阶段交接。可用支持的同核群同步，或由有序的下一次 kernel 启动承接。参与全局屏障的核均须到达协议要求的位置。 |
| 最终 | 每个输出域的归并者按同一分片表读所有有效槽，按选定合并律及精度合同产生结果。若下游还需用统计对原数据归一化，还要安排输出阶段和原数据的保留或重读。 |

全轴连续归约是 `M=1` 的特例。显式合并可由唯一写者遍历全部 partial，确定性合同还约束分区和归并树。使用原子加的路径需确认操作与类型支持、在所有贡献前完成目标初始化，并在后续消费前等各写入可见。全局 Max、索引或多量统计须按其合并合同选实现。比较这两条路径时，把额外 GM 写读、同步、阶段启动和尾波计入。[私有 workspace 与固定顺序归并](../reductions/deterministic_workspace_merge.md)

## 尾片变化时验证状态合并

用片长 4 切一行 5 项 `[2,2,2,2,8]`，两片的 `(sum,count)` 分别为 `(8,4)` 与 `(8,1)`，全行均值是 `16/5`。对两个局部均值直接取平均会得到 5。对 RMSNorm，若第一遍累加的是平方和，合并所有平方和与真实元素数后才计算 `rsqrt(sum_sq/count+eps)`。对方差使用[现有 Welford 状态合并](../reductions/custom_reduction_tree_work_and_welford_counts.md)并保持有效 count。测试中让短片值与整片明显不同，可区分重复消费、漏掉末片和错误分母。另设一例没有贡献的已启动核，核对该核按实际同步协议到达交接位置且不读取越界槽。
