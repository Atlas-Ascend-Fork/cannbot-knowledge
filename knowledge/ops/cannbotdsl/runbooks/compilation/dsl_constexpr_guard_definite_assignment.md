---
type: Runbook
title: CANNBot-DSL 中逻辑等价的 constexpr 条件为何仍报 FE201，如何修复并保持内层循环的成本边界？
description: constexpr 逻辑等价仍可能触发确定赋值失败；核对定义与消费的实际静态条件，不修改生成 ASC 掩盖源码问题。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/candidate-private-source.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/compile-diagnosis/replay_frontend_assignment.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/candidate-private-source.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/attempt-commit.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/compile-main-execution.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/boundary-builds/candidate/h64-bf16-sink1-lse1-single-main/result.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/boundary-builds/candidate/h64-bf16-sink1-lse1-single-main/exception.txt
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/compile-diagnosis/same-scope-repair-proposal.json
  role: evidence
created_at: '2026-11-30T11:56:36Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# CANNBot-DSL 中逻辑等价的 constexpr 条件为何仍报 FE201，如何修复并保持内层循环的成本边界？

## 症状、范围与诊断入口

constexpr 逻辑等价仍可能触发确定赋值失败；核对定义与消费的实际静态条件，不修改生成 ASC 掩盖源码问题。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：CANNBot-DSL 中逻辑等价的 constexpr 条件为何仍报 FE201，如何修复并保持内层循环的成本边界？

Answer：在本次固定的 DSL0.8.2 前端中，确定赋值分析把 const_expr 的整个参数 AST 作为一个条件项。变量定义在 const_expr(A and B) 下，随后却在两层 const_expr(A)、const_expr(B) 下读取时，分析器未必会推导这两种写法的逻辑等价性；可能报 FE201_UNBOUND_REGION_STATE。这不是说 constexpr 中不能使用 and，也不是 Python 变量作用域规则改变。

本次 Prefill 候选2d5a90a在循环外的复合条件下定义宽地址视图 byte_offsets 和 base_byte，在循环内的两层条件下读取，实际完整编译在前端失败，未生成ASC或SO。对固定安装包的 _DefiniteAssignment 重放该方法AST，可见4个未赋值读取；仅把定义侧改为与使用侧相同的两层条件后变为0个。

采用的修订结构是：

```python
if const_expr(full):
    if const_expr(presorted):
        offsets = make_offset_view(...)
        base_byte = ...
for pair in ...:
    if const_expr(full):
        if const_expr(presorted):
            use(offsets, base_byte, pair)
```

这是说明结构的伪代码。修订后的真实源码8deb643/d17b保留view与批量基址计算在循环外的源码位置，没有采取“移入每pair分支再假定编译器会提升”的写法。后者可能引入重复标量表达式，应另行核查，不能默认没有成本。此次修订仅更改条件写法，未改变索引排序、地址代数、缓冲容量、流水或数学计算。

实际重新编译的H64/BF16/sink/LSE/single-batch模板已生成ASC和SO；编译脚本、加载源绑定脚本及环境脚本与失败尝试字节相同。这比窄AST重放多验证了一层，但仍不是设备功能、自动同步、UB资源安全或性能验收；其他模板、真实宽地址和完整主核耗时需各自验证。最终机器指令、寄存器与提升行为也不能仅凭源码位置断言。

适用范围：固定DSL0.8.2前端实现SHA b76fe7b61604a675490203d32468410e515581a2806ace693023774c48d1bf9d及所列两次尝试；其他版本应重新核对。证据状态为源码、窄前端重放和一次真实编译成功；不包含任何NPU性能结论。来源与SHA见dsl-constexpr-guard-definite-assignment.sources.json。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **3 次**（adopted 3 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `dsl-constexpr-guard-definite-assignment`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/candidate-private-source.py)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/compile-diagnosis/replay_frontend_assignment.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round6/candidate-private-source.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/attempt-commit.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/compile-main-execution.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/boundary-builds/candidate/h64-bf16-sink1-lse1-single-main/result.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/boundary-builds/candidate/h64-bf16-sink1-lse1-single-main/exception.txt)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round5/compile-diagnosis/same-scope-repair-proposal.json)
