---
type: "Runbook"
title: "dav-m200 向量 repeat 步长与掩码陷阱"
description: "dav-m200 repeat-form 向量指令的三类步长/掩码陷阱：混合 dtype Cast 的源/目的 repeat 步长、逐 lane Sub 的 src1BlkStride=1，以及 Duplicate 掩码位选 1.0 落错 lane 需每列一 repeat；均给出修复配方与实测信号。"
tags: [task.debugging, topic.precision, topic.programming_model.execution_unit.vector, topic.implementation.masking]
status: stable
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/SIMD_compute/high_dim_split.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/include/basic_api/kernel_struct_binary.h
    role: header
created_at: '2026-11-18T18:54:24Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# dav-m200 向量 repeat 步长与掩码陷阱

## 现象

在纯向量 direct-conv 中，短行计算正确，行宽进入第二个 64 元素 repeat 后整段错值。逐位置对拍显示前段仍可匹配，后段被另一轮转换的数据覆盖；这不是卷积权重或累加公式错误。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

在 Ascend310P3 的 SDPA-Backward 第二个 kernel 中，`P^T` 需要按 query lane 减去不同的 LSE 值。生产 kernel 的分形 dump 显示，query-column 0–7 正确而 8–15 开始错误；错误不是随机竞态。代码已经用 `Gather` 取出 16 个不同 lane 值，并通过倍增 `Adds` 把该向量复制到 `[64,16]` 的各行，但 `Sub` 仍写成 `BinaryRepeatParams{1,1,0,2,2,2}`。

将 LSE 与 DTerm 两处 `Sub` 的第三个参数从 0 改为 1 后，非 causal 三输出立即恢复到小相对误差；causal 仍保留独立错误，说明本卡与后续 mask 修复不是同一根因。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

conv1d（Ascend310P3，dav-m200）的 prep kernel 把 bias 折成 GEMM 的"额外 k 列"：B 操作数的常数块 `cst_`（fp16，`Np·16` 个元素，按列 16 个 half 一组）需要每列 lane 0 为 1.0、其余为 0。实现（v1）：

```cpp
            // set lanes 0,16,32,48 of every 64-lane (fp16) repeat to 1.0 : mask bits {0,16,32,48}
            const uint64_t m = (1ULL << 0) | (1ULL << 16) | (1ULL << 32) | (1ULL << 48);
            Duplicate(cst_, static_cast<half>(1.0), m, static_cast<uint8_t>(cntA / 64), {1, 1, 8, 8});
```

意图：每个 repeat 处理 64 个 half（128 B = 4 块 = 4 列），掩码位 0/16/32/48 分别是 4 列的 lane 0，`{1,1,8,8}` 让下一个 repeat 前进 8 块……K1 校验器（`k1v_check.py`，prep workspace 对 CPU 模型）在 c8 几何 `(N=2, Ci=32, L=32, Co=256, kw=1)` 报常数块错：

```
K1V[fp16] c8 (2, 32, 32, 256, 1) Cp=32 K=32 Kg=48 coPad=256 Lp=32 Np=64: A ok | Bp WRONG nnz=960/3072 (2, 0, 1): got=1.0 exp=0.0 (2, 0, 2): got=1.0 exp=0.0 (2, 0, 3): got=1.0 exp=0.0
```

下标 `(k1=2, col=0, kk=1..3)`：1.0 出现在第 0 列的 lane 1、2、3，而不是各列的 lane 0——掩码位与 lane 的对应关系与假设不符（A 路径 `A ok` 说明 bias 列本身没问题）。改成"每列一个 repeat、掩码只选 lane 0、repeat 步进 1 块"后常数块正确（同一校验器下 c8 剩余错值全部落到 col 16，属另一根因——快路径漏写最后一个 l-block——与常数块无关）。

## 适用场景

- 工程形态：dav-m200 纯向量 kernel 的 fp16 输入行转 fp32 计算行。
- API 路径：`Cast`、`UnaryRepeatParams{1,1,dstRepStride,srcRepStride}`、64 元素 repeat。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / NpuArch 2002），CANN 9.0.0；frontmatter 仅登记 `310p`。
- 适用粒度：`platform_wide`。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：其他 dtype 方向和其他 repeat 形状未验证；反向 Cast 不沿用这组数值。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

