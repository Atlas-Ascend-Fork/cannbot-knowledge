---
type: Concept
title: UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态
description: 《灵衢使能操作系统参考设计》第 4 章对 UB 内存访问的原文口径。现有总线是 Host-Device 模型，Host 访问 Device、Device 访问 Host、Device 访问 Device 三类路径各有单独实现；UB 按一次访存的发起流程把节点分成 User 与 Home，User 用同步 Load/Store 或异步 DMA 访问 Home 侧内存。Home 侧把本地内存注册到 UMMU 生成访存凭据多元组 EID TokenID UBA，并提供四类导出接口 USVA、KSVA、DMA、EXPORT；User 侧要么用凭据发异步 DMA（传统 DMA 引擎或 URMA 引擎），要么调 IMPORT 把凭据配到 UB Decoder 硬件后直接 Load/Store。IMPORT 有两种上线形态，上线成本地 OS 的 NUMA node 用 malloc 申请，或上线成 char device 用 mmap 映射。硬件两侧不对称：Home 侧是 UMMU，User 侧是 UB Decoder，两者之间还需要 UBFM 配好路由。图 4-1 另给出正文没写的调用分工，EXPORT 与 IMPORT 由 UBPRM 调用而不是应用，应用在 User 侧走的是 glibc。用于回答「别的节点的内存怎么变成我这边能用的内存、我的代码实际调什么、谁来发起」。本卡只给参考设计的接口契约与调用分工，不给任何时延、带宽或吞吐数值，第 4 章全章没有。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T16:24:00Z'
updated_at: '2026-11-15T16:56:00Z'
platforms: [a3, "950"]
aliases:
- UBMM
- UBMM 软件架构
- Home 侧
- User 侧
- 访存目的方
- 访存发起方
- 访存凭据
- 访存凭据多元组
- EID TokenID UBA
- TokenID
- TokenValue
- UBA
- EID
- USVA
- User Shared Virtual Address
- KSVA
- Kernel Shared Virtual Address
- EXPORT 接口
- IMPORT 接口
- obmm_export
- obmm_import
- libobmm
- OBMM
- libummu
- ummu-core
- ummu driver
- ummu_allocate_tid
- ummu_grant
- UBMD
- UB Decoder
- UB Decoder driver
- UBFM
- UBPRM
- 内存借用
- 内存拆借
- 远端内存上线
- 上线到 NUMA node
- 上线到 char device
- mem desc
- memid
- 远端内存怎么用
- 别的节点的内存怎么用
- ummu_tid_root
---

# UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态

来源是《灵衢使能操作系统参考设计》（UB Software Reference Design for OS 2.0，CC BY 4.0）第 4 章
内存管理，第 18~24 页。来源字节与同目录 sidecar 的 SHA-256 一致。本卡是**参考设计口径**，
不是接口规范：没有函数签名、参数类型、返回值和错误码。

## 一、模型：不是三类路径，是 User 与 Home 两个角色

原文第 18 页：

> 「现有总线采用 Host-Device 模型，以 Host（CPU）为中心，Host 管理每一个 Device。在这个模型之下，
> Host 访问 Device 内存、Device 访问 Host 内存、Device 访问 Device 内存共三类访存路径有单独实现。
> UB 统一上述访存模型，根据一个访存发起流程将相关的节点分为 User 和 Home，User 可以通过同步
> （Load/Store）或者异步（DMA）的方式访问 Home 侧内存资源。」

**要点是角色由流程定，不由硬件身份定**：同一个节点在一次访存里是 Home，在另一次里可以是 User。
把 Home/User 读成「主机/设备」会直接读错后面的接口分工。

## 二、Home 侧：注册到 UMMU，生成凭据，四类导出接口

原文第 19 页：「在《灵衢基础规范 2.0》中，访存目的方需要将本地的内存资源，注册到 UMMU，
并生成访存凭据多元组{EID，TokenID，UBA}。OS 提供四类接口完成上述操作」：

