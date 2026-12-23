---
type: Concept
title: UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity
description: 《灵衢使能操作系统参考设计》第 3 章对 UB 设备管理的原文口径。设备管理由 UBus Driver、vfio-ub、ubutils 三个模块组成，UBus Driver 内部再分 ubfi 解析 BIOS 上报的 UBRT 表、ubus 提供枚举与设备创建和热拔插、vendor_ubus 做厂商差异化实现。原文把场景一分为二，这是放置判断的硬边界：单机场景下每台服务器独享连接在主机上的所有 UB 设备；集群场景即超节点形态下，UBus Driver 只负责发现和使能分配给本计算节点的 UB Entity，并支持池化设备接入和移除，而把 UB Entity 分配给计算节点需要 UBPRM 和 UBFM 配合实现。设备枚举靠邻居发现协议、枚举管理消息与配置访问消息完成，内含拓扑扫描、网络地址分配、路由表配置与 EID 分配，这个 EID 就是第 4 章访存凭据里的那个 EID。资源空间因为热插拔必须动态分配与释放，配置空间访问由 Bus Controller 发起、设备响应。用于回答「我的节点上有哪些 UB 设备、谁决定的、单机和超节点下有什么不同」。本卡只给参考设计的机制口径，不给任何时延、带宽或设备数量数值。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T16:52:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- UB 设备管理
- Device Mgmt
- UBus Driver
- ubfi
- ubus
- vendor_ubus
- vfio-ub
- ubutils
- UBRT
- UBRT 表
- Bus Controller
- UB Entity
- UB Entity 分配
- UBPRM
- UBFM
- 单机场景
- 集群场景
- 超节点形态
- 池化设备
- 池化设备接入和移除
- 设备发现
- 设备注册
- 设备枚举
- 邻居发现协议
- 枚举管理消息
- 配置访问消息
- 拓扑扫描
- 网络地址分配
- 路由表配置
- EID 分配
- 设备资源空间
- 配置空间寄存器
- 热插拔
- 热拔插
- 设备直通用户态
- UBPU
- 我这台机器上有哪些 UB 设备
- 谁决定设备分给哪个节点
---

# UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity

来源是《灵衢使能操作系统参考设计》（CC BY 4.0）第 3 章设备管理，第 12~17 页。
来源字节与同目录 sidecar 的 SHA-256 一致。本卡是**参考设计口径**，不是接口规范。

## 一、最该先读的一条：单机和集群是两套不同的设备可见性

原文第 12 页 §3.1 把场景直接一分为二：

> 「1. **单机场景**：单台服务器主机独立工作，**每台服务器独享连接在主机上的所有 UB 设备**，
> 单机上的 UBus Driver 完成所有 UB 设备的枚举发现和使能，配合 vfio-ub 提供 UB 设备直通用户态能力。
> 2. **集群场景**：**超节点形态下 UBus Driver 提供分配给计算节点上的 UB Entity 发现和使能**，
> 并支持**池化设备接入和移除**，配合 vfio-ub 提供 UB 设备直通用户态能力。」

紧跟一条注：「**UB Entity 分配给计算节点需要 UBPRM 和 UBFM 配合实现。**」

**读法**：单机下「本机有哪些设备」由硬件连接决定，节点自己枚举即可；超节点下这件事是**被分配的**，
决定权在 UBPRM/UBFM 这对控制面组件，而且设备可以**在运行中接入和移除**（池化）。
所以「这台机器能用多少 UB 设备」在超节点里不是一个静态的机器属性。

## 二、三个模块，以及 UBus Driver 内部的三分

§3.1 与 §3.2.1（第 12~13 页）：

- **UBus Driver**，内含三块：
  - `ubfi`：「负责解析 BIOS 上报的 UBRT 表、注册平台设备、生成所需的 Bus Controller 等功能」；
  - `ubus`：「基于 Bus Controller 提供 UB 总线的枚举、UB 设备创建、UB 设备管理、错误处理、热拔插、
    中断等和设备相关的基础服务」；
  - `vendor_ubus`：「**厂商差异化实现**，负责和厂商硬件交互」。
- 「**vfio-ub**：提供 UB 设备直通用户态能力」（§3.2.1 的条目；同一短语在 §3.1 的两个场景里各出现一次，
  故引用时连带条目前缀才唯一）。
- **ubutils**：「提供 UB 设备管理的工具，实现 UB 拓扑查询、配置空间查询及配置等功能」。

## 三、九条关键功能里真正会影响判断的几条（§3.2.1，第 13~14 页）

- **UBRT 表是起点**：`ubfi` 解析 BIOS 上报的 UBRT 信息表，表中「记录了 SoC 上与 UB 组件相关的信息，
  包括寄存器地址、与中断控制器、**UMMU** 的关联关系、可供 UB 分配使用的系统资源等信息」；
  OS 据此创建并注册 Bus Controller、UMMU 等设备节点，扫描 Bus Controller port，完成 UB Entity 枚举，
  建立拓扑关系。
- **枚举的判据是「无重复无遗漏」**，手段是「**邻居发现协议、枚举管理消息和配置访问消息**」，
  内容包括「拓扑扫描、网络地址分配、路由表配置、**EID 分配**以及将扫描到的 UB Entity 进行初始化后
  注册到 UB 总线上进行统一管理」。
  **这就是第 4 章访存凭据 `{EID，TokenID，UBA}` 里 EID 的来处**：它是枚举期分配的，不是访存时现取的。
