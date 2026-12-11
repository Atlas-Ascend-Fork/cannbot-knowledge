---
type: "Runbook"
title: "逆变换操作数必须拆 y_lo — fp16 精度裕量不足"
description: 310P fp32 matmul 是 fp16 操作数+fp32 累加；即使输入是 fp16/bf16，逆变换的 fp32 复谱也必须拆 hi/lo，否则 ~5e-4 误差吃掉 fp16 精度门。
tags: [task.design, task.implementation, topic.precision, topic.compute.composite]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 逆变换操作数必须拆 y_lo — fp16 精度裕量不足

## 现象

GlobalFilter 的 DFT 实矩阵实现（[precision/irfft2_inverse_full_spectrum_matrix](irfft2_inverse_full_spectrum_matrix.md) / [performance/joint_dft_matrix_batch_fold](../performance/joint_dft_matrix_batch_fold.md)）在权重 key 修正后，fp16/bf16 精度已经"能过"，但裕量很薄：

```
case1 fp16  h=11 w=7:  maxdiff 6.1035e-05  (refmax 0.1460，相对 ~4e-4)
case2 bf16  h=7  w=11: maxdiff 1.9531e-03  (refmax 0.3340，相对 ~6e-3)
case4 fp16  h=7  w=17: maxdiff 1.2207e-04  (refmax 0.1992)
case5 bf16  h=19 w=7:  maxdiff 9.7656e-04  (refmax 0.2559)
```

对比 fp32 例的 `1e-7`，fp16 例的相对误差 ~4e-4 已经接近 fp16 门（9.8e-4）的一半、bf16 例接近 bf16 门（7.8e-3）的量级。原因不是一个"错误"，而是精度链里少拆了一项：逆变换的操作数 `ycat`（复数谱乘完滤波器后的 fp32 张量）在 fp16/bf16 例里被直接舍入到 fp16，丢掉了低位的 `y_lo`。

## 适用场景

- 工程形态：B 类小算子拼接中用"fp16 操作数 + fp32 输出"的 matmul 链实现 fp32 级精度（hi/lo 拆分）。
- API 路径：`torch.matmul(m_hi, x_hi, out=fp32)` + `torch.matmul(m_hi, x_lo, out=tmp)` + `torch.matmul(m_lo, x_hi, out=tmp)` 的 hi/lo 组合；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（所有在 310P 上用 fp16 操作数逼近 fp32 精度的矩阵乘链）。
- 路线优先级：`recommended_fastpath`——逆变换操作数无条件拆 `y_lo`（+1 次小 matmul + 1 次 add）。
- 明确不适用/未验证场景：若中间量的动态范围远超 fp16（|x| > 65504 或大量次正规），hi/lo 两项也不够，需要 fp32 载体或更多项；本次迁移会话的频谱幅值（~0.77 max）在 fp16 范围内。

## 根因

