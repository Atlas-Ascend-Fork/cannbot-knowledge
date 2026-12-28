---
type: Concept
title: "Ascend950DT vs 950PR 差异与 SKU 表"
description: "950DT 相对 950PR 的全部差异字段：片上高速内存容量/带宽（headline）、AI 子系统 SKU 核数、分格式算力（MXFP4/FP8/BF16/TF32/INT）、L2、AI CPU；SKU 必须按设备实证不可按型号推。"
tags: [task.lookup, topic.architecture, topic.memory]
status: draft
sources:
- resource: https://public-download.obs.cn-east-2.myhuaweicloud.com/ascend/%E6%98%87%E8%85%BE950%20NPU%E6%9E%B6%E6%9E%84%E7%99%BD%E7%9A%AE%E4%B9%A6.pdf
  role: primary
created_at: "2026-09-22T04:15:00Z"
updated_at: '2026-12-21T07:21:19Z'
platforms: ["950"]
aliases: [hw/ascend950dt-overrides]
---

> **来源说明（2026-10-16）**：本卡 SPEC 差异表已指向官方公开白皮书（见 sources，可直接复核）；「设备级回读」与「闭合枚举」两节为车队私有实测/配置枚举，无公开复核途径，按社区评审要求整卡暂维持 draft，待该部分补可复核来源后回升。

# 950DT ↔ 950PR 差异（只列不同字段；共架构部分见各专项卡）

