---
type: Runbook
title: 对比 attention 主 kernel 性能时，metadata 应怎样记录，才能避免把调度提速误报成主核提速？
description: 主核计时排除独立 metadata producer，同时保留内部准备、读取和同步；依据实际调用和 profiling 行确认边界。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/measurement-scope-revision.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/performance-components.csv
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/main-device-section-comparison.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/root-process-load-gate.json
  role: evidence
created_at: '2026-11-30T11:56:34Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 对比 attention 主 kernel 性能时，metadata 应怎样记录，才能避免把调度提速误报成主核提速？

## 症状、范围与诊断入口

主核计时排除独立 metadata producer，同时保留内部准备、读取和同步；依据实际调用和 profiling 行确认边界。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：对比 attention 主 kernel 性能时，metadata 应怎样记录，才能避免把调度提速误报成主核提速？

Answer：先冻结任务指定的计时范围。本任务用户明确要求 metadata 不计入 kernel 耗时，因此 DSL 与 FlashMLA 均以 attention 主 kernel 的实际设备 Task Duration 对比；metadata 单独报告，不能相加进入主核加速比。Flash 的 sink-LSE 辅助归一化、输入格式转换及 Host/编译耗时也分别记录，不能一侧算辅助阶段、另一侧只算主核。

统计时绑定真实主核符号、输入快照、case、设备、加载二进制、预热与 target occurrence，再对相同数量独立进程的主核时长取中位数。完整调用的中位数减 metadata 中位数一般不等于主核中位数，必须从逐调用主核记录直接计算。多个 kernel 共同完成 attention 计算时，计入全部相关计算 kernel；不能把原主核工作搬进不计费 metadata 或辅助 launch 来制造加速。metadata 仍须来自真实本次输入，功能与同步验证不因不计时而免除。

本次纠正实例：旧轮次 1.134864 倍是 metadata+main 完整设备调用加速；主核生成源码与设备 .text 实际相同，因此该数字不证明主核改进。旧数据、源码和知识保持原计时标签，新的主核目标与基线另行冻结，不覆盖旧收据或改写历史结果。原始 DSL 与优化 metadata 版本的主核分项差异仍属于各自实测波动，不能仅凭完整调用变快归因到主核。

适用边界：该回答适用于明确约定 main-kernel-only 的任务；其他任务若约定完整调用，就按完整调用验证。不同计时范围的收益不能互换。同数学输入和原精度标准仍是独立要求；本任务 Flash 仍只是速度锚点，不能因剔除 metadata 就宣称它通过了 DSL oracle。

证据状态：source_observed（计时合同与已保存测量结构），没有宣称新的主核优化已发生。来源：新 measurement-scope-revision.json、旧正式 performance-components.csv、主核设备段一致性报告与真实进程加载门禁；index 保留绝对路径和 SHA。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **9 次**（adopted 9 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-main-timing-boundary`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/measurement-scope-revision.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/performance-components.csv)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/main-device-section-comparison.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/root-process-load-gate.json)
