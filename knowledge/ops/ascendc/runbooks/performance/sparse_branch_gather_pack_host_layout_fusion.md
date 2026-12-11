---
type: "Runbook"
title: "gather_pack 合并 host 稀疏布局链"
description: "用核内 LUT 索引 + 连续块搬运的 gather_pack 替代 host 端 gather/transpose/cast 小算子链，并让 softmax 直出 fp16。"
tags: [task.optimization, topic.data_movement.layout_transform, topic.compute.indexing]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# gather_pack 合并 host 稀疏布局链
## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上优化 SlaFwd 的稀疏分支时，`case46`（bf16，`[1,4,70621,96]`）的 `kernel_details` 显示 host 侧布局链占每个 step 的约 32%：

```
sla_gemm       30.3%
sla_softmax    23.2%
GatherV2       12.9%   ← host index_select 的 gather
sla_topk       10.3%
Transpose17     7.8%   ← vgT 的 host transpose
Cast16          5.9%   ← p.to(kHalf)
ClipByValueV2   2.7%
Add11/Add13     1.7%+1.2%
```

每个 chunk 的 host 代码先构造 `tk = lut*blkk + arange`、`rowsIdx = clamp(tk)+bh_off`，再 `kh.index_select(0, rowsIdx)`、`vh.index_select(0, rowsIdx)`，最后 `p.to(at::kHalf)`、`vg.transpose(-1,-2).contiguous()` 和多次 H2D。小算子数量多、每个 chunk 一次，形成固定税。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel + host 布局）。
- API 路径：`DataCopy`/`DataCopyParams`（连续块搬运）、`LUT` 读取与块索引、`SoftMax` 直出 dtype、host `EXEC_KERNEL_CMD`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 稀疏分支）；「按选中块的连续行批量搬运」模式可迁移到同类 gather-pack。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：NT GEMM 直出 vgT 的路线在本 trace 仅有 support 级观察（BT/NT 探针脚本未逐字保留，未达成正式证据），不采用；需要转置的消费方仍需 host `transpose` 或核内转置。

## 根因

host 端把「选中块列表」展开成逐行索引张量，再用 `index_select` 做 gather。每个 chunk 的固定开销包括：
- `lut*blkk + arange`、`clamp`、`+bh_off` 等 elementwise 小算子；
- 两次 `index_select`（kg/vg）；
- `p.to(kHalf)` 的整张量 dtype cast；
- `vg.transpose(-1,-2).contiguous()` 的整张量布局转换。

这些都在 kernel 之外重复执行，且与块数/行数相关。把块索引搬进 kernel、按「一个选中块 = 一段连续行」批量 `DataCopy`，并让 softmax 直接写 fp16，就能一次消掉大部分 host 小算子。

## 解决配方

用核内 LUT 索引的 `sla_gather_pack` 产出 kg/vg，softmax 直出 fp16，host 删除 gather/transpose/cast 小算子链。

## 完整代码

### 1) 核内 gather-pack kernel

