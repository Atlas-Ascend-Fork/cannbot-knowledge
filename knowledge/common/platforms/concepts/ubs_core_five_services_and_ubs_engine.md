---
type: Concept
title: 灵衢系统高阶服务 UBS Core 的五个组件，以及 UBS Engine 到底替你挡掉了什么
description: 《灵衢系统高阶服务软件架构参考设计 2.0》第 1~3 章。UB Service Core（UBS Core，中文名是灵衢系统高阶服务，不是服务核心）包含五个组件：UBS Engine 集群引擎、UBS Mem 内存、UBS Comm 通信、UBS IO 以及 UBS Virt 虚拟化。UBS Engine 是超节点控制引擎，它的第一条核心能力就是屏蔽复杂的 EID、CNA 等 UB ID 体系，统一对接集群 UBFM 和 UB OS Component，对外只给一套简化北向 API；它去中心化、支持分布式自选主与 N 节点下最多 N-1 节点失效的高可用，监控与 Prometheus 生态兼容。其四个子模块是 EngineBase（创建删除 bus instance、bonding eid 等 UB 逻辑资源，并提供内存池化的调度、借用、归还与故障处理）、uCache（把集群剩余内存组成全局 IO 缓存池）、RMRS（把内存碎片借用再利用以多开虚机）、VirtAgent（跨节点内存削峰填谷）。六个使用场景里给了两个可对接的具体数字与路径：3T 规格以上超大规模虚机，以及节点 OOM 异常处理流程调用 UBS Engine 快速内存借用。文中的 30~50% 加速与 3 个 9 到 4 个 9 是厂商声明，无测量方法。用于回答「UBPRM 的官方实现到底提供什么、我的应用要不要自己处理 EID」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Service-Core-SW-Arch-RD-2.0-zh.pdf/2.0.0
  role: primary
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: supporting
created_at: '2026-11-15T21:41:22Z'
updated_at: '2026-11-23T22:22:53Z'
platforms: [a3, "950"]
aliases:
- UBS Core
- UB Service Core
- 灵衢系统高阶服务
- UBS Engine
- UB Service Core Engine
- 灵衢系统高阶集群引擎服务
- UBS Mem
- UB Service Core Memory
- 灵衢系统高阶内存服务
- UBS Comm
- UB Service Core Communication
- 灵衢系统高阶通信服务
- UBS IO
- 灵衢系统高阶 IO 服务
- UBS Virt
- UB Service Core Virt
- 灵衢系统高阶虚拟化服务
- EngineBase
- uCache
- RMRS
- VirtAgent
- bus instance
- bonding eid
- 内存借用
- 内存归还
- 内存超分
- 内存碎片
- 内存水线
- 削峰填谷
- 冷热数据
- 全局 IO 缓存池
- PageCache
- 超大规模虚机
- 3T 虚机
- OOM 快速借用
- 分布式自选主
- 去中心化
- N-1 节点故障
- 北向 API
- UB OS Component
- UBFM
- Prometheus
- UBPRM 的实现
- 谁屏蔽 EID
---

# 灵衢系统高阶服务 UBS Core 的五个组件，以及 UBS Engine 到底替你挡掉了什么

来源是《**灵衢系统高阶服务软件架构参考设计 2.0**》（CC BY 4.0，26 页）第 1~3 章（PDF 文件页序 6~12）。
来源字节与同目录 sidecar 的 SHA-256 一致。

## 〇、先更正一个名字（本仓此前用错）

本文档的术语表（§1.4）原文给的是：

| 中文名称 | 英文名称 |
|---|---|
| 灵衢系统高阶服务 | **UB Service Core（UBS Core）** |
| 灵衢系统高阶集群引擎服务 | **UB Service Core Engine（UBS Engine）** |
| 灵衢系统高阶内存服务 | UB Service Core Memory（UBS Mem） |
| 灵衢系统高阶通信服务 | UB Service Core Communication（UBS Comm） |
| 灵衢系统高阶 IO 服务 | UB Service Core IO（UBS IO） |
| 灵衢系统高阶虚拟化服务 | UB Service Core Virt（UBS Virt） |

**`UB Service Core` 的中文名是「灵衢系统高阶服务」，不是「服务核心」。**
实测：`服务核心` 在三份可引文档里命中**全部为 0**——那是从文件名 `UB-Service-Core` 直译出来的说法，
不是原文术语。本仓此前有一张卡这样引用过本文档的标题，已在同一提交里改正。
**这是「名字也是断言」的同一类错误：文件名不是术语来源。**

## 一、UBS Core 是五个组件，不是一个

