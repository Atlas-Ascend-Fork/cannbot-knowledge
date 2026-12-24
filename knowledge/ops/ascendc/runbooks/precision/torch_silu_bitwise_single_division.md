---
type: Runbook
title: F.silu 逐位是 x/(1+exp(-x))
description: torch 的 fp32 F.silu 等价于单次 x/(1+exp(-x))，不是 x*(1/(1+exp(-x)))，用倒数乘法会带来约
  18% 的逐位差异。
tags:
- task.implementation
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# F.silu 逐位是 x/(1+exp(-x))

## 现象

11_DequantSwigluQuant 的 `swiglu_mode=0` 路径要求 `out = silu(gate) * up`，再按行 amax 动态量化到 int8。kernel 里最初写成

```cpp
Duplicate(scratchF, 1.0f, N);
Div(scratchF, scratchF, of, N);   // 1/(1+exp(-g))
Mul(of, gf, scratchF, N);         // g * (1/(1+exp(-g)))
```

即“先取倒数、再乘 gate”。结果是个别元素在 `.5` 边界翻 ±1；因为 `scale` 已逐位一致，无法用归约或 scale 解释，只能逐位对照 torch 的 silu 实现。

## 适用场景

- 工程形态：AscendC 复刻纯 PyTorch 原生链，输出经 int8（或其它低精度）量化，逐位对齐是硬要求。
- API 路径：`silu`/`sigmoid` 用 `Div` vs `Muls` 的差别；fp32。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1；CPU 对照 torch 2.9.0+cpu。
- 粒度：SwiGLU 激活表达式。
- 路线优先级：recommended_fastpath。

## 根因

浮点除法与“取倒数再乘法”的舍入路径不同：`g * (1/d)` 包含两次舍入（先算 `1/d`，再乘 `g`），而 `g / d` 只有一次除法舍入。torch 的 fp32 `F.silu` 走的是后者。CPU 上 200 万点扫描：

- `F.silu(t)` 与 `t/(1+exp(-t))` 逐位相等 **99.9998%**；
- `F.silu(t)` 与 `t*(1/(1+exp(-t)))` 逐位相等只有 **82.4%**；
- `F.silu(t)` 与 `t*sigmoid(t)` 也只有 82.4%。

也就是说，约 18% 的元素本来就会差 1 ulp；在 `v` 接近 `.5` 时，这 1 ulp 足以改变 int8 的取整方向。`mode1` 的 `torch.sigmoid` 则确实近似 `1/(1+exp(-x))`（逐位 99.9999%），所以 sigmoid 保留倒数形式，只有 silu 改成单次除法。

## 解决配方

修复前：

```cpp
if (swigluMode_ == 0) {
    Muls(of, gf, -1.0f, N);                 // -g
    ExpF32(of, of, scratchF, tmp1, uf, expT4, ibufI, N);
    Adds(of, of, 1.0f, N);                  // 1 + exp(-g)
    Duplicate(scratchF, 1.0f, N);           // numerator 1
    Div(scratchF, scratchF, of, N);         // sigmoid
    Mul(of, gf, scratchF, N);               // silu = g * sigmoid
}
```

修复后：

```cpp
if (swigluMode_ == 0) {
    // torch F.silu fp32 is bitwise x / (1 + exp(-x)) (single division),
    // NOT x * (1/(1+exp(-x))) -- CPU probe: 99.9998% vs 82.4% bitwise.
    Muls(scratchF, gf, -1.0f, N);
    ExpF32(scratchF, scratchF, of, tmp1, uf, expT4, ibufI, N);
    Adds(scratchF, scratchF, 1.0f, N);      // 1 + exp(-g)
    Div(of, gf, scratchF, N);               // silu(g) = g / (1+exp(-g))
}
```

## 设计决策

- 选“直接除”而不是“倒数 + 乘”，即使前者在向量单元上可能略慢；这里精度是硬约束，性能让位。
- `mode1` 的 sigmoid 仍用 `1/(1+exp(-z))`（`Duplicate(1)+Div`），因为 torch 的 sigmoid 与这一形式逐位 99.9999%；不要把 silu 的结论错误推广到 sigmoid。
- 保持 `activated * up` 再 `* quant_scale` 的乘法顺序与 ref 一致。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- CPU 对照：torch 2.9.0+cpu；扫描区间 [-20, 20]，2,000,001 点。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- `torch.sigmoid` vs `1/(1+exp(-x))`：逐位 0.9999985；vs `exp/(1+exp)`：逐位 0.5676。来源平台：310b；证据等级：tool_observed。
- `F.silu` vs `t*sigmoid(t)`：逐位 0.8244；vs `t/(1+exp(-t))`：逐位 0.9999980；vs `t*(1/(1+exp(-t)))`：逐位 0.8243。来源平台：310b；证据等级：tool_observed。
- 修复后设备侧最终全量 69/69 通过，int8 聚合 0.997302、max|Δ|=1。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 该结论针对 fp32 + 当前 torch CPU 实现；fp16/bf16 的 silu 或在 NPU 上直接调用 `Silu`/`Sigmoid` 融合算子的舍入路径可能不同，需另做逐位对照。
- `torch.exp` 的向量化路径与标量 `expf` 在极端饱和区可能不同；本算子在饱和区经 clamp 后对 int8 不影响。
- 未决项：设备侧“仅修改 silu 形式”的 A/B 计数未单独采集（同一批修改还改了 exp 与 bias 同步），所以端到端翻转数的下降无法完全归因到 silu；逐位对齐证据来自 CPU 模拟。

## 坏实践

- 用 `g*sigmoid(g)` 或 `g*(1/(1+exp))` 作为 `F.silu` 的等价实现，并假设逐位一致；在 int8 量化场景会放大成边界翻转。
- 只看“数值误差在 1 ulp 内”就放行，不检查该 ulp 是否改变了后级的取整方向。

