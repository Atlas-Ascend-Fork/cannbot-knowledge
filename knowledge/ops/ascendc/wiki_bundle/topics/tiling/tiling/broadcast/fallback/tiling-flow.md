# Broadcast 族 — Tiling 流程

> Broadcast 族二元/多元逐元素算子（asc_add, asc_mul, asc_sub）的 Tiling 推导流程。

---

## 1. 算法分支决策树

```
给定: 已确认精确SoC/代际 + N个输入shape + 1个输出shape + dtype + 目标可用ubSize + coreNum

前置：未知代际不选实现；A2/A3 禁止强制 NDDMA；DAV_2201 实际原型 dtype/对齐不满足时补目标实现，不转入 A5 分支。

Step 0 — 合轴 (DimensionCollapse):
  补维(左补1) → 标记广播轴flag → 合并相邻同flag轴 → 计算strides

Step 1 — 分支判定:
  ├─ 合轴后仅1维 → OneDim (纯Elementwise,可能有标量输入)
  │
  └─ 合轴后>1维 → 选择广播方式:
      ├─ DAV_2201 → UB 显式 UB 广播/索引规划
      │
      └─ DAV_3510 → 广播发生在哪个阶段?
          ├─ GM→UB搬入阶段 → 按优先级决策链选择:
          │   ① 用户强制 → 遵从
          │   ② NLast场景 且 尾轴≥dcache/2 → VF 广播/索引规划
          │   ③ dtype为INT8/FP16/BF16 且 尾轴32B对齐 → VF 广播/索引规划
          │   ④ 其他 → NDDMA
          │
          └─ UB内部广播 (中间结果需广播) → VF 广播/索引规划
```

---

## 2. OneDim 分支

**条件**: 合轴后只剩1维。

**流程**:
1. UB切分: `ubFormer = (ubSize / bufferNum) 对齐到 128B`，标量输入用标量操作数接口
2. 多核切分: `blockFormer = ceil(ubOuter / coreNum)`
3. 核利用率不足时缩小ubFormer重算

**数据流**:
```
GM → 按方向选择补齐搬运 C API → UB[ubFormer] → Compute(按目标原型选择 asc_add_scalar / asc_mul_scalar) → 按方向选择补齐搬运 C API → GM
```

---

## 3. 显式 UB 广播 分支

**条件**: 合轴后多维，选用显式索引映射实现 UB→Reg 广播，按输入输出坐标计算重复映射。

**流程**:
1. 从最内轴向外累乘，在容量不足处确定 ubSplitAxis。
2. 按实际 dtype、load 对齐、完整寄存器容量及活跃缓冲计算 ubFormer。
3. 展平 ubSplitAxis 及外轴，按核数分配任务并处理尾块。
4. 标量用 asc_duplicate_scalar；已有 Reg 的 lane 0 用 asc_duplicate；UB 单元素可用 asc_loadalign_brc_elem。非标量重复按坐标规划 asc_gather 索引，逐项核实位宽与索引单位。

rank、dtype、索引范围与尾块处理由当前实现逐项校验；DMA dummy padding 不保证数据复制或填零。以目标 SDK 的接口约束为准。

## 4. NDDMA Broadcast 分支 (DAV_3510专属)

**条件**: GM→UB搬入阶段，NDDMA硬件stride=0自动复制。

**流程**:
1. UB切分、多核切分与显式 UB 广播相同
2. 判定schMode: 剩余轴≤5 → WithoutLoop; >5 → WithLoop
3. WithoutLoop: asc_set_ndim_loop0_stride 至 loop4 + asc_ndim_copy_gm2ub 完成
4. WithLoop: 最内5轴给NDDMA，外层Kernel for-loop遍历
5. FuseAxis优化: 合并广播模式相同的相邻轴

---

## 5. 通用UB切分公式

```
maxElemNum = (ubSize - extraSize) * 8 / (bufferNum * maxDtypeBits)
maxElemNum = floor_align(maxElemNum, 256 * 8 / minDtypeBits)

从最内轴向外累乘outputDims:
  curProduct *= dims[i]
  if curProduct > maxElemNum:
    ubSplitAxis = i; curProduct /= dims[i]; break

ubFormer = maxElemNum / curProduct
ubOuter = ceil(dims[ubSplitAxis] / ubFormer)
ubTail = dims[ubSplitAxis] - (ubOuter-1) * ubFormer
```

## 6. 通用多核切分公式

```
fusedProduct = ubOuter × (ubSplitAxis之前所有轴乘积)
blockFormer = ceil(fusedProduct / coreNum)
blockNum = ceil(fusedProduct / blockFormer)
blockTail = fusedProduct - (blockNum-1) * blockFormer
```

## 7. 对标量输入的处理

| 场景 | 方案 |
|------|------|
| OneDim + 有对应标量操作数接口 | 按目标架构原型选择 asc_add_scalar / asc_mul_scalar；减法须核实支持的原型 |
| OneDim + 无标量操作数接口 | asc_duplicate_scalar 展开 + 已核实的 Reg 二元原型（3510） |
| 多维 | strid=0 → NDDMA硬件复制或显式 UB 广播 |
