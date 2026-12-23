---
type: "Runbook"
title: Transpose 只吃稠密 16×16 块：X^T 快路径
description: dav-m200 的 Transpose(dst, src) 即 vtranspose，无 stride 参数、只吃 UB 里稠密的 16×16 half 块；按"每 pass 一个 l-block"staging 成 [Ci][16] 再转置成 tiled-NZ，8 核 6 个几何 bit-exact；相对 Gather 行主序拷贝大几何 ≈2.9×、小几何 1.1–1.8×；L 非 16 倍数走 Gather 稠密化再转置。
tags: [task.optimization, topic.data_movement.layout_transform, topic.programming_model.execution_unit.vector, topic.data_movement.data_copy]
status: stable
sources: []
created_at: '2026-12-02T01:35:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# Transpose 只吃稠密 16×16 块：X^T 快路径

## 现象

conv1d（Ascend310P3，dav-m200）要把输入 x `[N, Ci, L]`（fp16）物理转置成 X^T `[l, c]` 并按 tap 移位，供裸 cube GEMM 当 B 操作数（`LoadData2D` 只能寻址 512 B 分形，tap 偏移窗口必须由 prep kernel 物化）。候选原语两个：`Gather`（行主序任意偏移）与 `Transpose(dst, src)`（vtranspose）。探针 P5 第一版把"每核 2 个 l-block"的 strided staging 直接喂给 `Transpose`，c4/c7 失败（每核只持 1 个 l-block 的几何 c3/c2/c8/c0 则 bit-exact）；查 SDK `dav_m200` 的 transpose 实现：`vtranspose` 内在函数**没有 stride 参数**（只有 dst, src），只处理稠密 16×16 half 块。改成"每个 pass 只处理一个 l-block，staging 为稠密 `[Ci][16]`"后，r3 上板 6 个几何全部 `correct=True max_abs=0.0`：

```
cfg vT-XT-c4       mode=5 N=2 Ci=128 L=256 Lp=256 kw=3 -> correct=True max_abs=0.0
cfg vT-XT-c7       mode=5 N=1 Ci=80 L=144 Lp=144 kw=3 -> correct=True max_abs=0.0
cfg vT-XT-c3       mode=5 N=2 Ci=64 L=128 Lp=128 kw=3 -> correct=True max_abs=0.0
cfg vT-XT-c2       mode=5 N=4 Ci=32 L=64 Lp=64 kw=3 -> correct=True max_abs=0.0
cfg vT-XT-c8       mode=5 N=2 Ci=32 L=32 Lp=32 kw=1 -> correct=True max_abs=0.0
cfg vT-XT-c0       mode=5 N=1 Ci=16 L=16 Lp=16 kw=1 -> correct=True max_abs=0.0
TIMING vT-XT-c4 13797 elem/us | Gather-XT-c4 4828 elem/us | Xp-c4 1309 elem/us   (over 8 cores; per-geometry us in manifest)
```

生产 prep kernel（K1）随后采用同一形式（`LoadDense` 2D DMA → `Transpose` → 2D `DataCopy`），L 非 16 倍数的例走"Gather 稠密化到整块再转置"的慢路径，精度两套判定 32/32。

## 适用场景

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，向量 kernel（8 AIV 核）。
- API 路径：`Transpose(const LocalTensor<half>& dst, const LocalTensor<half>& src)`（`vtranspose`）、`DataCopy` + `DataCopyParams`（2D strided 取行块 / 整块写回）、`SetFlag/WaitFlag<HardEvent::MTE2_V|V_MTE3|MTE3_V>`、`PipeBarrier<PIPE_ALL>`；慢路径 `Gather`（偏移为字节单位）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（需要 `[c][l] → [l][c]` 物理转置且行距 ≡ 0 mod 16 half 的任意搬运 kernel）。
- 路线优先级：`recommended_fastpath`（对齐 L）；`safety_fallback` = Gather 稠密化再转置（非对齐 L），fallback 声明：仅当 L 不是 16 的倍数时走慢路径，相对快路径慢约 3×。
- 明确不适用 / 未验证场景：fp32/int16 的 `Transpose` 块几何未验证；arch35/arch22 未验证（vtranspose 为 dav-m200 特有内在函数）；`LoadData2D` 的分形寻址约束本身未在本卡单独验证。

## 判别方法

