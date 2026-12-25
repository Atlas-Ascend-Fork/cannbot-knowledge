---
title: A/B 测量纪律：null arm、噪声地板、字节消融与加速声称复核
summary: 同卡同进程背靠背的 A/B 必要但不充分：null arm（同一配置测两次）要放在声称所在的槽位，赢 null 才算数，赢基线不算。单窗口通过再多检查也只是单次抽样。字节消融测暴露、busy 比例不算数；理论触底目标与大于 1.2x 的加速声称都要先独立实测或换口径复核。
use_when:
  - 两个配置的差距只有几个百分点，不知道能不能下结论
  - 优化收益声称几倍，换一条评测路径复核后数字对不上
  - 理论目标触底 launch floor，上板全部未达标
  - msprof 显示 MTE2 busy 一成多，做双缓冲前想知道有多少真正暴露
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/profiling, domain/kernel-launch, mechanism/bandwidth-bound, mechanism/launch-overhead, technique/ab-compare, technique/probe, api/DataCopy, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/sequential_arm_timing_ordering_artefact_null_arm.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/exposed_mte_latency_ablation_vs_roofline_blind.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/launch_floor_bottomed_target_unreachable_on_device.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/microkernel_noise_floor_measurement_gate.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/round_measure_artifact_spotcheck_arbiter.md
---

# A/B 测量纪律：null arm、噪声地板、字节消融与加速声称复核

## 适用条件

- 给优化收益做 A/B 对照、验收声称的加速、或把理论性能目标当验收线之前，按这张卡的纪律执行。
- 实测平台：Ascend 950PR，CANN 9.0.0、9.0.0-beta.2、9.1.0.B150 各环境。窗口离散 12.05%、5% 分辨率限制这类数字绑测量环境；判别规则跨平台成立，按机制推断。
- 不覆盖计时口径的选择（见[计时口径](kernel-only-median-timing.md)）与带宽指标的读数口径（见[带宽口径](bandwidth-metrics-caliber.md)）。

## 要点

**先量分辨率，再谈收益。** 每个 A/B 带 null arm：同一配置测两次，并放在声称所在的槽位；声称赢的是 null 而不是基线。同卡、同进程、背靠背是必要条件但保证不了结论，实测三个被不同伪影毁掉的设计：

| 伪影 | 实测 |
| --- | --- |
| 交替键恰是设计本身 | arm 顺序按 case 取模，参数组也按同一周期循环，4.4% 的"次序效应"实为参数组差异 |
| null 赢所有窗口 | n256 k256 以 +2.01% 赢下三个窗口，它与默认配置逐字节相同 |
| 位置与相邻 | 排第二的 null（与排第一的 arm 完全相同）白得 +3.87%；轮换 arm 顺序只把位置趋势降到 +2.02%，相邻效应 +2.75% 仍在 |

配套规则：按 case 序号建交替键之前，先对表确认它和参数分区不重合；要打破相邻效应用随机或拉丁方顺序，轮换只是重排位置；重复测同一 arm 的稳定性（实测 0.12%）不是 arm 之间的分辨率（同一环境两个相同配置差 3.37%）；ABBA 窗口里同字节重复测的是窗口内噪声，替代不了位置匹配的 null。差距小于分辨率时，结论如实写成未测出并注明方法的限制，不硬判方向。单个 block 内顺序计时的 arm 之间，5% 以下的差异不可分辨；要裁决几个百分点的效应，每进程只测一个 arm、用多个独立窗口、窗口级交错。

**单窗口通过再多检查也只是单次抽样。** 实测反例：一个窗口的 null 地板 -0.527%、arm 差 +2.457%、机制量级对得上、执行流哈希匹配、校验器全过，发表后同调度再跑 8 个独立窗口，arm 差均值 +0.220%、中位 -0.482%，发表值是分布的最大值。同一对配置的 8 个独立窗口均值 1.000993、标准差 0.038728、极差 12.05%。收益结论报独立窗口的分布（比例、地板分布），不报单窗口的值。预先注册的阈值要先测被测量的标准误再定：实测 null 地板的每窗标准误 0.95% 到 2.10%（均值 1.414%），先验的"地板不超过 1%"规则根本不可能通过，0/8 只说明设计没被测过，不说明设计失败。

**大于 1.2x 的加速声称换独立口径复核。** 采集脚本的中位数可能被离群子样本拉偏：实测一例声称 137.33µs，独立评测路径复测 175.67µs，偏差 0.218 超过 0.2 判不可复现；同一 case 的稳定样本区间 172 到 179µs 与复测值吻合，说明机制的真实收益仍在（258 到 176µs，1.47x），被拒的是测量而不是机制，机制可以原样重验。判别规则：声称加速大于 1.2x 时，对收益最大的 case 用独立于采集路径的口径（如 msprof 直接采集）复核，偏差大于 20% 判不可复现；复核只覆盖一个 case，其余声称仍要审慎。另外 kernel_details.csv 的 Duration 可能严重低计，实测一例单 kernel 记 7040µs 而真实每次 launch 约 115ms，差 16 倍，用事件全程加各 pipe 时间和对账。

