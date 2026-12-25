# 实现①：NDDMA 搬入即广播

> 主文档：[broadcast_design.md](broadcast_design.md)　|　参考代码：[设计说明](broadcast_design.md)（`MakeNddmaParams` / `BroadcastNddma`）

## 思路

用多维 DMA（NDDMA）一次搬运，把广播轴的源 stride 置 0 → DMA 引擎在 GM→UB 过程中自动复制。**不占 Vector 单元**（只走 MTE2）。

## 适用

有广播轴、广播轴落在 UB tile **内**（切分轴或其下的尾轴）：
- 大 dtype（FP32/INT32 等，不在 {INT8,UINT8,FP16,BF16,INT16,UINT16}）；
- 或 B8/B16 但尾轴**非对齐**。

判定走 ① 还是 ② 看 `outputStrides[ubSplitAxis] != inputStrides[ubSplitAxis]`——这表示 **UB tile 内 split 轴跨度不一致**（切分轴广播，或切分轴连续但其下尾轴广播，如 `[M,1]→[M,N]`），此时走 ① DMA 复制；tile 内完全连续（广播轴全在外层）则退化为 ②。

## Kernel 写法

```cpp
// 每核外循环（节选，完整见 code/broadcast_add_kernel.cpp）
for (int64_t loop = 0; loop < ubLoopNum; loop++) {
    if (loop != 0) UpdateAxesIndices(axes, outputDims, ubSplitAxis, ubOuter);
    int64_t rows = (axes[ubSplitAxis] == ubOuter - 1) ? ubTail : ubFormer;
    int64_t off  = GetGmOffset(axes, inputStrides[i], ubSplitAxis, ubFormer);
    __ubuf__ T* ub = inputSlots + (loop & 1) * slotStride;
    // 使用槽位前等待上轮最后消费者的复用事件。
    BroadcastNddma(xGm[off], ub, outputDims, outputStrides, inputStrides[i],
                   shapeLen, ubSplitAxis, /*ubSplitSize=*/rows);   // ← code/broadcast_common.h
    // NDDMA 为 MTE2 生产者，按实际计算消费者通知并等待 MTE2→V。
    // ... 计算 + CopyOut
}
```

`BroadcastNddma` 内部：

```cpp
if (outputStrides[ubSplitAxis] != inputStrides[ubSplitAxis]) {
    // MakeNddmaParams 生成每一维的 size / srcStride / dstStride，单位均为元素。
    // loop0 为最内维；未使用维 size=1、stride=0；所有 padding 为零。
    auto params = MakeNddmaParams(outputDims, outputStrides, inputStrides,
                                    shapeLen, ubSplitAxis, rows);
    asc_set_ndim_loop0_stride(params.dstStride[0], params.srcStride[0]);
    asc_set_ndim_loop1_stride(params.dstStride[1], params.srcStride[1]);
    asc_set_ndim_loop2_stride(params.dstStride[2], params.srcStride[2]);
    asc_set_ndim_loop3_stride(params.dstStride[3], params.srcStride[3]);
    asc_set_ndim_loop4_stride(params.dstStride[4], params.srcStride[4]);
    asc_ndim_pad_count_config padding{};
    asc_set_ndim_pad_count(padding);
    asc_ndim_copy_gm2ub(ub, gm, params.size[0], params.size[1],
        params.size[2], params.size[3], params.size[4],
        0, 0, false, asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM);
} else {
    asc_copy_gm2ub_align(ub, gm, uint32_t(rows * inputStrides[ubSplitAxis] * sizeof(T)));
}
```


```cpp
struct BroadcastNddmaLoops {
    uint32_t size[5];
    uint64_t srcStride[5];
    uint64_t dstStride[5];
};

__aicore__ inline BroadcastNddmaLoops MakeNddmaParams(
    const int64_t* outputDims, const int64_t* outputStrides,
    const int64_t* inputStrides, int64_t shapeLen,
    int64_t ubSplitAxis, int64_t ubSplitSize)
{
    // 调用方保证 1 <= shapeLen-ubSplitAxis <= 5，且所有字段在指令范围内。
    BroadcastNddmaLoops p{{1, 1, 1, 1, 1}, {}, {}};
    for (int64_t axis = shapeLen - 1; axis >= ubSplitAxis; --axis) {
        const int64_t dim = shapeLen - 1 - axis;
        p.size[dim] = axis == ubSplitAxis ? ubSplitSize : outputDims[axis];
        p.srcStride[dim] = inputStrides[axis];
        p.dstStride[dim] = outputStrides[axis];
    }
    return p;
}
```

参数装配 `MakeNddmaParams`：从尾轴往前填 `NDDMA_DIM(=5)` 个轴，广播轴的 `loopSrcStride` 天然为 0（因 `inputStrides[广播轴]=0`）→ 引擎复制；非广播轴填真实 stride。高位不足补 `loopSize=1` 的轴。

## 注意

- `NDDMA_DIM = 5`：单次多维 DMA 最多 5 维。`rank = shapeLen - ubSplitAxis > 5` 时 `MakeNddmaParams` 的 `axisInsideUb` 会变负越界。官方 atvoss 走 with-loop NDDMA（按融合轴拆，`BroadcastNddmaWithLoop`）；**本样例未实现 with-loop，rank>5 不在实现范围内**。
- 广播轴 `loopSrcStride = 0` 是复制关键；非广播轴填真实 stride。
- 与 ② 共用同一段 kernel：是否进 ① 由运行期 `outputStrides[ubSplitAxis] != inputStrides[ubSplitAxis]`（tile 内 split 轴跨度不一致）决定，不等同于"切分轴是广播轴"。
