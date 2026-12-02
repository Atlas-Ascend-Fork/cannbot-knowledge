---
type: Runbook
title: Sparse MLA 的 PV 输出块从 N64 扩到 N128，为什么指令数减半仍可能变慢？
description: PV 分块加宽会改变预取与共享资源压力；核对槽、所有权和生成物，保留吞吐收益与短 case 退化。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/source-evidence/candidate-8d-private-kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/baseline-source/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round2/analysis.md
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round2/api-resource-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/mechanism-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/committed-static-admission.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/specialization-resource-capacity-check.json
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# Sparse MLA 的 PV 输出块从 N64 扩到 N128，为什么指令数减半仍可能变慢？

## 症状、范围与诊断入口

PV 分块加宽会改变预取与共享资源压力；核对槽、所有权和生成物，保留吞吐收益与短 case 退化。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：Sparse MLA 的 PV 输出块从 N64 扩到 N128，为什么指令数减半仍可能变慢？

Answer：要一起计算输出块宽度、归约 K、共享 L0B 容量和流水预取深度。当前 Ascend950PR_9579 / DAV3510、CANN 9.3、CANNBotDSL 0.8.2 的 ORI-linear 私有 N64 路径，FlashMLA 的 PV 输出 N128 是设计参考，但 Flash 的 K64 与 DSL 的 K128 不同。在本轮 QK/PV 共用等宽环形槽的方案中，保持 DSL 原有 K128 归约分块使每个 PV 槽需要 32 KiB，因此采用 2×32 KiB 替代 4×16 KiB，保持总容量 64 KiB；这不证明其他资源划分或所有权方案不可行。每个活动 KV128 tile 的 PV MMA 从 8 次变为 4 次、完整 FixPipe 从 8 次变为 4 次、L1→L0B 两半转置加载从 16 次变为 8 次；总 FLOPs、搬运字节和浮点归约顺序不变。共享 QK 仍做 8 次 K64 归约，但可用槽数从 4 降为 2，预取余量减少；较宽 PV 块也可能推迟首个结果和 UB 半区就绪。因此不能用“删掉 4 条 MMA”直接推断收益。

正确实现还要闭合完整生命周期：每个 32 KiB L0B 槽的两个 K64 半区，偏移为 0/16384 B，必须属于同一个被跟踪的 Tensor/resource；两半 MTE1 写完才能 M 读取，M 读完才能被下一代 MTE1 覆盖。4 个 PV L0C 槽分别执行 UnitFlag3 MMA→完整 N128 FixPipe→复用。输出 D0/1 写 lower256，D2/3 写 upper256；每个半区的两次完整 128 列复制结束后才发布 ready，并等待 Vector 消费 release 后才能覆盖。`RingBuffer.next_write()` 只选址，不是同步或 lease 证明。必须核查真实生成代码，不能仅由 CPU 地址模型宣称安全。

本轮候选 8d44086 相对父实现 d03eb146：15 个 specialization 编译及资源审计通过；原 9 例保持 8 strict PASS + 1 已知失败的逐位不劣，9 例输出/LSE 均逐位一致；36 组新增独立进程边界对照的输出/LSE/metadata 全部逐位一致。38 个生成 VF 函数逐字节保留。边界覆盖 FP16/BF16、代表性 H1…64、空行/尾块/无序重复、TND/BSND、sink 和 FD；公开路由及非目标 fallback 保持原文。

事前固定的共享卡 ABBA 定性对照各有两个独立进程/版本、20 次完整预热及 1 次 target，主核单独计时：Q64/K640 为父 [25.348,25.439] µs、候选 [28.209,28.839] µs；Q4096/K640 为父 [932.200,929.032] µs、候选 [1116.046,1115.726] µs。描述性中位数分别增加约 12.33% 和 19.91%，没有数量级退化，但方向偏慢。8 个结果均逐位一致；其中 6/8 窗口存在外部占用。全部 8 个样本永久标记 `performance_eligible=false`，即使其中两次窗口检查通过，也不能提升为正式样本或纳入 selection。正式 9 例未形成完整合格采样，候选正式净收益未建立；主 Agent 按探索 screened 暂不采用本候选并保留 d03，未作正式 median 输赢结论；上述数据也不能证明退化一定由 QK 预取深度导致。

再次尝试需要新证据：区分 QK 供数反压、宽 PV 首结果延迟、FixPipe/UB 半区发布等实际成本，并给出保持数值顺序和所有权的合法实现。不要只对同一候选重新采样寻找较好的时间。整核 scalar spill 和各指令的独立因果成本仍未知。

证据：`analysis/round2/analysis.md`（双端差异及成本）；`implementation/round2/committed-static-admission.json`、`specialization-resource-capacity-check.json`、`generated-vf-preservation.json`（真实生成与所有权）；`functional-validation.md`、`boundary-validation.json`（精度）；`qualitative-card1/plan.json`、`root-registration.json`、`results.json`（完整固定对照与占用）。来源的绝对路径、版本和SHA见同目录 `attention-pv-width-prefetch-tradeoff.sources.json`。

本轮已收尾：7个有效正式单样本、3个STOP case、0个完整case；全部原件保留。候选8d无正式effect summary；保留d03的1.0自比较不属于候选8d。引用次数仍由主Agent知识库账本统一管理，发布本身不计消费。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **5 次**（adopted 2 / rejected 0 / background 3），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-pv-width-prefetch-tradeoff`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/source-evidence/candidate-8d-private-kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/baseline-source/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round2/analysis.md)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round2/api-resource-evidence.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/mechanism-evidence.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/committed-static-admission.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round2/specialization-resource-capacity-check.json)
