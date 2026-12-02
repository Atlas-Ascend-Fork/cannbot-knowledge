---
type: Runbook
title: 怎样借鉴 FlashMLA 的向量地址准备，在同一索引槽中生成64位字节偏移，并判断是否值得采用？
description: 同槽宽字节偏移须绑定物理根、地址宽度和复用时序；槽名相同不保证访问同一数据，最终转宽不修复溢出。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/immutable-main-module-snapshots/baseline/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/immutable-main-module-snapshots/candidate/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/root-formal-all9-result-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round5/source-evidence/flash-prefill-kernel_body.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/formal-all9/result.json
  role: evidence
created_at: '2026-11-30T11:56:36Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 怎样借鉴 FlashMLA 的向量地址准备，在同一索引槽中生成64位字节偏移，并判断是否值得采用？

## 症状、范围与诊断入口

同槽宽字节偏移须绑定物理根、地址宽度和复用时序；槽名相同不保证访问同一数据，最终转宽不修复溢出。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：怎样借鉴 FlashMLA 的向量地址准备，在同一索引槽中生成64位字节偏移，并判断是否值得采用？

Answer：先区分可借鉴的分工和必须保留的语义。FlashMLA 的 Prefill 在 VF 中准备64位地址 offset 与 stride，标量 Gather 从 UB 读取后发 DMA。DSL d03 已在同槽 VF 做 uint32 成对排序，但仍在标量循环内把两个索引各乘以1024。R6候选8deb把这一缩放移入现有 VF：排序后以 low=index<<10、high=index>>22 组成完整64位字节 offset，再交错存入同一 RingBuffer 槽；标量侧用64位 view 读取，TND批次基地址的字节换算放在 pair loop 外，pair差值/stride和 DMA目的位置保持原规则。这里只学习地址准备的分工，不复制Flash不同的invalid、排序和数学路径。

本实现只覆盖 DAV3510、ORI、线性KV、N64合法路径中的完整64索引块。producer与延迟consumer采用同一full64条件；原full16、残余尾块和非目标路径保留。每槽由64个int32增加到128个int32，双槽深度仍为2，合计多512B/AIV；没有新增VF发射、GM地址表或流水阶段。生成代码的槽别名、生产/消费代次、MTE2→V→S以及下一代覆盖的依赖必须逐项核对。不能把64位视图误当成32位offset，也不能先以32位相乘再扩宽。

收益要计入额外VF指令、扩大后的UB槽、64位读取、同步和编译布局。实际主模板packing VF从8条变为10条指令；本候选实际峰值UB259584B，所有生成VF的局部stack/argument stack为0，但整核标量spill并非零成本或已量化。该二进制资源准入采用已验证分配加保守2048B框架预留，余512B；不能据此宣称任何工具链都可用相同容量，也不能把通用VF默认栈预留机械叠加到实际零VF栈的报告上。

地址验证必须实际跨越4GiB。本次分配4295098368B的真实KV张量，选中128行，其中64行起始字节偏移≥2^32；原版与候选在同一device allocation上运行，输出、LSE和metadata完全相等，双方均通过原始oracle。仅初始化选中行，并对这128行做双射重标号形成等价紧凑golden，保持mask、顺序、scale和sink。CPU算术证明、同槽生成证明和真机数值证据相互补充；没有内存事务trace时，不把它说成硬件地址事务追踪。原9例、40个边界配置、4次第二独立构建重跑及1个宽地址配置，共50配置、54次候选比较；不能计作54个独立输入。

本次Ascend950PR_9579、DSL0.8.2/CANN9.3的正式9例采集为同卡六进程ABBAAB，每例每侧3个样本，每次20预热后选第21次主核Task Duration；1134次主核与1134次metadata，54个目标观察。metadata生产单列，主核内部地址准备全部包含。相对d03，8deb全9中位数几何加速1.012979559×，5例变快、4例变慢。Q256/K128为31.168→30.322μs；Q1/K640为12.628→13.091μs；Q4096/KV32768为1022.270→939.979μs。所有固定样本都保留，不按耗时筛掉负样本。

长Q存在明显波动：Q4096/KV4096的基线三样本范围934.585–1059.050μs，候选940.109–1031.810μs，范围重叠；不能把中位数约9%的差值直接归因于标量乘法消除。原9例仍有1个已知精度失败保持不恶化，全部out/LSE精确等于d03，未修改golden或容差。profile_verified表示生成、功能和正式测量可追溯，不等于稳定机制收益或全部输入超过Flash已成立。后续优化应继续解释小Q退化、长Q离散及剩余Scalar/搬运成本；源代码、全部原始样本及复核见同名sources.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 1 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-same-slot-wide-byte-offset`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/immutable-main-module-snapshots/baseline/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/immutable-main-module-snapshots/candidate/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/root-formal-all9-result-review.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round5/source-evidence/flash-prefill-kernel_body.h)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/formal-all9/result.json)
