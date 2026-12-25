---
title: DataCopyExtParams 步距单位随方向变：尾块 32B 上取整多读与多核写覆盖
summary: DataCopyPad 配 DataCopyExtParams 时 blockLen 始终是字节，GM 侧 stride 在 950 上是字节、UB 侧是 32B 块，方向与架构不同单位不同，写错的特征是首行正确、后续行错位且可按错误行距精确重建。尾块按 32B 上取整多读会带进下一行真实数据，多核相邻列块的非对齐写回会在边界 32B 块上互相覆盖。
use_when:
  - A3 的 /32 stride 写法搬到 950 后行 0 正确、行 1 到 31 全部错位
  - matched_ratio 几乎不动、MERE 爆表，垃圾值集中在结尾几列
  - 多核列切分只有相邻块边界出现大数量级正负随机值
  - UB 到 GM 的 srcStride 传了物理行距而不是额外间隙，错值逐行递增
platforms: [950, a3]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/data-movement, symptom/precision-mismatch, symptom/oob, mechanism/dma-stride, mechanism/dma-alignment, mechanism/read-modify-write, technique/align-tile, api/DataCopyPad, api/DataCopyExtParams, api/DataCopyParams, api/SetValue, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/v351_datacopypad_extparams_stride_byte_unit_001.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/v351_datacopypad_32b_roundup_oob_001.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/multicore_non_aligned_datacopypad_rmw_overlap.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/2d_bulk_data_copy.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/strided_row_block_batched_store.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/data_movement/datacopypad_rows_and_padding.md
---

# DataCopyExtParams 步距单位随方向变：尾块 32B 上取整多读与多核写覆盖

## 适用条件

- 950（arch35，Ascend950DT 与 950PR）上验证的三个行为：GM 侧 stride 的字节单位（CANN 9.2.0 实现头加修复实测）、尾块 32B 上取整多读（9.2.0）、多核写回边界覆盖（9.0.1，fp16 与 bfloat16 多核列切分）。UB 侧行距推导与 padding 上限来自 API 文档口径和 CANN 9.1.0 的注入修复对照。
- A3 是 /32（32B 块单位）习惯的来源，从 A3 移植到 950 的多块搬运最容易踩单位差异。
- 不覆盖 NDDMA 的 loopDstStride（按元素计，另见关联卡）与索引驱动的不规则搬运。

## 要点

**单位表先记牢。**

| 字段 | 单位 |
| --- | --- |
| blockLen | 字节（任何方向） |
| GM 到 UB 的 srcStride | 字节 |
| GM 到 UB 的 dstStride | 32B 块 |
| UB 到 GM 的 srcStride | 32B 块 |
| UB 到 GM 的 dstStride | 字节 |

普通 DataCopy（DataCopyParams）的 GM 侧 stride 是 32B 块：dav_3510 实现里 `unitOfBytes = isDataCopyPad ? 1 : 32`。3510 上 `DataCopyExtParams` 的 srcStride、dstStride 类型是 int64_t，其他架构是 uint32_t，可作单位差异的旁证。A3 惯性写法 `srcStride=(mS-act)*4/32` 在 950 上被按 744 字节解释，行距从 6080B 变 1256B。

**dstStride=0 的补齐语义。** GM 到 UB 时 dstStride=0 表示每块按 Normal 模式各自补齐到 32B 边界，UB 内实际行距是 `AlignUp(blockLen, 32) / sizeof(T)` 个元素。后续计算的行索引要按这个打包行距写，不能复用 GM 行距或 tile 常数。

**UB 侧额外间隙是 (P-U)/32。** 想在 UB 里摆出物理行距 P 时，本行自身占用 U（Normal 模式 U 等于 AlignUp(L,32)，L 为有效字节）之外的间隙才进参数：`srcStride = (P - U) / 32`，前提是 P 不小于 U 且整除。误填物理行距会让源行起点漂移：固定 64B 行距、32B 占用时，行起点从 0/64/128 字节变成 0/96/192。P 小于 U 的负间隙在 uint32_t 里相减得巨数（16B 行距对 32B 占用算出 134217727），host 侧先用宽有符号类型算差再除，超范围在窄化转换之前拒绝。

**单位写错的判别签名。** 首行正确、后续行错位或脏读，错值能用错误的行距逐元素精确重建（实测按行距 314 重建 2914 行零失配）；host 每级有 `aclrtSynchronizeStream` 加 `ASCEND_LAUNCH_BLOCKING=1` 仍复现，可排除竞态。错位行距小于真实行距时读出缓冲末尾之外，报 507035。下游算子可能吸收偏差（softmax 的行常数抵消把误差压成 3e-4 噪声），用管线内部一致性检查把设备执行错与算法语义错切开。

**尾块上取整多读。** 尾 tile 长度 L 不是 32B 整数倍时按 32B 上取整读。行跨步寻址下多读的不是缓冲尾部的零，是下一行开头的真实数据，UB 尾部几列被邻行污染并写进真实输出列。host 侧扩缓冲无效（实测零效果，多读落点仍是下一行）。修复在 kernel 内读后把取整尾重新清零：

