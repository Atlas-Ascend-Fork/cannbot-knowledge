---
type: Runbook
title: 数据格式转换指令多：合并相邻读写并保留正确布局
description: 数据布局转换出现很多小段向量读写时，检查相邻访问能否加宽；以 ND→NZ 为有界实例，保留物理行距、有效行和尾部处理，记录收益、退化和编译边界。
tags:
- task.optimization
- topic.data_movement
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round3/implementation-contract-round3_full_width_ndnz.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round3/codegen-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round3/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round3/all-measurements.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round3/sequence-gate.json
  role: evidence
created_at: '2026-11-26T10:00:29Z'
updated_at: '2026-12-01T03:26:36Z'
platforms:
- '950'
---

# 数据格式转换指令多：合并相邻读写并保留正确布局

## 症状与触发条件

输入转为计算所需的数据格式时，连续发出多条短向量读写，格式转换本身产生额外指令。先确认开销位于真实执行的转换路径；本卡处理保持逐元素映射的 ND→NZ 加宽，不把任意格式转换慢都归为同一个原因。

ND→NZ 转换逐行使用 64 个 16 位 lane，而目标路径可一次处理 128 个，产生相邻窄向量 load/store。若两次访问可以合并且逐元素映射不变，可加宽转换。必须先确认真实调用路径、raw/NZ 分配和物理行距；逻辑 rows、行宽 D 与物理 pitch 是三个量，不能由 `rows+1` 猜 pitch。

## 快速检查与诊断路径

1. 从真实调用链与分配记录取得 D、rows、pitch，不能将逻辑行数当物理行距。
2. 逐元素比较原宽度和新宽度的地址映射，检查 D192/D576 的 64-lane 尾 mask 和 pitch33 特例。
3. 先验地址负控，再查生成访问、原数值与连续调用；宽指令减少后仍按完整调用决定采用。

## 处置方法

固定每个有效元素的映射，以 16 个 b16 元素为一个 32B 块：

```text
src(row,c) = row*D + c
dst(row,c) = (c//16)*pitch*16 + row*16 + c%16
```

将两组相邻 64-lane load/store 合成一组 128-lane，store 的块间跨度仍为原 pitch。D512、pitch17 的实例中，源列步长从 64 改成 128，目标基址步长从 `4*272` 改成 `8*272`，`block_stride=17` 保留。D192/D576 末尾只有 64 个有效元素，单独使用 64-lane mask。

| 行宽 D | 原 load/store 对数/行 | 新对数/行 | 尾处理 |
|---|---|---|---|
| 128 | 2 | 1 | 无尾段 |
| 192 | 3 | 2 | 128 + 64 |
| 512 | 8 | 4 | 无尾段 |
| 576 | 9 | 5 | 4×128 + 64 |

case8 实际 rows=16、pitch=33，继续保留 33。证明有效元素恰好写一次、所有向量访问不越分配区，padding 不变且 raw/NZ 不别名；不改 VF 生命周期、ring 读写/槽位、自动同步或 R2 的 pair 排列。只改活跃转换，dense GQA 未调用的 `convert_kv` 不算覆盖。

## 历史验证结果

SFA R3，`c05d20e2b364e89ff2ea9e9bac45b4f63358b07b → 7fe11201ea310788dd1ab50b7bbd8b675de50666`，Ascend950DT_9582 / CANN 9.2.0 / DSL 0.8.0：完整 19 例冻结父比 **1.034173×**，同期全体 **1.029480×**；13 个 KV-active 例同期 **1.043229×**，6 个 Q-only 例 **1.000309×**。这支持活跃 KV 组的小幅净收益。全部 19 个程序都改过，Q-only 是工作负载分组，不能称未改源码控制。

case10 三对 0.9555456176/0.9679015793/0.9626296222，明确变慢；尚无证据归因尾 mask、bank/port 或 spill。原功能主表为 19 PASS 加原 host 拒绝。补充序列共 50 调用，其中 42 PASS、8 compile ERROR；它由原 34 条的 26 PASS/8 ERROR 和后来 16 PASS 组成，不能说所有边界通过。补充失败 ABI 为 B1/S1=2/N1=32/S2=2048/N2=8/Dqk128或192/Dv128/K256/FP16/BSND/causalTrue，原基线、R2、R3 同输入均在加载前编译失败；相近 K256/K512 成功不解除此边界。

## 成本、边界与回退

有效字节与数学计算量不变，D192/D576 每 VF 增加尾 mask。宽访问的端口、bank、编译寄存器成本仍需实测；编译器可能融合 VF，符号静态计数不等于单 VF 时间。

新实例先做地址 oracle、坏 pitch/坏 mask 负控，再查实际访问及原 checker、多次调用顺序和完整调用时间。映射不等、越界、原 checker 新失败或净收益消失时退回 64-lane；不能为了速度把 pitch33 改成17或删尾 mask。要解决 case10，需要其完整流水的新证据。

地址映射验证不代替 NPU 编译、同步、数值和性能验收。

## 复核口径与适用范围

历史实测仅覆盖 Ascend950DT_9582 / DAV_3510、CANN 9.2.0、CANNBot-DSL 0.8.0。时间为一次公开调用关联的全部 MIX kernel TaskDuration 之和，排除 Python、dlopen、JIT 和分配。每 case 三个独立进程结果取中位数，全 19 例按 `exp(mean(log(baseline_us/candidate_us)))` 聚合；每轮 114 条正式记录全部保留，没有抖动过滤。warmup/replay 不增加独立样本数。

冻结父基准与同期重新测量的父控制分别报告，后者用于归因参考；三进程观测不构成精确因果倍率或统计显著性保证。原函数、seed、FP64 golden、native 对照和 RelativeErrorChecker 保持，FP16 容差为 `2^-10`、BF16 为 `2^-7`。功能库存为 19 条原 checker PASS 加 case20 原 host ValueError（N1=4/N2=2/D64），拒绝项没有 kernel 或性能时间。新算子、shape、设备或工具链按本卡条件重新验证。

## 证据定位

本卡只引用 [sfa-performance-optimization-task1](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/README.md) 的原始优化记录，固定提交 `83c59b5c98d6459f0d0688e244ebcdc3c728b861`；公开语料提供优化前代码、优化后代码、轨迹和优化记录四类数据。下列路径均相对 task 根目录，可通过[记录索引](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/record-map.json)定位；原文件与归档文件的 SHA、路径和引用归一化见[提取清单](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/provenance.json)。公开语料可匿名下载，本次已核对所引证据与原固定来源逐字一致；不新增设备采样或验证事件。

- 原始优化记录：`optimization_records/run/analysis/round3/implementation-contract-round3_full_width_ndnz.json` 的 `/required_features/1`，`optimization_records/run/implementation/round3/codegen-evidence.json` 的 `/mechanism`、`/costs`。
- `optimization_records/run/implementation/round3/selection.json` 的 `/source_attribution`、`/actual_costs/measured_full_call_regressions`；`optimization_records/run/implementation/round3/sequence-gate.json` 的 `/known_baseline_failures`、`/gqa_failure_classification`、`/initial_results`、`/continuation_results`。
- 历史 R3 `csrc/ops/sparse_flash_attention/python/*_arch35_r3.py` 的活跃 Q/KV 转换；原 19 例逐项生成代码与测量记录保留。

检索词：ND NZ、布局转换、向量加宽、64 lane、128 lane、物理 pitch、尾掩码、strided load/store。
