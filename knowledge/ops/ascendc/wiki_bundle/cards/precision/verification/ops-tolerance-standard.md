---
title: 算子精度验收标准：CPU fp64 真值口径、MERE/MARE 阈值与覆盖底线
summary: 浮点算子按 MERE 小于 dtype 阈值且 MARE 小于 10 倍阈值判通过，真值只用高精度 CPU 实现（FP64 优先），旧架构 CANN 输出与外部加速器结果只能定位差异不能当真值。覆盖按 L0/L1/L2 分级（用例规模、压测次数、特殊场景清单），失败样本不得删除、阈值不得放宽；小值域改 ErrorCount 判定，写测试脚本前先做小规模前置数值验证。
use_when:
  - 要确认算子精度算不算达标，需要 dtype 阈值表或量化输出的判定矩阵
  - 精度用例集要定规模：多少条用例、压测多少次、特殊场景要不要覆盖
  - 有人提议删掉失败用例或放宽容差让验收转绿，需要标准依据拒绝
  - 写完整精度测试脚本之前，要验证 CPU 参考实现与 NPU 输出语义一致
platforms: [950, a3]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/relative-error, mechanism/cast-chain, technique/guard-check]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/precision/precision_standard_v2_1.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/precision/ops_precision_standards.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/precision/precision_test_pre_validation_guide.md
---

# 算子精度验收标准：CPU fp64 真值口径、MERE/MARE 阈值与覆盖底线

## 适用条件

- 生态贡献与自研算子的精度验收口径：怎么算通过、必须覆盖什么、哪些做法违规。适用于计算类算子交付验收与跨代际移植（如 2201 到 3510）、正反向算子生成的场景。
- 阈值表、等级划分与压测次数来自生态精度标准文本，按 dtype 定义、与平台无关；其中 MERE/MARE 口径在 Ascend 950 的多个算子工程上实际使用，标准文本内的硬件覆盖清单未逐平台复核。
- 不覆盖随机数生成类算子以外的分布检验细节、商用验收标准，以及比较器自身口径缺陷的排查（见关联卡）。

## 要点

**先分类再选度量。**

| 算子类别 | 误差度量 | 比对方法 |
| --- | --- | --- |
| 非计算类（搬移/Cast） | 仅 Bitwise Match | 单标杆 |
| 整数计算（INT8/16/32） | Bitwise Match + AE | 单标杆 |
| 量化计算（FP4/FP8/INT8） | AE + MARE + MERE + RMSE | 整型输出单标杆；浮点输出双标杆 |
| 浮点计算（FP16/FP32） | MARE + MERE + RMSE | 双标杆 |
| 随机数生成类 | kstest 分布检验 | p > 0.01 认为分布相同 |

单标杆指仅与 CPU 真值比对；双标杆在真值之外引入参考实现计算误差比值，只作数值敏感性判据，不替代绝对比对。

**真值只用高精度 CPU 实现。** 优先 CPU FP64，完整复现公式、广播、归约轴、属性和边界语义；无法构造 FP64 时用经过审计的 CPU PyTorch 规格实现，并记录内部 dtype 与 cast 时机。量化算子在量化前保留浮点中间真值，同时校验最终整数输出。旧架构与目标架构的 CANN 输出只用于定位迁移差异，外部加速器结果不能当真值或安全网。

**通过标准。** MERE 与 MARE 的分母加 1e-7 防除零：MERE = avg(abs(a-g)/(|g|+1e-7))，MARE 取 max 同式。MERE < Threshold 且 MARE < 10×Threshold 判通过。

| dtype | FP16 | BF16 | FP32 | HiFloat32 | FP8 E4M3 | FP8 E5M2 |
| --- | --- | --- | --- | --- | --- | --- |
| Threshold | 2^-10 | 2^-7 | 2^-13 | 2^-11 | 2^-3 | 2^-2 |

950 新增类型：FP8 E4M3FN 2^-3、FP8 E5M2 2^-2、HiFloat8 2^-3；INT8 阈值 0，要求精确匹配（反量化后对比）。量化输出（浮点输入乘整型输出）按 MaxAbsErr ≤ 1；超 1 时先查输入是否含 NaN（NPU 上直接生成随机数在设备状态异常时可能产 NaN）与 quant_scale 是否溢出，再谈算子缺陷。

**小值域改 ErrorCount。** golden 接近 0 时相对误差病态。|golden| 小于 SmallValueThreshold 的元素改计 ErrorCount = Σ I(|golden| < threshold 且 |actual-golden| > error)，通过条件 ErrorCount_npu / max(ErrorCount_baseline, 1) ≤ 2。

| dtype | FP16 | BF16 | FP32 | HiFloat32 | FP8 E4M3 | FP8 E5M2 |
| --- | --- | --- | --- | --- | --- | --- |
| 小值域阈值 / error | 2^-11 / 2^-16 | 2^-8 / 2^-16 | 2^-14 / 2^-30 | 2^-12 / 2^-28 | 2^-4 / 2^-6 | 2^-3 / 2^-5 |

