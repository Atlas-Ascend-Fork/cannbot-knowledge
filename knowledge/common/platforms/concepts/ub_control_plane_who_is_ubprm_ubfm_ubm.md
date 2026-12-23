---
type: Concept
title: UB 控制面谁是谁：UBPRM 由用户自行实现、调 UBFM 落配置，而管理参考设计里只有 UBM 和 PoDManager
description: 把两份 CC BY 4.0 参考设计对灵衢控制面的称呼对齐。OS 参考设计的注 1 给出关键限定：UBPRM 是超节点内的池化资源管理者，接受 k8s 等云管平台或管理员的资源分配请求、也可自主调度，按策略选出资源后调用 UBFM 把资源配置给对应节点；而且 UBPRM 由用户自行实现，UB Service Core 提供的 UBS Engine 只是其中一种实现。术语表给出展开：UBFM 是灵衢互联结构管理器 UnifiedBus Fabric Manager，UBPRM 是灵衢池化资源管理 UB Pooled Resource Manager，UBMM 是灵衢内存管理，UBRT 是 UB 设备根表，UBPU 是 UB 处理单元。但管理运维参考设计用的是另一套词：UBM 是 UnifiedBus Management 灵衢总线管理软件、总线的管控面，PoDManager 是框级统一运维管理软件。实测两份文档的词边界计数：UBFM 与 UBPRM 在管理文档里各 0 次，UBM 与 PoDManager 在 OS 文档里各 0 次，唯一的桥是 UBS Engine 两边都有且描述一致。UBM 与 UBFM 是不是同一个东西，两份文档都没写。用于回答「文档里这些 UB 开头的管理组件各是什么、谁实现、我的卡里说的 UBPRM 会不会自带」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Mgmt-OM-SW-Arch-and-IF-RD-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T18:00:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- UBPRM
- UB Pooled Resource Manager
- 灵衢池化资源管理
- UBFM
- UnifiedBus Fabric Manager
- 灵衢互联结构管理器
- UBM
- UnifiedBus Management
- 灵衢总线管理软件
- PoDManager
- PoD 管理软件
- UBS Engine
- UB Service Core
- UB Service Core Engine
- 灵衢系统高阶集群引擎服务
- UBMM
- UnifiedBus Memory Management
- UBRT
- UB Root Table
- UB 设备根表
- UBPU
- UB Processing Unit
- 池化资源管理者
- 资源调度
- 自主调度
- 用户自行实现
- 控制面组件
- 管控面
- 谁实现 UBPRM
- UBPRM 自带吗
- UBM 和 UBFM 是不是一个东西
- 北向接口
- MindCluster
- BMC
---

# UB 控制面谁是谁：UBPRM 由用户自行实现、调 UBFM 落配置，而管理参考设计里只有 UBM 和 PoDManager

本卡对齐**两份** CC BY 4.0 文档对控制面的称呼：《灵衢使能操作系统参考设计》（57 页）与
《灵衢管理运维软件架构与接口参考设计》（28 页）。两份都按 sidecar 校验过 SHA-256 后阅读。

## 一、先读这条限定：UBPRM 不是交付件

OS 参考设计第 20 页注 1（原文）：

> 「UBPRM 为超节点内的**池化资源管理者**，负责资源调度，接受来自用户（例如 **k8s 等云管平台**、
> 配置管理员手动配置等）的资源分配请求（例如将 A 节点的某个资源分配给 B 节点使用）或**自主调度**
> （例如内存资源可由 UBPRM 在超节点内根据用户的调度策略选择借出节点），根据一定的调度策略选择出
> 对应的资源，并**调用 UBFM 将资源配置给对应的节点**。
> **UBPRM 由用户自行实现，UB Service Core 提供的 UBS Engine 为其中一种实现。**」

**两条结论，都直接影响怎么读本仓其它 UB 卡：**

1. **分工是「谁决定」对「谁配置」**：UBPRM 出策略并选资源，**真正把资源配下去的是 UBFM**。
   本仓多张卡里「UBPRM 把内存迁移到其他节点」「UBPRM 把池化设备注册给虚拟机」这类表述，
   落到配置动作时都要经过 UBFM。
2. **UBPRM 是一个角色，不是一个随 OS 交付的进程**。「由用户自行实现」意味着：
   **不要据本仓任何卡断言某台机器上「有 UBPRM」**。`UBS Engine` 是官方给出的一种实现，不是唯一实现。

## 二、术语表给的展开（OS 参考设计第 57 页）

| 缩写 | 原文展开 |
|---|---|
| `UBFM` | 灵衢互联结构管理器（**UnifiedBus Fabric Manager**） |
| `UBPRM` | 灵衢池化资源管理（**UB Pooled Resource Manager**） |
| `UBMM` | 灵衢内存管理（UnifiedBus Memory Management） |
| `UBRT` | UB 设备根表（UB Root Table） |
| `UBPU` | UB 处理单元（UB Processing Unit） |
| `UBS Engine` | 灵衢系统高阶集群引擎服务（**UB Service Core Engine**） |

## 三、管理运维参考设计用的是另一套词

该文档的术语段（原文）：