- **资源空间必须动态**：CPU 给 UB 子系统划一段地址窗口，总线驱动管理它，「在 UB Entity 使能时分配
  设备所需的资源空间，并在设备移除时释放。**由于 UB 设备支持热插拔**，UB Entity 是用户使用过程中
  按需使能创建，因此需支持动态的资源分配和释放」。
- **配置空间访问有明确的方向**：「**Bus Controller 是配置访问消息的发起者，设备是消息的响应者**。
  Bus Controller 自身也有配置空间寄存器，Bus Controller 自身既是消息的发起者，也是消息的响应者。」
  访问经由 Bus Controller 提供的软硬件接口（**Message Queue**）完成。
- **公共服务挂在总线上**：总线设备驱动框架除了给 UB Entity 提供统一抽象，还做「UB 服务管理，
  提供 UB 组件的公共服务注册/注销接口，如 **RAS、热插拔**等」。
- **中断是消息中断机制**；**Port 管理**支持 Port 建链与邻居设备查询配置，「查询与配置操作可以由
  驱动软件或用户发起」；**错误检测和上报**遵《灵衢基础规范 2.0》定义的机制。
- **用户侧入口**：「用户通过 `lsub`/`setub` 工具……查看 UB 组网拓扑、设备配置空间以及改写指定设备
  配置空间。通过 sysfs 将内核 UB 子系统的信息呈现给用户态，并且**针对部分模块开放写权限使得用户
  可以触发内核执行相关任务**。」

## 四、图 3-1 给出的分面与归属（【看图所得】，第 12 页渲染后逐字读）

`pdftotext` 抽不到图内文字，故渲染该页。图 3-1「灵衢设备管理架构」给出正文没写的四件事：

1. **图例把箭头分成控制面（红）与数据面（蓝）两种**。`ubutils` 从用户态一路红线下到 `UBus Driver`，
   而厂商的 `UB Entity driver` 有一条**蓝线直达硬件 UB Entity**，控制面才回到 `UB Device Mgmt`。
   **管理走总线驱动，数据不走**——与第 5.4 章 URPC 图 5-6 的控制/数据分面是同一种画法。
2. **UB 与 PCI 是并列的两条总线**，不是上下层：图里 `PCI device driver → PCI BUS driver` 与
   `vfio → UBus Driver` 左右并排，`vfio` 框内同时装着 `vfio-pci`（OS 组件）与 `vfio-ub`（UB OS 组件）。
   直通是共用框架加一个 UB 后端。
3. **硬件框是 `UBPU（CPU/GPU/NPU/DPU/SSU/…）`**，框内并列 `UMMU`、`UB Decoder`、`Bus Controller`、
   多个 `UB Entity`。**第 4 章的 Home 侧 UMMU 与 User 侧 UB Decoder，在本章是同一个 UBPU 里的兄弟块。**
4. **颜色归属**：`UBus Driver`、`ubfi`、`ubus`、`vfio-ub`、`ubutils` 是 UB OS Component；
   `vendor_ubus` 与 `UB Entity driver` 是 Vendor Component。厂商差异点落在这两处，和第 4 章图 4-1 的图例一致：该图里标成 Vendor Component 的只有 `ummu driver` 一个框
   【看图所得，`Vendor Component` 一词在正文中 0 命中】，是同一类归属声明。

## 五、适用边界与未知

- **没有任何数值**：第 3 章没有设备数量上限、端口数、枚举耗时、带宽或时延。
  本卡不能用于容量规划或 MFU 推算。
- **「分配」的策略未写**：UBPRM/UBFM 按什么策略把 UB Entity 分给计算节点、分配粒度、能否动态重分配，
  第 3 章只说「需要 UBPRM 和 UBFM 配合实现」，具体策略是 **UNKNOWN**。
- **池化的边界未写**：「池化设备接入和移除」只出现在集群场景这一句里，池化范围是否等于一个超节点、
  能否跨超节点，本章没有写。不要据「没写限制」反推可以跨。
- **错误机制的细节在签协议门后**：§3.2.1 第 8 条把故障错误检测/纠正/上报归于《灵衢基础规范 2.0》。
  该文档许可协议 §4.2 禁止摘引用于制定其他标准，本仓**永不可据它立卡**，故这些机制的具体定义是
  UNKNOWN，不是「没有」。
- **参考设计不是产品能力声明**：不要据本卡断言某台机器上 `vfio-ub` 可用或支持热插拔。
- **未读**：图 3-2（UB 设备驱动模型）本卡未渲染；图 3-3/3-4/3-5 的图内细节记在驱动模型卡里。

## 相关

- [UB 设备驱动模型与服务模型：ub_bus_type / ub_entity / ub_driver 与 probe、remove 调用序](ub_device_driver_and_service_model.md)——
  本卡说「设备从哪来、归谁管」，那张说「驱动怎么接上去、按什么顺序调用」。
  **漏读的后果**：知道设备是被分配的，却不知道 `ub_set_hostinfo` 要先设 EID 才能 enable。
- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  本卡枚举期分配的 **EID** 正是那张卡访存凭据的第一个字段，UMMU 与 UB Decoder 也是同一个 UBPU 里的块。
  **漏读的后果**：把 EID 当成访存时才产生的标识，或把 UMMU 当成独立于设备枚举的东西。
- [灵衢开源实现地图：哪段代码在哪个仓](unified_bus_open_source_implementation_map.md)——
  本卡给契约，那张给 `drivers/ub/ubfi/`、`ubus/` 与 `ubutils`/`ubctl` 仓的落点。
  **漏读的后果**：想去读实现时找不到代码，或把仓名当成契约。