**测暴露用字节消融，busy 比例不算数。** msprof PipeUtilization 显示 MTE2 busy 一成多，不代表那段延迟是暴露的，大部分可能已与 VEC 计算重叠。消融法：把每段 `DataCopy` 的长度改成 1 个元素，保留全部 fence 与计算，A/B device time，节省量就是暴露的（未重叠的）搬运份额，也是双缓冲收益的硬上界。实测：busy 17% 而消融只省 2.8%（115356 到 112104µs，3/3 轮），MTE2 约 85% 已重叠。边界：双缓冲的收益机制是 fence 移除而非字节隐藏时，保留 fence 的字节消融会低估，实测同 kernel 改成细粒度事件后收益 +2.76%，超出消融上界，这类情况要构建真实双缓冲再测。消融在生产 shape 上测：小 shape 暴露高、大 shape 低，小 shape 的流水图不能外推。roofline 或 MFU 模型对延迟隐藏结构性盲区：T = max(T_compute, T_mem) 假设重叠已经做完，它给不出双缓冲方向，对延迟暴露 kernel 输出"加大算术强度"是误导。

**理论触底的目标先上板核 aiv_time。** 理论评估给出"pipe body 全部低于 launch floor 故目标触底"（950PR floor 标定 1.6µs、区间 1.5 到 1.77µs）时，先抽查上板实测：读 `op_summary_*.csv` 的 `aiv_time(us)`（kernel 行、去首跑），与 floor 区间比较。实测一例理论 body 0.10 到 1.50µs 全部触底，上板 7/7 未达标，实测 `aiv_time` 是 floor 的 1.5 到 5.1 倍、全部超区间上沿，达成率 19.2% 到 57.7%。快速判据：实测 Task Duration 除以理论目标大于 1.5 倍且 `aiv_time` 超 floor 上沿，判定目标失真，重定目标或先校准 body。触底口径只对真实 body 低于 floor 的极小 kernel 成立；把触底当保守下界的直觉，在指令密集的小 kernel 上方向是反的。未达标先区分"实现慢"与"目标不可达"再谈优化。

**微内核量级先判噪声地板。** median 低于 50µs 量级时，分配、调度、时钟的固有抖动（正负 1µs 量级）占比放大，CV 与相对 MAD 系统性超阈值。固有地板与采样不足的判别：累积样本（实测 n=121，cv 0.0586、relative_mad 0.0418，阈值 0.03/0.02）与裁剪子集仍超阈值且不收敛，是固有地板；补采后收敛进阈值，是采样不足。固有地板的处理：收益按物理上界记录（实测最噪样本 6.382µs 相对基线仍 32.1 倍），不靠重采翻案，也不再把它当严格的达标对象。

**每次优化后重新画像。** 瓶颈画像随优化移动：实测同一 kernel 双缓冲前是 MTE 暴露主导，双缓冲后 vec 占 0.899。选下一个杠杆前重新采 profile，按新画像选，不按旧画像迭代。

## 验证与边界

- null arm 规则与伪影数字（+2.01%、+3.87%、0.12% 对 3.37%、窗口离散 12.05%、5% 分辨率）：950PR 加 CANN 9.1.0.B150，单算子的多组对照实验归纳；"位置平衡不移除窗口间漂移"是 8 窗口实测。
- 单窗口反例与阈值标准误（地板 s.e. 0.95% 到 2.10%）：同一环境的 8 窗口复测，数字绑该测量系统。
- 字节消融与 fence 修正（busy 17% 对消融 2.8%、fence 移除双缓冲 +2.76%）：950PR 加 CANN 9.0.0，selective_scan backward 单 kernel 实测，3 轮重复。
- 理论触底失真（实测 aiv_time 为 floor 的 1.5 到 5.1 倍、达成率 19.2% 到 57.7%）：950PR 加 CANN 9.0.0-beta.2 单算子 7 条 shape 实测；floor 常数是平台值，其他平台判别方法可迁移、数值不可搬。
- 噪声地板（median 5.26µs、n=121）：950 单算子单 case 的累积样本证据；换环境若 CV 持续达标且样本充足，按新证据重新分类。
- 加速声称复核（偏差 0.218、门槛 0.2 与 1.2x）：950 上单机制的两次独立测量对比，具体阈值来自对应评测流程的实践值。
- 大字节数消融会算错结果，探针不进交付物；分辨率内的声称一律不判方向。

## 来源与关联

- 来源：sequential_arm_timing_ordering_artefact_null_arm.md（`ops/ascendc/runbooks/performance/`），支持 null arm 规则、三类伪影与单窗口反例；exposed_mte_latency_ablation_vs_roofline_blind.md（同目录），支持字节消融法、busy 对暴露的偏离与 fence 修正；launch_floor_bottomed_target_unreachable_on_device.md（同目录），支持触底目标失真的判别；microkernel_noise_floor_measurement_gate.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持噪声地板判别与处理；round_measure_artifact_spotcheck_arbiter.md（同目录），支持加速声称的独立口径复核。
- 计时口径见[计时口径：aclrtEvent 只计 kernel、去首跑取中位数](kernel-only-median-timing.md)。
- 占比与探针的判别见[流水占比高不代表瓶颈](pipe-ratio-not-bottleneck.md)。
- 带宽口径见[带宽口径：利用率字段差十倍、L2 工作集假象](bandwidth-metrics-caliber.md)。
