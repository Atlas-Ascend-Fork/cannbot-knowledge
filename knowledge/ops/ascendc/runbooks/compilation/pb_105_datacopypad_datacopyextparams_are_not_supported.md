---
type: Runbook
title: "dav-m200 不支持 DataCopyPad/ExtParams"
description: "dav-m200 双向不支持 `DataCopyPad`/`DataCopyExtParams`（SDK 头级 NOT_SUPPORT）——310P 搬运对齐问题的根。"
tags: [task.debugging, topic.data_movement.data_copy, topic.compilation]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: '2026-12-07T03:06:41Z'
platforms: ["310p"]
aliases: ["PB-105"]
---

# dav-m200 不支持 DataCopyPad/ExtParams

**PB-105** — **`DataCopyPad` / `DataCopyExtParams` are NOT SUPPORTED on dav-m200 (Ascend310P3), BOTH directions** — SDK-header-level `ASCENDC_REPORT_NOT_SUPPORT` (CANN 安装树内 impl/dav_m200/kernel_operator_data_copy_impl.h:1167-1187); not the [`EC-23`](ec_23_datacopypad_ub_gm_crashes_on_ascend950pr_507035.md) V351 direction-restriction surface — the primitive is absent outright, and there is no SIMT fallback. Any A5 kernel using pad copies needs a dav-m200 copy strategy: plain `DataCopy` with 256B-quantum counts + in-kernel ragged tail (CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL). celu 310p 2026-08-06. Cross-ref [`EC-23`](ec_23_datacopypad_ub_gm_crashes_on_ascend950pr_507035.md), [`PB-22`](pb_22_mte2_datacopy_on_v220_cann_9_0_0_has_32_byte_8_fp3.md), [`OL-167`](ol_167_datacopy_count_form_silently_truncates_non_32b_ali.md), [`PB-106`](pb_106_torch_npu_dispatcher_ops_and_a_raw_aclrt_launch.md). [dav-m200/Ascend310P3, data-movement, porting]

`applies_to: soc=Ascend310P3 (dav-m200, __CCE_AICORE__=200); cann=9.0.0; bisheng=n/a; op_class=all`
`verified_on: soc=Ascend310P3; cann=9.0.0 (SDK header CANN 安装树内 impl/dav_m200/kernel_operator_data_copy_impl.h:1167-1187, both directions)`
`unverified_on: soc=Ascend310B, Ascend910 (other 220x-family SoCs — DataCopyPad support differs per-SoC; EC-23/PB-22 evidence is V351/220x, not dav-m200)`

**Symptom**: an A5 (V351) kernel that uses `DataCopyPad` for ragged GM↔UB transfers cannot be ported to Ascend310P3 as-is — the pad API does not exist functionally on dav-m200 in either direction (GM→UB or UB→GM). This is NOT the EC-23 surface (V351 UB→GM-direction crash); on dav-m200 the primitive is absent outright.

**Mechanism**: the dav-m200 SDK data-copy implementation header marks both `DataCopyPad` directions `ASCENDC_REPORT_NOT_SUPPORT` (CANN 安装树内 impl/dav_m200/kernel_operator_data_copy_impl.h:1167-1187). dav-m200 has no pad-capable copy engine path; there is also no SIMT fallback on this SoC.

**Mitigation**: plain `DataCopy` with 256B-quantum (64 fp32) counts + an in-kernel ragged tail for `totalNum % 64` — see CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL (`patterns/unverified/candidates.md`) and PB-106 for why the tail must be in-kernel rather than host-staged. Counts aligned by construction → PB-22's 32B-alignment constraint is satisfied structurally, with zero padding buffers.

