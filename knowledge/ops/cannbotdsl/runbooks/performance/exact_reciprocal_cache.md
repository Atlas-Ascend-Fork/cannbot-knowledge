---
type: Runbook
title: 同一分母重复做除法：倒数缓存的额外成本与失败经验
description: 归一化的多个输出块反复对同一分母做除法时，评估提前计算倒数的代价；本次缓存候选没有建立净收益并被淘汰，保留状态覆盖、额外写入和数值失败边界。
tags:
- task.optimization
- topic.memory
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round5/implementation-contract-round5_final_reciprocal_cache.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round5/codegen-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round5/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round5/all-measurements.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round5/reciprocal-probe/boundary-result.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round5/reciprocal-probe/evidence-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round5/reciprocal-probe/diagnose-result.json
  role: evidence
created_at: '2026-11-26T10:00:29Z'
updated_at: '2026-12-01T03:26:36Z'
platforms:
- '950'
---

# 同一分母重复做除法：倒数缓存的额外成本与失败经验

## 症状与触发条件

多个输出块需要相同的归一化系数，却在各块重复计算同一个分母的倒数。减少除法只是候选方向，缓存写入、读取和状态寿命也有成本；本卡记录一次未获益且存在未定位数值边界的尝试，用于决策与避错，不能当作默认采用方案。

多个输出片重复计算同一行的 `1/max(sum,1e-30)`。若 sum 已在 finalize 最终确定、存在独立缓存区、全部消费者能在槽覆盖前完成，可评估将精确 FP32 倒数提前计算。这里讨论真实 VDIV，不包含近似 reciprocal 或改变浮点重关联。

## 快速检查与诊断路径

1. 核对分母何时最终确定、缓存区与前 M 状态/LSE 是否独立，以及消费者到槽覆盖的时序。
2. 保留标准几何 PASS 和异常位模式 FAIL，先保存可复现 tensor；未定位的 sparse 边界继续排除。
3. 查实际加载的精确 VDIV，再比较完整候选；本次 R5 未获益，最终保留 R4。

## 候选实现与状态槽时序

原 `update_o` 按行、输出半块重复除法；候选在 `finalize_softmax_state` 的同一 VF 内，用原 max 和 FP32 VDIV 计算一次向量倒数，写既有 `2*M` sum buffer 的后 M 区，输出更新按 row 广播读取。前 M 的 sum/max、LSE 读取、输出乘加和 RN cast 顺序保留。

M 是实际归一化行数，Dv 为输出通道；每次 finalize 对应的 `M*ceil(Dv/256)` 次重复向量除法变为一次，广播数量不减。公开固定 M 路径只覆盖 8/16/32/64；内部 M24 有特殊偏移，不能据此扩展公开支持。不能用 Q 转换高度代替 M，也不能把填充行都叫有效 head。

槽时序必须独立成立：本次 finalize 在 t+3，最终输出/LSE 在 t+4，下次同槽最早写在 t+5。保持原 first/nonfirst、last/nonlast、非末 tile 分支及 VST_VLD。缓存复用既有容量，但每次 finalize 增加 `4*M` 字节 UB 有效 store、inv 活跃值及更早的除法依赖，反汇编帧访问有增有减。

## 实测结论：本次候选淘汰

SFA R5，父版 `9a0f10c9ed3c86853b77225e94cbe0b4992f9ab0`，候选 `6d7f044183c178b77f65b29b62f04825029dfecb`，Ascend950DT_9582 / CANN 9.2.0 / DSL 0.8.0。17 个改变的生成程序、5 个实际加载的反汇编记录确认精确 VDIV 机制生效，没有采用近似倒数或 FMA 重关联。

| 比较 | 完整调用比 | 决策 |
|---|---|---|
| 冻结 R4 / R5 候选，完整 19 例 | 0.991890×，8 快 11 慢 | 按原规则淘汰，交付保留 R4 |
| 同期父控制 / 候选，完整 19 例 | 1.000351× | 未建立可采用的净收益 |
| 同期改变 17 例 / 未改 sparse2 | 1.001993× / 0.986508× | 保留对照波动，不扩大归因 |

不能把保留版 R4 的轮比 1.0 写成被测 R5 的成绩，也不能将 audit 分支 HEAD 当成交付身份。原数值主表仍为 19 PASS 加原 host 拒绝；

