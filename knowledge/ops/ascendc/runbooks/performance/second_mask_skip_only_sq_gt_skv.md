---
type: "Runbook"
title: "二次掩码兜底跳过需几何无全遮行且数值前提已证明"
description: "p 的第二次掩码兜底全遮行（xm=-40000）；Sq<=Skv 且 causal/窗口参数非负时可保证每行至少有一个有效位置，但只有已确认目标实现中所有被遮列 exp(mask_fill−xm) 为 0 且 xs 有限、为正时才可跳过二次清零，无法保证时保留 Select。"
tags: [task.optimization, topic.performance.analysis]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/Select.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/Compare.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T11:46:00Z'
platforms: ["310p"]
---

# 二次掩码兜底跳过需几何无全遮行且数值前提已证明

## 现象

FlashAttentionBwd 的 k1 在做完 `s` 的掩码（被遮位置置 -40000）与 `p = exp(s−xm)/xs` 之后，还有第二段"掩码列 p=0"兜底：把被遮位置的 p 再 `Select` 成 0。原因是若某行**全部**列都被遮，该行 `xm` 会是 -40000，`exp(s−xm)=exp(0)=1`，exp 下溢不再能自动清零，必须显式刷 0。

这段兜底是逐行 × 多条件的重活：每个 tile 上按行环执行 `Duplicate`+`Compare`+`Select`（三个掩码条件各一套），与第一段掩码同量级。整轮 perf 当时相对参考路线慢约 27%，且拖后腿的用例（c2/c4/c5/c7/c9）几乎都是"大 tile 且启用掩码"的形状。

一个几何事实：当 `Sq ≤ Skv` 时，causal（`c > r + Skv − Sq`）、左窗（`c < r + Skv − Sq − wl`）、右窗（`c > r + Skv − Sq + wr`）在 `wl,wr ≥ 0` 下都**不可能**覆盖一整行——任意行至少有一个列不被任何条件命中（例如列 `c = r + Skv − Sq` 同时满足三者）。因此全遮行只在 `Sq > Skv` 时可能出现。但几何只保证“每行至少有一个有效位置”；被遮列的 `p=exp(mask_fill−xm)` 要为 0，还必须确认目标实现中所有被遮列的 `exp(mask_fill−xm)` 为 0 且 `xs` 有限、为正。若无法保证（例如有效分数可能接近 `mask_fill`：有效分 -39999、填充 -40000 时 `exp(-1)` 仍非零），不能跳过，必须保留 Select。

## 适用场景

- 工程形态：kernel 直调，attention 反向的 softmax 掩码段。
- API 路径：`Select`/`Compare`/`Duplicate`（行环形态）、掩码条件几何（causal / window_left / window_right / softcap）。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002 / m200）+ CANN 9.1.0。
- 适用粒度：operator_family（带 causal/滑窗掩码的 attention 类算子）。
- 路线优先级：recommended_fastpath（几何无全遮行且数值前提已证明时才跳过；无法保证时保留兜底段）。
- 明确不适用/未验证场景：`wl`/`wr` 允许负值、或掩码语义不是"causal/左右窗的并集"的自定义掩码；Sq>Skv 或数值前提无法保证时必须保留兜底。

## 根因

第二段掩码在语义上只解决"全遮行 xm=-40000"这一种情形；其余被遮位置的 p 只有在目标实现中 `exp(mask_fill - xm)` 确实为 0、且 `xs` 有限、为正时才为 +0。不能用固定差值阈值推定 exp 必然归零（边界 f32 值可能仍是非零次正规数）；若 `xm` 可能接近 `mask_fill`，该数值前提不成立。

跳过第二段需要几何与数值两个前提同时成立。几何上，当 `Sq ≤ Skv` 时，列 `c = r + Skv − Sq` 同时满足所有已启用的非负窗口及 causal 约束，因此每行至少有一个有效位置（无全遮行）：

- causal：被遮 ⟺ `c > r + Skv − Sq`；行 r 未遮列集合为 `c ≤ r + Skv − Sq`，当 `r + Skv − Sq ≥ 0` 时非空（`Sq ≤ Skv` 时对任意 r≥0 成立）。
- 左窗：被遮 ⟺ `c < r + Skv − Sq − wl`；未遮列 `c ≥ r + Skv − Sq − wl`，只要 `r + Skv − Sq − wl ≤ Skv−1` 即非空；`Sq≤Skv` 且 wl≥0 时显然成立。
- 右窗：被遮 ⟺ `c > r + Skv − Sq + wr`；未遮列 `c ≤ r + Skv − Sq + wr`，只要该值 ≥0 即非空；`Sq≤Skv` 且 wr≥0 时成立。
- 三者取并：`c = r + Skv − Sq` 同时满足全部已启用条件，故并集覆盖不了整行。

当 Sq≤Skv 时，列 c=r+Skv−Sq 同时满足所有已启用的非负窗口及 causal 约束，故每行至少有一个有效位置。只有已确认目标实现中所有被遮列的 exp(mask_fill−xm) 为 0 且 xs 有限、为正时，才能跳过二次清零。无法保证时保留 Select。

## 判别方法