- 工程形态：AscendC torch-extension raw-launch，在 `[64,16]` 分形上消费逐 lane 向量。
- API 路径：`Gather`、倍增 `Adds`、repeat-form `Sub`、`BinaryRepeatParams`。
- 验证过的平台与 CANN 版本：Ascend310P3，CANN 9.0.0；frontmatter 平台为 `310p`。
- 适用粒度：`operator_family`，适用于具有 16 个不同 lane 值的广播/减法操作数。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：行常量操作数不能用来复现本问题；其他 repeat 布局和其他平台未验证。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，向量（AIV）kernel。
- API 路径：`Duplicate(dst, scalar, mask, repeatTimes, {dstBlkStride, srcBlkStride, dstRepStride, srcRepStride})` 掩码+repeat 形式，fp16。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（Duplicate 掩码/repeat 语义是 arch 级）。
- 路线优先级：`recommended_fastpath`（每列一 repeat 的形式已验证正确且无标量操作）。
- 明确不适用 / 未验证场景：掩码位到 lane 的精确映射未验证（见根因）；int32/fp32 dtype 的掩码宽度未验证；arch35/arch22 未验证。

## 根因

`UnaryRepeatParams` 的相关四参数顺序为 `dstBlkStride, srcBlkStride, dstRepStride, srcRepStride`。

fp16→fp32 时，每 repeat 的源是 64 个 half，即 `64×2B/32B=4` 个 32B 块；目的端是 64 个 float，即 `64×4B/32B=8` 个块。因此参数必须是 `UnaryRepeatParams{1,1,8,4}`。写成 `{1,1,4,8}` 会让目的端下一轮落在错误偏移，覆写前一轮有效数据。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

`BinaryRepeatParams` 的六参数顺序为 `dstBlkStride, src0BlkStride, src1BlkStride, dstRepStride, src0RepStride, src1RepStride`。

`src1BlkStride=0` 使一个 repeat 内的第二个源 block 重用第一个 block 地址，行常量操作数因此看似正常，而 16 个不同 lane 值会让后 8 个 lane 读到错误数据；已复制到各行的向量应使用 `src1BlkStride=1`。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

未追到机制层：按 dav-m200 fp16 `Duplicate` 的实测，掩码 `{0,16,32,48}` + `{1,1,8,8}` 的写法没有把 1.0 放到"每 64 个 half 的第 0/16/32/48 个"，而是落到了第 0 列的 lane 1–3；可确认的是"mask 只选 lane 0、每个 repeat 前进 1 块（16 half）"的形式在 8 个几何上逐位正确。掩码寄存器位序与 repeat 内 lane 顺序的对应需查 `vdup` 在 dav-m200 的实现后再定。

## 判别方法

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

1. 现象：常数/广播块的"应有值"出现在相邻 lane 而不是目标 lane，且错值都是同一个常数（如 1.0），其它路径（A 行）正确；
2. 代码里 `Duplicate` 使用 `mask` 位集合 + `dstRepStride` > 1 块来"一个 repeat 写多列"；
3. 把该调用改成"每列一个 repeat、`mask = 1ULL << 0`、`{1,1,1,1}`"重跑校验器：错值消失即命中。

## 解决配方

修前 `RunTask`（从完整 Write 与无缺口 edit 链恢复）：

