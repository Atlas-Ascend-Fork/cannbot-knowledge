---
type: Runbook
title: 流水控制反复读写任务信息：减少均匀任务的标量访问
description: 流水循环为保存和读取任务字段产生较多标量指令时，检查任务数量是否一致、消费延迟是否固定；满足条件才从循环进度重建信息，保留填充、排空和 buffer 顺序。
tags:
- task.optimization
- topic.implementation.pipeline
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round4/implementation-contract-round4_mla_direct_metadata.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round4/codegen-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round4/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round4/all-measurements.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round4/sequence-gate.json
  role: evidence
created_at: '2026-11-26T10:00:29Z'
updated_at: '2026-12-01T03:26:36Z'
platforms:
- '950'
---

# 流水控制反复读写任务信息：减少均匀任务的标量访问

## 症状与触发条件

计算之外的流水控制反复保存、读取任务编号和首末块标志，可能增加标量开销。需要从源码、生成物或探针确认这部分读写确实存在；标量占比高也可能来自地址计算、分支或其他工作，单凭占比不能采用任务重建。

流水反复向本地标量 CArray 环写入、读回 m/n/first/last 等任务字段，增加控制指令。若每个 query 都遍历相同的 `[0,L)` tile，K≥1、无跳任务或变长，并且每个消费阶段延迟固定，就能从 tick 恢复当前任务。这里删的是标量 metadata 环，不是数据 RingBuffer 或跨引擎消息。

## 快速检查与诊断路径

1. 确认每 query 都遍历相同的 [0,L)，K≥1、阶段 lag 固定且没有跳 task。
2. 用独立 ordinal oracle 比较 active 字段、inactive guard、填充和四步排空，再检查所有 buffer 访问次序。
3. 确认数值 VF 与分配保持，比较完整调用；非均匀任务或时序不等价时保留原 metadata 环。

## 处置方法

令 `L=ceil(K/128)`、`lag` 为阶段延迟，先计算原任务序号，再恢复行和 tile：

```text
t = tick - lag
safe = max(0, t)                 # int64，避免填充期负数除余
m = safe // L
n0 = safe % L
active = 0 <= t < row_count*L
n = n0 if active else -1
first = (n0 == 0); last = (n0 == L-1)
sum_slot = m % 2
valid = min(128, K-n0*128)
```

其他字段在 inactive 时未必与旧环逐字相同，但必须由原 guard 保护，不能消费。保留 tap 0/1/3/4、原嵌套循环、tick 更新、四步 drain；对 active 字段和 inactive 访问条件逐项做等价比较，再删除原 `clock[1] + metadata[64]`。

SFA D512 的 `next_kv` 在 update 后，D576 在第二次 gather 后、update 前，两个位置分别保留。`qk_ub.next_read()`、`next_result(False)` 等 inactive 时的无条件 buffer 读也保留，不能顺便删掉。原数值 VF、QK/PV、分配、自动同步及 ring 所有权不改。

## 历史验证结果

SFA R4，`7fe11201ea310788dd1ab50b7bbd8b675de50666 → 9a0f10c9ed3c86853b77225e94cbe0b4992f9ab0`，Ascend950DT_9582 / CANN 9.2.0 / DSL 0.8.0：

| 观察 | 结果 |
|---|---|
| 代表 case9/10/15 的 AIV 静态指令 | 2904→2146、2968→2082、2024→1455 |
| 数值 VF | 38 个逐字相同 |
| 冻结父基准 / 候选，19 例 | 1.014783×，按原规则保留 |
| 同期父控制 / 候选，19 例 | 1.002010× |
| 同期改变 MLA10 / 未改 GQA9 | 1.003925× / 0.999887× |

标量环访问减少已成立；同期改善较弱，四个改变 MLA 中位数退化，未达到改变组 1.03 预测，不能将冻结轮比 1.4783% 全归因于该方法。数值主表为 19 PASS 加原 host 拒绝。实施最终选中 R4，相对原基线的组合累计比为 1.2224336408475873×，目标 1.3× 未达；该累计不等于本轮源码的独立收益。

## 成本、边界与回退

新增 int64 除余、clamp 和边界判断。L=2/4 的代表生成物可被强度化，不保证任意 K 或运行期 L 都没有除法。删除的 520B 是源码标量结构大小，不代表节省 520B UB/HBM，也没有独立 spill、live-register、ICache 报告。

元数据模型若替换阶段体，就不能证明真实 buffer 生命周期、同步或性能；原语级通过也不证明完整算子能编译。

迁移时先验证 int64 范围、空 worker、填充/排空与全部 guard，再核生成数值 VF 和完整 buffer 访问顺序。变长、跳任务、lag 改变、任务元组不等或原 checker 新失败时回旧环。未改 GQA 波动不归因于本轮源改；关键路径份额和抵消成本仍未知。

## 复核口径与适用范围

历史实测仅覆盖 Ascend950DT_9582 / DAV_3510、CANN 9.2.0、CANNBot-DSL 0.8.0。时间为一次公开调用关联的全部 MIX kernel TaskDuration 之和，排除 Python、dlopen、JIT 和分配。每 case 三个独立进程结果取中位数，全 19 例按 `exp(mean(log(baseline_us/candidate_us)))` 聚合；每轮 114 条正式记录全部保留，没有抖动过滤。warmup/replay 不增加独立样本数。

冻结父基准与同期重新测量的父控制分别报告，后者用于归因参考；三进程观测不构成精确因果倍率或统计显著性保证。原函数、seed、FP64 golden、native 对照和 RelativeErrorChecker 保持，FP16 容差为 `2^-10`、BF16 为 `2^-7`。功能库存为 19 条原 checker PASS 加 case20 原 host ValueError（N1=4/N2=2/D64），拒绝项没有 kernel 或性能时间。新算子、shape、设备或工具链按本卡条件重新验证。

## 证据定位

本卡只引用 [sfa-performance-optimization-task1](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/README.md) 的原始优化记录，固定提交 `83c59b5c98d6459f0d0688e244ebcdc3c728b861`；公开语料提供优化前代码、优化后代码、轨迹和优化记录四类数据。下列路径均相对 task 根目录，可通过[记录索引](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/record-map.json)定位；原文件与归档文件的 SHA、路径和引用归一化见[提取清单](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/provenance.json)。公开语料可匿名下载，本次已核对所引证据与原固定来源逐字一致；不新增设备采样或验证事件。

- 原始优化记录：`optimization_records/run/analysis/round4/implementation-contract-round4_mla_direct_metadata.json` 的 `/required_features/1` 至 `/3`，`optimization_records/run/implementation/round4/codegen-evidence.json` 的 `/mechanism`、`/costs`。
- `optimization_records/run/implementation/round4/selection.json` 的 `/source_attribution`、`/lessons/observed`、`/actual_costs/measured_full_call_costs`；875MHz 慢记录及全部样本保留。
- 历史 R4 `csrc/ops/sparse_flash_attention/python/sfa_d512_arch35_r4.py`、`sfa_d576_arch35_r4.py` 的 `_pipeline_metadata`、`run_vector_pipeline_step`、`pipeline_vector`，与 R3 原环比较。

检索词：流水 metadata、CArray、tick lag、均匀任务、标量环、任务重建、填充排空、inactive guard。
