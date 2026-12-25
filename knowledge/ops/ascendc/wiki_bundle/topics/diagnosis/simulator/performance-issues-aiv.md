# Vector Core (AIV) Performance Issues

AIV-side pipeline bound diagnosis and fix solutions. All metric paths refer to fields in `summary.json`.

> **Reading order**: scan the Quick Reference Table for a row matching your symptoms, then jump to the section number in the rightmost column. Section numbers `§N.M` are greppable verbatim across this file.

---

## Quick Reference Table

| Issue | Detection metric | Threshold | Fix | Section |
|-------|------------------|-----------|-----|---------|
| UB-bouncing pattern (applies regardless of dominant pipe) | `ub_traffic_ratio` OR `SIMD_LdStIPC / SIMD_ExecIPC` | `≥ 1.0` OR `≥ 0.7` (with `RVECEX_count > 0`) | VF RegAPI (intermediates in registers) | §1.1 |
| VECTOR Bound — low compute IPC, independent ops | `aiv_vector_instructions.SIMD_ExecIPC` | `< 1.2` AND compute body has parallel streams | Reorder for compiler dual-issue | §1.2a |
| VECTOR Bound — low compute IPC, dependency chain | `aiv_vector_instructions.SIMD_ExecIPC` | `< 1.2` AND compute body is sequential | Route to §1.1 (RegAPI) | §1.2b → §1.1 |
| MTE2 Bound — no overlap | `pipeline_overlap.AIV0_MTE2_vs_AIV0_VEC` | `< 0.05` | Enable double buffer (`bufNum=2`) | §2.1 |
| MTE2 Bound — setup-bound per iter | `pipeline_overlap.AIV0_MTE2_vs_AIV0_VEC` AND `dominant_pipeline_util` | `0.05–0.60` AND util `< 0.70` | Increase `ubFactor` (batch rows) | §2.2 |
| MTE2 Bound — small DMA granularity | `bandwidth.AIVx_MTE2_OUT_TO_UB.avg_transaction_gbps` | very low | UB batching | §2.3 |
| MTE2/MTE3 Bound — pipeline too shallow, UB has room | `AIVx_MTE2.mean` dominant AND `bufNum == 2` in source AND UB not full | transfer per loop is not tiny | Grow buffer depth (`bufNum` 4–8) | §2.4 |
| MTE3 Bound — store-side overlap absent | `pipeline_overlap.AIV0_MTE3_vs_AIV0_VEC` | `< 0.30` | Double buffer `VECOUT`; fuse downstream consumer | §3.1, §3.2 |
| MTE3 Bound — many small stores in a gather/scatter loop | `AIVx_MTE3.mean` elevated AND per-row `asc_copy_ub2gm` store in source AND dst contiguous | per-row stores, contiguous destination | Accumulate rows in UB, one large store | §3.3 |
| SCALAR Bound — register spill (AIV) | `scalar_instructions.AIV0.load_store_ratio` | `≥ 0.30` | Local vars, shrink live ranges | §4.1 |
| SCALAR Bound — loop overhead | `load_store_ratio < 0.30` + low `SCALAR_vs_VEC` overlap | scalar serial with VF compute | Increase `ubFactor`, unroll | §4.2 |
| SCALAR Bound — backpressure from SIMD | `pipeline_overlap.AIV0_SCALAR_vs_AIV0_VEC` | high AND `load_store_ratio < 0.30` | Treat as VECTOR Bound | §4.3 |
| SCALAR Bound — irregular gather/scatter loop | `AIVx_SCALAR` dominant + `load_store_ratio < 0.30` + per-element address from index | scalar address arithmetic on non-contiguous access | Rewrite gather as SIMT (`asc_vf_call`) | §5.1 |
| SCALAR Bound — serial-dependency scalar scan | `AIVx_SCALAR` dominant + loop-carried dependency in source | each iteration depends on previous (histogram, scan) | Decompose into independent per-position checks, run as SIMT | §5.2 |
| SIMD VF call fragmentation (broadcast-like pattern) | `simd_vf_metrics.rvecsu_overhead_ratio` OR `simd_vf_metrics.vf_executions_per_core` | `> 0.15` OR `> 8` | Fold outer loops into one `asc_vf_call` | §6.1 |
| SIMD VF serial dependency (reduce-like, latency-bound) | `simd_vf_metrics.vf_stall_ratio` (primary) + `rvecsu_overhead_ratio` + `vf_executions_per_core` + `rv_vst/(rv_vadd+rv_vmax)` + `aiv_vector_instructions.SIMD_ExecIPC` | `> 0.20` AND `< 0.15` (rule out §6.1) AND `≤ 8` (rule out §6.1) AND `≤ 0.5` (reduce, not broadcast) AND `< 0.7` (corroborating) | Multi-accumulator unroll | §6.2 |
| SIMD VF binary foldable (reduce_sum, axis=1) | `simd_vf_metrics.pattern_signals.rv_vcadd` AND `rvecex_per_vf` AND `rv_vadd/rv_vcadd` ratio | `> 0` AND `> 4` AND `>= 4.0` (linear, not already binary) | Binary folding, `foldPoint = VL_B32 × 2` | §6.3 |

> **Missing-section note**: if `bandwidth` is missing, the §2.3 row will not trigger by itself — `pipe_utilization.AIVx_MTE2.mean` being dominant alongside §2.1 / §2.2 overlap states is the fallback.

> **Starting thresholds note (aiv §6.2)**: `vf_stall_ratio` threshold `0.20` is a starting point. See aiv §6.2 Pitfalls and §9 "Known limitations" in `performance-metrics-reference.md`. Verify against production shapes before treating it as final.

---

## 1. VECTOR Bound

### Problem Description

`AIVx_SIMD` has the highest utilization among all AIV pipelines, indicating the vector compute unit is the bottleneck.

> **§1.1 applies more broadly than the VECTOR Bound umbrella.** The UB-bouncing pattern (intermediates spilling to UB between compute ops) hurts throughput regardless of which pipe is formally dominant. If the `SIMD_LdStIPC / SIMD_ExecIPC ≥ 0.7` trigger fires AND the kernel has substantial vector compute (`aiv_vector_instructions.RVECEX_count > 0`), apply §1.1 (RegAPI) — even when SIMD isn't the dominant pipe. The other §1.x sub-issues (low IPC investigations) do require SIMD to be dominant.

### Detection Criteria

| Metric | Path | Condition | Description |
|--------|------|-----------|-------------|
| SIMD utilization | `pipe_utilization.pipeline_util_summary.AIV0_SIMD.mean` | Highest among AIV pipes | Vector unit is dominant |
| UB traffic ratio (total) | `aiv_vector_instructions.ub_traffic_ratio` | `≥ 1.0` | More UB read/write-backs than compute instructions |
| UB traffic per busy cycle | `aiv_vector_instructions.SIMD_LdStIPC / SIMD_ExecIPC` | `≥ 0.7` | On every busy SIMD cycle a load/store rides along compute — UB bouncing pattern |
| Compute IPC | `aiv_vector_instructions.SIMD_ExecIPC` | `< 1.2` | Poor dual-issue utilization |

### Fix Method

#### §1.1 Excessive UB traffic (`ub_traffic_ratio ≥ 1.0` OR `SIMD_LdStIPC / SIMD_ExecIPC ≥ 0.7`)

Intermediate results are written to UB between compute steps instead of staying in registers. Each UB write-back costs extra instructions and memory cycles.

