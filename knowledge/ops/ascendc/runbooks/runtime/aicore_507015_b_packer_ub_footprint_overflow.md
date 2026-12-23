---
type: "Runbook"
title: "aicore 507015 — B 打包器 UB 足迹 324672B 超限"
description: "3D 大 N 形状的 fp32 打包器单件 UB 缓冲总足迹超过 253,952B 上限触发确定性 aicore 507015；按 NB tile 宽度分块并重算 ntFit 修复。"
tags: [task.debugging, topic.memory, topic.compilation]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T04:06:26Z'
platforms: ["310b"]
---

# aicore 507015 — B 打包器 UB 足迹 324672B 超限

## 现象

在 Ascend310B1（dav-m300，1 个 AI 核）上把 2_GroupedMatmul（`2_GroupedMatmul/kernel/gmm_kernel_v4.h`、`torch_binding.cpp`，3 平面 fp16 高低位打包 + 硬件 Nd2Nz 的 cube kernel，打包器 `SplitPackBEx`）放宽到 `N % 16 != 0` 的 3D 大 N 形状后，某一条三维用例（N=20264，NT=159，尾 tile `na=40`）在 `dev_check one <case>` 上确定性报：

```
EZ9999[PID: ...]: The error from device(chipId:0, dieId:0), ... dump info: pc start: 0xe800000413f0, current: 0xe80000043ee4, ... mte error info: 0xc70003f89b, ...
       The extend info: errcode:(0, 0, 0x20000000000) errorStr: The access address of the UB is out of range. fixp_error0 info: 0x3f89b, fixp_error1 info: 0xc7, ... subErrType:4.
       [DFX_INFO]Aicore kernel execute failed, ... fault kernel_name=gmm_v4_f32_6, ...
RuntimeError: ACL stream synchronize failed, error code:507015
```

同一路线、同属 `N % 16 != 0` 但更小的 N=11624（NT=91）能通过并拿到收益；只有 N=20264 崩溃，且与 N 尾部 tile 的具体列数无关。另一条线索误导了前一轮判断：在一次只重排了翻译单元代码布局的构建里，同一用例也崩了，于是被记成“布局敏感的崩溃”。

## 适用场景

- 工程形态：torch-extension raw-launch 自定义算子（kernel 直调），bisheng `--cce-aicore-arch=dav-m300`，单核 `blockDim=1`，1 个 launch 内完成拆分+打包+cube。
- API 路径：`TPipe` / `TBuf<TPosition::VECCALC>` + `pipe.InitBuffer(ub*, bytes)` 的 UB 静态分配；`DataCopyPad` GM↔UB；`Nd2Nz` GM→L1。
- 验证过的平台与 CANN 版本：Ascend310B1（dav-m300）+ CANN 8.5.1（UB 上限 253,952 B）。
- 适用粒度：`operator_family`（所有把 fp32→fp16 hi/lo 平面在单个 TPipe 里一次分配多个 UB 缓冲的打包 kernel）。
- 路线优先级：`recommended_fastpath`（修复后的宽度分块打包路径；`nc == 1` 时与旧全宽路径逐字节等价）。
- 不适用/未验证场景：UB 容量不是 253,952 B 的其它芯片（阈值需按物理 UB 重算）；`K % 16 != 0` 的形状仍被 A 打包器条件挡住，未验证；每块尾列右补零超过 32 B（`(wp - wv) * sizeof(float) > 32`，如实测未覆盖的 N=1044、`N%16=4`，尾块 `wp-wv=12` 个 float=48 B）不适用，须回退 plain 路线或改用 UB 侧补零（`DataCopyPad` 只读 `wv` 列后在 UB 内清零到 `wp`）；未在超过 1 个 AI 核或分离核配置上验证。

## 根因

`SplitPackBEx`（B 平面 `fp32 [G, K, N] → hi/lo fp16 [G][nkc][NT][KC][NB]` 打包器）按**整个 N 宽度**一次性申请 UB 缓冲区，单件（piece）足迹由 6 个 TBuf 组成：

- `ubX_`、`ubT_`：fp32，各 `R * Np * 4` 字节；
- `ubHc_`、`ubLc_`：fp16，各 `R * Np * 2` 字节；
- `ubHp_`、`ubLp_`：fp16，各 `R * NBP * 2` 字节。

