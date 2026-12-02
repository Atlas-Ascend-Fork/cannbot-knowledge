---
type: Runbook
title: 不同KV打包格式能否直接比较attention？
description: 量化 Decode 比较先核对 FP8/FP4 打包、scale、页表与有效索引；逻辑 dtype 相同不代表字节布局兼容。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/compare_decode.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/validate-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/CONTRACT.md
  role: evidence
created_at: '2026-11-30T11:56:33Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 不同KV打包格式能否直接比较attention？

## 症状、范围与诊断入口

量化 Decode 比较先核对 FP8/FP4 打包、scale、页表与有效索引；逻辑 dtype 相同不代表字节布局兼容。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：不同KV打包格式能否直接比较attention？
Answer：先证明反量化后的数学输入相同。本次Flash FP8记录528B（512B E4M3 +16B E8M0），DSL记录544B（同一payload+32B BF16 scale）；Flash FP4为288B，DSL为320B。只展开scale，payload不重新量化，同时把DSL逻辑页索引映射为Flash物理token偏移。24例独立字节解码与页映射逐元素相等后才上板。格式导致每token 3.03%/11.11%的额外存储，但不能据此解释全部1.23–3.51倍主核时延差。转换在输入准备期，本次没有测在线格式转换/缓存更新整链成本。
Evidence：D1:145，F1:43，ADAPTER:84；validate-summary.json、inputs/*/prepare.json。性质：源码与CPU同值验证。

适用范围：Ascend950/arch3510，当前冻结源码及本机28核；Flash为本机28核适配版。源码机制的单项速度收益未做消融，不能外推到其他核数、shape或同精度胜负。

来源：
- D1：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py`，SHA256 `9fd0ad943a677e630ffb13df255b73a7b8889de0ed5a032996c2a3be6fc5ee36`。
- F1：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h`，SHA256 `497ea0ddd5ec67c852892cfd20ae44b2c98074726d2e7f0771262081aba2c57f`。
- ADAPTER：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/compare_decode.py`，SHA256 `ad7c945d3c7030f67d13a05dae9075dead1d8aaf0884b133c57a443a8dd6e904`。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 1 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-decode-layout-contract`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/compare_decode.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/validate-summary.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/CONTRACT.md)
