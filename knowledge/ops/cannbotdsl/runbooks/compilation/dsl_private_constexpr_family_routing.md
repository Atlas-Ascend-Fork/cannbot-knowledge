---
type: Runbook
title: CANNBot-DSL 如何把已有编译元数据传到私有 Vector 的 const_expr，按完整编译族选择优化或原算法回退，同时保持公开导出 ABI？
description: 私有 constexpr 家族路由须共用 producer/consumer 条件并核对公开 ABI、完整生成物；CPU 编译不等于 NPU
  验收。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/source-8bbe026/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/batch01-review/actual-generated-proof.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/batch01-review/specialization-owner-proof.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/predicate-and-route-proof.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round13/batch01-review/machine-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/exact-edit-boundaries.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4-archive.json
  role: evidence
created_at: '2026-11-30T11:56:37Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# CANNBot-DSL 如何把已有编译元数据传到私有 Vector 的 const_expr，按完整编译族选择优化或原算法回退，同时保持公开导出 ABI？

## 症状、范围与诊断入口

私有 constexpr 家族路由须共用 producer/consumer 条件并核对公开 ABI、完整生成物；CPU 编译不等于 NPU 验收。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：CANNBot-DSL 如何把已有编译元数据传到私有 Vector 的 const_expr，按完整编译族选择优化或原算法回退，同时保持公开导出 ABI？

Answer：在本次固定 CANNBotDSL 0.8.2 安装实现中，Kernel 的 raw Python 构造器在 trace 阶段建立实际实例。可以用已有构造参数计算纯 Python bool，传给同一模块内的私有 Vector helper 构造器并保存在实例上；bound jit method 读取该字段时，const_expr 可对静态值选择代码。新增的是私有实现属性和参数，不应新增公开入口、运行时 Tensor 参数、metadata 字段、workspace 或编译 specialization 字段。必须继续检查实际导出签名和生成结果，不能从 Python 可行性直接推断 ABI、资源或性能通过。

R14 的具体条件为 actual query_head_tile_size == 64、has_sink、return_softmax_lse、batch_mode == _BATCH_MODE_SINGLE、kv_mode == _KV_MODE_LINEAR 且 not is_ori_dense。这里 host 编译缓存的 single/linear 字符串已经在 _compile_sparse_n64 中映射为数值 0/0；Kernel 构造器必须比较现有整数常量，直接比较字符串会错误关闭特性。actual head 来自原始 query.shape[-2]，不能用 padded/aligned head 或 subblock count 代替。single 是批数分类，不能等同于公开张量 TND/BSND 布局名称。

把该条件只计算为一个私有字段 reuse_final_inverse，生产与消费都使用同一 AST：const_expr(self.reuse_final_inverse and not partial)。本次优化在 ordinary 最终 raw LSE 和 empty 选择之后计算 native FP32 1/sum，并在既有 sum store 写回；最后输出消费已有倒数。false 分支保留 accepted 原除法，partial/FD 保留 rawsum。生产与消费必须同步改变状态含义，不能一端按 head、另一端按 flags 独立判断；同 AST 也有利于避免把逻辑等价误当成前端确定赋值证明。具体 FE201 问题仍参见既有 [definite-assignment 卡](dsl_constexpr_guard_definite_assignment.md)。

本次源身份为 e90eab443abf6c38d6d70046bb41e79a7979f987，私有源码 SHA de23864dcd6b7ea55f6c63e5868d82b21a218c0b7405a97afcb013c06e75b6e7。实际首批四次构建均已生成 ASC/object/SO：BF16 与 FP16 的 H64/sink1/LSE1/single/linear/非dense ASC 与先前优化族逐字节相同；BF16 sink1/LSE0 与 sink0/LSE1 的 ASC 则分别与同规格 accepted8bbe 逐字节相同。对全部 typed VF、完整 exterior、roots 与 ACK 的审阅支持本次编译族选择已生成预期数学。NoSink 普通最终化的实际角色是 vf14，不能跨 flags 硬套 vf13。

采用条件的依据是上一轮真实不同 flags 的 scalar frame 结果，而不是 case_id 或计时选路。非dense在当前公开 pair-index 路由已被 sparse ORI、无CMP、matching layout 等条件隐含约束；显式保留它可封闭已观察的七字段编译族，不表示 dense 不能优化。增加的源码成本只有私有静态 bool 的传播，设计上没有新增 runtime branch；完整机器 scalar/argument 资源仍必须按真实产物验收，不能由 const_expr 名称保证零成本。

适用范围：本次固定安装包、CANN9.3、Ascend950PR_9579/DAV3510 和所列四个实际编译族。证据等级 source_observed，未测的其他 heads、multi-batch BSND/TND、PA/dense、其他平台/版本不能继承通过；设备精度、完整主 kernel 耗时和收益均未知。metadata producer 不计入用户要求的主 kernel 耗时。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **0 次**（adopted 0 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `dsl-private-constexpr-family-routing`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/source-8bbe026/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/batch01-review/actual-generated-proof.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/batch01-review/specialization-owner-proof.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/predicate-and-route-proof.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round13/batch01-review/machine-review.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round14/exact-edit-boundaries.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4-archive.json)