> **Why two triggers**: `ub_traffic_ratio` is a kernel-wide count ratio. It can stay under 1.0 even when bouncing is heavy (e.g. when the dependency chain is shorter than the buffer-resident operands). `SIMD_LdStIPC / SIMD_ExecIPC` normalizes per busy cycle and catches the bouncing pattern earlier — if compute and load/store are firing in lockstep within busy cycles, intermediates are flowing through UB regardless of the kernel-total ratio. Apply this fix if **either** trigger fires.

**Fix**: Use VF Reg C API — keeps intermediate values in registers, writes to UB only at the end.

> **Read the C API documentation before rewriting.** Use `vector_float`, `vector_bool`, `asc_loadalign` / `asc_storealign` and masked Reg arithmetic inside `__simd_vf__` functions. Exact signatures and supported types come from `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/` and `asc-devkit: include/c_api/reg_compute/`; do not substitute C++ tensor or queue interfaces.
```cpp
vector_float xReg, tmpReg, yReg;
uint32_t remaining = 32;
vector_bool mask = asc_update_mask_b32(remaining);
asc_loadalign(xReg, xAddr);
asc_mul(tmpReg, xReg, xReg, mask);
asc_add(yReg, tmpReg, xReg, mask);
asc_storealign(yAddr, yReg, mask);
```

> The float Reg examples below run inside `__simd_vf__` functions with valid masks and 32-byte-aligned, padded UB storage. Register `asc_leakyrelu` supports `half` and `float`; other operations have their own documented type sets, not a shared complex-type guarantee.

> **Convert the whole compute chain, not just part of it.** The win comes from never materializing intermediates in UB, so the *entire* chain must stay in registers — load once, compute through, store once. Converting only a few ops while leaving the heaviest ones in membase keeps the dominant UB traffic **and** adds VF-scope entry/exit overhead, so the partial fix can run **slower** than the membase version. Don't leave membase scratch buffers behind for the steps you registerized.

**Verification after the fix**: `SIMD_LdStIPC / SIMD_ExecIPC` should drop sharply (toward ~0.2); `ub_traffic_ratio` should also drop; `SIMD_ExecIPC` should rise. If they don't, only part of the chain was registerized (see the note above) — `kernel_total_clocks` may even regress.

**Related Skills**:

📖 **Read this first** — Reg C API signatures: `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/`; VF entry: `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/vf_call/asc_vf_call.md`. The example uses `float` UB pointers and `vector_float`; reserve a complete 256-byte register block for each load, even when only 32 lanes are active.

#### §1.2 Low compute IPC (`SIMD_ExecIPC < 1.2`)

SIMD dual-issue requires two independent instructions (e.g., Add + Mul) to be schedulable in the same cycle. Low IPC has two structurally different causes — pick the fix by inspecting the compute body:

**§1.2a — Independent ops that the compiler isn't interleaving**: the kernel has parallel compute streams (e.g. multiple unrelated tensors processed in the same loop) but they're written sequentially so the compiler can't dual-issue. Reorder the source so independent ops are adjacent.

**§1.2b — True data-dependency chain** (each op consumes the previous result, e.g. `asc_mul → asc_reduce_sum → asc_sqrt → asc_div → asc_mul`): interleaving is impossible — there are no independent ops to pair. The fix here is **not §1.2**, it is **§1.1 RegAPI** — keeping the chain's intermediates in registers shortens per-op latency and raises effective IPC even though the chain stays serial. Route to §1.1.

To distinguish: grep the compute body for tensor names. If the same tensor flows from output of one op into input of the next, repeatedly → §1.2b → use §1.1.

> **SIMT note**: if the kernel uses SIMT (scatter/gather, irregular access patterns), check `SIMT_ExecIPC` and `SIMT_BranchIPC` alongside `SIMD_ExecIPC`. Low `SIMT_BranchIPC` indicates branch-heavy divergence. Note that `RVECEX_count` / `RVECLD_count` / `RVECST_count` are shared counters — `ub_traffic_ratio` does not separate SIMD from SIMT contributions.

---

## 2. MTE2 Bound (AIV side)

### Problem Description

`AIVx_MTE2` (Global Memory → UB data load) has the highest AIV utilization. Data movement is the bottleneck, not compute.

### Detection Criteria

| Metric | Path | Condition |
|--------|------|-----------|
| MTE2 utilization | `pipe_utilization.pipeline_util_summary.AIV0_MTE2.mean` | Highest or near-highest among AIV pipes |
| MTE2 vs VEC overlap | `pipeline_overlap.AIV0_MTE2_vs_AIV0_VEC` | See sub-cases below |
| Avg transaction bandwidth | `bandwidth.AIV0_MTE2_OUT_TO_UB.avg_transaction_gbps` | Very low → small DMA granularity |

### Fix Method

#### §2.1 No overlap (`AIV0_MTE2_vs_AIV0_VEC < 0.05`)

Double buffer is not working or not enabled. MTE2 and SIMD execute serially.

> **Precondition check — grep the source first**: if `BUF_NUM ≥ 2` and two non-overlapping UB slots are **already** reserved in the kernel, the issue is not buffer count. The three common reasons overlap stays `< 0.05` with double buffer already enabled:
> - **Too few iterations per worker** (typically `< 3`) — pipeline can't reach steady state because warmup/drain dominates. Symptom: `dominant_pipeline_util` low (`< 0.50`) across all pipes, `kernel_instructions_executed` low relative to shape. Often a side-effect of an over-aggressive `ubFactor` (see §2.2) on a small problem shape. Fix is shape-side, not buffer-side: either reduce `ubFactor` so more iterations survive, or run on a representative production shape.
> - **Producer/consumer events misordered** — buffer count is right but synchronization breaks pipelining. Pair `asc_sync_notify` / `asc_sync_wait` for MTE2→V readiness and V→MTE3 readiness; before reuse, wait for every previous reader/writer of the slot. Each slot needs a balanced event lifecycle.
> - **Buffer too shallow** — `bufNum == 2` works but isn't deep enough to saturate the transfer pipeline, and UB has spare room. This is common on compute-light kernels where the `< 0.05` overlap reading is an artifact (no VF compute — SIMD/SIMT ≈ 0), not evidence the buffer count is fine. Go to **§2.4** to grow buffer depth.

> **Compute-light kernels (no VF compute — `AIVx_SIMD.mean` & `AIVx_SIMT.mean` < 0.05)**: this trigger still correctly points to "enable double buffer", but the real win is the MTE2↔MTE3 overlap, not MTE2↔VEC. After the fix `AIV0_MTE2_vs_AIV0_VEC` stays near zero (no VF compute to overlap with) — verify via `kernel_total_clocks` drop, not the overlap metric. See [metric scope and provenance](../metric-sources.md).

**Fix (default case, `BUF_NUM = 1` in source)**: Reserve two UB slots and correctly pair producer/consumer events. The pointer selection below is not an allocator or a complete double-buffer protocol; pipeline the transfers/compute and guard slot reuse explicitly. See `asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/asc_sync_notify.md` and `asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/asc_sync_wait.md`.

```cpp
uint32_t slot = tileIndex % 2;
__ubuf__ float* xTile = xUbBase + slot * tileElements;
__ubuf__ float* yTile = yUbBase + slot * tileElements;
```

**Related Skills**:

For double buffering, ask Kernel API query（`skill:asc-harness-query-find-kernel-apis`） for event and synchronization constraints on the target SoC and SDK.

#### §2.2 Partial overlap, per-iteration setup dominates (`AIV0_MTE2_vs_AIV0_VEC` between 0.05 and 0.60)

