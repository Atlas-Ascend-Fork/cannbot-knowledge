---
title: 自建 MERE/MARE 比较器的口径：阈值按输出 dtype 取，近零改绝对误差
summary: fp16/bf16 用例整批假失败多半是比对口径问题：阈值必须按算子输出 dtype 取，golden 上提 fp32 会静默收严 8 倍，绝对 max_diff 不能对比相对阈值。近零 golden 必须改走绝对误差判定，MERE 过而 MARE 爆炸的三联征指向度量病态；PASS 行 MARE 超阈是逐元素兜底在起作用。真超标按官方标准对照绝对差，放宽 epsilon 属掩盖。
use_when:
  - fp16 用例的 FAIL 行出现 threshold=1.22e-04 这类 fp32 档阈值，而最大差异只有 1 个 fp16 ulp
  - MERE 全部 PASS 而 MARE 达 8 到 32，打印的最大绝对差位置的相对误差却只有 1e-3 量级
  - 自验脚本拿绝对 max_diff 对比 2^-10 判 FAIL，看起来超阈数倍
  - ST 日志里 PASS 行的 MARE 超过 10 倍阈值，怀疑判定逻辑写错
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/relative-error, mechanism/cancellation, technique/probe]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/compare_threshold_bound_to_output_dtype.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/comparator_max_denominator_formula_regression.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/mere_pass_mare_explode_near_zero_golden.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/near_zero_bucket_epsilon_decoupled_from_threshold.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/official_small_value_branch_two_implementations.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/absolute_diff_misused_as_relative_threshold.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/allclose_vacuous_small_output_mere_loadbearing.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp32_double_real_exceed_banned_epsilon_loosen.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_hybrid_judgment_mere_mare_elementwise_fallback.md
---

# 自建 MERE/MARE 比较器的口径：阈值按输出 dtype 取，近零改绝对误差

## 适用条件

- 自建 MERE/MARE 浮点精度比较器（C++ ST 或 PyTorch 接入测试）的口径设计与误判排查。整型输出走精确比对，不适用。
- 全部数字实测于 Ascend 950PR（CANN 9.1.0 为主，个别为 9.2.0）。阈值与 dtype 的绑定语义来自 CANN 生态算子精度标准，与平台无关，其他平台按机制推断迁移。
- 不覆盖 MERE 本身也超阈的真实精度问题（先按精度缺陷排查）、要求逐位对齐的场景，以及算子契约就是输出 fp32 的情况（此时 golden 应保持 fp32）。

## 要点

**先核对阈值档位，再怀疑算子。** 浮点阈值的语义是允许算子输出相对参考的偏差上限，按算子输出 dtype 取：fp32 2^-13=1.22e-04、fp16 2^-10=9.77e-04、bf16 2^-7=7.81e-03。比较器按 golden 张量的 dtype 取阈时，golden 一旦上提 fp32（为规避近零 MARE，或 `_round_to_dtype` 返回 `values.to(dtype).float()` 使输出停在 float32），fp16 用例的阈值静默漂到 2^-13、收严 8 倍，固有舍入偏差必然超阈。判别信号有三：FAIL 行打印的阈值是 1.22e-04 这类 fp32 档；日志里 golden 输出 dtype=torch.float32 而用例是低精度；最大差异恰好一个 fp16 ulp。修复两条路，语义等价：golden 按契约返回目标 dtype（`values.to(dtype)`，让 golden 内部的低精度检测、fp32 累加、输出转回都对齐输出 dtype）；或比较器加显式 threshold_dtype 参数，调用点传算子输出 dtype。

**绝对偏差读数不能对比相对阈值。** 2^-10 是相对误差的 Threshold。输出元素绝对值在 1 量级时，fp16 表示本身的绝对舍入约 2^-11，绝对 max_diff 到几个 2^-10 完全正常：depthwise conv 实测 max diff=0.0039 判 FAIL，按标准重算 MERE=0.000176，10 个种子全过。核心判据：

```python
rel = np.abs(npu - golden) / (np.abs(golden) + 1e-7)
mere, mare = rel.mean(), rel.max()
passed = mere < 2**-10 and mare < 10 * 2**-10      # fp16；其他 dtype 换各自 Threshold
small = np.abs(golden) < 2**-11                     # 小值域元素另判，见下
```

