---
type: Runbook
title: "310P Shift不支持：2^k用Muls替代"
description: "dav-m200 的 ShiftLeft/ShiftRight 静默 NOT_SUPPORT：编译通过但运行无操作；2^k 用 Muls(1<<s) 替代，右移无精确乘法替代。"
tags: [task.debugging, topic.compilation, topic.programming_model.execution_unit.scalar]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/logical_compute/ShiftRight.md
    role: constraint
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/logical_compute/ShiftLeft.md
    role: constraint
created_at: "2026-09-15T16:00:00Z"
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
aliases: ["PB-113"]
---

# 310P Shift不支持：2^k用Muls替代

**PB-113** — `ShiftLeft` / `ShiftRight` are NOT SUPPORTED on dav-m200 and fail SILENTLY (`ASCENDC_REPORT_NOT_SUPPORT` in CANN 安装树内 impl/dav_m200/kernel_operator_vec_binary_scalar_impl.h compiles clean, runs as a no-op) — a `(k+127)<<23` 2^k reconstruction produced the UN-shifted value. Fix: int `Muls(t, t, 1<<s)` (vmuls s32 supported; overflow-check

**替代路线**：
- **通用 2^k 构造**：用 int `Muls(t, t, 1<<s)` 替代 `ShiftLeft`；右移没有精确乘法替代，必须改用 `Cast` 缩放或其它位操作重写，不要硬凑。

`applies_to: soc=Ascend310P3 (dav-m200, __CCE_AICORE__=200); cann=9.0.0; bisheng=n/a (SDK impl gap); op_class=all`
`verified_on: soc=Ascend310P3; cann=9.0.0 (gelu 310p, 2026-08-12 — on-device observation)`
`unverified_on: soc=Ascend310B, Ascend910, Ascend950PR (ShiftLeft works on 220x/351x — the gap is dav-m200-SDK-specific; on m200, distrust ANY op whose impl is `ASCENDC_REPORT_NOT_SUPPORT`)`

- **Severity**: HIGH — the worst failure mode: compiles clean, no runtime error, the shift simply does not happen.
- **Symptom**: `ShiftLeft(dst, src, shiftCount, count)` / `ShiftRight` leave `dst` holding the UN-shifted values. Observed: a `2^k` bit reconstruction `(k+127)<<23` produced `(k+127)` unshifted (127 interpreted as fp32 bits ≈ 1.78e-43) — downstream math collapsed (in gelu: erfc≡0, output w∈{0,2}).
- **Mechanism**: the dav-m200 SDK binary-scalar impl header marks the shift path `ASCENDC_REPORT_NOT_SUPPORT(false, "ShiftLeft")` (CANN 安装树内 impl/dav_m200/kernel_operator_vec_binary_scalar_impl.h) — on this SDK that marker compiles and runs as a SILENT no-op rather than erroring. Same trap class as the known s32→f32 Cast CAST_NONE-only quirk: an op whose dav-m200 impl is `ASCENDC_REPORT_NOT_SUPPORT` cannot be trusted to fail loudly.
- **Fix**: replace `ShiftLeft(t, t, s, count)` with an int `Muls(t, t, 1<<s, count)` — vmuls s32 IS supported (overflow check: operands must satisfy |x|·2^s ≤ INT32_MAX; for fp32 exponent construction k+127 ≤ 253, so 253·2^23 < INT32_MAX holds). For right shifts there is no exact multiply form — reformulate (Cast scaling or a different bit trick) instead of emulating.
- **Evidence**: gelu 310p (2026-08-12) — failures_ledger precision iter 1: max_abs_diff_large traced to the un-shifted `2^k` reconstruction; the int-Muls fix shipped in the same chain → 29/29 Tier-1 PASS, det 29/29 bit-identical. Kernel anchor `代码片段 gelu/gelu_kernel.h.snippet.h（见文末）` (workspace scratch, gitignored).
- **Other instances (predicted)**: any dav-m200 kernel doing fp32 bit manipulation (2^k exponent construction, mantissa extract/insert, magic-number float tricks). Note P-P200's `2^k` recipe already prefers `Adds(+127)→Muls(2^23)→Cast` for an independent reason ([`PB-23`](pb_23_simd_binary_scalar_vec_ops_divs_muls_adds_subs_sub.md) int32 binary-scalar arithmetic) — that form is also the m200-safe one. Cross-ref [`PB-105`](pb_105_datacopypad_datacopyextparams_are_not_supported.md)/[`PB-108`](pb_108_duplicate_uint8_t_is_rejected_on_dav_m200_sdk_dt.md)/[`PB-112`](pb_112_select_with_selmode_vsel_cmpmask_spr_applies_the.md) (same dav-m200 `ASCENDC_REPORT_NOT_SUPPORT` class), [`PB-23`](pb_23_simd_binary_scalar_vec_ops_divs_muls_adds_subs_sub.md), P-P200, [`OL-80`](../precision/ol_80_api_existence_must_be_looked_up_in_the_catalog_nev.md) (lookup-chain extension: grep the per-SoC impl header before first use).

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

## 适用场景

- **工程形态**：dav-m200 上需要 2^k 位构造（fp32 exponent 构造、mantissa 抽取/插入等）或依赖 Shift 系列位运算的 kernel。
- **API 路径**：`ShiftLeft`/`ShiftRight`、`Muls`。
- **验证过的平台**：310p（以正文验证信号为准）。
- **适用粒度**：`operator_family`——与该卡所述 API/机制/缺陷族相同的场景。
- **路线优先级**：2^k 用 `Muls` 为 `recommended_fastpath`；Shift 系列位运算为 `banned`。
- **不适用/未验证场景**：未在正文验证信号中列出的平台、dtype、shape 与该 API 变体；A2/A3 的 `bfloat16_t` 与 Shift 可用性未验证，跨平台迁移须重新验证。

## 已撤回：bf16 RNE 出口配方

先前的 bf16 RNE 出口配方依赖 `Cast<float,int16_t>`（int16→float）把 tie 奇偶提升到 int32。310P3 + CANN 9.1.0 实测该 Cast 为**静默无操作**（目标缓冲预填哨兵 `-777`，64 元素执行后仍全部为 `-777`，退出码 0、无 abort），配方已撤回。可用替代链为 `Cast<half,int16_t>` → `Cast<float,half>`（再按需 `Cast<int32_t,float>(CAST_RINT)`），probe 验证 0/1 与 0..63 转换均正确；完整的 bf16 RNE 出口配方尚未在新链上重测（来源平台：310p；证据等级：tool_observed）。
