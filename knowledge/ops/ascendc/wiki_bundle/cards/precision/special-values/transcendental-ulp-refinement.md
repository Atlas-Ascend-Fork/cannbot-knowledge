---
title: "硬件向量超越函数 ULP 近似误差与近零 MARE 敏感的精化方案"
summary: "Ascend 950 上部分向量 Exp/Sqrt/Rsqrt/Div 存在 2–4 FP32 ULP 近似偏差且 FMA 舍入与分步乘加有异，在近零元素易触发严格 MARE 超差；先探针隔离确认源头后再用区间归约多项式或 Newton-Raphson 精化。"
use_when:
  - "常规元素绝对误差仅 1–2 ULP，但个别近零参考值触发严格 MARE 或最大相对误差超限"
  - "含 exp、sqrt、rsqrt、div 或多步状态衰减的算子在 DAV_3510 上出现低位误差逐拍放大"
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/precision, symptom/precision-mismatch, mechanism/rounding-mode, mechanism/relative-error, technique/probe]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/hardware-transcendental-ulp.md"
---

# 硬件向量超越函数 ULP 近似误差与近零 MARE 敏感的精化方案

## 适用条件

# 模式卡：硬件向量超越函数 ULP 误差与近零 MARE 敏感

### 适用指纹

- **典型现象**：常规量级元素误差很小（如 `MERE < 1e-4`、`max_abs_err` 在 FP16/BF16 的 1–2 ULP 级别），但个别近零元素触发严格 `MARE` / 最大相对误差超差；或递推/归一化链路上误差随步数缓慢累积后触发 FP16/BF16 舍入边界翻转。
- **高频算子形态**：含 `exp` / `sqrt` / `rsqrt` / `div` / `log` 等超越函数的向量核、带状态衰减的多步递推核、以及含归一化（如 L2 Norm / Softmax / Online Scaling）的融合核。

## 要点

### 根因机理（Ascend 950 / `dav-3510` 硬件行为）

1. **硬件向量超越函数近似误差**：部分硬件向量超越指令（如向量 `Exp`、`Sqrt`、`Div`、`Rsqrt`）在 FP32 下存在约 2–4 ULP 的硬件近似偏差，而非 IEEE-754 0.5-ULP 正确舍入。
2. **FMA 融合与分步乘加的舍入差异**：硬件融合乘加（`FMA` / `Madd`）只在乘加末尾做一次舍入，而 CPU 参考实现（如未融合乘加的标量/PyTorch 路径）在乘法和加法之间各做一次舍入；在接近半位边界的值上可造成 1 FP32 ULP 差异，经乘积累加或转换为 FP16/BF16 后放大为 1 FP16 ULP 翻转。
3. **近零处的相对误差放大**：当参考输出接近 0（例如 `1e-4`–`1e-3` 量级）时，哪怕 1 个 FP16 ULP 翻转也会产生显著的逐元素相对误差（MARE）。
4. **归约与缩放顺序不一致**：不同顺序的浮点加法/乘法（例如先乘后归约 vs 先归约后乘、树形归约 vs 线性累加）会在状态更新中引入低位漂移。

### 标准修复方案（均在 FP32 Reg/Vector 中完成）

1. **高精度区间归约多项式 `exp(x)`**：
   - 将输入做基-2 区间归约：$x = k \ln 2 + r$（其中 $k = \text{round}(x / \ln 2)$，使用高位+低位双常数 $\ln 2_{\text{hi}} + \ln 2_{\text{lo}}$ 计算余数 $r$ 以消除大指数相消误差）。
   - 用低阶霍纳多项式或双表误差补偿计算 $2^{r/\ln 2}$，再通过 IEEE-754 指数位整数偏移合成 $2^k$（或分段缩放防止次正规/溢出），可将误差收敛至 $\le 0.5\text{–}1$ FP32 ULP。
2. **Newton-Raphson 二次精化 `sqrt` / `rsqrt` / `div`**：
   - 以硬件近似指令作为初值 $y_0$，执行 1–2 次 FP32 Newton-Raphson 迭代：
     - 倒数 $1/a$：$y_{n+1} = y_n \cdot (2 - a \cdot y_n)$（或残差形式 $y_{n+1} = y_n + y_n \cdot (1 - a \cdot y_n)$）。
     - 平方根倒数 $1/\sqrt{a}$：$y_{n+1} = y_n \cdot (1.5 - 0.5 \cdot a \cdot y_n^2)$，平方根 $\sqrt{a} = a \cdot y$（注意处理 $a = 0$ 与下溢保护）。
3. **对齐舍入与运算顺序**：
   - 若探针证实 FMA 融合与参考路径存在 1-ULP 边界分歧，改用显式分步 `Mul` + `Add`（关闭非预期 FMA 融合）并严格匹配参考实现的缩放与归约顺序。
4. **回归验证**：
   - 先用 `asc-harness wf exec <slot> --npu` 复测最小 shape 确认中间值 ULP 误差收敛；再用 `asc-harness wf bench <slot> --fast --no-fail-fast` 与全量 `wf bench <slot> --promote` 验收。

## 验证与边界

### 验证方法（先探针实测，禁止盲改）

1. 使用 `python3 -c "..."` 在**最小失败 shape**（如 `B=1, H=1, T=1..4`）上运行候选核，并与 CPU Golden 逐 stage 对比 FP32 中间值：
   - 先隔离输入预处理与超越函数输出（对比 `exp(x)`、`sqrt(x)`、`1/sqrt(x)` 与 CPU `torch.exp` / `torch.sqrt` 的 FP32 ULP 差值）。
   - 再隔离递推/状态更新步（对比单步 `t=0, 1, 2` 的状态与输出误差，定位首个出现 >1 ULP 偏差的运算）。
2. 若单个超越函数实测与 CPU 存在 >= 2 FP32 ULP 偏差、且该偏差正是导致最终 FP16/BF16 翻转的源头，则命中本模式卡。

## 来源与关联

- 原始参考：[`hardware-transcendental-ulp.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/debug/asc-harness-debug-diagnose-precision/patterns/hardware-transcendental-ulp.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](ftz-subnormal-mismatch.md)。
