---
type: Optimization
title: 离散访存 UB Staging
description: 先把连续区间整体搬入 UB，再用片上索引选取目标值，替代经离散索引直接读全局内存；固定通道 AoS 可转 SoA 连续读。
tags:
- task.optimization
- topic.data_movement.memory_access
- topic.memory
status: stable
sources:
- resource: https://gitcode.com/nitrocoldbrew20/triton-npu-patterns/blob/a31bf998b0998c4d49ed2729c197fb4d801ae7d1/patterns/discrete-access-ub-staging.md
  role: primary
created_at: '2026-10-15T02:12:54Z'
updated_at: '2026-12-09T03:00:14Z'
platforms:
- a2
- a3
- '950'
---

# Discrete Memory Access Staging Pattern

## Summary

Stage a contiguous range into the Unified Buffer first, then use on-chip indexing (`tl.gather` or equivalent) to select target values, rather than loading directly from global memory through discrete indices. For fixed-channel AoS layouts, apply the same principle with channel-first SoA buffers to enable contiguous loads.

## Use When

The kernel's central bottleneck is discrete memory access that semantically
looks like `out = x[idx]`: index-driven global loads dominate the hot path,
and the gather source array is small or medium enough that staging a
contiguous range into the on-chip buffer and selecting locally is more
plausible than direct scattered reads.

A second form: the hot loop reads fixed fields from interleaved records, e.g.
coordinates stored as `[N, 3]` in memory order `x0 y0 z0 x1 y1 z1 ...`, so
reading one field means stride-3 access. The input is reused enough that a
one-time transpose to channel-first order (`x0 x1 ... y0 y1 ...`) on the
wrapper side pays for itself.

## Avoid When

- The source range is too large to stage or transpose profitably for the active shape.
- Memory access patterns are already sequential and contiguous.
- The fixed field dimension is consumed as a whole and splitting it would require vector extraction.
- The rewrite would introduce unsupported Ascend tensor indexing such as `vec[0]` on a loaded vector/tile.

## Signals

### Code

- Channel-wise loads use stride-2/3/4 addressing in the hot vector path.
- Attempts to coalesce fixed fields would require extracting scalar components from a vector.
- A small fixed set of indexed setup values is used only for scalar frame/basis initialization.

### Profile

- Direct discrete global-memory reads appear as the dominant cost in the hot path.
- MTE bandwidth utilization is low relative to the amount of data consumed, indicating poor coalescing.

## Related Patterns

- [`valid-length-tiling`](live_length_tiling.md): Choose tile widths from the live logical extent on each axis instead of a legacy maximum or blanket power-of-two rule, so masked lanes do not dominate loop trip counts, transfer work, or vector-path work.
- [`scattered-transfer-batching`](scattered_transfer_batching.md): When the kernel performs scatter/gather operations with non-contiguous memory access patterns, such as token rearrangement in MOE layers, sparse data processing, or any operation involving index-based data movement, use `extract_slice` or `insert_slice` to data reuse while minimizing expensive global memory transactions.
- [`tile-footprint-fitting`](tile_footprint_fitting.md): Reduce per-program working-set size through hierarchical or sub-block tiling, keeping live data within UB capacity.
## What To Verify After Applying

- Verify the source array size is still reasonable for shared memory after the rewrite.
- Verify the kernel stages the source array contiguously before the indexed selection step.
- Verify boundary masking and semantic equivalence with the original gather behavior.

---

## Method

Confirm the fit first: profiling shows discrete, index-driven global reads
dominating the hot path, and the source range is small enough to fit the
on-chip buffer (UB).

The optimization core: never read global memory through discrete indices on
the hot path — move a contiguous range into UB with one wide transfer, then
select on-chip. Two forms:

### Rule: Stage-then-gather for `out = x[idx]`

```python
# Before: scattered global loads, one per lane
val = tl.load(x_ptr + idx * stride_x, mask=mask)

# After: one contiguous transfer into UB, then on-chip indexing
x_ub = tl.load(x_ptr + tl.arange(0, M) * stride_x)
val = tl.gather(x_ub, safe_idx, 0)   # safe_idx: out-of-range lanes clamped, masked at store
```

### Rule: Transpose interleaved records to channel-first when reused

Fixed-field stride-C access (e.g. coordinates stored as `[N, 3]`, read as
`atom_idx * 3 + channel`) cannot be staged profitably per program; transpose
once on the wrapper side, then each channel loads contiguously:

