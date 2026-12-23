---
type: "Runbook"
title: 单缓冲重叠：提前发射并在消费端等待
description: 单缓冲 K/V 装载通过 Issue/Wait 分离与条件预取覆盖独立计算窗口，保持布局与位级结果不变。
tags: [task.optimization, task.testing, topic.data_movement, topic.parallelism]
status: stable
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/intra_core_sync_overview.md
    role: constraint
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/guide/programming_guide/programming_model/ai_core_simd_programming/tpipe_tque_programming/tpipe_tque_principles.md
    role: supporting

created_at: '2026-11-13T08:08:07Z'
updated_at: '2026-12-22T12:55:17Z'
platforms: ["310p"]
---

# 单缓冲重叠：提前发射并在消费端等待

## 现象

在 Ascend310P3 上优化 PagedAttention 的 cube tile 循环时，K/V tile 都经 `DataCopy` 装入同一个 `A_RAW_` UB 缓冲。原实现把 `SetFlag<HardEvent::MTE2_MTE3>` 和对应 `WaitFlag` 紧挨着放在装载函数末尾：K 装载完成后才进入 QK/softmax，V 装载也等到 V staging 前才开始，MTE2 时间完整暴露在关键路径上。需要不增加 ring 槽、不改变 UB 布局，让装载覆盖已经存在的独立计算窗口。

## 适用场景

- 工程形态：Ascend C kernel 直调，经 host 扩展启动；本例涉及 `pa_decode_310p.cpp` 的 cube tile 循环和 `pa_host.cpp` 的运行时开关。
- API 路径：`DataCopy`、`SetFlag<HardEvent::MTE2_MTE3>`、`WaitFlag<HardEvent::MTE2_MTE3>`，以及已有的 `M_MTE1` 消费同步。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200，注册平台 `310p`），CANN 9.0.0。
- **执行核边界（复议补）**：全部实测都在 Ascend310P3 **融合 AI Core 的 Cube 路径**（cube 入口 `pa_decode_310p_cube`，Mmad 双火走 AI Core cube 单元，softmax/staging 走同核 VEC/MTE 管）。构建与路由证据（证据包 `performance/core_usage_list.md`）：全部内核源编译为单一 AIC device image（单 `device_aic.o` 链接，`kernels_main_aiv_device_dir/` 为空），内核源码 0 处 `ASCEND_IS_AIC` / `__AI_VECTOR__` / `__AI_CUBE__` 条件（该谓词族是 950PR/A5 分立双核机制，310P 移植线不存在）；单变量 perf 实测 10 案全部路由 cube 线。官方固定 revision b31f8bda 的 `SetFlag_WaitFlag_ISASI.md` 产品支持情况原文为「Atlas推理系列产品AI Core：支持」「Atlas推理系列产品Vector Core：不支持」，并注明「该接口标注为ISASI类别，不能保证跨硬件版本兼容」——**不得由 fuse 核实测外推 310P Vector Core，也不得假设跨硬件版本语义不变**。
- 适用粒度：`same_operator`。证据覆盖同一 PagedAttention 实现内的多个 tile 形态，不是跨算子自动变换规则。
- 路线优先级：`recommended_fastpath`，但仅在下述单缓冲所有权和事件配对条件全部成立、且装载-计算窗口内不存在使 issue-ahead 撞上排干的 `PIPE_ALL` 栅栏面时采用（栅栏在场时 DW 单机制可能负收益，见「性能影响」负格）。
- 未验证场景：其他芯片/CANN 版本、310P Vector Core kernel（官方明确不支持，见执行核边界）、非 cube 路径、每个缓冲多个未完成装载、改变 arena/UB 布局，以及窗口内含其他 `A_RAW_` 读写者的情况。

## 根因

串行装载把 MTE2 的完成通知与等待放在同一位置，使发射流在首个消费者之前停住；只要把 `Issue` 提前、把对应 `Wait` 留到真正的消费端，同一缓冲也能让 MTE2 与独立计算重叠。

## 解决配方

### 1. 保持布局不变，拆分 Issue 与消费者 Wait

终版 `GatherTileCubeIssue` 保留原 gather、尾块处理和 `A_RAW_` 目标布局，只把末尾的 `SetFlag` 留下；`GatherTileCubeWait` 单独承载消费端 `WaitFlag`。串行包装器仍按原顺序连续调用二者，因此 off-switch 不需要另一份 kernel 或另一套数据布局。以下为轨迹中的完整原生函数：

```cpp
    // row-major [T, D] halves tile gather for the cube path — the v3 F1b
    // block-segment DMA form for ALL D (D == 96/32 leave the unit-major
    // path: cube consumes fp16 directly, no f32-widen stride poison), plus
    // the probe LoadTile fence chain (V_MTE2 WAR pair + MTE2_MTE3 ustrip
    // law (a) pair).
    // v6: split into Issue (enqueue DMA + Set<M2M3>, NO wait) and Wait
    // (Wait<M2M3> + PIPE_ALL).  Serial arm calls both back-to-back = the
    // v5 form byte-for-byte.  Overlap arm issues early, waits at the
    // consumer (single-buffer deferred-wait; every Set is consumed by the
    // Wait in the SAME launch — pairing table in DEBUG_STATE v6-0).
    __aicore__ inline void GatherTileCubeIssue(GlobalTensor<Tk> &gm, int32_t hk,
                                               LocalTensor<int32_t> &offWin, int32_t jWin0,
                                               int32_t tb, int32_t mt, bool full)
    {
        if constexpr (std::is_same<Tk, half>::value) {  // cube is fp16-only
        const int32_t D = D_;
        const int64_t blkElems = static_cast<int64_t>(Bs_) * Hk_ * D;
        LocalTensor<half> dst = At<half>(A_RAW_);
        // v5 Opt-1: interior tile (full == mt == T && every position valid) —
        // the DMA fills every row, so the zero-fill + its V_MTE2 WAR pair are
        // dead weight.  Ordering of the previous tile's MTE3 ustrip reads of
        // A_RAW_ before this MTE2 write is already guaranteed by the
        // MTE3_MTE1 pair before the previous fire + the trailing PIPE_ALLs.
        if (!full) {
            Duplicate(dst, static_cast<half>(0), T_ * D);
            PipeBarrier<PIPE_ALL>();
            SetFlag<HardEvent::V_MTE2>(EV_VM2);
            WaitFlag<HardEvent::V_MTE2>(EV_VM2);
        }
        const uint16_t blkLen = static_cast<uint16_t>(D * 2 / 32);
        const uint16_t gap = static_cast<uint16_t>((Hk_ - 1) * D * 2 / 32);
        const bool flat = (Hk_ == 1);
        int32_t tt = tb;
        while (tt < tb + mt) {
            const int32_t j = tt / Bs_;
            const int32_t segEnd = (tb + mt) < (j + 1) * Bs_ ? (tb + mt) : (j + 1) * Bs_;
            const int32_t rows = segEnd - tt;
            const int64_t blk = offWin.GetValue(lead_ + j - jWin0);
            const int64_t srcBase = blk * blkElems +
                                    (static_cast<int64_t>(tt % Bs_) * Hk_ + hk) * D;
            if (flat) {
                DataCopy(dst[static_cast<int64_t>(tt - tb) * D], gm[srcBase],
                         DataCopyParams{1, static_cast<uint16_t>(rows * D * 2 / 32), 0, 0});
            } else {
                DataCopy(dst[static_cast<int64_t>(tt - tb) * D], gm[srcBase],
                         DataCopyParams{static_cast<uint16_t>(rows), blkLen, gap, 0});
            }
            tt = segEnd;
        }
        SetFlag<HardEvent::MTE2_MTE3>(EV_M2M3);
        }
    }
    __aicore__ inline void GatherTileCubeWait()
    {
        WaitFlag<HardEvent::MTE2_MTE3>(EV_M2M3);
        PipeBarrier<PIPE_ALL>();
    }
    __aicore__ inline void GatherTileCube(GlobalTensor<Tk> &gm, int32_t hk,
                                          LocalTensor<int32_t> &offWin, int32_t jWin0,
                                          int32_t tb, int32_t mt, bool full)
    {
        GatherTileCubeIssue(gm, hk, offWin, jWin0, tb, mt, full);
        GatherTileCubeWait();
    }
```

### 2. V 装载：QK fire 后发射，V staging 前才等待

QK fire 已结束对当前 K tile 的使用，此时可提前发射 V tile。softmax 状态在 arena B，提取读取 `cBuf_`，窗口内没有 `A_RAW_` 读写者；首个后续 `A_RAW_` 消费者是 V ustrip，所以等待点放在 V staging 前。

原生发射语句：

```cpp
        if (ovl_ && (leg_ & 8) == 0) {
            GatherTileCubeIssue(vcT_, hk, offWin, jWin0, tb, mt, full);
        }
```

原生消费端上下文：

```cpp
        // ---- V tile + PV fire(s): C2[16,sliceN] = P16[16,T] x V[T,sliceN] ----
        // v6 consume point: overlap arm — the V gather was issued right
        // after the QK fire; its Set<M2M3> is consumed HERE (the ustrip
        // below is the first A_RAW_ reader).  Serial arm = v5 form.
        if ((leg_ & 8) == 0) {
            if (ovl_) {
                GatherTileCubeWait();
            } else {
                GatherTileCubeIssue(vcT_, hk, offWin, jWin0, tb, mt, full);
                GatherTileCubeWait();
            }
        }
```

