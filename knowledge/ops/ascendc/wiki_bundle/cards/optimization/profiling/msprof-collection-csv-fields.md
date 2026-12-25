---
title: msprof 采集：一次只采一个 kernel、多场景分跑，CSV 字段与读数边界
summary: 多 TilingKey 算子的 demo 进程跑多个 kernel，而 msprof op 一次运行只产出单个 kernel 的数据，实测须按场景分别采集。循环里完整走两段式、tensor 循环外复用、shape 要 MB 级。八类 CSV 的列名随版本与模式变化，缺列不能当 0；各 pipe 的 ratio 可重叠不必为 1，经验阈值只是线索不是判据。
use_when:
  - msprof 采集后 OPPROF 目录里只有其中一个 kernel 的数据
  - 拿不准 Memory.csv 的 KB 怎么换算、bw_usage_rate 的分母是什么
  - PipeUtilization 各 ratio 相加明显超过 1，怀疑读数错了
  - 想用 vec 大于 50%、mte2 大于 50% 这类阈值直接判瓶颈
platforms: [950, a2, a3]
exec_model: []
scope: [host]
tags: [domain/profiling, mechanism/launch-overhead, technique/probe, api/GetWorkspaceSize, tool/msprof, tool/acl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/msprof_op_single_kernel_per_scene.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/performance/msprof_csv_fields_units_and_diagnostic_limits.md
---

# msprof 采集：一次只采一个 kernel、多场景分跑，CSV 字段与读数边界

## 适用条件

- 用 msprof 采集自定义 aclnn 算子性能、读采集产物 CSV 时用这张卡：采集进程怎么组织、有哪些 CSV、字段口径与单位边界、哪些读数只能当线索。
- 采集配方在 Ascend 950PR 加 CANN 9.1.0 实测（56 VectorCore）。八类 CSV 的字段名来自 MindStudio 8.3.0 的 A2/A3 导出参考，实际列名与可用字段随采集版本与模式变化，跨版本先对列名。
- 不覆盖瓶颈判定规则本身（见关联卡）与带宽指标的口径换算（见[带宽口径](bandwidth-metrics-caliber.md)）。

## 要点

**一次 msprof op 只采一个 kernel，多场景分跑。** 多 TilingKey 算子的 demo 进程会依次跑多个 kernel，而 `msprof op` 一次运行只产出单个 kernel 的 OpBasicInfo 与配套 CSV：实测 demo 跑 all 场景 100 循环，OPPROF 目录里只有 1 个 kernel 的数据，其余场景白跑。做法是 demo 支持命令行选场景，每场景单独起一次 msprof，输出目录分开：

```bash
msprof op --warm-up=10 --output=./msprof_scene1 ./perf_demo 1 100
msprof op --warm-up=10 --output=./msprof_scene2 ./perf_demo 2 100
```

"一次只采单 kernel"是 CANN 9.1.0 的观测行为（未从文档核实），换版本先验证是否仍如此。

**采集进程本身的纪律。** 性能循环里每次都完整走两段式（`GetWorkspaceSize` 加 aclnn 调用、新建 executor），不做"一次探针加循环只调第二段"的捷径，保证测的是真实调用路径；输入输出 tensor 与 aclIntArray 在循环外创建复用，workspace 循环外分配一次，避免分配噪声进计时；shape 数据量要在 MB 级，实测 [1024] 只有 2KB 时头开销占比超过 90%，测量无意义，放大到 1M 元素 2MB 才能测出稳定的带宽利用率。

**八类 CSV 与字段边界。** 采集产物按表分类读取，`ai*` 表示 aic/aiv 对应核型的列名：

| 表 | 常用字段 | 读数边界 |
| --- | --- | --- |
| OpBasicInfo | Task Duration(us)、Block Dim、Current/Rated Freq | Task 级口径；block_id 是行所属 block 的标识，不是总核数 |
| PipeUtilization | aiv_vec、aic_cube、ai*_scalar、aic_fixpipe、aic_mte1、ai*_mte2/mte3 各有 time 与 ratio | 各 pipe 活动可重叠，ratio 之和不必等于 1 |
| ArithmeticUtilization | aic_cube_fops、aiv_vec_fops、各精度指令占比 | 高 FP32 比例不证明都是 FP16 转 FP32 的 Cast |
| Memory | read/write_main_memory_datas(KB)、GM_to_UB/UB_to_GM_datas(KB)、GM_to_L1_datas(KB)、bw_usage_rate | estimate 列保留估算标志，不能丢 |
| MemoryL0 / MemoryUB | aic_l0a/l0b_read/write_bw、aic_l0c_*_bw_cube、aiv_ub_read_bw_vector/scalar | Vector 与 Scalar 访问 UB 的计数分开，互相不替代 |
| L2Cache | 读/写通道 hit/miss_allocate、hit rate | 权重要用原始计数，不做百分比平均 |
| ResourceConflictRatio | aiv_vec_total/bankgroup/bank/resc/mte_cflt_ratio | 总冲突不等于全部 bank 冲突，各原因占比不互斥 |

换算与配对规则：KB 转字节先确认导出用 1024 还是 1000；带宽字段是 Byte/s，与 us 比较，除以 Byte/s 得到秒后再乘 1e6。Task 级数字与每核 aic/aiv_time、total_cycles 的统计范围不能混用。active_bw 的分母与整 task 带宽不同，不能把各核活跃峰值相加当整卡吞吐。MTE2 的方向是 GM 搬入核内存储。请求平均字节数等于同范围数据量除以非零指令数，不能跨 task 或把主存读数据量与某核 GM 转 UB 指令数随意配对。L2 低命中对单次流式读取是正常的，高命中也不证明没有瓶颈。

**阈值是线索，不是充分必要判据。** vec 大于 50%、scalar 大于 30%、mte2 大于 50%、fixpipe 大于 15%、icache 大于 15%、L2 大于 80% 或小于 50%、冲突 5% 与 15%、小 DMA 16KiB、重叠 5% 与 30% 这类经验阈值只定排查方向：高 Fixpipe 不能唯一证明 GM 未 512B 对齐；高 MTE2 加低 L2 不唯一证明 CacheMode 配置错误；低 BlockDim 加高 Duration 不一定核数不足。Current 低于 Rated Freq 是降频的证据，具体原因（DVFS、温控、功耗）要更多记录才能归因。核间 imbalance=(max-min)/max 要求选同类型可比核，负载、内存争用、启动差和等待都能造成差异。多阶段累计时延的降低不是各阶段百分比相加，单项贡献要单独消融确认。

## 验证与边界

- 单 kernel 约束与采集配方：950PR 加 CANN 9.1.0 实测，三场景分跑各自产出 8 个 CSV 与 OPPROF 目录，TilingKey `_1`/`_257`/`_513` 三个 kernel 分别采到，BlockDim 56、满频 1650/1650。
- 八类 CSV 的字段名与边界：MindStudio 8.3.0 A2/A3 导出参考，缺列不能当 0；列名随版本与模式变化，换版本先对列名再读数。
- 经验阈值来自参考值，不是充分必要判据；跨平台数值基线不同。
- warm-up 次数与循环次数对统计稳定性的影响未做敏感性分析，正式验收可加多轮取中位数。
- 整图（GE）采集、CPU/NPU 混合流程未覆盖。

## 来源与关联

- 来源：msprof_op_single_kernel_per_scene.md（`ops/ascendc/runbooks/performance/`），支持单 kernel 约束、分场景采集与采集纪律；msprof_csv_fields_units_and_diagnostic_limits.md（`ops/ascendc/guides/performance/`），支持字段表、换算规则与阈值警示。
- 占比读出来之后怎么判瓶颈见[流水占比高不代表瓶颈](pipe-ratio-not-bottleneck.md)。
- Task Duration 的统计口径（去首跑取中位数）见[计时口径](kernel-only-median-timing.md)。
- 逐算子拆账与归因顺序见[先逐算子拆账再优化](per-operator-time-accounting.md)。
