---
title: 代数等价的改写改变 inf 与 NaN 传播：EMA 展开、Newton 开方、拆分补偿
summary: 数学等价不等于 IEEE 754 等价：EMA 写成 stat+m*(batch-stat) 在 stat=inf 时得 NaN，(1-m)*stat+m*batch 保持 inf；手写 Newton 开方内部 inf/inf 出 NaN；Dekker split 的 t-(t-a) 把 inf 污染成 NaN 而原始乘加正确传播。判别看失败 reason 是否为 NaN/Inf mismatch、误差指标是否全零但 NaN 位置不匹配。
use_when:
  - 含 ±inf 输入的用例报 reason 为 NaN/Inf mismatch，有限输入用例全通过
  - 评测报 MERE=0.000000、MARE=0.000000 却失败，原因是 NaN 位置不匹配
  - 刚引入数学等价改写、Two-Product/Kahan 类补偿，或 kernel 里有手写 Newton 迭代
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, symptom/wrong-result, mechanism/nan-propagation, mechanism/overflow, technique/guard-check, api/Muls, api/Sub, api/Add, api/Axpy]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ema_stat_m_batch_stat_inf_nan.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/newton_sqrt_inf_nan_early_exit.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/two_product_split_inf_nan_pollution.md
---

# 代数等价的改写改变 inf 与 NaN 传播：EMA 展开、Newton 开方、拆分补偿

## 适用条件

- kernel 里做过数学等价改写或误差补偿（EMA 展开、手写 Newton 迭代、Two-Product/Dekker split/Kahan 类误差补偿），输入或中间量可能为 ±inf 的场景。机制在 IEEE 浮点语义层面成立，与具体算子无关。
- 三处实测都在 950：EMA 步与手写 Newton 开方在 Ascend950PR、CANN 9.0.0-beta.2 上板验证，Two-Product 在 arch35、CANN 9.2.0 验证。a2/a3 按 IEEE 语义推断可迁移，未实测。
- 输入保证有限的路径不适用；输出语义本应为 NaN 的场景（如 0 除以 0）不适用 inf 早退返 0。

## 要点

**改写先对齐 golden 的运算顺序。** EMA 加权和 `a*stat + b*batch`（a+b=1）写成 `stat + m*(batch - stat)` 在有限域正确；stat 为 ±inf、batch 有限时 batch-stat 得 ∓inf、m 乘后仍 ∓inf、stat 加 ∓inf 得 NaN，污染 runningMean/runningVariance；golden 的 `(1-m)*stat + m*batch` 在同输入下保持 inf。判别：失败 reason 恒为 NaN/Inf mismatch，只出现在统计量含 ±inf 的用例，y 与 batchMean 等其他输出可能照常通过，定位到 EMA 输出步而非整算子。处理：

```cpp
// stat + m*(batch-stat) 改成与 golden 顺序一致的形式，指令数不变
Muls(statReg, statReg, 1 - m, count);
Muls(batchReg, batchReg, m, count);
Add(outReg, statReg, batchReg, count);
```

**手写迭代算法要防内部的 inf 除 inf。** 手写 Newton 开方在 x 为 +inf 时 guess 取 x 仍为 inf，首迭代 `q = x/guess = inf/inf = NaN` 并逐迭代传播到输出；有限大值反而正常（3.4e38 除以 3.4e38 得 1.0，Newton 正常收敛），只有真 inf 触发。判别：黑盒 inf 哨兵用例报 `got=NaN, expected=finite`，同一批常规值用例全通过。处理：在标量入口的 NaN 与 ±0 检查之后加 inf 早退，判据用 IEEE 754 自比较惯用法：

```cpp
if (x != x) return x;            // NaN
if (x == T(0.0f)) return x;      // ±0
T z = x * T(0.0f);
if (z != z) return T(0.0f);      // ±inf：inf*0 得 NaN，NaN != NaN 为真
```

设备侧不要用 `std::numeric_limits` 判 inf，实测直接编译失败；x*0 判据只依赖乘法与比较语义。前提是 NaN 与 ±0 已被前两行先行返回，不会误触有限值。

**补偿算法默认有限输入，inf 值域路径保持原始乘加。** Dekker split 的 `hi = t - (t - a)`（向量写法 `Muls(tmp, x, 4097)`、`Sub(y, tmp, x)`、`Sub(xHi, tmp, y)`）在 a 为 ±inf 时 inf 减 inf 得 NaN，经 xHi、xLo 扩散污染整条输出；原始 `Axpy`（acc 加 x*w）对 inf 全程正确传播，inf 乘非零 w 仍为 inf、inf 加 inf 仍为 inf。指纹：MERE 与 MARE 全零但报 NaN 位置不匹配，且同一用例在引入补偿前通过。判别后回退补偿改动，或让 inf 值域用例走原始乘加路径；教科书误差补偿算法（Two-Product、Double-Double、Kahan）默认有限输入，套到可能含 inf 的路径前先盘点值域契约。

## 验证与边界

- EMA 改写后含 inf 用例由 FAIL 转 PASS；Sub、Muls、Add 的旧序列与新序列指令数一致，无新增开销（Ascend950PR，CANN 9.0.0-beta.2）。
- Newton 入口早退修复后 4 条 inf 用例通过，437 条全量集三次复跑输出逐字节一致。边界：ScalarSqrt 本身对 inf 仍返回 NaN，修复只绕开在入口，其他算子复用该开方函数且输入可能为 inf 时需补 sqrt(inf)=inf 语义；返回 T(0.0f) 未区分 +0 与 -0，下游对零的符号位敏感时再核。
- 判据依赖 IEEE 语义，若编译选项把 x*0 折叠成 0 或把 z!=z 折叠成 false 则失效；AscendC 设备编译实测未做该折叠，其他编译选项未验证。
- Two-Product 回退为 Axpy 后 inf 用例恢复、bench 19/20（arch35，CANN 9.2.0）；向量级有限值判定加混合路径（有限值走补偿、非有限值走 Axpy）未实现也未评估开销，重试补偿路线前是必要前置。
- 只覆盖输入本身为 ±inf 的路径；中间计算溢出产生的 inf 仍会传播成 NaN，按算子语义单独处理。fp16 极小统计量（非 inf）下的 ulp 精度边界属另一根因。

## 来源与关联

- 来源：ema_stat_m_batch_stat_inf_nan.md、newton_sqrt_inf_nan_early_exit.md、two_product_split_inf_nan_pollution.md（`ops/ascendc/runbooks/precision/`）。第一个支持 EMA 两种形式在 inf 域的分歧与改写实测；第二个支持 inf/inf 传播链、x*0 自比较判据与设备侧编译约束；第三个支持 split 污染机制、NaN 位置不匹配指纹与回退验证。
- exp 侧的 inf 产生与 subnormal 清零见 [3510 上 Exp 的 subnormal 清零与溢出](exp-overflow-ftz-clamp.md)。
- softmax 对 inf 的输出契约见 [softmax 的 inf 输出契约与精度模型](softmax-inf-nan-model.md)。
- 比较与保护写法里 NaN 的方向见 [三目比较与保护的 NaN 方向](nan-propagation-max-min.md)。
