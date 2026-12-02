---
type: Runbook
title: 怎样为 attention 调度优化建立可验证的模型，避免只凭 shape 推断等价性和收益？
description: metadata 调度建模先定义任务、顺序、worker 分配及边界；模型通过不自动覆盖实际 AICPU、同步与总成本。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/original-source/samples/attention/sparse_flash_mla_metadata/sparse_flash_mla_metadata.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round1/theory/check_planner_compression.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/check_metadata_device.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round1/theory/planner-compression-result.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/metadata-device-full.json
  role: evidence
created_at: '2026-11-30T11:56:34Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 怎样为 attention 调度优化建立可验证的模型，避免只凭 shape 推断等价性和收益？

## 症状、范围与诊断入口

metadata 调度建模先定义任务、顺序、worker 分配及边界；模型通过不自动覆盖实际 AICPU、同步与总成本。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：怎样为 attention 调度优化建立可验证的模型，避免只凭 shape 推断等价性和收益？

Answer：把正确性模型与耗时模型分开。先冻结原始 planner 源码，抽取其整数调度语义，用独立输出数组比较全部 metadata 字段；优化模型只能压缩已经证明等成本的重复调度，保留分片边界、尾块、归约分组与无效槽。均匀性必须由实际长度对应的 cost、block 数、末块 cost 和 loop 数判断，固定 shape 或固定 tensor 地址都不能代替它。模型通过后，继续比较生成的本机 C++ 与真实 AICPU 产物，并通过完整 attention 的原始 golden。

本次证据：CPU AST 语义模型覆盖 1,520 组，含 1,120 组压缩路径、400 组回退、108 组 FD，全部 1,024 个 int32 字段一致；实际 native/AICPU 对照另覆盖 160 组，字段仍全部一致。覆盖了不同核数、query offset、运行时有效长度、空 KV、非均匀行，以及同一 tensor 地址的内容变更。Python 整数模型不证明原生整数溢出、DSL 编译语义或设备同步，所以分层核对不能省略。

收益评估：等成本行可用乘法和整除批量推进，减少重复行级计算，但均匀性扫描也增加成本。必须分别测量压缩路径、快速回退和最后一行才发现不均匀的迟回退；不要把减少的 Python 循环次数换算成 AICPU 微秒数，也不要将 CPU 模型通过视为性能验收通过。完整调用还需计入 metadata launch 与主核。

适用范围：本机 Ascend 950 / DAV_3510、DSL 0.8.2 的 sparse MLA metadata 重写验证。该模型是局部语义验证方法，不是经校准的 AICPU 耗时预测器；这些测试也不证明所有输入域都已穷举。

证据状态：source_observed，附 native/AICPU 等价验证。这里只记录模型方法与字段一致性，不宣称该候选已通过最终性能验收。

来源：原始 DSL revision `a095097ea4c66711b606c985c2a76e48ab9b0c3e` 的 metadata 源码；`analysis/round1/theory/check_planner_compression.py` 与原始结果；`implementation/round1/check_metadata_device.py` 与 `metadata-device-full.json`。历史模型结果中的 worktree 路径现已进入优化，原始 SHA 对应的只读归档路径由 index 的 source 记录提供。复现时使用该归档，在新目录生成结果，不覆盖历史模型证据。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 2 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-metadata-semantic-model`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/original-source/samples/attention/sparse_flash_mla_metadata/sparse_flash_mla_metadata.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round1/theory/check_planner_compression.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/check_metadata_device.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round1/theory/planner-compression-result.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/metadata-device-full.json)
