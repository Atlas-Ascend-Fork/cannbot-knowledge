---
type: Runbook
title: 历史 profiling 已有真实 kernel 时长和加载身份，能否直接作为优化候选的正式验收数据？
description: 量化 profiling 观测需绑定输入、生成物、计时范围与精度负例；明确静态证据、设备测量和未验证部分。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/user-delegation.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/measurement-autonomy-policy.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/profiles/plan.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/reports/per-case-samples.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/comparison.csv
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 历史 profiling 已有真实 kernel 时长和加载身份，能否直接作为优化候选的正式验收数据？

## 症状、范围与诊断入口

量化 profiling 观测需绑定输入、生成物、计时范围与精度负例；明确静态证据、设备测量和未验证部分。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：历史 profiling 已有真实 kernel 时长和加载身份，能否直接作为优化候选的正式验收数据？

Answer：先核对原数据的资格和缺口，不能因原始文件齐全就升级资格。本次量化 Sparse MLA 的旧报告保留了实际 Task Duration、case 映射、20 次预热后目标调用、每侧三个进程和源码/加载引用。注意工具 msprof_tools.py 的 report_from_data 默认无条件写 performance_eligible=false；仅看到 false 不能断言发生了争用，也不能把它唯一归因于某个缺口。旧 combined 报告另外明确记录 npu_ownership evidence not supplied；旧计划 kind=bound_decode_trace_matrix_v1，包含预热的完整 trace，并非已注册的原版／候选延迟样本计划，须按每 21 次调用块选择最后一次。因此这些数据可说明历史差距、选择调查方向和保存速度参照，不能直接声称满足正式候选净收益验收。

复用时把两个问题分开：第一，原数据究竟来自哪个源码、编译变体、实际加载文件、设备和输入；第二，它是否满足本次正式性能判定的采样与设备占用要求。第一项可通过已保存的 source→compiler→generated→built→loaded→case 链重新核对；重新核对不会补出第二项当时缺失的占用记录。历史环境没有全包文件 SHA 快照时，新的当前环境快照也不能被倒填为旧进程事实。

后续优化按新的事前采样计划，对同一 case 在同一卡测原版和候选，保持数学输入、原精度标准、预热与目标调用口径，记录真实执行窗口的设备占用和加载身份，并保留全部样本。用同源重测证明把分析时的历史原版观察与这次新原版对照连接起来；候选净收益从新的可比较对照计算，不连乘历史比例、不把旧慢点删掉、不把新快点追加到旧样本集。共享卡定性诊断须单独标记，不能混成排他验收数据。

本任务只统计 attention 主计算 kernel，metadata 和 Flash 的 sink-LSE 辅助归一化独立记录。主核时长从逐次 Task Duration 直接提取，不能用完整调用中位数减 metadata 中位数。Flash 未通过 DSL 原输出 oracle，仍只能称为速度参照；这种限制与设备争用、采样资格是不同问题，修复其中一项不自动消除其他项。

采用规则：已有代码观察和原始诊断仍有价值，不为补一份总结盲目重跑；真正缺失且会影响验收的证据，在新身份与新计划下补齐。每次发布结果应明确“历史诊断观察”“新正式候选对照”以及各自来源和限制。

证据状态：source_observed，核对的是原报告资格与本任务测量合同；本卡不宣称量化候选已经实施、正式重测已完成或取得提速。证据路径及 SHA 见随附发布索引。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 1 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-diagnostic-evidence-boundary`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/user-delegation.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/measurement-autonomy-policy.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/profiles/plan.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/reports/per-case-samples.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/comparison.csv)