```cpp
int32_t lRnd = (L + 15) & ~15;
for (int32_t c = L; c < lRnd && c < act; ++c)
    ub.SetValue(r * COT_IM2COL_MBLK + c, static_cast<T>(0));
```

进入读循环前 tile 已整体 Duplicate 置零，这里补回被多读覆盖的区间。判别签名：matched_ratio 几乎不动、MERE 或 max_error_cap 爆表，垃圾集中在少数结尾列。

**多核写回的边界覆盖。** 相邻核用非 32B 对齐列块做 DataCopyPad GM 写回时，非对齐写对尾部 32B 块做读改写，与邻核在同一边界块上互相把对方刚写的字节还原成旧值。现象是相邻列块边界尾部突然出现大数量级正负随机值；只清 UB padding 不改变失败（实测前后都是 2 failed、51 passed）。处理在 host tiling：

```cpp
int64_t minElems = 32 / sizeofT;   // fp32 是 8，fp16/bf16 是 16
colTile = ceil(colTile / minElems) * minElems;   // 非尾块对齐
// 不足 32B 的尾块并入前一块，非对齐写只留在张量最终尾部
```

非尾块起点 `j*colTile*sizeofT` 与长度随之都是 32B 整数倍，最后一个块之后没有相邻写者，可以保留非对齐尾。对齐后实测 53/53 全过。这是正确性兜底：对齐会减少列块数、改变负载，没有隔离的性能数据，不能当优化写。

**padding 与字段上限。** `DataCopyPadExtParams` 的 leftPadding、rightPadding 单位是元素个数，每侧不超过 32B（fp32 每侧最多 8 元素，fp16、bf16 最多 16）；950PR、950DT 的 PaddingMode::Compact 下 dstStride、leftPadding、rightPadding 无效。blockCount 上限 4095，普通参数 65535，扩展 blockLen 2097151；超限拆批重推两端起点，不能截断参数。

## 验证与边界

- GM 侧字节单位：950（Ascend950DT，CANN 9.2.0）实现头判读加修复实测（坏列 272625 到 0，MERE 0.0863 到 0.00446）；其他架构与版本先按实现头核对 `unitOfBytes`。
- 尾块上取整多读与清零修复：950、CANN 9.2.0 实测，host 扩缓冲与 kernel 清零两条路都上板对照过；fp16、bf16 同路径受影响但未单独复测。
- 多核 RMW 覆盖：950（Ascend950PR_957c）、CANN 9.0.1、softmax 的 fp16 与 bfloat16 列切分实测；RMW 微序列没有被硬件 trace 捕获，根因由边界信号、失败对照与单变量修复共同支持；单核或地址不相邻的写回不能据此归因。
- UB 侧行距推导与 padding 上限来自 API 文档与 9.1.0 的注入修复对照（3x13 行错值 0 到 26 到 0）；"约 29 到 32 行后周期性零值"的说法没有闭合证据，不要当通用上限把 batch 钳到 32 行。
- dstStride=0 语义与方向单位表来自 950 的策略文档与实现口径，字段上限按文档参数表书写，换接口或版本先核对。

## 来源与关联

- 来源：v351_datacopypad_extparams_stride_byte_unit_001.md（`ops/ascendc/runbooks/precision/`），支持 GM 侧字节单位与判别签名；v351_datacopypad_32b_roundup_oob_001.md（同目录），支持尾块上取整多读与清零修复；multicore_non_aligned_datacopypad_rmw_overlap.md（同目录），支持多核边界覆盖与对齐配方；2d_bulk_data_copy.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持方向单位表与 dstStride=0 语义；strided_row_block_batched_store.md（同目录 cv_950），支持首行正确后续行脏读的单位误编码签名；datacopypad_rows_and_padding.md（`ops/ascendc/guides/data_movement/`），支持额外间隙公式、padding 上限与字段范围。
- NDDMA 的填充与广播约束见 [NDDMA 尾轴要显式右填充，最内层 srcStride=0 不广播而是连读](nddma-config-padding-broadcast.md)。
- 950PR 加 CANN 9.1.0 上，UB 到 GM 的 DataCopyExtParams 整块写回有静默失效的记录，与本卡多块带 stride 的写法各自成立；第一次使用先做搬运冒烟，见 [arch35 上 UB 到 GM 的 DataCopyExtParams 写入静默失效](../../debugging/runtime-faults/ub-gm-datacopyextparams-fail.md)。
- DataCopyPad CopyIn 小输入的读越界见 [DataCopyPad CopyIn 小输入时 32B DMA 越界](../../debugging/runtime-faults/err-507035-datacopypad-overrun.md)。
- 32B 打包偏移与首启残留见 [DataCopyPad 32B 打包偏移与首次 launch 残留 UB](../../debugging/runtime-faults/datacopypad-packing-first-garbage.md)。
- 507035 的 plog 定位见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)。