**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5.
  - diag_v2 310p port (2026-08-09, second instance): upstream's `IsDataCopyPadSupport` guard fails at `__CCE_AICORE__==200` — the API exists in the catalog for other chips, so check the guard BEFORE designing the copy path. Shipped a fully-aligned 64×64 diagonal-block strided `DataCopy` (blockCount=rows, blockLen=64B, dstStride=(width−64)B — aligned iff width%32==0 AND colBase%32==0) with per-element aligned 32B read-modify-write as the unaligned fallback. 8/8 bit-exact T1, det 8/8.
  - reflection_pad1d_v2 310p port (2026-08-10, third instance — live-probed REFINEMENT, flagged not auto-resolved): the classic non-Ext `DataCopyPad` is declared for `__CCE_AICORE__=200` and COMPILES, and GM→UB actually WORKS on device despite the header NOT_SUPPORT marking above; UB→GM also compiles but its writes SILENTLY never land in GM (canary probe: kernel runs, args arrive, scalar GM writes land, DataCopyPad UB→GM data absent — no error raised). So on dav-m200 the failure mode is worse than NOT_SUPPORT for the UB→GM direction: silent data loss, not a report. The `DataCopyPadExtParams`/`DataCopyExtParams` forms are 3510/5102-only in this SDK (CANN 安装树内 kernel_operator_data_copy_intf.h:385-391), so the Ext substitute is unavailable on m200. Practical ruling: UB→GM DataCopyPad = forbidden (silent-broken); GM→UB works but is vendor-unsupported — prefer plain `DataCopy` in both directions. [Tension with the both-directions header-level claim in this entry's Mechanism section — empirical probe vs SDK-header reading; needs user/codex adjudication.]
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS.
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS. embedding_bag 310p port (2026-08-08) — 3rd confirmation on dav-m200: the upstream 220x source's explicit `#if __CCE_AICORE__ < 220` branch IS the arch-200 plain-`DataCopy` + `SetAtomicAdd<float>` tail path; no `DataCopyPad` anywhere in the kernel. 9/9 T1 PASS, `kernel_vs_native=0.0` (bit-exact y vs CPU fp32).
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS. embedding_bag 310p port (2026-08-08) — 3rd confirmation on dav-m200: the upstream 220x (arch 220x) source's explicit `#if __CCE_AICORE__ < 220` branch IS the arch-200 plain-`DataCopy` + `SetAtomicAdd<float>` tail path; no `DataCopyPad` anywhere in the kernel. 9/9 T1 PASS, `kernel_vs_native=0.0` (bit-exact y vs CPU fp32). add_rms_norm 310p port (2026-08-09) — 4th confirmation: the fused Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with every copy count 256B-quantum by construction (TILE multiples of 16 fp16 = 32B, so PB-22's alignment constraint is satisfied structurally — no ragged tail needed for this op's 1D shapes); no `DataCopyPad` anywhere. 7/9 T1 PASS (device provenance UNVERIFIED — [target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) declares `device.runtime: NOT_RUN` on this branch). add_rms_norm_quant 310p port (2026-08-09) — 5th confirmation: the fused Add+RMSNorm+static-int8-Quant kernel uses plain `DataCopy` exclusively (PB-105 mitigation); every copy count is 256B-quantum by construction (1D shapes, TILE multiples of 16 fp16 = 32B → PB-22's alignment constraint satisfied structurally), and no `DataCopyPad` appears anywhere. 9/9 T1 PASS reported (device provenance UNVERIFIED — same NOT_RUN / `compile_evidence_device_execution: FORBIDDEN` flag as the 4th op on this branch).
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS. embedding_bag 310p port (2026-08-08) — 3rd confirmation on dav-m200: the upstream 220x (arch 220x) source's explicit `#if __CCE_AICORE__ < 220` branch IS the arch-200 plain-`DataCopy` + `SetAtomicAdd<float>` tail path; no `DataCopyPad` anywhere in the kernel. 9/9 T1 PASS, `kernel_vs_native=0.0` (bit-exact y vs CPU fp32). add_rms_norm 310p port (2026-08-09) — 4th confirmation: the fused Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with every copy count 256B-quantum by construction (TILE multiples of 16 fp16 = 32B, so PB-22's alignment constraint is satisfied structurally — no ragged tail needed for this op's 1D shapes); no `DataCopyPad` anywhere. 7/9 T1 PASS (device provenance UNVERIFIED — [target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) declares `device.runtime: NOT_RUN` on this branch). add_rms_norm_quant 310p port (2026-08-09) — 5th confirmation: the fused Add+RMSNorm+static-int8-Quant kernel uses plain `DataCopy` exclusively (PB-105 mitigation); every copy count is 256B-quantum by construction (1D shapes, TILE multiples of 16 fp16 = 32B → PB-22's alignment constraint satisfied structurally), and no `DataCopyPad` appears anywhere. 9/9 T1 PASS reported (device provenance UNVERIFIED — same NOT_RUN / `compile_evidence_device_execution: FORBIDDEN` flag as the 4th op on this branch). inplace_add_rms_norm 310p port (2026-08-09) — 6th confirmation: the fused inplace-Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with 1D fp16 shapes whose TILE counts are 32B-aligned by construction (multiples of 16 fp16), so PB-22's alignment constraint is satisfied structurally; no `DataCopyPad` anywhere (confirmed at compile/header level — the build links with plain `DataCopy` only). Precision FAIL (0/9 on y_out, unrelated to the copy path — see CAND-DAV-M200-TBUF-VEC-OPS), so this confirms the *primitive-absence + plain-DataCopy-suffices* fact, not a precision outcome. Device provenance UNVERIFIED (same NOT_RUN flag as the 4th–5th ops on this branch).
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS. embedding_bag 310p port (2026-08-08) — 3rd confirmation on dav-m200: the upstream 220x (arch 220x) source's explicit `#if __CCE_AICORE__ < 220` branch IS the arch-200 plain-`DataCopy` + `SetAtomicAdd<float>` tail path; no `DataCopyPad` anywhere in the kernel. 9/9 T1 PASS, `kernel_vs_native=0.0` (bit-exact y vs CPU fp32). add_rms_norm 310p port (2026-08-09) — 4th confirmation: the fused Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with every copy count 256B-quantum by construction (TILE multiples of 16 fp16 = 32B, so PB-22's alignment constraint is satisfied structurally — no ragged tail needed for this op's 1D shapes); no `DataCopyPad` anywhere. 7/9 T1 PASS (device provenance UNVERIFIED — [target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) declares `device.runtime: NOT_RUN` on this branch). add_rms_norm_quant 310p port (2026-08-09) — 5th confirmation: the fused Add+RMSNorm+static-int8-Quant kernel uses plain `DataCopy` exclusively (PB-105 mitigation); every copy count is 256B-quantum by construction (1D shapes, TILE multiples of 16 fp16 = 32B → PB-22's alignment constraint satisfied structurally), and no `DataCopyPad` appears anywhere. 9/9 T1 PASS reported (device provenance UNVERIFIED — same NOT_RUN / `compile_evidence_device_execution: FORBIDDEN` flag as the 4th op on this branch). inplace_add_rms_norm 310p port (2026-08-09) — 6th confirmation: the fused inplace-Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with 1D fp16 shapes whose TILE counts are 32B-aligned by construction (multiples of 16 fp16), so PB-22's alignment constraint is satisfied structurally; no `DataCopyPad` anywhere (confirmed at compile/header level — the build links with plain `DataCopy` only). Precision FAIL (0/9 on y_out, unrelated to the copy path — see CAND-DAV-M200-TBUF-VEC-OPS), so this confirms the *primitive-absence + plain-DataCopy-suffices* fact, not a precision outcome. Device provenance UNVERIFIED (same NOT_RUN flag as the 4th–5th ops on this branch). ascend_quant_v2 310p port (2026-08-10) — 7th confirmation AND the first int8-OUTPUT instance: the quantize-to-int8 kernel uses plain `DataCopy` with `DataCopyParams` (`blockLen = ceil(bytes/32)` in 32-byte units) exclusively (PB-105 mitigation), never `DataCopyPad`; for the 1-byte int8 element type the copy counts are 32-element multiples. Multi-core (`kMaxBlockDim=7`) partitioning further requires the per-core chunk itself be 32B-aligned (see CAND-DAV-M200-MULTICORE-ALIGN). 9/9 int8 bit-exact vs CPU fp64 truth (`verification.json` pass_a, max_diff 0). Device provenance UNVERIFIED (same `back/310p-hw-spec-pages` `device.runtime: NOT_RUN` / FORBIDDEN flag — `verification.json` `method` claims an Ascend310P3 device run the branch hardware doc contests).
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS. embedding_bag 310p port (2026-08-08) — 3rd confirmation on dav-m200: the upstream 220x (arch 220x) source's explicit `#if __CCE_AICORE__ < 220` branch IS the arch-200 plain-`DataCopy` + `SetAtomicAdd<float>` tail path; no `DataCopyPad` anywhere in the kernel. 9/9 T1 PASS, `kernel_vs_native=0.0` (bit-exact y vs CPU fp32). add_rms_norm 310p port (2026-08-09) — 4th confirmation: the fused Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with every copy count 256B-quantum by construction (TILE multiples of 16 fp16 = 32B, so PB-22's alignment constraint is satisfied structurally — no ragged tail needed for this op's 1D shapes); no `DataCopyPad` anywhere. 7/9 T1 PASS (device provenance UNVERIFIED — [target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) declares `device.runtime: NOT_RUN` on this branch). add_rms_norm_quant 310p port (2026-08-09) — 5th confirmation: the fused Add+RMSNorm+static-int8-Quant kernel uses plain `DataCopy` exclusively (PB-105 mitigation); every copy count is 256B-quantum by construction (1D shapes, TILE multiples of 16 fp16 = 32B → PB-22's alignment constraint satisfied structurally), and no `DataCopyPad` appears anywhere. 9/9 T1 PASS reported (device provenance UNVERIFIED — same NOT_RUN / `compile_evidence_device_execution: FORBIDDEN` flag as the 4th op on this branch). inplace_add_rms_norm 310p port (2026-08-09) — 6th confirmation: the fused inplace-Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with 1D fp16 shapes whose TILE counts are 32B-aligned by construction (multiples of 16 fp16), so PB-22's alignment constraint is satisfied structurally; no `DataCopyPad` anywhere (confirmed at compile/header level — the build links with plain `DataCopy` only). Precision FAIL (0/9 on y_out, unrelated to the copy path — see CAND-DAV-M200-TBUF-VEC-OPS), so this confirms the *primitive-absence + plain-DataCopy-suffices* fact, not a precision outcome. Device provenance UNVERIFIED (same NOT_RUN flag as the 4th–5th ops on this branch). ascend_quant_v2 310p port (2026-08-10) — 7th confirmation AND the first int8-OUTPUT instance: the quantize-to-int8 kernel uses plain `DataCopy` with `DataCopyParams` (`blockLen = ceil(bytes/32)` in 32-byte units) exclusively (PB-105 mitigation), never `DataCopyPad`; for the 1-byte int8 element type the copy counts are 32-element multiples. Multi-core (`kMaxBlockDim=7`) partitioning further requires the per-core chunk itself be 32B-aligned (see CAND-DAV-M200-MULTICORE-ALIGN). 9/9 int8 bit-exact vs CPU fp64 truth (`verification.json` pass_a, max_diff 0). Device provenance UNVERIFIED (same `back/310p-hw-spec-pages` `device.runtime: NOT_RUN` / FORBIDDEN flag — `verification.json` `method` claims an Ascend310P3 device run the branch hardware doc contests). trans_quant_param_v2 310p port (2026-08-10) — 8th confirmation AND the first uint64-OUTPUT + bit-manipulation instance: the FP32→FP19/INT9 quant-param packer uses the source's arch-200 `SafeDataCopy` rollback-tail path (`代码片段 trans_quant_param_v2/trans_quant_param_v2_kernel.h.snippet.h（见文末） [snippet-unavailable: source workspace not on this box]` — on a non-32B-multiple tail it copies the aligned head, then re-stages a full last block via scalar `GetValue`/`SetValue` so the trailing elements land in their final GM positions) with `#if __CCE_AICORE__ > 200` guards (`:191,206`) ported verbatim; no `DataCopyPad` anywhere. 9/9 bit-exact vs a CPU `np.uint64`→`int64` reference (packed-`uint64` output compared by integer equality — see OL-413). Also confirms for the bit-manip path that scalar `GlobalMatrix<float>::GetValue` GM reads (`:220,258`) and `*(reinterpret_cast<uint32_t*>(&float))` type-punning (`:221,259`) both behave standard-correctly on dav-m200 (distinct from CAND-DAV-M200-GLOBALTENSOR-NO-GETADDRESS — that candidate concerns the absent `GetAddress()` raw-pointer accessor, NOT scalar `GetValue`). Device provenance UNVERIFIED (same `back/310p-hw-spec-pages` `device.runtime: NOT_RUN` / FORBIDDEN flag). Sibling-audit note (per the `dynamic_quant` reference-mutation audit): `model.py` is a faithful mirror of the upstream `CalQuantPreScaleValue` algorithm — the `[-256,255]` clamp is the spec's INT9 offset clamp, NOT an fp16-saturation mask; the op is fp32→uint64 throughout (no fp16 intermediate), so the `dynamic_quant` reference-mutation cheat class does NOT apply — this CPU-truth archive is CLEAN.
**Evidence**: celu 310p port (2026-08-06) — A5 archive kernel used pad-free copies already; the port confirmed at the SDK header level that no `DataCopyPad` fallback exists on dav-m200 and shipped the in-kernel tail pattern instead. Pass A 5/5 OVERALL_T1, det 5/5. ge_glu_v2 310p port (2026-08-08) — 2nd confirmation on dav-m200: no `DataCopyPad` anywhere in the kernel; every `DataCopy` count is 256B-quantum by construction (TILE=2048 fp16 = 4096B; every test splitSize a multiple of the 16-fp16 / 32B quantum), so PB-22's alignment constraint is satisfied structurally and no in-kernel ragged tail was needed for this op's shapes. 9/9 T1+T2 PASS. embedding_bag 310p port (2026-08-08) — 3rd confirmation on dav-m200: the upstream 220x (arch 220x) source's explicit `#if __CCE_AICORE__ < 220` branch IS the arch-200 plain-`DataCopy` + `SetAtomicAdd<float>` tail path; no `DataCopyPad` anywhere in the kernel. 9/9 T1 PASS, `kernel_vs_native=0.0` (bit-exact y vs CPU fp32). add_rms_norm 310p port (2026-08-09) — 4th confirmation: the fused Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with every copy count 256B-quantum by construction (TILE multiples of 16 fp16 = 32B, so PB-22's alignment constraint is satisfied structurally — no ragged tail needed for this op's 1D shapes); no `DataCopyPad` anywhere. 7/9 T1 PASS (device provenance UNVERIFIED — [target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) declares `device.runtime: NOT_RUN` on this branch). add_rms_norm_quant 310p port (2026-08-09) — 5th confirmation: the fused Add+RMSNorm+static-int8-Quant kernel uses plain `DataCopy` exclusively (PB-105 mitigation); every copy count is 256B-quantum by construction (1D shapes, TILE multiples of 16 fp16 = 32B → PB-22's alignment constraint satisfied structurally), and no `DataCopyPad` appears anywhere. 9/9 T1 PASS reported (device provenance UNVERIFIED — same NOT_RUN / `compile_evidence_device_execution: FORBIDDEN` flag as the 4th op on this branch). inplace_add_rms_norm 310p port (2026-08-09) — 6th confirmation: the fused inplace-Add+RMSNorm kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with 1D fp16 shapes whose TILE counts are 32B-aligned by construction (multiples of 16 fp16), so PB-22's alignment constraint is satisfied structurally; no `DataCopyPad` anywhere (confirmed at compile/header level — the build links with plain `DataCopy` only). Precision FAIL (0/9 on y_out, unrelated to the copy path — see CAND-DAV-M200-TBUF-VEC-OPS), so this confirms the *primitive-absence + plain-DataCopy-suffices* fact, not a precision outcome. Device provenance UNVERIFIED (same NOT_RUN flag as the 4th–5th ops on this branch). ascend_quant_v2 310p port (2026-08-10) — 7th confirmation AND the first int8-OUTPUT instance: the quantize-to-int8 kernel uses plain `DataCopy` with `DataCopyParams` (`blockLen = ceil(bytes/32)` in 32-byte units) exclusively (PB-105 mitigation), never `DataCopyPad`; for the 1-byte int8 element type the copy counts are 32-element multiples. Multi-core (`kMaxBlockDim=7`) partitioning further requires the per-core chunk itself be 32B-aligned (see CAND-DAV-M200-MULTICORE-ALIGN). 9/9 int8 bit-exact vs CPU fp64 truth (`verification.json` pass_a, max_diff 0). Device provenance UNVERIFIED (same `back/310p-hw-spec-pages` `device.runtime: NOT_RUN` / FORBIDDEN flag — `verification.json` `method` claims an Ascend310P3 device run the branch hardware doc contests). trans_quant_param_v2 310p port (2026-08-10) — 8th confirmation AND the first uint64-OUTPUT + bit-manipulation instance: the FP32→FP19/INT9 quant-param packer uses the source's arch-200 `SafeDataCopy` rollback-tail path (`代码片段 trans_quant_param_v2/trans_quant_param_v2_kernel.h.snippet.h（见文末） [snippet-unavailable: source workspace not on this box]` — on a non-32B-multiple tail it copies the aligned head, then re-stages a full last block via scalar `GetValue`/`SetValue` so the trailing elements land in their final GM positions) with `#if __CCE_AICORE__ > 200` guards (`:191,206`) ported verbatim; no `DataCopyPad` anywhere. 9/9 bit-exact vs a CPU `np.uint64`→`int64` reference (packed-`uint64` output compared by integer equality — see OL-413). Also confirms for the bit-manip path that scalar `GlobalMatrix<float>::GetValue` GM reads (`:220,258`) and `*(reinterpret_cast<uint32_t*>(&float))` type-punning (`:221,259`) both behave standard-correctly on dav-m200 (distinct from CAND-DAV-M200-GLOBALTENSOR-NO-GETADDRESS — that candidate concerns the absent `GetAddress()` raw-pointer accessor, NOT scalar `GetValue`). Device provenance UNVERIFIED (same `back/310p-hw-spec-pages` `device.runtime: NOT_RUN` / FORBIDDEN flag). Sibling-audit note (per the `dynamic_quant` reference-mutation audit): `model.py` is a faithful mirror of the upstream `CalQuantPreScaleValue` algorithm — the `[-256,255]` clamp is the spec's INT9 offset clamp, NOT an fp16-saturation mask; the op is fp32→uint64 throughout (no fp16 intermediate), so the `dynamic_quant` reference-mutation cheat class does NOT apply — this CPU-truth archive is CLEAN. foreach_non_finite_check_and_unscale 310p port (2026-08-10) — 9th confirmation AND the first foreach / optimizer-AMP-class instance: the unscale-and-finite-check kernel uses plain `DataCopy` exclusively (PB-105 mitigation) with no `DataCopyPad` anywhere; it operates fp32-only (see PB-106 for why — pybind-side cast), so every copy count is fp32-quantum by construction (`perBlockCount_ = BYTE_BLOCK / sizeof(float)` = 8 elems = 256B). No ragged tail needed for this op's 1D shapes. 9/9 T1 PASS vs CPU fp64 golden. Device provenance UNVERIFIED ([target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) `device.runtime: NOT_RUN`) — but `DataCopyPad`-absence is an SDK-header / compile fact (the build links with plain `DataCopy` only), confirmed regardless of device execution. 15_Pad 310p (2026-08-13, 10th confirmation, first pure-pad data-movement instance): a constant/reflect/replicate/circular pad kernel uses plain `DataCopy` exclusively with 32B-aligned addresses + aligned element counts; no `DataCopyPad` anywhere (compile/header-confirmed — the build links plain `DataCopy` only). 50/50 inline cases reported bit-exact via smoke tests (MERE=0 MARE=0); device run plausible (a physical 310P3 IS present per `npu-smi`) but uncertified — `verification.json` carries no `method`/`device` field and the branch [target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) declares `device.runtime: NOT_RUN` / `compile_evidence_device_execution: FORBIDDEN`. The no-`DataCopyPad` fact is compile-level and holds regardless.
- dynamic_quant_v2 310p port (2026-08-11) — 10th confirmation AND the first sub-quantum ERROR instance: a debug cast-probe kernel's `DataCopy` of 8 int8 (8B < 32B quantum) hit a runtime aicore MTE burst error (0x26 / code 507015) — on dav-m200 the sub-quantum copy fails LOUDLY, unlike PB-22's 220x silent zero-fill (`dynamic_quant_v2/failures_ledger.md:6`). The main kernel keeps every copy count 32B-quantum by construction (8-float scale chunks + a `sizeH % 32` tail constraint); harness re-grade 9/9 T1 (±1-LSB int8 rule), T2 ≤1-LSB 9/9, PASS_WITHIN_TOLERANCE (CPU-truth mode). Confirms the PB-22-family quantum constraint with a dav-m200 failure signature distinct from 220x's.