1. `Transpose` 输出错值且只出现在"每核处理 ≥2 个 l-block"的几何，单 block 几何正确 → staging 不稠密；
2. 查 `impl/basic_api/dav_m200/...transpose...`：`vtranspose` 签名无 stride 参数 → 源/目标必须是 UB 内连续的 16×16 half 块；
3. 把 staging 改为每 pass 一个 l-block（`[Ci][16]` 稠密）后 bit-exact 即确认。

## 解决配方

已验证的 X^T kernel 单元（探针 mode 5，verbatim；`xGm` 为 `[N, Ci, L]` fp16，`oGm` 为 tiled-NZ `[N][lb][c1][16 l][16 c]`，`Lp = L` 对齐）：

```cpp
    if (mode == 5) {
        // ---- P5: hardware vtranspose (Transpose(dst, src) = DENSE 16x16 half block; c-tier m200-vtranspose-16x16-block-geometry),
        //      blockDim 8, ALIGNED L only.  Core b owns l-blocks [b*lbpp, ...); ONE l-block per pass so that the staging UB
        //      is [Ci][16] dense and every 16x16 (c1, lb) tile is 256 contiguous halfs.
        //      Per pass: 1 MTE2 (Ci blocks x 32B, srcStride = L/16 - 1) -> [Ci][16]; Ci/16 Transposes -> [c1][16 l][16 c];
        //      1 MTE3 of (Ci/16)*256 halfs to oGm[(n*lBlocks + lb)*(Ci/16)*256]  (tiled-NZ [N][lb][c1][16][16]).
        const int32_t core = static_cast<int32_t>(GetBlockIdx());
        const int32_t cores = static_cast<int32_t>(GetBlockNum());
        const int32_t lBlocks = Lp / 16;
        const int32_t lbpp = (lBlocks + cores - 1) / cores;
        const int32_t lb0 = core * lbpp;
        const int32_t lbs = MinI(lbpp, lBlocks - lb0);
        const int32_t NN = reps;                                   // batch N
        if (lbs <= 0) { PipeBarrier<PIPE_ALL>(); return; }
        TBuf<TPosition::VECCALC> sBuf, dBuf;
        pipe.InitBuffer(sBuf, Ci * 16 * 2 + 32);
        pipe.InitBuffer(dBuf, (Ci / 16) * 256 * 2 + 32);
        LocalTensor<half> sUb = sBuf.Get<half>();
        LocalTensor<half> dUb = dBuf.Get<half>();
        for (int32_t n = 0; n < NN; ++n) {
            for (int32_t lb = 0; lb < lbs; ++lb) {
                DataCopy(sUb, xGm[static_cast<int64_t>(n) * Ci * L + static_cast<int64_t>(lb0 + lb) * 16],
                         DataCopyParams{static_cast<uint16_t>(Ci), 1, static_cast<uint16_t>(L / 16 - 1), 0});
                SetFlag<HardEvent::MTE2_V>(evM2V);
                WaitFlag<HardEvent::MTE2_V>(evM2V);
                for (int32_t c1 = 0; c1 < Ci / 16; ++c1) {
                    Transpose(dUb[c1 * 256], sUb[c1 * 16 * 16]);                       // dense 16x16 half block: dst[l][c] = src[c][l]
                }
                PipeBarrier<PIPE_ALL>();                                             // V (vtranspose) -> MTE3 hand-off (vfix card)
                DataCopy(oGm[(static_cast<int64_t>(n) * lBlocks + lb0 + lb) * (Ci / 16) * 256], dUb,
                         DataCopyParams{1, static_cast<uint16_t>((Ci / 16) * 256 * 2 / 32), 0, 0});
                SetFlag<HardEvent::MTE3_V>(evMte3V);
                WaitFlag<HardEvent::MTE3_V>(evMte3V);
                PipeBarrier<PIPE_ALL>();                                             // next pass re-stages sUb (V read it) and rewrites dUb
            }
        }
```

要点：MTE2 用 `DataCopyParams{Ci, 1, L/16−1, 0}` 一次取 Ci 行 × 32 B（每行 16 个 half），落成稠密 `[Ci][16]`；`Transpose` 按 c1 分形写 `dUb[c1*256]`；MTE3 一次整块 `(Ci/16)·256` half 写出。生产 K1 为了让 store 与下一块转置重叠，用交替 slot 替代两处 `PIPE_ALL`，并补 `V_MTE2` 门控下一块 DMA（见 [WaitFlag 只门控目的管](../runtime/m200_unconsumed_event_token_at_exit_hangs_next_kernel.md)）。

