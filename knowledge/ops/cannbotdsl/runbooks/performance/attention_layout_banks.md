---
type: Runbook
title: 稀疏 KV 为什么先到 UB 再转 NZ，布局优化还要看什么？
description: KV NZ padding 或 bank 问题须结合物理行距、分配和实际访问判断；逻辑布局相同不保证物理代价相同。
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
created_at: '2026-11-30T11:56:33Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 稀疏 KV 为什么先到 UB 再转 NZ，布局优化还要看什么？

## 症状、范围与诊断入口

KV NZ padding 或 bank 问题须结合物理行距、分配和实际访问判断；逻辑布局相同不保证物理代价相同。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：稀疏 KV 为什么先到 UB 再转 NZ，布局优化还要看什么？

Answer：FlashMLA 的设计报告解释了逐 token 稀疏搬运直接写离散 NZ 目的地址的访存合并问题，采用 GM→UB、VF ND2NZ、UB→L1。其代码用 B_TOPK_PER_V+1 的 padded NZ 行距，并把 L1 数据分布到两组地址区。DSL convert_kv_nd_to_nz 也通过 vstore_strided 写 padded NZ fragment。因此先判断双方各自已消除了哪些 bank 冲突，再研究 VF 指针更新、向量加载/存储、L1 分配和转换启动成本。

适用范围：当前 Ascend 950 BF16、D=512 稀疏实现；硬件 bank 与带宽结论来自所列文档，需目标设备 profiling 核验。

成本与失效边界：padding 增加存储占用；更改 stride 必须同步修改消费布局。原地删 padding 或照搬 L1 地址可能产生冲突或重叠，收益不是由形式相似推定。

验证方法：核对生成布局、UB/L1 容量和 producer/consumer 地址；观察布局 VF、MTE3、MTE1 与 Cube 的重叠和等待。

证据状态：source_observed。未完成本次同协议 profiling 因果验证。

源码定位（固定 revision、SHA 及发布路径见下方原始记录索引）：

- `FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h`
- `cannbot-dsl/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py`
- `FlashMLA/docs/20260930-ascend-prefill-deep-dive-zh.md`

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 0 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-layout-banks`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/cannbot-dsl/a095097ea4c66711b606c985c2a76e48ab9b0c3e/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/source_snapshots/FlashMLA/395cb3afbb331fef7b1b21e9340861b9436b42d8/docs/20260930-ascend-prefill-deep-dive-zh.md)