## 已发现的失败边界

标准几何探针 40 调用/20 对逐位通过。异常位模式边界计划 24 调用，只执行 20 后停止；M4/FP16/phase1 的一对出现 **17 个输出元素**逐位不同，front_sum 相同。原失败张量未保存字节，仅有 SHA 和计数；后来 4 次诊断未复现，不能撤销原失败，或推断 partial-store 是根因。首次探针在上板前失败也单独保留。

因此整个 `active_m` 稀疏路径排除，包括未冻结 H64 形状；不是仅排除两条已测 case。不能推断所有小 M 均失败，也不能用固定 M 标准 PASS 解除该排除。

## 可复用决策、验证与回退

少 VDIV 只有在新增 store、寄存器活跃期和依赖位置的完整成本更低时才可能获益。本次可稳定复用的是成本核算与失败边界，不能将本候选作为已获益默认实现。

新方案先保存可复现的输入、状态、输出 tensor，验证分母极端值、前 M 状态、LSE、两槽覆盖和连续调用；再查实际加载指令与全调用时间。缓存造成新精度失败、过早覆盖或不获益即回原重复除法。只有定位失败并验证修复，或冻结不依赖该失败路径的新缓存位置/寿命方案，才有依据重试；四次诊断 PASS 不能替代该证据。

## 复核口径与适用范围

历史实测仅覆盖 Ascend950DT_9582 / DAV_3510、CANN 9.2.0、CANNBot-DSL 0.8.0。时间为一次公开调用关联的全部 MIX kernel TaskDuration 之和，排除 Python、dlopen、JIT 和分配。每 case 三个独立进程结果取中位数，全 19 例按 `exp(mean(log(baseline_us/candidate_us)))` 聚合；每轮 114 条正式记录全部保留，没有抖动过滤。warmup/replay 不增加独立样本数。

冻结父基准与同期重新测量的父控制分别报告，后者用于归因参考；三进程观测不构成精确因果倍率或统计显著性保证。原函数、seed、FP64 golden、native 对照和 RelativeErrorChecker 保持，FP16 容差为 `2^-10`、BF16 为 `2^-7`。功能库存为 19 条原 checker PASS 加 case20 原 host ValueError（N1=4/N2=2/D64），拒绝项没有 kernel 或性能时间。新算子、shape、设备或工具链按本卡条件重新验证。

## 证据定位

本卡只引用 [sfa-performance-optimization-task1](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/README.md) 的原始优化记录，固定提交 `83c59b5c98d6459f0d0688e244ebcdc3c728b861`；公开语料提供优化前代码、优化后代码、轨迹和优化记录四类数据。下列路径均相对 task 根目录，可通过[记录索引](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/record-map.json)定位；原文件与归档文件的 SHA、路径和引用归一化见[提取清单](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/provenance.json)。公开语料可匿名下载，本次已核对所引证据与原固定来源逐字一致；不新增设备采样或验证事件。

- 原始优化记录：`optimization_records/run/analysis/round5/implementation-contract-round5_final_reciprocal_cache.json` 的 `/required_features`，`optimization_records/run/implementation/round5/codegen-evidence.json` 的 `/mechanism`、`/costs`。
- 边界：`optimization_records/run/analysis/round5/reciprocal-probe/boundary-result.json` 的 `/pairs/9`、`/calls`、`/status`；`optimization_records/run/analysis/round5/reciprocal-probe/evidence-summary.json` 的 `/numerical`、`/selected_geometry_calls`；`optimization_records/run/analysis/round5/reciprocal-probe/diagnose-result.json` 的 `/results`。
- 淘汰：`optimization_records/run/implementation/round5/effect-summary.json`、`optimization_records/run/implementation/round5/selection.json` 的 `/selection_basis`、`/source_attribution`、`/candidate`、`/selected`，及候选逐例 CSV、全部 114 条测量。
- 历史 R5 `csrc/ops/sparse_flash_attention/python/*_arch35_r5.py` 的 `finalize_softmax_state`、`update_o`，与固定 R4 父版对照。

检索词：精确倒数缓存、VDIV、归一化、finalize、状态槽、额外 UB store、少指令不获益、失败路线。
