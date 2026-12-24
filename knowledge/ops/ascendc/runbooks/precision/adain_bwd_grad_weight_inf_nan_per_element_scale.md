---
type: Runbook
title: grad_weight 的 Inf/NaN 语义：先积后缩 vs 逐元素
description: std=0 时先 sum(g·x_c) 再乘 1/std 会把混合 ±Inf 变成带符号 Inf，而参考的逐元素乘后再归约会得到 NaN；需增加逐元素
  g·x_c·inv 的第四个归约。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# grad_weight 的 Inf/NaN 语义：先积后缩 vs 逐元素

## 现象

修复 CAST_RINT 饱和问题后，device 精度仍有一组 grad_weight 失败：

```
FAIL json_04:grad_weight ratio=0.998047 max_abs=108.8 lim=1.393e+05 nan_mm=1 inf_mm=1 n_unmatched=1
FAIL json_23:grad_weight ratio=0.750000 max_abs=1.411 lim=237.4 nan_mm=1 inf_mm=1 n_unmatched=1
FAIL json_28:grad_weight ratio=0.994141 max_abs=215.8 lim=4.526e+04 nan_mm=6 inf_mm=6 n_unmatched=6
FAIL json_32:grad_weight ratio=0.994792 max_abs=15.95 lim=1974 nan_mm=1 inf_mm=1 n_unmatched=1
FAIL json_33:grad_weight ratio=0.994792 max_abs=10.81 lim=5635 nan_mm=2 inf_mm=2 n_unmatched=2
```

特征：失败元素全是 NaN/Inf 种类失配，且 `nan_mm == inf_mm == n_unmatched`；集中在含 std=0 平面、C 较小的用例（C=4 时 1 个通道失配 → ratio 0.75）。

## 适用场景

- 工程形态：AscendC kernel 先算平面级归约 `A = Σ(g·x_c)`，再乘标量 `inv = 1/std` 得到 `grad_weight` 的通道部分和。
- API 路径：`Mul`/`ReduceSum` 的归约；输出为 per-channel 量。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1。
- 粒度：per (N,C) 平面的加权和，再沿 N 汇总到 C。
- 路线优先级：recommended_fastpath（每 tile 增加一次 `Muls` 与一次 `Add`，并多一个 ReduceSum）。
- 不适用：std 恒为正且远离 0（无 Inf/NaN）的场景，或契约不要求 Inf/NaN 位置一致。

## 根因

参考的 `grad_weight[c] = Σ_{n,h,w} g·x_c/std` 是**逐元素先乘 1/std 再归约**；kernel 若先算 `A = Σ(g·x_c)` 再乘 `inv`，在 std=0 时 `inv=Inf`，`A*Inf` 的符号只取决于 A 的有限符号，而参考中逐元素的 `g·x_c·Inf` 可能是混合 ±Inf，归约后得到 NaN（IEEE：Inf + (-Inf) = NaN）。

机制推导（单平面、N=1、std=0）：
- 参考：`xn = x_c/0` → 逐元素 ±Inf；`g*xn` → 逐元素 ±Inf（0 元素得 NaN）；`sum` 只要同时出现 +Inf 与 -Inf 就是 NaN。
- Kernel：`A = Σ(g·x_c)` 为有限值；`A * Inf` 得到一个带符号 Inf（A=0 时才是 NaN）。
两者在「混合符号」平面上必然不同：一个 NaN、一个 ±Inf。因此必须逐元素乘 `inv` 后再归约，保留参考的非有限值集合。

## 解决配方

Before（Phase1 只累加三个归约，通道用 `A*inv`）：

```cpp
Mul(gv, gv, xc, cur);          // gv = g*xc
PipeBarrier<PIPE_V>();
Add(acca, acca, gv, cur);      // A = Σ(g*xc)
PipeBarrier<PIPE_V>();
Add(accx, accx, xc, cur);
...
const float A = reda.GetValue(0);
...
chanw.SetValue(c, chanw.GetValue(c) + A * inv);   // 先积后缩
```

After（增加第四个归约 Sgxn = Σ((g·x_c)·inv)）：

