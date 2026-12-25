# MatMul 基础 C API Tiling 策略

> 保留矩阵乘的分层切分、遍历与组间负载均衡。Host Tiling 生成器和高阶对象没有一调用等价 C API，其调用与自动字段生成承诺删除。下文分块字段为算子自行定义的数据，不是 C API 结构 ABI。DAV_2201 / DAV_3510 按各自公开原型、类型组合和分形布局实现。
> 来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_compute/mmad_compute/asc_mmad.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_load/`、`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_store/`。

## 三级 Tiling 架构

```
GM (Global Memory)
  │  A[M,K] × B[K,N] → C[M,N]
  ▼
┌─────────────────────────────────────┐
│         L2 级 Tiling                 │  M/N 方向切分，serpentine 遍历
│   mTileBlock × nTileBlock 个 base 块 │
└─────────────────────────────────────┘
  │  ┌──────────┐  ┌──────────┐
  ▼  ▼          ▼  ▼          ▼
┌─────────┐ ┌─────────┐ ┌─────────┐
│ Core 0  │ │ Core 1  │ │ Core N-1│   Block 级（核间切分 + 错位）
│singleM×N│ │singleM×N│ │singleM×N│
└─────────┘ └─────────┘ └─────────┘
  │            │            │
  ▼ MATMUL    ▼ MATMUL    ▼ MATMUL
┌─────────┐ ┌─────────┐ ┌─────────┐
│ BaseBlk │ │ BaseBlk │ │ BaseBlk │   BaseBlock 级（cube 一次发射）
│M0N0K    │ │M1N1K    │ │MnNnK    │
└─────────┘ └─────────┘ └─────────┘
```

> 与 Vector 类算子的关键差异：计算单元从 AIV（Vector）变为 **AIC（Cube）**，片上存储从 UB 变为 **L1(A1/B1) + L0A/L0B/L0C**。

---

## Tiling 数据结构

至少记录总 M/N/K、单核 tile 范围、baseM/baseN/baseK、L1/L0 各缓冲字节数与深度、尾块有效维度、workspace 偏移和每组 shape。字段由算子自己定义并校验 ABI，不由基础 C API 自动生成。

> **字段来源**：这里仅描述算子自定义分块字段；不能复制为公开 C API 参数结构。


---

## L2 级 Tiling（M/N 方向切分）

### 目的

| 目的 | 收益 |
|------|------|
| 减少 L2 Cache 抖动 | 每个 L2 Tile 内的 A/B 子块尽量驻留 L2 |
| 提高数据局部性 | 同一行/列 base 块共享 L2 中的 A 行或 B 列 |
| 配合 serpentine 遍历 | 反向 N 遍历时下一个 L2 Tile 直接复用本 tile 末端的 B 行 |

### 切分公式

```cpp
mTileCntL2 = ceil(mTotalCnt, mTileBlock);
nTileCntL2 = ceil(nTotalCnt, nTileBlock);
mCnt = ceil(mTotalCnt, mTileCntL2);   // 每个 L2 Tile 的 M 方向 base 块数
nCnt = ceil(nTotalCnt, nTileCntL2);   // 每个 L2 Tile 的 N 方向 base 块数
totalTileCnt = mCnt * nCnt;           // 单 L2 Tile 内的 base 块总数
```

> **小算子退化**：若 `M * N * dtypeSize ≤ L2 / 2`，置 `mTileCntL2 = nTileCntL2 = 1`，跳过 L2 切分。

### Serpentine 反向遍历

```cpp
bool reverse = true;
for (uint64_t mTile = 0; mTile < mTileCntL2; ++mTile) {
    reverse = !reverse;
    for (uint64_t t = 0; t < nTileCntL2; ++t) {
        uint64_t nTile = reverse ? (nTileCntL2 - t - 1) : t;
        // ProcessL2Tile(mTile, nTile);
    }
}
```

### 行优先 vs 列优先

| calOrder | 适用条件 | 收益 |
|----------|---------|------|
| ROW_FIRST (1) | A 矩阵较大 / M ≫ N | 优先复用 A 行 |
| COL_FIRST (2) | B 矩阵较大 / N ≫ M | 优先复用 B 列 |

---

## Block 级 Tiling（核间切分）

### 整核/尾核策略

```cpp
round       = ceil(totalTileCnt, usedCoreNum);
preCoreNum  = totalTileCnt % usedCoreNum;
if (preCoreNum == 0) preCoreNum = usedCoreNum;
// 其余 (usedCoreNum - preCoreNum) 个核处理 round-1 次
```

负载均衡：所有核之间最多差 1 个 base 块。

### 错位分核（avoid bank conflict）

直接用 `blockIdx % nCntUse` 映射会让相邻核同时访问同一行 A 或同一列 B，造成 L2/L1 bank 冲突。CANN 用 LCM 错位：

```cpp
newBlockIdx = (asc_get_block_idx() + usedCoreNum - blockIdxStart) % usedCoreNum
            + roundIdx * usedCoreNum;