Double buffer is enabled but the kernel processes too few rows per loop iteration — DMA startup latency per iteration dominates the actual byte-transfer time, and per-iteration scalar bookkeeping spreads across all pipes. Symptom: MTE2 dominant, but `dominant_pipeline_util < 0.70` and all 3–4 AIV pipes hover in a 0.30–0.60 band (no single pipe saturated).

**Sub-zones**:
- `0.05–0.30` — double buffer may not be fully effective (recently enabled, or queue depth too small). First confirm `bufNum=2` and `asc_sync_notify`/`asc_sync_wait` pairing are correct, then increase `ubFactor`.
- `0.30–0.60` — double buffer is working but each iteration is too small. The fix is `ubFactor` alone. Confirm `BUF_NUM ≥ 2` and a multi-row UB allocation pattern is **not** already in the source — otherwise see "When NOT to apply" below.

**Fix**: Increase `ubFactor` (number of rows processed per UB loop iteration) so each DMA transfer covers more data and per-iteration scalar overhead amortizes.

```
ubFactor = (ubSize - fixedSize) / linearCoef
```

`fixedSize` = UB bytes that don't scale with `ubFactor` (e.g. `gammaBuf_` if gamma is row-shared). `linearCoef` = per-row UB bytes × `BUF_NUM` summed across queues. A larger `ubFactor` means fewer, larger DMA transactions and fewer outer-loop iterations.

```cpp
// ❌ Before — 1 row per iteration
for (int64_t loop = 0; loop < tilingData->a; loop++) {
    CopyInX(loop);                          // DMA: 1 row
    Compute();                              // setup + 1-row work
    CopyOut(loop);
}

// ✅ After — ubFactor rows per iteration
for (int64_t loop = 0; loop < CeilDiv(a, ubFactor); loop++) {
    CopyInX(loop, ubFactor);                // DMA: ubFactor rows
    Compute(ubFactor);                      // setup amortized over ubFactor rows
    CopyOut(loop, ubFactor);
}
```

**When NOT to apply**:
- Source already batches multiple rows per UB iteration — `ubFactor` is at the UB capacity ceiling. Next step is structural (e.g. fuse with downstream consumer, reduce intermediate UB tensors).
- `dominant_pipeline_util ≥ 0.80` — kernel is genuinely pipe-bound, not setup-bound. Look at the dominant pipe's own bottleneck (e.g. HBM bandwidth ceiling).

> **Watch out — pipeline collapse on small shapes**: increasing `ubFactor` reduces the number of outer-loop iterations per worker. If `iterations_per_worker = ceil(rows_per_worker / ubFactor) < 3`, `BUF_NUM=2` can no longer hide MTE2 behind VF compute because warmup/drain dominates. Symptom after applying this fix: `AIV0_MTE2_vs_AIV0_VEC` crashes back to near-zero, all pipe utilizations drop, but `kernel_total_clocks` still goes down (per-iter scalar overhead saved). On large shapes this doesn't happen — pipeline stays saturated.
>
> If after this fix `kernel_total_clocks` did **not** improve, `ubFactor` was too aggressive — back it off. If clocks improved but overlap dropped to near-zero, the trade-off worked on this shape but **don't trigger §2.1 on the new overlap reading** — it's a false positive (see §2.1 precondition check). Re-verify on a production-representative shape if available.

#### §2.3 Small DMA granularity (`avg_transaction_gbps` very low)

Even with double buffer, each individual DMA request transfers very little data. Startup overhead per transaction dominates, and adding more buffers will not help.

**Fix**: UB batching — accumulate multiple rows in UB per transfer, reducing the number of DMA requests.

```cpp
constexpr uint32_t BATCH = 8;
for (uint32_t row = 0; row < rows; row += BATCH) {
    uint32_t batchRows = rows - row < BATCH ? rows - row : BATCH;
    asc_copy_gm2ub(ubBuf, gmBuf + row * rowLen,
        batchRows * rowLen * sizeof(float));
    asc_sync_notify(PIPE_MTE2, PIPE_V, EVENT_ID0);
    asc_sync_wait(PIPE_MTE2, PIPE_V, EVENT_ID0);
    asc_vf_call<ComputeVF>(ubBuf, batchRows, rowLen);
    asc_sync_notify(PIPE_V, PIPE_MTE2, EVENT_ID1);
    asc_sync_wait(PIPE_V, PIPE_MTE2, EVENT_ID1);
}
```

Here `gmBuf` is `__gm__ float*`, `ubBuf` is a pre-reserved `__ubuf__ float*`, and `ComputeVF` is an application-defined `__simd_vf__` function that processes the entire batch in place. Reserve aligned capacity for `BATCH * rowLen` elements; `rowLen * sizeof(float)` must be a multiple of 32. The waits guard producer/consumer order and UB reuse; this serial batching example is not a complete overlapped double-buffer schedule. DMA size is in bytes: `asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub/asc_copy_gm2ub_arch_3510.md`.

#### §2.4 Pipeline too shallow — grow buffer depth (`bufNum` > 2)

Double buffer (`bufNum = 2`) is enabled and working, but two in-flight buffers don't keep the transfer pipeline full: the next MTE2 load can't start until a buffer frees up, so MTE2 still dominates. When UB has spare capacity, a **deeper** queue (more in-flight buffers) lets consecutive transfers overlap each other and the opposite-direction MTE3, raising effective bandwidth. This is a distinct knob from `ubFactor` (§2.2, rows *per* transfer) and UB batching (§2.3, bytes per transfer) — here the transfer size is unchanged; only the number of buffers grows.

### Detection Criteria

| Metric | Path | Condition |
|--------|------|-----------|
| MTE2 (or MTE3) dominant | `pipe_utilization.pipeline_util_summary.AIVx_MTE2.mean` | dominant or near-highest |
| Double buffer already on | kernel source | `bufNum == 2` on the input/output queues |
| No imbalance | `top_level_diagnosis.imbalance_ratio` | `≤ 1.3` |
| No register spill | `scalar_instructions.AIVx.load_store_ratio` | `< 0.30` |
| UB has spare room | kernel source: reserved UB region sizes vs UB capacity | 2 buffers don't fill UB |

There is **no single metric trigger** — this is a structural call. On compute-light kernels the `*_vs_VEC` overlaps are an artifact (no VF compute — SIMD/SIMT ≈ 0, see [metric scope and provenance](../metric-sources.md)) and cannot confirm or deny shallow buffering; lean on "MTE pipe dominant + UB not full + per-loop transfer is not tiny".

### Fix Method

Grow `bufNum` past 2, sizing it adaptively so each buffer still holds one loop's worth of data:

```cpp
uint32_t bufNum = 2;
while (bufNum < MAX_BUF_NUM && ubSize / (bufNum + 1) >= perLoopBytes) {
    ++bufNum;
}
__ubuf__ uint8_t* slotAddr = xUbBase + (loopIndex % bufNum) * perLoopBytes;
```

The depth calculation assumes `ubSize` is the remaining budget after all other buffers, alignment and padding. It only selects pre-reserved slots; it does not allocate UB or manage event lifetimes.

### When NOT to Apply

- **Per-transfer is tiny** (small `cols`, `avg_transaction_gbps` very low) — startup latency, not transfer time, is the wall; more buffers can't hide a fixed per-DMA launch cost. Use §2.3 UB batching (fewer, larger transfers) instead.
- **UB already full at `bufNum = 2`** — no room to deepen; reduce per-loop size or batch the store side (§3).
- **Diminishing returns** — past `bufNum ≈ 6–8` overlap is near its limit and shrinking each buffer can introduce other overhead; stop when `kernel_total_clocks` flattens.

