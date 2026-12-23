---
type: Concept
title: UB 虚拟化：UB Entity 直通给虚拟机，模拟只在控制面，设备从池化设备池按 BusInstance 分配
description: 《灵衢使能操作系统参考设计》第 6 章虚拟化的原文口径。动机是传统每服务器固定网卡带宽的三个问题：闲时利用率低、忙时不够用、服务器间压力不均衡；UB 的做法是把网卡与 DPU 资源池化，各服务器按实际负载动态申请，并把 UB Entity 作为相对隔离的功能单元直通给虚拟机以达到设备原生性能。架构八个组件分别是 libvirt 里的 UB_MGR、qemu 里的 vUMMU 与 vBusController 与 vUBDev、edk2 侧的 UB Firmware、内核的 vfio-ub 与 KVM 的 USI 中断重映射、以及 vfio-type1 与 iommufd。图 6-5 显示模拟只承担控制面通道，资源空间访问、USI 中断流与 DMA 流三条都从 GuestOS 直达 UBPU 硬件。使用流程是 UBPRM 把池化设备注册给虚拟机并在 Host 上创建 BusInstance，lsub -b 或 cat /sys/bus/ub/instance 可查，dynamic 类型的 BusInstance 才是为虚拟机创建的。XML 分三段配置 Bus Controller、UMMU 与 hostdev 直通设备，其中 ports num 决定端口数，因 UBus Driver 的 port index 是 8bit 故最大 256，不配时默认 128；另因 UMMU 权限表的内存连续性要求，虚拟机必须配置大页。维测走 qemu hmp 的 info ub。用于回答「虚拟机怎么拿到 UB 设备、要配什么、一台虚拟机最多能挂多少个」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T17:38:00Z'
updated_at: '2026-12-11T09:45:00Z'
platforms: [a3, "950"]
aliases:
- UB 虚拟化
- 虚拟化
- 设备直通
- UB 设备直通
- passthrough
- UB Entity 直通
- UE
- BusInstance
- Static_Server
- Dynamic_Server
- /sys/bus/ub/instance
- lsub -b
- UB_MGR
- vUMMU
- vBusController
- vUBDev
- vfio-ub
- vfio-type1
- iommufd
- USI 中断
- USI 中断重映射
- KVM
- qemu
- libvirt
- hostdev
- controller type ub
- ports num
- 256 个 port
- 默认 128
- 大页
- hugepages
- UMMU 权限表 内存连续性
- stage1 页表
- GVA GPA
- info ub
- qemu-monitor-command
- hmp
- 设备池化
- 网卡池化
- DPU 池化
- 带宽超分
- UERS
- cfg space
- 每个 Bus Controller 最多支持多少 port
---

# UB 虚拟化：UB Entity 直通给虚拟机，模拟只在控制面，设备从池化设备池按 BusInstance 分配

来源是《灵衢使能操作系统参考设计》（CC BY 4.0）第 6 章虚拟化，第 40~47 页。
来源字节与同目录 sidecar 的 SHA-256 一致。本章范围是「UB 总线、UB Entity、Bus Controller 以及 UMMU 的虚拟化实现」。

## 一、动机：原文点名的是固定网卡带宽的三个问题（§6.1，第 40~41 页）

原文先批评传统架构（每台服务器通过插在其上的网卡连到 TOR，最大带宽固定），列出三条：

- **闲时带宽利用率低**：按理论最大带宽评估部署，实际大部分时间在低位，「大量预留带宽资源的浪费」；
  公有云厂商一般「通过虚拟化等技术以**带宽超分售卖**的形式」提升利用率。
- **忙时带宽不够用**：高峰期带宽压力提升，「特别是在使用了带宽超分售卖的情况下，
  **所有虚拟机的总承诺带宽超过服务器自身网卡能提供的最大带宽**」。
- **服务器间带宽压力不均衡**：每台服务器网卡带宽固定、负载不同，「**无法给业务提供一个统一的网络服务质量**」。

UB 的答案是池化：「通过将网卡、DPU 设备资源**池化**……所有服务器通过共用设备池里的网卡资源，
可以根据服务器实际的网络负载情况**动态申请**使用相对应的网卡资源」。
而虚拟化这一层的做法是：「**UE（UB Entity）作为一个 UB 设备相对隔离的功能单元**，
UB 虚拟化的功能同样支持通过**直通**的方式将其直接分配给虚拟机使用，以达到**设备原生的性能**，
UB 设备虚拟化在传统的硬件辅助 IO 虚拟化之上**扩展对池化 UB 设备的直通访问**」。