- 14_Split 310p (2026-08-14, dav-m200, another confirmation): a multi-output `torch.split` kernel uses plain `DataCopy` exclusively with ALIGN-quantized counts; no `DataCopyPad` anywhere (compile/header-confirmed — the build links plain `DataCopy` only). The sub-quantum-chunk edge (chunk_size·inner_size < 32B) is handled by the in-kernel `nblk=1` + `PipeBarrier<PIPE_ALL>` row-serialization (see CAND-DAV-M200-SMALL-CHUNK-MTE3-RACE), NOT by a pad API. Device provenance UNVERIFIED ([target_ascend310p](../../../../common/platforms/concepts/target_ascend310p.md) `device.runtime: NOT_RUN`); the no-`DataCopyPad` fact is compile-level and holds regardless.

**Cross-ref**: [`EC-23`](ec_23_datacopypad_ub_gm_crashes_on_ascend950pr_507035.md) (V351 DataCopyPad UB→GM 507035 — a *direction* restriction on a SoC where the primitive exists), [`PB-22`](pb_22_mte2_datacopy_on_v220_cann_9_0_0_has_32_byte_8_fp3.md) (32B DataCopy alignment quantum), [`OL-167`](ol_167_datacopy_count_form_silently_truncates_non_32b_ali.md) (never paper over alignment with host pad+narrow — the host-staging variant of that anti-pattern is [`PB-106`](pb_106_torch_npu_dispatcher_ops_and_a_raw_aclrt_launch.md)), CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL, CAND-DAV-M200-SMALL-CHUNK-MTE3-RACE (the sub-quantum-row serialization that replaces DataCopyPad here).