```cpp
/* Sparse-branch operand pack: gather the selected key/value rows into the dense GEMM
 * operand layout, with the block indices evaluated in-kernel (no host index tensor).
 *   kh/vh : [groups*L, D] fp16 rows
 *   lut   : [groups*MQ, KP] int32, lut[(g*MQ + s0+ii)*KP + j] = selected key block index
 *   kg/vg : [groups*ch, S=real_topk*blkk, D] fp16, chunk-local
 * The rows of one selected block are consecutive in kh/vh, so a block is one contiguous
 * blkk*D burst; a batch of blocks is drained with one contiguous store.  The golden's
 * clamp(idx*blkk + t, 0, L-1) only bites in the last selected block (lut is ascending),
 * whose out-of-range rows repeat the last valid row. */
extern "C" __global__ __aicore__ void sla_gather_pack(
    GM_ADDR khGm, GM_ADDR vhGm, GM_ADDR lutGm, GM_ADDR kgGm, GM_ADDR vgGm,
    int64_t groups, int64_t MQ, int64_t L, int64_t D, int64_t blkk, int64_t realTopk,
    int64_t KP, int64_t s0, int64_t ch)
{
    constexpr int32_t kLutMax = 1024;          // int32 lanes (host gate: KP <= 1024)
    constexpr int32_t kStageBytes = 96 * 1024;  // per-batch staging (E33-friendly bursts)
    GlobalTensor<half> gKh;
    GlobalTensor<half> gVh;
    GlobalTensor<half> gKg;
    GlobalTensor<half> gVg;
    GlobalTensor<int32_t> gLut;
    gKh.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(khGm));
    gVh.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(vhGm));
    gKg.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(kgGm));
    gVg.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(vgGm));
    gLut.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t *>(lutGm));

    TPipe pipe;
    TBuf<TPosition::VECCALC> bLut;
    TBuf<TPosition::VECCALC> bStage;
    pipe.InitBuffer(bLut, kLutMax * sizeof(int32_t));
    pipe.InitBuffer(bStage, kStageBytes);
    LocalTensor<int32_t> lutUb = bLut.Get<int32_t>();
    LocalTensor<half> stage = bStage.Get<half>();

    const int32_t D32 = static_cast<int32_t>(D);
    const int32_t blk32 = static_cast<int32_t>(blkk);
    const int32_t rowBlk = D32 * 2 / 32;       // 32B blocks per row (D % 16 == 0)
    const int32_t blockElems = blk32 * D32;
    int32_t maxBlocks =
        kStageBytes / (blockElems * static_cast<int32_t>(sizeof(half)));
    if (maxBlocks * blk32 > 2048) {
        maxBlocks = 2048 / blk32;
    }
    if (maxBlocks < 1) {
        maxBlocks = 1;
    }
    const int64_t S = realTopk * blkk;
    const int64_t rt = realTopk;

    const int64_t step = static_cast<int64_t>(GetBlockNum());
    for (int64_t t = static_cast<int64_t>(GetBlockIdx()); t < groups * ch; t += step) {
        const int64_t g = t / ch;
        const int64_t i = s0 + (t - g * ch);
        CopyIn(lutUb, gLut, (g * MQ + i) * KP, KP);
        PipeBarrier<PIPE_ALL>();
        const int64_t out0 = t * S;
        int32_t tailValid = blk32;
        {
            const int32_t lastIdx = lutUb.GetValue(static_cast<int32_t>(rt - 1));
            const int64_t lastRow = static_cast<int64_t>(lastIdx) * blkk;
            if (lastRow + blkk > L) {
                tailValid = static_cast<int32_t>(L - lastRow);
            }
        }
        const int64_t fullBlocks = (tailValid == blk32) ? rt : (rt - 1);
        for (int32_t which = 0; which < 2; ++which) {
            const GlobalTensor<half> &src = (which == 0) ? gKh : gVh;
            const GlobalTensor<half> &dst = (which == 0) ? gKg : gVg;
            int64_t j = 0;
            while (j < fullBlocks) {
                int32_t nb = static_cast<int32_t>(
                    (fullBlocks - j > maxBlocks) ? maxBlocks : (fullBlocks - j));
                for (int32_t b = 0; b < nb; ++b) {
                    const int32_t idx = lutUb.GetValue(static_cast<int32_t>(j + b));
                    DataCopyParams pin;
                    pin.blockCount = static_cast<uint16_t>(blk32);
                    pin.blockLen = static_cast<uint16_t>(rowBlk);
                    pin.srcStride = 0;
                    pin.dstStride = 0;
                    const int64_t srcRow = g * L + static_cast<int64_t>(idx) * blkk;
                    DataCopy(stage[b * blockElems], src[srcRow * D], pin);
                }
                PipeBarrier<PIPE_ALL>();
                DataCopyParams pout;
                pout.blockCount = static_cast<uint16_t>(nb * blk32);
                pout.blockLen = static_cast<uint16_t>(rowBlk);
                pout.srcStride = 0;
                pout.dstStride = 0;
                DataCopy(dst[(out0 + j * blkk) * D], stage, pout);
                PipeBarrier<PIPE_ALL>();
                j += nb;
            }
            if (tailValid < blk32) {
                const int32_t idx = lutUb.GetValue(static_cast<int32_t>(rt - 1));
                const int64_t srcRow = g * L + static_cast<int64_t>(idx) * blkk;
                DataCopyParams pin;
                pin.blockCount = static_cast<uint16_t>(tailValid);
                pin.blockLen = static_cast<uint16_t>(rowBlk);
                pin.srcStride = 0;
                pin.dstStride = 0;
                DataCopy(stage, src[srcRow * D], pin);
                PipeBarrier<PIPE_ALL>();
                for (int32_t rr = tailValid; rr < blk32; ++rr) {
                    Adds(stage[rr * D32], stage[(tailValid - 1) * D32],
                         static_cast<half>(0), D32);
                }
                PipeBarrier<PIPE_ALL>();
                DataCopyParams pout;
                pout.blockCount = static_cast<uint16_t>(blk32);
                pout.blockLen = static_cast<uint16_t>(rowBlk);
                pout.srcStride = 0;
                pout.dstStride = 0;
                DataCopy(dst[(out0 + (rt - 1) * blkk) * D], stage, pout);
                PipeBarrier<PIPE_ALL>();
            }
        }
    }
}
```

