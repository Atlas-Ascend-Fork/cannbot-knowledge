---
type: Runbook
title: 把调优实现拆到私有模块后，怎样保证 Native/AOT 路径仍可使用？
description: 私有 kernel Native 打包需核对导出、注册、编译键与实际加载库存；Python 路由成功不能代替部署验证。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/native-closure-proposal.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/native-staging-check/result.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/coordinator-commit.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/source-and-functional-reuse-bridge.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/coordinator-source-isolation-gate.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-build/result.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-import-standalone/result.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-import-package/result.json
  role: evidence
created_at: '2026-11-30T11:56:36Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 把调优实现拆到私有模块后，怎样保证 Native/AOT 路径仍可使用？

## 症状、范围与诊断入口

私有 kernel Native 打包需核对导出、注册、编译键与实际加载库存；Python 路由成功不能代替部署验证。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：把调优实现拆到私有模块后，怎样保证 Native/AOT 路径仍可使用？

Answer：把生产打包清单和注册入口纳入方案范围，再分别验证源码导入、实际构建与安装包调用。JIT能运行、AOT能枚举参数组合，都不能证明私有模块已进入发布包。本次量化Sparse MLA候选21d2add9完成12个local模板编译和67个功能case后，真实生产staging仍因缺私有模块报ModuleNotFoundError；同流程原版a095导入成功，说明问题在候选打包依赖。

修复c6dd232保持三个算子模块字节不变，只在catalog/operators.json的operators.mixed_quant_sparse_flash_mla.native.sources和packaging/native/operator_groups.toml的operators.mqsmla中补入私有源码。公共入口保留唯一mqsmla export，私有副本不重复注册。新增模块、原off/pipe分支、可选参数ABI与metadata依赖必须沿原生产构建路径一起检查，不能用测试目录的sys.path补齐缺包。隔离验证同时控制工作目录和导入路径，避免PYTHONPATH空项把源码工作树重新带入搜索范围。

实际生产构建发布36个唯一变体和wheel；其中26个在生成源码、完整编译参数及已有构建身份匹配后复用二进制，10个实际新编译。随后从隔离wheel解析全部36个Native key，禁止JIT回退和重新编译，并核对实际导入模块属于安装包。CPU解析成功仍不等于设备调用通过：再在require模式执行12个受影响local可选ABI及两种量化模式各自的off/pipe代表路径。

该16项设备检查实际产生32次主核和16次metadata调用，16次installed_hit、0次JIT回退；输出、LSE、metadata与旧候选保存结果精确相同，并记录实际加载SO、符号和进程maps。根节点独立CPU重放审计得到相同结果。这16项复用已有67个数学case中的输入，新增的是安装包/ABI/选路覆盖，不能报告成83个独立数学case，也不能将36次CPU查找说成36种设备调用已覆盖。

适用范围：本次CANNBot-DSL0.8.2、DAV3510的私有模块隔离与Native发布链。该修复证明打包和调用路径可用，不证明主核提速；旧JIT功能记录仍属于原实际运行commit，新commit通过明确的源码/生成/二进制对应关系复用，不能改写旧时间戳或运行身份。正式性能仍需同协议主核对照，metadata单列。来源与SHA见dsl-private-kernel-native-packaging.sources.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 2 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `dsl-private-kernel-native-packaging`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/native-closure-proposal.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round1/native-staging-check/result.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/coordinator-commit.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/source-and-functional-reuse-bridge.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/coordinator-source-isolation-gate.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-build/result.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-import-standalone/result.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round2/native-import-package/result.json)
