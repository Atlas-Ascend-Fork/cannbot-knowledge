---
type: Concept
title: 灵衢总线管理软件 UBM：智算跑在专用处理器、通算跑在 HostOS，UB 域内的 CNA 与 EID 由它分配回收
description: 《灵衢管理运维软件架构与接口参考设计》第 4 章给出 UBM 的参考架构与职责。关键放置事实是智算产品的 UBM 运行在服务器主板、PoD 计算板、总线交换板、总线交换设备的专用处理器中，通算产品的 UBM 运行在 HostOS 中，而两种场景的软件架构相同。四块职责是总线 Fabric 使能（拓扑管理支持 UB MESH 与 CLOS、互联地址管理负责对 UB 域内 UBPU 的 CNA 与 EID 地址分配及回收、CNA 路由管理）、总线资源管理（规划配置 UBPU 与 Entity 资源及 UB Memory 转发能力，提供 URMA 建链服务和虚拟机 UB 总线资源服务）、总线业务 SLA 管理（拥塞避免、VL 管理、信用证管理，按 SL 区分服务）、运维管理（故障定界、性能监测、Telemetry 主动推送）。图 4-1 的北向接口行比正文多一个 Syslog。本章只给协议与能力，接口字段随产品提供，全章没有任何数值。用于回答「总线这一层谁在管、EID 和 CNA 从哪来、UBM 装在哪台机器上」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Mgmt-OM-SW-Arch-and-IF-RD-2.0-zh.pdf/2.0.0
  role: primary
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: supporting
created_at: '2026-11-15T20:21:58Z'
updated_at: '2026-12-21T06:20:40Z'
platforms: [a3, "950"]
aliases:
- UBM
- UnifiedBus Management
- 灵衢总线管理软件
- 总线管控面
- 总线 Fabric 使能
- 拓扑管理
- UB MESH
- CLOS
- 互联地址管理
- CNA
- CNA 路由
- EID
- EID 分配
- 地址分配回收
- 总线资源管理
- URMA 建链
- URMA 建链服务
- 虚拟机 UB 总线资源服务
- 总线业务 SLA
- VL 管理
- 虚拟通道
- 信用证管理
- SL
- 服务优先级
- 拥塞避免
- 运维管理
- Telemetry
- Netconf
- Restconf
- SNMP Trap
- Syslog
- 租户分区
- 租户分区配置
- 光模块管理
- 转发表
- 网络层转发表
- 专用处理器
- HostOS
- UBM 装在哪
- 谁分配 EID
- UBM 跑在哪里
---

# 灵衢总线管理软件 UBM：智算跑在专用处理器、通算跑在 HostOS，UB 域内的 CNA 与 EID 由它分配回收

来源是《灵衢管理运维软件架构与接口参考设计》（CC BY 4.0，28 页）第 3~4 章（第 3 章为部署形态，第 4 章为 UBM 架构与职责），第 9~21 页（PDF 文件页序）。
来源字节与同目录 sidecar 的 SHA-256 一致。本卡补上本仓多张 UB 卡一直引用却没有定义的**总线管控面**那一半。

## 一、先记这条放置事实：UBM 不一定在你的 HostOS 里

§4.1 原文：

> 「智算产品的 UBM 运行在服务器主板、PoD 计算板、总线交换板、总线交换设备的**专用处理器**中；
> **通算产品的 UBM 运行在 HostOS 中**。」

**同一个 UBM，两种场景装在完全不同的地方**，而 §4.2 又写明「UBM 面向智算和通算场景提供了**相同的
软件架构**」。所以**架构相同、宿主不同**：

- **智算**：UBM 在板上的专用处理器里，你的 HostOS 里没有它；原文没有给 UBM 贴「带外」归属标签；
- **通算**：UBM 就在 HostOS 里，和业务同机。

**对外接口与北向归属要按部署形态分开读（§3 应用场景，第 9~18 页）**：

- **智算 / PoD 形态**（§3.1.1，表 3-1）：柜内 BMC（SMN 板 BMC 除外）和**柜内 UBM 不对外提供接口**，由柜内 PoDManager 统一对外提供；柜内硬件带外管理对接 PoDManager 北向（路径①），柜外交换设备管理才直接对接 UBM 北向（路径④）。
- **智算 / Server 形态**（§3.1.2，表 3-2）：已规划组件只有 BMC、UBM、MindCluster，没有 PoDManager 统一入口；Server 硬件带外管理对接 BMC 北向（路径①），**Server 灵衢总线管理 & 交换设备管理直接对接 UBM 北向接口（路径②，RESTCONF / NETCONF / SNMP Trap / Telemetry）**，AI 处理器带内监控运维推荐对接 MindCluster 北向（路径④）。
- **通算场景**（§3.2，表 3-3）：UBM、UBS Engine 部署在**带内**，通过 agent 与运维系统和云管系统对接；Server 的灵衢总线管理应通过带内运维系统 Agent 对接 UBM 北向接口（路径②，表列 RESTCONF / SNMP Trap / Telemetry）。

