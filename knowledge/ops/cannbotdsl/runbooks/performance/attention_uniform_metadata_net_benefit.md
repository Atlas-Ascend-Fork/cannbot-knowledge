---
type: Runbook
title: 用等成本行压缩 attention metadata，何时有收益，怎样避免把回退成本漏算？
description: 均匀 metadata/tick 重建须验证任务条件、填充排空和完整净成本；控制简化可能被新增除余抵消。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/handoff.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/performance-components.csv
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/all-performance-samples.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/root-measurement-gate.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/root-process-load-gate.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/conformance-gate.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/343416fb4e737f8ed55794e527ca01c50b1537c2/samples/attention/sparse_flash_mla_metadata/sparse_flash_mla_metadata_uniform.py
  role: evidence
created_at: '2026-11-30T11:56:34Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 用等成本行压缩 attention metadata，何时有收益，怎样避免把回退成本漏算？

## 症状、范围与诊断入口

均匀 metadata/tick 重建须验证任务条件、填充排空和完整净成本；控制简化可能被新增除余抵消。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：用等成本行压缩 attention metadata，何时有收益，怎样避免把回退成本漏算？

Answer：先在设备端读取实际运行时长度，核验每行的 cost、block 数、末块 cost 与 loop 数都一致且为正，再对 FA/FD 的完整行做代数压缩；部分行、尾块、容差阈值、归约分组与 1024 个 int32 metadata 字段保持原语义。相同 shape 或 tensor 地址不能证明成本相同，也不能缓存上次结果代替本次调度。

本机 Ascend950PR_9579（28 Cube / 56 Vector）、DSL 0.8.2 的首轮实测中，Q4096/K640 的三个 KV 配置将 metadata 中位数从 322–330 μs 降至 57–63 μs。完整调用在 9 例中改善 8 例，几何平均加速 1.134864 倍；Q256/K128 从 68.436 降至 53.164 μs。正式协议为每例每侧 3 个独立进程、ABBAAB、20 次完整预热加 1 次 target，54 个样本全部保留。完整调用指 metadata 与主核设备 Task Duration 之和，不含 Host wall time。主核生成源码及设备 .text 一致，whole .so 分别保留真实 SHA；因此可把主要长 Q 收益定位到 metadata，而不能声称主核得到同样加速。

新增成本不能忽略。守卫仍是 O(Q) 扫描，私有模块增加 1,025 行并保留原回退，metadata .so 增长 4,544 字节。独立的 Q4096/K640 迟失败诊断中，直到末行才发现成本不均匀时，metadata 从 310.239 增至 339.175 μs，增加 28.936 μs（9.327%）；第 2 行即失败的随机非均匀样例只增加 0.633 μs。此诊断每侧仅 1 个进程、5 个连续 target，不冒充三进程正式性能结果。

正式全集还保留了 Q1/K128 从 24.535 增至 27.161 μs（10.703%）的回退；该路径使用原 fallback，仅凭这些 duration 不能把退化全部归因于某条 guard 指令。后续应继续消减小 Q 固定成本，并对迟失败路径单列成本。不能只发布均匀长 Q 的加速，也不能以逐字段一致推断回退没有额外耗时。

验证与范围：1,520 组 CPU 语义模型和 160 组 native/真实 AICPU 对照逐一核对全部字段；9 例 attention 原检查器中，8 例严格通过，1 例原始已知失败输出逐元素完全不劣化，未放宽阈值。只覆盖本次冻结合同和已测代表输入，不是所有 shape 的穷举；快路适用 B1、Nkv1、Nq1..64、D512、ORI-only、mask0、TND/TND、有效 Q>1 且运行时成本一致。首轮保留依据是全集净收益，完整调用仍未在任一例超过冻结 FlashMLA 速度锚点，不能写成最终目标已验收。

证据状态：profile_verified（首轮局部机制与测量已验收，最终性能任务继续）。来源为首轮 frozen contract、源码 commit 343416fb4e737f8ed55794e527ca01c50b1537c2、conformance、实际加载门禁、54 个正式原始样本与独立回退诊断，index 中保存收据。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 1 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-uniform-metadata-net-benefit`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/effect-summary.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/handoff.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/performance-components.csv)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/all-performance-samples.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/root-measurement-gate.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/root-process-load-gate.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/implementation/round1/conformance-gate.json)
- [证据 9](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/343416fb4e737f8ed55794e527ca01c50b1537c2/samples/attention/sparse_flash_mla_metadata/sparse_flash_mla_metadata_uniform.py)
