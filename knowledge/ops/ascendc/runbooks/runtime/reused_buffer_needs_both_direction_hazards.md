---
type: Runbook
title: "A reused buffer needs both direction hazards — the reverse edge is the forgotten one and omitting it returns plausible wrong numbers, not a crash"
description: "A reused buffer needs both direction hazards — the reverse edge is the forgotten one and omitting it returns plausible wrong numbers, not a crash 950DT 在同一 K tile 内做六 pass 时，B1/B2 双块复用可能让非对齐 K 的补零区读到上轮面板。用 K 编码、槽位和单 pass 对照追旧值。950PR 多 K tile 才错时查覆写旧 L1 前的反向同步。"
tags:
- task.design
- topic.architecture
status: draft
sources: []
created_at: "2026-09-16T00:00:00Z"
updated_at: "2026-12-03T08:47:00Z"
platforms: ["950"]
aliases: ["OL-316", "复用 Cube 缓冲区时核对读完再覆写"]
---

> **来源说明（2026-10-15）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；按社区评审要求降为 draft，待补可复核来源后回升。
# OL-316 — OL-316: A5Ops additive extension

## 适用场景

- 适用平台与范围：soc=Ascend950PR; cann=9.1.0; bisheng=n/a; op_class=any tiled cube kernel; kernel_type=MIX。
- 验证来源：soc=Ascend950PR (957b); cann=9.1.0 — two independent instances in one kernel。

**OL-316** — **A reused buffer needs BOTH direction hazards; the REVERSE edge is the forgotten one and omitting it returns plausible wrong numbers, not a crash.** Forward (producer done → consumer may read) is always written because its absence breaks iteration 1; **reverse** (consumer done → producer may overwrite) only bites from iteration 2 and silently races. **Two instances in ONE kernel**: segment loop missing `FIX_MTE2` ⇒ segments of one length exact and others wrong (**length-dependent, not position-dependent**); K-tile loop missing `MTE1_MTE2` ⇒ 16306/16384 wrong at K>KT but correct whenever the loop ran once. ⭐ **Diagnostic**: a fault tracking a LOOP PARAMETER rather than position implies buffer reuse (only reuse makes iteration N depend on N-1); a kernel correct when its loop runs ONCE and wrong when twice is a missing reverse hazard until proven otherwise. ⚠️ Two capacity hypotheses were refuted first (L0A → M-tiling implemented, still failed; then L0B) — capacity stories are seductive because the failure IS about buffers, and absorb unlimited debugging; the control that localised it was **running the NEW tiled code at the KNOWN-GOOD size** (0/16384 ⇒ rewrite sound, fault specific to multi-tile). **Apply by reading, not measuring**: enumerate buffers reused across iterations and confirm both edges before any experiment.

- Former A5Ops ID: `OL-316`
- Fusion disposition: `additive_new`

`applies_to: soc=Ascend950PR; cann=9.1.0; bisheng=n/a; op_class=any tiled cube kernel; kernel_type=MIX`
`verified_on: soc=Ascend950PR (957b); cann=9.1.0 — two independent instances in one kernel`
**Principle.** Any buffer written by one pipe and read by another needs **two** `SetFlag`/
`WaitFlag` edges, not one: the **forward** edge (producer done → consumer may read) *and* the
**reverse** edge (consumer done → producer may overwrite). The forward edge is the one everybody
writes, because omitting it visibly breaks the first iteration. **The reverse edge only matters
from the second iteration onward, and omitting it does not crash — it silently races and returns
numbers of the right shape, dtype and magnitude.**
**Two instances in the same kernel, found weeks apart in effort:**
| loop | missing edge | symptom |
|---|---|---|
| per-expert segment loop | `FIX_MTE2` (Fixpipe drained L0C → next segment may refill L1/L0) | segments of one size exact, others wrong — **length-dependent, not position-dependent** |
| K-tile loop | `MTE1_MTE2` (LoadData read L1 → next tile may overwrite L1) | 16306/16384 wrong at K>KT; correct whenever the loop ran only once |
⇒ In both cases the forward edge (`MTE2_MTE1`) was present and looked complete.
**Diagnostic value of the symptom shape.** A fault that tracks a *loop parameter* (segment
length, tile count) rather than *position in the loop* points at buffer reuse, because only reuse
makes iteration N depend on iteration N-1's completion. That signature is what separated this
from ordering and offset bugs. Conversely, a kernel that is correct whenever its loop executes
**once** and wrong when it executes twice is a missing reverse hazard until proven otherwise.
⚠️ **Two capacity hypotheses were refuted before the real cause was found** — "L0A too small, so
tile M as well" (M-tiling was implemented; it still failed) and "L0B too small". Buffer-capacity
explanations are attractive because the failure *is* about buffers, and they will absorb any
amount of debugging effort. **The control that localised it: run the NEW tiled code at the
KNOWN-GOOD size.** It passed `0/16384`, proving the rewrite sound and the fault specific to
multi-tile operation — see the sibling rule that a bisect needs an arm which PASSES.
**How to apply.** Before debugging a tiled kernel, enumerate every buffer reused across
iterations and confirm **both** edges exist for each. This is cheaper than any measurement:
it is a read of the source, and it would have saved two device-experiment cycles here.

