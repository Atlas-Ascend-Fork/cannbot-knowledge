---
title: 带宽口径：利用率字段差十倍、L2 工作集假象与峰值来源
summary: 同一次采集里 msprof 的 GM_to_UB_bw_usage_rate 与手动聚合利用率可差约 10 倍，报数必须写口径。工作集小于 L2 容量时利用率会超 100%，是 L2 命中假象，测 HBM 达标要用超过 L2 的 shape。GetCoreMemBw(HBM) 返回 31 是相对权重不是带宽；无权威峰值时用同 tiling 纯拷贝变体当实测可达上界，并发带宽不能把单路相加。
use_when:
  - msprof Memory.csv 的 GM_to_UB_bw_usage_rate 与手动算的利用率差好几倍
  - 带宽利用率超过 100%，或中等 shape 比大 shape 利用率还高
  - 验收标准写不低于 80% HBM 峰值，但整条工具链找不到峰值数字
  - 并发读写 kernel 把读带宽与写带宽相加当总带宽
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/profiling, domain/data-movement, mechanism/bandwidth-bound, mechanism/cache-reuse, technique/probe, api/GetCoreMemBw, api/aclrtMemcpy, tool/msprof, tool/acl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/msprof_bw_usage_rate_vs_aggregate_caliber.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/l2_hbm.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/bandwidth_util_over_100pct_l2_working_set.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/getcoremembw_hbm_ini_rate_not_bandwidth.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/copy_variant_bandwidth_acceptance_without_peak.md
---

# 带宽口径：利用率字段差十倍、L2 工作集假象与峰值来源

## 适用条件

- 读 msprof 带宽指标、折算带宽利用率、给带宽型算子定达标线，或解释"利用率超 100%""两个口径对不上"时用这张卡。
- 实测平台：Ascend 950PR 加 CANN 9.1.0。L2 128MB、3.28TB/s 推断峰值是 950PR_9579 配置的值，其他芯片按各自参数换算；方法可迁移，数值不可搬。
- 不覆盖计算受限算子（瓶颈不在搬运时带宽口径本身不适用）与发射开销主导的判别（见关联卡片）。

## 要点

**报利用率先写口径，两个口径差约 10 倍。** msprof `Memory.csv` 汇总的 `GM_to_UB_bw_usage_rate` 与手动聚合口径（总搬运量 ÷ Task Duration ÷ 芯片峰值带宽）对同一次运行可差约一个数量级：实测三场景 1.69% 对 16.2%、0.40% 对 4.1%、0.41% 对 4.4%。字段参考文档对该字段只标"达标标准大于 60%"，没有口径定义；从数值差推断它是单核 MTE2 活动期间的利用率（各核分别统计再取平均），聚合口径是全芯片实际搬运量除以总时长再除以芯片总峰值（推断，未从文档核实）。验收报告两个口径并列、写明含义；拿 msprof 单核口径直接对"全芯片 60% 目标"会系统性低估约一个数量级。峰值取值也要写来源：1.8TB/s 是 Atlas A2 参考值，不是 950PR 的官方数。

```python
# 聚合口径：总搬运量与 Task Duration 折算
bw = total_mb / 1024 / (duration_us * 1e-6)   # GB/s
util = bw / 1024 / peak_tb * 100              # 相对峰值（TB/s）
```

**利用率超 100% 是 L2 工作集假象。** 触发信号：带宽利用率大于 100%，或中等 shape 比 large shape 利用率更高。机制：工作集（输入加输出）小于 L2 容量时，重复测量同一输入的稳态流量大部分在 L2 完成，名义流量除以时间得到的是 L2 有效带宽，可以高于 HBM 峰值。实测：medium 档（96MB 小于 128MB L2）报出 151.4% 与 132.2%，同档 FP32（192MB 大于 L2）回落到 91.3%。测真实 HBM 带宽的 shape 必须满足单迭代输入加输出超过 L2 容量（950PR Server 为 128MB，取两倍余量更稳）。验收用例分三档：small 观察启动开销、L2 内观察缓存收益、超 L2 的 large 才用于 HBM 带宽达标；报告中利用率超 100% 的条目必须标注"L2 命中口径失效"，不作达标证据。

950PR_9579 实测的工作集拐点（56 核、fp32 tile、队列深度 2）：

| 访问 | 掉出带宽平台的区间 | 平台内读数 | 大工作集读数 |
| --- | --- | --- | --- |
| 读 | 112 到 120 MiB 之间 | 112 MiB 时 3.99 TB/s | 约 1.60 TB/s |
| 写 | 112 到 120 MiB 之间 | 峰段约 4.45 TB/s | 约 1.54 TB/s |
| 拷贝（每张量） | 32 到 48 MiB 之间 | 32 MiB 时 5.38 TB/s | 48 MiB 时 2.95 TB/s |

关闭 L2 分配后 64 MiB 读从 3.65 降到 1.56 TB/s、512 MiB 读几乎不变（1.60 到 1.61 TB/s），用小大工作集对照可确认驻留影响。换 SKU、核数或 tile 后重新测拐点。