**工程后果**：在智算形态上，不要指望在计算节点的 HostOS 里找到或重启 UBM；但北向归属不能一概而论——Server 形态下 UBM 自己直接提供北向接口，PoD 形态下柜内 UBM 才被 PoDManager 屏蔽、不对外提供接口。三种形态的完整对照见 [灵衢管控运维的三种参考部署形态](ub_management_three_deployment_shapes.md)。

## 二、图 4-1 的北向接口行比正文多一个（【看图所得】）

图 4-1 的 `UBM` 框顶部「北向接口」一行并排五个框：

`Netconf` | `Restconf` | `SNMP Trap` | **`Syslog`** | `Telemetry`

而**正文两处列举北向接口都只有四个**：§4.2 第 5 条「支持通过 Netconf/Restconf/SNMP Trap/Telemetry
北向接口对接运维系统」，§4.4 同样是这四个，§4.4 的四个小节也正好是这四个协议。

**实测**：对全文做 `pdftotext` 后检索 `Syslog`，命中 **0 次**——这个框只存在于图里。
本仓记：**`Syslog` 是图上列出的第五个北向接口，正文无任何说明**，不要据此断言它可用或不可用。

图 4-1 下半部四个并排框是 `总线Fabric使能`、`总线资源管理`、`总线业务SLA使能`、`运维管理`，
与正文第 1~4 条一一对应（第 5 条「北向接口」就是图上那一行）。注意图上写 **SLA 使能**，正文写 **SLA 管理**。

## 三、四块职责，按原文

**1. 总线 Fabric 使能**——「通过对总线 Fabric 拓扑、互联地址及 CNA 路由的管理，自动使能总线互联资源连通能力」：

| 子项 | 原文要点 |
|---|---|
| 拓扑管理 | 支持 **UB MESH、CLOS** 总线拓扑；**动态感知拓扑设备变化/链路变化**；提供拓扑查询和运维接口 |
| 互联地址管理 | 「对 UB 域内的 **UBPU** 的 **CNA&EID** 地址进行**分配及回收**」 |
| CNA 路由管理 | 「负责 UB 域内 **CNA 地址路由生成**、路由策略控制及 CNA 路由生成」 |

**2. 总线资源管理**——「实现对 **UBPU、Entity 资源及 UB Memory** 总线消息转发能力的规划与配置，
提供 **URMA 建链服务**和**虚拟机 UB 总线资源服务**」。

**3. 总线业务 SLA 管理**——「负责总线 Entity 设备与总线网络层的**拥塞避免、VL 管理及信用证管理**等，
为不同 **SL** 类型业务消息提供区分服务和业务质量保证机制」。
术语表：`SL` ＝ 服务优先级（Service Level），`VL` ＝ 虚拟通道（Virtual Lane）。
**这是本仓第一次出现 UB 的流控与分级面**，此前的卡只有数据面与故障面。

**4. 运维管理**——故障定界与性能监测；「支持通过 **Telemetry 主动推送**监控指标」；系统/设备故障实时感知、系统日志、告警通告。

## 四、跨文档接缝：EID 和 CNA 的来处（这条把三张卡接起来）

- 《OS 参考设计》§3.2.1 说设备**枚举期**完成「拓扑扫描、网络地址分配、路由表配置、**EID 分配**」；
- 《OS 参考设计》第 4 章的访存凭据是 `{EID，TokenID，UBA}`；
- **本章说 `CNA&EID` 的分配与回收是 `UBM` 的职责**，而且 CNA 路由由 UBM 生成。

合起来：**访存凭据里那个 EID，不是节点自己取的号，是总线管控面在 UB 域内统一分配、并可回收的地址**。
「可回收」这三个字值得单记——它意味着 EID 不是永久绑定。

**关于 `CNA`，三件事按实测记**：

1. **本文档（管理运维参考设计）9 次命中，但它的附录 A 缩略语表里没有 `CNA`**；
2. **《OS 参考设计》全文只有 1 次命中**，而且不是定义，是 §6 虚拟化里
   `virsh qemu-monitor-command <vm> --hmp info ub` 输出的列名之一
   （`ID / Name / Bus / Eid / CNA / UeIdx / Guid / Type / PortNum`）；