## 内嵌代码片段

### trans_quant_param_v2/trans_quant_param_v2_kernel.h.snippet.h

```cpp
}

template <typename T>
__aicore__ inline void SafeDataCopy(const GlobalTensor<T>& dstGlobal, const LocalTensor<T>& srcLocal,
                                    const int64_t& calCount)
{
    constexpr int typeSize = sizeof(T);
    constexpr int numElemsPerBlock = ONE_BLK_SIZE / typeSize;
    if constexpr (IsDataCopyPadSupport() && sizeof(T) < 8) {
        DataCopyParams copyParams{1, static_cast<uint16_t>(calCount * typeSize), 0, 0};
        DataCopyPad(dstGlobal, srcLocal, copyParams);
    } else {
        if (likely(!(calCount % numElemsPerBlock))) {
            struct DataCopyParams copyParams;
            copyParams.blockLen = calCount / AscendCUtils::GetC0Count(typeSize);
            DataCopy(dstGlobal, srcLocal, copyParams);
        } else {
            const int numAlignedBlocks = calCount / numElemsPerBlock * numElemsPerBlock;
            if (calCount * typeSize < ONE_BLK_SIZE) {
                DataCopy(dstGlobal, srcLocal, numElemsPerBlock);
                return;
            }
            DataCopy(dstGlobal, srcLocal, numAlignedBlocks);
            event_t eventID = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::MTE3_S));
            SetFlag<HardEvent::MTE3_S>(eventID);
            WaitFlag<HardEvent::MTE3_S>(eventID);
            const int rollbackEleCount = calCount - numAlignedBlocks;
            const size_t rollbackDstIdx = numAlignedBlocks - numElemsPerBlock;
            const size_t rollbackSrcIdx = rollbackDstIdx + rollbackEleCount;
            for (int i = 0; i < numElemsPerBlock; ++i) {
                srcLocal.SetValue((rollbackDstIdx + i), srcLocal.GetValue(rollbackSrcIdx + i));
            }
            DataCopy(dstGlobal[calCount - numElemsPerBlock], srcLocal[rollbackDstIdx], numElemsPerBlock);
        }
    }
}

class TransQuantParamV2Kernel {
public:
```