```cpp
__aicore__ inline void RunTask(int32_t t)
    {
        const int32_t lt = t % lTiles_;
        const int32_t ct = (t / lTiles_) % coTiles_;
        const int32_t np = t / (lTiles_ * coTiles_);
        const int32_t co0 = ct * V_COTILE;
        const int32_t coRows = (co_ - co0) < V_COTILE ? (co_ - co0) : V_COTILE;
        const int32_t l0 = lt * lTile_;
        const int32_t lValid = (wo_ - l0) < lTile_ ? (wo_ - l0) : lTile_;

        LocalTensor<half> xT = ubBuf_.Get<half>();                                  // [ci_][winPad_]
        LocalTensor<half> wT = ubBuf_.Get<half>()[ci_ * winPad_];                   // [16][K]
        LocalTensor<float> accT = ubBuf_.Get<float>()[(ci_ * winPad_ + V_COTILE * ci_ * kw_) / 2];  // fp32 view
        LocalTensor<half> outT = ubBuf_.Get<half>()[(ci_ * winPad_ + V_COTILE * ci_ * kw_) +
                                                     (V_COTILE * lTileP_) * 2];      // 2 x lTileP slots
        LocalTensor<float> biasT = ubBuf_.Get<float>()[(ci_ * winPad_ + V_COTILE * ci_ * kw_) / 2 +
                                                       V_COTILE * lTileP_];           // after acc

        // ---- bulk loads: x plane rows [l0 .. l0+lValid+kw) windowed ----
        // per-row copy count = min(winPad_, ceil16(l0 + lValid + kw - ... )) —
        // stage the input window [l0, l0 + lTileP_ + kw) clamped to [0, win),
        // zero-fill the tail so out-of-window taps read zeros.
        const int32_t need = l0 + lTileP_ + kw_ - 1 < win_ ? (l0 + lTileP_ + kw_ - 1) : win_;
        const int32_t copyLen = (need - l0) < 0 ? 0 : (need - l0);
        const int32_t copy16 = (copyLen + 15) / 16 * 16;
        for (int32_t c = 0; c < ci_; ++c) {
            const int64_t src = (static_cast<int64_t>(np) * ci_ + c) * win_ + l0;
            if (copy16 > 0) {
                DataCopy(xT[c * winPad_], xGm_[src], static_cast<int32_t>(copy16));
            }
            if (copy16 < winPad_) {
                Duplicate(xT[c * winPad_ + (copy16 > 0 ? copy16 : 0)], static_cast<half>(0),
                          static_cast<int32_t>(winPad_ - (copy16 > 0 ? copy16 : 0)));
            }
        }
        // ---- weights tile (fp16, zero-padded co rows) ----
        {
            const int64_t wsrc = static_cast<int64_t>(co0) * ci_ * kw_;
            const int32_t wLen = coRows * ci_ * kw_;
            const int32_t w16 = (wLen + 15) / 16 * 16;
            if (w16 > 0) {
                DataCopy(wT, wGm_[wsrc], static_cast<int32_t>(w16));
            }
            const int32_t wPadLen = V_COTILE * ci_ * kw_ - (w16 > 0 ? w16 : 0);
            if (wPadLen > 0) {
                Duplicate(wT[(w16 > 0 ? w16 : 0)], static_cast<half>(0), wPadLen);
            }
        }
        SetFlag<HardEvent::MTE2_V>(evMte2V_);
        WaitFlag<HardEvent::MTE2_V>(evMte2V_);

        // ---- accumulate: acc[r][:] += w[co0+r][ci][tw] * x[ci][l0+tw+l] ----
        const int32_t K = ci_ * kw_;
        const int32_t axpyLen = lTileP_;   // covers lValid + zero-padded tail
        // count-form vector ops on this build mis-mask lengths > 64 (probed
        // for Axpy/MulAddDst; Duplicate/Adds treated as the same family):
        // chunk every call to <=64 elements.
        for (int32_t r = 0; r < V_COTILE; ++r) {
            for (int32_t off = 0; off < axpyLen; off += 64) {
                const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                Duplicate(accT[r * lTileP_ + off], 0.0f, len);
            }
        }
        PipeBarrier<PIPE_V>();
        // vLLM-production FMA core (same-dtype fp32 path; the mixed-dtype
        // Axpy<float, half> mis-masks on this build — both count- and repeat
        // forms computed only count/2 floats, device-probed 2026-10-15):
        //   per ci: Cast the whole staged row to fp32 ONCE (CAST_NONE)
        //   per (ci, tw): per co-row Duplicate the scalar into wvec then
        //   MulAddDst(accF, xF + tw, wvec) — the exact vLLM op sequence.
        LocalTensor<float> xF = biasT[32];   // fp32 scratch row (winPad wide)
        LocalTensor<float> wvec = biasT[32 + V_WIN_MAX];   // broadcast vector
        for (int32_t c = 0; c < ci_; ++c) {
            Cast(xF, xT[c * winPad_], RoundMode::CAST_NONE, 64,
                 static_cast<uint8_t>((winPad_ + 63) / 64), UnaryRepeatParams{1, 1, 4, 8});
            PipeBarrier<PIPE_V>();
            for (int32_t tw = 0; tw < kw_; ++tw) {
                for (int32_t r = 0; r < V_COTILE; ++r) {
                    const half wsc = wT.GetValue(r * K + c * kw_ + tw);
                    for (int32_t off = 0; off < axpyLen; off += 64) {
                        const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                        Duplicate(wvec[off], static_cast<float>(wsc), len);
                    }
                    // MulAddDst mis-masks lengths > 64 in BOTH the count
                    // form (sweep-probed: lTileP<=64 ALL PASS, >=80 ALL FAIL)
                    // and the guessed repeat form (repeat attempt scored
                    // WORSE). Chunked count-form: <=64 elements per call —
                    // the empirically-green envelope.
                    for (int32_t off = 0; off < axpyLen; off += 64) {
                        const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                        MulAddDst(accT[r * lTileP_ + off], xF[tw + off], wvec[off], len);
                    }
                }
            }
            PipeBarrier<PIPE_V>();
        }
        PipeBarrier<PIPE_V>();

        // ---- epilogue: bias (fp32 Adds) + CAST_NONE + row stores ----
        if (hasBias_) {
            DataCopy(biasT, bGm_[co0], coRows);
            SetFlag<HardEvent::MTE2_V>(evMte2V_);
            WaitFlag<HardEvent::MTE2_V>(evMte2V_);
            for (int32_t r = 0; r < coRows; ++r) {
                const float bv = biasT.GetValue(r);
                for (int32_t off = 0; off < axpyLen; off += 64) {
                    const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                    Adds(accT[r * lTileP_ + off], accT[r * lTileP_ + off], bv, len);
                }
            }
            PipeBarrier<PIPE_V>();
        }
        const int32_t full16 = lValid / 16 * 16;
        const int32_t tail = lValid - full16;
        for (int32_t r = 0; r < coRows; ++r) {
            Cast(outT, accT[r * lTileP_], RoundMode::CAST_NONE, static_cast<uint64_t>(axpyLen),
                 static_cast<uint8_t>((axpyLen + 63) / 64), UnaryRepeatParams{1, 1, 4, 8});
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(evVMte3_);
            WaitFlag<HardEvent::V_MTE3>(evVMte3_);
            const int64_t dst = (static_cast<int64_t>(np) * co_ + co0 + r) * wo_ + l0;
            if (full16 > 0) {
                DataCopy(yGm_[dst], outT, static_cast<int32_t>(full16));
            }
            // stash the FULL 32-wide outT row for the fixup launch (the
            // fixup rebuilds each 16-half tail block from THIS row's tail +
            // the NEXT row's stashed head — pure store, no GM RMW: the RMW
            // form corrupted next-row heads on this build)
            DataCopy(scGm_[(static_cast<int64_t>(np) * co_ + co0 + r) * 32], outT, 32);
            // DEBUG: dump full outT row (32) to scratch row (32-wide debug view)
            DataCopy(scGm_[(static_cast<int64_t>(np) * co_ + co0 + r) * 32], outT, 32);
            SetFlag<HardEvent::MTE3_V>(evMte3V_);
            WaitFlag<HardEvent::MTE3_V>(evMte3V_);
            SetFlag<HardEvent::V_MTE2>(evVMte2_);
            WaitFlag<HardEvent::V_MTE2>(evVMte2_);
        }
    }
```

