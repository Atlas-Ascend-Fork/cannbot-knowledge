---
type: Runbook
title: 用一个实现的分块 golden 评判另一个实现时，怎样区分数值路径差异与数学错误？
description: BF16 与 FP64 golden 差异应区分算法错误与数值树舍入；诊断比较不替代原 checker，也不把竞品当 golden。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/common_fp64_diagnostic.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/functional-acceptance.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/correctness-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/fp64-diagnostic/summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/fp64-diagnostic/comparison.csv
  role: evidence
created_at: '2026-11-30T11:56:34Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 用一个实现的分块 golden 评判另一个实现时，怎样区分数值路径差异与数学错误？

## 症状、范围与诊断入口

BF16 与 FP64 golden 差异应区分算法错误与数值树舍入；诊断比较不替代原 checker，也不把竞品当 golden。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：用一个实现的分块 golden 评判另一个实现时，怎样区分数值路径差异与数学错误？

Answer：同时保留原精度门禁和独立的共同高精度诊断。原 golden、比较器和阈值用于约束本轮优化不能新增或恶化失败；共同 FP64 参考用于解释不同实现相对同一数学表达式的误差，不自动替换原门禁。构造 FP64 参考时仍使用同一量化数据反量化后的 BF16 KV、同一 Q、有效索引、sink 和 scale。分别报告 max absolute error、RMSE、相对 RMSE，以及相对一次性 BF16 舍入结果的 ULP，不能用单个指标掩盖非有限结果或局部误差。

本次 Ascend950 上的 33 个共有模式配置中，DSL 原比较器通过 27 例、6 例为可重复的原始失败；FlashMLA 本机28核适配版的输出均未通过 DSL 原 oracle，而归一化后的 LSE 全部通过。共同 FP64 诊断中，两边输出均无 NaN/Inf；DSL 的相对 RMSE 约为 0.180%–0.226%，Flash 约为 0.173%–0.228%，属于同一量级。DSL 有 28/33 例 RMSE 较低。这里的相对 RMSE 定义为 `sqrt(sum((actual-reference)^2)/sum(reference^2))`，不是逐元素相对误差通过率。

源码中的 128/64 token 分块、BF16 概率舍入、跨核部分结果归约和 skip-scale 会改变浮点运算路径，是需要检查的因素；本次诊断没有证明所有差异都由其中某一个因素造成。因此，不能把“未过 DSL 原 oracle”直接写成“已证明数学计算错误”，也不能把相近的 FP64 RMSE 写成“已通过原验收”。迁移优化时，保留原通过用例并对已知失败提供绑定输入、源码和实际输出的不恶化证据。

证据范围：`baseline/decode/fp64-diagnostic/` 的33例共同参考与原始NPU输出、prefill和decode原比较器结果。FP64计算仅用于诊断，不替换任何已冻结golden或阈值。精确文件路径与SHA见index的sources和measurements。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **5 次**（adopted 5 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-rounding-aware-comparison`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/common_fp64_diagnostic.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/functional-acceptance.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/correctness-summary.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/fp64-diagnostic/summary.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/fp64-diagnostic/comparison.csv)
