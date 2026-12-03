---
type: Operator
title: SparseFlashMLA 复用与任务成本模型
description: 窗口查询合并、稀疏容量、sink 复用与 KV 分片的算子特有性能取舍。
tags:
- task.design
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/performance.md
  role: primary
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/development.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/validation.md
  role: supporting
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/sparse-flash-mla/pipeline.md
  role: supporting
created_at: '2026-10-23T02:44:15Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- a2
- a3
---

# SparseFlashMLA 复用与任务成本模型

## 由输入形态决定的候选

长 prefill、较少查询头时，合并相邻查询可复用窗口 KV；decode 应利用 batch 和头维任务，不能只按 batch 划分。
头分片提高任务数，也可能重复读取相同 KV。变长任务不能跨 batch 合并窗口，应按实际选择量平衡负载。
短 KV 下启动与同步开销可能占比较大，需测量确认，不能仅凭长度下结论。
KV 分片的额外临时结果与归并成本见[metadata](sparse_flash_mla_metadata.md#kv-分片与输出槽位)。

## 查询合并的收益与冗余计算

若并集处理宽度 N 不变且无查询填充，任务数 J 与 M 满足 `J*M=G*S`，扩大 T 不会自动减少矩阵乘法量；
主要收益来自 KV 读取复用和任务开销降低。N 随并集变大时还会增加无效矩阵区域。
以下计算只针对 B=1、单 KV 头、Lq=Lkv=S 的因果 SWA prefill，G 为该 KV 头对应的查询头数，
每任务含 T 个完整查询且 S 能被 T 整除。多 batch/多个 KV 头分别计算后求和；
decode、压缩或稀疏模式按实际选择量计算。按乘加对计 MAC，换成 FLOPs 时每个 MAC 按 2 个浮点操作计：

```text
有效 MAC = 2*G*D*Σ(t=0..S-1) min(t+1,W)
S>=W 时，求和 = S*W-W*(W-1)/2
稠密块计算 MAC = 2*J*M*N*D，J=S/T
```

前面的系数 2 来自 QK 和 PV 两次矩阵乘法。
例如 S=4096、G=4、D=512、W=128、T=32、N=192，有效 MAC 为 2,114,191,360，
稠密块 MAC 为 3,221,225,472，比例约 1.524；这是运算量推导，不是性能实测。

M=256 的候选若 H>=2 且 H 整除 256，取 T=256/H，窗口并集至多 255，可考虑 N=256；
H=1 时 T=256 的并集为 383，不能沿用同一 N。
增大 M 还会减少任务数并增加片上占用，必须与并行度一起判断。

## 数据搬运模型

在 Q/KV/P/O 为 FP16/BF16（2 字节）、score/输出分子为 FP32、P 按 p 个输出列块重复读取的特定数据流中，
每任务 GM 读写指令请求量可写作 `12MD+(10+2p)MN+4ND` 字节。
例如 M=128、N=192、D=512、p=2，为 1,523,712 字节。
该式只适用于上述物化和重复读取安排；它不是实际 HBM 流量，也不能证明带宽已达到上限。
相同逻辑数据多次读取可能命中缓存，实际带宽判断使用[通用瓶颈分析](../../../../../shared/guides/performance_bottleneck_analysis.md)。

## mask 与 sink 的共享关系

同一查询位置的可见 mask 可供其 H 个查询头复用；sink 按头区分，可跨该次调用的 batch/查询复用，但不能缓存成跨调用常量。
两个行分区每区 R 行时，局部行 r 的 sink 头为 `h0+(part*R+r) mod Hactual`。
例如 H=64、R=64 时两个分区对应同一组头；H=128、R=64 时分别对应不同的半组头。
使用所有头相同的 sink 会掩盖该映射错误，应有不同头不同值的用例。
逐头扫描全部行会引入 O(HR) 的重复工作，可以按行直接建立所属头，降为 O(R)。
查询有效性和 mask 的判断也可在同一查询的多个输出列块间复用。