### 同一 K tile 内做六 pass 时读到上轮面板

记录 `(tile, pass, B1 槽, B2 槽)`、各槽的最近写入者和最后消费者。用不同 K 坐标填入整数编码，保留 padded K 的零区，再按零区中出现的编码追旧值。单 pass 的槽位复用节奏不同，可作为对照。

固定输入比较单 pass/六 pass、实配一块/两块，并重复无插桩版。A1/B1 槽要等前次 LoadData 读完才允许 MTE2 覆写。A2/B2 槽要等对应 Mmad 消费结束才释放。若四个队列的深度同时改变，需另取仅改变一个方向依赖的对照才能定位具体槽。

#### 用实际 B 槽和前缀差确认旧代面板

对照的 Ascend950DT 分别使用 CANN 9.1.0 和 9.2.0。将当前与上一代 B 面板完整初始化到两块独立 GM，只改变目标 pass 选中哪个代次。使用正常 GM→B1→B2→Mmad 路径。每次读出 B1 才释放 L1 槽，每次 Mmad 完成后才释放 B2 槽。读回每个 pass 的 B 源地址、B1/B2 偏移与 FP32 累加前缀，用相邻前缀之差确认实际贡献。

## 验证信号

各版本重新构建正常、选上一代、恢复三版，按此顺序比较相同的五个输入。每个输入都运行带前缀读回和只写最终矩阵两条路径。

- 在 9.1.0 上，尾 tile 的 B1/B2 槽偏移在 `0x800/0x0` 与 `0x1000/0x800` 两组间轮换。仅 K96 双槽六 pass 的 pass 2（从 0 计）选择旧代，在第一组槽读回的首元素贡献依次为 3472、31648、3472，差 28176。五组带探针和只写最终输出的结果逐位一致，三进程退出码为 0、0、0（来源平台：950，Ascend950DT，CANN 9.1.0；证据等级：artifact_verified）。
- 在 9.2.0 上，按相同输入字节和逐 pass 前缀差独立解码，目标 pass 的首元素贡献同样为 3472、31648、3472。五组带探针和只写最终输出的结果逐位一致。三个进程在完整回读后分别退出 0、137、137（来源平台：950，Ascend950DT，CANN 9.2.0；证据等级：artifact_verified）。

| 冻结输入 | 最终首元素，正常 → 换代 → 恢复 | 不符元素数（共 256 项） | 来源平台 / 证据等级 |
| --- | --- | --- | --- |
| K96 双槽六 pass | 65136 → 93312 → 65136 | 0 → 256 → 0 | 950DT，9.1.0、9.2.0 / artifact_verified |
| K96 单槽六 pass | 65136 → 65136 → 65136 | 0 → 0 → 0 | 950DT，9.1.0、9.2.0 / artifact_verified |
| K96 双槽单 pass | 10800 → 10800 → 10800 | 0 → 0 → 0 | 950DT，9.1.0、9.2.0 / artifact_verified |
| K128 双槽六 pass | 85872 → 85872 → 85872 | 0 → 0 → 0 | 950DT，9.1.0、9.2.0 / artifact_verified |
| K48 双槽六 pass | 31840 → 31840 → 31840 | 0 → 0 → 0 | 950DT，9.1.0、9.2.0 / artifact_verified |


## 修复对照

### 从同一槽确认最后一次消费

在 950DT、CANN 9.2.0 上，每个 pass 都在 B1 的最后一次 LoadData 完成后、B2 的最后一次 Mmad 完成后读取设备计数器。记录这两个时刻、下次获取该槽的时刻，以及每个 pass 都用 Fixpipe 读回的 FP32 矩阵。两层均在上次消费完成后才复用。用相邻矩阵之差判断读到了哪一代数据。

下面的差异展示第二个 K 块的目标 pass 实际选择哪一块已初始化的 B 面板。其余 pass、加载参数与同步方式保持一致。

```diff
- auto bSource = previousB[panelOffset];
+ auto bSource = currentB[panelOffset];
```

在 K96、双槽、六 pass 的对照里，第二块第 3 次乘加的首元素从正常 3472 变为 31648，修复后恢复 3472。实际使用的 B1、B2 槽内存偏移分别为 0x800、0x0。全部 256 个最终值随之恢复。单 pass 从未执行这次加载。四个控制输入均与参考逐位一致，带和不带观测的最终值相同。修复进程曾退出 137，同一修复制品独立复跑完整读回后退出 0。三版各有一轮正常退出并核对全部五例。（来源平台：950，CANN 9.2.0；证据等级：artifact_verified）

## 失效边界

受控对照通过独立、完整初始化的面板选择代次。单 pass 只执行 pass 0，未访问目标 pass 2。原双槽物理竞争的最后消费者和需要补的反向事件仍需原故障同次运行的证据。

## 误诊

- 输出与上一代面板的参考相同时，还需跟踪相同槽的实际写入与最后一次读取，才能定位需要补充的依赖。