### Verification after the fix

- `kernel_total_clocks` should drop.
- Absolute MTE2 busy time (`AIVx_MTE2.mean × kernel_total_clocks`) should drop, even if the *ratio* moves less.
- The dominant pipe may shift to the next bottleneck (e.g. SCALAR) — that is **exposure**, not regression (confirm via flat absolute scalar counts). Re-diagnose from the top against the new profile.

---

## 3. MTE3 Bound (AIV side)

### Problem Description

`AIVx_MTE3` (UB → Global Memory store) has high utilization relative to compute. Output writeback is the bottleneck.

### Detection Criteria

| Metric | Path | Condition |
|--------|------|-----------|
| MTE3 utilization | `pipe_utilization.pipeline_util_summary.AIV0_MTE3.mean` | High relative to SIMD |
| MTE3 vs VEC overlap | `pipeline_overlap.AIV0_MTE3_vs_AIV0_VEC` | < 0.30 → no effective overlap |

### Fix Method

#### §3.1 Increase overlap (double buffer `VECOUT`)

MTE3 (store) can overlap with VF compute when the output queue has double buffering. If `AIV0_MTE3_vs_AIV0_VEC < 0.30`, check that `VECOUT` queue also uses `bufNum=2`.

> **Compute-light kernels (no VF compute — `AIVx_SIMD.mean` & `AIVx_SIMT.mean` < 0.05)**: `AIV0_MTE3_vs_AIV0_VEC` reads near zero regardless of double buffering — there is no VF compute to overlap with, and the relevant overlap (MTE3↔MTE2) is not exposed. Don't read low `MTE3_vs_VEC` as "no overlap" on such kernels; verify store-side fixes via `kernel_total_clocks`. See [metric scope and provenance](../metric-sources.md).

#### §3.2 Reduce output size (fuse downstream consumer)

If the kernel produces a large intermediate output that is immediately consumed, consider fusing the consumer operation to eliminate the store entirely.

#### §3.3 Batch irregular-gather stores (many small stores → one large store)

In a gather/scatter kernel the **source** is non-contiguous (each row is fetched from a different `rowIdx`), so the copy-in must stay row-by-row. But the **destination** is usually contiguous (rows land in sorted/output order). When the kernel also stores per-row, MTE3 fires one small DMA per row — each pays full launch latency, and the per-row store carries scalar address/sync bookkeeping. Accumulating the gathered rows in UB and writing them out in **one large contiguous DMA** collapses both costs.

This is the store-side counterpart of §2.3 UB batching: apply it when the load must stay per-row (non-contiguous source) but the store need not.

### Detection Criteria

| Metric | Path | Condition |
|--------|------|-----------|
| MTE3 elevated | `pipe_utilization.pipeline_util_summary.AIVx_MTE3.mean` | high relative to MTE2 / others |
| Per-row store in source | kernel source | an `asc_copy_ub2gm(gm + offset, ub, rowBytes)` inside the gather loop, one call per row |
| Destination contiguous | kernel source | output rows are written in consecutive offsets |

No single metric is sufficient — confirm by reading the gather loop. On compute-light kernels the `*_vs_VEC` overlaps are an artifact (no VF compute — SIMD/SIMT ≈ 0, see [metric scope and provenance](../metric-sources.md)) and cannot diagnose this.

### Fix Method

```cpp
for (uint32_t row = 0; row < curLoopElements; ++row) {
    int64_t src = rowIdx[row] / k * cols;
    asc_copy_gm2ub(xLocal + row * cols, xGm + src, cols * sizeof(float));
}
asc_sync_notify(PIPE_MTE2, PIPE_MTE3, EVENT_ID0);
asc_sync_wait(PIPE_MTE2, PIPE_MTE3, EVENT_ID0);
asc_copy_ub2gm(yGm + dstBase, xLocal, curLoopElements * cols * sizeof(float));
asc_sync_notify(PIPE_MTE3, PIPE_S, EVENT_ID1);
asc_sync_wait(PIPE_MTE3, PIPE_S, EVENT_ID1);
```

Here `xLocal` is a pre-reserved `__ubuf__ float*` with capacity for all rows; `xGm` and `yGm` are `__gm__ float*`. Source/destination row offsets and byte counts must satisfy the 32-byte DMA alignment constraints. The final wait prevents reuse before output completes. See `asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub/asc_copy_gm2ub_arch_3510.md`, `asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_ub2gm/asc_copy_ub2gm_arch_3510.md` and `asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/asc_sync_notify.md`.

### Verification after the fix

- `AIVx_MTE3.mean` and its absolute busy time (`mean × kernel_total_clocks`) should drop sharply.
- `scalar_instructions.AIVx.total_count` should also drop — per-row store bookkeeping is gone (this is a *real* scalar reduction, not exposure; confirm via the absolute count).
- `kernel_total_clocks` should drop.
- The dominant pipe often shifts to / stays SCALAR (the gather/histogram scalar loops). If it does, route to §4.2 — or, for irregular access patterns, consider a SIMT rewrite (see §5).

### When NOT to Apply

- **Destination is also non-contiguous** (scatter to scattered offsets) — there is no single large store to batch into.
- **UB can't hold `curLoopElements × cols`** — reduce the per-loop element count, or keep a moderate batch (`BATCH` rows per store) rather than the whole loop.

---

## 4. SCALAR Bound (AIV side)

### Problem Description

`AIVx_SCALAR` has elevated utilization. On AIV cores, this typically means the scalar control-flow overhead (loop counters, address calculations) is disproportionately large relative to vector compute, or register spill is occurring.

### Detection Criteria

| Metric | Path | Threshold | Description |
|--------|------|-----------|-------------|
| SCALAR utilization | `pipe_utilization.pipeline_util_summary.AIV0_SCALAR.mean` | Significantly above AIV0_SIMD | Scalar overhead is dominant |
| Load/store ratio | `scalar_instructions.AIV0.load_store_ratio` | ≥ 0.30 | Register spill on AIV core |
| SCALAR vs VEC overlap | `pipeline_overlap.AIV0_SCALAR_vs_AIV0_VEC` | See sub-cases below | Distinguishes backpressure from genuine scalar overhead |

### Fix Method

**§4.1 Register spill (`load_store_ratio ≥ 0.30`)**

> **Calibration check — confirm with absolute counts**: `load_store_ratio` is a denominator-sensitive metric. After a vector-side fix (e.g. §1.1 RegAPI) that reduces total scalar bookkeeping, the ratio can rise even though absolute `scalar_instructions.AIV0.load_count + store_count` dropped. Before applying §4.1, compare absolute load+store counts against the previous profile. If absolute counts are flat or falling, the elevated ratio is a reshuffling artifact and §4.1 does not apply.
- Reduce variable live ranges: define variables close to their use site
- Replace class member variables with local variables inside the compute loop
- Avoid passing large structs; use pointer/reference or unpack fields locally

**§4.2 Loop scalar overhead (`load_store_ratio < 0.30`, `AIV0_SCALAR_vs_AIV0_VEC` low)**

Scalar and SIMD are running serially — each loop iteration does scalar bookkeeping, then vector compute, with no overlap. Scalar overhead is proportionally large because tiles are small.

**Fix**: Increase `ubFactor` so each loop iteration processes more data per scalar setup cost. Unroll inner loops if the trip count is small and known at compile time.

