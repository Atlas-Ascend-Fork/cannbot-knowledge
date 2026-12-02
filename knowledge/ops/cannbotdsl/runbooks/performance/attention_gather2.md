---
type: Runbook
title: 双方都已成对 gather 时，怎样继续诊断稀疏 KV 搬运开销？
description: paired gather 已存在时，先验证索引顺序与搬运布局，再检查发射和等待开销；源码接口相同不代表等时延。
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

# 双方都已成对 gather 时，怎样继续诊断稀疏 KV 搬运开销？

## 症状、范围与诊断入口

paired gather 已存在时，先验证索引顺序与搬运布局，再检查发射和等待开销；源码接口相同不代表等时延。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：双方都已成对 gather 时，怎样继续诊断稀疏 KV 搬运开销？

Answer：先核对生成代码，避免把已经存在的优化重复列为方案。FlashMLA run_issue_kv_gather 使用 n_burst=2，一条 MTE2 指令搬两个 token，offset 与 stride 来自预处理 UB；DSL copy_in_kv_rows 也把两个源行交给 mem_copy，并对索引排序。新的机会应针对仍在关键路径上的地址计算、DMA 发射、队列等待或布局转换。把地址预处理前移或向量化可减少 scalar 工作，但会增加暂存、同步与启动成本，需完整调用实测。

适用范围：Ascend 950，合法有效索引的 token sparse gather；两份当前实现均已有配对搬运。

成本与失效边界：配对排序后必须保持 QK/PV 和 mask 的一致对应；奇数尾部、无效索引及分页跨界需保留处理。只看到 Python tuple 不能证明最终 DMA 指令数量。

验证方法：对照生成的 AscendC/指令、MTE2 活动与 scalar 等待，并以原协议比较完整算子。来源文档关于队列深度的说明尚非本次微基准复测。

证据状态：source_observed。未完成本次同协议 profiling 因果验证。

源码定位（固定 revision、SHA 及发布路径见下方原始记录索引）：

- `FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h`
- `cannbot-dsl/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py`
- `FlashMLA/docs/20260930-ascend-prefill-deep-dive-zh.md`

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **3 次**（adopted 2 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-gather2`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md)
