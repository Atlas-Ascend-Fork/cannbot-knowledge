---
title: 假精度失败先定责 golden：三方对比判别，按误差来源升精度或重写顺序
summary: 精度比对超阈而 kernel 更接近 fp64 真值时是假失败，先用三方对比、双 golden 交叉对照或 golden 自噪声探针定责。数值来源四类：golden 顺序 fp32 累加与 fp32 中间计算精度不足，升 double/fp64；归约顺序不同按 kernel 顺序重写；fp16 多步链按步数乘 2^-11 预估；fp32 对 fp64 golden 与 int32 bitwise 属 dtype 或口径极限。
use_when:
  - 大归约维 fp32 用例失败而小 shape 全过，actual 略大于 golden，偏差平滑无结构性错误
  - MERE 达标而 MARE 超阈数十倍，失配集中在 near-zero 元素，绝对差只有累加噪声量级
  - 同批用例 C++ double 累加 golden 全过，换 Python/numpy golden 后失败
  - FP16 多步计算链 MERE 超单步阈值，量级落在步数乘 2^-11 之内
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/accumulator-precision, mechanism/cancellation, mechanism/relative-error, technique/probe, technique/ab-compare]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp32_golden.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/golden_intermediate_precision_above_kernel.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp64_golden_fp32_cancellation_dtype_limit.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/golden_reduce_order_near_zero_mare.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp16_subnormal_1ulp_mare_amplification_diagnosis.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/fp16_multistep_accumulated_error_budget.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/bf16_matmul.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/int32_fp32_reduce_binary_equal.md
---

# 假精度失败先定责 golden：三方对比判别，按误差来源升精度或重写顺序

## 适用条件

- ST 或 bench 精度比对超阈、怀疑失败来自 golden 的数值模型时用本卡；覆盖 fp32/fp16/bf16 输出的假失败判别与 int32 bitwise 验收的可达性判断。golden 的输入同源、输出量化、中间舍回与越界索引语义见 [golden 要复刻被测侧的数值语义](golden-must-replicate-kernel-semantics.md)。
- 全部实测在 Ascend 950（950PR、950DT）上完成，CANN 9.1.0 与 9.2.0。累加误差阶、ULP 放大属浮点机制，其他平台按推断使用，a2/a3 未实测。
- 不覆盖 kernel 真实精度缺陷的定位，见[上板精度失败的二分流程](../../debugging/diagnosis-methods/device-precision-failure-bisection.md)；比较器阈值与近零分母口径见[比较器阈值与相对误差口径](comparator-relative-error-caliber.md)。

## 要点

**先定责，再改代码。** 三个判别探针按成本从低到高用。

1. 双 golden 交叉对照：同批用例在 C++ double 累加 golden 下全过（甚至逐位一致），换 Python/numpy golden 后失败，假失败全来自 Python golden 的累加精度，算子正确。
2. 三方对比：对同一份 dump 输入用 fp64 复算真值，分别算 kernel、golden 对真值的最大相对误差。kernel-vs-true 远小于 golden-vs-true 且 kernel-vs-golden 约等于 golden-vs-true，失配全部来自 golden 自身精度；kernel-vs-true 约等于 kernel-vs-golden 才是 kernel 累加误差主导。

```python
true = np.sqrt((x.astype(np.float64)**2).sum(axis=ax, dtype=np.float64))  # fp64 真值
rel = lambda a, b: np.max(np.abs(a - b) / np.maximum(np.abs(b), 1e-30))
# rel(k, true) ≪ rel(g, true) 且 rel(k, g) ≈ rel(g, true)  ⇒ golden 偏，kernel 无解
```

3. golden 自噪声先行分离（fp16 输出）：A=torch fp16 golden、B=fp64 算完再舍到 fp16，若 A 与 B 的 mare 本身已超 10×threshold，golden 自噪声就超阈，属阈值与用例设计问题，单修 kernel 无法稳定变绿。

| 误差来源 | 指纹 | 处理 |
| --- | --- | --- |
| golden 顺序 fp32 累加 | 仅大归约维 fp32 失败，小 shape 全过，actual 略偏、偏差平滑 | golden 升 double 或 pairwise |
| golden 中间计算与 kernel 同档精度 | abs_err 为双侧舍入之和，超过按单侧校准的 abs_floor | golden 中间计算升 fp64 |
| 归约顺序不同 | MERE 一致而 MARE 超，失配在 near-zero，绝对差是累加噪声量级 | golden 按 kernel 累加顺序重写 |
| fp16 多步链累积 | MERE 超 n×2^-11 界内，失配均匀分布于小幅输出 | 值域收窄或中间量升精度 |
| bf16 链边界量化级联 | max_diff 沿链单调放大，单步误差很小 | 全链 fp32（golden 与 kernel 侧同向） |
| dtype 或口径极限 | fp32 参考逐位一致且官方 fp32 同败；int32 bitwise 永差 1 | 改验收口径或数据约束 |

