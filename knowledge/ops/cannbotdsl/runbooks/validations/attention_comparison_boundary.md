---
type: Runbook
title: 同名 sparse attention 怎样建立可比较的性能基线？
description: 稀疏 attention 性能对比先取真实 NPU 语义交集，冻结输入、索引顺序、sink/LSE、精度和计时边界，区分既有失败与有效胜负。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/tests/lib.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/README.md
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/README.md
  role: evidence
created_at: '2026-11-30T11:56:32Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 同名 sparse attention 怎样建立可比较的性能基线？

## 症状、范围与诊断入口

稀疏 attention 性能对比先取真实 NPU 语义交集，冻结输入、索引顺序、sink/LSE、精度和计时边界，区分既有失败与有效胜负。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：同名 sparse attention 怎样建立可比较的性能基线？

Answer：先按实际 NPU 分发取语义交集，再固定同一 Q、KV、有效索引及其顺序、scale、sink、有效 TopK、输出 dtype 与 LSE。当前 FlashMLA Ascend prefill 测试筛选 Hq=64、D=512，DSL N64 分支还支持更广的头数和布局；这些扩展不能冒充双方共有覆盖。DSL 的 metadata 由独立 AICPU 入口生成，所以主 kernel 与 metadata 加主 kernel 的完整调用应分开记录。只比较输出一致且计时边界相同的样本，JIT 编译/首次加载单列。

适用范围：Ascend 950；本次固定源码的非量化 prefill。decode 必须另核对 FP8/FP4 字节格式与页表。

成本与失效边界：不把 FlashMLA CUDA-only 的 dense 或 norm/rope 融合算子记为双方 NPU 对比。不要用另一方较松的精度阈值掩盖 DSL 原比较器失败。

验证方法：保存共同输入 SHA、源码/加载身份、CPU golden 结果、全部重复 profiling 样本；本卡不含本机性能胜负。

证据状态：source_observed。未完成本次同协议 profiling 因果验证。

源码定位（固定 revision、SHA 及发布路径见下方原始记录索引）：

- `FlashMLA/tests/lib.py`
- `FlashMLA/README.md`
- `cannbot-dsl/samples/attention/sparse_flash_mla/README.md`

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 1 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-comparison-boundary`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/tests/lib.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/README.md)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/README.md)
