---
type: Glossary
title: UB 双义术语表：Unified Bus（灵衢互联）与 Unified Buffer（片上缓冲）
description: 同一个缩写 UB 在本仓有两个互不相干的含义——950 架构与驱动材料里的 Unified Bus（灵衢 / UnifiedBus 系统互联，含 UBoE、URMA、ubcore/uburma、ub 维测域），以及 AscendC kernel 材料里的 Unified Buffer（片上矢量缓冲，容量与 tiling 预算）；给出各自的定义、检索别名与去向卡片；判定规则属推理，另卡承载。
tags:
- task.lookup
- topic.terminology
status: stable
sources:
- resource: https://gitcode.com/openeuler/kernel/blob/2b50f1b30b6f6b508fec40de7337d1434bfff447/drivers/ub/Kconfig
  role: primary
- resource: https://gitcode.com/openeuler/umdk/blob/c96871f358246c04625edb6e288c0d4109c25d40/README.md
  role: primary
- resource: https://public-download.obs.cn-east-2.myhuaweicloud.com/ascend/%E6%98%87%E8%85%BE950%20NPU%E6%9E%B6%E6%9E%84%E7%99%BD%E7%9A%AE%E4%B9%A6.pdf
  role: supporting
created_at: '2026-11-14T21:07:00Z'
updated_at: '2026-12-19T07:23:26Z'
aliases:
- UB
- Unified Bus
- UnifiedBus
- Unified Buffer
- 统一总线
- 统一缓冲
- 灵衢
- 灵衢总线
- Lingqu
- UB 2.0
- UBoE
- URMA
- ubcore
- uburma
- 核内 UB
- 片上 UB 容量
- UB 容量
- Unified Buffer 容量
- Ascend C UB
- liburma
- Init UB context failed
- ub_info
- UB 是什么
- UB 到底指哪个
---

# UB 双义术语表：Unified Bus（灵衢互联）与 Unified Buffer（片上缓冲）

**读到 `UB` 先判断它属于哪一侧，再决定去哪张卡。** 这两个含义没有任何包含关系：一个是跨芯片、
跨服务器的系统总线，一个是 AI Core 内部的矢量缓冲单元。本仓两类材料都大量使用裸 `UB`，
混读会直接把互联结论当成片上容量结论（或反之）。

## Unified Bus 侧

### Unified Bus / UB / 灵衢 / UnifiedBus

- **定义**：华为的系统互联总线协议族，中文名**灵衢**，英文 UnifiedBus（官方英文转写 Lingqu）。
  作用域是超节点内、服务器内卡间以及数据中心网络，不是片上存储。
- **证据**：openEuler 内核 `drivers/ub/Kconfig` 的 `menuconfig UB` 原文即 `UB (UnifiedBus) support`；
  umdk README 首段把 UMDK 定义为 "Lingqu UnifiedBus Memory Development Kit"。
- **别名**：UB、统一总线、灵衢、灵衢总线、UnifiedBus、Lingqu

### UB 2.0

- **定义**：950 系列所用的 UB 互联版本。白皮书口径的组成是 HiLink SerDes 高速串行链路、
  UBoE、URMA、CCU 集合通信引擎与 UB 片上交换；Lane 数、端口拆分与带宽数值一律不在本表出现。
- **边界**：具体数值属厂商主张（SPEC），非实测；数值与端口拆分见互联卡，本表不复制。
- **别名**：UB 2.0、UB2.0

### UBoE（UB over Ethernet）

- **定义**：通过以太/IP 网络承载 UB 事务、实现跨 UB Domain 互通的形态（《基于灵衢的超节点参考架构白皮书》口径）。
- **950 系列口径**：与 UB 共享物理端口资源是 950 芯片侧 SPEC 的型号口径（见 [Ascend950 调度器 / 互连](../platforms/concepts/ascend950_scheduler_interconnect.md)），不是 UBoE 的定义级通用事实。
- **去向**：UBoE 跨的是 **UB Domain**，不是机箱；该域与「超节点内 / 跨超节点」边界的标准定义见
  [UB Domain 与 UBoE](../platforms/concepts/unified_bus_domain_and_uboe_scope.md)。
  不读它会把「跨机」直接当成「跨超节点」，从而把一个受支持的组合判成不支持。
- **别名**：UBoE、UB over Ethernet

### URMA（Unified Remote Memory Access）

- **定义**：UB 之上的统一远程内存访问语义，提供单边、双边与原子远程内存操作；
  umdk 把它分为北向应用编程接口与南向驱动编程接口两类。
