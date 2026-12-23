---
type: Concept
title: 灵衢管控运维的三种参考部署形态：谁在场、谁对外、走哪条北向接口
description: 《灵衢管理运维软件架构与接口参考设计》第 3 章给出三种参考形态，差别不在规模而在「对外入口是一个还是各自为政」。智算 PoD 形态机柜内用灵衢交换板互联、柜外用灵衢交换设备互联，组件是 PoDManager、BMC、UBM、MindCluster、CANN（Driver），且柜内 BMC（SMN 板除外）和柜内 UBM 不对外提供接口、由 PoDManager 统一对外。智算 Server 形态机柜内无交换板、Server 内的 NPU 直连 UB 网络，组件只有 BMC、UBM、MindCluster，三者各自提供北向。通算场景同样以 Server 为基础，组件是 BMC、UBM、UBS Engine，其中 UBM 与 UBS Engine 部署在带内、通过 agent 与运维系统和云管系统对接，池化节点与内存资源的监控度量以及池化资源管理与灵活调度编排都走 UBS Engine 北向。协议面给了 redfish、RESTCONF、NETCONF、SNMP、Telemetry、IPMI、gRPC、ConfigMap 的分工。用于回答「我要对接这套超节点的管控，应该连谁、用什么协议、三种形态有什么不同」。本卡不给接口字段与数据模型细节。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Mgmt-OM-SW-Arch-and-IF-RD-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T18:20:00Z'
updated_at: '2026-11-15T18:20:00Z'
platforms: [a3, "950"]
aliases:
- 管控运维
- 管控运维参考架构
- 部署形态
- PoD 形态
- Server 形态
- 智算场景
- 通算场景
- PoDManager
- UBM
- UBS Engine
- MindCluster
- BMC
- SMN 板
- 灵衢交换板
- 灵衢交换设备
- 北向接口
- 带内
- 带外
- 带外管理
- 带内监控
- redfish
- RESTCONF
- NETCONF
- SNMP
- SNMPTrap
- Telemetry
- IPMI
- gRPC
- ConfigMap
- Prometheus
- Telegraf
- Kubernetes
- 超节点管控对接
- 对接谁
- 池化资源监控度量
- 可定义计算
---

# 灵衢管控运维的三种参考部署形态：谁在场、谁对外、走哪条北向接口

来源是《灵衢管理运维软件架构与接口参考设计》（CC BY 4.0，28 页）第 3 章应用场景，第 9~18 页。
来源字节与同目录 sidecar 的 SHA-256 一致；该文件的下载 URL 与字节一致性记录在本仓外的
`reference/raw/unifiedbus/MANIFEST.md`。

## 一、三种形态并排看

| | **智算 / PoD 形态**（§3.1.1） | **智算 / Server 形态**（§3.1.2） | **通算场景**（§3.2） |
|---|---|---|---|
| 物理互联 | 柜内经**灵衢交换板**把计算板等接入 UB 网络；柜外经**灵衢交换设备**把所有机柜互联 | 「该场景超节点**机柜内无交换板**，Server 内的 **NPU 直连 UB 网络**」 | 以 Server 为基础 |
| 已规划组件 | `PoDManager`、`BMC`、`UBM`、`MindCluster`、`CANN（Driver）` | `BMC`、`UBM`、`MindCluster` | `BMC`、`UBM`、`UBS Engine` |
| 对外入口 | **`PoDManager` 统一对外**；原文注：「柜内 BMC（SMN 板 BMC 除外）和柜内 UBM **不对外提供接口**」 | 三者**各自**提供北向 | `BMC` 带外；「`UBM`、`UBS Engine` 部署在**带内**，通过 **agent** 与运维系统和云管系统对接」 |
| AI 任务调度北向 | `MindCluster` | `MindCluster` | —（本场景未列） |
| 池化资源北向 | —（本场景未列） | — | **`UBS Engine`** |

**这张表的要点是第三行**：形态决定你对接的是**一个聚合入口**还是**各组件各自为政**。
PoD 形态下柜内 BMC 与 UBM 被 PoDManager 挡在后面，**SMN 板的 BMC 是唯一的例外**，它仍需直连。

## 二、按「我要做什么」查该连谁（原文的对接说明）

**智算 / PoD 形态**：
- 柜内硬件（SMN 板除外）带外管理 → `PoDManager` 北向；
- 柜内 SMN 板带外管理 → **SMN 板上的 `BMC` 北向**；
- 柜外交换设备管理 → `UBM` 北向；
- AI 处理器带内监控运维 → 推荐 `MindCluster` 北向；
- 云管提升超节点智算任务调度性能 → 推荐 `MindCluster` 北向。

**智算 / Server 形态**：
- Server 硬件带外管理 → `BMC` 北向；
- 「Server 灵衢总线管理&交换设备管理」 → `UBM` 北向；
- AI 处理器带内监控运维 / 云管任务调度 → `MindCluster` 北向。

**通算场景**：
- Server 硬件带外管理 → `BMC` 北向；
- Server 的灵衢总线管理 → **通过带内的运维系统 Agent** 对接 `UBM` 北向；
- 「基于灵衢的超节点**池化节点和内存资源的监控度量**」 → 通过带内运维 Agent 对接 **`UBS Engine`** 北向；
- 云管：「超节点**池化资源管理与灵活调度编排**，实现高性能、高可用的**可定义计算**」 →
  通过带内云管 Agent 对接 **`UBS Engine`** 北向。

**和控制面那张卡的接缝在这里**：`UBS Engine` 是 OS 参考设计里 `UBPRM` 的一种实现，
而本章把它放在**通算场景**里承担池化资源的监控与调度编排北向。智算两种形态里它**没有出现**。

## 三、协议与格式分工（表 3-1 / 表 3-2 / 表 3-3 口径）

