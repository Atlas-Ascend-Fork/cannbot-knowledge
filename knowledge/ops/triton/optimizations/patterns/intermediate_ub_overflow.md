---
type: Optimization
title: 中间量 UB 溢出分片
description: 当中间张量与输入输出合计超出 UB 时，沿一轴以 extract_slice/insert_slice 分片处理，任意时刻仅一个分片存活。
tags:
- task.optimization
- topic.memory
- topic.tiling
status: stable
sources:
- resource: https://gitcode.com/nitrocoldbrew20/triton-npu-patterns/blob/a31bf998b0998c4d49ed2729c197fb4d801ae7d1/patterns/intermediate-ub-overflow.md
  role: primary
created_at: '2026-10-15T02:12:54Z'
updated_at: '2026-12-09T03:00:14Z'
platforms:
- a2
- a3
- '950'
---

# Intermediate UB Overflow

## Summary

When a kernel's intermediate tensors, together with its inputs and outputs,
would exceed the Unified Buffer (UB) capacity, divide the computation into
slices along one axis and process each slice with `tl.extract_slice` and
`tl.insert_slice`, so only one slice of each tensor is live at a time.

## Use When

A kernel keeps several full-sized tensors live at once, typically in an
accumulator-style update over a whole tile:

```python
result = acc * alpha[:, None] + update  # acc, alpha, update, result all live
```

The compiler reports that the live values do not fit in UB, or the kernel
compiles only after shrinking the tile below the size the algorithm needs.
The pressure comes from the intermediate values of the computation, not
from any single input or output alone.

Processing the tile in slices keeps only one slice's intermediates live at a
time, so the same computation fits UB.

## Method

Confirm the fit first: the oversized live set must include the intermediates
you plan to slice, and slicing one axis must bring the peak live set back
under the UB limit.

The optimization core is to loop over slices along one tile axis: extract
the matching slice of every operand with `tl.extract_slice`, compute the
slice result, and write it back with `tl.insert_slice`. Peak UB usage then
scales with one slice instead of the full tile.

### Rule: Choose a slice count that divides the axis and fits UB

Pick the smallest slice count that brings one slice of every live tensor
within UB, and require it to divide the sliced axis length:

```python
num_slices = 4  # smallest count whose per-slice live set fits in UB
assert BLOCK_M % num_slices == 0
slice_size = BLOCK_M // num_slices

for i in range(num_slices):
    offset = i * slice_size
    acc_slice = tl.extract_slice(acc, (offset, 0), (slice_size, HEAD_DIM), (1, 1))
    alpha_slice = tl.extract_slice(alpha, [offset], [slice_size], [1])
    update_slice = tl.extract_slice(update, (offset, 0), (slice_size, HEAD_DIM), (1, 1))
    result_slice = acc_slice * alpha_slice[:, None] + update_slice
    acc = tl.insert_slice(acc, result_slice, (offset, 0), (slice_size, HEAD_DIM), (1, 1))
```

Treat the rewrite as a measured candidate. Inspect the generated IR to
confirm that the slice operations lower to views without an unwanted copy
and that the resulting live range and allocation really fit. If the backend
inserts a copy per slice, the extra traffic can outweigh the capacity win.

### Case: Separate the input pair's lifetime from the FP32 working row

For two contiguous BF16 rows, load the pair in input precision, extract one row, cast that row
to FP32, complete its reduction and affine work, then extract the other. Keep the next BF16
pair and the indexed condition row at their required precision. Padded input rows need
addressing by their actual stride.

```python
pair = load_bf16_pair(first_row)
for lane in valid_rows_in_pair:
    row = extract_row(pair, lane).to(fp32)
    y = rms_affine(row, condition[lane])
    store(first_row + lane, y)
```

A5 R9 also changes layout dispatch and scheduling. Against the incumbent on 16 model shapes
the geometric mean was 1.2254× with no eviction (16/16 faster) and 1.0239× after 256 MiB
eviction (10/16 faster). M1 warmed went from 72.373 to 47.762 µs; cold went from 102.328 to
102.899 µs. [Board comparison, item 10](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324167).

Inventory the live BF16 pair, FP32 temporaries and cached conditions at each stage. Test odd
row counts, changed indices and padded row stride separately. Measure both cache regimes with
identical inputs.