- **易混**：本仓算子卡里出现的 `hcomm_aiv_urma` 等标识符与本条定义的关系是**语料观察结论**，
  不是外部文档事实，已移入[本仓 UB 检索判定规则](../platforms/concepts/unified_bus_reading_rules_in_this_corpus.md)；
  URMA 自身的编程模型见[URMA 编程模型](../platforms/concepts/urma_programming_model_jetty_segment_completion.md)——Jetty/Segment/单双边原子/完成记录的标准侧口径。
- **别名**：URMA、Unified Remote Memory Access、远程内存访问

### ubcore / uburma / liburma / libummu

- **内核态口径**：UB 的实现构件分内核态与用户态。openEuler 内核 `drivers/ub/urma/` 下由
  `CONFIG_UB_URMA` 门控的 `ubcore` 与 `uburma` 是内核模块；`liburma` 是 umdk 提供的用户态库——
  内核 `CONFIG_UB_URMA` 的 help 原文即 "You will also need liburma from umdk"。
- **标准侧口径**：《灵衢使能操作系统参考设计》p30 图 5-2 称 `uburma` 是用户态库与内核态核心层的
  消息通信框架，`uburma` + `ubcore` + `liburma` 含内核态与用户态两部分；即标准侧 `uburma` 兼指用户态部分
  （见[URMA 编程模型](../platforms/concepts/urma_programming_model_jetty_segment_completion.md)）。
- **在本仓出现的形态**：容器里缺 `liburma`/`libummu` 会让 TSD/HDC 起不来并报 `Init UB context failed`；
  950DT 的容器模板挂载 `/dev/ummu`、`/dev/uburma`。
- **别名**：ubcore、uburma、liburma、libummu、/dev/uburma、/dev/ummu

### UB 维测域（ub_info / ub 文件）

- **定义**：`msnpureport` 导出目录里的 `ub_info/`（含 `ubctl`、`mami`）与 `asys` 的 `ub` 解析对象，
  都是 **Unified Bus 的维测信息**。
- **易错点**：它不是算子的 Unified Buffer dump；两个工具卡都专门写明了这一点。
- **别名**：ub_info、ub 维测、Unified Bus 维测信息

## Unified Buffer 侧

### Unified Buffer / UB（片上）

- **定义**：AI Core 内部物理存储单元，主要用于矢量计算及其输入、输出和临时数据。
- **去向**：定义与相邻存储单元见[AscendC 存储层次与执行单元术语表](ascendc_memory_and_execution_terminology.md)；
  `__ubuf__`、UB 四区等 SIMT 侧术语见[AscendC SIMT 与 RegBase 术语表](ascendc_simt_and_regbase_terminology.md)。
- **别名**：UB、统一缓冲、统一缓冲区、片上 UB

## 失效边界

- 本表只做**名词消歧与去向**，不承载任何容量、带宽、端口或接口契约数值。需要数值时读对应卡，
  不要把本表当证据。
- **URMA 编程模型已另立卡**（[URMA 编程模型](../platforms/concepts/urma_programming_model_jetty_segment_completion.md)，来源是 CC BY 4.0 的
  《灵衢使能操作系统参考设计》§5.3）。同时更正本表此前的措辞：那张卡实测该文档**不含 `SQE`、`RTP`、
  `CTP`**（大小写不敏感 0 命中），所以 `SQE/CQE`、`RTP 4 端口 / CTP 9 端口` 属 **950 芯片侧 SPEC**，不是
  标准术语；`Write/Read/Send/Atomic` 与 **UB Memory 同步原语**同样只有 SPEC 侧来源，标准侧仍是 UNKNOWN。
  任何一侧都不能从本表或互联卡的摘要推接口行为。
- openEuler 侧事实绑定到 `drivers/ub/Kconfig` 与 umdk README 的上述提交；换分支或换提交需重新核对。
- 本卡只收**定义与别名**，每条都能回到 Frontmatter 列出的外部来源。判定手上的裸 `UB` 属于哪一侧
  需要语料线索规则，那是推理，不在本卡：见[本仓 UB 检索判定规则](../platforms/concepts/unified_bus_reading_rules_in_this_corpus.md)。

相关：[本仓 UB 检索判定规则](../platforms/concepts/unified_bus_reading_rules_in_this_corpus.md)——本卡定义之上的判定推理与语料实测形态；
[UB 开源实现地图](../platforms/concepts/unified_bus_open_source_implementation_map.md)——内核/用户态/集群三层的可读入口与固定提交；
[Ascend950 调度器 / 互连 / DVPP](../platforms/concepts/ascend950_scheduler_interconnect.md)——Bus 侧的 SPEC 数值；
[AscendC 存储层次与执行单元术语表](ascendc_memory_and_execution_terminology.md)——Buffer 侧的定义族。
