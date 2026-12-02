---
type: Runbook
title: 把稀疏 Gather 的成对索引排序从标量搬到 VF，是否一定能降低主核耗时？
description: SIMD 成对排序应保持索引语义并测完整主核；局部指令减少可能被其他成本抵消，保留所有正负样本。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/feature-evidence/samples_attention_sparse_flash_mla_sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/compile-initial/generated-mechanism-audit.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/all-performance-samples.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/net-gain-interpretation.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/boundary-validation.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/functional-validation.md
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 把稀疏 Gather 的成对索引排序从标量搬到 VF，是否一定能降低主核耗时？

## 症状、范围与诊断入口

SIMD 成对排序应保持索引语义并测完整主核；局部指令减少可能被其他成本抵消，保留所有正负样本。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：把稀疏 Gather 的成对索引排序从标量搬到 VF，是否一定能降低主核耗时？

Answer：不能仅凭标量比较指令减少判断收益。DAV_3510 的这次 N64 Sparse MLA 实验，在主核原有索引 RingBuffer 槽中，把 64 个 int32 索引按 uint32 重解释，用 deinterleave、min/max、interleave 完成 32 对独立排序；延迟执行的标量 Gather 读取已经排序的索引，保留原有 64 位地址计算和 DMA 目的位置。它没有新增索引表或修改 metadata，但新增 VF 发射，并让同一槽的资源链从 MTE2 写入经过 V 再交给 S 消费。新增指令、同步等待及其在关键路径上的位置必须一起计入成本。

适用边界：本候选只接入 DAV_3510、ORI、线性 KV、N64 的指定合法路径。完整 64 索引块的判定必须在生产者和延迟消费者两侧一致，使用实际 KV 长度与 valid_len 的较小值，再减去 tile 和 subblock 偏移。尾块、含 -1 的无效尾部、PA 物理页地址和 CMP 不能直接套用完整块的排序消费路径。本实现保留这些分支的原路径。无序索引、重复索引、actualKV 的 63/64/65 边界、TND 偏移及原地更新长度都需要数值验证，不能只测整齐的静态满块。

本次实测：Ascend950PR_9579，原版 a095097 与候选 d03eb146，9 个 BF16、H64、带 sink 的 Prefill case，每个版本各 3 个独立进程，同 case 同卡 ABBAAB；每个进程 20 次完整预热后选第 21 次主核 Task Duration。metadata 单列。54 个有效样本的全 case 中位数几何加速为 1.000409884 倍，3 例改善、6 例回退；Q1/K640 从 12.334 增至 13.108 μs。Q4096/KV32768 的原版样本为 930.280、1024.176、1105.440 μs，候选为 930.425、1103.350、952.526 μs，范围明显重叠。按冻结 median_v1 暂留这极小正增益，不代表已证实稳定的 0.041% 收益，也不支持把某个耗时差直接归因于单条 VF 或等待指令。原始样本全部保留，未按耗时删点或重测择优。

验证证据：生成代码确认同槽 MTE2→V→S→下一代 MTE2 的资源链；新增 VF 报告 3 个 VReg、1 个 PReg、0 B 局部 stack/arguments，整核标量 spill 没有暴露，不能写成零。9 例输出和 LSE 与原版逐元素完全相等，另有 39 次数值边界运行及 Q0 空输入覆盖；原版 8 例严格通过、1 例已知失败保持不恶化，没有修改 golden 或容差。

采用与重试规则：把这种转换作为需要实测的候选，而非已经成立的通用提速策略。进一步采用或精化前，应有新证据说明新增 VF/资源等待成本如何降低，或哪类合法输入的关键路径能受益，同时复验完整槽生命周期和全部回归 case。未查明的长 Q 波动保持未知；不能用低占用率、局部指令数量或单组中位数替代整核净收益分析。

证据状态：profile_verified 表示本次代码变换、数值验证和测量记录均可追溯；不表示机制的稳定性能收益已经得到因果证明。源码快照、编译审计、原始样本、终选及波动解释的绝对路径和 SHA 见 index.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **3 次**（adopted 3 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-simd-pair-sort-net-cost`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/effect-summary.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/feature-evidence/samples_attention_sparse_flash_mla_sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/compile-initial/generated-mechanism-audit.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/all-performance-samples.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/net-gain-interpretation.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/boundary-validation.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round1/functional-validation.md)