### 2) host 侧替换

```cpp
/* Sparse-branch gather-pack: selected key/value rows -> dense GEMM operands, with the
 * block indices evaluated in-kernel (replaces the per-chunk host clamp/add/gather). */
void LaunchGatherPack(const at::Tensor &kh, const at::Tensor &vh, const at::Tensor &lut,
                      const at::Tensor &kg, const at::Tensor &vg, int64_t groups, int64_t MQ,
                      int64_t L, int64_t D, int64_t blkk, int64_t realTopk, int64_t KP,
                      int64_t s0, int64_t ch)
{
    TORCH_CHECK(blkk == 64 && D % 16 == 0 && realTopk >= 1 && KP <= 1024,
                "sla_gather_pack: shape gate failed");
    const int64_t bd = block_dim(groups * ch);
    EXEC_KERNEL_CMD(sla_gather_pack, bd, kh, vh, lut, kg, vg, groups, MQ, L, D, blkk,
                    realTopk, KP, s0, ch);
}
```

forward 的 chunk 循环：

```cpp
        for (int64_t s0 = 0; s0 < MQ; s0 += kMqChunk) {
            const int64_t ch = std::min<int64_t>(kMqChunk, MQ - s0);
            // gather-pack: the selected key/value rows land directly in the dense GEMM
            // operand layout; the block indices are evaluated in-kernel (the host no
            // longer builds tk/rowsIdx nor launches an aclnn gather per chunk).
            auto kg = at::empty({groups * ch * S * D}, hopt);
            auto vg = at::empty({groups * ch * S * D}, hopt);
            LaunchGatherPack(kh, vh, lut, kg, vg, groups, MQ, L, D, blkk, real_topk, KP,
                             s0, ch);
            auto sc = at::empty({groups, ch, blkq, S}, f32opt);
            // ...
            // softmax writes the GEMM operand dtype directly (one rounding, same math)
            auto p = at::empty({groups, ch, blkq, S}, hopt);
            keep(kg);
            keep(sc);
            // ...
            auto vgT = vg.view({groups, ch, S, D}).transpose(-1, -2).contiguous();
            LaunchGemm(p, vgT, os, tab, groups * ch, blkq, D, S, D, D, GemmMode::BT);
```

### 3) softmax 直出 fp16

```cpp
            Div(sBuf, sBuf, work, R * nLanes);
            if (outHalf != 0) {
                // the GEMM operand is fp16; one rounding here replaces a full f32
                // write + a separate AI-core f32->f16 cast of the whole score matrix
                LocalTensor<half> hOut = work.ReinterpretCast<half>();
                Cast(hOut, sBuf, RoundMode::CAST_NONE, R * nLanes);
            }
            PipeBarrier<PIPE_ALL>();
            if (outHalf != 0) {
                LocalTensor<half> hOut = work.ReinterpretCast<half>();
                DataCopyParams p;
                p.blockCount = static_cast<uint16_t>(R);
                p.blockLen = static_cast<uint16_t>(S * 2 / 32);
                p.srcStride = static_cast<uint16_t>((nLanes - static_cast<int32_t>(S)) * 2 / 32);
                p.dstStride = 0;
                DataCopy(gPh[ts * S], hOut, p);
            } else {
                DataCopyParams p;
                p.blockCount = static_cast<uint16_t>(R);
                p.blockLen = static_cast<uint16_t>(S * 4 / 32);
                p.srcStride = static_cast<uint16_t>(padBlocks);
                p.dstStride = 0;
                DataCopy(gP[ts * S], sBuf, p);
            }
            PipeBarrier<PIPE_ALL>();
```

streaming 分支同样加 `outHalf` 的 Cast + `DataCopy(gPh, ...)`；fp32 路径保持原契约。

## 设计决策