绝对 max_diff 保留在输出里作参考，不作判定。allclose 型判据另有漏洞：输出幅值远小于 atol 时不可能 fail，全零输出也 PASS。精度判定要让 MERE 承重，且先用已知坏数据（输出乘 1.05、置全零）确认比较器确实会 FAIL，再报通过。

**相对误差分母用 max 口径，并防回退。** 分母取 `max(abs(golden), atol)` 代替 `abs(golden)+1e-7`，atol 按 dtype 分档（一处实测落地：fp32=1e-3、fp16/bf16=1e-2）。失败时打印最差元素的 golden/actual/diff/denom，一眼分辨真错与分母病。分母修复曾在比较器重写时被回退成旧公式且注释标成与文档一致，联调即复现假失败：MARE=1.80e+00 而 MERE=5.15e-06，3276800 个元素里仅 13 个不匹配，worst diff=2.967e-07 落在旧分母 1.647e-07 上。重写比较器后必须重跑曾依赖旧公式通过的边界用例，注释固定规范公式原文，并配防回退用例（固定含近零 golden 的数据，断言 MARE 计算值）。

**近零元素改走绝对误差判定。** 官方精度标准把判定分三段：特殊值（NaN 与 NaN 相等、同号 Inf 相等）、小值域（golden 幅值小于 SmallValueThreshold 时改绝对误差判定，不进 MERE/MARE）、正常值（相对误差）。SmallValueThreshold：FP16 2^-11、FP32 2^-14、BF16 2^-8。只实现正常值一段时，Mish 大负 x 处 golden 为 1e-7 量级而 NPU 输出 0，相对误差约 1 误报。两种落地按输出形态选：

| 实现 | 小值域判法 | 适用 |
| --- | --- | --- |
| FTZ 容忍型 | `absErrLimit = max(errorLimit, abs(golden))`，输出 0 与 golden 同量级以下一律通过 | 输出天然被 FTZ 舍到 0 的算子 |
| 固定绝对阈型 | 小值元素不参与 MERE/MARE，按 `abs(a-g) < 2^-16` 判定并计数 | 检出力优先，能拦截输出幅度异常 |

**MERE 过而 MARE 爆炸的三联征。** MERE 全 PASS 且离阈值不远、MARE 全 FAIL 且大 2 到 3 个数量级（8 到 32 对阈值 9.77e-3）、最大绝对差位置相对误差正常（约 1e-3），三者同现说明 MARE 大值来自近零 golden 位置，是度量病态叠加 golden 精度模型差异，不代表算子算错。先跑统计探针：golden 零值与近零计数、abs min；再用 fp32 输入重算 golden 与低精度输入 golden 对比（实测两者在 59686/221184 个位置不同、max diff 0.125，torch 的 fp16 输入路径与 fp32 计算路径并非同一实现）。处置首选 golden 与算子同精度模型生成、在 float32 空间比对、按输出 dtype 取阈（实测 L0 用例由全失败转 5/5 通过）。把分母 eps 提到 finfo(fp16).tiny 只能压到 1e2 量级，压不进阈值。

**近零兜底的 epsilon 必须与阈值挂钩。** 灾难性消除（x1 约等于负的 x2/x3 乘 scalar）使 golden 落在 1e-6 到 1e-3，而 fp32 逐元素运算的绝对误差约 1e-7；独立魔法数 `epsilon = 1e-6` 之下，1e-6 到 10×threshold 的消除产物仍走相对误差，golden 为 1e-6 时相对误差约 0.1，MARE 超阈 56 倍。改成 `epsilon = 10.0 * threshold`、`atol = threshold` 后 19/19 通过；良态元素判据一字未动，修复前后 MERE 等值复现，与 numpy allclose 的混合判据同型。

**PASS 行 MARE 超阈是混合判定在起作用。** 判定公式为 `MERE 达标 AND（MARE 达标 OR 全部元素通过逐元素兜底）`，逐元素兜底即 `abs(a-g) <= atol OR rel_err <= rtol`（atol=Threshold、rtol=10×Threshold），MARE 只对 golden 幅值大于 atol 的元素取最大。实测 fp16 有 PASS 行 MARE=2.88e-02（上限 9.77e-03），fp32 一批 125 条靠兜底通过。日志里 `(thresh=` 后打印的是 MERE 阈值，MARE 上限是其 10 倍。把判定改回纯双阈值会误杀这批合法用例：长 K 累加场景单点相对误差天然偏大。