| 组件 | 协议 | 格式 | 数据模型要点 |
|---|---|---|---|
| `PoDManager` → 运维 | HTTP/1.1、HTTP/2 | JSON | 遵从 **redfish** 标准的物理/任务/事件/证书服务资源模型 |
| | RESTCONF / NETCONF | XML 或 JSON / XML | 基于 **Yang** 模型的总线物理资源模型 |
| | SNMP V1/V2C/V3 | SNMPTrap 报文 | 告警、系统状态、资产、功率、上下电等 |
| | Telemetry | Protobuf 或 JSON | 总线物理资源监控信息模型 |
| `MindCluster` → 云管 | **gRPC** | Protobuf | 资源节点与 AI 处理器的设备发现、状态与健康上报；**向 Kubernetes 提供任务调度 AI 处理器资源操作的数据模型** |
| | ConfigMap | JSON | 集群中 AI 任务状态与其占用的 AI 处理器资源 |
| `MindCluster` → 运维 | HTTP/1.1、HTTP/2 | JSON | **对接 Prometheus 和 Telegraf 标准接口**上报利用率、温度、电压 |
| `UBM` → 运维 | RESTCONF / NETCONF / SNMP / Telemetry | 同上 | 总线物理资源、**总线路由管理、总线端口管理**；Telemetry 侧是端口速率统计等高性能采集 |
| `BMC` → 运维 | HTTP（**redfish**）、SNMP、**IPMI 1.5 / 2.0** | JSON / 报文 | 系统信息、性能监控、存储管理、功率、环境监控、维护诊断、告警事件 |

**MindCluster 与 CANN（Driver）的数据模型原文注明「参见昇腾社区相关资料」**，不在本文档内。
这也是迄今唯一一份**点名昇腾侧软件**的可引灵衢文档（OS 参考设计里 `Ascend`/`昇腾`/`Atlas` 命中均为 0）。

**两处重复是有含义的，不是引用失误**（对全文做空白无关计数）：
- 「**总线路由管理、总线端口管理**」命中 **5 次**（p12x2、p15x2、p18x1）——它在三张表的每个 `UBM` 行里逐字重复。
  即 **`UBM` 的北向数据模型在三种形态下是同一套，变的只是到达它的路径**（直连 / 经 PoDManager / 经带内 Agent）。
- 「**对接 Prometheus 和 Telegraf**」命中 **2 次**——智算的两种形态各一次，通算场景没有这一行，
  因为通算场景里根本没有列 `MindCluster`。

## 四、一个会抓错卡的同形异义：「通算」

本仓 `通算` 的命中有 **91 个文件**，但它们几乎全是**另一个意思**：
- **通算融合**＝通信与计算融合算子（MC2 一族，如 MatmulAllReduce）；
- 还有一部分是 **「普通算子」** 里的子串。

**本章的「通算」指的是通用计算场景，与智算（AI 计算）相对**，和算子侧的「通算融合」毫无关系。
按关键词检索这一层时要带场景词（如「通算场景」「管控运维」），否则会被算子卡淹没。

## 五、适用边界与未知

- **本卡只给「连谁、什么协议」，不给接口字段**。该文档第 4（UBM）、第 5（BMC）、第 6（PoD 管理）章
  （见下方相关卡）。那三章**也没有**字段与数据模型——
  其接口小节共 **8 次**以「……会随对应产品同步提供」收尾（三种措辞：「接口详细说明」5 次、「接口的详细说明」1 次、「该接口说明」2 次），字段要去产品侧文档取。
- **没有任何数值**：没有规模上限、机柜数、采集周期、性能指标。
- **「已规划组件」是参考架构的说法**，不是某个产品的交付清单；
  不要据本卡断言某台机器上有 `PoDManager` 或 `UBS Engine`。
- **三种形态之外的组合未写**：例如智算场景能否用 `UBS Engine`、通算能否用 `MindCluster`，
  原文没有写，记 **UNKNOWN**，不要据「没写」反推可以或不可以。
- **未读**：图 3-1 ~ 图 3-6 的图内文字本卡未渲染（各形态的组件与对接路径正文已逐条给出）。

## 相关

- [UB 控制面谁是谁：UBPRM 由用户自行实现、调 UBFM 落配置，而管理参考设计里只有 UBM 和 PoDManager](ub_control_plane_who_is_ubprm_ubfm_ubm.md)——
  那张卡对齐两份文档的**称呼**，本卡给这些组件在**三种部署形态里的位置与北向**。
  **漏读的后果**：把 `UBS Engine` 当成通用组件，而它只在通算形态里被列为池化资源的北向入口。
- [UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity](ub_device_management_standalone_vs_cluster.md)——
  本卡的 PoD 形态就是那张卡所说「集群场景」的物理落法（柜内交换板、柜外交换设备）。
  **漏读的后果**：知道设备是被分配的，却不知道分配面的管理入口按形态不同而不同。
- [灵衢总线管理软件 UBM：智算跑在专用处理器、通算跑在 HostOS，UB 域内的 CNA 与 EID 由它分配回收](ub_bus_management_ubm_architecture_and_placement.md)——
  本卡只说三种形态里 `UBM` 在哪、对外路径如何，那张卡给它**自己的架构、职责与宿主**。
  **漏读的后果**：以为智算形态下能在计算节点的 OS 里找到 UBM，它其实在板上的专用处理器里。
- [灵衢带外管理：BMC 之间自己组网、PoDManager 把框内接口屏蔽掉，而这三章只给协议不给字段](ub_oob_management_bmc_podmanager_interface_boundary.md)——
  那张卡给 `BMC` 与 `PoDManager` 的架构、协议版本，以及那条字段边界。
  **漏读的后果**：拿这三章当接口文档去做对接开发。
