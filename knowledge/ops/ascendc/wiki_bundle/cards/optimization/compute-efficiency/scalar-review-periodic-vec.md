---
title: GM/UB 标量访问审查判别表与周期索引表向量化展开
summary: 审查核函数中的标量读写时，须把热路径 GM 循环索引、嵌套标量计算、尾块标量清零、逐元素类型转换与逐通道缩放标量读替换为批量 DMA 或 asc_loadalign_brc_elem，同时保留规约收尾读取、TilingData 解析与单元素跨类型桥接；小通道转置的周期索引表可用 16xC 标量基表配 asc_add_scalar 向量展开。
use_when:
  - 核函数标量占比高，需要区分哪些 GM/UB 标量访问必须向量化、哪些属于合法保留
  - 小通道 [C, tileN] 转置在标量循环生成索引表上耗时过高
  - RoPE 或 N x 4 去交织把解交织维度放内层循环导致 DMA 流量放大
platforms: [950]
exec_model: [regbase, simd]
scope: [kernel]
tags: [domain/compute-regbase, domain/compute-vector, mechanism/scalar-bound, mechanism/register-residency, technique/vectorize-scalar, technique/batch-copy, api/asc_loadalign_brc_elem, api/asc_add_scalar, api/asc_transto5hd_b16, api/asc_loadalign_deintlv]
status: stable
sources:
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_brc_elem.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_deintlv.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/vector_compute/vector_permute_sel/asc_transto5hd.md
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/docs/zh/api/SIMD-API/c_api/reg_compute/reg_arith/asc_add_scalar.md
---

# GM/UB 标量访问审查判别表与周期索引表向量化展开

## 适用条件

适用于 Ascend 950（dav-3510）上对 SIMD / RegBase C API 核函数做性能审查、标量热点消除以及小通道转置和去交织算子优化。接口语义核对自 asc-devkit v9.2.2 官方文档，周期表展开耗时对比来自 950 实测案例。

## 要点

**用判别表区分必替换标量反模式与合法保留场景。** 不能对一切标量读写一刀切，也不应放过热循环里的标量访存与 DCache 一致性风险。

| 类别 | 典型写法 | 处理结论 | 替换路径 |
| --- | --- | --- | --- |
| 必替换 | 热循环直接按 `gm[i]` 读数据或索引 | 消除标量 GM 读与跨核 DCache 脏读 | 整块 `asc_copy_gm2ub_align` 搬入 UB 后向量加载 |
| 必替换 | 嵌套循环内标量计算或尾块逐元素补零 | 消除标量尾块与 RMW | 使用 `asc_set_copy_pad_val` 或掩码配 `asc_select` |
| 必替换 | UB 逐元素 `read -> cast -> write` 转换 | 消除标量漏斗 | VF 内 `asc_half2float` / `asc_float2half_rn` 批量转换 |
| 必替换 | 内循环逐通道读 `scaleUb[c]` 再广播 | 消除每通道标量同步开销 | 批量搬入后用 `asc_loadalign_brc_elem` 单指令广播 |
| 合法保留 | 规约收尾读单值、TilingData 解析、纯下标算术、初始化打包少量参数、单元素 `[0]` 跨类型桥接 | 保留 | 读取前确保 `asc_mem_bar(VST_LD)` 或事件同步齐备 |

**周期索引表改用 `16xC` 标量基表配 `asc_add_scalar` 向量展开。** 小通道 `[C, tileN] -> [tileN, C]` 转置（`C <= 16`）使用 `asc_transto5hd_b16` 配 `asc_gather` 时，偏移表满足周期规律 `indices[i] = (i / C) * 16 + (i % C)`。当 `16 * C` 对齐 32B 时，只在标量侧构造第 0 组（`16 * C` 个元素），其余 `tileN / 16 - 1` 组在 VF 中用 `asc_add_scalar(base, g * 256)` 批量展开，标量运算量从 `O(tileN * C)` 降至 `O(16 * C)`。

**去交织维放外层循环并注意 `asc_loadalign_deintlv` 读宽。** 做 RoPE 奇偶拆分或 `N x 4` 列分离时，将去交织维度放在外层循环可把重复 DMA 降至 `O(N / tile)`；使用 `asc_loadalign_deintlv` 时单次从 UB 读取完整 `2 * VL`（512B），尾块缓冲须按 512B 预留并单独处理奇数长度孤立尾元素。

## 验证与边界

- `asc_loadalign_brc_elem`（按元素宽对齐单元素广播）、`asc_loadalign_deintlv`（512B 读宽）与 `asc_transto5hd_b16` 接口约束核对自 asc-devkit v9.2.2 官方文档。
- 周期索引表向量化展开在 950 小通道转置案例中实测把单次任务时长从 55.6 us 降至 15.3 us（标量占比由 90.5% 降至 55.1%）；若 `16 * C` 不满足 32B 对齐，需要补齐周期基表长度后再展开。

## 来源与关联

- 来源：asc_loadalign_brc_elem.md 支持单元素 UB 广播替代热路径标量读；asc_loadalign_deintlv.md 支持 512B 奇偶解交织读宽约束；asc_transto5hd.md 支持小通道 16x16 块转置；asc_add_scalar.md 支持周期基表按组偏移展开。
- 标量循环向量化基础写法见 [标量循环改为向量指令](../../implementation/compute/scalar-loops-vector-ops.md)。
- 小通道转置的切块与 `repeats <= 255` 约束见 [转置算子按对齐粒度组织 tiling](../../implementation/tiling-and-launch/transpose-tiling-alignment.md)。
