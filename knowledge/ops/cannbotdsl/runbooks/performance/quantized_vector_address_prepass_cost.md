---
type: Runbook
title: 什么时候值得把量化 Sparse MLA 的页寻址改成向量地址预计算？
description: 向量地址预处理也增加 UB、同步及准备成本；算术减少不等于主核收益，按固定集合保留完整样本。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/coordinator-final-acceptance-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/source-evidence/21d2-private-for-wide-offset-card.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/root-formal-24-result-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/generated-static-admission.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/source-and-functional-reuse-bridge.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-integration-results.json
  role: evidence
created_at: '2026-11-30T11:56:36Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 什么时候值得把量化 Sparse MLA 的页寻址改成向量地址预计算？

## 症状、范围与诊断入口

向量地址预处理也增加 UB、同步及准备成本；算术减少不等于主核收益，按固定集合保留完整样本。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：什么时候值得把量化 Sparse MLA 的页寻址改成向量地址预计算？

Answer：当逐 token 的标量页表、索引寻址在大量 KV 搬运中重复执行时，可以先用 VF 生成本核需要的物理 offset，再由主 gather 读取。是否值得做，要比较包含预处理的整个主 kernel：新增索引/页表/长度读取、VF 计算、offset 工作区写回和重读、V/MTE/Scalar 同步，以及 FD 分段重复预处理都计入成本。metadata 生产另列；主核读取 metadata 和执行地址预计算的时间仍属于主核。

本机 Ascend950PR_9579 / DAV3510、DSL 0.8.2 的 c6dd232 候选把原 off 路径扩展到 ORI 宽度≤2048、CMP 宽度≤1024的 local 预计算；原 off 的16行整组排序/回退规则与原 local 的逐对规则分别保留。预处理阶段 UB 为213056字节，窄地址每组最多8行、宽地址最多4行，必须结合真实 scratch、生命周期和同步验证。相对21d2实现，c6dd只补齐两处 Native 源文件清单，算子字节不变；包装修复本身不能解释主核加速。

正式冻结的24例采用同卡六个独立进程 ABBAAB，每例每侧3个样本，全部保留后取中位数；总计3024次主核和3024次 metadata，144个目标 case 观察，不能称为144个独立进程。相对原版 a095，主核几何平均加速1.716050×，17例变快、7例变慢。16个新增 local case 全部变快，组内几何平均2.301014×；6个原 local case 全部变慢，组内0.939350×；2个保留 fallback 的组内为1.001201×。这里的正负分类遵循冻结 median_v1，未按自设抖动阈值删样。

例如 B256/K640 的 FP8 为210.808→81.816μs（2.576611×），FP8+FP4为380.143→94.073μs（4.040936×）；但原 local 的 B1/K64 混合量化为9.709→10.722μs，增加10.43%，FP8 B8/K128尾部为9.108→9.919μs，增加8.90%。小任务原本已有地址预计算，冻结 nr=1，并没有同等规模的新页寻址可消除；容量/编译布局等额外成本须计入，具体慢在哪条指令尚未消融证实。不能把大 K 的收益外推给全部 local 输入，也不能把4.04倍全部归因于 Scalar 指令减少。

验证须同时覆盖排序语义、原始及尾部/FD/宽地址输入、真实编译加载、实际 Native 包与路由。本次67个独立数学 case 为62严格通过、5个原已知失败未恶化，候选与对应原版 out/LSE/metadata 保持一致；16项 Native ABI/route 检查复用已有数学输入，不能相加成83个独立 case。36个 Native key 解析、16项 require 设备调用及正式24例均通过对应证据核验。c6dd已作为有实测净收益的增量实现保留，但7个退化例仍需后续处理。

10/24例低于冻结的历史 Flash 主核耗时×0.99；本卡发布时尚未补采当前 Flash 参考，不代表已完成新的 DSL/Flash 成对对照。原 Flash 输出未通过 DSL 原始 oracle，仍只是速度锚点，不替代 golden。适用边界为本机 SKU、固定代码/环境与24个代表配置，并非所有合法 shape 或其他平台。旧 v1 的共享卡定性测量与打包失败记录保持不变；本 v2 绑定新的正式采样和晋升事实，证据状态为 profile_verified，不等于单项机制因果已证明。来源、原始样本及审计 SHA 见 quantized-vector-address-prepass-cost-v2.sources.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **3 次**（adopted 2 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-vector-address-prepass-cost`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/effect-summary.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/coordinator-final-acceptance-review.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/source-evidence/21d2-private-for-wide-offset-card.py)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/root-formal-24-result-review.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/generated-static-admission.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/source-and-functional-reuse-bridge.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-integration-results.json)