§2.2 原文：「UB Service Core 构筑 **5 大集群级系统服务**，支持不同 OS 并**全面开源至 openEuler 社区**」。

| 组件 | 原文定位 |
|---|---|
| `UBS Engine` | 「支持内存、DPU 资源池化管理与动态调度，支持**分布式自选主**，支持 **N 节点场景下最多 N-1 节点失效**的高可用，是灵衢计算系统的**控制面核心参考实现**」 |
| `UBS Mem` | 「支持统一内存编程，实现灵衢超节点的共享内存、池化内存」 |
| `UBS Comm` | 「基于超节点提供高性能、高可靠以及生态兼容（**用户态 Socket/Verbs over UB**）的通信协议」 |
| `UBS IO` | 「基于超节点，提供应用亲和的**全局数据读写缓存**系统高阶 IO 服务」 |
| `UBS Virt` | 「支持虚拟化池化，**热迁移策略决策**，极速快恢与容灾，虚机/容器间极速通信等能力」 |

**注意 `UBS Virt` 这一条**：本仓的虚拟化卡曾记「全章没有出现虚拟机热迁移」，并把直通设备与热迁移的关系记为 UNKNOWN。
那条判断的范围是 OS 参考设计第 6 章，**仍然成立**；而**热迁移策略决策在这里作为 UBS Virt 的能力出现了**。
两者不矛盾：直通设备与热迁移的关系原文依然没写，本卡**不**据此推翻那条 UNKNOWN。

## 二、UBS Engine 的第一条能力是「替你挡掉 ID 体系」

§3.1 第 1 条原文：

> 「简单易用，简化云管和应用的适配开发：**屏蔽复杂的 EID、CNA 等 UB ID 体系**，
> **统一对接集群 UBFM 和 OS（UB OS Component）**，提供集群单一的、简化北向 API。」

**这条把本仓两张卡的接缝合上了**：UBM 分配 `CNA&EID`、访存凭据里带 `EID`，
而**应用侧不该看见它们**——挡在中间的就是 UBS Engine。
同时它明确了调用方向：**UBS Engine 向下对接 `UBFM` 与 `UB OS Component`**，
与 OS 参考设计里 UBPRM「调用 UBFM 将资源配置给对应的节点」一致——
**UBS Engine 正是 OS 参考设计所说 UBPRM 的那种实现。**
（本文档全文 `UBPRM` 命中 **0** 次，`UBFM` 3 次；两份文档各用各的词，这一点与控制面那张卡记的一致。）

其余三条核心能力：资源池化与负载感知调度（内存池化、DPU 池化、**业务感知的节点间内存动态调度**）；
**去中心化平等架构**、「池化内存**跨节点故障不扩散**」、支持 N-1 节点故障高可用；
运维开放，「支持与 **Prometheus 生态兼容**的监控度量，部署、巡检、日志等运维北向开放」。

## 三、四个子模块（§3.2.2）

| 模块 | 职责（原文） |
|---|---|
| `EngineBase` | 「提供 UB 逻辑资源创建删除（如 **bus instance**、**bonding eid** 等），提供内存池化基础管理能力（**调度、借用、归还、故障处理**）；为北向云管系统/监控系统等提供节点级接入能力；整体去中心化，支持 N-1 节点故障高可用」 |
| `uCache` | 「将集群节点**剩余内存**组成**全局 IO 缓存池**，加速 IO 瓶颈应用」 |
| `RMRS` | 「将集群内的**内存碎片**通过内存借用进行再利用，**开启更多虚机**」 |
| `VirtAgent` | 「将集群内的内存通过内存借用进行**削峰填谷**」 |

**`EngineBase` 创建 `bus instance` 这一条，是「谁创建虚拟机的 UB 总线」这个问题的第三个数据点。**
三份文档的说法：OS 参考设计说 **UBPRM** 注册池化设备并在 Host 上创建 `BusInstance`；
管理运维参考设计把「提供 URMA 建链服务和虚拟机 UB 总线资源服务」列为 **UBM** 职责；
本文档说 **UBS Engine 的 EngineBase** 提供 bus instance 的创建删除。
由于 UBS Engine 是 UBPRM 的一种实现，**第一与第三条互相印证**；
**UBM 那一条仍未与它们接上**，本仓维持 UNKNOWN，不合并主语。

## 四、六个使用场景里真正可对接的东西（§3.3）

原文开宗明义：「UBS Engine **当前**提供**内存借用及基于业务的内存调优能力**」——
**「当前」是原文的限定词**，不是我加的，说明这一组能力是其已交付范围。

