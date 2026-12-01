---
type: Runbook
title: 同一份中间数据反复读取：复用数据并保护归约状态
description: 向量计算分多遍读取同一份中间数据时，检查能否在同一 VF 内复用；说明如何保持归约状态、核对新增成本，以及历史整体收益归因不足的边界。
tags:
- task.optimization
- topic.memory
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round1/implementation-contract-round1_score_resident_softmax.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round1/codegen-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round1/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round1/all-measurements.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round1/cursor-probe/evidence-summary.json
  role: evidence
created_at: '2026-11-26T10:00:29Z'
updated_at: '2026-12-01T03:26:36Z'
platforms:
- '950'
---

# 同一份中间数据反复读取：复用数据并保护归约状态

## 症状与触发条件

向量计算分成多遍处理同一份输入，重复访问 UB，并重复加载归约结果。先从源码或生成物确认重复读取的是同一份未改变的数据，再判断能否合并计算；仅有访存慢或带宽低的现象还不足以选用本方法。

同一个向量函数（VF）先逐行读取 FP32 score 求 max，再逐行读取同一 score 计算 exp、sum 和 P，产生重复 UB 读取。两段使用相同行序，score 在中间不被修改，且第二段能紧接第一段执行时，可以在同一 VF 内保留 score。跨 VF、生产者可能覆盖 score、或新增活跃值无法承受时，不满足前提。

## 快速检查与诊断路径

1. 从生成物核对同一 VF 是否存在两次相同 score load；确认两段行序一致且中间没有覆盖。
2. 先比较双游标、顺序游标和无游标状态写探针；采用已通过的状态写表达后再合并行循环。
3. 保持原数值 checker、状态生命周期及完整调用对照，按结果决定保留或回两遍实现。

## 处置方法

把“遍历所有行求 max → 遍历所有行算 exp/sum/P”改为“每行只加载一次 → 求该行 max → 复用寄存器算该行 exp/sum/P”。保持行序、归约树、scale、exp、P 的 RN 舍入与 NZ 写入位置。

SFA 的四个 full-rest softmax 路径中，N=256 保留四个 FP32 score 向量，N=128 保留两个。每行 max 和 sum 仍各写两份，位置为 `2*row`、`2*row+1`，分别调用两次 `rr.vstore_first`；局部 state view 偏移为常数 0。循环后保留 `rr.vmem_bar("vst_vld")`，再按原表达式计算 old-state rescale 和 sum 合并。不能因为 score 已在寄存器中就删除状态依赖。

这里的关键修复是状态写表达：直接将两套 StoreUnalign 游标放进融合行循环，在 32/64 行探针中均失败；顺序游标控制和 scalar 修复均逐位通过。最终候选采用四次无游标 lane store。该观测只否定本次双游标写模式，未定位为硬件缺陷，也不否定所有 StoreUnalign 用法。

## 历史验证结果

历史设备为 Ascend950DT_9582 / DAV_3510，CANN 9.2.0、CANNBot-DSL 0.8.0；对应 R1，`4582b3a995e3f3189f2ad9d48e83c45028ff992d → 0a1d25ca8b25aa007c372bb7a15d371ffeaa80d5`。

| 观察项 | 结果 | 可以得出的结论 |
|---|---|---|
| 生成代码 | 一次行循环，score load 数减半，省去 max 再次广播读取 | 重复读取确实消除 |
| 冻结父基准 / 候选，完整 19 例 | 1.132975×，按原 median_v1 规则保留 | 是历史选中结果 |
| 同期父控制 / 候选，完整 19 例 | 0.997855× | 未建立整体源码净收益 |
| 同期改变 12 例 / 未改 7 例 | 0.995332× / 1.002196× | 不能把 13.30% 全归因于本方法 |
| case5 三对 | 候选均慢约 3–4% | 迁移时必须保留该反例 |

原功能集合为 19 例原 checker PASS，另 1 例保持原 host 拒绝。

## 成本、边界与回退

新增每行四次标量 lane store，并延长 score 和 old state 活跃期。代表编译记录 N256 使用 7–9 个向量寄存器，N128 使用 5–7 个；未增加显式 UB/L1/L0 容量，但没有全程序 spill、occupancy 或指令缓存收益证明。具体抵消成本及 case5 变慢根因仍未知。

迁移时先独立复核两份状态布局及写入原语，再回归 first/nonfirst、sink、尾行、多次连续调用和原数值标准；确认实际生成物不再重复加载。出现状态不等价、资源压力或完整调用持续退化，回原两遍实现。重复采相同代码的快样本不能填补归因缺口。

## 复核口径与适用范围

历史实测仅覆盖 Ascend950DT_9582 / DAV_3510、CANN 9.2.0、CANNBot-DSL 0.8.0。时间为一次公开调用关联的全部 MIX kernel TaskDuration 之和，排除 Python、dlopen、JIT 和分配。每 case 三个独立进程结果取中位数，全 19 例按 `exp(mean(log(baseline_us/candidate_us)))` 聚合；每轮 114 条正式记录全部保留，没有抖动过滤。warmup/replay 不增加独立样本数。

冻结父基准与同期重新测量的父控制分别报告，后者用于归因参考；三进程观测不构成精确因果倍率或统计显著性保证。原函数、seed、FP64 golden、native 对照和 RelativeErrorChecker 保持，FP16 容差为 `2^-10`、BF16 为 `2^-7`。功能库存为 19 条原 checker PASS 加 case20 原 host ValueError（N1=4/N2=2/D64），拒绝项没有 kernel 或性能时间。新算子、shape、设备或工具链按本卡条件重新验证。

## 证据定位

本卡只引用 [sfa-performance-optimization-task1](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/README.md) 的原始优化记录，固定提交 `83c59b5c98d6459f0d0688e244ebcdc3c728b861`；公开语料提供优化前代码、优化后代码、轨迹和优化记录四类数据。下列路径均相对 task 根目录，可通过[记录索引](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/record-map.json)定位；原文件与归档文件的 SHA、路径和引用归一化见[提取清单](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/provenance.json)。公开语料可匿名下载，本次已核对所引证据与原固定来源逐字一致；不新增设备采样或验证事件。

- 原始优化记录：`optimization_records/run/analysis/round1/implementation-contract-round1_score_resident_softmax.json` 的 `/required_features`，`optimization_records/run/implementation/round1/codegen-evidence.json` 的 `/representatives`、`/costs`、`/interpretation`。
- 写状态失败与修复：`optimization_records/run/analysis/round1/cursor-probe/evidence-summary.json` 的 `/variants`、`/decision`、`/limit`；正式采集前初始化中止独立保留在 `optimization_records/run/implementation/round1/v4-initialization-abort.json`，未混入性能样本。
- 选择与对照：`optimization_records/run/implementation/round1/selection.json` 的 `/source_attribution`；逐例 CSV、114 条原始测量均在归档记录内。
- 历史源码定位：运行记录 `worktree` 中，R1 的 `csrc/ops/sparse_flash_attention/python/sfa_d512_arch35_r1.py::softmax_rest_full` 等四条路径；本次核对父子源码差异，不新增设备采样。

检索词：softmax 两遍、score 寄存器复用、重复 UB load、归约状态、StoreUnalign、vstore_first、live range。