其中 `Np = Ceil16(N)`、`NT = Ceil(Np / NB)`、`NBP = NT * NB`、`R = max(1, 8192 / NBP)`。总足迹为
`R * (4·Np + 4·Np + 2·Np + 2·Np + 2·NBP + 2·NBP) = R * (12·Np + 4·NBP)` 字节。

N=20264 时：`Np = 20272`、`NT = 159`、`NBP = 20352`、`8192 / 20352 = 0 → R = 1`，于是
`12 × 20272 + 4 × 20352 = 243,264 + 81,408 = 324,672 B`，超过 UB 253,952 B（0x3E000）共 70,720 B。
TPipe 的缓冲越过了物理 UB 的末端；发生错误时 MTE 访问地址 `0x3f89b` = 260,251 B，恰好落在越界的 `ubHp_` 区间 `243,264..283,968 B` 内（`ubHp_` 起点 243,264 B，偏移 260,251−243,264 = 16,987 B）。因此错误不是尾 tile 列布局问题，而是**单件 UB 足迹超过物理 UB**。

同一公式解释为何 N=11624 能跑：`Np = 11632`、`NT = 91`、`NBP = 11648`、`R = 1`，足迹 `12×11632 + 4×11648 = 186,176 B ≤ 253,952 B`。

## 判别方法

1. 按触发形状手算上面 6 个 TBuf 的字节和，与设备物理 UB（253,952 B）比较；只要 `R*(12·Np + 4·NBP) > 253,952` 即列入嫌疑。
2. 看 dump 的 `errorStr` / 地址：`The access address of the UB is out of range` 且 `fixp_error0 info` 数值 > `0x3E000`（253,952）时，按该数值定位落在哪个 UB 缓冲区间（本例 `0x3f89b` 在 `ubHp_` 区间内）。
3. 排除布局假说：在**同一份合并源码**上把宽度分块临时强制成 `nc = 1`（回到未分块全宽路径）重跑该用例，应当确定性崩溃且 dump 字段逐位相同（`mte error info: 0xc70003f89b`、`fixp_error0 info: 0x3f89b`、`retCode=0x26`）；换回 `nc ≥ 2` 后应当通过。这个判决实验在一次会话中跑过：强制 `nc=1` 时崩溃 dump 与另一构建记录的 dump 逐位一致，而三种不同代码布局（`nc=2` 生产路径）全部通过。

## 解决配方

把 `SplitPackBEx` 的宽度按整 NB tile 分块：由 `ntFit = 245,760 / (16 * NB)` 算出单件能放下的最大 NB-tile 数，再取 `nc = ceil(NT / ntFit)` 个宽度块，每块宽度 `CT = ceil(NT / nc)` 个 NB-tile（`CW = CT * NB`，是 NB 的整数倍、也是 16 的整数倍，保证所有行距/步长是 32 B 的整数倍）。`nc == 1` 时 `CT == NT`、`CW == NBP`、`R` 与原实现相同，因此对原本能跑的形状**逐字节等价**。N=20264 时 `ntFit = 120`、`nc = 2`、`CT = 80`、`CW = 10240`、`R = 1`，单件足迹 `12×10240 + 4×10240 = 163,840 B ≤ 253,952 B`。

## 完整代码

入口侧把 `gmm_v4_f32` 的打包条件撤掉 `N % 16 == 0`（保留 `K % 16 == 0`，A 打包器要求）：

```cpp
    // 6d: N % 16 == 0 kept FOR NOW. The packed plane is zero-padded to NB tiles and the strides were
    // made Np16-clean, but contract case 42 (N=20264, NT=159, tail na=40) still hits aicore exception
    // 507015 on this route (board 12-17 14:04); case 21 (N=11624) ran and measured 0.5054x. Next round:
    // fix the 42 crash, then re-relax (perf/s6d8.json has the measured case 21 number).
    if (K % 16 == 0 && N % 16 == 0 && tiles >= 4 && mTiles2) {
```

改为：

