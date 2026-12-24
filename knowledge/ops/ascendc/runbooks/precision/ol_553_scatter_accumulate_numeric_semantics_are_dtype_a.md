---
type: Runbook
title: "scatter-accumulate numeric semantics are dtype-asymmetric and SoC-specific — bit-probe the reference's per-dty"
description: "scatter-accumulate 数值语义按 dtype 不对称（310P3 实测，仅对 aclnn NPU 参考成立：fp32 原生链式、fp16 是 fp32 累加+末次舍入、bf16 原生链式;链随 (SoC, 被评分参考) 变化，aten CPU fallback（21_Scatter）下 bf16 为 fp32 shadow+单次 RNE）——写 kernel 前先位探针测参考链"
tags: [task.debugging, topic.data_movement.data_copy, topic.compute.elementwise.type_conversion, topic.compilation, topic.compute.reduction]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: "2026-12-23T02:05:15Z"
platforms: ["310p", "310b"]
aliases: ["OL-553"]
---

# scatter-accumulate numeric semantics are dtype-asymmetric and SoC-specific — bit-probe the reference's per-dty

**OL-553** — **scatter-accumulate numeric semantics are dtype-asymmetric and SoC-specific — bit-probe the reference's per-dtype accumulation chain (native-chained vs fp32-accum+1-round) before writing kernel arithmetic, then implement the measured chain**. 310P3/dav-m200 table: fp32=native chained (4/4), fp16=**fp32 accumulate + ONE final RNE round** (native-chained only 3/11; kernel fp32-shadow buffer bit-exact 46/46), bf16=**native chained** (7/7; fp32-accum 0/7). bf16 native chaining inherits the reference's own 1-ULP chained floor (strict-T1 MARE≈1.0 / MERE 6-9e-4, ours==CANN==CPU-native bit-exact) → the canonical T1+T2 parity ladder is the designed verdict, NOT a loosened threshold. unverified_on A5/A3 — re-probe per arch. 19_IndexPut 310p 2026-08-15: Pass A 46/46 OVERALL_T2, Pass B 119/123 strict + 123/123 inclusive. backend=ascendc. Anchor `19_IndexPut/probes/npu_vs_pyloop.json`.

`applies_to: soc=Ascend310P3; cann=9.0.0; bisheng=n/a; op_class=scatter-gather accumulation (index_put_ accumulate=True, scatter_(reduce='add'), index_add_)`
`verified_on: soc=Ascend310P3; cann=9.0.0 (19_IndexPut 310p, 2026-08-15)`
`unverified_on: soc=Ascend950PR / Ascend910_220x — the asymmetry is a property of the vendor's accumulate chain and may differ per arch; re-probe before relying on the table elsewhere`

**Scope condition**: fires for any op whose semantics are "add values into shared destination slots" (scatter-accumulate). The vendor reference does NOT use one uniform accumulation scheme across dtypes — the scheme differs per dtype on the SAME SoC. Assuming a single scheme (usually "internally fp32, round once") produces kernels that are bit-different from the reference on some dtypes and sends the worker chasing phantom precision bugs.

**Probe-first rule**: before writing kernel arithmetic, run the NPU reference against BOTH candidate chains per dtype (native-dtype chained adds vs fp32 accumulate + single final round) on a handful of shapes and count bit-equality; implement the chain that wins. Five minutes of probing replaces an iteration of precision debugging.

Measured table — Ascend310P3 / dav-m200 / CANN 9.0.0, `19_IndexPut/probes/npu_vs_pyloop.json`:

| dtype | reference accumulate chain | bit-equality evidence |
|---|---|---|
| fp32 | native chained fp32 adds | 4/4 vs native loop |
| fp16 | **fp32 accumulate + ONE final RNE round** | native-fp16-chained matched only 3/11 (saved probe field `eq_loop_native`); the fp32-accum chain is what the shipped kernel implements (`19_IndexPut/kernel/indexput_kernel.h:26,223-240 [snippet-unavailable: source workspace not on this box]`, `kFp32Accum` fp32 shadow buffer) and it is bit-exact vs the canonical reference 46/46 |
| bf16 | **native chained adds (round per step)** | 7/7 vs native loop; the fp32-accum-then-round chain matched 0/7 |

