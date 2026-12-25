---
title: 稀疏不规则输出让 SIMD 退化成标量循环：aiv_scalar_time ratio 0.80 以上先换架构路径
summary: 每行输出长度由逐行 nnz 决定的稀疏索引算子，SIMD 写法退化为逐行标量 GetValue 循环，kernel 时间随行数线性增长。msprof PipeUtilization 采集后 aiv_scalar_time ratio 不低于 0.80 即判标量主导；编码层微调预计只有 15-30% 收益，先评估 SIMT 混合路径或 host 侧负载均衡重构。
use_when:
  - msprof 的 op_summary.csv 里 aiv_scalar_time ratio 在 0.88 上下，vec ratio 只有 0.007
  - CSR 转 COO、SpMV rowPtr 遍历类 kernel 把减法搬进 Vector pipe 后，总耗时几乎没降
  - kernel 已把 rowPtr 差值用 Subs/Sub 向量化预计算，读取预计算结果仍要逐行 GetValue
  - 同等 nnz 总量下，行数多的场景远慢于超大单行场景
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/profiling, domain/compute-vector, symptom/perf-regression, mechanism/scalar-bound, technique/probe, api/GetValue, api/Subs, api/Duplicate, api/DataCopyPad, api/PipeBarrier, api/GetAivCoreCount, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/simd.md
---

# 稀疏不规则输出让 SIMD 退化成标量循环：aiv_scalar_time ratio 0.80 以上先换架构路径

## 适用条件

- 稀疏索引与格式转换类算子：每行输出长度由该行 nnz 决定且逐行不规则（CSR↔COO、CSC↔COO、SpMV rowPtr 遍历族）。稠密 elementwise 算子每行等长、可纯向量化，不触发这种退化。
- 实测平台：Ascend 950PR（npu-smi 25.7.rc1），CANN 9.0.0-beta.2，AIV-only kernel。`GetAivCoreCount()` 在该设备返回 56。
- 不覆盖含 AIC cube pipeline 的非 AIV-only kernel，其 op_summary.csv 列布局与 ai_vector_core.db 逐核数据路径未验证。

## 要点

**判别看两个信号。** 一是时间形态：kernel 时间与行数 m 线性正比、与 nnz 弱相关；同等 nnz 总量下，行数多的场景远慢于超大单行场景。二是流水占比：用 msprof 采集 kernel 级流水占比，op_summary.csv 的 `aiv_scalar_time(us)` 列（第 41 列）后的 ratio 即 scalar pipe 占比，不低于 0.80 判标量主导。

```bash
msprof --output=<out_dir> --ai-core=on --aic-metrics=PipeUtilization --task-time=on --ascendcl=on \
  <perf_app> <m> <nnz> <warmup> <iters> <idxBase> <dist>
```

950PR 上的实测对照（CSR→COO 行索引展开算子，even 分布每行约 0.5 nnz）：

| 场景 | 行数 m | nnz | scalar ratio | vec ratio |
| --- | --- | --- | --- | --- |
| small | 128 | 64 | 0.889 | 0.006 |
| medium | 4096 | 2048 | 0.903 | 0.007 |
| large | 65536 | 32768 | 0.901 | 0.007 |
| 超大单行 | 1 | 100000 | 0.628 | 0.237 |

**补一个超大单行对照，把两种瓶颈形态分开。** m=1 时标量循环只执行一次 GetValue，scalar ratio 降到 0.63、vec 升到 0.24，瓶颈转移到 Duplicate 写出。逐行不规则场景该消除的是标量循环，超大单行场景该优化的是写出路径；两者优化方向相反，把超大单行的结论外推到多行场景会做反功。

**机制。** 每行输出长度等于该行 nnz 且逐行不规则，单条 Vector 指令无法统一处理多行，输出写入只能逐行做。即使把 `rowPtr[i+1]-rowPtr[i]` 与 `rowPtr[i]-idxBase` 用 `Subs`/`Sub` 在 Vector pipe 向量化预计算进 UB、用 `PipeBarrier<PIPE_ALL>` 完成 V 到 S 的同步，读取预计算结果仍是逐行标量 `GetValue`（标量从 UB 读，延迟高），随后 `Duplicate` 加 `DataCopyPad` 单行写出。循环次数随 m 线性增长，scalar pipe 占比 80% 以上。

**处理先选架构路径，编码层微调是次选。** 标量循环是输出长度不规则带来的结构性限制。成员变量外提、循环内对象外提、idxBase 模板化这类编码层优化预计只有 15-30% 收益，scalar 占比仍在 60% 以上，改完依旧是瓶颈。ratio 不低于 0.80 时直接评估两条架构路径：SIMT 混合路径（线程直访 GM，逐行不规则长度不再是向量化障碍），或 host 侧负载均衡重构。SIMT 混合路径在该算子上没有实测收益记录，改写前先立 A/B 基线。

## 验证与边界

- 实测结论：Ascend950PR 与 CANN 9.0.0-beta.2 上，4 个 even 分布场景 scalar ratio 一致落在 0.88-0.90，超大单行场景 0.628/0.237；时间与 m 线性正比、与 nnz 弱相关。
- Ascend910B（arch22）与 Ascend950DT 未采集。SCALAR BOUND 形态按同为 AIV SIMD 模型推断可迁移，ratio 具体数值未验证。
- 15-30% 是编码层优化的预期收益，不是实测值；SIMT 混合路径未实现，无实测数据。
- 采集口径依赖 AIV-only kernel 的 op_summary.csv 列布局，换 kernel 形态或 CANN 版本后先核对列名与列序再用。

## 来源与关联

- 来源：simd.md（`ops/ascendc/runbooks/performance/`），支持判别阈值、四组实测占比与标量退化机制。
- 循环内 GetValue 读 GM 的开销与批量预载见 [标量 GM 读开销与预载](../compute-efficiency/scalar-gm-read-preload.md)。
- 散写与逐元素间接寻址场景的执行模型选型见 [SIMD 与 SIMT 的选型](../../implementation/compute/simd-vs-simt-selection.md)。
- 流水占比高不等于瓶颈的判别探针见 [流水占比高不代表瓶颈](pipe-ratio-not-bottleneck.md)。
- 单指令理论吞吐口径见 [SIMT 与 Reg 向量接口的理论吞吐读表口径](instruction-theoretical-throughput.md)。
