---
type: Runbook
title: 为什么流水阶段齐全仍可能让 Cube 空等？
description: 流水等待偏高时，检查 scalar 发射、DMA 与 Cube/Vector 依赖顺序；调整等待必须保留 buffer 所有权和首末行为。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md
  role: evidence
created_at: '2026-11-30T11:56:32Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 为什么流水阶段齐全仍可能让 Cube 空等？

## 症状、范围与诊断入口

流水等待偏高时，检查 scalar 发射、DMA 与 Cube/Vector 依赖顺序；调整等待必须保留 buffer 所有权和首末行为。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：为什么流水阶段齐全仍可能让 Cube 空等？

Answer：流水不仅由 buffer 数量决定，还取决于 scalar 发射顺序及依赖。FlashMLA 的 systolic_arr_activate 在预取、ND2NZ、softmax、输出更新之间错开阶段；当 index VF 刚发起时，会先发布另一个已就绪的 rescale 信号再等待 gather 参数，源码说明这样避免 scalar 等待 index 计算拖住 Cube。DSL N64 也有显式 delay slots 与 RingBuffer。对比应恢复各阶段的生产/消费、buffer 释放和首尾 drain，再用 trace 确认真正空泡。

适用范围：多 engine、跨 tile 的 Ascend 950 attention 流水；具体 offset 是该实现的结果，不是通用固定参数。

成本与失效边界：盲目扩大 ring 或移动 wait 可能增加 UB/L1 占用、延长启动/排空，或导致读到尚未完成的 slot。小 query 的结论不能直接外推稳态吞吐。

验证方法：建立事件依赖图和容量核验，读取同 case 的流水图；验证同步、尾块和跨请求复用，再比较总调用而非单阶段耗时。

证据状态：source_observed。未完成本次同协议 profiling 因果验证。

源码定位（固定 revision、SHA 及发布路径见下方原始记录索引）：

- `FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h`
- `cannbot-dsl/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py`
- `FlashMLA/docs/20260930-ascend-prefill-deep-dive-zh.md`

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **9 次**（adopted 3 / rejected 0 / background 6），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-pipeline-issue-order`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md)