Implementation consequences (concrete anchor, 19_IndexPut kernel):
- fp16 → accumulate in an fp32 shadow buffer, narrow once at the end; do NOT add in fp16 per step.
- bf16 on an arch without `bfloat16_t` VEC support (arch-200) → manual widen→add→RNE→narrow int16-bits chain per step, i.e. emulate native chaining elementwise.
- bf16 native chaining INHERITS the reference's own 1-ULP chained-accumulation floor: on cancellation-heavy slots strict-T1 MARE ≈ 1.0 while MERE stays 6-9e-4 (< 7.81e-3), with ours == CANN-NPU == CPU-native bit-exact. That residual is the reference's floor, not a kernel defect — the canonical judge's T1+T2 parity ladder (T2 = parity with CANN) is the designed verdict for exactly this signature. Diagnose by diffing ours vs CANN vs CPU-native BEFORE changing the kernel (OL-85 logic-first); the fix here was verifier-side (implement the T2 rung), zero kernel change, no threshold loosened.

**Reference-selection decision rule (lifted 2026-08-15, 21_Scatter — the chain is a property of the (SoC, GRADED-REFERENCE) pair, not of the op)**: an op in the same family, on the SAME SoC and CANN, can be graded against a DIFFERENT reference than its sibling — and the winning chain table changes with it. Before inheriting a sibling's chain table, read `ref_runnable.json`: does the active reference dispatch to a native NPU aclnn kernel, or does it CPU-fall-back to the aten implementation? If it differs from the sibling your table came from, re-run the 2-chain probe against YOUR graded reference — probe-first beats cousin-inheritance. Divergence measured on the same SoC (Ascend310P3 / dav-m200 / CANN 9.0.0):

| graded reference | op | fp32 | fp16 add/mul | bf16 add/mul | reduce=None |
|---|---|---|---|---|---|
| NPU aclnn (`aclnnIndexPutV2`) | 19_IndexPut | native chained | fp32 shadow + 1 RNE | **native chained** | n/a |
| aten CPU fallback (no NPU kernel) | 21_Scatter | native chained | fp32 shadow + 1 RNE | **fp32 shadow + 1 RNE** | ascending last-wins |

The bf16 column is the trap: inheriting 19_IndexPut's "bf16 native-chained" into 21_Scatter would have shipped the WRONG chain (the aten CPU fallback re-associates bf16 through an fp32 shadow). The fallback's fp16 shadow is not cosmetic either — a native-chained fp16 implementation measured MERE 4.77 vs fp64 truth on the 21_Scatter fixture (catastrophic); the shadow is what keeps fp16 in tolerance at all.

**Evidence**:
- 21_Scatter 310p (2026-08-15): chains measured per the probe-first rule against THIS op's graded reference (aten CPU fallback — no NPU kernel per `ref_runnable.json`), `21_Scatter/probes/cpu_chain_probe.json` (add) + `cpu_chain_probe_mul.json` (multiply): ref==fp32shadow 16/16 per (fp16,bf16)×(add,mul); native-chained only 2-3/16; fp32 native exact; reduce=None ascending last-wins 16/16. Kernel implements the measured chains → Pass A 47/47 OVERALL_T2 (41 T1 + 6 T2, all 6 T2 fp32 with ours==ref bit-equal residual — the fallback's own chained floor), Pass B 501/501. `21_Scatter/verification.json`.
- 19_IndexPut 310p (2026-08-15): probe as tabled above; kernel implements exactly these chains → Pass A bit-exact 46/46 (OVERALL_T2: 41 T1 + 5 T2 — the 5 T2 are the bf16 accumulate=True cases), Pass B 119/123 strict + 123/123 inclusive. `19_IndexPut/verification.json`; failure story `19_IndexPut/failures_ledger.md` iter 1. ⚠ The fp16 "11/11" fp32-accum count and bf16 "0/7" fp32-accum count are worker-reported (recorded in `19_IndexPut/kernel/indexput_kernel.h:26-27 [snippet-unavailable: source workspace not on this box]`); the saved probe artifact independently falsifies the native-chained hypothesis for fp16 (3/11) and confirms it for bf16 (7/7) and fp32 (4/4).

**Other instances (predicted)**:
- `scatter_(reduce='add')`, `index_add_`, embedding-backward accumulation (duplicate token slots), bincount/histogram-style fp-scratch scatter-adds, repeated-offset bias accumulation. Any accumulate-op port to a new SoC should re-run the 2-chain probe before writing kernel arithmetic.