**§4.3 SIMD backpressure (`load_store_ratio < 0.30`, `AIV0_SCALAR_vs_AIV0_VEC` high)**

SCALAR and SIMD are running simultaneously — SIMD is the actual bottleneck and its full issue queue is blocking scalar dispatch, inflating scalar cycle counts.

**Diagnosis**: If `AIV0_SCALAR_vs_AIV0_VEC > 0.50` and `AIV0_SIMD.mean > 0.50`, treat as VECTOR Bound. Fixing the VECTOR bottleneck (RegAPI, double buffer) will normalize SCALAR utilization.

> **Note**: Check both `AIV0_SCALAR_vs_AIV0_VEC` and `AIV1_SCALAR_vs_AIV0_VEC` (cross-core pair present in summary.json) to confirm the pattern is consistent across AIV cores.

---

## 5. SCALAR Bound — rewrite as SIMT (irregular access / serial dependency)

### Problem Description

The kernel is `AIVx_SCALAR` dominant with `load_store_ratio < 0.30` (no spill), and §4.2's lever (increase `ubFactor`, unroll) has hit its ceiling because the scalar hot loop is **fundamentally not vectorizable** with SIMD — either it does per-element address arithmetic on a **non-contiguous** access pattern (gather/scatter), or it carries a **loop-to-loop dependency** (each iteration reads state written by the previous one, e.g. a histogram boundary scan). SIMD needs contiguous, aligned, independent operands; neither pattern provides them.

The SIMT (Single Instruction Multiple Threads) model fits both: many threads each handle independent elements and can read **Global Memory directly** (no MTE2 staging into UB first), with thread-private registers instead of UB scratch. On dav-3510 / Ascend 950 SIMT runs on the AIV cores and appears in `summary.json` as a **separate `AIVx_SIMT` pipeline** — not under `AIVx_SIMD`.

### Detection Criteria

| Metric | Path | Condition |
|--------|------|-----------|
| SCALAR dominant | `pipe_utilization.pipeline_util_summary.AIVx_SCALAR.mean` | dominant or highest |
| Not register spill | `scalar_instructions.AIVx.load_store_ratio` | `< 0.30` (rules out §4.1) |
| §4.2 exhausted | kernel source | rows-per-iter already large / loop unrolled, scalar still dominant |
| Hot loop is irregular or serial | kernel source | per-element address from an index (§5.1), **or** loop-carried dependency (§5.2) |

This is a structural call confirmed by reading the hot loop, not a single metric. The `*_vs_VEC` overlaps do not help (no VF compute — SIMD/SIMT ≈ 0 on such kernels — see [metric scope and provenance](../metric-sources.md)).

### Fix Method

#### §5.1 Irregular gather/scatter → SIMT direct GM access

Each thread computes its own source offset from the index and reads `x` straight from GM. Use a 2-D thread layout: dim-0 spreads threads across the discrete row indices, dim-1 across the contiguous `cols`.

```cpp
asc_vf_call<GatherOutSimt>(dim3(32, 32, 1),
    curLoopElements, cols, magic, shift, xGmAddr, rowIdxLocalAddr, xLocalAddr);
```

#### §5.2 Serial-dependency scalar scan → independent per-position SIMT checks

Break the loop-carried dependency into a test that depends only on a position and its neighbours, so every position is independent and threads can run in parallel. Example — histogram boundary detection: instead of carrying `lastExpertId` across iterations, each thread tests `expert[i] != expert[i-1]` (first occurrence) / `expert[i] != expert[i+1]` (last occurrence).

```cpp
// ❌ Serial scan: lastExpertId carried across iterations (cannot parallelize)
for (int i = 1; i < n; ++i)
    if (expert[i] != lastExpertId) { firstIdx[expert[i]] = i; lastExpertId = expert[i]; }

// ✅ SIMT: each position independent — boundary test on neighbours
asc_vf_call<ComputeExpertFirstIndexSimt>(dim3(SIMT_THREAD_NUM, 1, 1), n, ...);
// inside: for (i = tid; i < n; i += tnum)
//   if (i == 0 || expert[i] != expert[i-1]) firstIdx[expert[i]] = i;
```

The VF entry must use `__simt_vf__`; `dim3(32, 32, 1)` launches 1024 threads, within the documented limit. See `asc-devkit: docs/zh/api/SIMT-API/SIMD_SIMT_hybrid_programming_intro/extended_syntax/kernel_function_config.md`.

### Verification after the fix

- A new `AIVx_SIMT` pipeline appears in `pipe_utilization` and becomes the dominant pipe.
- `AIVx_SCALAR.mean` **and** `scalar_instructions.AIVx.total_count` drop sharply (the scalar loop is gone — confirm via the absolute count, this is real reduction not exposure).
- `AIVx_MTE2.mean` drops if §5.1 replaced an MTE2-staged gather with direct GM reads.
- `aiv_vector_instructions.RVECEX_count` rises sharply (SIMT execution shares this counter); `ub_traffic_ratio` typically drops (thread-private registers, not UB scratch).
- `SIMT_ExecIPC` / `SIMT_LdStIPC` / `SIMT_BranchIPC` populate. Low `SIMT_BranchIPC` flags branch divergence (the boundary `if`s) — the next tuning target.
- `AIVx_SIMD.mean` does **not** rise — SIMT is a distinct pipeline.

### When NOT to Apply

- **Large `H` / `cols` (large contiguous transfers)**: SIMT's direct GM→UB read bandwidth is **lower** than a bulk SIMD MTE2 DMA. SIMT wins for small, discrete, irregular packets; for large contiguous rows, deeper-buffered SIMD (§2.4) is faster. Verify by `kernel_total_clocks`, not by assuming SIMT is always better.
- **Access is regular and vectorizable**: use SIMD + VF RegAPI (§1.1), not SIMT — SIMD throughput on contiguous data beats SIMT.

**Related Skills**:

📖 SIMT / VF programming model and launch configuration: `asc-devkit: docs/zh/guide/programming_guide/advanced_programming/advanced_ai_core_programming_model/simd_simt_hybrid_programming/kernel_and_vf_functions.md`; `asc-devkit: docs/zh/api/SIMT-API/SIMD_SIMT_hybrid_programming_intro/extended_syntax/kernel_function_config.md`.

---

## 6. SIMD VF Code-Shape Patterns

### Problem Description

The kernel uses the SIMD VF (vector function) programming model — `__simd_vf__` functions launched via `asc_vf_call<>`. The `simd_vf_metrics` block in `summary.json` reports per-VF granularity, timing, IPC, overhead, work-per-VF, stall metrics, and `pattern_signals` (per-instruction-name counts for code-shape pattern detection). This section addresses **code-shape patterns** (how the VF is structured) rather than pipeline-bound issues. If the kernel uses memory-based vector C APIs without `asc_vf_call`, this section does not apply — see §1–§5 instead.

> **General principle: one VF per maximum data per core**. After any §6 optimization, verify that each VF processes **maximum data per core** — all tiles/chunks in a single `asc_vf_call`, not one call per tile. If `vf_executions_per_core > 8` AND `vf_avg_cycles` is low — tiles/chunks are fragmented into separate VF calls, creating overhead (PB parameter passing, scalar setup) that exceeds the parallelism gain. Fix: fold the tile/chunk loop **inside** the VF body (one `asc_vf_call` per core per iteration, processing all tiles/chunks). This applies to **all patterns** — broadcast (§6.1), reduce (§6.2), binary fold (§6.3). Multi-core increases `vf_total_executions` (more cores = more VF calls), but `vf_executions_per_core` normalizes for this — short VFs with high `vf_stall_ratio` indicate tile fragmentation, not serial dependency. Grey zone: `vf_executions_per_core ∈ (5, 8]` — do not re-trigger §6.1 or §6.2 based on vc alone.

