---
type: Optimization
title: "手工 Mmad 跨分形装载：A3 的分块与 950DT 的 FP16 B 面板"
description: "A3 的旧实现按 C0 分段装载。A5（950DT）用 FP16 二维转置装载 B 时，分别激活第 16、17 个 K 行，比较整块搬运和逐 16 行重搬，判断 repeatTimes 是否覆盖全部分形。"
tags: [task.optimization, topic.programming_model.execution_unit.cube, topic.memory, topic.tiling]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/operator-optimization/p-p100-hand-rolled-mmad-output-n-and-contraction-k-axes.md
    role: primary
created_at: "2026-08-30T16:00:00Z"
updated_at: "2026-12-03T07:20:00Z"
platforms: [a3, "950"]
---

# 手工 Mmad 跨分形装载：A3 的分块与 950DT 的 FP16 B 面板

> 原 OKF v1 卡号：**P-P100**。

## 优化点

以下为 A3 原实现的 C0 分块方法。

For hand-rolled tile-MMAD, a single `LoadData`+`Mmad` whose **output-n** or **contraction-k** axis spans more than one C0 block (>BASE_K=16, e.g. D=64 = 4 blocks) mis-packs the fractals: a too-wide **n** load spreads the output over a 2× stride (observable as alternating-zero columns in the output); a too-wide **k** in one Mmad mis-contracts. **Rule**: tile both axes in BASE_K(=C0) chunks. For **n** (output): loop `ni` over `nTiles=nAlign/BASE_K`, B-load one C0 col-block per tile, `Mmad` with `mp.n=BASE_K`, `Fixpipe` to `out[.., ni*BASE_K]`. For **k** (contraction): loop `ki` over `kTiles=kAlign/BASE_K`, slice each operand's L1 col-block at offset `ki*stride*BASE_K`, `Mmad` with `mp.k=BASE_K` and `cmatrixInitVal=(ki==0)` (init on first tile, accumulate after via the 4-arg `Mmad(c,a,b,c,mp)`). Both loops reduce to a single iteration (the prior single-shot path) when the axis ≤16, so small-dim cases are unaffected. This mirrors cv-agent FlashAttention: BMM1 tiles the head-dim contraction, BMM2 tiles the output-n. **Evidence**: lightning_indexer_grad (A3 V220, 2026-05-27) — all D=16 cases passed with single-shot loads; D=64 cases (4 C0 blocks) failed on every output. Tiling C1's k=D and C3a/C3b's n=D in BASE_K chunks (k with accumulate) fixed the D=64 cases while leaving D=16 bit-identical. **Cross-ref**: P-P99 (contraction-axis SOURCE — orthogonal; this is about axis SIZE). `applies_to: soc=Ascend910_9382 (V220/A3); cann=9.0.0; unverified_on: V351/A5`.


### A3 半精度 LoadData3DParamsV2 的跨 K 诊断

检查 2B B 面板时区分每段在 L1 从零基址独立生产，和从大 NZ 面板按偏移取片。独立生产使 helper 使用当前面板实参。宽面板取片时，子块基址、相邻列带的平面跨度和 `l1W` 要与原 L1 面板的物理地址一致，不能把子块的逻辑宽度直接当作原面板步距。[宽 NZ 子块基址与步距](../runbooks/precision/wide_nz_b_subtile_base_plane_stride_diagnostic.md)

在半精度 3D 装载路径上，按实际输入布局核对通道数、K 和 M 方向的扩展字段及物理行距。将完整面板与逐 K 分段独立装载相比较。

如果转置后第 16 行正确、第 17 行错误，用 `K>N` 的非方块输入单独激活一基编号第 16 或 17 个 K 行，使两个用例的输出分别只反映该行 B 的贡献。另跑 K=16 的正常对照。用坐标标记核对 L1 已写入、L0B 期待读取的源区和 L0C 部分和。若只在宽面板取片时失配，再比较独立重搬相同 K 范围的结果。

### 950DT FP16 B1 到 L0B 的跨分形对照

在 Ascend950DT_9582／CANN 9.1.0 使用 `LoadData2DParams`。B1→L0B 设 `ifTranspose=true`、`srcStride=1`、`dstGap=0`，每个 FP16 分形占 512 B。K32、N16 时 B1 写入两个分形，L0B 先经独立合法加载置零。仅将实际 `repeatTimes` 固定为 1 会丢掉第二个分形的贡献。保持 Mmad 的缩并范围与所有其他参数，以下恢复实际分形数。

```diff
- repeatTimes = 1，只搬第一个 512 B 分形
+ repeatTimes = 当前 K 块需搬的分形数（本例 K=16 时为 1，K=32 时为 2）
```

| 固定用例 | 每例 256 项 FP32 差异数，正常 → 少搬一个分形 → 修复 |
| --- | --- |
| K32，一基编号第 16 行 one-hot | 0 → 0 → 0 |
| K32，一基编号第 17 行 one-hot | 0 → 256 → 0 |
| K16，一基编号第 16 行控制 | 0 → 0 → 0 |

三组固定输入也用确定性生成的 B 和独立矩阵乘核对。缺陷版遗漏第二个分形，第 17 行 one-hot 的贡献消失；恢复装载数后与参考逐位相符。该范围限于上面的 2D 装载重载。

<!-- 迁移自 porter kb/target/ascendc/patterns/PATTERN_INDEX.md 路由表行（无 domains 正文）（P-P100，convert_patterns_to_okf.py）。confidence 未升格。 -->
