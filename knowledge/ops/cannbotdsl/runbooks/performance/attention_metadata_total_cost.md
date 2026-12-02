---
type: Runbook
title: Sparse MLA 主计算核已更快，为什么完整调用仍落后？应怎样选择优化方向？
description: metadata 加速不等于完整调用或主核加速；分别记录 producer、主核和编译加载成本，避免重复或遗漏计时。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/prefill-comparison-steady.csv
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/profiles-steady/steady-plan.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md
  role: evidence
created_at: '2026-11-30T11:56:33Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# Sparse MLA 主计算核已更快，为什么完整调用仍落后？应怎样选择优化方向？

## 症状、范围与诊断入口

metadata 加速不等于完整调用或主核加速；分别记录 producer、主核和编译加载成本，避免重复或遗漏计时。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：Sparse MLA 主计算核已更快，为什么完整调用仍落后？应怎样选择优化方向？

Answer：先把 metadata 生成、主核和合同所需的补充计算计入同一次调用，再按独立进程样本比较完整调用中位数。只看主核会遗漏串行准备开销。对于可以由形状和固定调度规则直接确定的分工，值得验证将 metadata 生成融合进主核或改成等价的静态调度；这仍是待实施假设，不能直接把现有 metadata 耗时算成已实现收益。长度或索引在设备上动态变化时，必须保留内容依赖，不能按 tensor 指针缓存旧值。

本机实测：Ascend950PR_9579，28核，CANN 9.3.0，DSL 0.8.2；BF16、Hq64/Hkv1、D512、有限 sink、非空有效稀疏索引。20次完整调用预热后采一次目标调用，双方各3个独立进程，ABBAAB顺序，Σkernel设备时间，median。q64/topk128：DSL metadata 24.838 μs、主核11.701 μs、完整调用中位36.556 μs；FlashMLA本机28核适配版主核8.939 μs、完整调用11.344 μs。q256/topk128：DSL完整68.621 μs，Flash完整24.335 μs。q4096/topk640：DSL主核923–930 μs，已经比Flash主核977–982 μs快约5–6%，但metadata约311–318 μs使完整调用仍慢约25–26%。分项中位数之和不必等于完整调用中位数。

精度与证据边界：DSL九例8个原比较器通过，q1/topk640为可重复的原基线失败；Flash输出九例均未通过DSL原golden标准，因此Flash数值只作为速度锚点，不能宣称其为相同精度下的优胜实现。Flash不含sink的LSE通过logaddexp归一到本次合同，该补充kernel已计费。此卡确认瓶颈和测量方法，不证明任何新优化收益；原始采集属于诊断证据，正式候选提升须另按绑定计划采样。

证据：`perf-runs/attention-comparison-20261123/baseline/prefill-comparison-steady.csv`、`reports-steady/combined/profile-report.json`、`profiles-steady/steady-plan.json`、原始DSL/Flash源码与本机适配记录。完整绝对路径和SHA由index的measurements保存。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 2 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-metadata-total-cost`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/prefill-comparison-steady.csv)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/profiles-steady/steady-plan.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md)
