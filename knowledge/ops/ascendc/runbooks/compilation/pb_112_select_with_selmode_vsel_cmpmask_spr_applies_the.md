---
type: Runbook
title: "dav-m200 Select 的 64 元素周期掩码"
description: "dav-m200 上 Select(SELMODE::VSEL_CMPMASK_SPR) 的掩码按 64 元素周期重复——count>64 时 64 位后的比较结果错位"
tags: [task.debugging, topic.compilation, topic.implementation.masking]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: '2026-11-18T15:13:09Z'
platforms: ["310p"]
aliases: ["PB-112"]
---

# dav-m200 Select 的 64 元素周期掩码

**PB-112** — `Select` with `SELMODE::VSEL_CMPMASK_SPR` applies the compare mask with PERIOD 64 elements for count > 64 on dav-m200 (Level-2 count impl does `set_cmpmask` once + single `vsel` under `SetMaskCount`; the cmpmask SPR does NOT advance per 64-element repeat) — any `Compares`+`Select` pair at tile counts > 64 silently computes garbage. Proven by on-device stage-dump bisect (period-64 simulation match=1.0000). Mitigation: mask-free arithmetic chain (CAND-M200-CANCELLATION-FREE-ARITHMETIC-SELECT) or Gather-select (CAND-DAV-M200-GATHER-SELECT); never stop at "platform limitation" — bisect. gelu 310p 2026-08-12 (29/29 T1, det 29/29). Cross-ref [`PB-105`](pb_105_datacopypad_datacopyextparams_are_not_supported.md)/[`PB-108`](pb_108_duplicate_uint8_t_is_rejected_on_dav_m200_sdk_dt.md)/[`PB-113`](pb_113_shiftleft_shiftright_are_not_supported_on_dav_m2.md), [`OL-80`](../precision/ol_80_api_existence_must_be_looked_up_in_the_catalog_nev.md). [dav-m200/Ascend310P3, vector-compute, porting]

`applies_to: soc=Ascend310P3 (dav-m200, __CCE_AICORE__=200); cann=9.0.0; bisheng=n/a (SDK impl defect); op_class=all`
`verified_on: soc=Ascend310P3; cann=9.0.0 (gelu 310p, 2026-08-12 — on-device stage-dump bisect)`
`unverified_on: soc=Ascend310B, Ascend910, Ascend950PR (cmpmask SPR advance is a per-SoC impl detail — other SoCs' Select paths are separate code; OL-105's ShiftLeft/Select suspicions were 351x-side hypotheses, not this)`

- **Severity**: HIGH — compiles clean, runs without error, and silently produces wrong values for every element i ≥ 64 of a Compare/Select tile.
- **Symptom**: a `Compares`/`Select` pair (Level-2 count form) produces outputs as if the compare mask REPEATED every 64 elements — element i≥64 is selected by mask bit i%64.
- **Mechanism**: the dav-m200 Level-2 count impl (`VselImpl` in CANN 安装树内 impl/dav_m200/kernel_operator_vec_cmpsel_impl.h) does `set_cmpmask(sel)` ONCE, then a single `vsel(..., repeatTime=1, ...)` under `SetMaskCount(0, count)`. On device the cmpmask SPR does NOT advance per 64-element repeat, so the mask applies with period 64. Verified by stage-dump bisect (13 stages, one extra build cycle): a mask-reuse-period-64 simulation matched the observed outputs with match=1.0000.
- **Mitigation (preference order)**: (1) eliminate Compare/Select on dav-m200 entirely — mask-free arithmetic chain (clamp tail-kill + arithmetic sign blend; see CAND-M200-CANCELLATION-FREE-ARITHMETIC-SELECT) or Gather-based select (CAND-DAV-M200-GATHER-SELECT); (2) if a Select is unavoidable, keep count ≤ 64 per call.
- **Triage note**: do NOT declare "platform limitation" and stop at the first Select-based failure — the period-64 signature is provable on-device with a stage-dump bisect (dump intermediates per stage, simulate candidate mask semantics against the dumps) in one extra build cycle.
- **Evidence**: gelu 310p (2026-08-12, port_a3_to_a5 TARGET=310p) — failures_ledger precision iter 2: max_abs_diff_large from period-64 mask reuse; root-caused by the on-device stage-dump bisect (period-64 simulation match=1.0000), fixed by deleting Compare/Select entirely → 29/29 Tier-1 PASS, det 29/29 bit-identical. Kernel anchor `代码片段 gelu/gelu_kernel.h.snippet.h（见文末）` (workspace scratch, gitignored).
- **Other instances (predicted)**: any dav-m200 kernel using `Compares`/`CompareScalar` + `Select` at tile counts > 64 — sign blends, clamp-via-select, predicate masks (VSEL_CMPMASK_SPR is the default cmpmask path). Cross-ref [`PB-105`](pb_105_datacopypad_datacopyextparams_are_not_supported.md)/[`PB-108`](pb_108_duplicate_uint8_t_is_rejected_on_dav_m200_sdk_dt.md)/[`PB-113`](pb_113_shiftleft_shiftright_are_not_supported_on_dav_m2.md) (the dav-m200 missing/broken-API class — grep the per-SoC impl header per [`OL-80`](../precision/ol_80_api_existence_must_be_looked_up_in_the_catalog_nev.md) before using a new API), CAND-DAV-M200-GATHER-SELECT, CAND-M200-CANCELLATION-FREE-ARITHMETIC-SELECT.