> 本章是全仓首次出现缩写 **UE = UB Entity**（原文此处给出）。

## 二、八个组件（§6.2 图 6-5 的图例条目，第 43 页正文）

| # | 组件 | 原文职责 |
|---|---|---|
| ① | `UB_MGR` | 「支持通过 **libvirt xml** 配置文件创建、管理 UB 虚拟机」 |
| ② | `vUMMU` | 「为虚拟机提供 UMMU 模拟，支持 ummu driver 建立 **stage1 页表(GVA->GPA)**，将页表地址同步到物理 UMMU」 |
| ③ | `vBusController` | 「为虚拟机模拟 Bus Controller，提供虚拟 UB 总线入口」，虚拟机内 UB 总线驱动据此完成拓扑扫描发现及访问配置 |
| ④ | `vUBDev` | 「为虚拟机模拟 UB 设备模型，提供完整的 UB 配置空间、资源空间、虚拟拓扑等，完成资源空间映射」 |
| ⑤ | `UB Firmware` | 把 Bus Controller 信息、UMMU 信息、可控分配的 UB 资源及与 UMMU/中断控制器的映射关系**上报给 GuestOS** |
| ⑥ | `vfio-ub` | 「提供用户态设备管理功能，支持把 UB 设备暴露给用户态 **qemu** 使用」 |
| ⑦ | `KVM` | 「**USI 中断重映射**, 提供虚拟 USI 中断注入或者中断透传」 |
| ⑧ | `vfio-type1/iommufd` | 「提供用户空间管理 I/O 页表的 API，供虚拟化完成 UMMU 页表的配置」 |

## 三、图 6-5 把「模拟」和「直通」的分界画了出来（【看图所得】，第 42 页渲染后逐字读）

图例给了**五种流**：资源空间访问（红虚）、USI 中断流（绿虚）、DMA 流（蓝虚）、虚机管理接口（黄）、
控制面通道（红实）、DMA 映射控制（蓝实）。据此读出正文没有明说的三件事：

1. **三条红虚/绿虚/蓝虚线都从 GuestOS 直穿到最底下的 `UBPU` 硬件框**，中途不经过 qemu；
   而 qemu 里的 `vUMMU`/`vBusController`/`vUBDev` 只挂在**控制面通道**上。
   **即模拟只承担控制面，资源空间访问、中断与 DMA 都是直通的**——这正是「设备原生的性能」的实现方式。
2. **管理员/云平台只有一个入口**：经「虚机管理接口」进 `libvirt` 的 `UB_MGR`，不直接碰下面任何一层。
3. **颜色归属**：Vendor Component（黄）恰好是三个驱动——GuestOS 里的 `UB Entity driver`、`ummu driver`、
   `UBus driver`，以及 HostOS 内核态的 `ummu driver`；`busInstance` 是内核态的 UB OS 组件。
   硬件框 `UBPU` 内除 `UMMU`/`UB Decoder`/`Bus Controller` 外，还并列 `cfg space0/1` 与 `UERS0/1/2`
   ——正是 `vUBDev` 要模拟的那套配置空间与资源空间。

另记一处原文笔误：图 6-4 里总线名印作 **`UnfiedBus`**（少一个 `i`），正文与其余各图均为 `UnifiedBus`。

## 四、使用流程：先有 BusInstance，再谈直通（§6.3，第 43~45 页）

「**UBPRM 将池化设备资源注册到要创建的虚拟机**，该过程会为虚拟机在 Host 上创建出 **BusInstance**，
并完成设备注册。」之后在 Host 上用 `lsub` 列设备、用 `lsub -b` 或 `cat /sys/bus/ub/instance` 列 BusInstance：

```
# lsub -b
BusInstance show format: guid type eid upi
00e0fc-0-0-a000-0000-0000000001 Static_Server  00002 7fff
00e0fc-0-0-a000-0000-0000000012 Dynamic_Server 00007 7fff
```

**「dynamic 类型的 BusInstance 是为虚拟机创建的 BusInstance」**——静态那条是服务器自己的。
设备绑在哪个 BusInstance 上，查 `cat /sys/bus/ub/devices/<id>/instance`。

XML 三段（libvirt 对标签做了扩展）：