```cpp
    // 6e: N % 16 relaxed (case 21/42). The s6d8 crash on case 42 was NOT a tail-tile layout bug: the B
    // packer's one-piece UB footprint at Np = 20272 is 324 KB > 253,952 B UB (case 21 needs 186 KB, fits),
    // so the TPipe buffers ran past physical UB -> aicore 507015. SplitPackBEx now chunks the width into
    // whole-NB-tile pieces (nc == 1 is byte-identical to the old full-width path). Tail tiles in the cube
    // read whole NB-tile columns of the zero-padded plane and Fixpipe writes only the true na columns.
    if (K % 16 == 0 && tiles >= 4 && mTiles2) {
```

复用前提（第 84 行入口）：原实测入口只保留 `K % 16 == 0 && tiles >= 4 && mTiles2`，上游**没有** `N` 守卫。复用此配方时每块的 `rightPadding` 必须满足 `(wp - wv) * sizeof(float) <= 32`（即 `wp - wv <= 8` 个 float；`wp = Ceil16(wv)`，本实现 `NB=128`，非尾块 `wv` 是 16 的倍数，故只需检查末块，等价于 `N % 16 == 0 || N % 16 >= 8`）。已通过的 N=1048/11624/20264 尾块都只补 8 个 float（32 B）；N=1044（`N%16=4`）单块 `wv=1044`、`wp=1056`，要补 12 个 float（48 B）会触发 MTE illegal，不得进入本配方，应回退 plain 路线或改为 `DataCopyPad` 只读 `wv` 列后在 UB 内把 `wp - wv` 列清零。见 [dav-m300 DMA 参数边界卡](dav_m300_nd2nz_params_alignment_throughput.md)。

修复前（整宽、无分块）的 `SplitPackBEx`：

```cpp
// ---- B packer: v36 SplitPackB for word with KC / NB as parameters (b = G, uniform groups) -----------
__aicore__ inline void SplitPackBEx(GM_ADDR src, GM_ADDR hi, GM_ADDR lo, int32_t bN, int32_t K, int32_t N,
                                    int32_t KC, int32_t NB)
{
    const int32_t Kp = BMM::BMMCeil16(K), Np = BMM::BMMCeil16(N), nkc = (Kp + KC - 1) / KC;
    const int32_t NT = (Np + NB - 1) / NB, NBP = NT * NB;
    const int32_t R = 8192 / NBP > 0 ? 8192 / NBP : 1;
    const int64_t plane = static_cast<int64_t>(nkc) * NT * KC * NB;
    TPipe pipe;
    // 6d: the fp32 slab is read at Np16-padded width (GM->UB DataCopyPad rightPadding, zeros) so every
    // stride below stays an integer multiple of 32 B even when N % 16 != 0 (case 21/42 shapes; the old
    // N*2/32 / (NBP-N)*2/32 strides silently truncated and misaligned every packed row)
    TBuf<TPosition::VECCALC> ubX_, ubT_, ubHc_, ubLc_, ubHp_, ubLp_;
    pipe.InitBuffer(ubX_, R * Np * 4);
    pipe.InitBuffer(ubT_, R * Np * 4);
    pipe.InitBuffer(ubHc_, R * Np * 2);
    pipe.InitBuffer(ubLc_, R * Np * 2);
    pipe.InitBuffer(ubHp_, R * NBP * 2);
    pipe.InitBuffer(ubLp_, R * NBP * 2);
    GlobalTensor<float> xGm;
    GlobalTensor<half> hiGm, loGm;
    xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(src));
    hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
    loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
    LocalTensor<float> x = ubX_.Get<float>();
    LocalTensor<float> t = ubT_.Get<float>();
    LocalTensor<half> hc = ubHc_.Get<half>();
    LocalTensor<half> lc = ubLc_.Get<half>();
    LocalTensor<half> hp = ubHp_.Get<half>();
    LocalTensor<half> lp = ubLp_.Get<half>();
    LocalTensor<uint16_t> hpu = ubHp_.Get<uint16_t>();
    LocalTensor<uint16_t> lpu = ubLp_.Get<uint16_t>();
    for (int32_t bi = 0; bi < bN; ++bi) {
        const int64_t xb = static_cast<int64_t>(bi) * K * N;
        const int64_t hb = static_cast<int64_t>(bi) * plane;
        const int64_t lb = hb;
        for (int32_t kc = 0; kc < nkc; ++kc) {
            const int32_t k0 = kc * KC;
            const int32_t klen = BMM::BMMin(KC, Kp - k0);
            const int32_t kvalid = BMM::BMMin(klen, BMM::BMMMax0(K - k0));
            for (int32_t r0 = 0; r0 < klen; r0 += R) {
                const int32_t pcRows = BMM::BMMin(R, klen - r0);
                const int32_t rv = BMM::BMMin(pcRows, BMM::BMMMax0(kvalid - r0));
                Duplicate(hpu, static_cast<uint16_t>(0), R * NBP);
                Duplicate(lpu, static_cast<uint16_t>(0), R * NBP);
                PipeBarrier<PIPE_ALL>();
                if (rv > 0) {
                    DataCopyPad(x, xGm[xb + (static_cast<int64_t>(k0) + r0) * N],
                                DataCopyExtParams{static_cast<uint16_t>(rv), static_cast<uint32_t>(N * 4), 0, 0, 0},
                                DataCopyPadExtParams<float>{true, 0, static_cast<uint8_t>(Np - N), 0.0f});
                    PipeBarrier<PIPE_ALL>();
                    BMM::SplitPiece(x, t, hc, lc, rv * Np);
                    DataCopy(hp, hc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(Np * 2 / 32), 0,
                                                    static_cast<uint16_t>((NBP - Np) * 2 / 32)});
                    DataCopy(lp, lc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(Np * 2 / 32), 0,
                                                    static_cast<uint16_t>((NBP - Np) * 2 / 32)});
                    PipeBarrier<PIPE_ALL>();
                }
                for (int32_t tg = 0; tg < NT; ++tg) {
                    const int64_t dst = (static_cast<int64_t>(kc) * NT + tg) * KC * NB +
                                        static_cast<int64_t>(r0) * NB;
                    DataCopyPad(hiGm[hb + dst], hp[tg * NB],
                                DataCopyExtParams{static_cast<uint16_t>(pcRows), static_cast<uint32_t>(NB * 2),
                                                  static_cast<uint32_t>((NBP - NB) * 2 / 32), 0, 0});
                    DataCopyPad(loGm[lb + dst], lp[tg * NB],
                                DataCopyExtParams{static_cast<uint16_t>(pcRows), static_cast<uint32_t>(NB * 2),
                                                  static_cast<uint32_t>((NBP - NB) * 2 / 32), 0, 0});
                }
                PipeBarrier<PIPE_ALL>();
            }
        }
    }
}
```