**来源一：golden 累加精度不足。** 顺序 fp32 累加误差阶 O(N×eps)，kernel 的树形归约是 O(logN×eps)。N 阈值实测：N=65536 PASS、N=131072 起 FAIL；golden-vs-true 随 N 单调增长（65536 时 7.56e-06，12840068 时 9.67e-03），N 超过约 1e5 时 fp32 golden 与 1e-4 级 rtol 已不相容，大 N 用例的 golden 应在设计期定为 fp64。处理：C++ golden 用 double 累加器或 pairwise 求和；PyTorch golden 先 `.to(torch.float64)` 再算，fp16/bf16 转 fp64 无损，误差只来自累加，float64 路径内存与耗时约两倍。不手写累加循环也会中招：框架函数内部按 fp32 累加的（adaptive_avg_pool3d 对 fp16/bf16 输入）同样假失败，fp16 用例 MARE 最高 5.21e+00、bf16 最高 8.79e+01，近零均值窗口把 cast 回低精度的末位翻转放大；同批 C++ double golden 下 NPU 输出逐位一致。原则：golden 累加精度不低于 kernel 中间精度。见到大 N 失败放宽容差、或改 kernel 归约顺序去凑弱 golden，都会掩盖真回归。

**来源二：golden 中间计算与 kernel 同档精度。** fp32 参考与 fp32 kernel 各自舍入，abs_err 是双侧之和：roi_align 大 shape 用例 abs_err 3e-5 超过按单侧 fp32 舍入校准的 abs_floor 2e-5，MARE 7.216146e-03 FAIL，同用例换 C++ double 参考即过。处理：golden 入口 `.double()`、出口 `to(orig_dtype)`，比对仍按原 dtype；fp64 使中间张量内存翻倍，大 shape 按 ROI 轴分块（fp64 每元素 8 字节、预算 1GiB 即每块 128M 元素），逐 ROI 归约相互独立，分块逐位无损。修完清 `__pycache__` 再跑，旧字节码会让修复看似无效。

**来源三：归约顺序不同。** 浮点加法不结合，两条各自都足够准的路径在 near-zero 输出分歧：conv2d fp16 用例 golden 用 im2col+GEMM 顺序、kernel 按 (ci,kh,kw) 逐项累加，每输出元素累加 1152 次，MERE=1.768238e-04 与 C++ golden 完全一致而 MARE=3.103226e-02 超阈，Top 失配位置 golden 约 4e-5、绝对差 3.16e-5。处理：golden 按 kernel 的实际累加顺序显式重写，从 bias 初值开始、外层循环 ci→kh→kw、每轮一次全量张量加，修后单用例 PASS，剩余两条全量失败属另一独立根因，修掉后 L0+L1 全量 187/187。kernel 用分块或树形归约时按 kernel 实际顺序写，顺序目标因算子而异。

**来源四：多步链累积误差预算。** fp16 每步舍回 11 位有效数字，单步相对误差约 2^-11，n 步链按 n×2^-11 估量级：九步 Mish 链在 [-5,5] 的 MERE=3.59e-03，落在 9×2^-11 约 4.4e-3 的界内，是舍入规律而非缺陷。判别式：MERE 观测值不超过步数乘 ULP_rel(dtype)，且失配均匀分布于输出幅度小的元素，归为累积误差；远超该界或失配集中于特定 shape、尾块，转实现排查。对照实验是值域收窄（[-5,5] 收到 [-1,1]）后 MERE 回到阈值内（全量 20 条 FP16 用例最大 MERE 3.28e-04），证实幅度比驱动。bf16 多 matmul 链按边界量化级联：bf16 ULP 约 3.9e-3，逐步探针把全链拆段对比，max_diff 沿链放大（0.015625→0.0625→0.125）而单独 einsum 只有 0.000977，定位累积在 matmul 边界量化；kernel 内中间结果以 bf16 存 GM workspace 同样逐步级联（MERE 约 2% 超阈），中间 workspace 全链改 fp32 后 MERE 降到 1e-5 量级。

**dtype 极限与不可达边界。**

