---
type: "Runbook"
title: "128 行配对出口的确定性误差"
description: "把 kernel B 的出口任务从 64 行改成 128 行配对（P/Mmad/读出全部 mRows）后，代表例每次都以确定性 max_abs 失败；该 M=128/L0C 形态在 310P 上不成立。"
tags: [task.debugging, topic.precision, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_3D.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# 128 行配对出口的确定性误差

## 现象

在 NystromAttention 正向合并会话里（基座是 s3/出口版），大例 case29/49 的 kernel B（NYST 出口核）按 64 行任务计费，出口任务数偏多。为了把两个行块合成一个任务，把 kernel B 改成"128 行配对"：`mRows = 128`、P 暂存与 L0A/L0C 槽按 128 行放大、读出按 `mRows/64` 分片、`Load3DSetFMatrixCal` 的通道数从 `M64` 改成 `mRows`，并只对 `Lp=64、dp=64、nRB` 为偶数的形状启用。

改动在独立 `build_pair` 目录编译通过，随即用单独空闲卡跑 case9/29 精度冒烟。case9 报告：

```json
{
  "case": 9,
  "shape": "q=[3, 12, 127, 60] nl=31 float16",
  "max_abs_ours_vs_gold": 0.5658696889877319,
  "max_abs_ref_vs_gold": 0.0005856752395629883,
  "parity_gate": 0.0011713504791259766,
  "pass": false,
  "attempts": 4
}
```

（门限口径为 `max(2×参考误差, 1e-3)`，即 0.0011713504791259766。）

`attempt_evidence` 里三次 fail-confirm 的 `e_o` 全部是 `0.5658696889877319`，四次运行逐位一致。会话据此整项回退，未把该路径带入候选。

## 适用场景

- 工程形态：kernel 直调，kernel B 出口把 UB 结果按 `[B,S,nh,D]` 直接写 GM。
- API 路径：`Mmad`（PV）、`LoadData`/`Load3DSetFMatrixCal`、`DataCopyParams(validRows, blocks, srcGap, dstGap)`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0。
- 适用粒度：same_operator（NystromAttention 的 64 行任务形态）。
- 路线优先级：banned（已验证失败、已回退，不再复用 M=128 出口快道）。
- 明确不适用 / 未验证场景：未验证其他 dp/Lp 组合或 128 行输入非配对的形态；不要把"128 行一定不行"外推到其他算子。

## 根因

已确认的事实是：只要把 kernel B 的 `mRows` 从 64 放到 128，case9 就以同一数值失败，且失败与随机性无关（四次逐位一致）。这说明是布局/寻址层面的确定性错误，不是累加顺序噪声。

可能的机制（未在 trace 中定案）：P 的 L0A 独立槽从 `l0a[M64*KCH]` 改到 `l0a[2*M64*KCH]`、L0C 的 PV 输出仍从 `l0c[M64*128]` 起、读出按 `mRows/64` 两个分片，三者中任一处的 128 行 stride 与 `Load3DSetFMatrixCal(1, mRows, pad0)` 不匹配，都会让第二个 64 行块读到错位的 P 或写错 C 槽。会话在发现确定性错误后没有继续切片定位。

## 解决配方

没有成功配方；正确做法是整体回退到 64 行形态（该会话从 `.v2_direct` 检查点恢复 kernel B 源码并重建）。

before（尝试的 128 行关键片段，来自实际 Edit）：

```cpp
        const int32_t u = task / tasksPerU;
        const int32_t taskInU = task - u * tasksPerU;
        const int32_t rb = pairRows ? (taskInU * 2) : taskInU;
        ...
        for (int32_t mh = 0; mh < mRows / M64; ++mh) {
            for (int32_t c0 = 0; c0 < Lp; c0 += 64) {
                DataCopy(tD, l0c[c0 * mRows + mh * M64 * M64], ...);
            }
        }
        ...
            LoadData(l0a[2 * M64 * KCH], l1aP, pA16);   // P 独立槽（pairRows 为 128 行）
            Mmad(l0c[M64 * 128], l0a[2 * M64 * KCH], l0b[2 * 128 * KCH], mpPV);
        ...
        const int32_t validRows =
            (S - rb * M64 >= mRows) ? mRows : (S - rb * M64);
        ...
        Load3DSetFMatrixCal(1, static_cast<uint16_t>(mRows), pad0);
```

after（回退后恢复的 64 行形态，节选）：

```cpp
            LoadData(l0a[M64 * KCH], l1aP, pA16);   // P 先进 L0A，再发一颗 Mmad
            Mmad(l0c[M64 * 128], l0a[M64 * KCH], l0b[2 * 128 * KCH], mpPV);
        ...
        const int32_t validRows =
            (S - rb * M64 >= M64) ? M64 : (S - rb * M64);
        ...
    Load3DSetFMatrixCal(1, static_cast<uint16_t>(M64), pad0);
```

## 设计决策

- 动机：case29/49 的出口任务数减半，理论上减少每任务的固定事件与 P staging 次数。
- 被放弃的候选：把两个行块放进同一个任务，但**只放大 L0C 而保持 P 的 64 行独立槽**（仍需要两次 P staging，收益减半且地址账更复杂）。
- 最终选择：回到已被大量案例验证的 64 行任务形态；接受出口任务数不降，转而从"直接写最终布局"和"跳过无效尾行"拿收益。
- 当前路线档位：banned（M=128 快道）。

## 性能影响

该实验没有产生可计入的性能结论：会话在精度失败后停止，未采集 128 行版本的 quick。不要引用任何"配对后变快"的说法。

## 预防

- 改 `mRows` 时同时审计四处：P 的 L0A 槽偏移、PV 的 L0C 基址、读出循环的 `c0 * mRows`、`Load3DSetFMatrixCal` 的通道参数；任何一处仍按 64 行都会造成"第二块错位"。
- 先用只有一个 128 行任务的最小形状（如 nRB=2）确认第二块正确，再扩到多任务。
- 对"只影响偶数 nRB"的分派要特别小心：case9（nRB 为奇数）本应走 64 行路径，却仍失败，说明分派条件或源码路径没有按预期收窄——先验证分派真的生效。

## 验证信号

来源：NystromAttention 正向合并会话（310P3 实机），128 行配对实验在独立 build 目录编译通过后跑 case9 精度冒烟。

- case9 的 `max_abs_ours_vs_gold` 为 0.5658696889877319，ref 为 0.0005856752395629883，门限 0.0011713504791259766，`attempts=4` 且三次 fail-confirm 数值逐位相同（来源平台：310p；证据等级：tool_observed）。
- 回退到 64 行形态后，该候选版本后续主精度分片累计通过并在合并报告中达到 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 未验证：128 行配对在其他 dp（如 dp=128）或 Lp=128 下是否同样失败。
- 未验证：失败是否只发生在 `nRB` 偶数分派之外的路径；当前现象与分派条件矛盾，说明分派审计本身也需要复核。
- 未决项（优先）：复现并追根因到机制层——用单任务 128 行输入逐槽 dump P/L0C，确认是 P 第二块、C 槽偏移还是 FMatrix 参数错位；在定案前不要重新启用该快道。

## 坏实践

- "编译通过 + 只跑一个 shape 就上线"：该改动只对偶数 nRB 启用，但失败出现在 case9（奇数 nRB），说明分派/源码审计没做。
- 用"四次一致"解释成"确定性精度问题"后直接回退而不定位：回退是正确止损，但丢掉了可复用的机制结论；至少应保存失败切片的 dump。

## 误诊

- 会话曾判断"该 M=128/L0C 布局路径不成立"，这是现象层面的结论；真正的错位点（P/C/FMatrix 三者之一）未被证实。