## 设计决策

- 选 `Transpose` 而非 `Gather` 做快路径：同探针同几何的耗时比 `Gather/Transpose`——c4（65536 elem/8 核）≈2.9×、c3 1.8×、c7 1.4×、c2 1.15×、c8 1.06×：大几何优势显著，小几何只有 1.1–1.8×；`Gather` 吞吐 ≈955 elem/us/核（mode-0 单核 bit-exact 实测），行主序逐 tap 拷贝（Xp）比 `Transpose` 慢一个量级（逐几何绝对 us 只进 manifest）。
- 选"每 pass 一个 l-block"而非"每核多 block 一次取"：`vtranspose` 无 stride 参数，多 block 的 staging 不稠密就无法直接转置；多 block 的收益（少几次 MTE2）不值得再拆块重排。
- 放弃的候选：`LoadData2D` 的 `ifTranspose`/B 视图转置（两张既有卡均为负结果）；向量 `Transpose` 替代 cube 转置取操作数（既有负结果卡 `whole_block_transpose_stays_on_cube`，本卡只做搬运不做操作数转置）。
- 当前方案属 `recommended_fastpath`（对齐 L）/ `safety_fallback`（Gather 稠密化，非对齐 L）。

## 预防

- 用 `Transpose` 前确认源块在 UB 中稠密（16×16 half 连续 256 元素）；多块 staging 要按块分别转置。
- 非对齐 L（`L % 16 != 0`）不要试图用 strided DMA 凑块，先用 `Gather`（字节偏移表 ×2）稠密化到 16 倍数块再转置，pad 列由 host 的窄视图隐藏。

## 验证信号

来源：同一次 conv1d（Ascend310P3）Stage 6 的 P5 探针 r3 与生产 K1 的精度验证。

- 探针 r3（8 核、真实 N、`LANE_EXEC CLEAN`）：`vT-XT` 6 个几何全部 `correct=True max_abs=0.0`；同次 `Gather-XT` 亦 bit-exact（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 耗时比（profiler 中位数，8 核合计，`Gather/Transpose`）：c4 ≈2.9×（吞吐 13797 vs 4828 elem/us，`Xp` 1309 elem/us）、c3 1.8×、c7 1.4×、c2 1.15×、c8 1.06×（来源平台：Ascend310P3；证据等级：tool_observed）
- 生产 K1 采用该形式后：K1 校验器 A/Bp ok（对齐例），精度两套判定 32/32（含非对齐慢路径）、3 次逐位一致、冒烟 10/10（来源平台：Ascend310P3；证据等级：tool_observed）

## 失效边界

- 只验证了 fp16；`Transpose` 的 fp32/int16 块几何未验证（推断：同 16×16 元素块，未验证）。
- 只验证了 L ≡ 0 (mod 16) 的快路径；其它 L 走 `Gather` 稠密化慢路径，大几何相对慢约 3×。
- 小几何（每核 ≤ 1 个 l-block、数千 elem）`Transpose` 相对 `Gather` 只有 1.06–1.15×（c8/c2），优势在噪声边缘；快路径的收益主要来自大几何。
- `vtranspose` 是 dav-m200 特有；arch35/arch22 未验证，不推断可迁移。
- 未决项：
  1. 用更多几何量化 `Transpose` 的吞吐曲线（本次只有 6 点，大例 ≈13.8K elem/us/8 核）。
  2. 把"多 block 一次 MTE2 + 分块转置"与"每 pass 一 block"做 A/B（预计差异在 MTE2 次数，未尝试）。

## 坏实践

- 把 strided staging（每核 2 个 l-block，行距非 16 的倍数）直接喂给 `Transpose`——r1/r2 的失败形式。
- 用逐 tap 的行主序拷贝（Xp）做输入重排：同几何比 `Transpose` 慢 10× 以上。

## 误诊

- r2 失败时一度怀疑 `Transpose` 本身在多核下有问题或 N 循环的数据竞争（mode 3 的 V→MTE2 冒险确有另一处），实际 c4/c7 失败只因 staging 不稠密；修复 staging 后全部 bit-exact（agent 叙述，与 r3 工具输出一致）。