3. **第三份文档给出了展开。**
   《灵衢系统高阶服务软件架构参考设计 2.0》附录 A 写明：
   **`CNA` ＝ 简短网络地址（Compact Network Address）**，**`EID` ＝ UB 实体身份标识（Entity Identifier）**。
   **读法边界**：只读前两份文档会得到「两份可引文档都没有出现」这个否定结论——它在那两份的覆盖范围内成立，
   但一旦把第三份纳入范围就被解除。**否定结论只在它实际覆盖的语料范围内成立，换一份文档就要重验。**

   用法仍然照旧：**每个 UB 设备有一个 CNA，与 EID 并列，由 UBM 分配回收并据此生成路由**。

## 五、URMA 建链与虚拟机 UB 总线：同一件事的两个称呼？UNKNOWN

本章把 **URMA 建链服务**和**虚拟机 UB 总线资源服务**都列为 `UBM` 的职责，§4.3 又把
「**URMA 建链、虚拟机 UB 总线创建**」列为运行态管理场景。

但《OS 参考设计》第 6 章说的是：**UBPRM** 先把池化设备资源注册到要创建的虚拟机、在 Host 上创建出 `BusInstance`。

**两份文档对「虚拟机拿到 UB 总线」这件事给了不同的主语**（UBM / UBPRM），而且**都没有提到对方**。
结合控制面那张卡的分工（UBPRM 出策略、调 UBFM 落配置），最自然的读法是**管控面与资源管理面各描述了一半**，
但**原文没有把它们接起来，本仓记 UNKNOWN**，不要在任何一侧替换另一侧的主语。

## 六、使用场景里值得单记的四条（§4.3）

- **租户分区配置**——全文 `租户` 仅此 **1** 次命中，没有任何展开。**UB 域里存在租户分区这件事是确定的，怎么分、隔离到什么程度是 UNKNOWN。**
- **「动态感知总线网络故障**实时调整转发路径**」——故障面与路由面在 UBM 这里是连着的，和 RAS 卡的事件链是两条不同的路。
- **免配置安装部署**——「支持总线交换板、计算板与总线交换设备的**免配置安装部署**」，升级、固件更新、系统重启也在 UBM 职责内。
- **安全能力**——「管控面接入认证、数字签名和**可信启动**」。

初始化场景另给了一条顺序：识别 UB 域内的 **UBPUs、Switches** → 端侧完成 Entity 资源规划和配置 →
端到端完成 CNA 地址分配 → 「根据分配的 CNA 地址生成**网络层转发表**」。

## 七、适用边界与未知

- **本章不给接口字段。** §4.4 的四个小节（RESTCONF / NETCONF / SNMP trap / Telemetry）
  每一节都以同一句话收尾：「注：支持的 ... 接口详细说明**会随对应产品同步提供**。」
  该句式在全文命中 **8 次**（4.4 的四节、5.4 的三节、6.4 各一次）。
  **即这三章定义的是协议选择、版本与能力清单，不是数据模型。**
- **全章没有任何数值**：没有拓扑规模上限、地址空间大小、路由表容量、采集周期、时延。
- **Syslog 只在图里**（见第二节）；`CNA`/`EID` 的展开**已由第三份文档解除 UNKNOWN**（见第四节），`租户分区`细节仍 UNKNOWN，
  UBM 与 UBFM 是否同一物在上游那张控制面卡里已记 UNKNOWN，本卡不改变该判断。
- SNMP 侧本章只说 **SNMP Trap**（告警上行），**没有说 UBM 支持 SNMP Get/Set**；
  BMC 那一侧才明确写了 Get/Set/Trap。不要把两者混记。

## 相关

- [UB 控制面谁是谁：UBPRM 由用户自行实现、调 UBFM 落配置，而管理参考设计里只有 UBM 和 PoDManager](ub_control_plane_who_is_ubprm_ubfm_ubm.md)——
  那张卡对齐两份文档的称呼并记下 UBM ≡ UBFM 是 UNKNOWN。**漏读的后果**：把本卡的 UBM 当成 OS 文档里的 UBFM，
  在一份文档里用另一份的名字。
- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  那张卡的凭据 `{EID，TokenID，UBA}` 里的 EID，来处就是本卡第四节。**漏读的后果**：以为 EID 是节点本地属性。
- [灵衢管控运维的三种参考部署形态：谁在场、谁对外、走哪条北向接口](ub_management_three_deployment_shapes.md)——
  那张卡给 UBM 在三种形态里的**位置与对外路径**，本卡给它**自己的架构与职责**。
