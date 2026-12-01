---
type: Runbook
title: 每次只搬一行、搬运命令很多：合并请求并保持索引一致
description: 稀疏取数每次搬运的数据很少、拷贝命令很多时，检查能否合并相邻请求；说明如何保护数据与 mask 的共同索引、重复行和尾部，并核对额外控制成本。
tags:
- task.optimization
- topic.data_movement
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round2/implementation-contract-round2_mla_pair_gather.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round2/codegen-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round2/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round2/all-measurements.json
  role: evidence
created_at: '2026-11-26T10:00:29Z'
updated_at: '2026-12-01T03:26:36Z'
platforms:
- '950'
---

# 每次只搬一行、搬运命令很多：合并请求并保持索引一致

## 症状与触发条件

要取的数据分散，一次只拷贝一行，搬运的数据不多却发出很多短命令。先核对调用次数、单次搬运量和流水证据，区分命令开销与带宽、同步等待；不能只凭搬运效率低就断定合并请求有收益。

逐行稀疏 gather 为每条索引发一条 DMA，行宽固定、单条数据量不大时，搬运命令开销可能暴露。若实际搬运接口能够用两 burst 表达非连续源行，并且下游允许在一个小块内共同置换数据和位置元数据，可尝试合并请求。先确认命令是瓶颈候选；本方法不减少有效 KV 字节或矩阵运算量。

## 快速检查与诊断路径

1. 检查逐行 DMA 命令和行字节对齐，核实双 burst 的 gap 单位、编码范围及原单行 fallback。
2. 逐项比对原索引与 pair 排列，核对 QK/P/V 和 causal 元数据的共同置换、奇数尾及重复多重性。
3. 先做地址与元数据探针，再过原 checker 和完整调用对照，保留退化项。

## 处置方法

原来每 16 行块发 16 次单行拷贝；修改为 8 个相邻 pair。每对取 `lo=min(i0,i1)`、`hi=max(i0,i1)`，按低、高写入原 pair 的两个位置。D 为每行 FP16/BF16 元素数，行字节为 `2*D`；双 burst 只搬两个选中行，不搬中间空隙。

```text
delta = hi - lo
if 0 < delta <= floor(UINT32_MAX / (2*D)) + 1:
    two_bursts(lo, hi, source_gap_bytes=(delta-1)*2*D)
else:
    single_row(lo); single_row(hi)
```

这是地址逻辑示意，实际单位和编码须核对目标工具链。相等索引和溢出走原单行 fallback，保留索引多重性及 64 位源地址边界，不通过限制大 S2 规避溢出。

同时从原输入独立加载 `mask_indices`，仅对完整有效 pair 做同样的 lo/hi 排列，保留奇数尾与 padding，之后保留 `VST_VLD`。输入 GM 索引和 `index_ub` 不改。QK 的列、softmax P 的列、PV 的 V 行和 causal token 身份必须一致；只排序 KV 会令 mask 作用到错误 token。pair 不跨 16 行块或 128 列 tile，在线 softmax 的 tile 顺序不变。

## 历史验证结果

SFA R2，`0a1d25ca8b25aa007c372bb7a15d371ffeaa80d5 → c05d20e2b364e89ff2ea9e9bac45b4f63358b07b`，历史 Ascend950DT_9582 / CANN 9.2.0 / DSL 0.8.0；实际改变 D512/D576 的 FP16/BF16 路径，行字节 1024/1152，均 32B 对齐。

| 比较 | 完整调用几何比 baseline/candidate | 解读 |
|---|---|---|
| 冻结父基准，完整 19 例 | 1.028108× | 本轮保留 |
| 同期父控制，完整 19 例 | 1.037476× | 观测到全体改善 |
| 同期改变 10 例 | 1.073046× | 达到原改变组 1.05 预测 |
| 同期未改 9 例 | 0.999335× | 为改变组的净收益提供对照 |

改变组 9/10 改善，case12 三对约为 0.99605/0.99314/0.99370，均略慢。静态 DMA 指令点 128→24 伴随运行时循环，不能解释成动态命令缩至 24/128 或速度提高 128/24。父 case15/slot2 的 100MHz 慢记录保留；它不是 12 倍源码收益。

原 checker 的 19 PASS 加原 host 拒绝保持。

## 成本、边界与验收

新增 min/max、间隔守卫、分支、动态 stride 和 8 次运行时循环；causal 增加 deinterleave、选择、interleave 与屏障。原 raw/NZ 双槽、L1 布局及 ring 生命周期不变；无额外显式容量不等于没有寄存器或指令缓存成本。

先构造行地址及元数据 oracle，覆盖逆序、相等、最大可编码间隔、溢出 fallback、奇数尾与 causal，再查实际生成的快/回退臂及原 checker。漏行、额外读取、mask 错配或新数值失败立即退回单行拷贝；净收益消失也应回退。不直接扩展到 GQA，也不扩大公开重复索引支持范围。

地址与元数据模型不能证明 SDK 编码、NZ/L1 同步、浮点结果或设备性能；这些仍须用原 checker 和目标设备验证。

## 复核口径与适用范围

历史实测仅覆盖 Ascend950DT_9582 / DAV_3510、CANN 9.2.0、CANNBot-DSL 0.8.0。时间为一次公开调用关联的全部 MIX kernel TaskDuration 之和，排除 Python、dlopen、JIT 和分配。每 case 三个独立进程结果取中位数，全 19 例按 `exp(mean(log(baseline_us/candidate_us)))` 聚合；每轮 114 条正式记录全部保留，没有抖动过滤。warmup/replay 不增加独立样本数。

冻结父基准与同期重新测量的父控制分别报告，后者用于归因参考；三进程观测不构成精确因果倍率或统计显著性保证。原函数、seed、FP64 golden、native 对照和 RelativeErrorChecker 保持，FP16 容差为 `2^-10`、BF16 为 `2^-7`。功能库存为 19 条原 checker PASS 加 case20 原 host ValueError（N1=4/N2=2/D64），拒绝项没有 kernel 或性能时间。新算子、shape、设备或工具链按本卡条件重新验证。

## 证据定位

本卡只引用 [sfa-performance-optimization-task1](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/README.md) 的原始优化记录，固定提交 `83c59b5c98d6459f0d0688e244ebcdc3c728b861`；公开语料提供优化前代码、优化后代码、轨迹和优化记录四类数据。下列路径均相对 task 根目录，可通过[记录索引](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/record-map.json)定位；原文件与归档文件的 SHA、路径和引用归一化见[提取清单](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/provenance.json)。公开语料可匿名下载，本次已核对所引证据与原固定来源逐字一致；不新增设备采样或验证事件。

- 原始优化记录：`optimization_records/run/analysis/round2/implementation-contract-round2_mla_pair_gather.json` 的 `/required_features`，`optimization_records/run/implementation/round2/codegen-evidence.json` 的 `/mechanism`、`/costs`。
- 结果与反例：`optimization_records/run/implementation/round2/selection.json` 的 `/source_attribution`、`/lessons/observed`、`/lessons/uncertainty`，以及 `optimization_records/run/implementation/round2/effect-summary.json`、逐例 CSV 和全 114 条测量。
- 历史源码定位：R2 `csrc/ops/sparse_flash_attention/python/sfa_d512_arch35_r2.py` 与 `sfa_d576_arch35_r2.py` 的 `gather_kv`、`apply_causal`。

检索词：稀疏 gather、DMA 命令合并、paired gather、双 burst、source gap、索引排列、causal mask。
