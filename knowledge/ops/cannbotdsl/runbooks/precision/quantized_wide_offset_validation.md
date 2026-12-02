---
type: Runbook
title: 量化 attention 的地址预处理从32位扩展到64位，怎样确认测试覆盖了高位进位？
description: 宽地址验证需实际超过 4 GiB 的访问；最终转宽不修复早期 32 位偏移溢出，静态类型检查不能代替边界输入。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/source-evidence/21d2-private-for-wide-offset-card.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/boundary_runner.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/prepare_cmp_wide_supplement.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/functional-boundaries42-audit.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/functional-cmp-wide-audit.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/boundary-acceptance.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/functional-cmp-wide/pid-1909024/supplement_mixed_cmp_wide_carry/result.json
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 量化 attention 的地址预处理从32位扩展到64位，怎样确认测试覆盖了高位进位？

## 症状、范围与诊断入口

宽地址验证需实际超过 4 GiB 的访问；最终转宽不修复早期 32 位偏移溢出，静态类型检查不能代替边界输入。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：量化 attention 的地址预处理从32位扩展到64位，怎样确认测试覆盖了高位进位？

Answer：同时检查分配跨度、选中的有效地址和实际设备结果。大于4GiB的KV存储跨度会触发宽地址分支，但稀疏索引可能全部落在低地址。应从冻结输入的有效长度前缀出发，使用真实page stride、页表和行大小逐项重建相对字节偏移，分别统计ORI与CMP中offset≥2^32的有效位置及最大offset。尾部补齐的重复请求和FD预处理重复行另记，不混作有效token或硬件访存计数。

本次21d2add9候选的反例是：mixed输入虽分配4,295,049,984字节，实际有效ORI偏移最大只有4,195,166,176字节，因此只能证明宽地址路径运行，不能证明高位进位。另一个FP8输入覆盖527个越过2^32的有效位置，已有local mixed输入覆盖1,935个。CMP补充输入通过同步置换物理页内容和页表编号保持逻辑KV及golden不变，在实际4,295,014,208字节的CMP存储上覆盖4,320个有效高位位置，最大偏移4,295,013,888字节；原off与候选local输出、LSE、metadata及重复运行结果逐位相同，并通过原精度检查。

宽地址还改变UB容量与分组成本。此实现将窄地址每组最多8行、宽地址最多4行，分组必须同时受核内任务结束与batch边界约束；需要实际metadata推导出的组大小和workspace所有权证据。已覆盖窄组1–8行、宽组1–4行。更大的地址工作区、额外地址读写、拆分组数和FD重复预处理都计入主kernel；功能验证不能证明这些成本值得付出。

适用范围：Ascend950PR_9579 / DAV3510、DSL0.8.2、mixed_quant_sparse_flash_mla候选21d2add953be915371cddf5ff3ea069e3fbae15c及所列冻结输入。证据为源码、输入地址重建和真机功能验证；不是实际硬件地址计数、正式性能收益或Native/AOT包运行验收。来源与SHA见quantized-wide-offset-validation.sources.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **3 次**（adopted 3 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-wide-offset-validation`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/source-evidence/21d2-private-for-wide-offset-card.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/boundary_runner.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/prepare_cmp_wide_supplement.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/functional-boundaries42-audit.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/functional-cmp-wide-audit.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/boundary-acceptance.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/functional-cmp-wide/pid-1909024/supplement_mixed_cmp_wide_carry/result.json)