### 3. K 装载：首 tile 预发，下一 tile 仅在消费者存在时发射

tile 0 在循环前预发；每个 tile 计算 `hasNext`。下一 tile 的 K gather 只在 `hasNext` 且最后一个 PV slice 时发射，下一 tile 头部必定执行对应 `GatherTileCubeWait`。这样每个 `Set<M2M3>` 都有同 launch 内消费者，尾 tile 不留下悬空事件。

原生循环与参数计算：

```cpp
            const int32_t nTiles = (t1 - t0 + T_ - 1) / T_;
            // v6 Phase-2 prologue: pre-issue tile 0's K gather so its DMA
            // hides under the qT staging tail.  Set consumed by tile 0's
            // head Wait inside RunTileCube (same launch, 1:1 paired).
            const bool kPre = cube_ && ovl_ != 0 && (leg_ & 4) == 0;
            if (kPre) {
                const int32_t mt0 = (t1 - t0) < T_ ? (t1 - t0) : T_;
                const bool full0 = (mt0 == T_) && (t0 + T_ <= limit + 1);
                GatherTileCubeIssue(kcT_, hk, offWin, jWin0, t0, mt0, full0);
            }
            for (int32_t c = 0; c < nTiles; ++c) {
                const int32_t tb = t0 + c * T_;
                const int32_t mt = (t1 - tb) < T_ ? (t1 - tb) : T_;
                // next-tile K prefetch params (conditional emission guard:
                // hasNext == false on the last tile -> no dangling Set)
                const bool hasNext = kPre && (c + 1 < nTiles);
                const int32_t tbN = tb + T_;
                const int32_t mtN = hasNext ? ((t1 - tbN) < T_ ? (t1 - tbN) : T_) : 0;
                const bool fullN = hasNext && (mtN == T_) && (tbN + T_ <= limit + 1);
                RunTile(hk, tb, mt, limit, jWin0, offWin, spanF, zeros, q32, acc, sc,
                        mV, sV, kPre, hasNext, tbN, mtN, fullN);
            }
```

原生 dispatch 上下文：

```cpp
    __aicore__ inline void RunTile(int32_t hk, int32_t tb, int32_t mt, int32_t limit,
                                   int32_t jWin0, LocalTensor<int32_t> &offWin,
                                   LocalTensor<float> &spanF, LocalTensor<float> &zeros,
                                   LocalTensor<float> &q32, LocalTensor<float> &acc,
                                   LocalTensor<float> &sc, LocalTensor<float> &mV,
                                   LocalTensor<float> &sV,
                                   bool kPre, bool hasNext, int32_t tbN, int32_t mtN,
                                   bool fullN)
    {
        if (cube_) {
            RunTileCube(hk, tb, mt, limit, jWin0, offWin, spanF, zeros, acc, sc, mV, sV,
                        kPre, hasNext, tbN, mtN, fullN);
            return;
        }
```

原生 K 消费端上下文：

```cpp
    __aicore__ inline void RunTileCube(int32_t hk, int32_t tb, int32_t mt,
                                       int32_t limit, int32_t jWin0,
                                       LocalTensor<int32_t> &offWin,
                                       LocalTensor<float> &spanF,
                                       LocalTensor<float> &zeros,
                                       LocalTensor<float> &acc,
                                       LocalTensor<float> &sc,
                                       LocalTensor<float> &mV,
                                       LocalTensor<float> &sV,
                                       bool kPre, bool hasNext,
                                       int32_t tbN, int32_t mtN, bool fullN)
    {
        const int32_t P = P_;
        const int32_t sliceN = sliceN_;
        // v5 Opt-1: interior tile — mt == T and every position <= limit, so
        // the additive mask row is identically +0.0 and the zero-fill pad is
        // unreachable.  Skipping mask build/add is value-identical: the only
        // representable difference is sc -0.0 -> +0.0, erased by Exp(+-0.0)=1
        // and invisible to the row max.
        const bool full = (mt == T_) && (tb + T_ <= limit + 1);
        LocalTensor<half> raw = At<half>(A_RAW_);
        LocalTensor<float> rowv = Bt<float>(B_ROWV_);
        LocalTensor<int32_t> tqk = At<int32_t>(A_TQK_);
        LocalTensor<int32_t> tpv = At<int32_t>(A_TPV_);

        // ---- K tile + QK fire: C1[T,16] = K[T,D] x qT[D,16] ----
        // v6: overlap arm — the K gather was pre-issued (prologue or the
        // previous tile's tail); its DMA hid under the previous PV-extract
        // section, so only the consumer Wait remains.  Serial arm (ovl_==0
        // or K-ablation) keeps the v5 issue+wait form exactly.
        if ((leg_ & 4) == 0) {
            if (kPre) {
                GatherTileCubeWait();
            } else {
                GatherTileCubeIssue(kcT_, hk, offWin, jWin0, tb, mt, full);
                GatherTileCubeWait();
            }
        }
```

下一 tile K 的发射位于最后 PV fire 的 `M_MTE1` wait 与 `PIPE_ALL` 之后；这一步既保证本 tile 的 MTE3 ustrip 已读完 `A_RAW_`，又让 DMA 覆盖当前 slice 的提取/累加尾部。原生代码：

```cpp
            SetFlag<HardEvent::M_MTE1>(EV_MM1);
            WaitFlag<HardEvent::M_MTE1>(EV_MM1);
            PipeBarrier<PIPE_ALL>();
            // v6 Phase-2 tail (in-slice form): pre-issue the NEXT tile's K
            // gather right after this slice's fire — the M_MTE1 wait +
            // PIPE_ALL above guarantee this tile's MTE3 ustrip reads of
            // A_RAW_ drained, so the MTE2 overwrite is WAR-clean, and the
            // DMA hides under this slice's C2-extract/row-Add tail plus the
            // next tile's head.  CONDITIONAL EMISSION (#23 discipline): the
            // Set<M2M3> is emitted only when the consuming tile exists
            // (hasNext && last slice); its head Wait then necessarily runs.
            if (hasNext && sl == D_ / sliceN - 1) {
                GatherTileCubeIssue(kcT_, hk, offWin, jWin0, tbN, mtN, fullN);
            }
            if (dbg_ && tb == 0 && sl == 0 && AscendC::GetBlockIdx() == 0) {
```

### 4. 同一二进制保留串行 off-switch，并拆分独立 DW/FE 子开关

v6 原生主开关 `PA_OVL` 同时切换 deferred-wait（DW）与 fence-elision（FE），其 0.739–0.939 只能作为 v6 合并机制观测。复议实验在保留主开关的同时新增 `PA_OVL_DW`（dbg bit 14，0x4000）和 `PA_OVL_FE`（dbg bit 15，0x8000），默认均为 1；`PA_OVL=0` 强制 DW=FE=0。四臂为 base(0,0) / dw(1,0) / fe(0,1) / dwfe(1,1)。

以下两个 unified diff 是从 `*.pre_singlevar` 到 `*.singlevar` 的完整差异，覆盖 host 编码、kernel 解码、DW 门控、20 个 FE 栅栏恢复位、3 个事件对位以及 serial V-issue 的 `kSide=false` 修复；不是重新整理的示例。仅 diff 文件名和路径做过脱敏。

host 完整差异：

```diff
--- a/pa_host.cpp.pre_singlevar
+++ b/pa_host.cpp.singlevar
@@ -477,6 +477,13 @@
             // kernel restores the v5 fence/wait form bit-for-bit).
             int dbgArg = PaEnv("PA_DEBUG", 0);
             if (PaEnv("PA_OVL", 1) == 0) { dbgArg |= 0x200; }
+            // #37 single-var A/B (audit re-review): independently mask the
+            // two conflated sub-mechanisms under the PA_OVL master arm, SAME
+            // binary.  Kernel decodes dbg bit 14 (DW=deferred-wait) and bit
+            // 15 (FE=fence-elision).  Host defaults = both on = v8
+            // production behavior bit-for-bit.
+            if (PaEnv("PA_OVL_DW", 1) == 0) { dbgArg |= 0x4000; }
+            if (PaEnv("PA_OVL_FE", 1) == 0) { dbgArg |= 0x8000; }
             // v6 lever-4 probe: arenaB tail pad (arenaA base sweep), 4KB
             // steps, bits 10-13.  Kernel InitCube mirrors; default 0.
             dbgArg |= (PaEnv("PA_AB_PAD", 0) & 0xF) << 10;
```

kernel 完整差异：

