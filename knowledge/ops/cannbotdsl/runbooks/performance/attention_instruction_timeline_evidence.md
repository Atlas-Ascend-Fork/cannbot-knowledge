---
type: Runbook
title: 怎样用 NPU 指令时间线定位优化方向，而不把采样等待直接当作可获得的加速？
description: 指令 timeline 诊断先绑定采样、源码与执行段；静态指令数、流水占比和主核微秒属于不同证据。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/root-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/tool-source-evidence/biu_timeline.cpp
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/timeline.md
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/attempt-1/capture/OPPROF_20261123065751_LDJBIDWPVSZIYHNU/trace.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/timeline-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/instrumentation-identity.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/handoff.json
  role: evidence
created_at: '2026-11-30T11:56:34Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 怎样用 NPU 指令时间线定位优化方向，而不把采样等待直接当作可获得的加速？

## 症状、范围与诊断入口

指令 timeline 诊断先绑定采样、源码与执行段；静态指令数、流水占比和主核微秒属于不同证据。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：怎样用 NPU 指令时间线定位优化方向，而不把采样等待直接当作可获得的加速？

Answer：先绑定真实输入、生产 launch 形态、生成源码、编译参数与实际加载二进制，再查看按时间排序的管线事件、PC 和源码行。时间单位必须查证采集工具当前版本，不能只看可视化显示字段。本次 msopprof 提交 16beabbbb76f12136cc940866990b7f3e0289602 的 ts/dur 用周期除以 MHz，数值单位是 μs；displayTimeUnit=ns 只是显示设置，不能再换算一次。

本机 Q64/K128 主核的一次 InstrTimeline 捕获取得 1,493 个有时间区间的 PC 事件，1,164 个可映射到逐字一致的生成源码；原生产启动保持 28 AIC/56 AIV，实际只采到 6 组 AIC+双AIV、18 个对象。工具不展开 SCALAR 和 VF 内部指令，密集事件可能丢失，因此事件空白不等于流水空闲，18 个对象也不能证明全核负载均衡。

可复核线索是 core0 AIC 的 PIPE_MTE1 flag3 等待 2.930909–7.209091 μs（4.278182 μs），同段还观察到 AIV 的稀疏 KV 搬运。下一步应沿生成源码找该 flag 的生产者、消费者、循环迭代、buffer 槽位和复用关系，再提出发射顺序或数据搬运方案。仅有时间重叠没有证明两事件属于同一 tile，不能把 4.278182 μs 当作确定可删除的成本，也不能凭单次采样预测全部 case 的收益。

测量边界：该会话有工具 replay/插桩，不与自然缓存正式主核中位数混算；日志没有独立清 L2 成功收据，重放总次数与丢失比例保持 unknown。真实加载原 .so、dump 的原设备 .text 和工具内部插桩派生对象分别记录。工具未持久化派生设备 ELF，就不声称它与原核字节相等。

适用范围：Ascend950PR_9579、DSL0.8.2、本机 msopprof26.3.0.dev202611040100、同 Q64/K128 主核指令。本次原 checker 与已验证输出逐元素一致；原CSV设备0而实际绑定app/runtime0→physical4，尚未做msopprof专属命名空间校准，所以只作支持性诊断，不能借用另一个工具的校准转成正式性能证明。方案收益仍需另按冻结主 kernel 协议对照测量，metadata 不计入该指标。

证据状态：profile_verified（真实采样与身份/输出证据），不是优化因果收益已验证。原trace、完整边界、源码单位核验与交接收据均保存在index引用的文件。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **8 次**（adopted 6 / rejected 0 / background 2），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-instruction-timeline-evidence`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/root-review.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/tool-source-evidence/biu_timeline.cpp)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/timeline.md)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/attempt-1/capture/OPPROF_20261123065751_LDJBIDWPVSZIYHNU/trace.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/timeline-summary.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/instrumentation-identity.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-comparison-20261123/analysis/round2/main-timeline/handoff.json)
