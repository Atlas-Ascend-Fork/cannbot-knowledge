---
type: Runbook
title: 把量化 Sparse MLA 的标量页寻址移到向量地址预处理时，为什么还要保存 gather 的重排规则？
description: 量化地址预处理顺序影响重叠和初始化；核对生命周期及完整计时，不能靠移出统计范围获得提速。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/finalize_analysis_evidence.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/local-address-expansion-costs.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/cards/quantized-address-prepass-order.sources.json
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 把量化 Sparse MLA 的标量页寻址移到向量地址预处理时，为什么还要保存 gather 的重排规则？

## 症状、范围与诊断入口

量化地址预处理顺序影响重叠和初始化；核对生命周期及完整计时，不能靠移出统计范围获得提速。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：把量化 Sparse MLA 的标量页寻址移到向量地址预处理时，为什么还要保存 gather 的重排规则？

Answer：物理地址相同不一定代表浮点结果逐元素相同。原 DSL off 路径先检查16行内的8对地址，只有每对都能用合法双行DMA且非确定性模式时才整组按对排序；任一重复地址或步距不合法会让全部16行回到原稀疏列顺序。现有local路径则逐对决定排序。KV数据和inline scale虽始终一起搬运，改变pair排序会改变QK输出的token列顺序，以及softmax/PV的归约顺序；每个QK score内部沿D维的点积顺序并不因此改变。

在冻结B72/K640输入的CPU地址序列分析中，FP8有10个、FP8+FP4有14个16行块的两种排序结果不同。因此，将原off输入改用local预计算时，必须从预计算地址复现原16行all_pairs_ok整组规则；已经走local的输入则保留原逐对规则。长度尾部重复最后有效token，常使某一pair不合法；batch_consistency非0还必须禁止排序。这是数值等价约束，不是可自由替换的性能细节。

预处理也有代价：原local按每核拥有的完整query行生成地址，包括FD边界的重复整行；两AIV重复页表/索引输入，互斥写自己的32列段，消费者只读自己的段。新增offset GM读写、VF计算和启动等待均应计入主attention kernel。本轮提出ORI≤2048、CMP≤1024分别限宽、8行窄地址/4行宽地址的213056B预处理UB布局；其性能收益仍待正式同源对照验证。

适用范围：Ascend950PR_9579 / DAV3510、DSL0.8.2、原commit a095097ea4c66711b606c985c2a76e48ab9b0c3e 的mixed_quant_sparse_flash_mla。证据状态：source_and_frozen_input_verified，候选尚未实施；不能把CPU顺序分析当作候选设备精度已通过。来源与SHA见quantized-address-prepass-order.sources.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **4 次**（adopted 3 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-address-prepass-order`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/finalize_analysis_evidence.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/local-address-expansion-costs.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/cards/quantized-address-prepass-order.sources.json)