1. 在 kernel 里找出"第二次对 p 做掩码 Select"的代码段，确认它的注释/语义是"全遮行兜底"。
2. 判断全遮行是否存在：对每个 mask 条件写出"未遮列集合"，检查是否恒非空；或在 host 侧对用例枚举 `(Sq,Skv,causal,wl,wr)` 用布尔矩阵直接验证"每行至少一个未遮列"。
3. 先在一个 `Sq ≤ Skv` 的掩码用例上关掉该段，与参考逐项比误差（本例为 0.00e+00）再推广。

## 解决配方

**before（只要启用掩码就执行兜底段）**

```cpp
            // 掩码列 p=0（exp 下溢已 0; 全掩行 xm=−40000 时兜底; 行掩码重算）
            if (hasMask) {
```

**after（几何无全遮行且数值前提已证明时才跳过；无法保证时保留）**

```cpp
// 伪代码：numericSafe 表示已证明“所有被遮列 exp(mask_fill − xm) 为 0 且
// xs 有限、为正”；未知时取 false，保留 Select 二次清零。
if (hasMask && (Sq > Skv || !numericSafe)) {
    // 执行二次掩码清零
}
```

原实测代码（仅适用于该数值前提已确认的历史示例）：

```cpp
            // 掩码列 p=0（exp 下溢已 0; 全掩行 xm=−40000 时兜底; 行掩码重算）
            // [perf-B5] 全遮行仅 Sq>Skv 可能存在（causal/wl/wr>=0 的并集
            // 覆盖不了整行——r2 同规则 50/50 实证）。本算子实测时已确认
            // 数值前提：所有被遮列 exp(mask_fill − xm) 为 0 且 xs 有限、为正。
            if (hasMask && Sq > Skv) {
```

## 设计决策

- 条件优先用编译期已知的标量 `Sq > Skv` 判全遮行几何（零成本），叠加 `numericSafe` 数值前提才允许在 `Sq ≤ Skv` 时跳过；未证明时保留兜底段。不逐行判断"该行是否全遮"：后者需要额外归约/比较，开销与兜底段本身同量级。
- 该规则不是本 trace 首创：复合实现版本（r2）就用同一条件通过了 50/50 全量；本卡把它带进纯 kernel 版并复验。
- 保留兜底段（不删除）：`Sq > Skv` 的用例（如因果解码类形状）或数值前提无法保证时仍然需要它。

## 系统信息

- 平台：Ascend 310P3（DAV_2002 / m200），CANN 9.1.0。
- 工程：`70_FlashAttentionBwd/kernel/op70_fabwd.cpp`（k1）。
- 复验：`tests/probe_nan2.py`（单例逐输出误差）、`tests/probe_feat.py`（特性子测，`grep -c FEAT_OK`）、全量 `tests/test_op70.py`。

## 验证信号

来源：op70 迁移会话，B5 上线后的单例复测、特性子测与整轮 perf。

- 用例 0 三输出 `err_fin_max` 全 0.00e+00；特性子测输出 `FEAT_OK`（计数 1）（来源平台：310p；证据等级：tool_observed）。
- 整轮 10 例几何平均相对基线路线由约 1.68 倍（前一阶段）升至约 1.98 倍；单例相对前一阶段：`[3,400,72,128]` 约 1.23 倍、`[3,200,64,128]` 约 1.27 倍、`[1,300,56,128]`（bf16）约 1.16 倍、`[3,2048,64,128]` 约 1.37 倍（同一 ref 参照路线；来源平台：310p；证据等级：tool_observed）。
- 全量精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 几何前提是 `wl ≥ 0 且 wr ≥ 0`。若参数允许负值（例如 wl=-1 表示"无左窗"而不是"0"），边界条件需要重算；本算子里 -1 表示不启用该条件。
- 若自定义掩码不是 causal/左右窗的并集（如 document mask、任意 bool 掩码），"Sq≤Skv 无全遮行"的结论不成立，不能跳过。
- 即使几何上无全遮行，若无法确认目标实现中所有被遮列的 `exp(mask_fill − xm)` 为 0 且 `xs` 有限、为正（例如有效分数可能接近掩码填充值），被遮列 p 仍可能非零，必须保留显式清零。
- 未验证场景：`Sq > Skv` 但只有部分行全遮的用例（此时兜底段照常执行，未测其开销）；f16 的 p 链。
- 未决项：把"逐行是否全遮"的预判做成 host 侧的一次性标量（例如 `cap>0` 或特殊掩码组合导致的全遮行），可进一步减少兜底段触发面；未实现。

## 坏实践

- 把"兜底段"当成"掩码语义的一部分"无条件保留：它只在几何上可能存在全遮行或数值前提未证明时必要，却付了全量开销。
- 仅凭几何（`Sq ≤ Skv` 无全遮行）或"删掉兜底段后测试全过"就跳过：还必须证明目标实现的数值前提（所有被遮列 `exp(mask_fill−xm)=0` 且 `xs` 有限、为正），且 `Sq > Skv` 的用例才会暴露全遮行。

## 误诊

- 起初把 c9 的慢归因到"k1 的 Mmad 事件链"（agent_reported），B5 上线后该例提速约 1.37 倍，说明掩码段才是当时的主要可削项。
