---
type: Concept
title: UB RAS 的故障三分类与两条上报通路：A/B 类走 Entity 驱动，C 类走固件经 APEI 到 UBus Driver
description: 《灵衢使能操作系统参考设计》第 7 章对 UB 可靠性的原文口径。RAS 指可靠性、可用性、可服务性，表 7-1 列出五项特性：UB 设备、远端内存、通信、OOM 预防、节点故障的隔离与恢复。故障按《灵衢基础规范 2.0》第 10.6.2 章分三类，这就是故障影响面的判据：A 类物理拓扑完好且错误能对应到单个事务不影响其它事务；B 类物理拓扑完好但无法对应到单个事务，只能对应到单个 UB Entity、TP Channel 或 Jetty，需要对错误单元的全部资源进行处理；C 类是设备级或端口级公共资源出错。上报通路因此分两条：A 和 B 类由 UB Entity driver 查询 UB Entity 配置空间状态寄存器获取并传给业务，虚拟化下中断直通虚拟机或经 vfio-ub 由 KVM 通知；C 类由 UB Firmware 触发 FHI/ERI 中断，OS 经 APEI 驱动上报 traceevent 并通知 UBus Driver，再由 traceevent 送 rasdaemon。通信故障是这套分类的实例，管理面故障属 B 类、数据面故障属 A 类，恢复分别用 urma_get_async_event 加 urma_ack_async_event 与 urma_poll_jfc。用于回答「一个 UB 故障会影响多大范围、消息从哪条路上来、我的代码在哪一层能看到它」。本卡不给错误码与寄存器位定义。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T17:16:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- RAS
- 可靠性 可用性 可服务性
- UB RAS
- A 类故障
- B 类故障
- C 类故障
- 故障分类
- 故障影响面
- 故障域
- 单个事务
- TP Channel
- Jetty 级错误
- UB Entity 级错误
- 设备级公共资源
- 端口级公共资源
- 故障检测
- 故障上报
- 故障隔离与恢复
- UB Firmware
- FHI
- ERI
- FHI/ERI 中断
- APEI
- APEI 驱动
- traceevent
- non_standard_event
- rasdaemon
- UBus Driver
- UB Entity driver
- vfio-ub
- sysSentry
- OBMM
- UVB
- FMA 通知链
- 通信故障检测
- 通信管理面故障
- 通信数据面故障
- urma_get_async_event
- urma_ack_async_event
- urma_async_event_type
- urma_poll_jfc
- urma_cr_status
- UDMA driver
- ACK 超时
- Jetty 溢出
- JFC 溢出
---

# UB RAS 的故障三分类与两条上报通路：A/B 类走 Entity 驱动，C 类走固件经 APEI 到 UBus Driver

来源是《灵衢使能操作系统参考设计》（CC BY 4.0）第 7 章可靠性（RAS），第 48~56 页。
来源字节与同目录 sidecar 的 SHA-256 一致。

## 一、RAS 覆盖哪五件事（表 7-1，第 48 页）

「RAS 指的是可靠性（Reliability）、可用性（Availability）和可服务性（Serviceability）。」
表 7-1 的五项及其原文说明：

| 特性 | 原文说明 |
|---|---|
| UB 设备故障隔离与恢复 | 「对 UB Entity、Bus Controller 等故障进行检测与恢复。」 |
| 远端内存故障隔离与恢复 | 「对借用或共享的远端内存访问故障进行检测和恢复。」 |
| 通信故障隔离与恢复 | 「对 URMA 通信故障进行检测和恢复。」 |
| OOM 预防与恢复 | 「利用 UB 内存借用能力预防和缓解 OOM。」 |
| 节点故障隔离与恢复 | 「节点 Panic 故障时通过内存迁移等策略保证池化内存的业务不受故障扩散影响。」 |

范围注 1：「对于 UBPU 硬件模块的 **Local RAS** 故障，同传统单机处理方式，由 BIOS 上报 BMC 和 OS，
**此文档不展开描述**。」——所以芯片本地 RAS 不在本章，也不在本卡。

## 二、故障三分类，这是「影响面有多大」的判据（注 2，第 48 页）

原文转述《灵衢基础规范 2.0》第 10.6.2 章的三分类（**本卡引的是这份 CC BY 4.0 文档的转述，
不是那份签协议门后的规范本身**）：

