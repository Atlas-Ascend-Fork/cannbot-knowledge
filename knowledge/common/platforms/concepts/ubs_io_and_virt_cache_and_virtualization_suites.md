---
type: Concept
title: UBS IO 与 UBS Virt：CKPT 与 KV Cache 走的是缓存与直通，而超节点虚机把 KVM 的内存状态同步搬到了跨节点
description: 《灵衢系统高阶服务软件架构参考设计 2.0》第 6、7 章。UBS IO 做全局读写缓存并提供 NPU Direct SSD/SSU，让数据 bypass Memory 直通本地 SSD 或 SSU，其五个模块是应用感知加速、多协议支持 POSIX HDFS block、Cache Daemon、元数据加速与 HBM Direct；四个场景里有两个是大模型相关，训练 CKPT 的保存与预取用于缩短故障恢复时间，推理 KV Cache 通过 HBM 直通本地或远端存储提高访问带宽。UBS Virt 提供 Virt OVS 虚拟网络含多租隔离与 QoS、Virt Optimizer 智算虚拟化加速套件协同 Host Guest Hypervisor 与 CANN 驱动、以及打破单服务器边界的 Virt VM 超大规格虚机；Virt VM 的九个模块里有超节点内 GPA 与 HVA 页表管理、MSIX 与 vGIC 中断转发、UB 链路与 QEMU 状态心跳，以及负责 Host OS 内存状态 share modify pin 同步的分布式内存管理。使用场景明确列出极速热迁移与容器热迁移。全部两章没有任何数值。用于回答「CKPT 与 KV Cache 的 IO 加速怎么做、超节点虚机多了哪些跨节点状态」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Service-Core-SW-Arch-RD-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T22:41:52Z'
updated_at: '2026-11-15T22:41:52Z'
platforms: [a3, "950"]
aliases:
- UBS IO
- 灵衢系统高阶 IO 服务
- UBS Virt
- UB Service Core Virt
- 灵衢系统高阶虚拟化服务
- NPU Direct SSD
- NPU Direct SSU
- HBM Direct
- HBM 直通
- OceanDisk
- 全局读写缓存
- 应用感知加速
- APP-Aware acceleration
- Cache Daemon
- 元数据加速
- Metadata Acceleration
- POSIX
- HDFS
- CKPT
- CKPT 加速
- 检查点
- 故障恢复时间
- KV Cache 加速
- Spark
- Hive
- HPC 小文件
- Virt OVS
- UVS
- Unified Virtual Switch
- Virt Optimizer
- Virt VM
- 超大规格虚机
- 超级虚机
- 超级容器
- 多租隔离
- QoS
- UPI
- vTP
- SIP
- DIP
- vGIC
- MSIX
- GPA
- HVA
- 页表管理
- 分布式内存管理
- Timer Sync
- Heartbeat
- 心跳
- 热迁移
- 极速热迁移
- 容器热迁移
- HDK
- 快速启动
---

# UBS IO 与 UBS Virt：CKPT 与 KV Cache 走的是缓存与直通，而超节点虚机把 KVM 的内存状态同步搬到了跨节点

来源是《灵衢系统高阶服务软件架构参考设计 2.0》（CC BY 4.0，26 页）第 6、7 章，PDF 文件页序 19~25。
来源字节与同目录 sidecar 的 SHA-256 一致。

## 一、UBS IO 是两件事：全局缓存，以及绕开内存的直通

§6.1 原文把主要功能分成两条：

1. 「`UBS IO` 缓存：基于超节点，实现对**应用亲和的全局数据读写缓存**，缩短 IO 的访问路径」；
2. 「**`NPU Direct SSD/SSU`**：**bypass Memory** 上的数据直通到本地 SSD/SSU，**提高本地 DRAM 的带宽利用率**，
   加速 **HBM 到 SSD/SSU** 之间的数据传输效率，提升推理场景性能」。

**第二条的收益口径要读准**：它说的是**提高本地 DRAM 的带宽利用率**——
即把一次 HBM→DRAM→SSD 的搬运变成直通，**省下的是 DRAM 这一跳的带宽占用**，
不是凭空提高 SSD 带宽。模块侧对应的是 `HBM Direct`：「实现 HBM 到存储介质（SSD/SSU）
或存储系统（如 **OceanDisk** 等）的直通访问」。

五个模块（§6.2.2）：`APP-Aware acceleration`（「识别应用的数据访问模式，根据访问模式**提前预取或者淘汰**数据」）、
**多协议支持**（`POSIX`/`HDFS`/`block`）、`Cache Daemon`（缓存介质空间管理、数据访问、**跨节点的数据读取**）、
`Metadata Acceleration`（「基于硬件，如**网卡/DPU** 等加速 IO 元数据的访问」）、`HBM Direct`。

## 二、四个场景里有两个直接对着大模型

§6.3：

- **大模型训练 CKPT 加速**：「通过将 CKPT 的数据缓存到本模块中，可以加速训练中 CKPT 的**保存**性能，
  通过将 CKPT **预取**到本模块中，可以**缩短大模型训练的恢复时间**，提升训练效率」。
  **两个方向是分开的**：写侧加速保存，读侧靠预取缩短恢复——**预取发生在故障之前**，这是它能缩短恢复时间的前提。
- **大模型推理 KV Cache 加速**：「通过将 **HBM 中的数据直通到本地或者远端存储系统**，
  可以提高 KV Cache 的**访问带宽**，从而提升推理的带宽」。
  注意口径是**带宽**，不是时延，也**没有给任何数值**。

另两个是 `Spark/Hive` 存算分离下的数据读取加速，以及 **HPC 小文件**场景。

