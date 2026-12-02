---
type: Runbook
title: 怎样同时建立量化稀疏注意力的数学工作量模型和真实请求/指令成本模型？
description: 量化尾块按有效需求检查 gather 和反量化；区分容量、请求量及实际执行，保护零需求与动态长度。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/per-case-cost-model.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/microtask-resource-model.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/local-address-expansion-costs.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/cards/quantized-tail-request-demand.sources.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/pipe-content-audit.json
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 怎样同时建立量化稀疏注意力的数学工作量模型和真实请求/指令成本模型？

## 症状、范围与诊断入口

量化尾块按有效需求检查 gather 和反量化；区分容量、请求量及实际执行，保护零需求与动态长度。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：怎样同时建立量化稀疏注意力的数学工作量模型和真实请求/指令成本模型？

Answer：先按有效 length 统计数学参与的 token，再按真实 gather 循环统计请求，另统计页映射后的唯一物理 token。当前 DSL 每个非空128-token tile都会发出128行请求；尾部地址夹到最后有效 token，P 的掩码在 softmax 阶段排除这些重复行。冻结 FP8 B1/K64 输入有64个有效索引、57个唯一物理 token，当前仍发128行、每行544B的逻辑KV请求。128×544B是含重复地址的请求量，57×544B是冻结公开布局下每个被选物理记录只读一次的表示量；两者都不是实际HBM计数，也不等于跨算法的信息论最小值。cache、DMA事务粒度和同址重读可能改变实际HBM流量，须另查有效计数器。

可学习的优化方向：减少尾部重复搬运时，必须仍初始化全部会被QK/PV读取的L1区域，并保持掩码、量化scale、NZ物理布局及跨核发布完整；不能只少发DMA却留下未定义数据。本轮只建立成本与安全约束，尚未实施或验证该方向的收益。

适用范围：Ascend950PR_9579 / DAV3510，DSL0.8.2，原commit a095097ea4c66711b606c985c2a76e48ab9b0c3e 的 mixed_quant_sparse_flash_mla；不外推其他tail实现。

证据状态：source_and_frozen_input_verified。计时主指标仅attention数学kernel，metadata生产单列；本卡不宣称新性能收益。来源与SHA见同目录quantized-tail-request-demand.sources.json。

建模方法：先冻结逐例payload、有效length与实际页映射，以有效token（包括重复索引的数学重复项）计算常规QK/PV工作量4×64×512×valid_tokens；再按实际128-token tile与FA元数据分区计算padded_tokens、QK八条K64和PV八条N64每tile、512×padded_tokens个反量化BF16元素。24例的(row,tile)分工逐项核对恰好一次，不拿生成文件中序言/主体/排空重复的静态MMAD数当动态指令数。FD的partial写、读、max/sum和barrier以及重复Q加载另外计数；FD是否活动从元数据而非精度失败状态判断。

地址模式也应单列：off的标量页表查找和local/pipe的整行索引预处理、地址工作区读写不同。新增向量预处理若在每个split核重复整行，就要按行任务数而非独立query数计费。当前B256 FP8有278个行任务、mixed有279个，而query均为256。固定启动、VF转换/整数指令和同步不强行换算成浮点FLOPs。

最后用同身份Pipe证据检查模型覆盖：以两组B72采集的block0为例，FP8/FP8+FP4的cube0占用分别约24.55%/16.01%，vector0的scalar占用分别约55.44%/43.47%（均是具体核的PipeUtilization字段，不是全核平均），显示单看GEMM FLOPs不足以排序优化方向；但SCALAR不是隔离的地址开销，各pipe会重叠，共享卡计数只能定性。没有精确SKU持续峰值和完整critical path时，MBU/MFU、roofline上限和可省时间留unknown，不代入别的SKU峰值或把wait跨度当收益。此方法连接数学量、实现额外请求、真实任务分工与profiling；仍不把逻辑请求字节冒充HBM事务。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **4 次**（adopted 4 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-tail-request-demand`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/per-case-cost-model.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/microtask-resource-model.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/theory/local-address-expansion-costs.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/cards/quantized-tail-request-demand.sources.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/analysis/round1/pipe-content-audit.json)