**Cross-reference**: [`OL-90`](ol_90_pytorch_ub_class_ops_with_non_deterministic_refere.md) (UB-class detection + alt-ref protocol — same op, orthogonal axis: this entry is the accumulate=True numeric chain, [`OL-90`](ol_90_pytorch_ub_class_ops_with_non_deterministic_refere.md) governs accumulate=False winner races), [`OL-85`](ol_85_logic_first_precision_fix_anti_overfitting_anti_re.md) (logic-first diagnosis), [`OL-102`](ol_102_fp16_bf16_per_op_rounding_chain.md)/[`OL-104`](ol_104_modify_benchmark_reference_cpu_serial.md) (reference-precision regimes), P-P67 (deterministic scatter-overwrite route).

## 补充证据（2026-10-10 合并自 `scatter_accumulate_dtype_asymmetric_bit_probe_chain.md`）

> 原卡已按社区去重要求合并入本卡并删除；以下为该卡正文全文（verbatim）。

## OL-553 — OL-553: A5Ops additive extension


## 适用场景

- 适用平台与范围：soc=Ascend310P3; cann=9.0.0; bisheng=n/a; op_class=scatter-gather accumulation (index_put_ accumulate=True, scatter_(reduce='add'), index_add_)。
- 验证来源：soc=Ascend310P3; cann=9.0.0 (19_IndexPut 310p, 2026-08-15)。

**OL-553** — **scatter-accumulate numeric semantics are dtype-asymmetric and SoC-specific — bit-probe the reference's per-dtype accumulation chain (native-chained vs fp32-accum+1-round) before writing kernel arithmetic, then implement the measured chain**. 310P3/dav-m200 table: fp32=native chained (4/4), fp16=**fp32 accumulate + ONE final RNE round** (native-chained only 3/11; kernel fp32-shadow buffer bit-exact 46/46), bf16=**native chained** (7/7; fp32-accum 0/7). bf16 native chaining inherits the reference's own 1-ULP chained floor (strict-T1 MARE≈1.0 / MERE 6-9e-4, ours==CANN==CPU-native bit-exact) → the canonical T1+T2 parity ladder is the designed verdict, NOT a loosened threshold. unverified_on A5/A3 — re-probe per arch. 19_IndexPut 310p 2026-08-15: Pass A 46/46 OVERALL_T2, Pass B 119/123 strict + 123/123 inclusive. backend=ascendc. Anchor `workspace/19_IndexPut/probes/npu_vs_pyloop.json`.

- Former A5Ops ID: `OL-553`
- Fusion disposition: `additive_new`

`applies_to: soc=Ascend310P3; cann=9.0.0; bisheng=n/a; op_class=scatter-gather accumulation (index_put_ accumulate=True, scatter_(reduce='add'), index_add_)`
`verified_on: soc=Ascend310P3; cann=9.0.0 (19_IndexPut 310p, 2026-08-15)`
`unverified_on: soc=Ascend950PR / Ascend910_220x — the asymmetry is a property of the vendor's accumulate chain and may differ per arch; re-probe before relying on the table elsewhere`

**Scope condition**: fires for any op whose semantics are "add values into shared destination slots" (scatter-accumulate). The vendor reference does NOT use one uniform accumulation scheme across dtypes — the scheme differs per dtype on the SAME SoC. Assuming a single scheme (usually "internally fp32, round once") produces kernels that are bit-different from the reference on some dtypes and sends the worker chasing phantom precision bugs.

**Probe-first rule**: before writing kernel arithmetic, run the NPU reference against BOTH candidate chains per dtype (native-dtype chained adds vs fp32 accumulate + single final round) on a handful of shapes and count bit-equality; implement the chain that wins. Five minutes of probing replaces an iteration of precision debugging.

Measured table — Ascend310P3 / dav-m200 / CANN 9.0.0, `workspace/19_IndexPut/probes/npu_vs_pyloop.json`:

| dtype | reference accumulate chain | bit-equality evidence |
|---|---|---|
| fp32 | native chained fp32 adds | 4/4 vs native loop |
| fp16 | **fp32 accumulate + ONE final RNE round** | native-fp16-chained matched only 3/11 (saved probe field `eq_loop_native`); the fp32-accum chain is what the shipped kernel implements (内部路径（不公开）workspace/19_IndexPut/kernel/indexput_kernel.h:26,223-240, `kFp32Accum` fp32 shadow buffer) and it is bit-exact vs the canonical reference 46/46 |
| bf16 | **native chained adds (round per step)** | 7/7 vs native loop; the fp32-accum-then-round chain matched 0/7 |