修复后（宽度分块）的 `SplitPackBEx`：

```cpp
// ---- B packer: v36 SplitPackB for word with KC / NB as parameters (b = G, uniform groups) -----------
// 6e: the width is processed in whole-NB-tile chunks. The one-piece UB footprint is R * 16 * CW bytes
// (x/t fp32 + hc/lc/hp/lp fp16, CW = chunk width in halves). At case 42 (N = 20264, Np = 20272, NT = 159)
// even R = 1 needs 12*20272 + 4*20352 = 324,672 B > the 253,952 B UB: the TPipe buffers ran past physical
// UB and every launch died with aicore exception 507015 — deterministic, and exactly shape-gated, which is
// why case 21 (Np = 11632, footprint 186,176 B) ran fine on the same route. With nc = 1 this reduces to
// the previous full-width code path byte for byte (R = 8192 / NBP, same strides), so every shape that
// worked before takes the same code path.
__aicore__ inline void SplitPackBEx(GM_ADDR src, GM_ADDR hi, GM_ADDR lo, int32_t bN, int32_t K, int32_t N,
                                    int32_t KC, int32_t NB)
{
    const int32_t Kp = BMM::BMMCeil16(K), Np = BMM::BMMCeil16(N), nkc = (Kp + KC - 1) / KC;
    const int32_t NT = (Np + NB - 1) / NB, NBP = NT * NB;
    const int32_t ntFit = 245760 / (16 * NB);       // NB tiles whose full-width piece fits in UB (< 253952)
    const int32_t nc = (NT + ntFit - 1) / ntFit;    // width chunks (1 == the old full-width path)
    const int32_t CT = (NT + nc - 1) / nc;          // NB tiles per chunk
    const int32_t CW = CT * NB;                     // chunk width in halves (multiple of NB, % 16 == 0)
    const int32_t R = 8192 / CW > 0 ? 8192 / CW : 1;
    const int64_t plane = static_cast<int64_t>(nkc) * NT * KC * NB;
    TPipe pipe;
    // 6d: the fp32 slab is read at 16-padded width (GM->UB DataCopyPad rightPadding, zeros) so every
    // stride below stays an integer multiple of 32 B even when N % 16 != 0 (case 21/42 shapes; the old
    // N*2/32 / (NBP-N)*2/32 strides silently truncated and misaligned every packed row)
    TBuf<TPosition::VECCALC> ubX_, ubT_, ubHc_, ubLc_, ubHp_, ubLp_;
    pipe.InitBuffer(ubX_, R * CW * 4);
    pipe.InitBuffer(ubT_, R * CW * 4);
    pipe.InitBuffer(ubHc_, R * CW * 2);
    pipe.InitBuffer(ubLc_, R * CW * 2);
    pipe.InitBuffer(ubHp_, R * CW * 2);
    pipe.InitBuffer(ubLp_, R * CW * 2);
    GlobalTensor<float> xGm;
    GlobalTensor<half> hiGm, loGm;
    xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(src));
    hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
    loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
    LocalTensor<float> x = ubX_.Get<float>();
    LocalTensor<float> t = ubT_.Get<float>();
    LocalTensor<half> hc = ubHc_.Get<half>();
    LocalTensor<half> lc = ubLc_.Get<half>();
    LocalTensor<half> hp = ubHp_.Get<half>();
    LocalTensor<half> lp = ubLp_.Get<half>();
    LocalTensor<uint16_t> hpu = ubHp_.Get<uint16_t>();
    LocalTensor<uint16_t> lpu = ubLp_.Get<uint16_t>();
    for (int32_t bi = 0; bi < bN; ++bi) {
        const int64_t xb = static_cast<int64_t>(bi) * K * N;
        const int64_t hb = static_cast<int64_t>(bi) * plane;
        const int64_t lb = hb;
        for (int32_t kc = 0; kc < nkc; ++kc) {
            const int32_t k0 = kc * KC;
            const int32_t klen = BMM::BMMin(KC, Kp - k0);
            const int32_t kvalid = BMM::BMMin(klen, BMM::BMMMax0(K - k0));
            for (int32_t c = 0; c < nc; ++c) {
                const int32_t tg0 = c * CT;
                const int32_t ct = BMM::BMMin(CT, NT - tg0);
                const int32_t cw = ct * NB;   // this chunk's width (<= CW)
                const int64_t c0 = static_cast<int64_t>(tg0) * NB;
                const int32_t wv = BMM::BMMin(cw, BMM::BMMMax0(N - static_cast<int32_t>(c0)));
                const int32_t wp = BMM::BMMCeil16(wv);   // 16-padded read width (zeros beyond wv)
                for (int32_t r0 = 0; r0 < klen; r0 += R) {
                    const int32_t pcRows = BMM::BMMin(R, klen - r0);
                    const int32_t rv = BMM::BMMin(pcRows, BMM::BMMMax0(kvalid - r0));
                    Duplicate(hpu, static_cast<uint16_t>(0), R * CW);
                    Duplicate(lpu, static_cast<uint16_t>(0), R * CW);
                    PipeBarrier<PIPE_ALL>();
                    if (wv > 0 && rv > 0) {
                        DataCopyPad(x, xGm[xb + (static_cast<int64_t>(k0) + r0) * N + c0],
                                    DataCopyExtParams{static_cast<uint16_t>(rv), static_cast<uint32_t>(wv * 4),
                                                      static_cast<uint32_t>((N - wv) * 4), 0, 0},
                                    DataCopyPadExtParams<float>{true, 0, static_cast<uint8_t>(wp - wv), 0.0f});
                        PipeBarrier<PIPE_ALL>();
                        BMM::SplitPiece(x, t, hc, lc, rv * wp);
                        DataCopy(hp, hc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(wp * 2 / 32), 0,
                                                        static_cast<uint16_t>((cw - wp) * 2 / 32)});
                        DataCopy(lp, lc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(wp * 2 / 32), 0,
                                                        static_cast<uint16_t>((cw - wp) * 2 / 32)});
                        PipeBarrier<PIPE_ALL>();
                    }
                    for (int32_t tg = 0; tg < ct; ++tg) {
                        const int64_t dst = (static_cast<int64_t>(kc) * NT + tg0 + tg) * KC * NB +
                                            static_cast<int64_t>(r0) * NB;
                        DataCopyPad(hiGm[hb + dst], hp[tg * NB],
                                    DataCopyExtParams{static_cast<uint16_t>(pcRows), static_cast<uint32_t>(NB * 2),
                                                      static_cast<uint32_t>((cw - NB) * 2 / 32), 0, 0});
                        DataCopyPad(loGm[lb + dst], lp[tg * NB],
                                    DataCopyExtParams{static_cast<uint16_t>(pcRows), static_cast<uint32_t>(NB * 2),
                                                      static_cast<uint32_t>((cw - NB) * 2 / 32), 0, 0});
                    }
                    PipeBarrier<PIPE_ALL>();
                }
            }
        }
    }
}
```