修后 `RunTask`（同一事件链逐字恢复）：

```cpp
__aicore__ inline void RunTask(int32_t t)
    {
        const int32_t lt = t % lTiles_;
        const int32_t ct = (t / lTiles_) % coTiles_;
        const int32_t np = t / (lTiles_ * coTiles_);
        const int32_t co0 = ct * V_COTILE;
        const int32_t coRows = (co_ - co0) < V_COTILE ? (co_ - co0) : V_COTILE;
        const int32_t l0 = lt * lTile_;
        const int32_t lValid = (wo_ - l0) < lTile_ ? (wo_ - l0) : lTile_;

        LocalTensor<half> xT = ubBuf_.Get<half>();                                  // [ci_][winPad_]
        LocalTensor<half> wT = ubBuf_.Get<half>()[ci_ * winPad_];                   // [16][K]
        LocalTensor<float> accT = ubBuf_.Get<float>()[(ci_ * winPad_ + V_COTILE * ci_ * kw_) / 2];  // fp32 view
        LocalTensor<half> outT = ubBuf_.Get<half>()[(ci_ * winPad_ + V_COTILE * ci_ * kw_) +
                                                     (V_COTILE * lTileP_) * 2];      // 2 x lTileP slots
        LocalTensor<float> biasT = ubBuf_.Get<float>()[(ci_ * winPad_ + V_COTILE * ci_ * kw_) / 2 +
                                                       V_COTILE * lTileP_];           // after acc

        // ---- bulk loads: x plane rows [l0 .. l0+lValid+kw) windowed ----
        // per-row copy count = min(winPad_, ceil16(l0 + lValid + kw - ... )) —
        // stage the input window [l0, l0 + lTileP_ + kw) clamped to [0, win),
        // zero-fill the tail so out-of-window taps read zeros.
        const int32_t need = l0 + lTileP_ + kw_ - 1 < win_ ? (l0 + lTileP_ + kw_ - 1) : win_;
        const int32_t copyLen = (need - l0) < 0 ? 0 : (need - l0);
        const int32_t copy16 = (copyLen + 15) / 16 * 16;
        for (int32_t c = 0; c < ci_; ++c) {
            const int64_t src = (static_cast<int64_t>(np) * ci_ + c) * win_ + l0;
            if (copy16 > 0) {
                DataCopy(xT[c * winPad_], xGm_[src], static_cast<int32_t>(copy16));
            }
            if (copy16 < winPad_) {
                Duplicate(xT[c * winPad_ + (copy16 > 0 ? copy16 : 0)], static_cast<half>(0),
                          static_cast<int32_t>(winPad_ - (copy16 > 0 ? copy16 : 0)));
            }
        }
        // ---- weights tile (fp16, zero-padded co rows) ----
        {
            const int64_t wsrc = static_cast<int64_t>(co0) * ci_ * kw_;
            const int32_t wLen = coRows * ci_ * kw_;
            const int32_t w16 = (wLen + 15) / 16 * 16;
            if (w16 > 0) {
                DataCopy(wT, wGm_[wsrc], static_cast<int32_t>(w16));
            }
            const int32_t wPadLen = V_COTILE * ci_ * kw_ - (w16 > 0 ? w16 : 0);
            if (wPadLen > 0) {
                Duplicate(wT[(w16 > 0 ? w16 : 0)], static_cast<half>(0), wPadLen);
            }
        }
        SetFlag<HardEvent::MTE2_V>(evMte2V_);
        WaitFlag<HardEvent::MTE2_V>(evMte2V_);

        // ---- accumulate: acc[r][:] += w[co0+r][ci][tw] * x[ci][l0+tw+l] ----
        const int32_t K = ci_ * kw_;
        const int32_t axpyLen = lTileP_;   // covers lValid + zero-padded tail
        // count-form vector ops on this build mis-mask lengths > 64 (probed
        // for Axpy/MulAddDst; Duplicate/Adds treated as the same family):
        // chunk every call to <=64 elements.
        for (int32_t r = 0; r < V_COTILE; ++r) {
            for (int32_t off = 0; off < axpyLen; off += 64) {
                const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                Duplicate(accT[r * lTileP_ + off], 0.0f, len);
            }
        }
        PipeBarrier<PIPE_V>();
        // vLLM-production FMA core (same-dtype fp32 path; the mixed-dtype
        // Axpy<float, half> mis-masks on this build — both count- and repeat
        // forms computed only count/2 floats, device-probed 2026-10-15):
        //   per ci: Cast the whole staged row to fp32 ONCE (CAST_NONE)
        //   per (ci, tw): per co-row Duplicate the scalar into wvec then
        //   MulAddDst(accF, xF + tw, wvec) — the exact vLLM op sequence.
        LocalTensor<float> xF = biasT[32];   // fp32 scratch row (winPad wide)
        LocalTensor<float> wvec = biasT[32 + V_WIN_MAX];   // broadcast vector
        for (int32_t c = 0; c < ci_; ++c) {
            // mixed-dtype repeat params (half src -> fp32 dst): dst advances
            // 64 floats = 8x32B blocks per repeat (dstRepStride=8), src 64
            // halves = 4 blocks (srcRepStride=4). The swapped {1,1,4,8} form
            // made repeat 1 land at xF[32..96), clobbering xF[32..64) with
            // row-advanced data — root cause of the w>=32 corruption
            // (per-w match probed [2,32) X / [32,..) all-wrong).
            Cast(xF, xT[c * winPad_], RoundMode::CAST_NONE, 64,
                 static_cast<uint8_t>((winPad_ + 63) / 64), UnaryRepeatParams{1, 1, 8, 4});
            PipeBarrier<PIPE_V>();
            for (int32_t tw = 0; tw < kw_; ++tw) {
                for (int32_t r = 0; r < V_COTILE; ++r) {
                    const half wsc = wT.GetValue(r * K + c * kw_ + tw);
                    for (int32_t off = 0; off < axpyLen; off += 64) {
                        const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                        Duplicate(wvec[off], static_cast<float>(wsc), len);
                    }
                    // MulAddDst mis-masks lengths > 64 in BOTH the count
                    // form (sweep-probed: lTileP<=64 ALL PASS, >=80 ALL FAIL)
                    // and the guessed repeat form (repeat attempt scored
                    // WORSE). Chunked count-form: <=64 elements per call —
                    // the empirically-green envelope.
                    for (int32_t off = 0; off < axpyLen; off += 64) {
                        const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                        MulAddDst(accT[r * lTileP_ + off], xF[tw + off], wvec[off], len);
                    }
                }
            }
            PipeBarrier<PIPE_V>();
        }
        PipeBarrier<PIPE_V>();

        // ---- epilogue: bias (fp32 Adds) + CAST_NONE + row stores ----
        if (hasBias_) {
            DataCopy(biasT, bGm_[co0], coRows);
            SetFlag<HardEvent::MTE2_V>(evMte2V_);
            WaitFlag<HardEvent::MTE2_V>(evMte2V_);
            for (int32_t r = 0; r < coRows; ++r) {
                const float bv = biasT.GetValue(r);
                for (int32_t off = 0; off < axpyLen; off += 64) {
                    const int32_t len = (axpyLen - off) < 64 ? (axpyLen - off) : 64;
                    Adds(accT[r * lTileP_ + off], accT[r * lTileP_ + off], bv, len);
                }
            }
            PipeBarrier<PIPE_V>();
        }
        const int32_t full16 = lValid / 16 * 16;
        const int32_t tail = lValid - full16;
        for (int32_t r = 0; r < coRows; ++r) {
            Cast(outT, accT[r * lTileP_], RoundMode::CAST_NONE, static_cast<uint64_t>(axpyLen),
                 static_cast<uint8_t>((axpyLen + 63) / 64), UnaryRepeatParams{1, 1, 4, 8});
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(evVMte3_);
            WaitFlag<HardEvent::V_MTE3>(evVMte3_);
            const int64_t dst = (static_cast<int64_t>(np) * co_ + co0 + r) * wo_ + l0;
            if (full16 > 0) {
                DataCopy(yGm_[dst], outT, static_cast<int32_t>(full16));
            }
            // stash the FULL 32-wide outT row for the fixup launch (the
            // fixup rebuilds each 16-half tail block from THIS row's tail +
            // the NEXT row's stashed head — pure store, no GM RMW: the RMW
            // form corrupted next-row heads on this build)
            DataCopy(scGm_[(static_cast<int64_t>(np) * co_ + co0 + r) * 32], outT, 32);
            // DEBUG: dump full outT row (32) to scratch row (32-wide debug view)
            DataCopy(scGm_[(static_cast<int64_t>(np) * co_ + co0 + r) * 32], outT, 32);
            SetFlag<HardEvent::MTE3_V>(evMte3V_);
            WaitFlag<HardEvent::MTE3_V>(evMte3V_);
            SetFlag<HardEvent::V_MTE2>(evVMte2_);
            WaitFlag<HardEvent::V_MTE2>(evVMte2_);
        }
    }
```

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