```cpp
// 先把 inv 提到 tile 循环之前（每个平面一次）
Duplicate(stdv, stdval, ADB_LANES);
PipeBarrier<PIPE_V>();
Div(invv, ones, stdv, ADB_LANES);
SetFlag<HardEvent::V_S>(0);
WaitFlag<HardEvent::V_S>(0);
const float inv = invv.GetValue(0);

Duplicate(accg, 0.0f, tl);
Duplicate(acca, 0.0f, tl);
Duplicate(accx, 0.0f, tl);
Duplicate(accw, 0.0f, tl);   // 新增：逐元素 g*xn 的累加器
PipeBarrier<PIPE_V>();

for (uint32_t t0 = 0; t0 < HW_; t0 += tl) {
    ...
    Mul(gv, gv, xc, cur);          // g*xc
    PipeBarrier<PIPE_V>();
    Add(acca, acca, gv, cur);      // A  = Σ(g*xc)
    PipeBarrier<PIPE_V>();
    Muls(gv, gv, inv, cur);        // (g*xc)*inv = g*xn 逐元素
    PipeBarrier<PIPE_V>();
    Add(accw, accw, gv, cur);      // Sgxn 累加
    PipeBarrier<PIPE_V>();
    Add(accx, accx, xc, cur);
    PipeBarrier<PIPE_V>();
}

ReduceSum(redg, accg, sh, static_cast<int32_t>(tl));
ReduceSum(reda, acca, sh, static_cast<int32_t>(tl));
ReduceSum(redx, accx, sh, static_cast<int32_t>(tl));
ReduceSum(redw, accw, sh, static_cast<int32_t>(tl));   // 新增
SetFlag<HardEvent::V_S>(0);
WaitFlag<HardEvent::V_S>(0);
const float S1   = redg.GetValue(0);
const float A    = reda.GetValue(0);
const float SX   = redx.GetValue(0);
const float Sgxn = redw.GetValue(0);

chanw.SetValue(c, chanw.GetValue(c) + Sgxn);   // 逐元素积后归约
```

`A` 仍用于 `gvar`/`gmean`；`Sgxn` 只用于 `grad_weight`。

## 设计决策

- 不把 `grad_weight` 改成「对每个元素做除法」：`Muls(gv, gv, inv)` 与参考的 `g*(x_c/std)` 在有限域只有 1-2 ulp 的 parenthesization 差异，但在 Inf 域能复现同样的「混合 ±Inf → NaN」集合，是成本最低的正确路径。
- `inv` 从 tile 循环内提到循环外：逐元素乘需要每个平面一个标量，提前算一次顺带减少重复 Div。
- 多一个 ReduceSum 与两个向量指令/tile；在 `cpad`/小 C 的通道归约里不构成瓶颈。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）。
- 工具链：CANN 8.5.1，bisheng，raw-launch。
- 形态：主 kernel 的 Phase1（只归约/标量，不做 MTE3 store）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修正前：5 个用例的 grad_weight 出现 `nan_mm==inf_mm==n_unmatched`（1-6 个元素），最小 ratio 0.75。来源平台：310b；证据等级：tool_observed。
- 修正后：上述用例全部通过；最终精度 82/82，grad_weight matched_ratio 全部 1.0。来源平台：310b；证据等级：tool_observed。
- 最终 pytest 4 项全过（含 std=0 边界）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：只验证了「逐元素乘 inv 再归约」与参考在这一算子输入域的等价；其他 parenthesization（例如先除后乘）在 Inf/NaN 域的集合是否一致未逐一证明。
- 有限域精度会从「sum 后一次乘」变成「每元素乘后 sum」，舍入略有差异；本算子仍在相对误差判据内，但极端抵消场景需重新评估。
- 该修复依赖 `inv` 的标量提取（V_S 后 GetValue）；若改用其他 inv 计算路径需复核非有限值。

## 坏实践

- 用 `A*inv` 近似 `Σ(g·xn)` 并声称「数学等价」——数学等价只在有限域成立，Inf/NaN 域不等价。
- 为了让 NaN 位置一致而在测试里把 NaN 当通配——会掩盖真实的非有限值语义错误。

## 误诊

- 把 `nan_mm==inf_mm` 误判为 CAST 饱和未修干净：cast 修正只影响「NaN→0」，而此处是「NaN vs Inf」的种类差异，属于求和顺序；判别方法是看 grad_input 是否已通过、以及失败是否只出现在 std=0 的通道。