## 内嵌代码片段

### gelu/gelu_kernel.h.snippet.h

```cpp
            uint32_t chunks = chunksLeft > TILE_CHUNKS ? TILE_CHUNKS : static_cast<uint32_t>(chunksLeft);
            uint32_t num = chunks * CHUNK_ELEMS;
            CopyIn(offset, num);
            Compute(num);
            CopyOut(offset, num);
            offset += num;
            chunksLeft -= chunks;
        // R(z): Horner in u = min(z, ZMAX)*U_SCALE - 1 (domain-clamped so the
        // poly never extrapolates: R(ZMAX) is bounded and f below kills the tail)
        Mins(tC, tA, ZMAX_F, num);
        Muls(tC, tC, U_SCALE, num);
        Adds(tC, tC, -1.0f, num);                        // u
        Duplicate(tD, R_COEF[18], num);
        for (int k = 17; k >= 0; --k) {
```

## 补充证据（2026-10-10 合并自 `dav_m200_vsel_cmpmask_spr_period_64.md`）

> 原卡已按社区去重要求合并入本卡并删除；以下为该卡正文全文（verbatim）。

## PB-112 — PB-112: A5Ops additive extension


## 适用场景

- 适用平台与范围：soc=Ascend310P3（dav-m200，__CCE_AICORE__=200）；CANN 9.0.0；op_class=all（SDK 实现缺陷）。
- 验证来源：soc=Ascend310P3；CANN 9.0.0（gelu 310p，2026-08-12 — on-device 分阶段转储二分）。

**PB-112** — `Select` with `SELMODE::VSEL_CMPMASK_SPR` applies the compare mask with PERIOD 64 elements for count > 64 on dav-m200 (Level-2 count impl does `set_cmpmask` once + single `vsel` under `SetMaskCount`; the cmpmask SPR does NOT advance per 64-element repeat) — any `Compares`+`Select` pair at tile counts > 64 silently computes garbage. Proven by on-device stage-dump bisect (period-64 simulation match=1.0000). Mitigation: mask-free arithmetic chain (CAND-M200-CANCELLATION-FREE-ARITHMETIC-SELECT) or Gather-select (CAND-DAV-M200-GATHER-SELECT); never stop at "platform limitation" — bisect. gelu 310p 2026-08-12 (29/29 T1, det 29/29). Cross-ref [PB-105](dav_m200_datacopypad_unsupported_both_directions.md)/[PB-108](dav_m200_duplicate_uint8_rejected.md)/[PB-113](dav_m200_shiftleft_shiftright_silent_noop.md), [OL-80](../precision/ol_80_api_existence_must_be_looked_up_in_the_catalog_nev.md). [dav-m200/Ascend310P3, vector-compute, porting]

- Former A5Ops ID: `PB-112`
- Fusion disposition: `additive_new`

`applies_to: soc=Ascend310P3 (dav-m200, __CCE_AICORE__=200); cann=9.0.0; bisheng=n/a (SDK impl defect); op_class=all`
`verified_on: soc=Ascend310P3; cann=9.0.0 (gelu 310p, 2026-08-12 — on-device stage-dump bisect)`
`unverified_on: soc=Ascend310B, Ascend910, Ascend950PR (cmpmask SPR advance is a per-SoC impl detail — other SoCs' Select paths are separate code; OL-105's ShiftLeft/Select suspicions were 351x-side hypotheses, not this)`