**孪生卡 pb-158 合并的独有内容**（pb-158-datacopypad-datacopyextparams-are-not-supported.md 已删除）：

> **Mitigation**: plain `DataCopy` with 256B-quantum (64 fp32) counts + an in-kernel ragged tail for `totalNum % 64` — see CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL (`patterns/unverified/candidates.md`) and PB-106 for why the tail must be in-kernel rather than host-staged. Counts aligned by construction → PB-22's 32B-alignment constraint is satisfied structurally, with zero padding buffers. **⚠ Iron-law ② boundary (OL-626, 2026-09-08)**: the absent `DataCopyPad` is NOT a scalar license — the main data path stays block `DataCopy`; scalar staging covers only the tail block's residue lanes (empirical over-generalization: 2026-09-08 level3 kernels read this entry and shipped whole-operand scalar loads).

> **Cross-ref**: [`EC-23`](ec_23_datacopypad_ub_gm_crashes_on_ascend950pr_507035.md) (V351 DataCopyPad UB→GM 507035 — a *direction* restriction on a SoC where the primitive exists), [`PB-22`](pb_22_mte2_datacopy_on_v220_cann_9_0_0_has_32_byte_8_fp3.md) (32B DataCopy alignment quantum), [`OL-167`](ol_167_datacopy_count_form_silently_truncates_non_32b_ali.md) (never paper over alignment with host pad+narrow — the host-staging variant of that anti-pattern is [`PB-106`](pb_106_torch_npu_dispatcher_ops_and_a_raw_aclrt_launch.md)), CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL.

