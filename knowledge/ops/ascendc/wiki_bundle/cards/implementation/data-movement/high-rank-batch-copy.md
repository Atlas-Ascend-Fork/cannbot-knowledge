---
title: rank 大于 2 的输入按批块搬运：host 下发 cStride，整批进 UB 后 gather
summary: 把高维输入当 (N_total, C) 连续布局直读时，rank 大于 2 的 C 维元素被后维乘积隔开，精度全错且误差随维度升高放大。host 在 TilingData 下发 nTotal 与 cStride，kernel 把一个批的 C×cStride 连续数据一次 DataCopyPad 搬进 UB，批内按 32B 对齐行宽用 GetValue 收集，批间缓存复用。
use_when:
  - 跨行读取偏移错误，none 模式 MERE 0.22 到 0.92，维度越高越糟
  - kernel 逐样本处理，类别维 C 固定在 dim 1，输入要支持 rank 2 到 8
  - cStride 不是 32B 整数倍，gather 下标不确定乘对齐行宽还是原步长
platforms: [950]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/data-movement, symptom/precision-mismatch, mechanism/dma-stride, mechanism/dma-alignment, technique/batch-copy, api/DataCopyPad, api/DataCopyExtParams, api/GetValue, api/SetValue, api/InitBuffer]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/rank_over_2_flatten_batch_block_gather_recipe.md
---

# rank 大于 2 的输入按批块搬运：host 下发 cStride，整批进 UB 后 gather

## 适用条件

- 按行（逐样本）处理的 kernel 要支持 rank 2 到 8 的输入，类别维 C 固定在 dim 1，其余维全是样本维。配方在 950（Ascend950PR，arch35）与 CANN 9.1.0 上经 cross entropy loss 类算子的 rank 3 到 8 全量用例验证。
- C 不在 dim 1 的布局不适用（要先 transpose 或改下标推导，未验证）；对齐语义是 AscendC 通用口径，其他架构未上板验证。

## 要点

**先识别错法。** rank 大于 2 时第 dim1 维（C）的元素在内存中被其后维隔开：样本 row 的 C 个元素地址是 `n*C*cStride + c*cStride + i`，其中 cStride 是 dim 2 到末维的乘积。按 `(N_total, C)` 连续布局写 `inputGM[row * C]` 时读的是别的样本的数据，none 模式实测 MERE 0.22 到 0.92，维度越高放大越明显。

**host 算两个参数并下发。** TilingData 里显式放 nTotal（非 C 维的乘积）与 cStride（C 后所有维的乘积，2D 时为 1），不要在 kernel 里按 shape 反推：

```cpp
uint64_t C = inputShape.GetDim(1);
uint64_t nTotal = 1, cStride = 1;
for (size_t i = 0; i < inputShape.GetDimNum(); i++)
    if (i != 1) nTotal *= inputShape.GetDim(i);
for (size_t i = 2; i < inputShape.GetDimNum(); i++)
    cStride *= inputShape.GetDim(i);
```

**kernel 整批搬 UB，批内 gather。** 行号映射成批号与批内下标：`n = row / cStride`、`i = row % cStride`。一个批的输入是 GM 上 `C * cStride` 个连续元素，一次 DataCopyPad 搬完，批内所有行共享，批号变了才重搬：

```cpp
int64_t n = row / cStride_;
uint32_t i = row % cStride_;
if (n != curBatchIdx_) {
    curBatchIdx_ = n;
    DataCopyExtParams p;
    p.blockCount = cLength_;                    // C 个块
    p.blockLen  = cStride_ * sizeof(T);         // 每块 cStride 个元素
    p.srcStride = 0;                            // GM 上连续
    p.dstStride = 0;                            // UB 按 32B 对齐排放
    DataCopyPad(batchBlock, inputGM[n * cLength_ * cStride_], p, {false, 0, 0, 0});
    // MTE2_V 的 SetFlag/WaitFlag 配对照常
}
for (uint32_t c = 0; c < cLength_; c++)
    xLocal.SetValue(c, batchBlock.GetValue(c * batchRowAlign_ + i));
```

gather 用标量 GetValue、SetValue，因为样本在批内的下标跨 C 个块取同一个 i，向量 API 没有这种 gather 形态；ND 路径实测 C 不超过 256 时正确性优先、标量代价可接受。

**gather 下标乘对齐行宽，不乘原步长。** dstStride=0 时 UB 里每个块按 32B 对齐排放，所以 UB 内行宽是 `batchRowAlign_ = ceil(cStride / (32/sizeof(T))) * (32/sizeof(T))`（fp32 每行 8 元素对齐，fp16 与 bf16 是 16），下标必须是 `c * batchRowAlign_ + i`。用 `c * cStride_ + i` 在 cStride 非 32B 整数倍时读错元素，这是本配方最容易写错的一处。也不要把 dstStride 显式设成对齐块数：dstStride=0 已经按 32B 排放，再设会把对齐补齐算两遍。

**UB 分配与快路径。** 批块缓冲用 InitBuffer 分配，大小是 `cLength_ * batchRowAlign_ * sizeof(T)`，只在 cStride 大于 1 时分配；cStride 等于 1 走原 2D 路径（单块直拷），零额外开销。host 侧先 Contiguous 或 transpose 成 2D 的备选方案会把拷贝成本转给框架并多一次 GM 往返，不采用。

**边界与上限。** UB 占用随 C 与 cStride 增长，实测最大约 31KB，超预算先分块；blockCount 是 uint16_t，C 超过 65535 参数溢出要分批；批内缓存假设行序按批递增（按连续行切核天然满足），乱序访问只是退化成每行重搬，不影响正确性；不做批内缓存时搬运量放大 cStride 倍。

## 验证与边界

- rank 3 到 8 用例实测（950，CANN 9.1.0，Real 模式）：3D (64,256,7) fp32 MERE=3.55e-08，4D (16,10,28,28) MERE=3.31e-08，5D 到 7D 在 3.36e-08 到 6.25e-08，8D 为 4.06e-07；4D 软标签 mean 为 3.36e-07。同一批用例在按 2D 硬算的旧实现上 none 模式 MERE 0.22 到 0.92。
- 绝对性能未测量；标量 gather 耗时随 C 线性，C 很大时本配方性能受限。
- cStride 与 C 的上界（UB 预算与 uint16 blockCount）没有系统测定，接近上限前先自己核算。
- 标量 gather 的向量化替代（按 32B 段搬移加小尾 gather）未探索。
- 其他架构未验证。

## 来源与关联

- 来源：rank_over_2_flatten_batch_block_gather_recipe.md（`ops/ascendc/runbooks/compilation/`），支持展平参数、批块搬运与 gather 下标的全部配方和实测数字。
- DataCopyExtParams 的单位与 dstStride=0 补齐语义见 [DataCopyExtParams 步距单位随方向变：尾块 32B 上取整多读与多核写覆盖](datacopyextparams-stride-tail-round.md)。
- UB 预算的推导与守卫见 [host 侧 UB 预算怎么求](../memory-layout/host-ub-budget-derivation.md)。
- UB 预算与 kernel 分配对不上的排查见 [tiling 的 UB 预算与 kernel 实际分配对不上](../../debugging/runtime-faults/err-507035-tiling-ub-budget.md)。