```diff
--- a/pa_decode_310p.cpp.pre_singlevar
+++ b/pa_decode_310p.cpp.singlevar
@@ -176,6 +176,20 @@
         // v6: bit 9 (0x200) of dbg carries PA_OVL=0 (serial A/B arm); strip
         // it before the v5-3 BISECT decode so PA_DEBUG semantics are intact.
         ovl_ = ((dbg & 0x200) == 0) ? 1 : 0;
+        // #37 single-var split (audit re-review condition, 2026-11-14): the
+        // v6 PA_OVL arm conflated TWO mechanisms; decode them independently
+        // so the SAME binary can run each in isolation:
+        //   bit 14 (0x4000) = PA_OVL_DW=0 -> deferred-wait OFF: K pre-issue
+        //     prologue / Phase-2 tail / kvWin_ early-K and the V issue-ahead
+        //     all fall back to the serial issue+wait positions (v5 gather
+        //     placement), K consume becomes in-place;
+        //   bit 15 (0x8000) = PA_OVL_FE=0 -> fence-elision OFF: the softmax
+        //     /rescale/PV-extract window restores every V->V PIPE_ALL and
+        //     drops the V_S/S_V scalar-crossing pairs (v5 fence form).
+        // Both clear (host defaults) = dw_=fe_=1 = the v8 production arm
+        // bit-for-bit.  Master PA_OVL=0 forces both to 0 = legacy serial arm.
+        dw_ = (ovl_ != 0 && (dbg & 0x4000) == 0) ? 1 : 0;
+        fe_ = (ovl_ != 0 && (dbg & 0x8000) == 0) ? 1 : 0;
         const int32_t dbgRaw = dbg & 0x1FF;
         dbg_ = (dbgRaw == 3) ? 1 : 0;   // v5-3 BISECT: raw PA_DEBUG decode
         leg_ = dbgRaw >> 4;             // 1=skip QK fire, 2=skip PV fire (remove)
@@ -712,7 +726,7 @@
             // v6 Phase-2 prologue: pre-issue tile 0's K gather so its DMA
             // hides under the qT staging tail.  Set consumed by tile 0's
             // head Wait inside RunTileCube (same launch, 1:1 paired).
-            const bool kPre = cube_ && ovl_ != 0 && (leg_ & 4) == 0;
+            const bool kPre = cube_ && dw_ != 0 && (leg_ & 4) == 0;
             if (kPre) {
                 const int32_t mt0 = (t1 - t0) < T_ ? (t1 - t0) : T_;
                 const bool full0 = (mt0 == T_) && (t0 + T_ <= limit + 1);
@@ -1208,7 +1222,7 @@
         // below.  Nothing in the window touches A_RAW_ (softmax state lives
         // in arena B; extraction reads cBuf_) — the only consumer is the V
         // ustrip, guarded by the Wait at the V-staging section.
-        if (ovl_ && (leg_ & 8) == 0) {
+        if (dw_ && (leg_ & 8) == 0) {
             GatherTileCubeIssue(vcT_, hk, offWin, jWin0, tb, mt, full, /*kSide=*/false);
         }
         // v8 lever-2 (kvWin_ only): issue the NEXT tile's K gather right here,
@@ -1235,14 +1249,14 @@
         // cross-pipe points (scalar GetValue / SetValue) get explicit V_S /
         // S_V event pairs.  Serial arm keeps every PIPE_ALL (v5 form).
         Muls(sc, sc, smScale_, G16 * T_);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         if (!full) {
             LocalTensor<float> mask = Bt<float>(B_MASK_ + 2 * T_ * 4);
             for (int32_t c = 0; c < T_; c += 64) {
                 Add(sc[c], sc[c], mask[c], 64, G16,
                     BinaryRepeatParams{1, 1, 1, static_cast<uint8_t>(T_ / 8),
                                        static_cast<uint8_t>(T_ / 8), 0});
-                if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+                if (!fe_) { PipeBarrier<PIPE_ALL>(); }
             }
         }

@@ -1252,7 +1266,7 @@
         LocalTensor<float> rmV2 = Bt<float>(B_ROWV_ + 64);   // v4-3 chunk scratch
         LocalTensor<float> rsV2 = Bt<float>(B_ROWV_ + 128);
         WholeReduceMax<float>(rmV, sc, 64, static_cast<uint8_t>(G16), 1, 1, T_ / 8);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         for (int32_t c = 64; c < T_; c += 64) {
             // v5-2: general T_/64 chunk ladder (T=256 needs 4 chunks; the
             // v4 two-chunk form silently dropped [128, 256)).  Fold into the
@@ -1260,9 +1274,9 @@
             // chunk maxima, odd slots stay max(0,0)=0, layout preserved.
             WholeReduceMax<float>(rmV2, sc[c], 64, static_cast<uint8_t>(G16), 1, 1,
                                   T_ / 8);
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }
             Max(rmV, rmV, rmV2, 2 * G16);
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         }
         // v4-4 Bug7 FIX: dav-m200 vcmax (WholeReduceMax) writes (value, 0)
         // PAIRS per repeat — row g's max lands at rmV[2g], NOT rmV[g]
@@ -1275,7 +1289,7 @@
         // Extract the G_ live rows scalar-wise into packed rV; pad rows
         // pinned to 0 (masked pad rowmax ~0, unchanged semantics).
         Duplicate(rV, 0.0f, G16);
-        if (!ovl_) {
+        if (!fe_) {
             PipeBarrier<PIPE_ALL>();
         } else {
             // v6: V_S pair — (a) makes the Max-ladder's rmV writes visible
@@ -1290,7 +1304,7 @@
             if (mOld > v) { v = mOld; }
             rV.SetValue(g, v);
         }
-        if (!ovl_) {
+        if (!fe_) {
             PipeBarrier<PIPE_ALL>();
         } else {
             // v6: S_V pair — the scalar rV SetValues must land before the
@@ -1310,13 +1324,13 @@
         // r = exp(mOld - mNew) MUST be computed from the OLD mV before the
         // update (bench4_38 lesson: anchoring error invisible until >=3 chunks)
         Sub(rowv, mV, rV, G16);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         Exp(rowv, rowv, G16);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         Mul(sV, sV, rowv, G16);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         Adds(mV, rV, 0.0f, G16);    // mV = mNew (after r is materialized)
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         // v4-4 Bug7 FIX: BroadCast src rows advance at PAIR granularity
         // (row g reads rV[2g]) — with packed rV that misaddresses every
         // row at G>1.  Per-row scalar-subtract instead (layout-free,
@@ -1325,10 +1339,10 @@
             const float anch = rV.GetValue(g);
             Adds(sc[static_cast<int64_t>(g) * T_], sc[static_cast<int64_t>(g) * T_],
                  -anch, static_cast<uint64_t>(T_));
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         }
         Exp(sc, sc, G16 * T_);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         if (dbg_ && tb == 0 && AscendC::GetBlockIdx() == 0) {
             // v4-3 attribution: tile-0 unnormalized probs (post mask/max)
             DataCopy(mGm_[53248], sc, DataCopyParams{static_cast<uint16_t>(G16),
@@ -1336,25 +1350,26 @@
             PipeBarrier<PIPE_ALL>();
         }
         WholeReduceSum<float>(rsV, sc, 64, static_cast<uint8_t>(G16), 1, 1, T_ / 8);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         for (int32_t c = 64; c < T_; c += 64) {
             // v5-2: general T_/64 chunk ladder (see the Max fold above)
             WholeReduceSum<float>(rsV2, sc[c], 64, static_cast<uint8_t>(G16), 1, 1,
                                   T_ / 8);
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }
             Add(rsV, rsV, rsV2, G16);
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         }
         Add(sV, sV, rsV, G16);
-        if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+        if (!fe_) { PipeBarrier<PIPE_ALL>(); }

         // ---- acc rescale by r ----
         // v4-4 Bug7 FIX: same BroadCast pair-granularity src read —
         // rescale each live row with scalar Muls (layout-free, bit-equal
         // at G=1).  Rows are tight D-wide at pitch P (cube P == D).
-        if (ovl_) {
+        if (fe_) {
             // v6: V_S pair — rowv is V-written (Sub/Exp above); the scalar
-            // GetValue below must see it.
+            // GetValue below must see it.  (fe_-gated: serial arm's window
+            // PIPE_ALLs already cover this crossing.)
             SetFlag<HardEvent::V_S>(EV_VS);
             WaitFlag<HardEvent::V_S>(EV_VS);
         }
@@ -1362,7 +1377,7 @@
             const float rg = rowv.GetValue(g);
             Muls(acc[static_cast<int64_t>(g) * P], acc[static_cast<int64_t>(g) * P],
                  rg, static_cast<uint64_t>(D_));
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }
         }

         // ---- V tile + PV fire(s): C2[16,sliceN] = P16[16,T] x V[T,sliceN] ----
@@ -1370,10 +1385,19 @@
         // after the QK fire; its Set<M2M3> is consumed HERE (the ustrip
         // below is the first A_RAW_ reader).  Serial arm = v5 form.
         if ((leg_ & 8) == 0) {
-            if (ovl_) {
+            if (dw_) {
                 GatherTileCubeWait();
             } else {
-                GatherTileCubeIssue(vcT_, hk, offWin, jWin0, tb, mt, full);
+                // #37 single-var: serial V issue must target the V window
+                // (kSide=false).  Byte-identical on !kvWin_ geometries
+                // (A_VRAW_ == A_KRAW_ == 0); on kvWin_ (D<=64 x T=128) the
+                // old default kSide=true wrote V into the K window while the
+                // V staging below reads A_VRAW_ — latent serial-arm-only bug
+                // (production dw_=1 never runs this issue site; every v6/v8
+                // serial gate ran !kvWin_ cases).  Fixed so the FE-only arm
+                // is correct on the D<=64 x T=128 fork family.
+                GatherTileCubeIssue(vcT_, hk, offWin, jWin0, tb, mt, full,
+                                    /*kSide=*/false);
                 GatherTileCubeWait();
             }
         }
@@ -1500,7 +1524,7 @@
             }
             Gather(tmp, c2, tpv.ReinterpretCast<uint32_t>(), 0u,
                    static_cast<uint32_t>(G16 * sliceN));
-            if (!ovl_) { PipeBarrier<PIPE_ALL>(); }   // v6: V->V in-order
+            if (!fe_) { PipeBarrier<PIPE_ALL>(); }   // v6: V->V in-order
             if (sl == 0 && dbg_ && tb == 0 && AscendC::GetBlockIdx() == 0) {
                 // v4-3 attribution: tile-0 PV output row block (slice 0)
                 DataCopy(mGm_[57344], tmp, DataCopyParams{static_cast<uint16_t>(G16),
@@ -1514,7 +1538,7 @@
                     acc[static_cast<int64_t>(g) * P + static_cast<int64_t>(sl) * sliceN],
                     tmp[static_cast<int64_t>(g) * sliceN],
                     static_cast<uint64_t>(sliceN));
-                if (!ovl_) { PipeBarrier<PIPE_ALL>(); }   // v6: V->V in-order
+                if (!fe_) { PipeBarrier<PIPE_ALL>(); }   // v6: V->V in-order
             }
         }
     }
@@ -1574,7 +1598,9 @@

     int32_t B_ = 0, Hk_ = 0, Hq_ = 0, G_ = 0, D_ = 0, Bs_ = 0;
     int32_t splits_ = 1, outF16_ = 0, dbg_ = 0, lead_ = 0, maxBlocks_ = 0, leg_ = 0;
-    int32_t ovl_ = 0;   // v6 MTE2/V overlap arm (host PA_OVL; 0 = v5 serial form)
+    int32_t ovl_ = 0;   // v6 MTE2/V overlap master arm (host PA_OVL; 0 = legacy v5 serial form)
+    int32_t dw_ = 0;    // #37 single-var: deferred-wait sub-mechanism (host PA_OVL_DW, dbg bit 14)
+    int32_t fe_ = 0;    // #37 single-var: fence-elision sub-mechanism (host PA_OVL_FE, dbg bit 15)
     int32_t T_ = 64, uw_ = 64, units_ = 1, P_ = 0, rowMajor_ = 0, kRep_ = 8;
     float smScale_ = 1.0f;
     int32_t A_RAW_ = 0, A_F32_ = 0, A_Q32_ = 0, A_OFF_ = 0, A_SEQL_ = 0, ARENA_A_ = 0;
```