**覆盖底线。** 用例规模 L0 ≥ 5000、L1 ≥ 10000、L2 ≥ 30000；每种 dtype L0 ≥ 200 条、L1 ≥ 700 条；全部用例输出样本点之和 ≥ 1,000,000。值域分布：L0 为均匀 [-5,5] 50% 加正态 50%；L1 加均匀 [-0.001,0.001] 10% 与离群点 20%（约 0.1% 的元素乘 1000，生成后须仍落在有效值域内）。特殊场景不计入用例规模：空 Tensor、每维为 1 与 2^31+1 的边界、标量 [1]、INF/-INF/NAN 元素遍历、异常值防护（边界外与不支持场景必须有明确拦截）。压测次数 L0/L1 每用例 50 次、L2 1000 次；支持确定性计算的算子多次执行结果必须一致；测试前把 Device 地址初始化为 NaN 以捕获越界计算。

**写完整测试脚本前先做前置数值验证。** 用小规模输入（B=1 到 2、V=16 到 32）跑 NPU 算子并打印全部输出，手写最简 CPU 参考实现逐元素对比，逐项确认：shape、dtype、有效位置数值差异小于 1e-3、无效位置填充值语义（0.0 还是 -inf）、是否归一化、是否内部升精度、索引从 0 还是从 1。发现不一致先修参考实现对齐 NPU 语义，禁止反过来调精度阈值迁就。输出含无效位置时，先按确认的口径过滤无效点再算 MERE/MARE。

**失败样本不得删，阈值不得放宽。** 优化前后复用同一输入与同一阈值；不得删除失败样本、放宽阈值或用单次结果替代完整用例集。单用例不满足时的官方复检路径是 Bootstrap 置信区间：换随机种子重跑 N 次（推荐 1000），对误差比值有放回重采样 2000 次取中位数集合，95% 置信区间取 2.5% 与 97.5% 分位数；CI 下界大于 1.0 判不通过，否则通过；N 小于 200 时重采样分布失真，直接判不通过。结果分级 PASS/PARTIAL/FAIL/DEGENERATE：CPU 真值本身非有限或用例不具判别力记 DEGENERATE，不计入通过率；任何无法由 CPU 真值支撑的结论保持未验证状态。

**量化参考实现 round 后 clamp。** CPU 侧写 `torch.round(pre_quant / quant_scale).clamp(-128, 127).to(torch.int8)`，所有低精度输出在类型转换前加 clamp（FP8 E4M3FN ±448、FP8 E5M2 ±57344、FP16 ±65504、BF16 ±3.389e38 等），与 NPU 行为对齐。quantScale 取值不必限制：大量溢出时 NPU 与 CPU 都 clamp 到 ±127，溢出区域一致，差异只来自非溢出区的中间精度，round 后最多差 1。随机数输入 CPU 生成再传 NPU 更稳定。

## 验证与边界

- 阈值表、小值域表、压测次数与 Bootstrap 参数（N=1000、重采样 2000、N<200 熔断）均摘自生态标准文本，属文档口径；MERE/MARE 口径与 950 工程实测一致，其余数字未逐平台实测复核。
- 量化判定矩阵一节内部有口径冲突：表标注"官方标准"的 MaxAbsErr ≤ 1，同节注意事项又称"以上阈值为实测经验值，非官方标准"，按注意事项从严理解，不同算子按实际情况调整。
- INT8 判定假设 CPU 用 FP32 算 pre-quant、NPU 用 FP16/BF16；两边中间精度不同时 round 后可差 1，这是 MaxAbsErr ≤ 1 的依据。
- kstest 的重复次数下界公式（(1-α)+z·sqrt(α(1-α)/N)，z=-3.0902）来自标准文本，未独立验证。
- 小值域 ErrorCount 在自建比较器中的落地形态与近零分母病态的判别见关联卡；标准表值与本仓比较器实测值（如 FP32 errorLimit 落地取 2^-24）存在适配差异，接入时先核对标准原值。

## 来源与关联

- 来源：precision_standard_v2_1.md（`ops/ascendc/guides/precision/`），支持真值构造、分类度量、覆盖底线与 Bootstrap 复检；ops_precision_standards.md（同目录），支持 MERE/MARE 公式、dtype 阈值表与量化 clamp 规范；precision_test_pre_validation_guide.md（同目录），支持前置数值验证流程与有效点过滤。
- 比较器口径与近零兜底见 [自建 MERE/MARE 比较器的口径：阈值按输出 dtype 取，近零改绝对误差](comparator-relative-error-caliber.md)。
- golden 复刻 kernel 精度语义见 [golden 要复刻被测侧的数值语义：输入同源、输出量化、中间舍回与索引策略](golden-must-replicate-kernel-semantics.md)。
- 用例有效性与红基线见 [红基线必须失败](red-baseline-must-fail.md)(red-baseline-must-fail.md)。