## 设计决策

- 选择**按整 NB tile 宽度分块**而不是缩小 `R` 或减小 KC：`R = 1` 已是下限，缩小只能减掉 x/t/hc/lc 而 `hp/lp` 仍随 N 线性增长，N=20264 时 `4·NBP` 单独就有 81 KB，无法把 324 KB 压进 253 KB；按 NB tile 分块能把 6 个缓冲同时按一块的宽度缩放，且块宽保持 NB 倍数、16 对齐，不破坏 packed 平面的 stride。
- `nc == 1` 的逐字节等价是硬约束：既有对 N=11624 等形状的验证（含 0.9999 级别的精度读数）继续复用在同一条代码路径上，避免引入回归面。
- 代价：`nc ≥ 2` 的分块循环增加每块的 `Duplicate` 清零与 `PipeBarrier<PIPE_ALL>` 次数；各块列区间不相交，B 的 fp32 原料仍只读一遍（与 `nc == 1` 的额外开销未单独量化）。
- 失败的备选路线：把「删掉无收益的 256 行 tile 实例」当作崩溃原因并回退/锁定某个二进制布局——实测三个不同布局在 `nc=2` 下都通过、强制 `nc=1` 必崩，证明布局不是变量，资源边界才是变量。

## 系统信息

- 平台：Ascend310B1 / dav-m300 / DAV_3002；CANN 8.5.1；bisheng 编译器（`--cce-aicore-arch=dav-m300 --cce-aicore-only --cce-auto-sync -O3`）；1 个 AI 核（`blockDim=1`）；UB 253,952 B，L0C 128 KB。
- 相关文件：`kernel/gmm_kernel_v4.h`（`SplitPackBEx` / `SplitPackAEx` / `GmmV4`）、`kernel/gmm_entries.cpp`（入口 `gmm_v4_f32` 的打包条件与 workspace 尺寸）、`torch_binding.cpp`、`dev_check.py`。
- 复现/验证工具：`dev_check one <case>`（随机数据 + fp64 CPU golden + 混合容差）、`merge_repeat.py`（一进程内多次 launch 逐位对比）。