v8 分窗路径在上述 diff 之前已经存在，因此还要保留其原生上下文，不能只凭 diff 假设它与 v6 相同。以下布局单元给出 `A_KRAW_`/`A_VRAW_` 的实际分配：

```cpp
            const int32_t aRest = Al32(16 * D_ * 2) + Al32(offBytes) +
                                  3 * Al32(SEQL_SP * 4) + Al32(G16 * T_ * 4) +
                                  Al32(G16 * sliceN_ * 4);
            // v8-5b: D <= 64 ONLY — the D=128 x T=128 fork hangs
            // deterministically (c8/c14, 507015 sync timeout, serial arm
            // too).  Root: the fork grows arenaA, which slides the cBuf_
            // (cube-C landing TBuf, allocated after arenaA) base by +32KB —
            // the TBuf-base sensitivity family (Bug-8 / D=64xT=256 0x26
            // class, new variant).  D=32/64 forks verified bit-identical
            // (c4/c9); D=96/128 keep the l3-verified single-window carve.
            kvWin_ = (T_ == 128) && (D_ <= 64) && (2 * rawB + aRest <= 145408);
        }
        A_KRAW_ = 0;                           // K tile window
        A_VRAW_ = kvWin_ ? Al32(T_ * D_ * 2) : 0;  // V tile window (== K when !kvWin_)
        A_Q16_ = Al32(T_ * D_ * 2) + (kvWin_ ? Al32(T_ * D_ * 2) : 0);  // q rows [G16, D] halves
        A_OFF_ = A_Q16_ + Al32(G16 * D_ * 2);  // boff window i32
        A_SEQL_ = A_OFF_ + Al32(offBytes);     // qsl/ql/kvl [B] i32
        A_TQK_ = A_SEQL_ + 3 * Al32(SEQL_SP * 4); // qk extraction tab [16*T] i32
        A_TPV_ = A_TQK_ + Al32(G16 * T_ * 4);  // pv extraction tab [16*sliceN] i32
        ARENA_A_ = A_TPV_ + Al32(G16 * sliceN_ * 4);
```

完整的分窗 gather、Wait 与串行包装器：

```cpp
    // row-major [T, D] halves tile gather for the cube path — the v3 F1b
    // block-segment DMA form for ALL D (D == 96/32 leave the unit-major
    // path: cube consumes fp16 directly, no f32-widen stride poison), plus
    // the probe LoadTile fence chain (V_MTE2 WAR pair + MTE2_MTE3 ustrip
    // law (a) pair).
    // v6: split into Issue (enqueue DMA + Set<M2M3>, NO wait) and Wait
    // (Wait<M2M3> + PIPE_ALL).  Serial arm calls both back-to-back = the
    // v5 form byte-for-byte.  Overlap arm issues early, waits at the
    // consumer (single-buffer deferred-wait; every Set is consumed by the
    // Wait in the SAME launch — pairing table in DEBUG_STATE v6-0).
    __aicore__ inline void GatherTileCubeIssue(GlobalTensor<Tk> &gm, int32_t hk,
                                               LocalTensor<int32_t> &offWin, int32_t jWin0,
                                               int32_t tb, int32_t mt, bool full,
                                               bool kSide = true)
    {
        if constexpr (std::is_same<Tk, half>::value) {  // cube is fp16-only
        const int32_t D = D_;
        const int64_t blkElems = static_cast<int64_t>(Bs_) * Hk_ * D;
        LocalTensor<half> dst = At<half>(kSide ? A_KRAW_ : A_VRAW_);
        // v5 Opt-1: interior tile (full == mt == T && every position valid) —
        // the DMA fills every row, so the zero-fill + its V_MTE2 WAR pair are
        // dead weight.  Ordering of the previous tile's MTE3 ustrip reads of
        // A_RAW_ before this MTE2 write is already guaranteed by the
        // MTE3_MTE1 pair before the previous fire + the trailing PIPE_ALLs.
        if (!full) {
            Duplicate(dst, static_cast<half>(0), T_ * D);
            // v7 B1r: PIPE_ALL RESTORED — b1 ladder showed partial-tile cases
            // (c27) go nondeterministic without it; the V_MTE2 pair alone did
            // not order the zero-fill against the MTE2 overwrite here.
            PipeBarrier<PIPE_ALL>();
            SetFlag<HardEvent::V_MTE2>(EV_VM2);
            WaitFlag<HardEvent::V_MTE2>(EV_VM2);
        }
        const uint16_t blkLen = static_cast<uint16_t>(D * 2 / 32);
        const uint16_t gap = static_cast<uint16_t>((Hk_ - 1) * D * 2 / 32);
        const bool flat = (Hk_ == 1);
        int32_t tt = tb;
        while (tt < tb + mt) {
            const int32_t j = tt / Bs_;
            const int32_t segEnd = (tb + mt) < (j + 1) * Bs_ ? (tb + mt) : (j + 1) * Bs_;
            const int32_t rows = segEnd - tt;
            const int64_t blk = offWin.GetValue(lead_ + j - jWin0);
            const int64_t srcBase = blk * blkElems +
                                    (static_cast<int64_t>(tt % Bs_) * Hk_ + hk) * D;
            if (flat) {
                DataCopy(dst[static_cast<int64_t>(tt - tb) * D], gm[srcBase],
                         DataCopyParams{1, static_cast<uint16_t>(rows * D * 2 / 32), 0, 0});
            } else {
                DataCopy(dst[static_cast<int64_t>(tt - tb) * D], gm[srcBase],
                         DataCopyParams{static_cast<uint16_t>(rows), blkLen, gap, 0});
            }
            tt = segEnd;
        }
        SetFlag<HardEvent::MTE2_MTE3>(EV_M2M3);
        }
    }
    __aicore__ inline void GatherTileCubeWait()
    {
        // v7 B1: Wait<M2M3> IS the directed MTE2->MTE3 sync; the first
        // A_RAW_ consumer is the MTE3 ustrip (covered). No V-side reader
        // exists before the next full drain — PIPE_ALL removed (both the
        // K-wait and V-wait call sites).
        WaitFlag<HardEvent::MTE2_MTE3>(EV_M2M3);
    }
    __aicore__ inline void GatherTileCube(GlobalTensor<Tk> &gm, int32_t hk,
                                          LocalTensor<int32_t> &offWin, int32_t jWin0,
                                          int32_t tb, int32_t mt, bool full)
    {
        GatherTileCubeIssue(gm, hk, offWin, jWin0, tb, mt, full);
        GatherTileCubeWait();
    }
```