> **Multi-core + VF fold coupling**: §6.1 fold effectiveness depends on rows per core — the VF inner loop needs multiple iterations to amortize pushq. If each core receives only 1 row (or 1 tile), the fold's inner loop runs once and is inert. Core count and fold are coupled: more cores = fewer rows per core = fold less effective but more parallelism; fewer cores = more rows per core = fold more effective but less parallelism. blockDim ranges from 1 to `min(coreNum, total_tiles)` — launching more cores than tiles leaves cores idle. Do not decide core count independently of the fold structure — co-optimize by comparing `kernel_total_clocks` across 2–3 blockDim values.

> **Grey-zone rule (apply BEFORE §6.2)**: if `simd_vf_metrics.vf_stall_ratio` is in `[0.10, 0.20]`, do **not** apply §6.2 (multi-accumulator unroll). Reasons: (1) the kernel may already be an optimized reduce (stall ratio dropped after unroll or binary folding); (2) it may be a short-chain reduce where unroll yields only a small gain and risks regression if applied repeatedly. Only §6.3 (binary folding) is permitted in the grey zone, and only when its independent pattern filter fires (`pattern_signals.rv_vcadd > 0` + `rvecex_per_vf > 4`). See §6.2 Pitfalls and §9 "Known limitations" in `performance-metrics-reference.md`.

### Detection Criteria

| Metric | Path | Condition |
|--------|------|-----------|
| SIMD VF block present | `simd_vf_metrics.vf_total_executions` | `> 0` (block exists and is non-empty) |
| Pattern — reduce_max | `simd_vf_metrics.pattern_signals.rv_vmax` OR `.rv_vcmax` | `> 0` → `reduce_max_like` |
| Pattern — reduce_sum | `simd_vf_metrics.pattern_signals.rv_vadd` (heavy) AND (`.rv_vcadd` OR `.rv_vstui`) | both `> 0` → `reduce_sum_like` |
| Pattern — elemwise | `simd_vf_metrics.pattern_signals.rv_vmul` OR `.rv_vmul_s` AND NOT `.rv_vcadd` AND NOT `.rv_vcmax` | `> 0` → `elemwise_like` |

> `simd_vf_metrics` is always present when the kernel has SIMD VFs (else the block is `{}`). `pattern_signals` exposes per-instruction-name counts directly in `summary.json` — no cross-file dependency.

### Fix Method

#### §6.1 VF call fragmentation (broadcast-like pattern)

Outer loops (e.g. row index `m`, broadcast axis `b`) are launched as **separate `asc_vf_call` invocations**, one per iteration. Each call pays full PB-parameter passing and aux-scalar setup, so `vf_total_executions` is high while each VF body is tiny. Inside the VF there is no serial dependency — `vf_stall_ratio` stays low. This is distinct from §6.2 (latency-bound): the bottleneck is launch overhead, not data dependency.

**Detection**:

| Metric | Path | Condition |
|--------|------|-----------|
| Aux-scalar overhead (primary) | `simd_vf_metrics.rvecsu_overhead_ratio` | `> 0.15` |
| VF executions per core (secondary) | `simd_vf_metrics.vf_executions_per_core` | `> 8` (catches fragmentation where rvecsu is low but many VF calls per core exist) |
| Stall ratio (rules out §6.2) | `simd_vf_metrics.vf_stall_ratio` | in grey zone `[0.10, 0.20]` |

**Fix**: fold the outer loop(s) into a single `asc_vf_call` — let the VF hardloop iterate over `m` (and `b`, …) internally. Pass `vfLoopM`, `vfLoopN`, etc. as parameters instead of re-launching.

```cpp
// ❌ Before — one asc_vf_call per row: vf_total_executions = M, high rvecsu_overhead_ratio
for (uint32_t m = 0; m < M; ++m) {
    asc_vf_call<ComputeVF>(xUb + m * nElemsAligned, aUb,
                           yUb + m * nElemsAligned, n, (n / 64 + (n % 64 != 0)));
}

// ✅ After — single asc_vf_call covers the whole tile; outer m-loop lives inside the VF
asc_vf_call<ComputeVF>(xUb, aUb, yUb, n, nElemsAligned,
                       static_cast<uint16_t>(M), (n / 64 + (n % 64 != 0)));
// Inside ComputeVF: both m and n loops live inside the VF hardloop.
// Loop order (n→m vs m→n) is a secondary optimization — see note below.
```

**Verification after the fix**:
- `simd_vf_metrics.vf_executions_per_core` drops toward ≤ 5 (not `cores × tiles × repeat`).
- `simd_vf_metrics.rvecsu_overhead_ratio` drops sharply.
- `simd_vf_metrics.vf_avg_cycles` rises (one VF does more work) but `kernel_total_clocks` drops.
- `simd_vf_metrics.vf_stall_ratio` should remain low (this was never a latency-bound case).
- **`kernel_total_clocks` must decrease** — if it increased, the optimization created more overhead than gain (likely tile fragmentation — see General principle above).

> **Loop order (secondary optimization after fold)**: For head_axis broadcast (`a[n]` shared across `m` rows), `n→m` (load `aReg` once per `n`-block, reuse for all `m` rows) is typically faster — each `n`-block loads `a` once instead of `m` times. For mid_axis with short broadcast axis (`b=3`), `b→n` (long inner loop) may be better — a short inner loop starves the pipeline. The choice depends on broadcast data size, inner-loop length, and main data contiguity. Verify with `vf_stall_ratio` and `kernel_total_clocks` — if `n→m` lowers both vs `m→n`, it's the right order.

> **Tail_axis broadcast — hardware broadcast load instead of scalar access**: When broadcast data is one scalar per row (`a[m]`, as in `y[m,n] = x[m,n] + a[m]`), use `asc_loadalign_brc_elem(aReg, aAddr + row)` to broadcast that scalar to all 64 float lanes, then `asc_add(yReg, xReg, aReg, mask)`. Keeping the scalar load inside the VF avoids scalar-side parameter passing. Fold the row loop into one VF. The broadcast source only needs dtype alignment; ordinary full-register loads still need aligned, padded UB rows. See `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_brc_elem.md` and `asc-devkit: include/c_api/reg_compute/load/loadalign.h`.
```cpp
__simd_vf__ void BroadcastVF(__ubuf__ float* dst, __ubuf__ float* src,
    __ubuf__ float* bias, uint32_t rows, uint32_t cols, uint32_t rowStride)
{
    for (uint32_t row = 0; row < rows; ++row) {
        vector_float biasReg;
        asc_loadalign_brc_elem(biasReg, bias + row);
        uint32_t remaining = cols;
        for (uint32_t col = 0; col < cols; col += 64) {
            vector_bool mask = asc_update_mask_b32(remaining);
            vector_float xReg, yReg;
            asc_loadalign(xReg, src + row * rowStride + col);
            asc_add(yReg, xReg, biasReg, mask);
            asc_storealign(dst + row * rowStride + col, yReg, mask);
        }
    }
}
```

**When NOT to Apply**:
- Outer-loop trip count is genuinely 1 (e.g. single-tile single-row kernel) — there is nothing to fold.
- The outer loop carries inter-iteration state that cannot be expressed as VF parameters (rare; refactor the VF body instead).

