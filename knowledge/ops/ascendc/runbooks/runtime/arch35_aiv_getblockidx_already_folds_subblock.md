---
type: Runbook
title: "arch35 AIV GetBlockIdx() already folds in the sub-block — derive lane and row-half from one flat GetBlockIdx with blockDim = halves*lanes"
description: "arch35 AIV GetBlockIdx() already folds in the sub-block — derive lane and row-half from one flat GetBlockIdx with blockDim = halves*lanes 保留 AIV_ONLY 行半块未写探针，排查 MIX 核启动后部分 AIV 分块未执行时是否对 GetBlockIdx 扁平索引再次展开。"
tags:
- task.design
- topic.architecture
status: draft
sources: []
created_at: "2026-09-16T00:00:00Z"
updated_at: "2026-12-03T03:50:22Z"
platforms: ["950"]
aliases: ["OL-294", "arch35 AIV 分块遗漏时检查 GetBlockIdx"]
---

> **来源说明（2026-10-15）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；按社区评审要求降为 draft，待补可复核来源后回升。
# OL-294 — OL-294: A5Ops additive extension

## 适用场景

- 适用平台与范围：soc=Ascend950PR (all revisions); arch=3510; cann=9.1.T500; op_class=any vector kernel that splits work by (lane, row-half)。
- 验证来源：Ascend950PR_958b / CANN 9.1.T500 — purpose-built probe, KERNEL_TYPE_AIV_ONLY at blockDim 2 and 4。

**OL-294 — arch35 AIV `GetBlockIdx()` ALREADY folds in the sub-block** (`get_block_idx()*get_subblockdim()+get_subblockid()`), so lane-from-GetBlockIdx + row-half-from-GetSubBlockIdx double-uses it. **MEASURED on Ascend950PR_958b / CANN 9.1.T500 under AIV_ONLY: `GetSubBlockIdx()` is ALWAYS 0 and `GetTaskRation()` is 1**, so nothing doubles and instead every lane is pinned to half 0 — the upper half of every tile is never written (single-chunk finite-but-wrong, multi-chunk NaN; a 56-case suite went 1->17 on the fix and back to 1 on revert). Fix: derive lane AND half from one flat GetBlockIdx with `blockDim = halves*lanes`. **MIX row of that probe is INCONCLUSIVE** (empty AIC half, contradicts a real-MIX trace) — do not extrapolate. [arch35, AIV, AIV_ONLY, MIX_AIC_1_2, work-split, GetSubBlockIdx, GetTaskRation, linear-attention, NaN, stale-workspace]

- Former A5Ops ID: `OL-294`
- Fusion disposition: `additive_new`

`applies_to: soc=Ascend950PR (all revisions); arch=3510; cann=9.1.T500; op_class=any vector kernel that splits work by (lane, row-half)`
`verified_on: Ascend950PR_958b / CANN 9.1.T500 — purpose-built probe, KERNEL_TYPE_AIV_ONLY at blockDim 2 and 4`
`source: asc/impl/basic_api/dav_3510/kernel_operator_sys_var_impl.h — GetBlockIdxImpl / GetSubBlockIdxImpl / GetTaskRationImpl`
**Mechanism.** On arch35 the AIV branch of `GetBlockIdx()` returns
`get_block_idx() * get_subblockdim() + get_subblockid()` — the sub-block is ALREADY
folded into the value. The AIC branch returns `get_block_idx()` plain. So taking the
lane from `GetBlockIdx()` and the row-half from `GetSubBlockIdx()` uses the sub-block
twice.
### AIV_ONLY 的原探针

**MEASURED — and this is the half that reading the formula does not give you.**
Under `KERNEL_TYPE_AIV_ONLY`, blockDim 2 and 4 alike:
| form | `GetBlockIdx()` | `GetSubBlockIdx()` | `GetTaskRation()` | `GetBlockNum()` |
|---|---|---|---|---|
| AIV_ONLY, blockDim=2 | 0,1 | **0,0** | **1** | 2 |
| AIV_ONLY, blockDim=4 | 0,1,2,3 | **0,0,0,0** | **1** | 4 |
`get_subblockdim()` is **1**, so the formula collapses to `blockIdx` and **nothing
doubles**. The bug therefore takes a different shape than the formula implies:
`GetSubBlockIdx()` is constantly 0, so a row-half selector built on it pins EVERY
lane to half 0 and **the upper half of every tile is never written at all**.
**Counter-example — a guard must cover BOTH shapes, they present differently:**
- **AIV_ONLY** (measured): `sub` always 0 → only rows `0..N/2` computed; the rest of
  each tile keeps whatever the workspace held.
- **MIX_AIC_1_2** (NOT settled — see scope): were `get_subblockdim()` 2, the index
  WOULD double and an `if (idx >= NBH) return;` guard would also make half the blocks
  exit immediately. Same root confusion, unrecognisably different symptom.
