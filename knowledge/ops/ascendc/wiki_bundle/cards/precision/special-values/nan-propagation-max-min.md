---
title: 三目与 std::max 的 NaN 方向相反：正值保护吞 NaN、±0 平局取首参
summary: 含 NaN 的比较恒为 false，三目选择器的假分支决定谁被传播：kernel 常写法与 std::max 的传播方向相反，特殊值用例成对反向失配。分母正值保护在 NaN 时落进假分支把整行清成有限值，epsilon 恒正时直接求倒数。C++ 三目在 ±0 平局取首参，对标 torch.maximum 的 maxNum 语义须双零 signbit 特判。
use_when:
  - 同一 fp16 用例里 golden=-4.445312 actual=nan 与 golden=nan actual=4.031250 同时出现
  - 混入 NaN 的归约行 golden 整行 NaN，kernel 输出大量有限值，报 NaN 位置不匹配
  - golden 自测 max(-0,+0) 返回 -0，signbit 校验失败
  - numpy 或 torch 的 minimum、maximum 与 C++ golden 在含 NaN 输入上比对失败，纯 inf 用例通过
platforms: [950, a3]
exec_model: []
scope: [kernel, host]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, symptom/wrong-result, mechanism/nan-propagation, technique/guard-check, api/signbit]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/amin_amax_nan_direction_std_vs_numpy.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/rmsnorm_nan_propagation_not_positive_guard.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/golden_max_negative_zero_signbit.md
---

# 三目与 std::max 的 NaN 方向相反：正值保护吞 NaN、±0 平局取首参

## 适用条件

- kernel 或 CPU golden 里实现 max/min 聚合、倒数保护、逐元素极值比较，输入含 NaN、Inf 或正负零的场景。NaN 参与比较恒为 false、±0 相等但符号位不同是 IEEE 754 语义，平台无关。
- 三处实测：三目方向镜像与 numpy 语义对齐在 Ascend950PR、CANN 9.1.0（scatter 聚合与逐元素 maximum 的 fp16/fp32/bf16 用例）；正值保护吞 NaN 在 a3 的 RMSNorm（单次实验，CANN 版本没有记录）；±0 特判在 950 的 CPU golden 加 Real 模式全量。
- golden 若用 fmax/fmin（NaN 忽略语义）或硬件向量 Max/Min 指令（通常忽略 NaN），传播方向需求相反，须按实际 golden 语义另行推导。

## 要点

**先定 golden 的 NaN 语义，再推三目方向。** 三目的假分支决定 NaN 行为：`std::max(a,b) = (a < b) ? b : a` 假分支返回 a，只传播第一参数侧的 NaN、忽略第二参数侧；kernel 常写法 `(oldVal > updateVal) ? oldVal : updateVal` 假分支返回 updateVal，传播方向恰好相反。特征信号：失败成对反向出现（`golden=-4.445312, actual=nan` 与 `golden=nan, actual=4.031250` 同用例并存），add 模式与纯 inf 用例通过，常规值用例全通过。处理是把比较方向镜像、让假分支落在旧值上：

```cpp
// 与 std::min / std::max(oldVal, updateVal) 的 NaN 语义一致
case 3: return (updateVal < oldVal) ? updateVal : oldVal;   // amin
case 4: return (updateVal > oldVal) ? updateVal : oldVal;   // amax
```

非 NaN 情形两种写法数值等价，只有特殊值用例能暴露差异。PyTorch/numpy 侧语义又与 C++ 不同：std::min、std::max 只传播第一参数侧 NaN，numpy 的 minimum、maximum 双向传播，任一侧为 NaN 结果即 NaN。对齐方法是恒等替换：amin 把 updates 的 NaN 预替换成 +inf（min(y, +inf) = y）、amax 替换成 -inf，data 侧 NaN 不动（numpy 双向传播恰好等价 C++ 的 y 侧传播），再用 `np.minimum.at`、`np.maximum.at`，配 errstate 抑制告警。inf 与正负零语义两边一致，不需要处理。

**正值保护会吞掉整行的 NaN 传播。** RMSNorm 的规约含 NaN 时，平方和、均值、开方结果都应为 NaN，整行输出传播 NaN；写成 `(denom > 0.0f) ? (1.0f / denom) : 0.0f` 时 NaN 大于 0 为 false，rstd 被改成 0，x 乘 0 乘 gamma 产生有限值，实测一行 NaN 的 golden 对 kernel 的 114287 个有限值。这个保护对除零防护也是多余的：epsilon 恒正保证全零有限输入的分母是正的 sqrt(epsilon)。算子语义要求 IEEE NaN 传播且 epsilon 恒正时，直接 `return 1.0f / denom`，不加 guard。

**±0 平局取首参，对标框架的 maxNum 语义要特判。** `-0 == +0` 为真但符号位不同：`(a >= b) ? a : b` 在平局取首参，max(-0, +0) 返回 -0；torch.maximum 与 numpy.maximum 遵循 maxNum 语义恒返回 +0。golden 修复：

```cpp
if (a == 0.0 && b == 0.0) {
    return (std::signbit(a) && std::signbit(b)) ? -0.0 : 0.0;
}
return (a >= b) ? a : b;
```

双负才返回 -0，与 maxNum 任一为 +0 则 +0 的语义精确一致；min 语义（任一为 -0 则 -0）把特判方向对称反转。自测要同时覆盖 max(+0,-0) 与 max(-0,+0) 两个方向，单向用例测不出平局取首参问题。

## 验证与边界

- 三目镜像修复后 fp16/fp32 的 amax/amin 特殊值用例 MERE=0 全通过，C++ ST 失败数从 16 降到 9（剩余属 bf16 位模式等其他根因）；PyTorch golden 侧替换后全量 795/795 通过（Ascend950PR，CANN 9.1.0）。
- RMSNorm 去 guard 后 NaN 定向探针转绿（a3，单次实验，复现计数为 1）；前提是 API 语义要求 NaN 传播且 epsilon 恒正，API 明确定义 NaN 清洗或允许非正 epsilon 时需另行处理。
- ±0 特判修复后 golden 自测 26/26、全量 72/72（含 +0/-0 比对用例的 Real 模式，浮点 MERE=0）；NPU kernel 输出 ±0 的位级行为未经单独位级比对，只经全量精度比对间接覆盖。
- torch scatter_reduce 的 amax/amin NaN 行为随版本有过变化，直接拿它当 C++ 语义算子的 golden 前先核对传播方向。
- bf16 聚合路径的 NaN 修复生效前提是位模式通路就位，否则被 bf16 NaN 丢失问题掩盖。

## 来源与关联

- 来源：amin_amax_nan_direction_std_vs_numpy.md、rmsnorm_nan_propagation_not_positive_guard.md、golden_max_negative_zero_signbit.md（`ops/ascendc/runbooks/precision/`）。第一个支持三目方向镜像、numpy 双向传播的对齐方法与 2x2 语义表检查法；第二个支持正值保护吞 NaN 与去 guard 修复；第三个支持 ±0 平局特判与自测方向清单。
- bf16 通路丢 NaN 位模式的底座问题见 [fp16 与 bf16 转换通路丢 NaN](fp16-nan-payload-conversion.md)。
- 改写公式的 inf 传播变化见 [代数等价的改写改变 inf 与 NaN 传播](inf-nan-rewritten-formulas.md)。
- golden 对齐 kernel 特殊值语义的总原则见 [golden 要复刻 kernel 语义](../verification/golden-must-replicate-kernel-semantics.md)。