#### §6.2 VF serial dependency (reduce-like, latency-bound)

The VF body is a reduction `acc = op(acc, x[i])` — each step depends on the previous accumulator value, forming a serial chain. The pipeline stalls between dependent instructions: `vf_stall_ratio` is high, `SIMD_ExecIPC` is low. This is the SIMD-VF analogue of §5.2 (scalar serial scan), but inside a single VF — no SIMT rewrite is needed, just multi-accumulator unroll.

**Detection**:

| Metric | Path | Condition |
|--------|------|-----------|
| Stall ratio (primary trigger) | `simd_vf_metrics.vf_stall_ratio` | `> 0.20` (per-tick stall) |
| Low aux-scalar (rule out §6.1 fragmentation) | `simd_vf_metrics.rvecsu_overhead_ratio` | `< 0.15` |
| VF count per core (rule out §6.1 fragmentation) | `simd_vf_metrics.vf_executions_per_core` | `≤ 8` (high stall with many VF calls per core = fragmentation, not serial dep) |
| Pattern (required) | `simd_vf_metrics.pattern_signals` | `reduce_max_like` (`rv_vmax > 0` OR `rv_vcmax > 0`) OR `reduce_sum_like` (`rv_vadd > 0` AND `rv_vmul_s = 0` AND `rv_vmax = 0` AND `rv_vcmax = 0` AND `rv_vst / (rv_vadd + rv_vmax) ≤ 0.5`) |
| Compute IPC (secondary, corroborating) | `aiv_vector_instructions.SIMD_ExecIPC` | `< 0.7` (low for a latency-bound VF) |
| UB traffic (rule out §1.1 UB-bouncing) | `aiv_vector_instructions.ub_traffic_ratio` | `< 1.0` |

> Apply this fix if the **primary trigger** (`vf_stall_ratio > 0.20`) fires AND both fragmentation guards (`rvecsu_overhead < 0.15`, `vf_executions_per_core ≤ 8`) hold AND pattern matches reduce (`reduce_max_like` or `reduce_sum_like`). The `reduce_sum_like` definition includes `rv_vst / (rv_vadd + rv_vmax) ≤ 0.5` to distinguish reduce (accumulator, few stores) from broadcast (every result stored, ratio ~1.0). This catches `reduce_sum_ra` (cross-row sum) while excluding broadcast-like patterns that also have `rv_vadd > 0` but store every result. If fragmentation guards fail, route to §6.1 instead.

> Standard practice: 4 accumulators (`acc0..acc3`). If the chain is long enough that binary folding (§6.3) for `reduce_sum_like` applies, prefer §6.3 — it reduces step count, not just hides latency.

> §6.2 and §6.3 are **alternatives, not combinable**. §6.2 multi-accumulator unroll hides latency (same step count, 4 parallel chains). §6.3 binary folding reduces step count (fewer instructions). Combining both adds 4× register pressure without sufficient stalls to fill. **Decision rule**: if the pattern is `reduce_sum_like` with `rv_vcadd > 0` (ar-axis), apply §6.3; otherwise (reduce_max, reduce_sum ra-axis) apply §6.2.

**Fix**: split the single accumulator into 4 independent chains (`acc0..acc3`), each processing every 4th input. The four `asc_max`/`asc_add` instructions per iteration are independent — they fill each other's latency stalls. At the end, merge the four accumulators (3 extra `asc_max`/`asc_add` instructions). The max example requires `d0 >= 4`; use the single-accumulator form for fewer rows.

```cpp
vector_float accReg, inReg;
asc_loadalign(accReg, xAddr + chunk * VL_B32);
for (uint16_t row = 1; row < d0; ++row) {
    asc_loadalign(inReg, xAddr + row * d1Pad + chunk * VL_B32);
    asc_max(accReg, accReg, inReg, mask);
}
```

```cpp
vector_float acc0, acc1, acc2, acc3, in0, in1, in2, in3;
asc_loadalign(acc0, xAddr + chunk * VL_B32);
asc_loadalign(acc1, xAddr + d1Pad + chunk * VL_B32);
asc_loadalign(acc2, xAddr + 2 * d1Pad + chunk * VL_B32);
asc_loadalign(acc3, xAddr + 3 * d1Pad + chunk * VL_B32);
for (uint16_t group = 1; group < d0 / 4; ++group) {
    uint16_t row = group * 4;
    asc_loadalign(in0, xAddr + row * d1Pad + chunk * VL_B32);
    asc_loadalign(in1, xAddr + (row + 1) * d1Pad + chunk * VL_B32);
    asc_loadalign(in2, xAddr + (row + 2) * d1Pad + chunk * VL_B32);
    asc_loadalign(in3, xAddr + (row + 3) * d1Pad + chunk * VL_B32);
    asc_max(acc0, acc0, in0, mask);
    asc_max(acc1, acc1, in1, mask);
    asc_max(acc2, acc2, in2, mask);
    asc_max(acc3, acc3, in3, mask);
}
for (uint16_t row = d0 / 4 * 4; row < d0; ++row) {
    asc_loadalign(in0, xAddr + row * d1Pad + chunk * VL_B32);
    asc_max(acc0, acc0, in0, mask);
}
asc_max(acc0, acc0, acc1, mask);
asc_max(acc2, acc2, acc3, mask);
asc_max(acc0, acc0, acc2, mask);
asc_storealign(zAddr + chunk * VL_B32, acc0, mask);
```

**Verification after the fix**:
- `simd_vf_metrics.vf_stall_ratio` drops sharply (stalls are filled by parallel chains).
- `simd_vf_metrics.vf_executions_per_core` should be ≤ 5, not `colChunks × repeat`. If higher — colChunks are fragmented into separate VF calls; fold the colChunks loop **inside** the VF (one `asc_vf_call` per core per iteration, processing all colChunks).
- `aiv_vector_instructions.SIMD_ExecIPC` rises sharply (latency-bound VF moving toward compute-IPC saturation).
- `aiv_vector_instructions.RVECEX_count` rises slightly (extra merge instructions) — this is expected, not a regression.
- `kernel_total_clocks` drops; the magnitude scales with chain length — long chains benefit more than short ones. **If `kernel_total_clocks` increased, the optimization created more overhead than gain** — likely tile fragmentation (see General principle above).

#### §6.3 VF binary folding (reduce_sum, axis=1)

The VF reduces along the tail axis (`ar`): each row folds 4 VL-blocks sequentially into one accumulator. For `reduce_sum` only (floating-point add is *reassociable* — order changes results but only in low bits, controlled by relative tolerance), the 4 blocks can be folded pairwise at distance `foldPoint = VL_B32 × 2`, halving the serial step count from 4 to 2. This is distinct from §6.2 (multi-accumulator unroll): unroll hides latency without reducing step count; binary folding **reduces step count** (and instruction count, and improves pairwise-summation accuracy).

**Detection**:

| Metric | Path | Condition |
|--------|------|-----------|
| Pattern | `simd_vf_metrics.pattern_signals.rv_vadd` (heavy) AND `.rv_vcadd` | both `> 0` (confirms `reduce_sum` with inside-vector `asc_reduce_sum`) |
| Steps per VF | `simd_vf_metrics.rvecex_per_vf` | `> 4` (long enough that halving matters) |
| Linear fold (not already binary) | `rv_vadd / rv_vcadd` ratio | `>= 4.0` (linear = 4 chunks per row; binary = 3.0 — already optimized, do not re-trigger) |
| Cross-block mask handling in source | kernel source | tail-block `asc_add` followed by `asc_select` to preserve inactive accumulator lanes |