1. **Bus Controller**：`<controller type='ub'><ports num='10'/><source><businstance guid='…'/></source></controller>`。
   「要使用 UB 设备，虚拟机**必须要支持 UB 总线**，所以需要提供 Bus Controller」。
   `businstance guid` 取的是 **UBFM 为虚拟机创建的 dynamic 类型 BusInstance 的 guid**。
2. **UMMU**：`<iommufds>1</iommufds>` 加 `<devices><iommu model='ummu'></iommu></devices>`。
3. **直通设备**：`<hostdev mode='subsystem' type='ub' iommufd='1'><driver name='vfio'/><source>
   <address guid="…"/></source></hostdev>`；该 guid 是 Host 上物理 UB 设备的 guid，
   可在 `/sys/bus/ub/devices/<id>/guid` 读到。

**两条硬约束，是本章仅有的两个可用数字与唯一的强制项：**

- **端口上限**：「`ports num` 为 Bus Controller 配置支持的最大端口数量，**每个 UB 设备需占用一个 port**，
  因 UBus Driver 目前 port index 为 **8bit**，所以目前 Bus Controller **最大支持 256 个 port**，
  该参数支持自动配置，**不配 `ports` 标签的时候，默认为 128**。」
  —— 该上限是**每个 Bus Controller** 的 port 数（每个 UB 设备占一个 port），原文未给出一台虚拟机
  可挂载的 Bus Controller 数量，因此**不能直接等同于整台虚拟机的 UB 设备数上限**。
- **大页是必须的**：「**因为 UMMU 权限表的内存连续性要求，虚拟机还必须配置使用大页**」，
  示例是 `<page size='2048' unit='KiB'/>`。这不是调优建议，是前置条件。

「配置完成后，后续虚拟机启动流程和传统虚拟机无异。」

## 五、维测（§6.4，第 45~47 页）

qemu 新增了一组 **hmp** 调试命令，经 libvirt 调用：`virsh qemu-monitor-command <domain> --hmp <cmd>`。

- `info ub`：列出该虚拟机 UB 总线上所有 UB 设备的简略信息，列为
  `ID / Name / Bus / Eid / CNA / UeIdx / Guid / Type / PortNum`。
- `info ub [id]`：查指定 ID 设备的详细信息，字段含 `dev_type`、`cluster_mode`、`fm_deployment`、
  `config`、`config_size`、`name` 等。

## 六、适用边界与未知

- **除端口上限与大页页大小外没有任何数值**：没有带宽、时延、直通开销、单机虚拟机数上限。
  「设备原生的性能」是定性表述，**本章没有给出任何性能测量**，不能据此推算直通开销为零。
- **池化范围未写**：§6.1 说「所有服务器通过共用设备池」，但**设备池的边界是否等于一个超节点、
  能否跨超节点，本章没有写**，记 UNKNOWN；不要据「没写限制」反推可以跨。
  设备分配本身的控制面在第 3 章（UBPRM/UBFM），见「相关」。
- **热迁移未提**：全章没有出现虚拟机热迁移；直通设备与热迁移的关系是 **UNKNOWN**，不是「支持」。
- **XML 是示例不是 schema**：原文给的是「最简配置」，标签全集、取值范围、校验规则均未给。
- **参考设计不是产品能力声明**：不要据本卡断言某台机器上 `vfio-ub` 或 `UB_MGR` 已部署。
- **未读**：图 6-1（设备虚拟化主流技术）、图 6-2、图 6-3 的图内文字本卡未渲染，图内细节仍 UNKNOWN。

## 相关

- [UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity](ub_device_management_standalone_vs_cluster.md)——
  本卡的「池化设备池」正是那张卡里集群场景的「池化设备接入和移除」，分配同样要 UBPRM 与 UBFM 配合。
  **漏读的后果**：以为虚拟机直通是本机行为，而设备可能根本不在本机、且运行中可被收回。
- [UB 设备驱动模型与服务模型：ub_bus_type / ub_entity / ub_driver 与 probe、remove 的调用序](ub_device_driver_and_service_model.md)——
  本卡查 BusInstance 用的 `/sys/bus/ub/instance` 与设备号形态，出处是那张卡的设备树。
  **漏读的后果**：把 `lsub` 输出里的短设备号当成 PCI BDF 去解析。
- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  本卡的 `vUMMU` 模拟的是那张卡 Home 侧的 UMMU，大页要求也来自 UMMU 权限表。
  **漏读的后果**：不知道「UMMU 权限表」是什么，就会把强制大页当成普通性能调优而省掉。
