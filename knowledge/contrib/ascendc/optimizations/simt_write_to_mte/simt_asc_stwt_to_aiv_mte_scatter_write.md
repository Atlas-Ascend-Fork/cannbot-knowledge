---
type: Optimization
title: "SIMT 逐元素写穿（asc_stwt）写出段 → AIV MTE 大块写重写：片上转置 + chunk 级三级流水 + DataCopyPad"
description: "写出段由 SIMT 逐元素 asc_stwt 写 GM 主导（VEC issue-bound、有效写带宽明显低于 MTE 大块写）时，改写为 AIV MTE 路径：MTE2 载入 → 向量条件合并（Compares(NE)+Add+Select，避免 +0.0 破坏 -0.0 位精确）→ 片上转置 ConfusionTranspose 16×256 → MTE3 DataCopyPad 写 GM，并按 chunk 做双缓冲三级软件流水（MTE2(c+1) ‖ V 合并+转置(c) ‖ MTE3 写(c-1)），去掉每 chunk 两次 PipeBarrier<PIPE_ALL>。950 上同核数 A/B：写带宽约 1.7–2×，写出段 solo 约 −25%，端到端约 −17%。附失效边界与坑（DataCopyPad UB→GM stride 单位、UB 预算、−0.0 语义）。"
tags: [task.optimization, topic.memory, topic.data_movement.memory_access, topic.data_movement.layout_transform, topic.implementation.pipeline, topic.programming_model.execution_unit.vector]
status: stable
platforms: ["950"]
created_at: "2026-12-17T08:00:00Z"
updated_at: "2026-12-22T09:22:58Z"
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_layout_conversion/TransDataTo5HD.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMT-API/memory_access_functions/asc_stwt.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMT-API/memory_access_functions/memory_access_functions_intro.md
    role: constraint
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopyPad_UBToGM.md
    role: constraint
---

# SIMT 逐元素写穿（asc_stwt）写出段 → AIV MTE 大块写重写

## 1. 触发信号（性能问题模式）

- 写出段 kernel 由 SIMT 线程逐元素 `asc_stwt` 写 GM：每算出一个输出值就发一条 store，无片上合并、无 MTE 大块搬运。
- profiling 特征：VEC 占比接近 100%（issue-bound），有效写带宽明显低于 MTE3 可达带宽（同核数对比，MTE 大块写明显高于 SIMT 写穿）。
- 规模判据：同平台纯写探针显示 SIMT store 通路的有效带宽明显低于 MTE3/HBM 大块写（连续写与离散写差约 2.5×）；逐元素写穿同时受 SIMT 写通路与 VEC 发射两条限制。

## 2. 原理

- `asc_stwt` 是 write-through：写 GM 的同时缓存到 Data Cache 和 L2；不是片上攒大块再写回，每个元素一条 store 指令，占 VEC 发射槽，有效写带宽被 SIMT 写通路限死。
- AIV MTE 路径把写交给 MTE3 引擎（`DataCopyPad` 大块搬运），不占 VEC 指令槽；转置放片上（`ConfusionTranspose` / `TransDataTo5HD`），与 MTE2 预取、MTE3 写用双缓冲重叠，关键路径 = max(MTE2, V, MTE3) 而不是三者之和。
- 合并语义需逐位复刻：不能用 `+0.0` 算术（-0.0 会变 +0.0），用 `Compares(NE)+Add+Select` 保持位精确。

## 3. 实施步骤（v1 打通 → v2 流水化）

### v1：打通 MTE 路径（无流水）

1. 按输出布局把工作切成 chunk（如 16z × 256px），每 chunk 一组 slab；slab 按“哪些段参与叠加”分类（纯拷贝 / 两段加 / 三段加 / 后两段加）。
2. MTE2 载入源行块 → 向量条件合并（`Compares(NE)+Add+Select`）→ 片上转置（`ConfusionTranspose` 16×256，canonical tiling {8,16,256,1,16,32}）→ 16×`DataCopyPad` 写 GM。
3. 每 chunk 转置两侧用 `PipeBarrier<PIPE_ALL>` 保证正确 → 此时仍是串行四段，收益有限（写带宽约 1.7–2×，端到端约 −6%）。

### v2：chunk 级三级软件流水（推荐）

1. 双缓冲：输入/转置缓冲按 `slot = c & 1` 双份；4 组 slot flag（MTE2_V / V_MTE2 / V_MTE3 / MTE3_V）各 2 slot。
2. 稳态：MTE2(c+1) ‖ V 合并+转置(c) ‖ MTE3 写(c-1)；去掉 `PipeBarrier<PIPE_ALL>`（转置内部只需 PIPE_V 屏障）。
3. 首尾：启动时预置 V_MTE2 / MTE3_V 使初槽空闲；尾部逐槽排空。
4. 实测（同核数 A/B）：写出段 solo 约 −25%，端到端约 −17%（v1 约 −6% + v2 流水化）。

## 4. 失效边界与坑

- 输出已是连续大块 MTE 写：无收益（本就是 MTE3 路径）。
- UB 预算：v2 五个片上缓冲（输入 / 转置 / 多段源）双缓冲后已接近 UB 上限（248KB，950）；再加大 chunk 会爆 UB，需砍缓冲或退单缓冲。
- DataCopyPad UB→GM 的 `DataCopyExtParams`：GM 侧 `dstStride` 单位是字节，语义为相邻块「前一块结束地址 → 下一块起始地址」的 gap；UB 侧 `srcStride` 才按 32B dataBlock 计。行间 gap 64B 应填 64，误按 32B 块数填 2 会使下一行提前 62B；用 `blockCount=1 + dstStride=0` 规避跨行 gap 语义坑。
- 位精确：-0.0 / NaN 等语义必须用比较+选择复刻，不能用 `+0.0` 简化。
- SIMT 128-bit store 在读写混流下的吞吐异常属硬件/工具链问题单，不在本卡范围；换 MTE 路径可绕开。
- 若做多流并发：work-steal 计数器不能跨 launch 共享（并发 launch 会搅乱计数），需每段独立计数器。

## 5. 验证清单

- [ ] 精度：fMaxDiff / 逐位门（含 -0.0、NaN）
- [ ] 写带宽：对比 SIMT 写穿 vs MTE 路径（msprof per-pipe busy / 计时）
- [ ] A/B：同一二进制开关（v1/v2/SIMT）单变量对比，≥5 轮中位
- [ ] UB 占用核对（≤248KB）与 DataCopyPad 对齐/尾块

## 6. 相关

- [TransDataTo5HD API 卡](../../../../ops/ascendc/apis/simd_api/basic_api/memory_vector_compute/data_layout_conversion/trans_data_to5_hd.md)
- [asc_stwt API 卡](../../../../ops/ascendc/apis/simt_api/memory_access_functions/asc_stwt.md)
- [转置折入搬运描述符（列组跨距装载 + 逐行跨距源散写）](../../../../ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/mte_descriptor_transpose_scatter.md)