mIdx = newBlockIdx % mCntUse;
nIdx = (newBlockIdx + newBlockIdx / Lcm(mCntUse, nCntUse)) % nCntUse;
```

### 单核处理大小与尾块


Kernel 内分发：

```cpp
const int32_t mIdx = blockIdx / nTotalCnt;
const int32_t nIdx = blockIdx % nTotalCnt;
const int32_t curSingleM = (mIdx == mTotalCnt - 1) ? mBaseTail : singleCoreM;
const int32_t curSingleN = (nIdx == nTotalCnt - 1) ? nBaseTail : singleCoreN;
```

---

## BaseBlock 级（cube 一次发射）

### 经验值

| 数据类型 | 推荐 baseM | 推荐 baseN | 推荐 baseK |
|---------|-----------|-----------|-----------|
| float16 | 128 / 256 | 128 / 256 | 32 / 64 |
| bfloat16 | 128 / 256 | 128 / 256 | 32 / 64 |
| float32 | 64 / 128 | 64 / 128 | 16 / 32 |


### 对齐约束

```cpp
ALIGNED_H = 16;       // M、K 维度对齐
c0Size    = 16;       // fp16/bf16 NZ 的 N 维（fp32 为 8）

baseM, baseN, singleCoreM, singleCoreN 必须为 ALIGNED_H 的整数倍
baseK 通常为 ALIGNED_H 的整数倍
```

### 多核切分扩展


> ⚠️ **对齐约束**：缩小后的 `singleCoreM / singleCoreN` 仍必须为 `ALIGNED_H = 16` 的整数倍，且不得小于 `baseM / baseN`。

**算法**：交替对半缩小 M/N 方向的 singleCore 尺寸，直到 `totalBlock ≥ aicCoreNum` 或已达到下限。

```cpp
if (totalBlock < aicCoreNum) {
    // 缩小 M 方向：singleCoreM 减半，但不低于 baseM，且保持 ALIGNED_H 对齐
    while (totalBlock < aicCoreNum && singleCoreM > baseM) {
        singleCoreM = std::max(baseM, (singleCoreM / 2) / ALIGNED_H * ALIGNED_H);
        mTotalCnt = CeilDiv(M, static_cast<int64_t>(singleCoreM));
        totalBlock = mTotalCnt * nTotalCnt;
    }
    // 缩小 N 方向：singleCoreN 减半，但不低于 baseN，且保持 ALIGNED_H 对齐
    while (totalBlock < aicCoreNum && singleCoreN > baseN) {
        singleCoreN = std::max(baseN, (singleCoreN / 2) / ALIGNED_H * ALIGNED_H);
        nTotalCnt = CeilDiv(N, static_cast<int64_t>(singleCoreN));
        totalBlock = mTotalCnt * nTotalCnt;
    }
}
```

缩小完成后，必须同步更新 `cubeTiling` 和派生字段：


---

## Batch 维度处理

### 通用规则

| A Batch | B Batch | C Batch | 模式 |
|---------|---------|---------|------|
| N | 1 | N | B 广播 |
| 1 | N | N | A 广播 |
| N | N | N | 一对一 |
| N | M | LCM(N,M) | 多维广播 |

### Batch 合并到 M

当 `batchB == 1 && !transA` 时，把 A 的 batch 维度合并到 M：

```cpp
if (batchB == 1 && !transA) {
    M = batchA * M;
    batchA = 1;
}
```

### Batch 负载均衡

```cpp
iterBatch = min(batchC, coreNum);
loopTimes = ceil(batchC, iterBatch * coreNum);
batchUsedCoreNum = min(batchC, coreNum);
```

---

## Host 端 Tiling 计算流程

```
1. 输入校验（dtype、shape、K 维度匹配）
        ↓
2. 通过 PlatformAscendC 获取硬件参数（coreNumAic / l1Size / l0A / l0B / l0C / ubSize）
        ↓
3. （可选）batch 合并、shape 规范化
        ↓
   ├─ 自动决定 baseM/baseN/baseK、singleCoreM/N、L1 深度
   ├─ 自动给出 usedCoreNum
   └─ 校验 K = Ka = Kb 一致
        ↓
5. 强制覆写 M/N/Ka/Kb（不同 CANN 版本策略有差异，确保一致）
   header.cubeTiling.M  = M;
   header.cubeTiling.N  = N;
   header.cubeTiling.Ka = K;
   header.cubeTiling.Kb = K;
        ↓
6. 计算派生计数 mTotalCnt / nTotalCnt / totalBlock
   mTotalCnt  = (M + singleCoreM - 1) / singleCoreM;
   nTotalCnt  = (N + singleCoreN - 1) / singleCoreN;
   totalBlock = mTotalCnt * nTotalCnt;
        ↓
7. 多核切分扩展（当 totalBlock < aicCoreNum 时可选择执行）
        ↓
7. （大算子）计算 L2 级 mTileCntL2 / nTileCntL2 / mTileBlock / nTileBlock
        ↓