## 适用场景

- **工程形态**：dav-m200 双向不支持 `DataCopyPad`/`DataCopyExtParams`（SDK 头级 NOT_SUPPORTED）。
- **验证过的平台**：310p（以正文验证信号为准）。
- **适用粒度**：`operator_family`——与该卡所述 API/机制/缺陷族相同的场景。
- **不适用/未验证场景**：未在正文验证信号中列出的平台、dtype、shape 与该 API 变体；跨平台迁移须重新验证。
- **API 路径**：`DataCopyPad(dstLocal, srcGlobal, DataCopyExtParams, DataCopyPadExtParams<T>)` 与反向（`basic_api` MTE2/MTE3）；替代路线为 `DataCopy` + `LocalTensor` 元素偏移。
- **路线优先级**：ExtParams 重载为 `banned`（整段 no-op）；替代路线“32B 对齐 DataCopy + UB 元素移位”为 `recommended_fastpath`。
- **平台与版本（batch3）**：Ascend310P3（dav-m200）+ CANN 9.0.0。

## 运行期表现（batch3）：ExtParams 重载编译通过、目的端全 0

### 现象

整改 `56_PSA` 时需要任意长度的 GM→UB 行拷贝（行宽不是 32B 的整数倍），kernel 按 CANN 头文件的新接口写成：

