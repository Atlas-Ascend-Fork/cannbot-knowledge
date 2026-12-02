---
type: Runbook
title: 为什么源码中的72行优化不能直接算本机生效策略？
description: 运行时核数或调度路径异常时，绑定设备、实际加载身份及分发条件；理论核数不能代替真实执行记录。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla_metadata.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/first-dsl/device.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/metadata-probe/summary.json
  role: evidence
created_at: '2026-11-30T11:56:34Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 为什么源码中的72行优化不能直接算本机生效策略？

## 症状、范围与诊断入口

运行时核数或调度路径异常时，绑定设备、实际加载身份及分发条件；理论核数不能代替真实执行记录。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：为什么源码中的72行优化不能直接算本机生效策略？
Answer：DSL的专用72行计划要求rows==72、blocks==32且有CMP；本机实际28 Cube，所以走通用规划。本次B72两模式实测FD AIV数均为0。Flash原静态32核在本机失败，所用参考是此前审计过的可配置28核版本。资源数必须来自运行时，不能把其他核数平台专用计划或源码中的常量当作当前实测路径。
Evidence：D2:61、D2:634；F1:79；first-dsl/device.json、metadata-probe/summary.json。性质：源码条件与实际分工验证。

适用范围：Ascend950/arch3510，当前冻结源码及本机28核；Flash为本机28核适配版。源码机制的单项速度收益未做消融，不能外推到其他核数、shape或同精度胜负。

来源：
- D2：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla_metadata.py`，SHA256 `51e13bd02d35704f99298dd9fdff36ddd82c941a8106c07d8e668d29664ad40a`。
- F1：`<workspace>/perf-runs/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h`，SHA256 `497ea0ddd5ec67c852892cfd20ae44b2c98074726d2e7f0771262081aba2c57f`。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 1 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `runtime-scheduler-path`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/cannbot-dsl/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla_metadata.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/source/FlashMLA/csrc/ascend_kernels/prefill/sparse/config.h)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/first-dsl/device.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/baseline/decode/metadata-probe/summary.json)
