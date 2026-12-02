---
type: Runbook
title: online softmax 的 skip-scale 为什么可能减少 FixPipe 和 Vector 压力？
description: 跳过 online softmax scale 前证明缩放恒等与消费者一致，保护首末块及数值顺序；省乘法不等于完整主核提速。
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

# online softmax 的 skip-scale 为什么可能减少 FixPipe 和 Vector 压力？

## 症状、范围与诊断入口

跳过 online softmax scale 前证明缩放恒等与消费者一致，保护首末块及数值顺序；省乘法不等于完整主核提速。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：online softmax 的 skip-scale 为什么可能减少 FixPipe 和 Vector 压力？

Answer：FlashMLA 区分真实 running max 与用于累加器的缩放基准，只有 max 差值越过阈值才触发重缩放；softmax_vf 产出信号，经 SS buffer 同步让 Cube 与 Vector 对累加/清零作一致判断。DSL 当前 N64 路径每块计算 rescale_factor，并在非首块 output update 中缩放旧累加器。可研究把若干 PV 保留在 L0C、降低搬出和重缩放频率，但这涉及数值范围、累加顺序、额外状态及跨核协议，不能只删掉乘法或搬运。

适用范围：Ascend 950，D=512 BF16 sparse attention；只确认两份源码的机制差异，未确认本机收益。

成本与失效边界：阈值必须覆盖指数溢出和 BF16 概率转换误差；大 logits、sink、空行、尾块必须验证。两侧对是否重缩放判断不一致会破坏累加结果。

验证方法：需要原 CPU golden/严格比较器、放大 K 的压力输入、跨核同步检查、FixPipe/Vector 流水以及同输入完整延时；厂商文档的峰值数字不能作为本机收益。

证据状态：source_observed。未完成本次同协议 profiling 因果验证。

源码定位（固定 revision、SHA 及发布路径见下方原始记录索引）：

- `FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h`
- `cannbot-dsl/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py`
- `FlashMLA/docs/20260930-ascend-prefill-deep-dive-zh.md`

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **6 次**（adopted 0 / rejected 1 / background 5），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-skip-scale`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md)