```cpp
DataCopyExtParams ext;
ext.blockCount = 1;
ext.blockLen = static_cast<uint32_t>(n_) * sizeof(float);
ext.srcStride = 0;
ext.dstStride = 0;
DataCopyPadExtParams<float> padP{false, 0, 0, 0};
VToMte2();
DataCopyPad(v_, sGM_[offs_], ext, padP);
Mte2ToV();
VToMte3();
DataCopyPad(dGM_[offs_], v_, ext);
```

`MAKE=0` 编译无报错，运行不崩，但目的端全 0。最小探针（`src=arange(64)`、`dst=zeros_like(src)`、`offs=[0]`、`n=8`）输出：

```text
src[0:16] [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
dst[0:16] [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
nonzero 0
```

连 `offs=0`、长度 32B 对齐的 case 也是 `OK=False`；`xpad` 的零填充路径也复现同一现象（目标整段 0）。

### 根因：机制与运行期表现要分开写

- **机制（本卡主线，SDK 头级）**：dav-m200 SDK 的 data-copy 实现头把 `DataCopyPad` 的两个方向标成 `ASCENDC_REPORT_NOT_SUPPORT`（CANN 安装树内 `impl/dav_m200/kernel_operator_data_copy_impl.h:1167-1187`），dav-m200 没有 pad-capable copy engine，也没有 SIMT fallback。
- **运行期表现（batch3 增量）**：CANN 9.0.0 的 `basic_api` 还存在 `DataCopyPad(dst, src, DataCopyExtParams, DataCopyPadExtParams<T>)` 新重载；它在 dav-m200 上编译通过（模板实例化存在）、运行不报错，但**整段搬运是静默 no-op**，目的端保持原值（通常为 0）。

本 trace 的参数没有写错（`blockLen` 按字节、`blockCount=1`、`padP{false,0,0,0}`），且连完全 32B 对齐的 `offs=0, n=8` 也不工作；没有 aicore exception。因此这不是“某些长度/对齐下丢数据”，而是该重载在 m200 上的整段 no-op。旧重载 `DataCopyPad(dst, src, DataCopyParams, DataCopyPadParams)` 未验证。

### 替代路线：32B 对齐 DataCopy + UB 元素移位

不要用 `DataCopyPad` 的 ExtParams 重载。所有 GM↔UB 拷贝按 32B 对齐；非对齐窗口在 UB 内用向量元素偏移移位。

最小验证（向量偏移可用）：

```cpp
// 读 64 个 float，然后在 UB 内取 [3, 35)
VToMte2();
DataCopy(v_, sGM_[0], 64);       // 对齐读
Mte2ToV();
Adds(w2, v_[3], 0.0f, 32);       // 元素级源偏移：dst = src[3:35]
```

