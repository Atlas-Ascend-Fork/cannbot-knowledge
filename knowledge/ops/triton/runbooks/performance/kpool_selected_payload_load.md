---
type: Runbook
title: KPool Seed Tail Cache 按保留槽读取双平面载荷
description: KPool Seed Tail Cache 写槽稀疏时，比较预先筛选写槽和直接读取双平面载荷的开销。
tags: [task.optimization, topic.compute.indexing]
status: stable
sources:
- resource: https://github.com/XPU-Forces/mojo_opset/blob/99df20162c05b80381eddedfdc77296511fa56b8/mojo_opset/kernels/npu_a5_triton/kpool_seed_tail_cache.py
  role: primary
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/171
  role: evidence
created_at: '2026-12-08T13:06:21Z'
updated_at: '2026-12-09T03:00:14Z'
platforms: ['950']
---

# KPool Seed Tail Cache 按保留槽读取双平面载荷

## 任务特征

Ascend 950PR 上的 KPool seed-tail 根据有符号 slot 更新环形缓存的 K 和 Gate 两个平面，每行各有 128 个 BF16 元素。长输入中，连续许多 token 最终只留下少量行。父版已经屏蔽无效的尾缓存写回，但仍会先读入这些 token 的两个宽载荷。

## 从保留的写入行反推需要的载荷

沿原序列取当前及向后第 4 个 slot。对于该实现的 P=4 语义，当前槽有效，且后继越界、无效或已属于另一个 block，当前行才需要写回。跨 tile 仍从完整序列取得后继。在比较负哨兵后再做安全窄化，保留接口对被选目标唯一、非负槽在容量内及输入与缓存不别名的要求。

以下展示载入谓词。行标签 `block` 与 `ahead_block` 必须按本算子的槽位编码求出；其他算子应从自己的保留规则推导谓词。

```python
raw = tl.load(SLOT + rows, mask=rows < N, other=-1)
ahead = tl.load(SLOT + rows + 4, mask=rows + 4 < N, other=-1)
valid = ((raw >> (SLOT_BITS - 1)).to(tl.int32) == 0) & (rows < N)
ahead_valid = (ahead >> (SLOT_BITS - 1)).to(tl.int32) == 0
slot = tl.maximum(raw.to(tl.int32), 0)
ahead_slot = tl.maximum(ahead.to(tl.int32), 0)
block = slot >> RING_SHIFT if RING_SHIFT >= 0 else slot // RING
ahead_block = ahead_slot >> RING_SHIFT if RING_SHIFT >= 0 else ahead_slot // RING
selected = valid & ~(ahead_valid & (ahead_block == block))

# src covers one payload row per selected token.
key = tl.load(K + src, mask=selected[:, None], other=0)
gate = tl.load(Gate + src, mask=selected[:, None], other=0)
```

两个平面的写回都沿用同一组被选行。如果其他输出还消费被跳过的载荷，该消费路径仍须保留。先统计选中行数与总行数，再按输入长度、环长和选择密度观察单次 kernel 的设备时延。

## 实测观测

| 固定输入或分组 | 父版与候选对照 | 解释 |
| --- | ---: | --- |
| 38 例，未显式清 L2 | 几何加速 1.5891×，33 例变快 | 每例每侧取 40 个正式设备样本的中位数 |
| T≤2048 的 10 例 / 最长的 8 例 | 分别为 1.0608× / 3.5111× | 长短输入的选择密度与固定开销不同 |
| F20_R4，1,048,576 行选 512 行 | 848.776→216.159 µs | 两个正式半窗均加快 |
| F09_R16，8192 行选 2048 行 | 5.327→5.712 µs | 选得更密时筛选开销可能占优 |

## 验证信号

- （来源平台：Ascend 950PR；证据等级：artifact_verified）38 份原生设备 CSV 包含 3800 条记录，32 例在两个正式半窗都更快。另有每版 76 次完整状态逐比特校验。设备时延和模拟、HBM 字节计数应分别解释。[条目 17：逐例时延与状态校验记录](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324183)
- （来源平台：Ascend 950PR；证据等级：tool_observed）复测短环、带 padding 的较长环、全负 slot，每组更换两种初始缓存。父版及候选的两平面、未写槽、padding 和源输入均逐字节匹配参考。迁移到新布局时，还应覆盖最后四行和跨 tile 前瞻。