- fp32 算子对 fp64 golden：MERE 极小（2.66e-07）+ MARE 极大（0.138477）+ mismatch 极少（50/4194304）+ max_diff 恰为累加中间量的 ulp（2^-7）+ 误差点 golden 全落在 0.001 到 0.2 的抵消区，是指纹；相消兜底只覆盖 golden 小于 0.004 的点，这批点按正常值域严格判定。两探针确认（同参数 fp32 参考多种子逐位一致；torch 官方 fp32 conv2d 同败且指标一致）后按 dtype 极限处置，走评测标准层声明阈值，前提是先证非算子缺陷。kernel 侧补偿的完整负结果：Kahan、Two-Product、err 独立项、Double-Double 四级，MARE 0.138477 只降到 0.013790（阈值 1.220703e-03，仍差 11 倍），Two-Product 的 split 对 inf 产生 inf-inf=NaN 回归，UB 行开销 12 涨到 44 floatStride，全部回退；向量核无 fp64 累加（Axpy 仅支持 half/float，Cast 不支持 double），剩余误差是加法固有舍入，MARE 存在约 0.01 量级下限。
- int32 bitwise：fp32 的精确整数范围是 2^24，平方和超 2^24 时不同 reduce 树（chunk 内 ReduceSum 加 bisection 合并，对 golden 的递归折半）必然差 1 ULP，cast 回 int32 后 bitwise 不一致，binary_equal 不可达（int32 用例 27 条 bitwise 失败，多轮修复无法归零）。出路一：spec 把 int32 容差从 binary_equal 改为 atol（如 atol=1）；出路二：数据约束 n·v² ≤ 2^24，全部部分和 fp32 精确可表示，任意累加次序同值，如 1 到 8 循环（平方和 1671168），host 侧先用 int64 复算平方和预检。归约轴不跨核的 stable 约束不等于 bitwise 可复现。
- fp16 次正规 1-ULP：golden 与任何高精度参考只要在 fp16 舍入中点两侧方向不同（双方各自都只差理想值 1 ULP），MARE 即超阈。fp16 subnormal 区 ULP 恒为 2^-24，golden 约 1.49e-6 处单 ULP 相对偏差 5.96e-8/(1.49e-6+1e-7) 约 3.75e-2。worst 元素全部 1 ULP、0 元素超 atol+rtol 判据、kernel 未改时同套件重跑可全过（失败依赖随机输入是否命中边界），按统计性失败归档。kernel 侧轮换求和顺序与除法实现的四种策略全部 FAIL（差异源在 Exp 环节，先于一切求和除法）；比较器侧出路是小值域元素改绝对误差判定（FP16 小值域阈值 2^-11、误差门 2^-16，保留绝对误差门不放行；BF16 的 2^-8 按表推断未实测）。

## 验证与边界

- 平台与版本：全部实测在 Ascend 950（950PR、950DT），CANN 9.1.0 与 9.2.0。代表性闭环：大 N 归约 golden 升 double 后 24/24 与 74/74 全过；PyTorch golden 统一 FP64 后 50M 元素用例 MERE 从 4.02e-03 降到 4.07e-08；roi_align 升 fp64 后 36/36；ordered golden 后该签名失败清零、L0+L1 全量 187/187；int32 数据约束修复 8/8。
- N 阈值与误差增长曲线依赖数据分布（[-1,1]、[-100,100] 均匀随机），窄分布或抵消型数据阈值会移动，须按用例重扫；小归约维（约 4e4 元素以下）顺序 fp32 golden 不触发。
- n×ULP 是量级模型，误差相关性与幅度分布会让实际值偏离上界，不能反过来用低于上界证明无 bug。
- 三方对比假设能拿到 dump 且 golden 公式可离线复算；golden 依赖框架内部状态时 golden 复算一致性判据不可用。fp64 真值在 N×|x|² 上溢 fp64 前有效。
- golden 升精度与量化 golden 只消除 golden 侧口径差；算子真实精度不达标时失败为真信号，不会因此消失。bf16 的 ULP 步长与次正规边界与 fp16 不同，套用放大算式需重算。

## 来源与关联

- 来源：fp32_golden.md（`ops/ascendc/runbooks/precision/`），支持顺序累加误差阶、三方对比判别法与 N 阈值。golden_intermediate_precision_above_kernel.md（同目录），支持 fp32 中间计算升 fp64 与分块。golden_reduce_order_near_zero_mare.md（同目录），支持按 kernel 累加顺序重写 golden。fp64_golden_fp32_cancellation_dtype_limit.md（同目录），支持 dtype 极限两探针与四级补偿负结果。fp16_multistep_accumulated_error_budget.md（同目录），支持步数乘 ULP 预算与值域收窄对照。fp16_subnormal_1ulp_mare_amplification_diagnosis.md（同目录），支持 golden 自噪声分离、统计性失败与比较器小值域门。bf16_matmul.md（同目录），支持 bf16 链逐步探针与全链 fp32。int32_fp32_reduce_binary_equal.md（同目录），支持 bitwise 不可达与数据约束。
- golden 的输入同源、输出量化、中间舍回与越界索引语义见 [golden 要复刻被测侧的数值语义](golden-must-replicate-kernel-semantics.md)。
- 阈值按输出 dtype 取、近零分母兜底等比较器口径见[比较器阈值与相对误差口径](comparator-relative-error-caliber.md)。
- 三方对比判出 kernel 侧问题时走[上板精度失败的二分流程](../../debugging/diagnosis-methods/device-precision-failure-bisection.md)。