**和 UBS Comm 的分工要分清**：`HCAL` 管的是 **KV Cache 的跨节点通信**（插件接入 NIXL / Transfer Engine），
`UBS IO` 管的是 **KV Cache 与存储介质之间的搬运**。**两张卡讲的是同一个 KV Cache 的不同段。**

## 三、UBS Virt：三个特性，以及超节点虚机真正新增的东西

§7.1 的核心职能是虚拟化网络使能、**超级虚机与超级容器**的跨节点池化使能、以及 xPU 虚拟化加速套件。
三个关键特性（§7.2.1）：

- **`Virt OVS`**：「使能灵衢网络虚拟化能力，支持高性能虚拟网络、**多租隔离**和 **QoS 控制**」。
  其 `Network Configuration` 模块支持配置「**EID、UPI、TP、优先级**等**事务层和传输层**网络属性」；
  `UVS（Unified Virtual Switch）` 负责「虚拟网络 **TP 层协商建链**」；
  `Table Management` 持久化 **SIP、DIP、vTP** 表项，「保障组件**重启/故障时信息恢复**」。
- **`Virt Optimizer`**：智算场景的加速套件与调优工具，「协同 **Host、Guest、Hypervisor、CANN 驱动**等多模块」；
  其 Agent 做 Host/Guest 自动化探测调优，「Guest 内 **HDK 虚拟化驱动**与 Hypervisor 协同加速」。
- **`Virt VM`**：「基于灵衢总线级池化能力，**打破单服务器边界**，提供超大规格虚拟机」。

**`Virt VM` 的九个模块是这两章信息密度最高的地方**，因为它们逐条说明了**虚机跨节点之后 Hypervisor 侧多出了哪些必须同步的状态**：

| 模块 | 职责（原文） |
|---|---|
| Configuration Management | 「解析云管系统下发的**超节点拓扑信息**」 |
| Timer Sync | 「确保超节点内 **Guest OS** 的时间同步」 |
| I/O Handler | 「超节点内 **QEMU 设备 I/O 中断**处理与访问」 |
| Interrupt Handler | 「超节点内 QEMU 设备 **vGIC** 中断转发」 |
| Heartbeat Handler | 「探测超节点内 **UB 链路及 QEMU 状态**」 |
| KVM-页表管理 | 「超节点内 **GPA/HVA** 映射管理」 |
| KVM-中断转发 | 「超节点内设备 **MSIX** 中断转发」 |
| KVM-分布式内存管理 | 「超节点内的 **Host OS 内存状态同步（如 share、modify、pin 等）**」 |
| KVM-时钟同步 | 「超节点内 **Host OS** 上时钟同步」 |

**两条工程含义**：
1. **时间同步出现了两次，而且是两个不同对象**——Guest OS 一次、Host OS 一次。跨节点虚机的时钟是双层问题。
2. **`share`/`modify`/`pin` 这三个内存状态要跨节点同步**，`pin` 尤其关键：
   一页被 pin 住时它不能迁移，而**页的宿主可能在另一个节点上**。这正是跨节点虚机最贵的那部分一致性成本。

## 四、热迁移：能力出现了，但与直通设备的关系仍未写

§7.3 明确列出「**极速热迁移**」（虚机场景）与「**容器热迁移**」（容器场景），
§2.2 也把「**热迁移策略决策**」列为 UBS Virt 的能力。

**但本仓虚拟化卡那条 UNKNOWN 仍然不变**：那条问的是
**UB Entity 直通到虚机之后还能不能热迁移**（这是本仓提出的问题，不是原文措辞），
而**本文档没有把热迁移与直通设备放在一起讨论**，两章都没有写它们的相互约束。
**能力存在 ≠ 与直通兼容**，不要据本卡推翻那条 UNKNOWN。

## 五、适用边界与未知

- **两章都没有任何数值**：没有缓存容量、带宽、时延、迁移停机时间、虚机规格上限
  （「超大规格」的唯一数字在第 3 章，是「3T 规格以上」）。
- **没有接口字段**：给的是模块清单与职责，**没有 API、参数或配置项**。
- **`UPI` 未展开**（附录 A 未收录），`HDK` 未展开，**均记 UNKNOWN**。
- **`OceanDisk` 是被举例点名的存储系统**，原文的写法是「如 OceanDisk 等」，**不构成兼容性清单**。
- **「本地或者远端存储系统」里的远端边界未写**：能不能跨超节点，第 6 章没有说，UNKNOWN。
- `Virt Optimizer` 点名了 **CANN 驱动**——这是本份文档里为数不多与昇腾软件栈直接接壤的地方，
  但**没有给任何版本或接口**。

## 相关

- [灵衢系统高阶服务 UBS Core 的五个组件，以及 UBS Engine 到底替你挡掉了什么](ubs_core_five_services_and_ubs_engine.md)——
  UBS IO 与 UBS Virt 是五组件中的两个；uCache 与 VirtAgent 在 UBS Engine 侧与它们呼应。
  **漏读的后果**：把 UBS IO 的缓存与 UBS Engine 的 uCache 当成两套无关的东西。
- [UB 虚拟化：UB Entity 直通与 BusInstance，模拟只承担控制面](ub_virtualization_passthrough_and_businstance.md)——
  那张卡是 OS 层的直通机制与 256/128 端口上限，本卡是其上的虚拟化服务套件。
  **漏读的后果**：据本卡的热迁移能力去推翻那张卡关于直通与热迁移关系的 UNKNOWN。
- [UBS Comm 的四条生态兼容路径，以及灵衢其实有两个层次的 Socket 兼容](ubs_comm_four_compat_paths_and_the_two_socket_layers.md)——
  HCAL 管 KV Cache 的跨节点通信，UBS IO 管 KV Cache 与存储介质之间的搬运。
  **漏读的后果**：把同一个 KV Cache 的两段路径混为一谈。