V 提前发射与 `kvWin_` 下一 tile K 早发的完整原生段：

```cpp
        // v6 Phase-1 issue point: the QK fire section above is byte-identical
        // to v5 (fenced).  HERE the V-tile gather is enqueued (MTE2) so its
        // DMA hides under the de-fenced extraction/softmax/rescale window
        // below.  Nothing in the window touches A_RAW_ (softmax state lives
        // in arena B; extraction reads cBuf_) — the only consumer is the V
        // ustrip, guarded by the Wait at the V-staging section.
        if (dw_ && (leg_ & 8) == 0) {
            GatherTileCubeIssue(vcT_, hk, offWin, jWin0, tb, mt, full, /*kSide=*/false);
        }
        // v8 lever-2 (kvWin_ only): issue the NEXT tile's K gather right here,
        // back-to-back with the V gather.  The K window's only reader this
        // tile (the QK ustrip) drained at the retained post-fire PIPE_ALL
        // above (same law as the v6 Phase-2 tail position: full drain =>
        // MTE3 naturally empty, no M3M2 direction needed), and the separate
        // V window removes the shared-window WAR.  hasNext is kPre-gated
        // (ovl arm only) and the conditional-emission guard is unchanged
        // (#23 discipline: no dangling Set; the consuming head Wait always
        // runs).  The single-window form keeps the v6 tail issue below,
        // byte-exact.
        if (kvWin_ && hasNext) {
            GatherTileCubeIssue(kcT_, hk, offWin, jWin0, tbN, mtN, fullN, /*kSide=*/true);
        }
```
## 设计决策

- 选择单缓冲 deferred-wait，而不是增加 ring 槽或 parity：本例每个 `A_RAW_` 同时最多一个未完成装载，K/V 的首消费者位置明确，无需改变既有 UB carve。
- V 的 Issue 与 Wait 分离覆盖当前 tile 的独立计算窗口；K 的 Issue 与 Wait 分离覆盖 tile 边界。两者都使用同一个常量事件 ID `EV_M2M3`，但每次 Set 都有确定的后续 Wait，不并行复用该 ID。
- 尾部采用条件发射，而不是无条件预取后再清理：消费者不存在时根本不产生 Set，从控制流上消除泄漏。
- 保留同二进制串行臂，而不是只比较新旧二进制：可把二进制差异、输入差异和布局差异从 A/B 中排除。但同二进制**不等于单变量**——v6 主开关同时切换 DW 与 FE，其合并 A/B 不能归因单机制；复议以独立子开关 `PA_OVL_DW`/`PA_OVL_FE` 在同一二进制内补齐四臂单变量 A/B。
- 本卡只覆盖 Issue-ahead、consumer-side Wait、事件配对及其布局/精度约束；fence-elision（FE）机制及其收益属另一独立证据包 `pa37-fence-elision-inorder`，本卡只引用其单变量数字作对照，不把 FE 机制或收益归入本卡。
- 机制归因必须先列切换面全集再实验：单变量分解暴露出合并 A/B 结构性不可见的机制交互——c38 案栅栏在场时 DW 单机制为负（见「性能影响」），FE 打开后同一 DW 早发变为纯收益。复合开关归因在机制交互存在时不可靠。

## 系统信息

- toolchain：CANN 9.0.0，Ascend C / C++ host 扩展。
- SOC：Ascend310P3，dav-m200，8 个 fuse 核；实测使用 device 3。
- 目录：`workspace/light_port/bench4_37_paged_attention/`。
- 相关文件：`tx_kernel/op_kernel/pa_decode_310p.cpp`（gather、tile 调度、开关解码）、`tx_kernel/op_host/pa_host.cpp`（host 开关）、`v6_ab_one.py` 与 `v6_ab.sh`（位级/liveness 探针）。
- 复议单变量实验（2026-11-14）：`exp_singlevar_overlap/`——`singlevar_ext.so`（四臂同二进制，md5 `11538b8ae9a4b96f983d58538992e96e`）、`src_snapshot/`（拆分前后源码快照 `*.pre_singlevar` / `*.singlevar`）、`sv_ladder*.sh/.py`、`sv_perf_msprof.sh`、`sv_perf_interleave*.py/.sh`、`v8_canonical_ref.so`（在役 canonical 参照臂，实验全程未动在役 `.so` 字节）。实验结论、切换面清单与路由清单已固化进证据包 `performance/`（`singlevar_result.md`、`switch_surface.md`、`core_usage_list.md` 及 `sv_*` 产物，哈希绑定见 `bindings.json`）。

## 完整代码

上面的 gather 函数和调度段均逐字恢复自原生编辑事件。以下探针同样逐字恢复；worker 对输出原始字节计算 MD5，`serial` 与 `ovl` 加载同一个新 `.so`，`snap` 只作旧二进制交叉检查，`acc8` 在同进程连续调用以检查事件泄漏累积。

`v6_ab_one.py`：

```python
#!/usr/bin/env python3
"""v6 overlap A/B liveness worker (fresh process per run).

Usage: python3 v6_ab_one.py <case_idx> <arm> [nrep]
  arm = ovl   : new .so, PA_OVL=1 (overlap protocol; default arm)
        serial: new .so, PA_OVL=0 (in-binary serial arm = v5 fence form)
        snap   : v5_canonical_snapshot.so (pre-edit binary; cross-drift ref)
        acc8  : new .so, PA_OVL=1, nrep sequential calls in THIS process
                (token-leak accumulation detector — #23 mechanism probe)
  env PA_OVL is set INSIDE this process before the op call (host reads it
  per call).

Prints one JSON line: {arm, case, md5, per-rep md5s, wall}.
md5 is over the raw output bytes (dtype-agnostic, bitwise).
"""
import glob
import hashlib
import importlib.util
import json
import os
import sys
import time

import torch
import torch_npu  # noqa: F401

TASK = "/home/<user>/ascendc-kernelgen-data/npu_benchmark/level4/37_PagedAttention.py"
OP_DIR = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(OP_DIR, "tx_kernel", "build", "v5_canonical_snapshot.so")


def main():
    idx = int(sys.argv[1])
    arm = sys.argv[2]
    nrep = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    if arm == "serial":
        os.environ["PA_OVL"] = "0"
    else:
        os.environ["PA_OVL"] = "1"
    if arm == "acc8":
        nrep = 8

    so = SNAP if arm == "snap" else sorted(
        glob.glob(os.path.join(OP_DIR, "tx_kernel", "build",
                               "paged_attention_310p_ext*.so")))[0]
    torch.ops.load_library(so)
    op = torch.ops.npu.paged_attention_310p

    spec = importlib.util.spec_from_file_location("pa_task_v6ab", TASK)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    inputs = m.get_input_groups()[idx]
    dev = [x.to("npu") if isinstance(x, torch.Tensor) else x for x in inputs]

    md5s = []
    t0 = time.perf_counter()
    out = None
    for r in range(nrep):
        out = op(*dev)
        torch.npu.synchronize()
        b = out.contiguous().cpu().numpy().tobytes()
        md5s.append(hashlib.md5(b).hexdigest()[:10])
        if r == 0:
            o32 = out.to(torch.float32)
            finite = float(torch.isfinite(o32).float().mean())
            absmax = float(o32.abs().max()) if finite > 0 else -1.0
    wall = (time.perf_counter() - t0) * 1e3
    rec = {"arm": arm, "case": idx, "md5": md5s[0], "md5s": md5s,
           "finite": finite, "absmax": absmax, "wall_ms": wall}
    print(json.dumps(rec), flush=True)


if __name__ == "__main__":
    main()
```

`v6_ab.sh`：

```bash
#!/bin/bash
# v6 overlap liveness/numerics battery (4-arm, #23-revoked discipline).
# Arms: A ovl fresh x12 (c9,c13) x6 (c10,c25,c40); B serial x2 (c9,c13,c40);
#       C v5-snapshot x2 (c9,c13,c40); D acc8 same-process x8 (c9,c13).
# PASS = all md5s equal per case across arms A/B/C; no HANG/ERR anywhere.
W=/home/<user>/cannbot/plugins-community/ascendc-port-orchestrator/workspace/light_port/bench4_37_paged_attention
source /usr/local/Ascend/cann-9.0.0/set_env.sh
export ASCEND_RT_VISIBLE_DEVICES=3
OUT=$W/v6_ab_result.txt
: > $OUT
cd $W
run_one () {  # $1=arm $2=case $3=idx-tag $4=nrep
  r=$(timeout 240 python3 v6_ab_one.py "$2" "$1" "$4" 2>/tmp/v6_ab_err.txt | grep -E '^\{"arm"')
  if [ -n "$r" ]; then echo "$1 c$2 $3 PASS $r" >> $OUT
  else echo "$1 c$2 $3 HANG/ERR $(tail -1 /tmp/v6_ab_err.txt | head -c 150)" >> $OUT; fi
}
# Arm A
for i in $(seq 1 12); do run_one ovl 9 A$i 1; done
for i in $(seq 1 12); do run_one ovl 13 A$i 1; done
for c in 10 25 40; do for i in $(seq 1 6); do run_one ovl $c A$i 1; done; done
# Arm B
for c in 9 13 40; do for i in 1 2; do run_one serial $c B$i 1; done; done
# Arm C
for c in 9 13 40; do for i in 1 2; do run_one snap $c C$i 1; done; done
# Arm D
run_one acc8 9 D 8
run_one acc8 13 D 8
echo "=== md5 per case x arm ===" >> $OUT
grep -oE "(ovl|serial|snap|acc8) c[0-9]+ [A-D][0-9]* PASS .*md5\": \"[0-9a-f]+\"" $OUT \
  | sed -E 's/([a-z0-9]+) c([0-9]+).*md5\": "([0-9a-f]+).*/\1 c\2 \3/' | sort | uniq -c | sort -k2 >> $OUT
echo DONE >> $OUT
```

