---
title: 自写位真模拟器先证保真再断案：模拟器自身的 bug 会伪装成 kernel 精度缺陷
summary: 自写脚本在 CPU 上位真复刻 kernel 计算流水做精度诊断时，先用已知正确的 case 做跨 case 保真校验，确认它能位真复现设备输出；保真不过则模拟器结论一律作废。模拟器结论与设备实测冲突时，默认信设备实测。
use_when:
  - 自写位真模拟器报出 kernel 算法缺陷，例如某中间量累加发散 10 到 1000 倍
  - 打算按模拟器的中间量结论去改 kernel 算法
  - 模拟器结论与设备实测互相矛盾，不知道该信哪个
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/accumulator-precision, technique/bit-exact-compare, technique/guard-check]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/kernel_sim_fidelity_check_001.md
---

# 自写位真模拟器先证保真再断案：模拟器自身的 bug 会伪装成 kernel 精度缺陷

## 适用条件

- 用自写脚本在 CPU 上位真复刻 kernel 的计算流水（逐段模拟搬运、累加与舍入），以它的中间量或发散结论定位精度缺陷时使用。
- 实测背景是 Ascend950DT 加 CANN 9.2.0 的一次反向算子精度调查：模拟器自身的累加索引 bug 被误判为 kernel 缺陷，随后由设备实测证伪。规则本身与具体算子无关，按机制迁移。
- 不覆盖官方仿真器与 Mock 模式的使用口径，也不覆盖把模拟器当交付工具的场景；模拟器只是诊断期的代理模型。

## 要点

**模拟器既是诊断工具也是新代码，先证它对再用它断案。** 自写位真模拟器是临时新写的程序，它自身的缺陷会伪装成 kernel 的精度缺陷。实测反例：模拟器报告某中间量累加发散 10 到 1000 倍，结论指向 kernel 算法缺陷；复审发现是模拟器自己的累加索引写错，修复后发散消失，原结论作废；同期设备实测（fp64 真值比对）证明 kernel 无缺陷。若按该假结论重写 kernel，整轮工作都在修一个不存在的缺陷。

**下结论前先做跨 case 保真校验。** 精度调查的既有顺序是跨 run 确定性、位真模拟、语义分歧三步，位真模拟这一步增加前置：取已知正确的 case（至少 PASS 与 FAIL 两侧各若干条）喂给模拟器，要求它位真复现设备输出。保真不过，模拟器的全部结论一律作废，先修模拟器，再回到调查。保真校验就是对模拟器这个被测对象的证伪门，与"dump 跨 run 比较前先证确定性"是同一条纪律的两个面：任何代理证据在用来断案前，都要先证明代理本身可信。

**模拟器与设备冲突时信设备。** 模拟器是近似模型，设备是本体。两者结论冲突时默认信设备实测，回头逐项核对模拟器的假设：舍入口径、累加顺序、索引布局、tile 边界与真实 kernel 是否一致。模拟器的价值在快速迭代中间量，不在替代设备下结论。

**假结论落到 kernel 改动前，先上设备验证。** 模拟器指向的缺陷在驱动任何 kernel 改动之前，先在设备上做小规模复现或对照，确认设备上真的存在该现象；设备复现不出，优先怀疑模拟器。

## 验证与边界

- 保真校验的必要性来自一次实际误判（Ascend950DT、CANN 9.2.0）：模拟器累加索引 bug 伪装成"中间量发散 10 到 1000 倍、kernel 算法缺陷"，修复模拟器后发散消失，设备 fp64 真值比对证明 kernel 无缺陷。规则来自对这次误判的复盘，未做跨算子统计。
- 保真校验需要已知正确的 case 覆盖 PASS 与 FAIL 两侧；FAIL 侧的"已知正确"指设备输出与真值位真一致，设备本身也没对齐的 case 不能当保真基准。
- 模拟器修复后，此前基于它的全部中间结论都要重新验证，不能只复核修复点；换 CANN 版本或换算子后保真校验要重做，模拟器对舍入与累加顺序的近似可能随版本变化。
- 保真校验增加一轮对照成本；跳过它的一次误判代价是整轮 kernel 重写，两相权衡后前置校验是下限成本。

## 来源与关联

- 来源：kernel_sim_fidelity_check_001.md（`ops/ascendc/runbooks/precision/`），支持跨 case 保真校验规则、设备实测优先原则与模拟器误判实例。
- 代理证据的证据边界（Mock 模式与 CPU 仿真等于 golden 的盲区）见[Mock 模式与 CPU 仿真的证据边界](../../precision/verification/mock-registry-comparison-gaps.md)。
- 跨 run 确定性的度量方法见[确定性与位等价的度量](../../precision/verification/determinism-bitwise-equivalence.md)。
- 设备侧的分层定位流程见[上板精度失败的二分流程](device-precision-failure-bisection.md)。