- 块索引在核内算：`lut` 每行只有 `KP` 个 int32（≤1024），拷进 UB 后按块取 `GetValue`；每块 1 个标量，属允许的 per-block 控制标量，不构成 per-element 标量环。
- 按「一个选中块 = 一段连续行」批量搬运：一个块一次 `DataCopy`（blockCount=blkk、blockLen=D*2/32），多个块先在 96KB staging 里拼好再一次连续 store，减少 MTE3 次数。
- 末块 clamp：`lut` 升序，只有最后一个块可能越过 `L`；越界行复制最后一行有效行（与 golden 的 `clamp(idx*blkk+t,0,L-1)` 一致）。
- fp16 直出用一次 Cast 取代「整张量 f32 写 + host f32→f16 cast」；与删除的 `p.to(kHalf)` 同为 RNE。
- 放弃的路线：NT GEMM 直出 `vgT`（本 trace 只有 support 级观察，探针脚本未逐字保留，未达成正式证据）。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV，UB 256KB（预留 248KB）。
- 相关文件：`op_kernel/sla_kernels.cpp`（`sla_gather_pack`）、`op_kernel/sla_softmax.cpp`（`outHalf`）、`op_host/sla_host.cpp`（`LaunchGatherPack`、forward chunk）。
- 复现/验证：`perf/101_SlaFwd/opt_iter_03/`（before/after profile、precision、performance_corrected）。

## 预防

- 先把 host 小算子链按 kernel 明细列出来（Gather/Transpose/Cast/Clip/Add），再决定合并顺序；不要凭直觉只融合「看起来最大」的一个。
- gather-pack 的块索引必须与 topk 的 `lut` 语义一致（升序、末块 clamp），并用全量精度覆盖末块形状。
- 直出 dtype 时确认下游 GEMM 的 operand dtype 与舍入模式一致。

## 验证信号

- 改前 case46 kernel 明细：GatherV2 12.9%、Transpose17 7.8%、Cast16 5.9%、ClipByValueV2 2.7%、Add11/13 2.9%（来源平台：310p；证据等级：tool_observed）。
- 改后 case17 kernel 明细：`sla_gather_pack` 3.4%，上述 host 布局小算子从列表中消失，`Transpose10`（vgT）仍 3.9%（来源平台：310p；证据等级：tool_observed）。
- R3 全量精度 50/50、确定性 5/5；相对 R2 路线（同算子、同一 13 例、来源平台 310p）asc 几何改善约 +4.8%（13 例）/+6.2%（11 例稳定子集）（来源平台：310p；证据等级：tool_observed）。
- 同算子相对对比（R3 vs R2，固定 13 例、device 1，asc）：case17 −15.4%、case24 −14.6%、case40 −14.3%、case37 −9.9%、case16 −5.5% 等（来源平台：310p；证据等级：tool_observed）。

## 性能影响

- 同一算子内部、同一 13 例口径：R3 相对 R2 的 asc 几何改善为 1.0477（13 例）/1.0623（11 例稳定子集），来源平台 310p。
- 收益集中在 host 布局链占比高的大盘例（case17/40/46）；小例主要受益于去掉 cast 与少量小算子。
- vgT 的 host transpose 仍保留（约 3.9%）；NT 直出路线在本 trace 仅作 support 级观察（探针脚本未逐字保留），未采用。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的 DataCopy 粒度/Scatter 支持未验证，推断可迁移。
- 依赖 `blkk==64`、`D%16==0`、`KP<=1024`、`lut` 升序；不满足时 host fail-loud，无 fallback。
- 未覆盖：需要真正转置且无法用 host transpose 的场景（NT 路线不可用）。
- 未决项：vgT 直出的核内 transpose 在本 trace 未实现（评估过 16×16 子块 Transpose 成本更高）；若后续要消除最后 3.9%，优先做核内转置的探针。

## 坏实践

- 每个 chunk 在 host 上重建 `tk/rowsIdx` 并两次 `index_select`：固定税高、且把小算子数量放大到 chunk 数倍。
- 在 kernel 输出 fp32 后回 host 再 `p.to(kHalf)`：多一次整张量往返和一个 AI-core cast。
- 用 NT GEMM 消除 transpose 而不先用不规则 n 做位级等价探针。

## 误诊

- 曾以为 NT GEMM 路径对所有形状都与 BT 逐位等价；本 trace 只有 support 级观察（探针脚本未逐字保留），该路线未采用。
- 曾把 case40 的 asc 大幅下降当作真实收益；实际是 msprof quick 捕获截断（隔离重测后改善约 14%）。