## 性能影响

修复本身不追求性能，只把崩溃路径变成可用路径；同一打包路线在 N%16≠0 的 3D 大 N 形状上由不可运行变为可运行（相对修复前回退到 plain 路线约 0.5x 的成对代价，修复后在该族约 1.8x 于回退路线；参照：同例 plain v4 路线；来源平台：310b）。超宽形状（`nc ≥ 2`）的代价是分块循环增加每块的 UB 清零（`Duplicate`）与 `PipeBarrier<PIPE_ALL>` 次数（各块列区间不相交，B 原料仍只读一遍）；该额外开销与 `nc=1` 全宽路径的定量对比未单独测量。

## 预防

- 新增任何 `TPipe::InitBuffer` 的 UB 缓冲时，写出随 shape 变化的字节公式，并在 host 侧或单元测试里对所有边界形状取最大值与物理 UB（本平台 253,952 B）比较；不要只看单个示例能跑。
- 不要用「裁掉某个未执行的模板实例」作为修复手段去验证崩溃是否消失——代码布局变化会引入与根因无关的通过/失败假象。
- 遇到 `aicore 507015 / retCode 0x26` 时先取 dump 的 `errorStr`、`fixp_error0` 数值和 `fault kernel_name`，与手算的越界地址区间对照，再决定查尾块、查同步还是查资源。