- **A 类**：「此类错误的特征是 UB Fabric 的物理拓扑是完好的，错误发生之后能**对应到单个事务**，
  错误发生之后**不影响其它事务**的执行。」
- **B 类**：「物理拓扑是完好的，但错误发生之后**无法对应到单个事务**，仅能对应到单个 **UB Entity、
  TP Channel 或 Jetty** 等……**需要对错误单元的全部资源进行处理**。」
- **C 类**：「设备级或端口级的**公共资源**发生错误。」

**读法**：三类不是严重程度排序，是**爆炸半径**排序——一个事务、一个资源单元（Entity/Channel/Jetty）、
一组公共资源。B 类的代价不在于错误本身，而在于「对错误单元的全部资源进行处理」：
一个 Jetty 出错就要处理那个 Jetty 的全部资源。

## 三、组件分层与两条上报通路（§7.2 第 49~50 页，§7.3.1 第 50~51 页）

分四层：

1. **硬件&固件层**：`UB Memory`、`Bus Controller`、`UB Entity` 等上报错误至 `UB Firmware`；
   但 **`UB Entity` 发生业务类故障（A&B 类）则直接上报至对应的 `UB Entity driver`**；
   `UB Firmware` 接收硬件事件并通知 OS。
2. **OS 已有组件**：`APEI 驱动`（硬件故障按 APEI 规范上报）、`traceevent`（硬件经 APEI 上报
   `non_standard_event` 事件）、`rasdaemon`（监听 EDAC/traceevent 事件并记日志供上层监听）。
3. **UB 新增组件**：`UBus Driver`「负责接收 UB Firmware 通过 APEI 上报的 **C 类错误**」；
   `sysSentry`/`sysSentry Service`「当紧急事件（OOM、Panic、reboot 等）发生时将相关的紧急事件
   **阻塞**，并上报事件到 UBPRM 中，**防止发生数据丢失或业务中断**」；
   `OBMM` 处理内存错误并在 Home 侧内存故障时「对相应内存进行标记，防止被再次使用访问」；
   `UVB`「在 Home 侧节点发生故障时，通过该模块将故障信息**广播**至其他节点进行处理」；
   `vfio-ub` 在中断软通知机制下接收设备故障并经 KVM 通知虚拟机。
4. **厂商自定义组件**：`FMA` 是「内存故障隔离通知链，业务可通过该通知链，
   **根据需要跳过 OS 处理内存故障隔离逻辑，自行进行内存故障处理**」；`UB Entity driver` 可自定义处理逻辑。

**两条通路**（§7.3.1）：

- **A&B 类**：`UB Entity driver` 「通过**查询 UB Entity 配置空间中的状态寄存器**获取，
  并由对应使用 UB Entity 的组件传递给业务」。虚拟化下中断直通虚拟机时由虚拟机内的驱动接收；
  需 Host 软通知时由 `vfio-ub` 接收中断并经 KVM 通知虚拟机。
- **C 类**：「`UB Firmware` 触发 **FHI/ERI 中断**」→「OS 内核通过 `APEI 驱动`上报错误事件 `traceevent`，
  同时通知 `UBus Driver`」→「OS 内核通过 `traceevent` 将故障上报给 `rasdaemon`」。

**所以 A/B 类是查寄存器的同步获取，C 类是中断加事件链的异步上报**；业务代码能直接看到的是前者。

## 四、通信故障是这套分类的实例（§7.3.3 第 52 页、§7.4.3 第 55 页）

- 通信设备（**UDMA**）故障走 §7.3.1 的设备路径。
- **通信管理面故障（协议 B 类故障）**：「当硬件遇到无法处理的 WR，例如访问超出本端或远端内存的权限、
  **Jetty 或者 JFC 溢出**、驱动卸载、端口状态异常等情况下，`UDMA driver` 通过查询 UDMA 配置空间中的
  状态寄存器获取异常事件，`UDMA driver` 向上通过 **`uburma&liburma`** 最终通知业务进程。」
- **通信数据面故障（协议 A 类故障）**：「当数据面发包出现异常，例如 **ACK 超时、操作模式不支持**等，
  故障通知流程同通信管理面故障通知流程。」

