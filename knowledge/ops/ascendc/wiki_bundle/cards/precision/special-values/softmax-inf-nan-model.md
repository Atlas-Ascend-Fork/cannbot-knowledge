---
title: softmax 的特殊值契约与参考精度模型：含 inf 切片全 NaN、golden 口径
summary: max-shift softmax 的特殊值契约：切片含 NaN 或 +inf、全为 -inf 时整片输出 NaN，混合 -inf 时 -inf 位恰为精确 0；one-hot 与逐元素 NaN 传播两种直觉都不成立。参考侧 torch 对多维 fp16 不内部升 fp32，与 fp32 累加的 kernel 在 subnormal 舍入中点差 1 ULP，golden 须上转 fp32 计算再下转回原 dtype。
use_when:
  - 含 inf 或 NaN 的切片整片全 NaN 而非 one-hot 或逐元素 NaN，与手写公式预期不符
  - 全 -inf 切片输出 NaN 而不是全 0，或 -inf 位出现非零下溢值
  - fp16 用例仅一条 mare 超阈，超阈元素全部恰好差 1 ULP 且 golden 落在 subnormal 区
  - 黑盒个别 fp16 用例失败而白盒与 C++ ST 全过，怀疑参考实现与 kernel 累加口径不一致
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/nan-propagation, mechanism/accumulator-precision, mechanism/relative-error, technique/ab-compare, api/torch.nn.functional.softmax]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/softmax_special_value_slice_semantics.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/torch_multidim_fp16_softmax_no_internal_upcast.md
---

# softmax 的特殊值契约与参考精度模型：含 inf 切片全 NaN、golden 口径

## 适用条件

- softmax 及单轴归约复合算子的特殊值契约（golden 与 kernel 两侧行为预期），以及用 CPU torch 参考实现当 golden 时的累加精度口径问题。
- 契约经 torch CPU 参考实现与手写 max-shift 公式交叉验证，属 IEEE 754 语义，平台无关；torch 多维 fp16 不升精度的实测来自 torch 2.7.1+cpu（950 环境算子联调，CANN 9.2.0）。NPU kernel 对契约的符合性在该素材内未验证，kernel 失配时先按机制链排查 kernel 本体。
- 不适用：masked softmax 与带 -inf 白名单重归一化的变体；朴素 `exp(x)/Σexp(x)` 实现（含 +inf 时得 inf 除以 inf，不可套用本契约）；多轴 axes 列表 softmax 未验证。

## 要点

**特殊值契约按切片记，两种直觉都被证伪。** torch 参考实测（沿 dim 归约）：

| 输入切片 | 输出 |
| --- | --- |
| 含 NaN | 整片 NaN |
| 含 +inf（与有限值共存或多个） | 整片 NaN，非 one-hot |
| 全 -inf | 整片 NaN，非全 0 |
| 正负 inf 共存 | 整片 NaN |
| -inf 与有限值混合 | -inf 位恰为精确 0.0，有限位正常归一化 |
| 全零 | 均匀 1/n |
| fp16 全 60000（溢出量级） | 0.125，max-shift 后无溢出 |
| rank-0 标量 | 1.0；空 Tensor 保持 shape |

机制链：NaN 进入 max 或使 exp(NaN - m) 为 NaN，毒化分母；+inf 处 x - m = inf - inf = NaN，分母被毒化后整片归 NaN，one-hot 直觉不成立；全 -inf 时 x - m = -inf - (-inf) = NaN，是 0 除以 0 形态而非 0；混合 -inf 时 m 取有限最大值，-inf 位的 exp 精确为 0。逐元素传播 NaN 与 +inf 拿走全部概率两种直觉都不成立，按直觉写 golden 或 kernel 会在含特殊值的用例上整批失配。比对口径要配套：NaN 切片用 NaN 感知比对（isnan 同位）；混合 -inf 的 -inf 位要求精确 0 的逐位判定，相对误差口径会放过非零下溢值。

**golden 直调参考 API，配不变量自检。** 特殊值语义由参考实现背书，手写公式不自行处理特殊值分支：golden 直调 `torch.nn.functional.softmax`，另用 numpy 直实现做 fp32 交叉校验（allclose 1e-5 量级），交付时带值级不变量自检脚本（nonneg、bounded_above、sum_to_one，特殊值场景与 torch 逐位 equal_nan 对拍），全过才当 oracle 使用。

**参考侧的精度模型：torch 多维 fp16 不内部升 fp32。** fp16/bf16 输出且 kernel 按 fp32 累加的算子，torch 的整张量多维路径等效 fp16 域累加，与 kernel 的 fp32 累加在 fp16 subnormal 舍入中点差 1 ULP：实测 11,527,056 个元素中仅 140 个超阈、全部 n_ulp=1.00、golden 全部落在 subnormal 区（小于 2^-14），1 个 ULP 被 stat_rel_err 分母 |g|+1e-7 放大成 mare=0.046 对阈 9.77e-3 的孤例。判别三步：先看失败是否孤例（次高 mare 相差数十倍）；dump 后逐元素统计是否全部恰好 1 ULP 且落在 subnormal；同一段输入分别跑 golden 多维与 1D 切片路径，`Full vs slice match: False` 即分叉实锤。处理是修 golden 口径：包装层把输入上转 fp32 计算、输出经 torch 下转回原 dtype（与 kernel 的 fp32 到 b16 Cast 舍入同构），上转与下转必须配对，只上转输入口径仍不一致；dtype 判断先查 bfloat16 再查 float16，"bfloat16" 字符串包含 "float16" 子串，顺序颠倒会把 bf16 误转成 fp16。

## 验证与边界

- 契约与自检在 host CPU 验证：fp32 随机输入下 torch 与手写公式逐元素最大差 2.9802322e-08，不变量自检 74/74，特殊值场景与 torch 逐位一致。NPU kernel 一致性未验证，kernel 失配时按 max 归约、x-m、exp、sum、div 逐环节定位首个偏差，不改 golden。
- 上转修复后该 fp16 孤例 mere 与 mare 归零，黑盒全量 535/535；白盒与 C++ 双精度 oracle ST 181/181 佐证 kernel 本就正确，修的是 oracle 口径而非判据或容差（Ascend950PR 环境，CANN 9.2.0）。
- torch 多维不升精度的行为绑定 2.7.1+cpu 实测，其他版本或后端先跑多维与 1D 对照实验再套用。
- 上转消除的是累加精度差；fp16 subnormal 区残余 1 ULP 舍入差是 fp16 固有精度极限，算子包侧无法也无需再修。kernel 若在 native dtype 域累加，应对齐 golden 原样而不是上转，否则把 kernel 的低精度暴露出来。
- 契约绑定 torch 当前行为，参考框架升级后需重新探测；比较器 stat_rel_err 分母 |g|+1e-7 与设计口径的差异属工具侧，从算子包不可修。

## 来源与关联

- 来源：softmax_special_value_slice_semantics.md、torch_multidim_fp16_softmax_no_internal_upcast.md（`ops/ascendc/runbooks/precision/`）。前者支持特殊值切片契约表、golden 三原则与比对口径配套；后者支持 torch 多维不升精度的判别三步与上转下转修复。
- golden 自身数值来源与误差预算见 [golden 精度与误差预算](../verification/golden-error-budget.md)。
- 相对误差分母对小参考值的放大见 [比较器阈值与相对误差口径](../verification/comparator-relative-error-caliber.md)。
- inf 减 inf 产生 NaN 的机制见 [代数等价的改写改变 inf 与 NaN 传播](inf-nan-rewritten-formulas.md)。