### 单变量四臂验证探针（2026-11-14 native artifacts）

以下脚本逐字来自产生 `sv_ladder_r3.txt` 与四份性能 JSON 的实验目录，仅将用户 home 路径替换为 `/home/<user>`。`sv_one.py` 提供 fresh-process/ref 臂，`sv_batch.py` 提供同 case 四臂位级比较；`sv_ladder2.sh r3` 是 r3 实际批量入口，`sv_ladder_cmp.py r3` 检查四臂完整性，缺臂不会判绿。

`sv_one.py`：

```python
#!/usr/bin/env python3
"""#37 single-var ladder worker (fresh process per run; model: v7_ab_one.py).

Usage: python3 sv_one.py <case_idx> <arm> [nrep]
  arm = dwfe  : singlevar .so, PA_OVL=1, DW=1, FE=1  (= v8 production form)
        dw    : singlevar .so, DW=1, FE=0            (deferred-wait only)
        fe    : singlevar .so, DW=0, FE=1            (fence-elision only)
        base  : singlevar .so, DW=0, FE=0            (= v5 window semantics)
        serial: singlevar .so, PA_OVL=0 (legacy master; must == base)
        ref   : v8_canonical_ref.so (untouched in-service binary, prod env)
Prints one JSON line: {arm, case, md5, per-rep md5s, finite, absmax, wall_ms}.
"""
import glob
import hashlib
import importlib.util
import json
import os
import sys
import time

import torch
import torch_npu  # noqa: F401

TASK = "/home/<user>/ascendc-kernelgen-data/npu_benchmark/level4/37_PagedAttention.py"
OP_DIR = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(OP_DIR, "v8_canonical_ref.so")

ARMS = {
    # arm: (env overrides)
    "dwfe":    {"PA_OVL": "1", "PA_OVL_DW": "1", "PA_OVL_FE": "1"},
    "dw":      {"PA_OVL": "1", "PA_OVL_DW": "1", "PA_OVL_FE": "0"},
    "fe":      {"PA_OVL": "1", "PA_OVL_DW": "0", "PA_OVL_FE": "1"},
    "base":    {"PA_OVL": "1", "PA_OVL_DW": "0", "PA_OVL_FE": "0"},
    "serial":  {"PA_OVL": "0"},
    "ref":     {},
}


def main():
    idx = int(sys.argv[1])
    arm = sys.argv[2]
    nrep = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    for k, v in ARMS[arm].items():
        os.environ[k] = v

    so = REF if arm == "ref" else sorted(
        glob.glob(os.path.join(OP_DIR, "..", "tx_kernel", "build",
                               "paged_attention_310p_ext*.so")))[0]
    torch.ops.load_library(so)
    op = torch.ops.npu.paged_attention_310p

    spec = importlib.util.spec_from_file_location("pa_task_sv", TASK)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    inputs = m.get_input_groups()[idx]
    dev = [x.to("npu") if isinstance(x, torch.Tensor) else x for x in inputs]

    md5s = []
    t0 = time.perf_counter()
    out = None
    finite = absmax = -1.0
    for r in range(nrep):
        out = op(*dev)
        torch.npu.synchronize()
        b = out.contiguous().cpu().numpy().tobytes()
        md5s.append(hashlib.md5(b).hexdigest()[:10])
        if r == 0:
            o32 = out.to(torch.float32)
            finite = float(torch.isfinite(o32).float().mean())
            absmax = float(o32.abs().max()) if finite > 0 else -1.0
    wall = (time.perf_counter() - t0) * 1e3
    rec = {"arm": arm, "case": idx, "md5": md5s[0], "md5s": md5s,
           "finite": finite, "absmax": absmax, "wall_ms": wall}
    print(json.dumps(rec), flush=True)


if __name__ == "__main__":
    main()
```

`sv_batch.py`：

```python
#!/usr/bin/env python3
"""#37 single-var md5 ladder, batched per case (fresh process per CASE).

In one process: all four arms x nrep (env flipped per call — host PaEnv reads
getenv at call time, verified) + optional legacy serial arm. Prints one JSON
line per (case, arm): {arm, case, md5, md5s, finite, absmax}.
Arms sharing one process is accepted because (a) each arm's reps must be
self-stable, (b) cross-arm equality is checked, (c) fresh-process spot runs
(sv_one.py) exist for c9 (all five arms) as anchor.
"""
import glob
import hashlib
import importlib.util
import json
import os
import sys

import torch
import torch_npu  # noqa: F401

TASK = "/home/<user>/ascendc-kernelgen-data/npu_benchmark/level4/37_PagedAttention.py"
OP_DIR = os.path.dirname(os.path.abspath(__file__))

ENV = {
    "dwfe":   {"PA_OVL": "1", "PA_OVL_DW": "1", "PA_OVL_FE": "1"},
    "dw":     {"PA_OVL": "1", "PA_OVL_DW": "1", "PA_OVL_FE": "0"},
    "fe":     {"PA_OVL": "1", "PA_OVL_DW": "0", "PA_OVL_FE": "1"},
    "base":   {"PA_OVL": "1", "PA_OVL_DW": "0", "PA_OVL_FE": "0"},
    "serial": {"PA_OVL": "0"},
}


def main():
    idx = int(sys.argv[1])
    nrep = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    with_serial = (len(sys.argv) > 3 and sys.argv[3] == "serial")
    so = sorted(glob.glob(os.path.join(OP_DIR, "..", "tx_kernel", "build",
                                       "paged_attention_310p_ext*.so")))[0]
    torch.ops.load_library(so)
    op = torch.ops.npu.paged_attention_310p
    spec = importlib.util.spec_from_file_location("pa_task_svb", TASK)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    inputs = m.get_input_groups()[idx]
    dev = [x.to("npu") if isinstance(x, torch.Tensor) else x for x in inputs]

    arms = ["dwfe", "dw", "fe", "base"] + (["serial"] if with_serial else [])
    for arm in arms:
        for k, v in ENV[arm].items():
            os.environ[k] = v
        md5s, finite, absmax = [], -1.0, -1.0
        for r in range(nrep):
            out = op(*dev)
            torch.npu.synchronize()
            b = out.contiguous().cpu().numpy().tobytes()
            md5s.append(hashlib.md5(b).hexdigest()[:10])
            if r == 0:
                o32 = out.to(torch.float32)
                finite = float(torch.isfinite(o32).float().mean())
                absmax = float(o32.abs().max()) if finite > 0 else -1.0
        print(json.dumps({"arm": arm, "case": idx, "md5": md5s[0],
                          "md5s": md5s, "finite": finite, "absmax": absmax}),
              flush=True)


if __name__ == "__main__":
    main()
```

`sv_ladder2.sh`：

```bash
#!/bin/bash
# #37 single-var md5 ladder (fast batched form): fresh process per CASE,
# all arms in-process. Criteria identical to sv_ladder_cmp.py.
set -u
source /usr/local/Ascend/cann-9.0.0/set_env.sh
export ASCEND_RT_VISIBLE_DEVICES=3
OP=/home/<user>/cannbot/plugins-community/ascendc-port-orchestrator/workspace/light_port/bench4_37_paged_attention
cd "$OP/exp_singlevar_overlap"
OUT=sv_ladder_${1:?tag}.txt
: > "$OUT"
run_case () {  # $1=case $2=nrep $3=serial(opt)
  timeout 300 python3 sv_batch.py "$1" "$2" "${3:-}" 2>sv_err.txt | grep -E '^\{"arm"' >> "$OUT" \
    || echo "c$1 HANG/ERR $(tail -1 sv_err.txt | head -c 200)" >> "$OUT"
}
# full matrix x2 (+legacy serial on fork/anchor representatives)
for c in 4 9 10 12 13 17 19 20 21 25 27 33 38 40 41 48; do run_case $c 2; done
for c in 9 13 40 12 19 38; do run_case $c 1 serial; done
# ref arm (untouched v8 canonical .so): only cases lacking a CANON md5 (17/20/21)
for c in 17 20 21; do
  r=$(timeout 240 python3 sv_one.py $c ref 2 2>sv_err.txt | grep -E '^\{"arm"') \
    && echo "$r" >> "$OUT" || echo "ref c$c HANG/ERR" >> "$OUT"
done
echo DONE >> "$OUT"
tail -3 "$OUT"
```