修前 LSE 单元的完整机制代码为：

```cpp
            Gather(laneBlkT, lsePack, offLaneAll[nf * 16], 0, 16);
            PipeBarrier<PIPE_V>();
            for (int64_t w = 1; w < SB_KTILE; w <<= 1) {
                Adds(laneBlkT[w * 16], laneBlkT, 0.f, static_cast<int32_t>(w * 16));
            }
            PipeBarrier<PIPE_V>();
            Sub(ptNz[nf * SB_KTILE * 16], ptNz[nf * SB_KTILE * 16], laneBlkT, static_cast<uint64_t>(16),
                static_cast<uint8_t>(SB_KTILE), BinaryRepeatParams{1, 1, 0, 2, 2, 2});
```

修后为：

```cpp
            Gather(laneBlkT, lsePack, offLaneAll[nf * 16], 0, 16);
            PipeBarrier<PIPE_V>();
            for (int64_t w = 1; w < SB_KTILE; w <<= 1) {
                Adds(laneBlkT[w * 16], laneBlkT, 0.f, static_cast<int32_t>(w * 16));
            }
            PipeBarrier<PIPE_V>();
            Sub(ptNz[nf * SB_KTILE * 16], ptNz[nf * SB_KTILE * 16], laneBlkT, static_cast<uint64_t>(16),
                static_cast<uint8_t>(SB_KTILE), BinaryRepeatParams{1, 1, 1, 2, 2, 2});
```