| 接口 | 原文口径 | 态 |
|---|---|---|
| USVA（User Shared Virtual Address） | 「用户态进程将进程指定的 VA 地址段导出给其他设备或者节点使用」，并「增加额外的权限表限制，设备仅能访问指定的用户态 VA 地址段」 | 用户态 |
| KSVA（Kernel Shared Virtual Address） | 「内核态将内核中的指定 VA 地址段导出给其他设备或者节点使用」，同样有权限表限制 | 内核态 |
| DMA | 「内核态将指定的物理内存映射为 UBA，导出给其他设备或者节点使用」 | 内核态 |
| EXPORT | 「从本地导出指定大小的内存资源供其他设备或者节点导入后使用」 | 与 IMPORT 配对 |

**凭据不是一个固定的三元组**，这点容易被抹平：

- 注册与 USVA 场景是三元组 `{EID，TokenID，UBA}`；§4.3.4 USVA 还写明「**该场景下 UBA 等于 VA**」。
- §4.3.3 KSVA 把内存交给设备时是**四元组**：「将{EID，TokenID，UBA，TokenValue}信息配置给设备使用」。

用户态自己组装凭据的步骤在第 24 页图 4-6 下方（正文条目，非图内文字）：
`ummu_allocate_tid` 申请 TokenID → `ummu_grant` 把进程虚拟地址授权给该 TokenID（**该步骤可以重复多次**）
→ 取本节点 EID → 生成完整 `{EID，TokenID，UBA}` 供其他节点或设备使用。

## 三、User 侧：异步走引擎，同步走 UB Decoder

原文第 19 页，访存发起方两种方式：

- **异步访问**：「使用 Home 侧提供的访存凭据多元组通过传统 DMA 引擎或 **URMA 引擎**发起异步的 DMA 操作。」
- **Load/Store 同步访问**：「调用 IMPORT 接口将访存凭据多元组配置到 **UB Decoder 硬件**中，配置完成后，
  对于指定物理地址的 Load/Store 访存请求会经过 UB 总线完成对 Home 侧的访问请求。」

IMPORT 以 EXPORT 导出的内存为入参，**支持两种上线和使用方式**：

1. 「将内存上线到本地 OS 的 NUMA node」，用户态进程用标准内存接口申请使用（原文举例 glibc/jemalloc 的 malloc/free）。
2. 「将内存上线到 char device」，用户态进程直接 mmap 映射后使用。

第 20 页内存借用流程补了具体接口与各方分工：Home 侧 `obmm_export` 生成 mem desc 里的 UBA 与 TokenID，
`{dest EID，UBA，TokenID}` 描述出借信息；UBPRM 填 `{src EID，scna，dcna}` 及各 vendor 私有信息；
User 侧 `obmm_import` 把 mem desc 导入 OS；随后按上线形态分叉——NUMA node 用
`malloc`/`mbind`/`numa_alloc_onnode`/`move_pages`，char device 用 `mmap`。

## 四、图 4-1 给出的调用分工（【看图所得】，第 18 页）

`pdftotext` 抽不到图内文字，故渲染该页逐字读。图 4-1「UBMM 软件架构」给出三件正文没有写的事：

1. **EXPORT API 与 IMPORT API 的调用方是 `UBPRM`，不是 APP。** Home 侧 `APP` 连的是 `USVA API → libummu`，
   `UBPRM` 连的是 `EXPORT API → libobmm`；User 侧 `UBPRM` 连 `IMPORT API → libobmm`，而 `APP` 走的是
   `glibc → char device（remote）/ NUMA node（remote）`。这与 §4.3.1 正文「内存借用流程需要由 UBPRM
   进行决策」是同一件事的两种画法：**借内存是资源管理面的动作，应用面只看见一块普通内存。**