`sv_ladder_cmp.py`：

```python
#!/usr/bin/env python3
"""#37 single-var md5 ladder comparator.

Criteria:
  1. per case: md5 identical across ALL FOUR arms (dwfe/dw/fe/base) on the
     same singlevar binary — single-mechanism decomposition must be
     value-neutral (pure scheduling change).
  2. per (case,arm): x2rep self-stable.
  3. dwfe == ref (untouched v8 canonical binary, production envs).
  4. known canonical anchors (v8_ladder_l3/fork green run) match ref & dwfe.
  5. base == legacy serial arm (master switch equivalence).
Exit code = DRIFT_COUNT.
"""
import json
import re
import sys

W = "/home/<user>/cannbot/plugins-community/ascendc-port-orchestrator/workspace/light_port/bench4_37_paged_attention"
CANON = {  # v8-2c/5b green ladder md5s (themselves == v7 canonical / l3)
    4: "7e14f0079a", 8: "27effe1de5", 9: "8bcf011efb", 10: "478cfb1c7a",
    12: "f2788f3e1f", 13: "9c5da1ae4f", 14: "41a45bf9a2", 16: "3c97feb984",
    19: "72070046d8", 23: "4bcd65f099", 25: "906f592ccc", 27: "fa7897e0ab",
    29: "ebe5de1da1", 33: "ab1048c797", 38: "030f4b2194", 39: "19028322a9",
    40: "10b2effa90", 41: "8d28206fb2",  # v8-2c canonical (v8-9 verified = v7 snapshot; l3-era 69e95533aa was the 2b form), 42: "036928bacd", 44: "7ab964bd9e",
    48: "c474d336ea",
}
ARMS = ["dwfe", "dw", "fe", "base"]

tag = sys.argv[1]
recs = {}
for ln in open(f"{W}/exp_singlevar_overlap/sv_ladder_{tag}.txt"):
    ln = ln.strip()
    m = re.match(r"(\S+) c(\d+) (\{.*\})", ln)
    if m:
        arm, cid, rec = m.group(1), int(m.group(2)), json.loads(m.group(3))
    elif ln.startswith("{"):
        rec = json.loads(ln)
        arm, cid = rec.get("arm"), int(rec.get("case", -1))
    else:
        continue
    recs.setdefault(cid, {})[arm] = rec

drift = 0
print("case | ref      | dwfe     | dw       | fe       | base     | serial   | verdict")
for cid in sorted(recs):
    r = recs[cid]
    row = {a: r.get(a, {}).get("md5", "----") for a in ["ref"] + ARMS + ["serial"]}
    unstable = [a for a in r if len(set(r[a].get("md5s", []))) != 1]
    arms_md5 = [r.get(a, {}).get("md5") for a in ARMS if a in r]
    cross = len(set(arms_md5)) == 1 if len(arms_md5) == 4 else False
    ref_eq = (r["ref"].get("md5") == arms_md5[0]) if (cross and "ref" in r) else None
    canon_ok = None
    if cid in CANON:
        # dwfe arm (singlevar binary, production envs) must equal the
        # canonical md5; ref (untouched .so) equality additionally proven
        # where the ref arm ran (17/20/21).
        canon_ok = ("dwfe" in r and r["dwfe"]["md5"] == CANON[cid])
    serial_eq = True
    if "serial" in r and "base" in r:
        serial_eq = r["serial"]["md5"] == r["base"]["md5"]
    finite_bad = [a for a in r if abs(float(r[a].get("finite", -1)) - 1.0) > 2**-22]
    # finite is REPORT-ONLY: identical md5 across arms (+ref where present)
    # proves byte-equality with the in-service output; finite delta is the
    # documented mean()-ulp artifact (v8-2 OL-321, seen 1+-2^-23 .. 1.3e-6).
    ok = cross and (ref_eq is not False) and serial_eq and not unstable
    if canon_ok is not None:
        ok = ok and canon_ok
    drift += 0 if ok else 1
    notes = []
    if unstable:
        notes.append(f"UNSTABLE:{unstable}")
    if not cross:
        notes.append("CROSS-ARM-DIFF")
    if ref_eq is False:
        notes.append("REF-DIFF")
    if canon_ok is False:
        notes.append(f"CANON-DIFF(exp {CANON[cid]})")
    if not serial_eq:
        notes.append("SERIAL!=BASE")
    if finite_bad:
        notes.append("FINITE")
    print(f"c{cid:<3} | {row['ref']} | {row['dwfe']} | {row['dw']} | "
          f"{row['fe']} | {row['base']} | {row['serial']:8} | "
          f"{'OK' if ok else 'DRIFT'} {' '.join(notes)}")
print(f"DRIFT_COUNT={drift}")
sys.exit(1 if drift else 0)
```

性能采集使用同一二进制的四个环境组合。下面是 `sv_perf_msprof.sh` 从 `set -u` 到 canonical 恢复的连续完整采集单元；已排除文件头中与实际 JSON 不符的 R5 注释和末尾不采用的非标准聚合。四份输出 JSON 均明确记录 `warmup=3`、`repeats=1`。

```bash
set -u
source /usr/local/Ascend/cann-9.0.0/set_env.sh
export ASCEND_RT_VISIBLE_DEVICES=3
OP=/home/<user>/cannbot/plugins-community/ascendc-port-orchestrator/workspace/light_port/bench4_37_paged_attention
SCRIPT=/home/<user>/cannbot-skills-310p-pr/ops/ops-profiling/scripts/msprof_profile_run.sh
cd "$OP"
CS=${CS:-"10,12,13,17,19,20,21,33,38,40"}
E=$OP/exp_singlevar_overlap
cp -p "$E/performance.json.canonical_v8_backup" /tmp/sv_perf_backup.json
quiet_wait () {  # co-tenant admission: op95 (perf_profiler_single / device_exec /
  # run_perf_*) must be absent 30s consecutive before each arm claims the device
  local stable=0
  while [ $stable -lt 30 ]; do
    if ps aux | grep -E "95_SKAttention" | grep -vE "grep|bash -c" | grep -qE "perf_profiler|device_exec|run_perf"; then
      stable=0; sleep 10
    else
      stable=$((stable + 10)); sleep 10
    fi
  done
  echo "=== quiet window confirmed $(date '+%F %T')"
}
arm_run () {  # $1=tag $2=dw $3=fe
  quiet_wait
  echo "=== SV arm $1 START $(date '+%F %T')"
  PA_OVL=1 PA_OVL_DW=$2 PA_OVL_FE=$3 \
    timeout --foreground --kill-after=5m 3600s bash "$SCRIPT" \
    --quick --output-dir="$OP" --device=3 --cases="$CS" \
    > "$E/msprof_sv_$1.log" 2>&1
  rc=$?
  cp -p performance.json "$E/sv_perf_$1.json"
  cp -p performance.log "$E/sv_perf_$1.log.raw" 2>/dev/null
  echo "=== SV arm $1 END rc=$rc"
}
arm_run dwfe 1 1
arm_run base 0 0
arm_run dw   1 0
arm_run fe   0 1

# restore canonical root artifacts
cp -p "$E/performance.json.canonical_v8_backup" performance.json
cp -p "$E/performance.log.canonical_v8_backup" performance.log 2>/dev/null || true
```

复跑入口：

```bash
bash sv_ladder2.sh r3
python3 sv_ladder_cmp.py r3
bash sv_perf_msprof.sh
```

## 性能影响

本卡机制 = deferred-wait（DW）。结论以复议单变量分解为准（2026-11-14 实验，2026-11-16 入卡；证据文件见证据包 `pa37-deferred-wait-overlap/performance/`：`singlevar_result.md`、`switch_surface.md`、`sv_perf_base.json`、`sv_perf_dw.json`、`sv_perf_fe.json`、`sv_perf_dwfe.json`、`sv_perf_interleave_i1.txt`、`sv_ladder_r3.cmp.txt`、`core_usage_list.md`）。

实验形态：同一二进制 `singlevar_ext.so`（md5 `11538b8ae9a4b96f983d58538992e96e`）内以独立子开关切四臂 base(DW=0,FE=0) / dw(1,0) / fe(0,1) / dwfe(1,1)；正确性判据 = 16 案 × 4 臂输出 md5 全位级相同（`sv_ladder_r3.cmp.txt`，DRIFT_COUNT=0，含 dwfe 对在役 canonical 的直证与 base 对 legacy 串行臂的等价）；性能主口径 = 官方 msprof quick（W3/R1 solo，四份 performance JSON 均记录 `warmup=3`、`repeats=1`）10 案，另以同进程交错计时（`sv_perf_interleave_i1.txt`）交叉验证。以下全部为相对量，参照臂 = 同二进制 base 臂（DW=FE 全关的 v5 原位 issue+wait 串行形态）；无绝对单跑值。