Implementation consequences (concrete anchor, 19_IndexPut kernel):
- fp16 → accumulate in an fp32 shadow buffer, narrow once at the end; do NOT add in fp16 per step.
- bf16 on an arch without `bfloat16_t` VEC support (arch-200) → manual widen→add→RNE→narrow int16-bits chain per step, i.e. emulate native chaining elementwise.
- bf16 native chaining INHERITS the reference's own 1-ULP chained-accumulation floor: on cancellation-heavy slots strict-T1 MARE ≈ 1.0 while MERE stays 6-9e-4 (< 7.81e-3), with ours == CANN-NPU == CPU-native bit-exact. That residual is the reference's floor, not a kernel defect — the canonical judge's T1+T2 parity ladder (T2 = parity with CANN) is the designed verdict for exactly this signature. Diagnose by diffing ours vs CANN vs CPU-native BEFORE changing the kernel (OL-85 logic-first); the fix here was verifier-side (implement the T2 rung), zero kernel change, no threshold loosened.

**Reference-selection decision rule (lifted 2026-08-15, 21_Scatter — the chain is a property of the (SoC, GRADED-REFERENCE) pair, not of the op)**: an op in the same family, on the SAME SoC and CANN, can be graded against a DIFFERENT reference than its sibling — and the winning chain table changes with it. Before inheriting a sibling's chain table, read `ref_runnable.json`: does the active reference dispatch to a native NPU aclnn kernel, or does it CPU-fall-back to the aten implementation? If it differs from the sibling your table came from, re-run the 2-chain probe against YOUR graded reference — probe-first beats cousin-inheritance. Divergence measured on the same SoC (Ascend310P3 / dav-m200 / CANN 9.0.0):

| graded reference | op | fp32 | fp16 add/mul | bf16 add/mul | reduce=None |
|---|---|---|---|---|---|
| NPU aclnn (`aclnnIndexPutV2`) | 19_IndexPut | native chained | fp32 shadow + 1 RNE | **native chained** | n/a |
| aten CPU fallback (no NPU kernel) | 21_Scatter | native chained | fp32 shadow + 1 RNE | **fp32 shadow + 1 RNE** | ascending last-wins |

The bf16 column is the trap: inheriting 19_IndexPut's "bf16 native-chained" into 21_Scatter would have shipped the WRONG chain (the aten CPU fallback re-associates bf16 through an fp32 shadow). The fallback's fp16 shadow is not cosmetic either — a native-chained fp16 implementation measured MERE 4.77 vs fp64 truth on the 21_Scatter fixture (catastrophic); the shadow is what keeps fp16 in tolerance at all.

**Evidence**:
- 21_Scatter 310p (2026-08-15): chains measured per the probe-first rule against THIS op's graded reference (aten CPU fallback — no NPU kernel per `ref_runnable.json`), `workspace/21_Scatter/probes/cpu_chain_probe.json` (add) + `cpu_chain_probe_mul.json` (multiply): ref==fp32shadow 16/16 per (fp16,bf16)×(add,mul); native-chained only 2-3/16; fp32 native exact; reduce=None ascending last-wins 16/16. Kernel implements the measured chains → Pass A 47/47 OVERALL_T2 (41 T1 + 6 T2, all 6 T2 fp32 with ours==ref bit-equal residual — the fallback's own chained floor), Pass B 501/501. `workspace/21_Scatter/verification.json`.
- 19_IndexPut 310p (2026-08-15): probe as tabled above; kernel implements exactly these chains → Pass A bit-exact 46/46 (OVERALL_T2: 41 T1 + 5 T2 — the 5 T2 are the bf16 accumulate=True cases), Pass B 119/123 strict + 123/123 inclusive. `workspace/19_IndexPut/verification.json`; failure story `workspace/19_IndexPut/failures_ledger.md` iter 1. ⚠ The fp16 "11/11" fp32-accum count and bf16 "0/7" fp32-accum count are worker-reported (recorded in 内部路径（不公开）workspace/19_IndexPut/kernel/indexput_kernel.h:26-27); the saved probe artifact independently falsifies the native-chained hypothesis for fp16 (3/11) and confirms it for bf16 (7/7) and fp32 (4/4).