2. **整张图里唯一标为 Vendor Component 的是 `ummu driver`**（图例四色：OS Component / UB OS Component /
   Vendor Component / Other component）。也就是说这一层的厂商差异点集中在 UMMU 硬件驱动，其余均为 OS 或 UB OS 组件。
3. **两侧硬件不对称**：Home 侧内核态是 `ummu-core → ummu driver`（旁边是 `iommu`），硬件是 `UMMU`；
   User 侧内核态是 `OBMM → UB Decoder driver`（旁边是 `pfn mapping`、`NUMA remote → NUMA`），硬件是 `UB Decoder`。

正文第 19 页的注与此一致并加了第三方：「ummu driver 和 UB Decoder driver 分别用于配置 Home 侧和 User 侧的
数据通路，同时 Home 和 User 之间的链路需要 **UBFM** 配置正确的路由信息才可确保联通。」
**所以一条可用的借用链路需要三方都配好：Home 的 ummu driver、User 的 UB Decoder driver、以及 UBFM 的路由。**

## 五、维测入口（第 24 页，§4.4）

继承 Linux 的 `ftrace`、`kprobe`，另新增 sysfs：

- 每个创建的 TokenID 在 `/sys/devices/platform/ummu_tid_root` 与 `/sys/devices/platform/ubmem_tid_root` 下有独立目录；
- 每个创建的 `memid` 在 `/sys/devices/obmm` 下有独立目录。

## 六、适用边界与未知

- **没有任何性能数值**：第 4 章全章没有 Gbps / GB/s / TB/s / 时延数值。远近端的代价差只有方向性结论，
  见「相关」里的内存借用卡；**本卡不能用来估算跨节点访存代价，更不能用来算 MFU。**
- **更深的凭据语义在签协议门后**：原文把凭据的定义归于《灵衢基础规范 2.0》。那份文档的许可协议
  §4.2 禁止摘引用于制定其他标准，本仓**永远不能以它为来源**。因此 EID/TokenID/UBA 的取值、长度、
  权限表结构、失败码在本仓是 **UNKNOWN**，不是「没有」。
- **本卡是参考设计，不是某台机器的能力声明**：第 4 章描述的是 OS 侧软件架构，不保证某颗芯片或某个
  版本已交付 USVA/KSVA/EXPORT 全部四类接口。
- **未读**：图 4-2、图 4-4、图 4-5、图 4-6 的图内文字本卡未渲染（这四张的步骤正文已逐条给出，
  故未展开看图）；§4.5 UBTurbo 不在本卡范围。

## 相关

- [UB 跨节点内存借用与远近端非对称：同一个 UB 域内可用，但不等价](ub_cross_node_memory_borrowing_and_locality.md)——
  本卡说「怎么接上」，那张说「接上之后代价不等价」。只读本卡会把「能上线成 NUMA node」读成「和本地内存一样」，
  进而把时延敏感的热数据放到远端。
- [UB 共享内存的 OWNERSHIP 软件一致性契约：三态、两操作，代价由放弃权限的一方付](ub_shared_memory_ownership_software_coherence.md)——
  本卡的 EXPORT/IMPORT 只解决「看得见」，多个 User 同时读写还要那张卡的状态机。不读它会在无硬件缓存一致性的
  节点间写出静默的数据不一致。
- [URMA 编程模型：Jetty、Segment、单双边与原子操作、完成记录](urma_programming_model_jetty_segment_completion.md)——
  本卡 User 侧的「异步访问」原文点名可由 **URMA 引擎**发起；要落到实际的发送/接收/完成资源，接那张卡。
- [UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity](ub_device_management_standalone_vs_cluster.md)——
  本卡凭据里的 **EID** 是第 3 章**设备枚举期**分配的（与拓扑扫描、网络地址、路由表同批），不是访存时现取的；
  同一张图里 UMMU 与 UB Decoder 也都是 UBPU 内的块。不读它会把 EID 当成访存层自有的标识。
