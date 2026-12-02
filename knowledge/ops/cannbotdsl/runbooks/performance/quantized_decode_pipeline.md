---
type: Runbook
title: 两边哪些流水机制相同，哪些有明确差别？
description: 量化 KV 多缓冲流水需检查 gather、反量化、QK/PV 和同步的生产消费顺序，并验证完整主核净收益。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h
  role: evidence
created_at: '2026-11-30T11:56:33Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 两边哪些流水机制相同，哪些有明确差别？

## 症状、范围与诊断入口

量化 KV 多缓冲流水需检查 gather、反量化、QK/PV 和同步的生产消费顺序，并验证完整主核净收益。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：两边哪些流水机制相同，哪些有明确差别？
Answer：两边都把稀疏KV搬入UB后反量化为BF16并送入L1，复用同一KV参与QK与PV，使用Cube/Vector流水和多缓冲。DSL以128个KV为S2任务，KV三槽；Q两个384列槽加128列尾块，QK/PV共享L0资源，地址模式按页面与K选择local/pipe/off。Flash以64个KV为块，UB KV三槽、L1 KV四槽、索引四槽，向量预处理两个token的基址/步长后做paired gather；FP4独立原始字节槽防止masked gather复用时把FP4位型解释成非有限FP8。Flash还用rescale阈值减少输出重缩放，而DSL原oracle按128-token online BF16概率舍入。
Evidence：D1:143、D1:187、D1:303、D1:3536；F1:45、F1:58、F1:68、F1:114；F2:124、F2:336、F2:1029。性质：源码事实；这些机制的单独收益未做消融，不能从duration直接判某条流水是3.40倍差距的原因。

适用范围：Ascend950/arch3510，当前冻结源码及本机28核；Flash为本机28核适配版。源码机制的单项速度收益未做消融，不能外推到其他核数、shape或同精度胜负。

来源：
- D1：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py`，SHA256 `9fd0ad943a677e630ffb13df255b73a7b8889de0ed5a032996c2a3be6fc5ee36`。
- F1：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h`，SHA256 `497ea0ddd5ec67c852892cfd20ae44b2c98074726d2e7f0771262081aba2c57f`。
- F2：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h`，SHA256 `19206e39b91f8420aa550c187ef3fd879bb08a312b8a9364b0e197ebb317545a`。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 1 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-decode-pipeline`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/kernel_body.h)