**Other instances (predicted)**:
- `scatter_(reduce='add')`, `index_add_`, embedding-backward accumulation (duplicate token slots), bincount/histogram-style fp-scratch scatter-adds, repeated-offset bias accumulation. Any accumulate-op port to a new SoC should re-run the 2-chain probe before writing kernel arithmetic.

**Cross-reference**: OL-90 (UB-class detection + alt-ref protocol — same op, orthogonal axis: this entry is the accumulate=True numeric chain, OL-90 governs accumulate=False winner races), OL-85 (logic-first diagnosis), OL-102/OL-104 (reference-precision regimes), P-P67 (deterministic scatter-overwrite route).

---

## 310B (dav-m300) 补充实证 — CPU index_add 重复索引=升序fp32累加

### 现象

迁移算子 EmbeddingWithInitialLayernormBackward 的参考链里有一句

```python
grad_embed = zeros(V, H, fp32)
grad_embed.index_add_(0, input_ids.flatten(), grad_hidden.reshape(-1, H))
```

同一 id 可对应多个 token（重复索引）。要在 AscendC kernel 里"不用原子、不用跨核同步"地复现它，必须先确定参考实现在重复索引下的**累加顺序**：如果是原子累加/并行归约，顺序不确定，bf16 结果会随实现漂移；如果是顺序累加，就能逐位复现。

用 CPU torch 直接验证（三种重复形态）：

```
8  seq-equal True maxdiff 0.0     # 一个 id 出现 5 次、另两个各 1-2 次
64 seq-equal True maxdiff 0.0     # 全部同 id
21 seq-equal True maxdiff 0.0     # 全唯一
```

即 `index_add_` 的结果与"按展平（B,S）升序逐行 fp32 累加"逐位相同。另外边界行为：

```
[-1]    err RuntimeError index -1 is out of bounds for dimension 0 with size 5
[65536] err RuntimeError index 65536 is out of bounds for dimension 0 with size 5
[70000] err RuntimeError index 70000 is out of bounds for dimension 0 with size 5
```

负索引与 ≥V 索引都是抛错，不是回绕/截断。

### 适用场景

- 工程形态：AscendC MemBase kernel，需要实现 `index_add_` / `scatter_add` 语义且同 id 可能多次出现；可用"第一 kernel 建 rep/nxt 链表 + 第二 kernel 组内升序链式累加"代替原子加。
- 平台：310B（Ascend310B1，dav-m300 / DAV_3002），CANN 8.5.1（结论本身来自 CPU torch，与平台无关；实现方式是该平台验证的）。
- 粒度：算法/语义层（分组累加顺序与边界校验）；适用于 embedding 反向、MoE 路由累加等稀疏写场景。
- 路线优先级：`recommended_fastpath` = 组内升序 fp32 链式累加（确定性、无原子、无跨核同步）；`safety_fallback` = fp32 原子加 + 最后降转（结果顺序不确定，需放宽判据）；`banned` = 用 bf16 中间累加（重复项多时误差不可控，且不再是参考语义）。
- 不适用：参考实现在 GPU/NPU 上跑（原子顺序不确定）时，"逐位复现"的目标不成立；超大组（数千成员）时串行链会变慢，需换分段归约。

### 根因

参考实现的 `index_add_` 在 CPU 上是按展平索引升序、逐行顺序累加 fp32，而不是并行/原子归约，因此同 id 组的和是确定的、等于升序顺序和；只要 kernel 也按升序在一个 fp32 累加器里加，就能逐位复现，同时必须像参考一样对越界/负索引抛错。

推导：CPU `index_add_` 对 `dim` 上每个索引按出现顺序执行 `out[index[i]] += src[i]`，fp32 加法不可结合，顺序固定则结果固定；三种重复形态的 bit-equal 验证排除了"排序归约/并行分段"的可能。负索引与 ≥V 的 RuntimeError 说明参考不做回绕，因此 kernel 的 host 侧必须做同样的范围校验（而不是 clamp）。

### 解决配方

实现（第一 kernel 建组代表/后继，第二 kernel 组内升序链式 fp32 累加）：

```cpp
// K1（单 block）：降序头插建链表，nxt[t] = 同 id 的下一个更大 t；rep[t] = 组内最小 t
for (uint32_t t = T_; t-- > 0u;) {
    const int32_t id = ids.GetValue(2u * t);
    const int16_t prev = tbl.GetValue(id);
    nxt.SetValue(t, static_cast<int32_t>(prev) - 1);
    tbl.SetValue(id, static_cast<int16_t>(t + 1u));
}
for (uint32_t t = 0u; t < T_; ++t) {
    const int32_t id = ids.GetValue(2u * t);
    rep.SetValue(t, static_cast<int32_t>(tbl.GetValue(id)) - 1);
    ids.SetValue(t, id);
}
```