**峰值从哪里来：先排除假信号，再探针定界，最后理论对账。** 逐一实测过的假峰值信号：

| 来源 | 实测行为 |
| --- | --- |
| `GetCoreMemBw(HBM)` | 返回 31，是 platform_config ini 的 ddr_rate 相对权重（tiling 成本模型用），与合理带宽值差约 7 个数量级 |
| `aclrtMemcpy` D2D | 走 SDMA，约为被测 kernel 的 0.77 倍、推断峰值的 38%，只能当 HBM 下界 |
| 样例算子（add_custom） | 按最小可跑配置写（MAX_BLOCKS=8，56 核只用 8 核），约为被测 kernel 的 0.35 倍 |
| npu-smi | 只有容量与时钟（3200 MHz），`HBM Bandwidth Usage Rate(%)` 持续负载下恒 0% |
| msprof 系统级 hbm CSV | 100Hz 采样对百微秒 kernel 太粗，Read 843 MB/s 对 Write 156634 MB/s 量纲不自洽 |

可辩护的判定流程：同 tiling 的 copy-only 探针定界，把计算体换成单条 `Adds(dst, src, 0.0f, mask)` 等价拷贝、保留全部搬运路径，实测值大于某候选峰值即排除该候选；再用封闭算式对账，950PR_9579 按 3200 MT/s 乘 8 堆栈乘 1024-bit 得 3.2768 TB/s 推断峰值，4×32GB 假设的 1.6384 TB/s 已被探针实测排除。验收标准写"不低于 80% HBM 峰值"但峰值无权威来源时，把达标线落地为"不低于 80% 同 tiling 纯拷贝变体的实测可达上界"：实测一例计算版与拷贝版比值 92.6%，判过。报告写明峰值是推断值并列出推断链，否则结论不可复核。

**并发读写带宽不能把单路相加。** L2 的读端口与写端口独立并行（并发场景总时间约等于两路中较长者），HBM 总线被读写共享串行仲裁（总时间约等于两路之和）。把纯读带宽加纯写带宽当并发带宽：L2 命中场景高估约 12%，HBM 场景高估约 2.1 倍。并发带宽用 NPU event 实测并发时间加总数据量计算；单路 msprof MTE2/MTE3 时间只用于核对各路是否独立达标。工具限制：msprof 对双管道并发 kernel 不生成 ai_core_metrics，并发场景下的单路时间取不到。

## 验证与边界

- 口径差 10 倍的三组数字：950PR 加 CANN 9.1.0 同一次采集的观测；"单核活动期口径"的解释是推断，官方文档未定义。10 倍不是恒定换算系数，核数、MTE2 活动占比、搬运突发度都改变差距，不要用 10 倍反推任一口径。
- L2 假象与拐点表：950PR_9579（L2 128MB）实测；"工作集小于 L2 命中"的机制解释基于硬件参数推断，未提取 L2 命中率计数器直接验证。medium 档 151% 曾被误归因于 GetWorkspaceSize 开销，方向反了：额外开销只会让表观带宽更低，解释不了超 100%。
- 峰值 3.28 TB/s 是多源推断值（限 950PR_9579 配置），未见官方数字；copy-only 探针在队列深度 1 下本身被流水串行压低（约推断峰值 52%），它用于排除候选峰值与证明计算不占瓶颈，不能当峰值本身，叠加双缓冲后才逼近可达上界。
- 并发读写 12% 与 2.1 倍高估：950PR 加 CANN 9.1.0 探针实测；950DT 未验证，按同代微架构推断可迁移。
- 利用率随峰值口径敏感（1.6 对 3.28 TB/s 数值约减半），但"工作集小于 L2 时口径失效"与"large 档相对 medium 档回落"的结论与分母取值无关。
- warmup 后输出缓冲若被复用，输出侧也可能驻留 L2；保守做法按输入加输出总量计工作集。

## 来源与关联

- 来源：msprof_bw_usage_rate_vs_aggregate_caliber.md（`ops/ascendc/runbooks/performance/`），支持口径差 10 倍的观测与报告规则；bandwidth_util_over_100pct_l2_working_set.md（同目录），支持 L2 假象判别与工作集拐点表；getcoremembw_hbm_ini_rate_not_bandwidth.md（同目录），支持假峰值信号清单、探针定界与理论对账；copy_variant_bandwidth_acceptance_without_peak.md（同目录），支持无峰值时的达标判定法；l2_hbm.md（同目录），支持并发读写端口模型与相加高估。
- 先判发射开销还是带宽受限的探针见[流水占比高不代表瓶颈](pipe-ratio-not-bottleneck.md)。
- 用纯拷贝对照判瓶颈侧见[带宽受限的 kernel 优化计算链没有收益](bandwidth-bound-compute-nogain.md)。
- A/B 与声称复核纪律见[A/B 测量纪律](ab-measurement-discipline.md)。