恢复侧给了**具体接口名**（本章唯一给出 API 名的地方）：

- 管理面：`urma_get_async_event` 取异常事件 → 按 `urma_async_event_type` 分类处理 →
  `urma_ack_async_event` 通知 URMA 已处理完。
- 数据面：`urma_poll_jfc` 取异常状态 → 按 `urma_cr_status` 分类处理。

## 五、设备故障的隔离与恢复（§7.4.1，第 54 页）

- A&B 类「直接由对应的驱动处理或业务处理，例如释放对应的资源、重试等」。
- C 类：**可纠正错误**可自行恢复，`UBus Driver` 只记日志不做其他处理；**不可纠正错误**则通知对应
  `UB Entity` 驱动处理，「例如端口故障，则复位端口，并记录日志」。
- `UBPRM` 通过系统 `traceevent` 订阅 `non_standard_event` 类型事件处理故障；
  运维平台通过监控 `rasdaemon` 日志监测处理。

## 六、三个同形异义的缩写，别抓错卡

本仓已有的这三个字面**不是**本章的东西，查重时逐条核过：

- **`FMA`**：本仓 78 个文件的词边界命中全部是 **fused multiply-add**（算子侧），
  与本章的「FMA：内存故障隔离通知链」无关。
- **`ERI`**：本仓词边界命中出现在 MoE 算子卡里作为数组名（expert routing 相关），
  与本章 `UB Firmware` 触发的 **ERI 中断**无关。
- **`UVB`**：本仓命中是 vLLM-Ascend 950 侧的 `bind_uvb_poll_window_threads` 绑核路径。
  它与本章「故障广播模块 UVB」是否同一个东西，**本仓未核实，记 UNVERIFIED**，不要互相代入。

另：`RAS` 这个字面在本仓的粗查命中里混入了 `ARAStream`/`ARASimt` 的**子串**，
按词边界只剩 4 个文件。做同类查重时必须用词边界。

## 七、适用边界与未知

- **没有错误码、寄存器位定义、事件结构体**：本章不给这些，`urma_async_event_type` 与
  `urma_cr_status` 的取值也只给了名字。写代码以实际头文件为准。
- **没有任何数值**：没有故障率、检测时延、恢复时间、超时阈值。本卡不能用于可用性估算。
- **三分类的权威定义在签协议门后**：《灵衢基础规范 2.0》许可协议 §4.2 禁止摘引用于制定其他标准，
  本仓**永不可据它立卡**；本卡只能引这份 CC BY 4.0 文档对它的转述，更细的判据是 **UNKNOWN**。
- **Local RAS 不在范围内**（注 1 明确不展开）。
- **参考设计不是产品能力声明**：不要据本卡断言某台机器上 `sysSentry` 或 `rasdaemon` 已部署。
- **未读**：图 7-1 ~ 图 7-7 的图内文字本卡未渲染（各节步骤正文已逐条给出），图内细节仍是 UNKNOWN。

## 相关

- [UB 池化内存的故障爆炸半径：远端内存读写两条路，节点 Panic 要等 UBPRM 迁移](ub_pooled_memory_and_node_panic_blast_radius.md)——
  本卡给分类与通路，那张给借/共享内存与节点故障这条最要命的跨节点耦合。
  **漏读的后果**：知道故障分三类，却不知道借了别人的内存就把对方的 panic 路径接进了自己的恢复路径。
- [URMA 编程模型：Jetty、Segment、单双边与原子操作、完成记录](urma_programming_model_jetty_segment_completion.md)——
  本卡第四节的 B 类故障单元正是那张卡的 **Jetty/JFC**，恢复接口 `urma_poll_jfc` 也在那张卡的完成记录一节。
  **漏读的后果**：把「Jetty 溢出」当成通信库内部细节，而它是一个需要处理该 Jetty 全部资源的 B 类故障。
- [UB 设备驱动模型与服务模型：ub_bus_type / ub_entity / ub_driver 与 probe、remove 的调用序](ub_device_driver_and_service_model.md)——
  本章的 RAS 正是那张卡里注册到 `ub_service` 总线的公共服务之一。
  **漏读的后果**：以为 RAS 是独立子系统，而它挂在设备服务总线上按 `u32 service` 匹配。