8. （BatchMatMul）填充 MultiBatchInfo
        ↓
9. 把 TilingHeader 序列化到 device 端 uint8 tensor（blocking copy）
        ↓
10. EXEC_KERNEL_CMD(<op_name>, blockDim, A, B, C, [Bias], tilingTensor)
    blockDim = min(usedCoreNum, totalBlock)
```

---

## Tiling 关键参数总结

| 参数类别 | 字段 | 来源 |
|---------|------|------|
| 矩阵维度 | M, N, Ka, Kb | host 输入 |
| L2 切分 | mTileCntL2, nTileCntL2, mTileBlock, nTileBlock, calOrder | host 自定义计算 |
| 核数 | usedCoreNum | `≤ 已核实的 Host 平台容量/核数` |
| 转置 | transA, transB | host 输入 |
| 精度 | isHf32 | host 选项 |
| Bias | isBias | host 输入 |
| Batch | MultiBatchInfo | BatchMatMul host |

---

## 设计检查清单

- [ ] 维度匹配：`Ka == Kb`；BatchMatMul 满足广播规则
- [ ] 对齐：`baseM, baseN, singleCoreM, singleCoreN` 是 `ALIGNED_H=16` 的整数倍
- [ ] 核数：`usedCoreNum ≤ 已核实的 Host 平台容量/核数`
- [ ] blockDim 取 `min(usedCoreNum, totalBlock)` 防止富余核越界
- [ ] 多核切分扩展：当 `totalBlock < aicCoreNum` 时，可缩小 `singleCoreM/N`
- [ ] kernel 入口有 `if (asc_get_block_idx() >= totalBlock) return;` 越界守卫
- [ ] TilingHeader → device tensor 必须 blocking copy（non_blocking=false）
- [ ] CubeMathType host/kernel 配对：NORMAL ↔ SetHF32(false, 0)；HF32 ↔ SetHF32(true, 1)
- [ ] Batch 维度 ≤ 4
- [ ] 小算子（M*N*dtype ≤ L2/2）跳过 L2 切分

## 算子差异化

| 算子类型 | 特殊特性 | Tiling 差异 |
|---------|---------|------------|
| MatMul | 基础 | 无 batch；可选 L2/Split-K |
| BatchMatMul | 多 batch | 叠加 `MultiBatchInfo`；`IterateBatch`；跨调用 `indexInit_` 避免尾核空转 |
| MatMulBias | 带 bias | `isBias=1` |
| MatMulAdd | 与额外加法融合 | 在 Iterate 后/前插入 vector 加法（规划中） |
| MatMulQuant | INT8 量化 | A/B INT8、C FP16/INT32；deqScale fixpipe（规划中） |

## 性能优化要点

| 优化点 | 说明 | 详见 |
|--------|------|------|
| L2 Cache | 合理设置 mTileBlock×nTileBlock ≤ L2/2 | [L2 级 Tiling](#l2-级-tilingmn-方向切分) |
| 负载均衡 | 整核/尾核误差 ≤ 1 个 base 块 | [Block 级 Tiling](#block-级-tiling核间切分) |
| 错位分核 | LCM 错位避免 bank 冲突 | [错位分核](#错位分核avoid-bank-conflict) |
| Serpentine | N 方向偶/奇行交替反向遍历 | [Serpentine](#serpentine-反向遍历) |
| enUnitFlag | 99% 自定义算子需要 enUnitFlag=true | `asc-harness-query-find-kernel-apis` skill → `api-matmul.md` |
| L1 Full Load | M*Ka 或 Kb*N 能塞进 L1 时启用 MM_CFG_L1_FULL_LOAD | `asc-harness-query-find-kernel-apis` skill → `api-matmul.md` |
| Split-K | K ≫ M*N 时优先 Multi Core Split-K + ATOMIC_ADD | [Split-K 策略](#split-k-策略补充) |
| Batch 合并 | batchB==1 && !transA 时合并到 M | [Batch 合并到 M](#batch-合并到-m) |
| ND→NZ | 维度对齐到 16 时不要转换；非对齐时考虑 MM_CFG_VEC_ND2NZ | [ND2NZ 格式对齐](#nd2nz-格式对齐) |

## Split-K 策略（补充）

当 K ≫ M*N 时，可将 K 维度切分到多个核上并行处理：

| 类型 | 触发条件 | 实现 |
|------|---------|------|
| Single Core Split-K | K 中等 | 单核 K 切分，串行累加 |
| Multi Core Split-K | K ≫ M*N | 多核并行计算 K 片，最后 Atomic Add 到同一 C 块 |
| Deterministic Split-K | 需要可复现 | 多核计算 + workspace 累加 + 最终归约 |


## ND2NZ 格式对齐

当输入为 ND 格式但 cube 内部需要 NZ 时，M/K 维度需对齐到 c0Size：


> 格式转换方式：`MM_CFG_VEC_ND2NZ` 让 Vector 在 kernel 内自动转换（详见 `api-matmul.md`）。