**真超标不能放宽 epsilon。** fp32 kernel 与 double golden 的机器精度级差（绝对差约 1.19e-7）在近零输出上 MARE 必然超阈。按官方小值域标准对照：FLOAT32 的 Error Threshold 2^-30 约 9.3e-10，绝对差远大于它即为真实超标，不是指标病。此时把 epsilon 从 1e-7 放宽到 1e-4 恰使最差用例压线通过、kernel 输出逐位不变，属掩盖性捷径。掩盖的判定三态：放宽恰好压线、kernel 侧手段未穷尽、按官方标准绝对差真实超标。正解是 kernel 侧 Kahan 补偿求和或成对求和、按小值子集单独计 ErrorCount，或在验收报告如实声明精度边界。AI Core 禁 double（CCE 拒绝并报 double precision operation is not allowed in aicore function）；零填充后单次 ReduceSum 实测更差（三条用例 MARE 同时恶化），不要用。

## 验证与边界

- 全部数字来自 Ascend950PR 实测（CANN 9.1.0 为主，depthwise conv 自验为 9.2.0）。比较语义与平台无关，跨平台按推断迁移。
- epsilon=10×threshold 仅 FP32（threshold=1.22e-04）实测；FP16/BF16 公式自动适配未验证。golden 可逼近 10×threshold 且绝对误差同时逼近 atol 时，收紧判据可能误杀，按算子数值特性复核。
- FTZ 容忍型实测取 FP32 errorLimit=2^-24，是对标准原文 2^-30 按 NPU FTZ 行为的单标杆适配，接入三方标杆后按原值复核；固定 2^-16 绝对阈只在输出尺度正常的算子上验证。
- 分母 max 修正对数据分布导致的递归发散无效：GRU 算子分母已改 max、golden 用 float 累积，MARE=9.86e+01 仍失败，权重尺度随 fan-in 缩放才是根解。
- 混合度量（分母 clamp 到 1.0）把 golden 幅值小于 1 的区间退化为绝对误差判定，与社区标准公式不再逐字一致，实测它单独不足以让 MARE 过阈。
- Kahan/成对求和能否把上述 fp32 归约用例拉回阈值内未实测；MARE 在近零场景的规范度量在社区标准层面尚无定论。
- 阈值表必须与算子精度规格一致，规格变更时同步；threshold_dtype 传错（例如传了 golden 的 dtype）会回到原问题。

## 来源与关联

- 来源：compare_threshold_bound_to_output_dtype.md（`ops/ascendc/runbooks/precision/`），支持阈值按输出 dtype 取与两条修复；comparator_max_denominator_formula_regression.md（同目录），支持 max 分母口径与防回退；mere_pass_mare_explode_near_zero_golden.md（同目录），支持三联征判别与统计探针；near_zero_bucket_epsilon_decoupled_from_threshold.md（同目录），支持近零兜底挂钩阈值；official_small_value_branch_two_implementations.md（同目录），支持三段判定与两种小值域落地；absolute_diff_misused_as_relative_threshold.md（同目录），支持绝对偏差误比的判别与标准重算；allclose_vacuous_small_output_mere_loadbearing.md（同目录），支持 allclose 失效与已知坏数据灵敏度验证；fp32_double_real_exceed_banned_epsilon_loosen.md（同目录），支持真超标判据与放宽边界；st_hybrid_judgment_mere_mare_elementwise_fallback.md（`ops/ascendc/runbooks/validations/`），支持混合判定读数。
- golden 侧的量化与舍回契约见 [golden 要复刻 kernel 的精度语义](golden-must-replicate-kernel-semantics.md)。
- 假失败的另一数值来源（golden 自身精度不足与误差预算）见 [假精度失败先定责 golden：三方对比判别，按误差来源升精度或重写顺序](golden-error-budget.md)。
- 只有 bf16 失败时的分层定位见 [只有 bf16 失败：先按 dtype 分层统计，再用三签名判量化极限](dtype-stratified-failure-triage.md)。
- 比较器灵敏度与用例有效性（哨兵取值、已知坏数据须能 FAIL）见 [红基线必须失败：ST 用例无效的六种测试侧成因](red-baseline-must-fail.md)。