DTerm 单元必须同步采用相同修复：

```cpp
            Gather(laneBlkT, dtermPack, offLaneAll[nf * 16], 0, 16);
            PipeBarrier<PIPE_V>();
            for (int64_t w = 1; w < SB_KTILE; w <<= 1) {
                Adds(laneBlkT[w * 16], laneBlkT, 0.f, static_cast<int32_t>(w * 16));
            }
            PipeBarrier<PIPE_V>();
            Sub(ptNz[nf * SB_KTILE * 16], ptNz[nf * SB_KTILE * 16], laneBlkT, static_cast<uint64_t>(16),
                static_cast<uint8_t>(SB_KTILE), BinaryRepeatParams{1, 1, 1, 2, 2, 2});
```

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

修前（见现象中的 `Duplicate(cst_, 1.0, m, cntA/64, {1,1,8,8})`）。

修后（verbatim；repeat 上限 255 所以按 255 列分段）：

```cpp
            // masked repeat form: each repeat writes lane 0 only; repeats advance by 1 block (16 halfs) -> one column per repeat
            const int32_t cols = cnt / 16;
            for (int32_t c0 = 0; c0 < cols; c0 += 255) {
                const int32_t rep = MinI(255, cols - c0);
                Duplicate(cst_[c0 * 16], static_cast<half>(1.0), static_cast<uint64_t>(1), static_cast<uint8_t>(rep), 1, 1);
            }
            PipeBarrier<PIPE_V>();
```