`Adds(w2, v_[3], 0.0f, 32)` 实测得到 `src[3:35]`，说明 `LocalTensor` 的元素偏移可靠。

对“源偏移不是 8 的倍数”的行拷贝：

```cpp
const int64_t L = h_ * wp_;                    // 8-aligned, npad >= L
for (int64_t off = 0; off < L; off += CHUNK) {
    const int32_t m = static_cast<int32_t>((L - off < CHUNK) ? (L - off) : CHUNK);
    // aligned read of (m + 8) floats, then an element-granular shift in UB
    const int64_t as = (off + sh) & ~static_cast<int64_t>(7);
    const int32_t rl = m + 8;
    VToMte2();
    DataCopy(x_, pGM_[src + as], rl);           // 地址 32B 对齐、长度 8 的倍数
    Mte2ToV();
    const int32_t shf = static_cast<int32_t>(off + sh - as);
    Adds(y_, x_[shf], 0.0f, m);                 // UB 内移位
    PipeBarrier<PIPE_ALL>;
    Cast(hv_, y_, RoundMode::CAST_NONE, m);
    PipeBarrier<PIPE_ALL>;
    ...
}
```

规则：

1. GM 地址按 32B（8 个 float）对齐；拷贝长度也按 8 个 float 对齐；
2. 需要非对齐窗口时，向下对齐多读 8 个元素，再在 UB 内用 `Adds(dst, src[shift], 0.0f, m)` 移位；
3. 目的端也按 32B 对齐写；尾部不足 8 个元素时，写到 UB 的 pad 区，不写进 live 数据。

### 设计决策

- 选择“对齐 DataCopy + UB 移位”而不是继续尝试 `DataCopyPad` 的旧重载：旧重载的签名/语义在本 trace 中未验证，而“对齐 + 移位”只依赖已验证的 `DataCopy` 和向量偏移，风险最低。
- 选择在 im2col 内按 CHUNK 分块：一行可能长达 8192，UB 放不下整行；分块后每块 `m+8` 个 float，边界可控。
- 没有改 host 把所有行都 pad 到 32B 再拷：im2col 的源偏移随 kx 变化，host 侧 pad 不能消除 `kx+pofs` 造成的非对齐。

### 预防

- 在 m200 上不要把 `DataCopyPad` 的 ExtParams 重载当作可靠 API；需要任意长度搬运时直接设计“对齐 + 移位”布局。
- 看到“拷贝后目的端整段 0、无报错、无 aicore exception”，先怀疑 API 是 no-op，而不是数据源为空。
- 探针要同时测 `offs=0, n=8`（对齐）和 `offs=4/6`（非对齐）；如果对齐 case 也失败，基本可以判定 API 本身不工作。

## 验证信号

来源：在 310P（Ascend310P3，dav-m200，CANN 9.0.0）上为 `56_PSA` 写的最小 `psa_copyprobe`（`src=arange(64)`，`dst` 为 `at::zeros_like`）。

- `DataCopyPad` ExtParams 探针：`offs=[0] n=8: OK=False`、`offs=[4] n=7: OK=False`、`offs=[6] n=10: OK=False`、`offs=[0,8] n=5: OK=False`；`dst[0:16]` 全 0，`nonzero 0`（来源平台：310p；证据等级：tool_observed）。
- 向量元素偏移探针：`Adds(w2, v_[3], 0.0f, 32)` 的输出与 `src[3:35]` 完全一致（`got [3.0, 4.0, ... 18.0]`，`want` 相同）（来源平台：310p；证据等级：tool_observed）。
- 改用“对齐 DataCopy + UB 移位”后，PSA 的 im2col 链路能继续执行到后续阶段（不再出现目的端全 0）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- ExtParams 重载的 no-op 只在 310P/CANN 9.0.0 上验证；旧重载、`DataCopyPad` 的其他模板组合、其他 CANN 版本未验证。
- “对齐 + 移位”要求 UB 能放下 `CHUNK + 8` 个元素；超大行必须分块，分块边界要保证每块 `m` 是 8 的倍数。
- 向量元素偏移在 m200 上验证可用；其他平台的 `LocalTensor::operator[]` 行为未验证。
- 不要把本卡写成“只有某些长度/对齐下丢数据”：对齐的 `offs=0, n=8` 同样全 0，失败面是整段 no-op。

**未决项**：

1. 用旧重载 `DataCopyPad(dst, src, DataCopyParams, DataCopyPadParams)` 做同样的探针，确认它是否也 no-op（如果可用，可作为非对齐拷贝的备选）。
2. 在 310P 的其他 CANN 版本上复测，确认是否是版本回归。

## 坏实践

- 依赖 `DataCopyPad` / `DataCopyExtParams` 做 ragged 搬运而不先检查 SDK 的 `IsDataCopyPadSupport` guard。
- 看到 ExtParams 重载编译通过、运行不报错就认为 API 可用——目的端可能整段 no-op / 全 0。
- 用对齐良好的 case 通过，当作该 API 在非对齐长度下可用的证据。
