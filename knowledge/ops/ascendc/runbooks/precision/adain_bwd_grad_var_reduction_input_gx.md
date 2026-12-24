---
type: Runbook
title: grad_var 归约输入：Σ(g·x_c) 而非 Σg
description: AdaIN 反向的 grad_var 需要 x_c 加权和 A=Σ(g·x_c)；误用 S1=Σg 会让所有含 std^-3 的项错位。CPU
  fp32-vs-fp64 预模拟在设备前即可捕获。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# grad_var 归约输入：Σ(g·x_c) 而非 Σg

## 现象

在写 AscendC kernel 之前，先用一个 CPU 脚本 `dev_sim.py` 模拟「kernel 将要做的 fp32 运算」并与 fp64 golden 对比，检查归约公式。首轮 5 个 seed 全部 `0/50 pass`，失败集中在 grad_input：

```
seed 0: 0/50 pass  FAIL=[(0, 'torch.float32', [(False, 0.0, 173.186039, 0, 0), ...]),
                          (1, 'torch.float32', [(False, 0.016811, 98863.378033, 0, 0), ...]), ...]
seed 1: 0/50 pass ... (1, 'torch.float32', [(False, 0.012855, 6007993995.84, ...)])
```

`grad_input` 的 matched_ratio 接近 0，而 max_abs 从 1e2 到 1e10，属于系统性公式错误而非数值噪声。逐行对照发现模拟里的 `gvar` 用了 `S1 = Σg`，而参考公式是 `gvar = Σ(gs·x_c)·(-0.5)·std^-3`。

## 适用场景

- 工程形态：新写 AscendC reduction 算子前的 CPU 公式预演/预验证（不依赖 device）。
- API 路径：平面级归约 `Σg`、`Σ(g·x_c)`、`Σx_c` 与标量组合。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1（预验证在 CPU；后续 device 实现一致）。
- 粒度：per (N,C) 平面的 3 个标量。
- 路线优先级：recommended_fastpath（在实现前跑一遍 CPU 模拟，成本几分钟）。
- 不适用：没有归约/没有权重乘的纯逐元素算子。

## 根因

`grad_var` 的归约被乘的是 `gs·x_c = g·w·x_c`，不是 `g`；因此它的正确输入是 `A = Σ(g·x_c)`（再乘 `w·(-0.5)·std^-3`），误用 `S1 = Σg` 会丢掉 `x_c` 的符号与量纲，使 grad_input 的 `gvar` 项整体错位。

机制：参考 `gvar = (gs * xc).sum(...) * (-0.5) * std^-3`；把 `w` 提出后是 `A * w * (-0.5) * inv3`。`S1 = Σg` 与 `A = Σ(g·x_c)` 只有在所有 `x_c=1` 时才相同，而 `x_c = x - mean` 在 randn 输入下零均值，二者完全无关。`grad_input` 的 `gvar·2·x_c/HW` 项因此整体错误，表现为 ratio≈0、max_abs 巨大。

## 解决配方

Before（CPU 模拟/公式实现）：

```python
S1 = g_.sum(dim=(2, 3), keepdim=True)          # Σg
A  = (g_ * xc).sum(dim=(2, 3), keepdim=True)   # Σ(g*xc)
...
gvar  = S1 * wr * (-0.5) * inv3                # 错：用了 Σg
gmean = S1 * wr * (-inv) + gvar * (-2.0 * SX / HW)
gin   = g_ * wr * inv + gvar * 2.0 * xc / HW + gmean / HW
```

After：

```python
S1 = g_.sum(dim=(2, 3), keepdim=True)
A  = (g_ * xc).sum(dim=(2, 3), keepdim=True)   # Σ(g*xc)
...
gvar  = A * wr * (-0.5) * inv3                 # 对：x_c 加权和
gmean = S1 * wr * (-inv) + gvar * (-2.0 * SX / HW)
gin   = g_ * wr * inv + gvar * 2.0 * xc / HW + gmean / HW
```

（后续 AscendC kernel 的 Phase1 用 `gvar = A * wv * (-0.5f) * inv3;`，与本修正一致。）

## 设计决策

- 在设备构建前用 CPU 模拟 fp32 kernel 对 fp64 golden，先把「公式/归约输入」类错误挡住；这类错误在 device 上同样表现为 ratio≈0，但定位成本高得多。
- 模拟保持与 kernel 相同的归约结构（`S1`、`A`、`SX` 三个平面标量），使公式错误在任何一项上都能立即暴露。
- 不把 fp64 golden 的 max_abs 直接当验收：模拟同时输出 ratio 与 max_abs，用「ratio≈0 且 max_abs 巨大」区分公式错误与精度噪声。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）+ CANN 8.5.1；预验证为纯 CPU（torch fp32/fp64）。
- 形态：CPU 模拟未上 device，故不受共享设备/锁影响。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修正前：5 个 seed 均 `0/50 pass`；grad_input ratio≈0、max_abs 从 1.7e2 到 6.0e9。来源平台：310b；证据等级：tool_observed（CPU 对照）。
- 修正 `gvar` 输入为 `A` 后：同一模拟 `TOTAL 57/250 pass`（seed 0 从 0/50 升到 15/50），grad_input 的 ratio 恢复到接近 1，残余失败转为 NaN/Inf 与 dtype 溢出类。来源平台：310b；证据等级：tool_observed（CPU 对照）。
- 最终 device 实现的 Phase1 使用 `A`，全量精度 82/82 通过。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：CPU 模拟的 fp32 归约顺序与 device 的 `ReduceSum` 顺序不同，不能证明逐位一致；它只用于拦截公式级错误。
- 模拟不覆盖 `Cast` 饱和/FTZ 等平台行为（这些由 device 探针单独验证，见 [CAST_RINT 饱和 errata 卡](dav_m300_cast_rint_saturating_ieee_fixup.md) 与 [subnormal/FTZ 卡](subnormal_no_ftz_div_muls_cast_310b.md)）。
- 若参考公式在未来版本改变（例如引入 eps 或不同归一化），本卡不再适用。

## 坏实践

- 直接用 device 跑全量精度来调公式：一个公式错误会表现为大量 ratio≈0，容易误判为 reduction/tiling 实现 bug，且每轮都要占用设备锁。
- 用 fp64 golden 的绝对误差去调 fp32 公式：大值域下绝对误差天然很大，会掩盖「归约输入错了」这种结构性错误。

## 误诊

- 看到 grad_input ratio≈0 先怀疑 tile 越界/相位错误；如果 CPU 模拟同样复现、且 grad_weight/grad_bias（ratio=1）正常，则更可能是 gvar/gmean 的归约输入或标量组合错误。

