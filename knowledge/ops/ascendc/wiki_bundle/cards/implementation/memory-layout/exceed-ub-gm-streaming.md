---
title: 数据超过 UB 容量时经 GM 分趟流式处理：先算账本，再判 507035 成因
summary: 单组数据本身放不进 UB 时，压缩缓冲份数救不了，正确解法是换数据通路：按 chunk 分载加多遍扫描，每遍只有固定 chunk 驻留 UB，UB 需求与数据规模解耦。归约加归一化的场景用三趟流式经每行 GM workspace，只带标量跨趟。这类超容的运行期表现是 507035 或垃圾输出，用 UB 账本与对齐类成因区分。
use_when:
  - 大 shape 用例稳定报流同步失败 507035，小 shape 用例全部正常
  - 输出是垃圾值或全零，固定容量的缓冲在超过上限的 shape 上溢出
  - 单组数据的字节数乘驻留份数已经超过 UB 容量，还想压缓冲
  - 归一化或组内统计要整组驻留 UB 才能算 mean、var
platforms: [950]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/memory-layout, domain/tiling, symptom/device-error, symptom/wrong-result, mechanism/ub-capacity, mechanism/pipe-dependency, technique/guard-check, api/DataCopyPad, api/ReduceMax, api/ReduceSum, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p107_tiled_reduction_normalization_via_gm_workspace_3.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/507035_group_stats_fullload_colsplit.md
---

# 数据超过 UB 容量时经 GM 分趟流式处理：先算账本，再判 507035 成因

## 适用条件

- 对一组数据做统计（max、mean、var）再逐元素变换的算子（softmax、行归一化、GroupNorm 类），单组数据超过 UB 容量或接近容量。两个来源都在 Ascend 950PR 上验证：三趟流式在 CANN 9.0.0 的采样算子上 32/32 全过；分载加三遍扫描在 CANN 9.1.0 的 GroupNorm 类算子上大 group 用例从全崩转全过。
- 不覆盖单组数据放得进 UB 的场景（单趟更省），不覆盖跨核 workspace 的传递与声明问题。
- 阈值与 chunk 常数按来源算子的 fp32 缓冲账本标定，换 dtype 或增减驻留份数须重算；其他平台 UB 容量不同，机制可迁移、数值不迁移。

## 要点

**先算 UB 账本再下结论。** 账本公式：`单组数据字节数 × 驻留缓冲份数 ≤ UB 容量`。设计组内统计类 kernel 时先按最坏 shape 算这笔账，不满足就预先规划分载路径，不要等 507035 再改架构。实测例子（950PR、CANN 9.1.0）：groupSize 为 150528 的用例按 x、y、work、tmp 多份 `groupSizeAlign × 4B` 缓冲估算需约 1764KB，而该平台典型 UB 容量约 192KB，单组数据本身就放不下，无论怎么压缓冲份数都超容。

**用失败集特征区分两类 507035。** 对齐类成因修好后仍稳定失败的用例，若失败集收敛到大 shape 特征、小 shape 全部正常，按超容查：算账本即可确认。两类混在一轮排查里会互相干扰，账本是区分判据。

**归约加归一化：三趟流式经 GM workspace。** 向量长度 V 超过一个 UB 分配时，固定容量缓冲在 V 超上限后静默溢出，表现为垃圾输出或 507035。做法是按 TILE_SIZE 分趟，每行在 GM 开 `V × sizeof(float)` 的 workspace，跨趟只带两个标量（globalMax、globalSum）：

| 趟 | 每趟动作 |
| --- | --- |
| 1 求全局 max | 逐 tile：GM 载入、转 fp32、`ReduceMax`，跨 tile 累 globalMax |
| 2 求 exp 与和 | 逐 tile：减 globalMax、Exp，exp 用 `DataCopyPad` 物化到 GM workspace（第 3 趟还要用，物化一次比再算一遍 Exp 便宜），ReduceSum 累 globalSum |
| 3 归一化 | 逐 tile：从 GM 读回 exp、除以 globalSum、写回 GM |

UB 预算约 5 个 fp32 tile（原始、fp32、tmp、归约工作区、归约输出）加每行 GM workspace。管间同步在每趟的 tile 过渡处封全生产者到消费者对：MTE2_V（载入到计算）、V_MTE3（计算到写出）、MTE3_MTE2（写出到下一趟载入）；归约结果供标量读时加 V_S 事件对。

**组内统计：分载加三遍扫描。** tiling 按 `groupSizeAlign <= FULLLOAD_THRESHOLD` 自动选全载或分载，kernel 按模板参数分发两条路径。分载路径把组数据按固定 chunk 搬入，mean、var、归一化加仿射各扫一遍，UB 分配只按 chunk 大小，UB 需求与 groupSize 解耦。三遍里 GM 重复读两遍有带宽代价，正确性优先阶段可接受；单遍 Welford 省带宽但数值公式与 golden 对齐更麻烦，来源未做两者成对对比。chunk 取固定上限而不按 UB 动态求解，让 tiling 参数与 ReduceSum 临时区规模稳定，UB 账本只需验证一次。过渡期防御：tiling 对超容形态显式返回 GRAPH_FAILED 并写明日志，不要让超容参数下发 kernel 上板崩溃。

**停止条件。** V 或单组数据放得进 UB 且还有余量时做单趟，GM 分趟每元素付 3 倍 GM 流量，只在数据规模真超 UB 时才划算。小 shape 下把 tile 放大到填满 UB 还会丢掉双缓冲重叠，另见同目录的相关卡。

## 验证与边界

- 三趟流式：Ascend950PR、CANN 9.0.0，采样算子 fp16 18/18 加 bf16 14/14 全过，V 从 256 到 32000 覆盖四个算法分支；被替换的固定容量版本在 V=256 通过、V>4096 出垃圾、V≥8192 的分支 507035 崩溃。3/3 用例位相同。
- 分载三遍扫描：Ascend950PR、CANN 9.1.0，5 个大 groupSize 用例（groupSize 32768 到 1572864）从稳定 507035 转为全部通过，L0 全量 41/41，新增分载专项 25/25；大 group 精度 MERE 1.20e-07 过阈。
- 换用 fp16 或 bf16 输入走 fp32 中间计算时，缓冲账本仍按 fp32 记，阈值须重算；机制可迁移到其他平台，数值未逐一验证。
- 910 系列（V220 代）上 UB 到 GM 方向的 DataCopyPad 有已记录的崩溃边界，该平台先核对随路搬运的可用方向再套用三趟流式。
- UB 容量 192KB 为该平台典型值，另有记录给出过 256KB 的一次粗略估值，两个口径下超容结论都成立；换平台先实测容量。

## 来源与关联

- 来源：p_p107_tiled_reduction_normalization_via_gm_workspace_3.md（`ops/ascendc/optimizations/`），支持三趟流式配方、UB 预算与管间同步；507035_group_stats_fullload_colsplit.md（`ops/ascendc/runbooks/compilation/`），支持 UB 账本判别、分载三遍扫描与过渡期防御。
- 507035 的 plog 初判与 errorStr 分诊见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)。
- tiling 预算与 kernel 实际分配对不上的逐项清单见 [tiling 的 UB 预算与 kernel 实际分配对不上](../../debugging/runtime-faults/err-507035-tiling-ub-budget.md)。
- tile 放大与双缓冲重叠的相互作用见 [队列深度与物理缓冲份数是两回事](../sync-and-pipeline/tque-depth-double-buffering.md)。
- host 侧预算推导见 [host 侧 UB 预算怎么求](host-ub-budget-derivation.md)。