```python
# wrapper, once: [N, 3] -> [3, N]
coordinate_soa = coordinate.t().contiguous()

# kernel: contiguous per-channel loads
x0 = tl.load(coord0_ptr + atom_idx, mask=mask)   # coord0_ptr = base
x1 = tl.load(coord1_ptr + atom_idx, mask=mask)   # coord1_ptr = base + N
x2 = tl.load(coord2_ptr + atom_idx, mask=mask)   # coord2_ptr = base + 2*N
```

Guardrail: keep tiny indexed setup loads scalar. Ascend Triton lowering does
not reliably support vector extraction such as `vec[0]` to split a loaded
vector/tile — do not pack three scalar values into a vector only to extract
the components again.

### Case: Choose a window from the active IDs

For a mixed tile of narrow affine rows, reduce the minimum and maximum over valid IDs. A
contiguous transfer starting at the minimum needs `hi - lo + 1` rows. A sparse set with a
large gap still consumes the gap. Reserve space for any neutral row before admitting the span;
an empty tile must take the empty path before either bound is used.

```python
span = hi - lo + 1
fits = span <= window_rows - reserved_rows
# For an admitted tile, index the staged table by id - lo.
```

On A2, three H=16 Scale/Shift cases took 7.534 ms with direct indexing and 0.135 ms with the
compact path (sum of case medians). The 17×257 strided case went from 6.331 to 11.730 µs. In a
separate Gate test with one reserved row, widening the window reduced C=127 from 351.49 to
237.75 µs; C=63 already fit and C=128 still needed a second window. [Board comparison, item 1](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324157).

Hold the seven active IDs fixed and grow the physical table to 64 rows. Then hold the capacity
fixed and test spans of 63, 64, 127 and 128. Validate narrow rows separately: the expanded
Gate variant failed H=1/2 before its dispatch guard was tightened.

### Case: Retain a single affine row across consecutive program iterations

A wide indexed affine transform often reads `shift[id]` and `scale[id]` for many independent
input rows. When staging the whole table is expensive, keep one read-only entry per program.
Fill it on the first iteration, refresh every associated table on a miss, and discard it at
kernel exit. Compute the normalization and output separately for every input row.

```python
have_entry = False
for row in owned_rows:  # In the program's actual traversal order.
    key = index[row]
    if not have_entry or key != previous:
        shift, gain = shift_table[key], 1 + scale_table[key]
        previous, have_entry = key, True
    out[row] = normalize(x[row]) * gain + shift
```

In the A2 Indexed RMSNorm R1/R2 comparison, each program stepped by 40. Count matches against
`index[row-40]`; comparing adjacent physical rows predicts the wrong hit rate. All 16 H=5376
cases improved (geometric mean 1.4606×). For 69,888 narrow rows cycling through seven IDs,
successive keys at stride 40 always differ. Keep whole-table staging available for this
distribution. [Board comparison, item 2](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324157).

Compare long runs, cyclic and random IDs at fixed shape, then change table contents between
calls. Inline state must start empty on the second call. Scale/Shift's 32-row uniform-window
test and Gate's lane-by-lane paired-tile test also exploit locality, but neither implements
this one-entry cache; their speedups belong to their own comparisons.

### Case: Keep a page-table row for a contiguous request segment

Partition tokens into contiguous program-owned ranges. Find the end of the current run of
equal request IDs, load the page-table row at the run head, and reuse it for each token in the
run. End the row's lifetime at the first changed ID or the end of the program range. A later
occurrence of the same ID starts a fresh segment. Preserve token order, negative sentinels and
the prefill workspace branch.

```python
end = first_different_request(req_id, start, program_end)
page_row = block_table[req_id[start]]
for token in range(start, end):
    output[token] = map_token(page_row, indices[token])
```

A2 request conversion changed both dispatch and segmentation. The mixed case dropped from
554.7 to 280.5 µs; four long segments dropped from 883.8 to 674.9 µs. Five single-request
cases already had a fast path and slowed by 0.4–1.7%. Frequent short runs can also make
repeated suffix scans expensive. [Board comparison, item 5](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324161).

Use unequal physical page rows for requests A and B but the same logical token offsets.
Exercise A,A,B,A and changes at a program boundary. Compare every mapped token, including
negative indices, against integer division, lookup and in-page offset addition.

## Related Knowledge

- [现有知识：离散访存优化（gather_out_to_ub 接口）](../operator_optimization/discrete_memory_access.md)