- **Severity**: HIGH — compiles clean, runs without error, and silently produces wrong values for every element i ≥ 64 of a Compare/Select tile.
- **Symptom**: a `Compares`/`Select` pair (Level-2 count form) produces outputs as if the compare mask REPEATED every 64 elements — element i≥64 is selected by mask bit i%64.
- **Mechanism**: the dav-m200 Level-2 count impl (`VselImpl` in CANN 安装树内 impl/dav_m200/kernel_operator_vec_cmpsel_impl.h) does `set_cmpmask(sel)` ONCE, then a single `vsel(..., repeatTime=1, ...)` under `SetMaskCount(0, count)`. On device the cmpmask SPR does NOT advance per 64-element repeat, so the mask applies with period 64. Verified by stage-dump bisect (13 stages, one extra build cycle): a mask-reuse-period-64 simulation matched the observed outputs with match=1.0000.
- **Mitigation (preference order)**: (1) eliminate Compare/Select on dav-m200 entirely — mask-free arithmetic chain (clamp tail-kill + arithmetic sign blend; see CAND-M200-CANCELLATION-FREE-ARITHMETIC-SELECT) or Gather-based select (CAND-DAV-M200-GATHER-SELECT); (2) if a Select is unavoidable, keep count ≤ 64 per call.
- **Triage note**: do NOT declare "platform limitation" and stop at the first Select-based failure — the period-64 signature is provable on-device with a stage-dump bisect (dump intermediates per stage, simulate candidate mask semantics against the dumps) in one extra build cycle.
- **Evidence**: gelu 310p (2026-08-12, port_a3_to_a5 TARGET=310p) — failures_ledger precision iter 2: max_abs_diff_large from period-64 mask reuse; root-caused by the on-device stage-dump bisect (period-64 simulation match=1.0000), fixed by deleting Compare/Select entirely → 29/29 Tier-1 PASS, det 29/29 bit-identical. Kernel anchor 内部路径（不公开）workspace/gelu/kernel/gelu_kernel.h:149 (workspace scratch, gitignored).
- **Other instances (predicted)**: any dav-m200 kernel using `Compares`/`CompareScalar` + `Select` at tile counts > 64 — sign blends, clamp-via-select, predicate masks (VSEL_CMPMASK_SPR is the default cmpmask path). Cross-ref [PB-105](dav_m200_datacopypad_unsupported_both_directions.md)/[PB-108](dav_m200_duplicate_uint8_rejected.md)/[PB-113](dav_m200_shiftleft_shiftright_silent_noop.md) (the dav-m200 missing/broken-API class — grep the per-SoC impl header per OL-80 before using a new API), CAND-DAV-M200-GATHER-SELECT, CAND-M200-CANCELLATION-FREE-ARITHMETIC-SELECT.

## 310P 实测补充：K=2^60 的 Min/Max 免掩码门

### 适用场景
- 工程形态：dav-m200 大 count 向量的上下界布尔门，softplus/clamp 前的 gate。
- API 路径：`Muls/Adds/Mins/Maxs`、K=2^60、边界 nextafter 探针。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / NpuArch 2002），CANN 9.0.0；frontmatter 仅登记 `310p`。
- 适用粒度：`operator_family`。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：lo/hi 非有限值和不同浮点语义未验证；K 必须能在目标 dtype 精确表示。

### 现象
Mamba2Bwd 需要按 `lo≤sp≤hi` 生成 0/1 门，但目标平台的 Compare/Select 大 count 路径有周期掩码风险。直接改成算术门后，CPU 全电池与设备边界探针均与布尔参考一致。

### 根因
对大正数 K，`(hi-sp)*K+1` 与 `(sp-lo)*K+1` 在边界两侧分别落入可饱和的负/正区间，再用 `min(1,max(0,x))` 可得到无掩码的 0/1 门。K=2^60 在 fp32 中精确，避免一般大常数引入额外舍入。

### 系统信息
CANN 9.0.0 / Ascend310P3；实现与验证在 `mamba2_probe.cpp::Process` 的 P2 段，CPU 原型另做全电池布尔对拍。

### 完整代码
以下完整 `Process` 逐字来自终版探针；P2 的 gate 段为可复用实现，其他段是同进程对照环境，不应删去后改变分配相位。

