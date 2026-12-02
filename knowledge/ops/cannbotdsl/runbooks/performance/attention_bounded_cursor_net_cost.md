---
type: Runbook
title: 用有界游标替换流水控制记录中的动态取模，一定能降低主核耗时吗？
description: 有界游标代替取模可能增加 compare/select 与依赖成本；本例实际 REM 减少但完整主核净退化，候选未接受。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/root-final-acceptance-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/candidate-cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/mechanism-effect-qualification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/immutable-main-module-snapshots/candidate/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/root-retention-registration-repair-review.json
  role: evidence
created_at: '2026-11-30T11:56:37Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 用有界游标替换流水控制记录中的动态取模，一定能降低主核耗时吗？

## 症状、范围与诊断入口

有界游标代替取模可能增加 compare/select 与依赖成本；本例实际 REM 减少但完整主核净退化，候选未接受。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：用有界游标替换流水控制记录中的动态取模，一定能降低主核耗时吗？

Answer：不能只凭取模减少判断收益。本轮保持五槽、14个int64字段、1/3/4拍延迟和绝对pipeline_tick，将四处源级模5改成0..4游标及compare/select回绕。生成代码和功能证据支持这次变换，但全9例同轮实测GM仅0.977034586×，2快7慢，三个大Q耗时增加约5.3%–5.7%。候选3380dc0未被接受，保留8bbe026。该结果否定的是本次完整实现的净收益，不证明所有有界游标方案都不可行。

Q：这种控制变换需要证明哪些等价性？

Answer：初始化必须覆盖14×5=70个精确零值单元，游标相位要与旧绝对时钟对应；各延迟tap、有效标记、字段读写、推进位置和drain都必须同一。不得把未初始化历史、负数取模或提前推进藏在简化模型里。本轮在实际19种专化/20构建上核对生成代码，原数学VF、buffer分配、ACK所有权及外层路由保持；完整59数学配置/63候选比较按原规则通过，原9为8严格通过和1个Q1/K640既有失败精确不恶化。

Q：看到机器REM减少后，还要核对什么？

Answer：分别记录源级变换、实际机器指令和完整主核时延。全部AIC代码保持；本轮AIV静态REM从5处变1处，候选剩余除数3有控制流证据，但三个旧专化中的9处旧除数绑定仍未知，不能用线性扫描某个movi值补造证明。部分专化总指令增加。新增compare/select、依赖深度、寄存器生存期、调度和动态spill各自对时延的贡献未分离；vector stack为0不证明标量或动态spill成本为0。

Q：功能和资源验证能支持多大的结论？

Answer：适用范围为Ascend950PR_9579/DAV_3510、CANN9.3、CANNBotDSL0.8.2的Sparse MLA私有N64 pair-index路径。覆盖H1零活跃head、H2、奇数head、FP16/BF16、TND/BSND、多batch、四种sink/LSE组合、动态长度、FD、独立第二构建和真实超过4GiB地址。新增同地址三次长度序列检查通过原oracle，但这三次没有归档metadata张量值，不能声称它们的metadata逐字节相同。H64生成分配高水位为UB259584B；此前按2048B框架余量推算剩512B，仅是历史算术假设。R11未证明当前C-API的实际保留区满足该假设，因此不能据此批准新增缓冲，详见[UB保留区准入卡](attention_ub_reserve_admission.md)。原布局与历史功能/性能记录保持。固定库存验证不等于任意输入的普遍证明。

Q：完整前后数据和选择依据是什么？

Answer：固定6PID ABBAAB、每例20预热+1target、每侧3样本。按冻结median_v1全9等权GM为0.977034585702×，原始CSV独立复算、同源复测、加载与符合性门禁通过，最终保留父8bbe026；没有剔除慢样本、事后路由拼接或重复采样挑快。正的耗时变化表示变慢。

| Q / KV / K | 最初a095 µs | 同轮R9 µs | R10 µs | 耗时变化 | 历史Flash µs |
|---|---:|---:|---:|---:|---:|
| 1 / 4096 / 128 | 7.378 | 7.124 | 7.267 | +2.01% | 4.727 |
| 1 / 4096 / 640 | 12.334 | 13.365 | 13.206 | -1.19% | 9.686 |
| 64 / 4096 / 128 | 12.580 | 12.529 | 12.794 | +2.12% | 8.939 |
| 64 / 4096 / 640 | 24.904 | 25.648 | 26.125 | +1.86% | 23.981 |
| 256 / 4096 / 128 | 31.582 | 31.407 | 30.306 | -3.51% | 20.626 |
| 256 / 4096 / 640 | 68.457 | 69.668 | 72.253 | +3.71% | 69.431 |
| 4096 / 4096 / 640 | 928.827 | 926.132 | 974.804 | +5.26% | 981.604 |
| 4096 / 8192 / 640 | 927.493 | 923.868 | 976.156 | +5.66% | 980.495 |
| 4096 / 32768 / 640 | 1024.176 | 976.624 | 1031.652 | +5.63% | 977.280 |

全部main和metadata三样本、R9历史报告值见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。2268行原始数据含1134 main与1134 metadata；54个target观测来自6个进程，不是54个独立进程。metadata生产单列并排除，main内部准备、读取、计算、控制、同步全部计时。

Q：怎样区分本轮退化、最初基线和保留版本的累计效果？

Answer：候选直接对最初a095的历史比值为0.973974068055×；同轮父/候选为0.977034585702×。两者不混用，也不连乘轮次收益。R9已接受报告及其原始累计0.993445937539×保持不变，本轮对同一R9的复测单独保存。历史Flash是速度参照，不是本轮成对控制组或精度golden。

Q：后续分析应怎样使用这张负结果卡？

Answer：优先判断完整关键路径，而不是把源级REM数量当作耗时预测；保留具体输入、专化、编译器、资源和所有权边界。重试应有新的实现或机制证据，不能只改采样时机。对尚未验证的循环状态表达、调度或布局方向保留unknown，并通过独立合法方案验证，不以本次失败宣告收敛。

profile_verified表示正负实测和结构证据可追溯，不表示局部指令因果收益已经证明。来源与SHA见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)；发布和阅读不增加实际决策引用。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 1 / rejected 1 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-bounded-cursor-net-cost`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/root-final-acceptance-review.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/effect-summary.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/cumulative-effect-summary.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/candidate-cumulative-effect-summary.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/mechanism-effect-qualification.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/immutable-main-module-snapshots/candidate/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round10/root-retention-registration-repair-review.json)