> **[SPEC 引用说明]** 本卡中 `[SPEC pN §x 图y]` 标注指向[《昇腾 950 NPU 架构白皮书》官方公开版](https://public-download.obs.cn-east-2.myhuaweicloud.com/ascend/%E6%98%87%E8%85%BE950%20NPU%E6%9E%B6%E6%9E%84%E7%99%BD%E7%9A%AE%E4%B9%A6.pdf)（SHA-256 `ece3405e6a17fabdd462338fb94266558649a6407a2f28008403211387b3a927`；页码按 PDF 文件页序、从 1 开始）。该标注表示该字段属"厂商主张"证据层（非实测、非承诺）；可实测核对的内容以各卡 `[MEASURED]` 标注与正文数据为准。


证据标注约定见 [主卡](target_ascend950dt.md)。

## 片上高速内存（headline 差异）

| 字段 | 950DT | 950PR（对照） | 来源 |
|---|---|---|---|
| 片上内存容量 | **144/96 GB** | 128/112 GB | [SPEC p14 表3-1（`Memory 容量（GB）`）; p25 表4-2 给 Up to 值] |
| 片上内存带宽 | **4 TB/s** | 1.6/1.4 TB/s | [SPEC p14 表3-1（`Memory 带宽（TB/s）`）; p26 §4.3.1] |
| 片上内存模块数/片 | **4** | 8 | [SPEC p12 §3 架构示意图说明] |
| 产品定位 | 全生命周期 LLM 训练 + 复杂推理（"突破内存墙瓶颈"） | 高性能推荐 + Prefill（"极致吞吐与低延迟"） | [SPEC p8 §2 引言] |

两侧的高速内存 RAS 相同：Online ECC、巡检刷写弱行重写/隔离、备用行动态 failover [SPEC p26 §4.3.1]。

## AI 子系统 SKU 配置

整片 36 个 AI 子系统（每子系统 1 Cube Core + 2 Vector Core）[SPEC p13]，SKU 从满配熔断：

| 字段 | 950DT SKU | 950PR SKU | 来源 |
|---|---|---|---|
| Cube Core 数 | **36 / 32 / 28** | 32 / 28 | [SPEC p13 表3-1] |
| Vector Core 数 | **72 / 64 / 56** | 64 / 56 | [SPEC p13 表3-1] |

⚠️ **任何具体主机的 SKU 是按设备实证，不是按型号假设。** 不要把 "950DT" 读成 "36/72"：用每 SKU 数字前先查实际熔断配置。

### 设备级回读（本节取代先前未绑定的 SKU 判定）

**唯一正确的取值机制：读该 SKU 自己的 `platform_config` ini，键用 run 绑定的完整 `soc_version`，不要硬编码核数。**

`Ascend950DT_9582`，CANN 9.1.0，2026-09-27 容器内实测 [MEASURED]：

| 字段 | 值 |
|---|---|
| `ai_core_cnt` | 32 |
| `cube_core_cnt` | 32 |
| `vector_core_cnt` | 64 |
| `l1_size` | 524288（512 KB） |
| `l2_size` | 134217728（128 MB） |
| `ub_size` | 253952（248 KB） |

来源 `/usr/local/Ascend/cann-9.1.0/aarch64-linux/data/platform_config/Ascend950DT_9582.ini`，
sha256 `43883e3c7224b940bbc04bd7289f78ce01fa5500916d3656ae8ae84910a41e3b`。

⇒ **该主机是 32 子系统档 SKU**（上表中间列）。`vector_core_cnt` 64 = 2 x `cube_core_cnt` 32，
与本卡「每子系统 1 Cube Core + 2 Vector Core」的 SPEC 断言在**设备级独立吻合**；`l2_size`
128 MB 亦与本卡 SPEC 来源的 L2 值吻合。两个字段的 SPEC 与设备交叉验证同时成立。

> **与既有卡的冲突，及为何以本卡为准**：[950DT 实测观测](ascend950dt_measured_observations.md) 原先把 matmul 实测 430.4 TFLOP/s **反推**为「最接近 28-Cube DT SKU 行」。本卡这一段是对同一主机 `platform_config` **配置文件的直接读取**（不是硬件实测；完整 `SoC_version` 为键，文件 sha256 已钉死），给出 `ai_core_cnt=32`。
> **吞吐反推不能定 SKU 档**（峰值受频率、功耗墙与实测效率共同影响），**读 CANN 为该 `SoC_version` 装载的 `platform_config` 可以**（它就是 SKU 的声明值）⇒ 该主机为 32 子系统档，那条 28-Cube 推测不成立。
> 本 PR 已同步更新[950DT 实测观测](ascend950dt_measured_observations.md) 第 44 行：原「与该主机是 28 核 SKU 一致」的吞吐反推**已失效**，并改为指向本节 `platform_config` 直读结论。

⛔ **不要用 `Short_SoC_version` 当键。** 该 ini 里它是 `Ascend950`——family 级、各 SKU 相同，
按它取值必然丢掉 SKU 差异。键必须是完整 `SoC_version`（此处 `Ascend950DT_9582`）。

**闭合枚举（CANN 9.1.0 实测）**：`data/platform_config` 下共 **68** 个 `.ini`，其中 950 族
**34** 个 = **25 个 `Ascend950DT_*` + 9 个 `Ascend950PR_*`**。34/34 全部同时带 `ai_core_cnt`
与 `ub_size`，所以这两个字段可以无条件按 `soc_version` 取到，**不需要 fallback 分支**。
注意 34 是 950 族的计数，不是 `platform_config` 的总数（68）——把 34 当成总数会在别的
平台族上静默取空。`ub_size=253952` 在该 ini 中出现两次且值相同，故「取首个匹配」与
「取末个匹配」在此恰好一致，但消费者不应依赖这一点。

## SKU 编号与存储档（platform_config 全量枚举）

编号本身是**芯片级** SKU 标识：`SoC_version = <Chip Name>_<NPU Name>`，两段都来自
`npu-smi info -t board -i <id>`（例 `Ascend950DT_9584` = Chip Name `Ascend950DT` + NPU Name `9584`）。
它不是板卡/主机/产品型号 —— 板级标识在 DSMI 的另一个结构里（`dsmi_board_info_stru` 的
`board_id`/`pcb_id`/`bom_id`/`slot_id`），与 `dsmi_chip_info_stru` 是两套。

CANN 9.1.0-beta.1 x86_64 随包 `data/platform_config` 共 **63** 个 `.ini`，`Ascend950*` **32** 个
= 24 个 DT + 8 个 PR [MEASURED]。按核数档与存储档归并（容量=`memory_size`，L2=`l2_size`，
rate=`[AICoreMemoryRates] ddr_rate`，Vector 侧 rate 恒为其一半上下）：

| 核数档（AIC/AIV, cube_freq） | 编号 | 容量 GiB | L2 MiB | ddr_rate |
|---|---|---|---|---|
| **DT 28/56, 1650** | 9571 / 9572 / 9573 / 9574 / 9575 / 9576 / 9577 / 9578 | 144 / 96 / 126 / 84 / 96 / 64 / 84 / 56 | 128 / 128 / 112 / 112 / 128 / 128 / 112 / 112 | 80 / 80 / 70 / 70 / 61 / 61 / 54 / 54 |
| **DT 32/64, 1650** | 9581 / 9582 / 9583 / 9584 / 9585 / 9586 / 9587 / 9588 | 144 / 96 / 126 / 84 / 96 / 64 / 84 / 56 | 128 / 128 / 112 / 112 / 128 / 128 / 112 / 112 | 80 / 80 / 70 / 70 / 61 / 61 / 54 / 54 |
| **DT 36/72, 1800** | 9591 / 9592 / 9595 / 9596 / 95A1 / 95A2 | 144 / 96 / 96 / 64 / 144 / 96 | 128 | 80 / 80 / 61 / 61 / 80 / 80 |
| **PR 28/56, 1650** | 9579 / 957b / 957c / 957d | 128 / 112 / 84 / 96 | 128 / 112 / 112 / 96 | 31 / 27 / 27 / 23 |
| **PR 32/64, 1650** | 9589 / 958b | 128 / 112 | 128 / 112 | 31 / 27 |
| **PR 36/72, 1800** | 9599 | 128 | 128 | 31 |
| 占位（参数异常小、含非 16 进制字符） | DT 950x / DT 950y / PR 950z | 24 / 16 / 24 | 32 / 32 / 16 | 19 / 14 / 4 |

**DT 32/64 这一行按逐值实读 [MEASURED] 记录**：两行的三列按序逐格比对了
随包 ini 的原始字节，24 个格里 23 个完全相同；唯一的差在 `memory_size` ——
`Ascend950DT_9583.ini` 是 `135291469824`（恰好 126 GiB），`Ascend950DT_9573.ini` 是
`135291569824`，多 100,000 字节（126.000093 GiB）。本表两处都记 126 GiB；9573 多出的量是
十进制整数、不是 2 的幂的整数倍，疑为随包 ini 的笔误，**本卡不替厂商改值**，只记原始字节
与文件身份供消费者自行核对（同一随包目录，sha256 前 12 位：9573 `5e65b0f79f6c`、
9583 `c2abfeacecef`）。**本表不使用「同上同序」这类相对写法**：它把一行的可核对性寄托在读者的
位置对齐上，而本卡下文已记过同一随包目录存在目录级不一致与空壳档位。

**编号规律（推断，无官方文档支撑）**：高位 16 进制块 = 核数档（`957_`=28、`958_`=32、
`959_`/`95A_`=36 AIC），低位 = 存储档（DT 占 1–8，PR 占 9/b/c/d）。白皮书只给档位值、
不给编号；因此"某号 = 某档"只能按本表的实读值使用，不能反推未列编号。

**带宽**：profile **没有带宽字段**。`ddr_rate` 不是 B/s（见
[GetCoreMemBw=31 非带宽](../../../ops/ascendc/runbooks/performance/getcoremembw_hbm_ini_rate_not_bandwidth.md)），
本卡只做一件事：把公开档位与 ini `ddr_rate` **逐档核对**——DT 144/96 GB 档 4 TB/s ↔ `ddr_rate=80`；
PR 128 GB 档 1.6 TB/s ↔ 31、112 GB 档 1.4 TB/s ↔ 27（档位对来自 SPEC **p14 表3-1** 的
`Memory 容量（GB） 128/112` 与 `Memory 带宽（TB/s） 1.6/1.4`，单位在列头、数值为斜杠并列）。⚠️ **DT 线性未知**：DT 侧只有 `ddr_rate=80`
一个公开带宽点（本卡 SPEC 表给 DT 两档容量 144/96 GB 却只有一个带宽值 4 TB/s，且无 84 GiB 档、
无 `ddr_rate`/通道数映射），一个点定不出斜率。PR 侧那两点**只与近似比例相容、不证明比例**
（`31/27 ≈ 1.148` 对 `1.6/1.4 ≈ 1.143`），且**跨 family 的绝对常数差约 3%，不要跨用**。因此
DT `ddr_rate=70` ⇒ 约 3.5 TB/s 只是**显式线性假设下的算例**，**不得**用作验收分母或 MBU 分母。

**三条读表须知**：

1. profile 里**没有 "HBM" 这个词**（63 个 ini 全文 `grep -i hbm` 零命中）；字段是 `memory_size`
   配 `memory_type=0`。把它读成 HBM 容量是推断（与 SPEC 的"片上高速内存"对齐，但 ini 本身不这么写）。
2. `Ascend950DT_9573.ini` 的 `memory_size=135291569824` = 126 GiB **+100,000 B**，而同档
   `9583` 是 `135291469824` = 精确 126 GiB；带该字段的 ini 里只有它两种进制都不整 ⇒ **疑似笔误**，
   按档位（126 GiB）使用，不要按字面值做容量预算。
3. **`opp/built-in/data/op` 不是第二份 SKU 注册表。** 它是按 id 命名的调优库桶：本版下
   `Ascend950*` 只有 9 项且**全是 PR 前缀**（24 个 DT 全缺），其中 5 项（`957d`/`957z`/`9581`/`958a`/`958b`）
   目录下**一个文件都没有**；`957z`/`9581`/`958a` 三个名字在 platform_config 里不存在，而 `9581`
   在 platform_config 里是 **DT**、在该目录里是 **PR**。这属于**目录名级别的不一致 + 空壳占位**，
   不能据此认为存在额外 SKU，也不能据此认为编号不绑 PR/DT。

同档位两台机器的性能排查（算力相同，ini 的 `ddr_rate`/`l2_size` 各差 1/8；**若**实测有效带宽
也为 7/8 且被比较的实现受这条访存路径限制，才**可能**改变算子排序——有效带宽未实测，该结论按
待验假设处理）见
[同为 950DT 的两台机器：SKU 存储档差 1/8，排序是否翻转待同口径实测](../../../ops/ascendc/runbooks/performance/same_950dt_sku_memory_tier_ranking_triage.md)。

## 分格式算力（Cube+Vector 合计）[SPEC p13 表3-1]

| 格式 | 950DT（36/32/28 核） | 950PR（32/28 核） |
|---|---|---|
| MXFP4 | 2007 / 1784 / 1561 | 1784 / 1561 |
| HiF8/MXFP8/FP8 | 1034 / 919 / 804 | 919 / 804 |
| INT8 | 1034 / 919 / 804 | 919 / 804 |
| BF16/FP16 | 547 / 486 / 425 | 486 / 425 |
| TF32 | 273 / 243 / 212 | 243 / 212 |

Cube-only [SPEC p13–14]：MXFP4 1946/1730/1513；FP8 973/865/756；BF16/FP16 486/432/378；TF32 243/216/189。
Vector-only [SPEC p14]：FP16/BF16 60/54/47；FP32 30/27/23；INT8 60/54/47；INT16 30/27/23；INT32 15/13/11；INT64 7/6/5。

## L2 Cache 与 AI CPU

| 字段 | 950DT | 950PR | 来源 |
|---|---|---|---|
| L2 Cache | **128 MB** | 128/112 MB | [SPEC p15 表3-1（`L2 Cache 容量（MB）`）; p25 表4-2 给 Up to 128MB] |
| AI CPU | Linx816, 8C16T / 6C12T | Linx816, 8C16T / 6C12T / 4C8T | [SPEC p14 表3-1] |

实测对照见 [950DT 实测观测](ascend950dt_measured_observations.md)；PR 侧全量规格见 [950PR 平台卡](target_ascend950pr.md)。