- 「**PoDManager**（PoD 管理软件）：PoD 形态基于灵衢的超节点的**框级统一运维管理软件**，
  为客户提供框级配置、部署、升级和监控的能力与接口。」
- 「**UnifiedBus Management**（灵衢总线管理软件）：灵衢总线的**管控面软件，简称 UBM**，
  为总线互联系统提供 **Entity 资源、总线网络层管控服务**及管理运维功能。」
- 「**UB Service Core（UBS Engine）**：基于灵衢的超节点的**控制引擎，负责池化资源管理与灵活调度**；
  提供简化易用、生态兼容的**北向资源管理与控制 API**，实现灵衢可定义计算的广泛使能。」

## 四、两份文档的控制面词汇几乎不重叠（实测，词边界计数）

| 词 | OS 参考设计 | 管理运维参考设计 |
|---|---|---|
| `UBFM` | 6 | **0** |
| `UBPRM` | 31 | **0** |
| `UBM` | **0** | 38 |
| `UBMM` | 6 | 0 |
| `UBMD` | 2 | **0** |
| `PoDManager` | **0** | 16 |
| `MindCluster` | **0** | 14 |
| `UBS Engine` | 2 | 7 |
| `BMC` | 1 | 54 |

**唯一的桥是 `UBS Engine`**，而且两边的描述**互相吻合**：OS 侧说它是 UBPRM 的一种实现，
管理侧说它是「负责池化资源管理与灵活调度」的控制引擎。**这是把抽象的 UBPRM 落到具体软件的唯一入口。**

**没有落下的那个问题**：`UBM`（UnifiedBus Management）与 `UBFM`（UnifiedBus Fabric Manager）
是不是同一个东西？UBM 的职责「Entity 资源、总线网络层管控」与 UBFM 在 OS 参考设计里的位置
（UBPRM「调用 UBFM 将资源配置给对应的节点」；Home 与 User 之间「需要 UBFM 配置正确的路由信息」）
**在描述上重叠**，但**两份文档都没有把它们等同起来，也都没有同时出现这两个词**。
本仓据此记 **UNKNOWN**，不做等同，也不做区分。

> 计数方法：对两份 PDF 的 `pdftotext` **文本层**全文做词边界匹配（poppler 24.02.0；
> OS 参考设计 sha256 `6297ed0af769a808…`、管理运维参考设计 sha256 `0dc7cc57979b3586…`）。
> 用非词边界会错：OS 文档里 `UBM` 的 8 处粗查命中，**6 处是 `UBMM` 的子串、2 处是 `UBMD` 的子串**
>（图 4-6「用户态创建 UBMD」），`UBM` 自身词边界为 0。

## 五、适用边界与未知

- **本卡只对齐称呼与职责，不给接口**：`UBM`/`PoDManager` 的架构与北向协议在管理运维参考设计
  第 4~6 章（见下方相关卡）。那三章给的是**协议选择、规范版本与能力清单**，
  **不是数据模型**——它们的接口小节共 **8 次**以「……会随对应产品同步提供」收尾（三种措辞：「接口详细说明」5 次、「接口的详细说明」1 次、「该接口说明」2 次），
  所以本仓没有可引的**字段级**来源。`UBS Engine` 的架构在《**灵衢系统高阶服务软件架构参考设计 2.0**》（26 页）第 3 章（见下方相关卡）。
  **命名陷阱**：从文件名 `UB-Service-Core` 直译出的《灵衢服务核心软件架构参考设计》不是该文档的名字，
  **`服务核心` 在三份可引文档里命中均为 0**；
  原文术语表给的中文名是 **灵衢系统高阶服务**（`UB Service Core`，简写 `UBS Core`）。
- **没有任何数值**：没有调度时延、资源粒度、并发上限。
- **UBM ≡ UBFM 与否是 UNKNOWN**（见上），不要在任何一侧替换另一侧的名字。
- **「由用户自行实现」是 OS 参考设计的说法**，不等于某个产品不提供实现；
  它只说明**标准侧不保证**，判断某台机器上有什么要看那台机器的交付清单。

## 相关

- [UB 池化内存的故障爆炸半径：远端内存读写走两条不同通路，节点 Panic 要等 UBPRM 迁移完才继续复位](ub_pooled_memory_and_node_panic_blast_radius.md)——
  那张卡 20 处提到 UBPRM，是本仓最依赖它的一张。**漏读本卡的后果**：把「等 UBPRM 迁移」读成等一个
  随系统交付的服务，而它是用户自行实现的角色，迁移能力取决于实现。
- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  那张卡里 EXPORT/IMPORT 的调用方正是 UBPRM。**漏读的后果**：以为借内存是一个现成命令。
- [UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity](ub_device_management_standalone_vs_cluster.md)——
  那张卡的「UB Entity 分配给计算节点需要 UBPRM 和 UBFM 配合实现」，分工就是本卡第一节的「谁决定/谁配置」。

- [灵衢系统高阶服务 UBS Core 的五个组件，以及 UBS Engine 到底替你挡掉了什么](ubs_core_five_services_and_ubs_engine.md)——
  本卡说 UBS Engine 是两份文档之间唯一的桥，那张卡给出桥这一侧的实际能力与子模块。
  **漏读的后果**：把「UBPRM 由用户自行实现」读成没有可用实现。