```cpp
// K2：只有组代表写行；组内按 t 升序累加，全程 fp32 寄存器，最后一处降转 bf16
if (repL.GetValue(t) == static_cast<int32_t>(t)) {
    const int32_t id = idsL.GetValue(t);
    Mul(gh, goF, nwL, cnt_);                 // go * nw
    Muls(gh, gh, rstd_t, cnt_);              // * rstd(rep)
    int32_t j = nxtL.GetValue(t);            // 升序后继
    while (j >= 0) {
        const float rstd_j = rstdL.GetValue(j);
        ...
        Cast(cf, cg, RoundMode::CAST_NONE, cnt_);
        Mul(cf, cf, nwL, cnt_);
        Muls(cf, cf, rstd_j, cnt_);
        Add(gh, gh, cf, cnt_);
        j = nxtL.GetValue(j);
    }
    Cast(outL, gh, RoundMode::CAST_RINT, cnt_);   // 只在最后降转
    DataCopy(outEG_[static_cast<uint64_t>(id) * H_ + off_], outD, cnt_);
}
```

边界校验（host 侧，与参考同语义，越界即抛错）：

```cpp
auto ids_cpu = input_ids.to(at::kCPU);
const int64_t* p = ids_cpu.data_ptr<int64_t>();
for (int64_t i = 0; i < T; ++i) {
    TORCH_CHECK(p[i] >= 0 && p[i] < ELB_VOCAB,
                "index ", p[i], " is out of bounds for dimension 0 with size ",
                ELB_VOCAB, " (same contract as ref index_add_)");
}
```

### 设计决策

- 不做全局排序：只需"组内升序"，链表头插一遍 + 组代表写一行即可，省掉排序与 gather。
- 不用原子：原子加在 fp32 下顺序不确定，无法逐位复现，且需要额外的临时缓冲/同步。
- 行只在组代表处写一次（`repL.GetValue(t) == t`）：保证一行不被多个 block 重复写，同时天然去重。
- 越界 id 在 host 侧校验并抛错（与参考 RuntimeError 同语义），而不是 clamp——clamp 会静默改变结果。

### 系统信息

- 平台 310B / Ascend310B1 / dav-m300，CANN 8.5.1；prep 单 block、main 按 H 切块（`ELB_BLOCK_DIM`）。
- 语义验证：CPU torch 2.9.0+cpu，`torch.equal` 逐位比较 + `maxdiff`。
- 设备验证：`dev_prevalidate.py`（T1/T2/T3/T8/T21/T64）+ 全量 75 例。

### 验证信号

- CPU 参考：三种重复形态（单个 id 多次、全部同 id、全唯一）与升序顺序累加 bit-equal（maxdiff 0.0）。来源平台：310b（语义验证在 CPU 侧进行，部署/实现验证在 310b）；证据等级：tool_observed
- 负索引与 ≥V 索引在参考实现上抛 RuntimeError，kernel 的 host 校验同语义。来源平台：310b；证据等级：tool_observed
- 设备侧：重复 id 的 T8/T64 与全唯一的 T21 全部 `rows_bit_equal=True`、`norm_bit_equal=True`、`zero_rows` 与 golden 一致；`oob_ids_raise` 用例在 75/75 中通过。来源平台：310b；证据等级：tool_observed

### 失效边界

- 未决项：**参考实现改到 NPU 上跑时的重复索引顺序**（原子/并行归约）未验证；本卡只对 CPU 参考成立。
- 组内成员数极大时串行链会成为瓶颈（本契约 token 数在千级，可接受）。
- 若参考以后改成 `scatter_add` 或使用不同后端，累加顺序假设需重验。
- bf16 输出的最终降转只在组内累加完成后做一次；若中途降转，结果不再等价（重复项越多差越大）。

### 坏实践

- 在没确认参考累加顺序前就设计"原子加"方案，会得到不确定结果并被迫放宽判据。
- 把越界 id 处理成 clamp/截断（性能上更省事）会静默偏离参考语义，测试也测不出来。

### 误诊

- 早期怀疑 `index_add_` 对重复索引使用"排序后归约"，因而担心无法逐位复现；实际是升序顺序累加。