**310P 的 fp32 matmul 内部 = fp16 操作数 + fp32 累加**（见 [precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact](310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）。要用它达到 fp32 门（相对 2^-13），必须把矩阵与操作数各拆成 hi/lo：

```
(M_hi + M_lo) @ (x_hi + x_lo)
  ≈ M_hi@x_hi + M_hi@x_lo + M_lo@x_hi
```

- 对 **fp16/bf16 输入**：激活 `x` 本身是 fp16 可精确表示的（bf16 的 8 位尾数在 fp16 内），`x_lo = 0` 成立，可以省掉 `M_hi@x_lo`；
- 但**逆变换的操作数不是输入**：`ycat` 是 fp32 的复数谱（由 fp32 权重与 fp32 频谱逐元素算出），它的低位有实际信息。若只取 `y_hi = ycat.half()`，就丢掉 ~2^-11 的相对精度（≈5e-4），正好是 fp16 门（9.8e-4）的一半量级、bf16 门（7.8e-3）的一部分。
- 补上 `y_lo = (ycat - y_hi.float()).half()` 后，误差降到矩阵拆分残差量级（~1e-5）。

## 解决配方

### before：只对 fp32 输入拆 y_lo（fp16/bf16 直接舍入）

```python
        # ---- direct irfft2 ----
        ycat = torch.cat([Yr.reshape(h * r_w, B * C), Yi.reshape(h * r_w, B * C)], dim=0)
        y_hi = ycat.half()
        y_lo = (ycat - y_hi.float()).half() if strict else None
        y = self._mm_hl(m["T_hi"], m["T_lo"], y_hi, y_lo)
```

其中 `strict = dtype == torch.float32`。

### after：逆变换操作数无条件拆 y_lo（最终版，verbatim）

```python
        # ---- direct irfft2: Re(T @ [Yr; Yi]) with T_im = -sin(th1) + mask*sin(th2) ----
        ycat = torch.cat([Yr.reshape(h * r_w, B * C), Yi.reshape(h * r_w, B * C)], dim=0)
        y_hi = ycat.half()
        # always split the inverse operand: dropping y_lo costs ~5e-4 relative,
        # which eats most of the fp16 gate (9.8e-4) and part of bf16's.
        y_lo = (ycat - y_hi.float()).half()
        y = self._mm_hl(m["T_hi"], m["T_lo"], y_hi, y_lo)
```

（`x_lo` 仍只在 fp32 输入时计算：fp16/bf16 输入经 `.float()` 后 `x_hi` 是精确的，`x_lo` 恒为 0。）

```python
        x2 = x32.permute(1, 2, 0, 3).reshape(h * w, B * C)
        x_hi = x2.half()
        x_lo = None
        if strict:
            x_lo = (x2 - x_hi.float()).half()
        X = self._mm_hl(m["R_hi"], m["R_lo"], x_hi, x_lo)
```

### 验证

同一批 case 的 maxabs：

| case | dtype | before | after |
|---|---|---|---|
| 1 | fp16 | 6.1035e-05 | 1.5259e-05 |
| 2 | bf16 | 1.9531e-03 | 1.5259e-05 |
| 3 | fp32 | 1.4901e-07 | 1.3039e-07 |
| 4 | fp16 | 1.2207e-04 | 6.1035e-05 |
| 5 | bf16 | 9.7656e-04 | 2.4414e-04 |

## 设计决策

- **为什么 `x_lo` 可以不拆而 `y_lo` 必须拆**：`x` 来自输入（bf16/fp16 可精确表示）；`ycat` 是 fp32 中间量，低位有信息。区别在"操作数是否 fp16-exact"，不在 dtype 标签。
- **为什么代价可接受**：`y_lo` 只多 1 次 `T_hi@y_lo`（小矩阵，`h·w × h·r_w` 量级）与 1 次 fp32 add，对 GF 这种启动/拷贝主导的算子可忽略；精度裕量从"贴门"变成"一个数量级"。
- **为什么不做三项全开（x_lo 也总是算）**：对 fp16/bf16 输入 `x_lo` 恒为 0，多两次小 matmul 无收益；代码里用 `strict` 区分是安全的，因为判断依据是"输入是否 fp16-exact"。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `49_GlobalFilter/model_new_ascendc.py`（`_mm_hl`/forward 的 hi/lo 拆分）
  - `49_GlobalFilter/precision/run_precision.py`（CPU literal）
  - `49_GlobalFilter/probes/…`（本次迁移会话的 matmul 语义探针在 Halo 目录：`50_HaloAttention/probes/matmul_semantics_probe.py` Q1）

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11，device 3）的 GlobalFilter 精度调试（6 个代表 case 的 CPU literal 对拍）与全量精度运行。

- before：fp16 `6.1035e-05/1.2207e-04`、bf16 `1.9531e-03/9.7656e-04`（相对 ~4e-4/~6e-3，贴门）（来源平台：310p；证据等级：tool_observed）。
- after：fp16 `1.5259e-05/6.1035e-05`、bf16 `1.5259e-05/2.4414e-04`、fp32 `~1.3e-07`（来源平台：310p；证据等级：tool_observed）。
- 全量：50/50 PASS（来源平台：310p；证据等级：tool_observed）。
- 同轮性能：kernel 口径 geomean 11.032×（10 例固定子集；参照路线=可执行忠实分离式 DFT 拼接；来源平台：310p；证据等级：tool_observed），说明多出的 1 次小 matmul 未破坏性能。

## 失效边界

- hi/lo 两项的残差量级取决于矩阵与操作数的位宽/动态范围；若频谱动态范围更大（例如输入幅值跨多个数量级），可能需要更多拆分项或 fp32 载体。本次迁移会话的 `ycat absmax≈0.77`，两项足够。
- 只在 GF 的联合矩阵链上实测；其他"fp16 操作数逼近 fp32"的链路**未验证，推断可迁移**。
- `platforms` 仅 `[310p]`；其他平台若 fp32 matmul 的输入精度策略不同（如原生 fp32 累加器），本结论不适用。
- 未决项（优先）：**给出"何时需要 y_lo / 何时需要更多项"的定量判据**（按操作数动态范围与目标门限），避免靠试。

## 坏实践

- 用 `strict = dtype == torch.float32` 一刀切：只看输入 dtype，忽略中间操作数是否 fp16-exact。
- 精度"能过"就不看裕量：before 的 fp16 相对误差已到门限一半，换形状/换平台就可能翻车。
- 为了省一次小 matmul 而保留贴门实现——本算子的性能瓶颈在启动/拷贝，不在这次小矩阵乘。

## 误诊

- 误诊假设："fp16/bf16 输入本来精度就低，不需要 hi/lo 拆分"——输入确实 fp16-exact，但逆变换操作数是 fp32 中间量；差异来自中间量而非输入（证据等级：tool_observed）。
- 误诊假设："fp32 例 1e-7 说明整条链精度足够"——fp32 例走的是完整三项拆分，不能代表 fp16/bf16 的两项路径（证据等级：tool_observed）。