```cpp
__aicore__ inline void Process()
    {
        LocalTensor<float> pan = At<float>(oA_);
        LocalTensor<float> vB = At<float>(oB_);
        LocalTensor<float> vC = At<float>(oC_);
        LocalTensor<float> mD = At<float>(oD_);
        LocalTensor<float> vE = At<float>(oE_);
        LocalTensor<float> mF = At<float>(oF_);
        LocalTensor<float> vG = At<float>(oG_);
        LocalTensor<float> vH = At<float>(oH_);
        LocalTensor<float> scr = At<float>(oH_ + 16 * 4);
        LocalTensor<float> vI = At<float>(oI_);
        LocalTensor<float> sJ = At<float>(oJ_);
        LocalTensor<float> tP = At<float>(oT_);

        // ---- P1: zero-once panel, then strided [8,24] -> [8,64] load ----
        Duplicate(pan, 0.0f, 8 * 64);
        PipeBarrier<PIPE_ALL>();
        DataCopy(pan, inGm_[0],
                 DataCopyParams{8, 3, 0, 5});   // 8 rows x 24 floats, dst skip 5 blocks
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[0], pan, DataCopyParams{1, 512, 0, 0});
        PipeBarrier<PIPE_ALL>();

        // ---- P2: gate chain on in[512..527] (lo=0, hi=1) ----
        DataCopy(vB, inGm_[512], DataCopyParams{1, 2, 0, 0});
        PipeBarrier<PIPE_ALL>();
        const float K = 1152921504606846976.0f;
        Muls(vC, vB, -1.0f, 16);        // (hi - sp) via neg + add hi
        PipeBarrier<PIPE_ALL>();
        Adds(vC, vC, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Muls(vC, vC, K, 16);
        PipeBarrier<PIPE_ALL>();
        Adds(vC, vC, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Mins(vC, vC, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Maxs(vC, vC, 0.0f, 16);         // vC = gate_hi
        PipeBarrier<PIPE_ALL>();
        Muls(vB, vB, K, 16);            // (sp - lo) * K, lo = 0
        PipeBarrier<PIPE_ALL>();
        Adds(vB, vB, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Mins(vB, vB, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Maxs(vB, vB, 0.0f, 16);         // vB = gate_lo
        PipeBarrier<PIPE_ALL>();
        Mul(vC, vC, vB, 16);            // gate
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[512], vC, DataCopyParams{1, 2, 0, 0});
        PipeBarrier<PIPE_ALL>();

        // ---- P3: sigmoid chain on in[528..543] ----
        DataCopy(vB, inGm_[528], DataCopyParams{1, 2, 0, 0});
        PipeBarrier<PIPE_ALL>();
        Muls(vB, vB, -1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Exp(vB, vB, 16);
        PipeBarrier<PIPE_ALL>();
        Adds(vB, vB, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Duplicate(vC, 1.0f, 16);
        PipeBarrier<PIPE_ALL>();
        Div(vC, vC, vB, 16);
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[528], vC, DataCopyParams{1, 2, 0, 0});
        PipeBarrier<PIPE_ALL>();

        // ---- P4 experiments (isolate Duplicate/Axpy behavior) ----
        DataCopy(mD, inGm_[600], DataCopyParams{1, 64, 0, 0});
        PipeBarrier<PIPE_ALL>();
        // E1: Duplicate(0,64) only -> out[544..608)
        Duplicate(vE, 0.0f, 64);
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[544], vE, DataCopyParams{1, 8, 0, 0});
        PipeBarrier<PIPE_ALL>();
        // E2: single Axpy count=64 (row0, coeff 1) -> out[1024..1088)
        Axpy(vE[0], mD[0], 1.0f, 64);
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[1024], vE, DataCopyParams{1, 8, 0, 0});
        PipeBarrier<PIPE_ALL>();
        // E3: chained second Axpy count=64 (row1, coeff 2) -> out[1536..1600)
        Axpy(vE[0], mD[64], 2.0f, 64);
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[1536], vE, DataCopyParams{1, 8, 0, 0});
        PipeBarrier<PIPE_ALL>();
        // E4: 32-wide chunked Axpy accumulation, 8 rows -> out[620..684)
        Duplicate(vE, 0.0f, 64);
        PipeBarrier<PIPE_ALL>();
        for (int32_t p = 0; p < 8; ++p) {
            for (int32_t o = 0; o < 64; o += 32) {
                Axpy(vE[o], mD[p * 64 + o], static_cast<float>(p + 1), 32);
            }
            PipeBarrier<PIPE_ALL>();
        }
        DataCopy(outGm_[620], vE, DataCopyParams{1, 8, 0, 0});
        // E5: point-of-use form — FRESH MTE2 coeff-row reload per iteration
        // + GetValue anchor (gdn2-fsub-loop-single-storm-inert card's proven
        // reset: a semaphored MTE2 load resets the pipe after a V storm;
        // bare anchored loops stay inert in this synthetic context — the
        // MAIN kernel's Axpy loops ride the per-token MTE2 rhythm and are
        // battery-proven 50/50 + det x4)
        Duplicate(vE, 0.0f, 64);
        PipeBarrier<PIPE_ALL>();
        for (int32_t p = 0; p < 8; ++p) {
            DataCopy(vB, inGm_[2920], DataCopyParams{1, 1, 0, 0});
            PipeBarrier<PIPE_ALL>();
            Axpy(vE[0], mD[p * 64], vB.GetValue(p), 64);
            PipeBarrier<PIPE_ALL>();
        }
        DataCopy(outGm_[684], vE, DataCopyParams{1, 8, 0, 0});
        DataCopy(outGm_[1600], mD, DataCopyParams{1, 64, 0, 0});  // mD readback
        PipeBarrier<PIPE_ALL>();

        // ---- P5: ChanMul (dst 64-wide panel) + RowSumPanel [8, 192] ----
        DataCopy(mF, inGm_[1052], DataCopyParams{1, 192, 0, 0});
        PipeBarrier<PIPE_ALL>();
        DataCopy(vG, inGm_[2588], DataCopyParams{1, 24, 0, 0});
        PipeBarrier<PIPE_ALL>();
        Duplicate(vH, 0.0f, 8);
        PipeBarrier<PIPE_ALL>();
        {
            uint64_t fm[2] = {0xFFFFFFFFFFFFFFFFULL, 0ULL};
            for (int32_t cI = 0; cI < 3; ++cI) {
                Mul(tP[0], mF[cI * 64], vG[cI * 64], fm, 8,
                    BinaryRepeatParams{1, 1, 1, 8, 24, 0});
                PipeBarrier<PIPE_ALL>();
                WholeReduceSum<float>(scr, tP[0], 64, 8, 1, 1, 8);
                PipeBarrier<PIPE_ALL>();
                Add(vH, vH, scr, 8);
                PipeBarrier<PIPE_ALL>();
            }
        }
        DataCopy(outGm_[608], vH, DataCopyParams{1, 1, 0, 0});
        PipeBarrier<PIPE_ALL>();

        // ---- P6: W1Scalar [128] (64-chunk WRS + Add) ----
        DataCopy(vI, inGm_[2780], DataCopyParams{1, 16, 0, 0});
        PipeBarrier<PIPE_ALL>();
        WholeReduceSum<float>(sJ, vI[0], 64, 1, 1, 1, 16);
        PipeBarrier<PIPE_ALL>();
        WholeReduceSum<float>(scr, vI[64], 64, 1, 1, 1, 16);
        PipeBarrier<PIPE_ALL>();
        Add(sJ, sJ, scr, 1);
        PipeBarrier<PIPE_ALL>();
        DataCopy(outGm_[616], sJ, DataCopyParams{1, 1, 0, 0});
        PipeBarrier<PIPE_ALL>();
    }
```

### 设计决策
采用 Min/Max 算术门而非 Compare/Select，保留边界 `nextafter` 值作为强判据。路线为 `recommended_fastpath`；没有用它替代所有浮点比较，只用于已证明边界的 0/1 门。

### 预防
- 验证 lo/hi 两侧、恰等边界和 nextafter。
- 检查 K 在计算 dtype 中精确且乘法不会引入非预期溢出语义。
- 保持探针分配上下文，避免把另一段的 V storm 误当 gate 失败。

### 失效边界
NaN/Inf 输入、非 0/1 门和其他 dtype 未验证。未决项：无。其他平台未验证，推断可迁移。

### 坏实践
在大 count 向量上未经验证使用 Compare/Select，或只测 0/0.5/1 三个粗值而不测 nextafter。

### 误诊
P4 的 Axpy storm 和 P5 的面板重叠与 gate 无关；不能用这些段的失败否定 P2 的独立实测。

## 验证信号

来源为同一 gate 的 CPU 原型全电池和设备 P2 探针。
- CPU 原型所选电池累计 `gate_mismatch=0`（来源平台：310p；证据等级：tool_observed）。
- 设备 P2 gate `PASS`，边界值组与布尔参考一致（来源平台：310p；证据等级：tool_observed）。
