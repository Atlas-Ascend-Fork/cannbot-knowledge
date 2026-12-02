---
type: Runbook
title: 相同 attention 输出是否意味着 LSE 也能直接对拍？
description: sink 与 LSE 处理位置可能导致同名 attention 输出不等；先固定 logaddexp、空行、缩放和原精度标准。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/flash_mla/flash_mla_interface.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/test/attention/sparse_flash_mla/test_sparse_flash_mla.py
  role: evidence
created_at: '2026-11-30T11:56:33Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 相同 attention 输出是否意味着 LSE 也能直接对拍？

## 症状、范围与诊断入口

sink 与 LSE 处理位置可能导致同名 attention 输出不等；先固定 logaddexp、空行、缩放和原精度标准。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：相同 attention 输出是否意味着 LSE 也能直接对拍？

Answer：不能。当前 FlashMLA 的 get_final_lse_and_denorm_vf 先输出不含 sink 的 log-sum-exp，再只给输出归一化分母加 sink；DSL N64 的 online max/sum 从 sink 初始化，因此 LSE 包含 sink。对非空有效索引、有限 sink，可用稳定 logaddexp(FlashMLA_LSE, sink) 转成 DSL 口径。若目标要求同一统计输出，转换产生的设备工作也要计入完整调用；同时保留双方原始主 kernel 耗时，以免转换开销被误称为优化收益。

适用范围：固定两仓版本的 Ascend 950 BF16 prefill、非空有效 TopK、有限 sink。输出张量布局还需显式对齐。

成本与失效边界：FlashMLA 空行用 +inf LSE sentinel，不能无条件套 logaddexp。DSL 对 +inf sink 的原 golden 行为与 FlashMLA 不同，不能放宽阈值伪装语义交集。转换需要额外算子/调度；优先把统计口径与主输出比较分别说明。

验证方法：对每种实现按各自原合同验证原始 LSE，再按共同合同验证归一化后的统计；保存对应 kernel 清单、转换耗时与聚合边界。

证据状态：source_observed；这是源码语义核对，不是本机性能收益结论。

源码定位（固定 revision、SHA 及发布路径见下方原始记录索引）：

- `FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h`：get_final_lse_and_denorm_vf，751–762。
- `FlashMLA/flash_mla/flash_mla_interface.py`：flash_mla_sparse_fwd sink/LSE 合同。
- `cannbot-dsl/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py`：sink 初始化与 finalize_vec1_softmax_state。
- `cannbot-dsl/test/attention/sparse_flash_mla/test_sparse_flash_mla.py`：原 CPU golden。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 2 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-sink-lse-contract`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/flash_mla/flash_mla_interface.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/test/attention/sparse_flash_mla/test_sparse_flash_mla.py)