## 验证信号

以下读数来自该算子迁移会话中在 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上运行 `dev_check`/`merge_repeat.py` 的实测输出。

- 修复后 `ct42`：`PASS mr=1.000000 bad=0/31125504 max_abs_err=3.912e-03`；同批 `ct21 PASS mr=0.999940`（来源平台：310b；证据等级：tool_observed）。
- `nc=2` 宽度分块边界形状 `t3d:2,64,512,15400`：`PASS mr=0.999990 bad=19/1971200 max_abs_err=2.637e-04`（来源平台：310b；证据等级：tool_observed）。
- `N % 16 != 0` 的 3D 形状 `t3d:3,512,1024,1048`：`PASS mr=0.999968 bad=52/1609728 max_abs_err=4.429e-04`；对齐回归 `ct1 PASS mr=0.999993`、`ct7 PASS mr=0.999943`、`ct18 PASS mr=1.000000`（来源平台：310b；证据等级：tool_observed）。
- 确定性：`ct42: 20 runs, ALL_BITWISE_SAME=True`、`ct21: 20 runs, ALL_BITWISE_SAME=True`（run1 对 fp64 golden 均 PASS；来源平台：310b；证据等级：tool_observed）。
- 判决实验（同源码强制 `nc=1` 全宽路径）：`ct42` solo 确定性崩溃，dump 含 `mte error info: 0xc70003f89b`、`fixp_error0 info: 0x3f89b`、`retCode=0x26`、`fault kernel_name=gmm_v4_f32_6`，与先前触发记录逐字段相同（来源平台：310b；证据等级：tool_observed）。

## 失效边界

- 本配方依赖 310B（dav-m300）的 UB 上限 253,952 B；`ntFit = 245,760 / (16 * NB)` 中的 245,760 B 是该上限下给 6 个缓冲留 8,192 B 余量后的经验阈值，换到其它 UB 容量（推断可迁移）需要重算，未验证。
- `K % 16 != 0` 仍不进入打包路线（A 打包器按 `kvalid % 16 == 0` 的块展开），本卡不覆盖；`N` 极大导致 `nc` 很大时 B 原料重复读取的代价未量化到最优阈值。
- 每块右补零受 `(wp - wv) * sizeof(float) <= 32` 限制（dav-m300 `DataCopyPad` 单侧安全上界 ≤8 个 float，见 [dav-m300 DMA 参数边界卡](dav_m300_nd2nz_params_alignment_throughput.md)）：`N%16 ∈ 1..7` 的形状（如 N=1044 补 12 float=48 B）会在 `DataCopyPad` 报 MTE illegal，不能套用本配方；已实测通过的 N=1048/11624/20264 尾块均为补 8 float。超过上限时回退 plain 路线，或 UB 内补零到 `wp`。
- 未决项：无（根因已追到 UB 足迹算术与 dump 地址区间吻合，且强制全宽的判决实验逐字段复现）；若后续把 `SplitPackBEx` 改为动态 TPipe 分配或减小 UB 缓冲，需按新公式重新核对 `ntFit`。

## 坏实践

- 看到「同一条放宽路线 N=11624 能跑、N=20264 崩」就先怀疑 N 尾 tile 的 `na=40/ng=3/nq=48` 布局；尾 tile 布局在 `nc == 1` 与 `nc == 2` 下都会被执行，而崩溃随总宽度/足迹出现。
- 用「拿掉某个从未执行的 256 行 tile 模板实例后崩溃复现/消失」归因于二进制布局敏感，而没有核对构建前板上源文件 md5 是否与预期一致（该次“布局敏感”已被复盘为板上源残留未分块旧版的可能性，且三布局实验证伪）。
- 把打包器一次处理的宽度直接绑定 `N`，既没有预算 UB，也没有在入口按 footprint 拒绝超限形状。

## 误诊

- 前一轮把该崩溃记为「与尾部 tile 布局无关但对代码布局敏感（bisheng 代码生成级）」，并因此回退/锁定某个构建形态。实测：三种不同布局 + `nc=2` 全部 PASS；反向强制 `nc=1` 后 dump 逐字段复现，说明布局无关、资源边界是唯一变量（`agent_reported` 的“布局敏感”结论不成立）。
