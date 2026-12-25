# SoftmaxV2 AR SmallR 模板

> 适用架构：arch35（A5 / DAV_3510）；本文 RegBase / Reg / MicroAPI / VF 内容为 arch35 独占。

## 1. 模板用途

针对 2D `[A1, R]` 布局、归约轴 R 极小（FP32 ≤ 16 / FP16/BF16 ≤ 32）的 Softmax 场景。通过将数据转置为 `(R, A1)` 布局，使短归约轴转到外层、长伴生轴转为向量化方向，将 VReg 利用率从 R/64 提升到接近 100%。

## 2. 输入输出布局和 Softmax 轴

- 输入 `x`：`[A1, R]`，行优先，Softmax 沿 R 轴（最后一轴）计算。
- 输出 `y`：`[A1, R]`，与输入同 shape、同 dtype。
- 内部转置为 `(R, A1)` 布局进行 VF 计算，输出前转置回 `(A1, R)`。

## 3. 适用 shape、dtype 和 UB 条件

| 条件 | 要求 |
|------|------|
| 输入维数 | 2D，A0 = 1 |
| R 大小 | FP32 ≤ 16，FP16/BF16 ≤ 32（R ≤ 2×VL_FP32 = 128 时可转置向量化） |
| dtype | FP32、FP16、BF16 |
| UB 约束 | `tileA0Len * rAligned * (dtypeSize*2 + 4) * 2 + tileA0Len * 4` ≤ UB |

## 4. C API 入口与资源

输入、输出使用 `__gm__` 指针，TilingData 提供本设计路径的维度、行距、切分和尾块。入口按目标工程契约声明并执行 `asc_init()`；UB 以对齐的独占区间承载，槽位读写由 `asc_sync_notify` / `asc_sync_wait` 管理。

GM→UB 使用 `asc_copy_gm2ub_align`，UB→GM 使用 `asc_copy_ub2gm_align`；计算链通过寄存器 load/store、mask、归约、指数和算术 C API 实现。输入 dtype、FP32 累积、输出转换和完整末拍容量必须同时核对。

## 5. 对应的 TilingData 和字段说明

对应 `SoftmaxV2ArSmallRTilingData`，定义在 [设计说明](usage_guide.md)。

| 字段 | 含义 | 单位 |
|------|------|------|
| totalA0Len | 转置后 A0 维长度（= 原 A1） | 元素数 |
| totalRLen | 归约轴 R 实际长度 | 元素数 |
| totalTiles | A0 方向总 tile 数 | tile |
| tilesPerCore | 每核 tile 数 | tile |
| tileA0Len | 主块 A0 tile 长度 | 元素数 |
| tileA0Tail | 尾块 A0 长度 | 元素数 |
| rTileBase | R 转置基础块（FP32=8/FP16=16） | 元素数 |
| rAligned | R 对齐后长度 | 元素数 |

## 6. Host tiling 参数计算方法

使用 [设计说明](usage_guide.md) 中的 `TilingArSmallR`：

```cpp
softmax_tiling::CaseShape shape{a1, r, 1, dtypeCode};
softmax_tiling::PlatformParam plat{ubSize, numBlocks};
SoftmaxV2ArSmallRTilingData td;
int64_t blockDim = softmax_tiling::TilingArSmallR(shape, plat, td);
```

关键计算：
- `rTileBase` = FP32 ? 8 : 16
- `rAligned` = CeilDiv(R, rTileBase) × rTileBase
- `tileA0Len` = a0TileNum × VL_FP32，受 UB 容量约束
- `totalTiles` = CeilDiv(A1, tileA0Len)

## 7. CopyIn、归约、归一化和 CopyOut 流程

```
Process:
  1. preload 第一个 tile，CopyInAndTransPose（MultiCopy 转置 (A1,R)→(R,A1)）
  2. for 每个 tile:
     a. CalcMaxSubExp: 逐 A0 列求 max，sub max，exp，写入 tmpLocal 和 tmpLocal2
     b. CopyInAndTransPose: 预载下一个 tile（双缓冲）
     c. CalcReduceSum: 沿 R 轴 ReduceSum（Pattern::Reduce::RA）
     d. CalcOutput: 逐列 div sum，FP16/BF16 做 Cast
     e. CalcTranspose: TransDataTo5HD 转置回 (A1,R)
     f. CopyOutY: DataCopyPad 写回 GM
```

## 8. 转置优化

- **MultiCopy 转置**：使用 `NdDmaParams<Tx, 2>` + `NdDmaLoopInfo<2>` 在 CopyIn 阶段直接完成 `(A1,R)→(R,A1)` 转置，避免额外转置 pass。
- **TransDataTo5HD**：输出前使用 `TransDataTo5HD` 将 `(R,A1)` 转回 `(A1,R)`，FP32 和 FP16/BF16 分别使用不同的 block 参数。
- **VF 向量化**：转置后长轴 A1 沿 VReg 方向，每个 VReg 可处理 64 个 FP32 元素，利用率接近 100%。

## 9. 主块、尾块、对齐和数值精度处理

- **主块/尾块**：`tileA0Len` 为主块长度，`tileA0Tail` 为最后一个 tile 的实际长度。尾块通过 `UpdateMask` 精确掩码处理。
- **对齐**：R 按 `rTileBase`（FP32=8/FP16=16）向上对齐，A0 按 `VL_FP32`（64）对齐。
- **数值精度**：FP16/BF16 输入在计算前 `Cast` 升至 FP32，计算完成后 `Cast` 降回原精度。使用 `castTraitFp16ToFp32` / `castTraitFp32ToFp16` 控制饱和模式和舍入。

## 10. 独立 Kernel 入口示例


## 11. 不适用场景和可选替代模板

| 不适用场景 | 推荐替代 |
|-----------|---------|
| R > 2×VL_FP32（128） | [AR FullLoad](softmax_v2_ar_full_load.md)（R 可载入 UB）或 [AR Recompute](softmax_v2_ar_recompute.md)（R 超 UB） |
| 3D [A1,R,A0] 布局（A0>1） | [ARA FullLoad](softmax_v2_ara_full_load.md) 或 [ARA Recompute](softmax_v2_ara_recompute.md) |