（前一版 `Duplicate(cst_, 1.0, 1, 1, 1, 1)` + 逐列标量 `cst_[col*16] = 1.0` 因列数可达上千、标量操作过多被放弃，保留在中间提交里。）

## 设计决策

保留 CAST_NONE 的精确舍入路径，只修正 repeat 两侧物理步长；不改成 Reciprocal/近似计算，也不放宽容差。路线为 `recommended_fastpath`。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

保留已经验证的 `Gather + 倍增 Adds` 行复制结构，只修正 `Sub` 对源行的寻址，不另加临时转置或 GM 往返。两处 `Sub` 必须一起修改；只修 LSE 会让 DTerm 继续破坏 dS。该修复属于推荐的基础 API 使用方式，不是性能调优项。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

- 为何不逐列标量赋值：常数块长度 `Np·16` 可到 1280 half，列数 80+，标量循环在慢标量核上代价高（同类开销见 [类成员数组与运行时除法拖慢 Init](../performance/m200_stage_mask_timing_fixed_cost_budget_small_kernels.md)）。
- 为何不用 `Brcb`：本 SDK 的 B16 `Brcb` 是软件例程（每 repeat `vadds` 到临时区 + `v4dtrans`），且语义是"一行广播到多行"，不是"每列首 lane 置 1"。
- 当前方案属 `recommended_fastpath`。

## 系统信息

CANN 9.0.0 / Ascend310P3；文件 `op_kernel/arch20/conv3d_v2_310p_vec.h`，机制位于输入行 `Cast(xF,xT,...)`。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

- SoC / 架构：Ascend310P3 / dav-m200。
- 文件：`tx_kernel/op_kernel/arch20/sdpa_bwd_310p.h`。
- 函数：`KernelSdpaDkdv::ProcessRowTile`。
- 机制位置：LSE 的 `P^T` 减法与 DTerm 的 `dP^T-D` 减法两处。

## 完整代码

修前、修后 `RunTask` 完整机制单元已内联于“解决配方”；本次修订未从 assistant 自述补造修前工具输出。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

修前、修后最小完整机制单元已内联于“解决配方”，无外部附件。

## 预防

- 用 `目的元素字节数×count/32` 和 `源元素字节数×count/32` 分别算步长。
- 混合 dtype 至少覆盖跨 repeat 的行，而不是只测一个 repeat。
- 将 Cast 后整行 dump 与源行对拍，再进入 FMA 调试。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

- 区分“每行 16 个值相同”和“16 个 lane 值不同”两种广播操作数；前者不能证明后者安全。
- 检查 repeat-form 参数的源 block 步长与真实源布局，不要从行常量用例直接复制参数。
- 用 lane 边界 dump 验证第 0、7、8、15 列，可快速识别后半 block 地址复用。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

- 用掩码 + repeat 跨多列写常数时，先用 K1 校验器/CPU 模型逐 lane 对拍一次，再进入 GEMM 联调；不要只看 e2e 的 bias 是否"差不多对"。
- `Duplicate` 的 repeat 数上限 255，列数超过 255 要分段。

## 验证信号

- 修前 L-sweep 中 `L=32` 为 `1.0000 PASS`，而 `L=80/96/128/256` 分别为 `0.3838/0.3218/0.2406/0.1201 FAIL`；这是实际修前工具输出，不是 agent 根因自述（来源平台：310p；证据等级：tool_observed）。
- 修前逐位置 dump 中 `w=2` 为 `16/16` 匹配，`w=30/60/62/63/64/77` 均为 `0/16`，客观覆盖跨 repeat 后段失败签名（来源平台：310p；证据等级：tool_observed）。
- 仅修正输入行 Cast 的 `{1,1,4,8}→{1,1,8,4}` 并重建后，`L=32/80/96/128/256` 全部通过，其中 `L=96` 为 `0.9987 PASS`，其余为 `1.0000 PASS`（来源平台：310p；证据等级：tool_observed）。
- 后续同 kernel 的 32 项随机精度电池为 `32/32_PASS`，`det=True`、`nonfinite=clean`；这是多修复后的集成信号，不全归因于本 Cast 单项（来源平台：310p；证据等级：tool_observed）。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