**Observed consequence, and why it misleads.** A chunked linear-attention forward
carrying this bug gave single-chunk cases FINITE BUT WRONG (stale workspace in the
unwritten half) and multi-chunk cases **NaN** (the recurrence consuming a
never-written state half). Fixing it moved a 56-case suite 1 → 17 passes; reverting
this one expression returned it to exactly 1. Load-bearing, not cosmetic.
**Rule.** Derive BOTH coordinates from one flat index — `lane = GetBlockIdx() / H`,
`half = GetBlockIdx() % H`, host launching `blockDim = H * lanes`. That depends on
neither `GetSubBlockIdx()` nor `get_subblockdim()`, so it is correct under either
task type.
**SCOPE, deliberately narrow.** The table is `KERNEL_TYPE_AIV_ONLY` only. The same
probe's MIX row is **INCONCLUSIVE**: its body sat entirely inside `if ASCEND_IS_AIV`
so the AIC half was empty and the TU may have been configured as effectively
AIV-only — and that row CONTRADICTS an earlier trace from a real MIX TU in which two
sub-blocks wrote distinct markers, i.e. `sub=1` genuinely existed. Do not extend this
card to MIX until a probe with a non-empty AIC half settles it.
**Method note, worth more than the fact.** The first diagnosis here was "the
sub-block is counted twice", read off the source formula WITHOUT measuring
`get_subblockdim()`. It predicted both observed symptoms correctly and was still
wrong — two different mechanisms converge on the same consequence (an unwritten
half). **A correct prediction does not validate the reasoning that produced it: they
are separate claims, and only one of them had been tested.** Read the formula, then
measure the quantities it depends on.
**Cross-ref**: `fa_class/cross_core_sync.md` §7 (arch35 core/pipe semantics),
CAND-SCAN-FP32-ACCUM (accumulation rule for this op class), CAND-A5OPS-0011 (neighbouring
operational entry).

### 真实 MIX_AIC_1_2 分支

在同一次 1:2 发射中，让 AIC 执行实际工作并在完成后留下标记，AIV 则在任务范围判断前记录扁平任务号和子块号。确认每个生产组都有两条 AIV 记录，再核对任务实际写入的槽。对于已核对的映射，扁平号除以 2 取整得到生产组，除以 2 的余数给出组内 lane。直接以扁平号选择 AIV 任务；生产组和子 lane 可用来核对参与者身份。

## MIX AIV 的有界诊断槽

### 将诊断槽改回扁平任务号

在独立 GM 诊断区中，保留同一发射、两个区域的零初始化和两侧上界判断。只把第二个区域的任务号改回实际的 AIV 扁平索引。AIC 计算与业务输出仍走原路径。

```diff
-        const uint32_t folded = idx * AscendC::GetSubBlockNum() + AscendC::GetSubBlockIdx();
+        const uint32_t folded = idx;
```

### 有界任务槽的同输入三阶段

在 Ascend950DT_9582、CANN 9.1.0 上运行带 AIC 计算和 AIV 任务的 MIX 发射，固定三份有限 FP16 输入和发射。先用无诊断区的正常版确认算子输出。对照版把二次展开接到第二块诊断 GM 区域，第一块直接取 `idx` 的区域作为同次写入参照。确认槽缺失后，对对照源码应用上节单行修复，重新构建并读回。每任务槽为 32 B，两个区域各有 `2 * activeAic` 个可写槽。（来源平台：Ascend950DT_9582；证据等级：tool_observed）

| 输入 B/C/K | 实际计算 AIC 数 | 诊断槽实际覆盖，同次扁平参照 → 二次展开区 → 修复后选用区 |
| --- | ---: | --- |
| 8/128/128 | 2 | 4/4 → 2/4 → 4/4 |
| 1/512/256 | 8 | 16/16 → 8/16 → 16/16 |
| 64/512/256 | 32 | 64/64 → 32/64 → 64/64 |

四槽用例的第二个区域由 `[1,0,0,2]` 恢复成 `[1,2,3,4]`，修复后三例的两个区域逐槽相等。独立比较原算子输出时，三例均采用每组一通道的 GroupNorm。三版的原算子输出在各自三个输入上均与 CPU 参考逐位一致，三版进程也均退出 0。覆盖差异只发生在有界诊断区。原 950PR AIV_ONLY 和其他组宽的整算子精度仍各按对应证据判定。（来源平台：Ascend950DT_9582；证据等级：tool_observed）

## 验证信号

- 在 950DT 的一组 1:2 标记实验中，AIC 完成计算后留下两条记录。AIV 的四对（扁平号，子块号）为 (0,0)、(1,1)、(2,0)、(3,1)。将实测值代入再次展开公式得到 0、3、4、7。在四槽有界写回中，后两号超出范围，因此再用下述独立读回核对实际漏写位置。（来源平台：950，Ascend950DT，CANN 9.1.0；证据等级：tool_observed）

下列覆盖数来自真实 MIX 发射后的诊断槽读回。

- 2、8、32 个 AIC 的三组任务在 AIV 直接使用扁平索引时各写满 4、16、64 槽，二次展开后仅写到 2、8、32 槽。恢复后各槽重新写满；三版业务输出均正确。（来源平台：Ascend950DT，CANN 9.1.0；证据等级：tool_observed）

## 失效边界

AIV_ONLY 原表只覆盖其两种发射规模。同一轮中没有非空 AIC 完成标记时，保留 MIX 核型待核。任务覆盖恢复后，另验业务数值和参与者之间的同步。