- **DW（deferred-wait，本卡机制）单机制 = −5.5% ~ +11.2%**：重多 tile T=256 单窗案兑现跨 tile K 预取约 +9~11%；kvWin 分窗案 c38 出现 **−5.5% 负格**——窗内 `PIPE_ALL` 栅栏在场时，issue-ahead DMA 使每个排干点都要等到 MTE2，发射提前反而撞上栅栏排干。该机制交互在合并 A/B 中结构性不可见，是单变量拆分必要性的直接证据。
- **FE（fence-elision）单机制 = +6.6% ~ +16.4%**（9/10 案 ≥ +11%，主单机制）：FE 机制与收益属另一独立证据包 `pa37-fence-elision-inorder`，本卡只引用该数字作对照，不将其归入本卡。
- **DW+FE 合并 = +16.6% ~ +33.4%**；交错口径同向互证。逐案交互方向和幅度并不一致，不把合并降幅拆成两个单机制降幅的代数和。
- **原 0.739–0.939 的重释**：该数字只重释为 **v6 自身的 DW+FE 合并机制效应**，不是 deferred-wait 单机制收益。本实验是 v8 形态上的同族独立观测，扩展了 `kvWin_` 分窗和早发路径；v6/v8 不主张逐点切换面或数值等价，绝对比值不可跨二进制直比。

（来源平台：Ascend310P3，融合 AI Core Cube 路径；证据等级：tool_observed。以上均为本算子、本测量集内的成对相对结果，不构成其他算子的预期收益。）

## 预防

1. 先列出共享缓冲的所有读者/写者；只有上一个读者已排干、窗口内无同缓冲访问、首个后续消费者唯一时，才能复用单缓冲。
2. 把每个 Set 映射到同 launch 内确定执行的 Wait；尾 tile、ablation 和 early-exit 分支必须共同审计。
3. 下一 tile 的 K 发射不得移到最后 PV fire 的既有消费同步之前，否则失去 `A_RAW_` 的 WAR 保证。
4. off-switch 必须回到连续 Issue/Wait，并使用同一个 `.so`；不能只比较不同构建。
5. 每次改动后同时做 fresh-process、多轮同进程、串行臂位级对比和官方精度/确定性检查。
6. 机制归因前先列切换面全集：把一个开关触碰的全部代码点逐点列清单（本例 31 点 = DW 8 语义块 + FE 20 栅栏位 + 3 事件对位，见 `performance/switch_surface.md`）；开关覆盖多于一个机制面时，必须先拆彼此独立的子开关、再做同二进制四臂单变量 A/B，才能把收益归因到单机制。

## 验证信号

以下来自本次 PagedAttention 重叠实现的构建、同二进制 A/B、fresh/repeated-launch 探针、完整回归，以及复议单变量四臂阶梯与执行核路由枚举。

- 构建输出包含 `[100%] Built target paged_attention_310p_ext`（来源平台：Ascend310P3；证据等级：tool_observed）。
- 四臂电池记录 56 个 PASS、0 个 HANG/ERR；相同输入下 `ovl == serial == snapshot` 的 MD5 汇总逐 case 一致（来源平台：Ascend310P3；证据等级：tool_observed）。
- 两个 repeated-launch 探针各自在同一进程连续 8 次得到相同 MD5，且输出 finite=1.0（来源平台：Ascend310P3；证据等级：tool_observed）。
- 官方精度回归 `verify ok: True n_ok: 50 / 50`；三次调用位级确定性 `n_det3: 50`、`all_det3: True`、`nondet_cases: []`（来源平台：Ascend310P3；证据等级：tool_observed）。
- 复议单变量阶梯（`sv_ladder_r3.cmp.txt`，DRIFT_COUNT=0）：16 案 × 4 臂（base/dw/fe/dwfe）输出 md5 逐位相同；dwfe 臂与在役 v8 canonical 参照臂逐位相符（13/16 案对历史绿灯锚 + 3 案无锚者以未动在役 `.so` 直证），base 臂与 `PA_OVL=0` legacy 串行臂等价（6 案）（来源平台：Ascend310P3；证据等级：tool_observed）。
- 执行核路由清单（`core_usage_list.md`，v8-2c host 门控镜像枚举 50/50 全集）：单变量 perf 10 案全部路由 cube 线（融合 AI Core Mmad 路径）；32/50 案 cube 线、18/50 案 vec 线，vec 案 c25 的四臂 md5 恒等佐证 `PA_OVL`/`PA_OVL_DW`/`PA_OVL_FE` 三位在 vec 线结构性惰性（来源平台：Ascend310P3；证据等级：tool_observed）。
- 同二进制四臂单变量相对收益与合并口径见「性能影响」（来源平台：Ascend310P3；证据等级：tool_observed）。

原生 MD5 汇总输出：

```text
56
0
=== md5 per case x arm ===
      1 acc8 c13 8401bf40fe
      1 acc8 c9 72acab4f71
      6 ovl c10 478cfb1c7a
     12 ovl c13 8401bf40fe
      6 ovl c25 bf876b809c
      6 ovl c40 10b2effa90
     12 ovl c9 72acab4f71
      2 serial c13 8401bf40fe
      2 serial c40 10b2effa90
      2 serial c9 72acab4f71
      2 snap c13 8401bf40fe
      2 snap c40 10b2effa90
      2 snap c9 72acab4f71
DONE
```

原生精度与确定性输出：

```text
verify ok: True n_ok: 50 / 50
det3: {'n_cases': 50, 'n_det3': 50, 'all_det3': True, 'nondet_cases': []}
```

## 失效边界

- 单缓冲最多容纳一个 outstanding gather；若需要多个未完成装载，必须重新设计缓冲所有权和事件 ID，不能复制本卡的单 ID 配对方案。
- `A_RAW_` 布局、arena 划分和既有同步点均未改变；任何布局变更都要重新证明 WAR 与首消费者位置。
- 位级相同只在本轨迹的串行/重叠臂与所测输入上成立，不表示改变累划分、数据类型或布局后仍然位级相同。
- **执行核与版本边界（官方原样）**：固定 revision b31f8bda 的 `SetFlag_WaitFlag_ISASI.md` 产品支持情况为「Atlas推理系列产品AI Core：支持」「Atlas推理系列产品Vector Core：不支持」，并注明「该接口标注为ISASI类别，不能保证跨硬件版本兼容」。本卡全部实测在 310P 融合 AI Core Cube 路径（见「适用场景」执行核边界与 `core_usage_list.md`），**不得由 fuse 核实测外推 Vector Core**；跨硬件版本复用前必须按官方文档重核语义。
- **路由历史差异（复跑须知）**：v6 quick A/B 的 10 案当时全部路由 cube 线，其中 c25/c44 两案在现役 host 路由（Opt-3 之后）已被移回 vec 线——对该两案，今天的 `PA_OVL`/`PA_OVL_DW`/`PA_OVL_FE` 位无机制作用（结构性惰性）；复跑对照须按 `core_usage_list.md` 的现役路由表选案。
- **DW 单机制负格**：窗内 `PIPE_ALL` 栅栏在场时 deferred-wait 单独可能负收益（c38 DW-only −5.5%，见「性能影响」）；迁移本配方前先确认目标窗口的栅栏面状态，栅栏不可去除时须与 fence-elision 一并评估，不能假设 DW 单独总是收益。
- 其他平台未验证；不要把 `310p` 的实测结论直接写成平台通用结论。
- 未决项：迁移到其他算子时，需先恢复其原生缓冲访问图和完整分支配对，再做同二进制位级/liveness 验证；未尝试自动改写。

## 坏实践

- 在 gather 内连续 `SetFlag`/`WaitFlag`，却把后续独立计算称为重叠窗口：等待已经发生在消费点前，不能隐藏 DMA。
- 尾 tile 无条件发射下一次 K gather：不存在对应的下一 tile Wait，会破坏事件配平。
- 为了重叠直接增加 ring/parity 或搬动 UB 槽位：本例没有必要，还会引入额外布局风险。
- 用不同二进制、不同输入或仅 tolerance PASS 替代同二进制 MD5 对照：无法分离实现漂移与调度变化。
- 用复合开关做机制归因 A/B：一个开关同时切换两个机制面时，测得的只是合并效应，且机制交互（负格、超线性）结构性不可见——本轨迹 v6 主开关 `PA_OVL` 即此例（0.739–0.939 曾被误读为 deferred-wait 单机制收益）。先拆彼此独立的子开关，再补同二进制四臂单变量 A/B。

## 误诊

- “单缓冲必然不能重叠”不成立；限制来自同一地址的 RAW/WAR 所有权，而不是必须双缓冲。只要前读者已排干、后写者提前发射、首消费者在 Wait 后才读，单缓冲也能重叠。
- “所有同步优化都可归因于 deferred-wait”不成立。单变量分解证实：fence-elision 才是较大单机制（+6.6%~+16.4%，属独立证据包 `pa37-fence-elision-inorder`），deferred-wait 单机制为 −5.5%~+11.2% 且含栅栏在场负格；本卡不把 FE 机制或收益混入 deferred-wait 结论。
- “合并 A/B 的比值可以按机制直觉拆开解释”不成立。两机制的逐案交互方向和幅度不一致，c38 负格仅在单变量格中可见；机制归因必须来自独立开关的单变量 A/B，不能来自合并数字的反推，也不把合并降幅拆成两个单机制降幅的代数和。