> **Why `rv_vcadd` is required (not just `rv_vstui`)**: `reduce_sum_like` (defined at the §6 top-level Detection Criteria) covers both `ar` (tail-axis reduce, signal `rv_vcadd` = inside-vector `asc_reduce_sum`) and `ra` (cross-row reduce, signal `rv_vstui` = unaligned scalar store). Binary folding requires pairwise chunk alignment along the tail axis — only `ar` provides this. **If only `rv_vstui > 0` (no `rv_vcadd`), the kernel is `ra`-axis reduce; do not apply §6.3, route to §6.2** (multi-accumulator unroll instead).

> Apply regardless of `vf_stall_ratio`. A short-chain `reduce_sum_ar_baseline` with near-peak IPC and low `vf_stall_ratio` still benefits from binary folding — the win comes from step reduction and instruction-count reduction, not from stall hiding. This is why §6.3's trigger is independent of stall metrics.

**Fix**: pairwise-fold chunks at distance `foldPoint`. With 4 chunks per row, fold `c0+c2` and `c1+c3` (layer 1), then `c0+c1` (layer 2). For the tail chunk, `asc_add` zeroes inactive lanes; `asc_select` explicitly restores those lanes from the previous accumulator. Do not treat `asc_add` as a merging operation on Ascend 950. The example requires three full chunks and a fourth tail chunk, padded storage for four 64-float loads, and `fullMask` / `lastMask` describing the full / final valid lanes. See `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_permute_sel/asc_select.md`.

```cpp
// ❌ Before — linear fold, 4 chunks per row sequentially, serial steps = 4
vector_float accReg, inReg;
asc_duplicate_scalar(accReg, 0.0f, fullMask);
for (uint16_t chunk = 0; chunk < rowChunks; ++chunk) {
    vector_bool mask = chunk + 1 == rowChunks ? lastMask : fullMask;
    asc_loadalign(inReg, xAddr + row * d1Pad + chunk * VL_B32);
    vector_float sumReg;
    asc_add(sumReg, accReg, inReg, mask);
    asc_select(accReg, sumReg, accReg, mask);
}
asc_reduce_sum(outReg, accReg, fullMask);
```

```cpp
// ✅ After — binary fold at foldPoint = VL_B32 × 2, serial steps = 2
vector_float c0, c1, c2, c3;
asc_loadalign(c0, xAddr + base + 0u * VL_B32);
asc_loadalign(c1, xAddr + base + 1u * VL_B32);
asc_loadalign(c2, xAddr + base + 2u * VL_B32);
asc_loadalign(c3, xAddr + base + 3u * VL_B32);
asc_add(c0, c0, c2, fullMask);                                                // layer 1, pair dist=128
vector_float sumReg;
asc_add(sumReg, c1, c3, lastMask);
asc_select(c1, sumReg, c1, lastMask);  // tail mask
asc_add(c0, c0, c1, fullMask);                                                // layer 2, serial steps = 2
asc_reduce_sum(outReg, c0, fullMask);
```

**Verification after the fix**:
- `aiv_vector_instructions.RVECEX_count` drops (binary fold uses fewer `Add` instructions per row).
- `simd_vf_metrics.vf_avg_cycles` drops sharply.
- `simd_vf_metrics.vf_executions_per_core` should remain ≤ 5 — if it increased, fold tile/chunk loops into one VF (see General principle above).
- `kernel_total_clocks` drops sharply. **If it increased, tile fragmentation is the culprit.**
- Host-side golden must use relative tolerance (e.g. `|got - ref| ≤ 1e-3 · (|ref| + 1)` with `double` accumulation) — binary folding reorders floating-point additions and changes low-bit rounding.

**When NOT to Apply**:
- **Reduce is `reduce_max`/`reduce_min`** (element selection, exact, no reassociation benefit) — binary folding does not reduce step count or improve accuracy; use §6.2 instead.
- **`rvecex_per_vf ≤ 4`** — too few steps to halve; binary fold adds load/register pressure without step-count win.
- **Reduce axis is `ra` (cross-row, one output per column chunk)** — `ra` does not fold pairwise along a tail axis; use §6.2 multi-accumulator unroll instead.

### Pitfalls

- **Single-threshold trigger on `vf_stall_ratio` catches strong serial chains but may miss weak ones.** Reduce on a long axis (≥ 8 serial steps, low IPC) produces a large stall that easily clears `> 0.20`; reduce on a short axis (3–7 serial steps, near-peak IPC) produces a smaller stall that may fall into the grey zone `[0.10, 0.20]` or even below `0.10` — yet the short-axis case is still optimizable (smaller but real gain). **Mitigation**: when pattern == `reduce_sum_like` AND `rvecex_per_vf > 4`, route to §6.3 (binary folding) regardless of `vf_stall_ratio` — binary folding's pattern filter is independent of stall metrics. For `reduce_max` on a short axis (no binary variant), inspect source for short accumulator chains (3–7 steps) and apply §6.2 with a smaller unroll factor (2 instead of 4) — accept this is a manual step the agent must take when pattern matches but stall metrics don't fire.
- **`vf_stall_ratio` is insensitive to chain length when `vf_total_cycles` is large.** Two kernels with the same `vf_stall_ratio` can have very different optimization headroom: a long chain in a long VF (high stall_ratio, big absolute win) vs a short chain in a short VF (similar stall_ratio, small absolute win). The ratio normalizes away the chain-length signal. Use `simd_vf_metrics.vf_stall_event_count` (number of stall runs = transitions from issue to no-issue) as a corroborating metric — if `vf_stall_event_count / vf_total_executions > 10`, a real serial chain exists regardless of `vf_stall_ratio`. Note: `vf_total_stall_cycles` is the total stall ticks — do NOT use it as a chain-length proxy; use `vf_stall_event_count` instead.
- **Post-optimization reduce can land in the low-stall zone — do not re-trigger.** `reduce_sum_ar_binary` (post-binary-fold) lands below the `0.10` threshold and may appear "already optimal". This is correct behavior — the kernel IS already optimized. Distinguish from genuinely unoptimizable elemwise by pattern filter: `pattern_signals.rv_vcadd > 0` AND `rvecex_per_vf < 4` indicates post-binary reduce; `pattern_signals.rv_vmul > 0` OR `pattern_signals.rv_vmul_s > 0` AND `pattern_signals.rv_vcadd == 0` indicates elemwise. If pattern says reduce but stall is low, treat as "already optimized" — do not propose further unroll or binary folding.

### When NOT to Apply

- **No `simd_vf_metrics` block** (or block is `{}`) — kernel has no SIMD VFs; §1–§5 cover it.
- **Grey-zone `vf_stall_ratio ∈ [0.10, 0.20]`** for the §6.2 trigger — see the grey-zone rule at the top of §6. Do not re-apply §6.2 to an already-optimized reduce.
- **`#pragma unroll` in source** — for reduce it does not break serial dependency (the compiler cannot reassociate floating-point reductions), so it behaves like baseline. If `vf_stall_ratio` is still high despite `#pragma unroll`, replace it with the manual multi-accumulator form in §6.2.

### Related Skills

📖 VF / Reg C API, masks, load/store and reduction signatures: `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/`; SIMT launch configuration: `asc-devkit: docs/zh/api/SIMT-API/SIMD_SIMT_hybrid_programming_intro/extended_syntax/kernel_function_config.md`.
