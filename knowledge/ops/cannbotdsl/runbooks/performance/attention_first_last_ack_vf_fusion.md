---
type: Runbook
title: 怎样减少 Sparse Attention 的 VF 发射，又保留同值读写承担的缓冲所有权？
description: 首末 tile VF/ACK 融合须验证完整生产消费、两半确认及零活跃 head；删调用前证明下一同槽覆盖条件。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round7/immutable-main-module-snapshots/baseline/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round7/immutable-main-module-snapshots/candidate/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/probe-review/review.md
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/resource-failure-analysis/review.md
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round11/cpu-resource-observation/root-driver-failure-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round7/root-formal-all9-result-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/probe-review/resource-and-owner-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/probe-review/resource-probe-request-v2.json
  role: evidence
created_at: '2026-11-30T11:56:36Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 怎样减少 Sparse Attention 的 VF 发射，又保留同值读写承担的缓冲所有权？

## 症状、范围与诊断入口

首末 tile VF/ACK 融合须验证完整生产消费、两半确认及零活跃 head；删调用前证明下一同槽覆盖条件。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：怎样减少 Sparse Attention 的 VF 发射，又保留同值读写承担的缓冲所有权？

Answer：先确认同值读写在生成代码中的作用，再决定能否融合。DSL SparseN64Kernel 在首个本地 tile 对 FP32 output buffer 的 offset0 做 mask1 load/store，数值不变，但该操作参与编译器读写和同步依赖。H1 的一个 AIV 子块可能没有活跃 head；把这次操作移入 head loop 会改变零次循环时的行为，直接删除也需要另行证明所有权和同步成立。

本次做法是保留完整的 load/store：当本地 first_tile 和 last_tile 同时成立时，把它移入随后已有的输出归一化/打包 VF，放在原 full_mask 初始化之前、head loop 之外；first&&!last 保留原独立 VF。两个 D-half 分别沿用自己的 FP32 root。保留 ready-before-access、最后一次 MTE3 使用后的 release，以及零 head 路径的 V 使用后 release；不改变 RingBuffer 深度、生产消费代次、数学、接口或 metadata。只在已冻结的 DAV3510 SparseN64 私有路径使用，不能推广到其他缓冲或算子后直接删除同值写。

first&&last 指本地任务 tile，不等同于全局 K 只有一块。应重放实际 metadata 的 FA/FD 分段，再统计减少的发射。本次9例的结构计数是整次调用的合计，不是关键路径周期；即使某例没有触发融合，分支和编译布局也可能改变其耗时，因此全部9例仍须测量。

静态验证不能只比较数学 body 或同步事件数量。先对保留原外层进入条件的完整非目标生成代码做变量重命名等价检查，再核对 ack 的指针、offset、mask、同值存储以及原数学 VF 的类型和实参。按 first/last/partial/positive-heads 枚举路径，比较 wait、ack、数学、最终 copy、release 的顺序；空 MTE3 lock/unlock 也必须保留为事件。唯一允许折叠的是原 first&&last 中 ack 与输出 VF 之间相邻的 V unlock/lock。故障注入要能拒绝外层 guard 弱化、错 root、mask1 泄漏、提前 release 和删除空 lock pair；只看最后仍无锁持有会漏掉中间顺序错误。

本候选18次实际构建覆盖17种专化；所有生成 VF 的 compiler stack/argument stack 为0，主模板最大 VReg9/MaskReg5，UB/L1/L0 分配不变。主模板生成分配高水位为UB259584B。此前按2048B框架预留推算余512B，仅是历史算术假设；R11未证明当前C-API的实际保留区满足这一假设，不能据此批准新增缓冲。详见[UB保留区准入卡](attention_ub_reserve_admission.md)。原布局不变的观察及历史功能/性能记录保持；VF零栈不证明整核 Scalar spill 为零。实际机器码中保留的融合函数仍有 mask1 读写及后续 fullmask；编译器合并了4条相同源函数时，等体映射是有依据的推断，不能记成额外4个独立机器函数。

功能已验证原9例及边界，合计52配置、56次候选比较，含H1/H2/H3和奇数head、FP16/BF16、sink/LSE开关、TND/BSND、多次同地址更新、FD以及真实跨4GiB。原9仍为8例严格通过、1例原已知失败不恶化；全部out/LSE与接受基线一致。功能通过不能替代性能验收。正式原件与适用边界见同名sources.json。

实际Ascend950PR_9579、DSL0.8.2/CANN9.3上，8deb与8a060bbf的固定全9例六进程ABBAAB，每例每侧3个独立进程样本、20预热后取第21次主核Task Duration，结果为GM1.005300327×，4例变快、5例变慢，2/9达到冻结历史Flash×0.99目标。metadata生产另列，全部主核内部成本计入。Q1/K128为7.347→7.133μs；真正触发融合的Q64/K128为12.196→12.750μs、Q256/K128为30.417→31.930μs，反而退化。Q4096/KV4096为1011.475→936.688μs，但冻结模型在此例的VF减少计数为0，不能把这个差值归因于减少VF发射。其基线三样本为940.424/1011.475/1023.523μs，候选为935.361/936.688/937.609μs，基线分档也放大了中位数差。

采用规则是保留原所有权操作、只合并已证明相容的VF，并对完整输入范围实测新增分支、同步及编译布局的净成本。若主要提升出现在零触发case，而预期获益case退化，就保留这种机制与效果的分离，继续做新协议下的有界归因；不删除慢样本，不把结构计数当周期，也不把本轮很小的正GM写成稳定因果收益。本轮与原始a095到同一候选CSV的跨轮账面GM0.984066442×分列，不能连乘各轮收益。profile_verified只表示可追溯的正式测量，未证明该融合在所有场景更快。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **6 次**（adopted 5 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-first-last-ack-vf-fusion`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round7/immutable-main-module-snapshots/baseline/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round7/immutable-main-module-snapshots/candidate/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/probe-review/review.md)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/resource-failure-analysis/review.md)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round11/cpu-resource-observation/root-driver-failure-review.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round7/root-formal-all9-result-review.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/probe-review/resource-and-owner-evidence.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round11/probe-review/resource-probe-request-v2.json)