1. **共享内存**：「通过 **UBS Mem 调用 UBS Engine 接口**进行内存借用归还」——组件间调用方向明确：**Mem 调 Engine**。
2. **虚拟化内存超分**：「由 UBS Engine **自动根据内存水线**进行内存借用，避免虚机因节点内存不足而退出」。
3. **虚拟化内存碎片**：识别虚机**冷热数据**与空闲内存，把冷数据分布到**远端节点的碎片内存**中，腾空本地内存以多开虚机。
4. **超大规模虚机**：「组合集群节点的内存资源，如创建 **3T 规格以上**的超大规模虚机」——**本章唯一的容量数字**。
5. **IO 加速**：借富余内存到紧缺节点，**扩展 PageCache 资源**。
6. **节点内存不足**：「通过 **OOM 异常处理流程**，调用 UBS Engine **快速内存借用**，避免因节点 OOM 导致应用异常」。

**第 2 条和第 6 条直接落在本仓 RAS 卡的两个缺口上**：那张卡记的是三件事：UBPRM 按固定时间周期检测内存占用水位、短时间内大量占用时可能来不及发现、
以及用 OOM 紧急借用策略补救（该卡逐字引了原文，本处只转述，不再逐字引）。这里给出了实现侧的对应物——
**水线触发的自动借用，以及 OOM 流程里的快速借用**。
**但周期、水线阈值、借用时延仍然没有任何数值**，那条 UNKNOWN 不变。

## 五、数字与声明要分开记

本文档出现的三处性能表述**都是厂商声明，没有测量方法、测量对象或对照**：

- 「全面使能应用**加速 30~50%**」（§2.2，对 UBS Core 整体）；
- 「获得 **25%以上**的性能收益」（§2.1 第 4 层，灵衢应用适配）；
- 「实现 **3 个 9→4 个 9** 高可用」（§3.1 第 3 条）。

**本仓按声明记录，不作为可引用的性能事实**，更不能用来推算 MFU 或可用性预算。
唯一带工程含义的数字是第四节那条 **3T 规格以上虚机**，它是能力描述而非实测。

## 六、适用边界与未知

- **本卡只覆盖第 1~3 章**。其余四章各有对应卡片：UBS Mem（第 4 章）见
  [UBS Mem 的四个服务](ubs_mem_four_services_and_consistency_tiers.md)、UBS Comm（第 5 章）见
  [UBS Comm 的四条生态兼容路径](ubs_comm_four_compat_paths_and_the_two_socket_layers.md)、
  UBS IO（第 6 章）与 UBS Virt（第 7 章）合为一卡见
  [UBS IO 与 UBS Virt](ubs_io_and_virt_cache_and_virtualization_suites.md)。
- **本文档的规范性引用文件是《灵衢基础规范 2.0》**（§1.3）。该规范在本仓是**不可引来源**
  （许可协议禁止摘引），所以凡是最终落到该规范的细节，**本仓无法核验，只能按本文档转述**。
- **UBFM 的英文展开在两份文档里不同**：本文档术语表写 `UB Fabric Manager`，
  OS 参考设计写 `UnifiedBus Fabric Manager`。同一缩写，两种拼法，按原样记。
- **没有接口字段**：本章给 API 的定位（「集群单一的、简化北向 API」），**没有给任何函数、参数或数据模型**。
- `bonding eid` 全文仅 1 次命中且无展开，**记 UNKNOWN**。

## 相关

- [UB 控制面谁是谁：UBPRM 由用户自行实现、调 UBFM 落配置，而管理参考设计里只有 UBM 和 PoDManager](ub_control_plane_who_is_ubprm_ubfm_ubm.md)——
  那张卡说 UBS Engine 是两份文档之间唯一的桥。本卡给出桥这一侧的实际内容。
  **漏读的后果**：知道 UBPRM 要自行实现，却不知道官方实现已经提供了哪些能力。
- [UB 池化内存的故障爆炸半径：远端内存读写走两条不同通路，节点 Panic 要等 UBPRM 迁移完才继续复位](ub_pooled_memory_and_node_panic_blast_radius.md)——
  那张卡的「水位检测」与「OOM 紧急借用」在本卡第四节有了实现侧对应物，但数值仍是 UNKNOWN。
  **漏读的后果**：把这两条当成没有实现的设计意图。
- [灵衢总线管理软件 UBM：智算跑在专用处理器、通算跑在 HostOS，UB 域内的 CNA 与 EID 由它分配回收](ub_bus_management_ubm_architecture_and_placement.md)——
  那张卡说 CNA/EID 由 UBM 分配，本卡说 UBS Engine 把它们对应用屏蔽掉。两张合起来才是完整的 ID 链路。
  **漏读的后果**：以为应用需要自己处理 EID。