- 修前 `P^T` dump 出现 1153 个坏元素，错误从 query-column 8 开始，符合后半 lane 地址复用签名（来源平台：310p；证据等级：tool_observed）。
- 两处 stride 修改并重建后，非 causal 代表集三输出相对误差恢复到约 `1.87e-7～1.87e-3`，所有记录 `det=True`（来源平台：310p；证据等级：tool_observed）。
- 同一修后输出中 causal 的 dK/dV 仍有约 `0.38～0.83` 的残差，确认该修复只关闭非 causal 的逐 lane 根因（来源平台：310p；证据等级：tool_observed）。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

来源：同一次 conv1d（Ascend310P3）Stage 6 会话中 K1 校验器发现的常数块错值与修复复测。

- 修前：`k1v_check.py` c8 `Bp WRONG nnz=960/3072`，首个错值 `(2, 0, 1): got=1.0 exp=0.0`，随后 `(2,0,2)`、`(2,0,3)` 同样 got=1.0；同次 `A ok`（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 修后（dev DSO 1513524b…）：校验器 c8 不再出现 `(2,0,·)` 常数块错值，剩余 `nnz=1024/3072` 全部位于 col 16（`(0,0,16,·)`，另一根因：快路径漏最后一个 l-block）；后续 K1 校验 c3/c4/c8/c6 `Bp[const] ok`（来源平台：Ascend310P3；证据等级：tool_observed）
- 修后整体：冒烟 10/10 两 bias 契约 `off=1.0000`，精度两套判定 32/32 + 3 次逐位一致（来源平台：Ascend310P3；证据等级：tool_observed）

## 失效边界

本组 8/4 只适用于 64 元素 fp16→fp32 repeat；fp32→fp16 方向相反。未决项：无。其他平台未验证，推断可迁移。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

- 本卡不证明所有 `src1BlkStride=0` 用法都错误；行常量操作数可能掩盖地址复用。
- causal 残差由后续独立 mask 问题处理，不在本卡配方范围内。
- 其他分形形状和平台未验证，推断可迁移时必须重做 lane 边界探针。
- 未决项：为该行为保留一个不依赖生产 kernel 的最小 repeat-form API 测试。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

- 掩码位→lane 的映射机制未验证，"每列一 repeat"是经实测选择的稳妥形式，不代表原掩码形式在所有 dtype/平台上都错。
- 推断可迁移：同代际其它 310P 产品；arch35/arch22 未验证，推断可迁移（需重新对拍掩码语义）。
- 未决项：
  1. **优先项**：复现并追根因到机制层——用最小 kernel 对 fp16 `Duplicate` 做 mask 位扫描（单 bit 置 1，看落到哪个 lane），给出 dav-m200 的掩码位序与 repeat 内 lane 顺序；当前只有行为级观测。
  2. 验证 int32/fp32 下同样的掩码形式。

## 坏实践

把 src/dst 步长都按目的 dtype 算，或复制 fp32→fp16 的参数到反向 Cast。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

用全相同值的广播表测试 repeat-form 参数，会让错误的零步长看起来正常；把后半 lane 错误直接归因于 Gather，也会忽略真正发生在 `Sub` 消费侧的地址复用。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

- 先在校验器的 A 模型里用错切片宽度（`a_exp[nn, :co, :ci]` 而非 `[:co, :K]`），把 kw>1 的 A 路径误报为错，差点掩盖真正的常数块问题。

## 误诊

曾先怀疑 mixed-dtype Axpy 的掩码和 MulAddDst 实现；分段 Cast 对拍把根因收敛到输入行转换的 repeat 步长。

### 补充案例：dav-m200 逐 lane Sub 的 src1BlkStride 推进

最初怀疑 Gather 或倍增 Adds 没有正确复制后 8 个 lane，但修前表构造与最终正确版本相同，真正变化只有两处 `Sub` 的 `src1BlkStride`。

### 补充案例：Duplicate 掩码位选 1.0 落错 lane，改每列一 repeat

- 一度以为 c8 的错值来自 bias 列的 `Cast` repeat stride 或哨兵列非零（这两个是 c5/c4 的根因，另有两处修复）；c8 是 kw=1 直拷路径，不经过那两处。
