---
type: Runbook
title: Newton 精化 div 不改变 int8 翻转
description: 把逐元素 Div 换成 Newton 精化除法后，目标用例的 int8 翻转数逐位不变，说明除法精度不是该失配的原因；另以最小 kernel 实测 dav-m300 fp32 Div 误差 ≤1 ulp（非 ~1e-4 相对误差）。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# Newton 精化 div 不改变 int8 翻转

## 现象

11_DequantSwigluQuant 的 `mode1` 用例出现一种很整齐的失配：同一组 25 个列在全部行上都翻 ±1（每行 24~25 个），`scale` 逐位一致，翻转处的 golden `v` 离 `.5` 边界 3.8e-6 ~ 0.031，且距离大致随 `|v|` 相对增长（`|v|` 约 10~90 时相对量级约 1e-4）。这个形态曾被解释为“dav_m300 的 `vdiv` 只有约 1e-4 相对精度、不是 IEEE 除法”——后经最小 kernel 实测否定（实测误差 ≤1 ulp，见验证信号）。

据此实现了 Newton 精化除法，并接到 silu、sigmoid、最终 `out/scale` 三处：

```cpp
// Newton-refined fp32 division. [Hypothesis, later disproved by a minimal-kernel
// probe: flip distances scaled relatively with |v|, suggesting plain vdiv on 3002
// was only ~1e-4 relative; probe measured dav-m300 fp32 Div within 1 ulp of the
// correctly-rounded result (94.5% 0-ulp, 5.5% 1-ulp, 0% >1-ulp; max rel ~7.9e-8).]
// golden uses IEEE div. q0=a/b; r=a-q0*b; q1=q0+r/b -> error back to ~1 ulp.
__aicore__ inline void DivExact(const LocalTensor<float>& dst, const LocalTensor<float>& a,
                                const LocalTensor<float>& b, const LocalTensor<float>& tmp,
                                uint32_t count)
{
    Div(dst, a, b, count);
    Mul(tmp, dst, b, count);
    Sub(tmp, a, tmp, count);
    Div(tmp, tmp, b, count);
    Add(dst, dst, tmp, count);
}
```

## 适用场景

- 工程形态：int8 输出、逐元素除法、误差表现为“相对量级随 |v| 增长的边界翻转”。
- API 路径：`Div`（vdiv）与“乘法 + 减法”的 Newton 一步精化。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：单条除法及其精化。
- 路线优先级：banned（作为“修复 vdiv 精度”的配方被本 trace 证伪）。

## 根因（本卡为负结果，不是修复）

观察结果否定了“vdiv 是原因”：

- 加 `DivExact` 前后，目标用例的失配数**逐位相同**（3640 → 3640），聚合失配只从 127043 变到 127045；
- 同一轮里 `scale` 对多个用例做逐位比较，结果为 bitwise equal（局部用例最大相对差 0，另一用例最大 18 ulp 但在容差内）。

如果翻转来自除法，精化后至少应该改变一部分边界判决；计数完全不变说明这些列上的差异来自**除法之前的 `out` 值**（输入契约 dtype 与该算子的 ulp 级差异），而不是 `out/scale` 或 silu/sigmoid 的除法。

直接测量同样否定除法精度假设：最小 kernel 实测 dav-m300 fp32 `Div` 对 fp64 精确舍入参考的误差上限为 **1 ulp**（8.4M 样本中 0% 超过 1 ulp，最大相对误差约 7.9e-8），并非 ~1e-4（见验证信号）。

## 解决配方

保留原 `Div`，不采用 `DivExact`。精化除法的写法（仅作为被证伪的尝试记录）：

```cpp
// 尝试（未保留）：Newton 一步
Div(dst, a, b, count);
Mul(tmp, dst, b, count);
Sub(tmp, a, tmp, count);
Div(tmp, tmp, b, count);
Add(dst, dst, tmp, count);
```

## 设计决策

- 不把 `DivExact` 留在最终 kernel：每个除法多 4 条向量指令，换来 0 个失配改善，纯亏。
- 诊断顺序改为“先核对 `scale` 是否逐位一致，再核对失配的 `v` 与边界距离，最后才怀疑单条算术指令”，避免被“相对增长”的形态误导。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- 用例：mode1、fp32 逐元素链、int8 动态量化。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- `scale` 逐位比较：目标用例 bitwise equal、max_rel=0、ulp_max=0；同批另一个用例 scale 也 bitwise equal。来源平台：310b；证据等级：tool_observed。
- 精化前目标用例失配 3640/252928、matched 0.985609、max|Δ|=1。来源平台：310b；证据等级：tool_observed。
- 精化后目标用例失配仍为 3640/252928、matched 0.985609、max|Δ|=1；聚合失配 127045（前值 127043）。来源平台：310b；证据等级：tool_observed。
- 最小 kernel 实测（2026-12-21，`vdiv_probe`：`Div(lo, a, b, count)` fp32、1 block、tile 4096，4 组共 8,388,608 样本：uniform[-100,100] / log-uniform 2^-40..2^40 / mantissa-exponent / subnormal-adjacent）：对 fp64 精确值舍入到 fp32 的参考，0 ulp 94.1–94.5%（subnormal 组 99.99%）、1 ulp 5.5%、**>1 ulp 0%**，max_ulp=1，max_rel≈7.9e-8（非 subnormal）；CPU fp32 基线 100% 0 ulp。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 该负结果只否定“本算子这些翻转由 vdiv 精度造成”；dav_m300 fp32 `Div` 已实测误差 ≤1 ulp（非 ~1e-4，见验证信号），但该 probe 覆盖 8.4M 随机样本而非穷举，其它算子若把除法结果直接量化，仍需按自身数值域做 `Div` vs 精确除法的对照。
- 若失配计数在精化后有小幅变化，不能仅凭“没有归零”就否定除法；应看“逐用例翻转数是否改变”这个更敏感的指标。
- 原未决项（未用最小 kernel 测 vdiv 的 ulp 上限）已于 2026-12-21 关闭：实测 max_ulp=1、0% >1 ulp；端到端计数不变的结论与之相容。

## 坏实践

- 用“边界距离随 |v| 相对增长”直接推断除法非 IEEE；`out` 的 ulp 级误差经过行 scale 归一化后也会呈现同样的相对增长形态。
- 在未做 `scale` 逐位核对之前就动算术指令，会把排查引向错误层。
- 把未经验证的定量误差估计（如 `~1e-4 relative`）写进代码注释当事实；应先用最小 kernel 实测再写进卡片或注释。

