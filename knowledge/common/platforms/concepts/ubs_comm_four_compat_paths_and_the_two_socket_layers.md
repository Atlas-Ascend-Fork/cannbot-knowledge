---
type: Concept
title: UBS Comm 的四条生态兼容路径，以及灵衢其实有两个层次的 Socket 兼容
description: 《灵衢系统高阶服务软件架构参考设计 2.0》第 5 章。灵衢系统高阶通信服务 UBS Comm 提供四个关键特性：HCOM 北向提供统一 UB Native API 并屏蔽 RDMA TCP URMA SHM 等低级 API 的差异，Socket 让应用零修改且数据面 Bypass TCP/IP 协议栈，HCAL 提供跨节点异构通信支持 CPU 与 xPU 数据直接传输并可以插件形态接入生态中间件 NIXL 和 Transfer Engine 以提升 AI 推理 KV Cache 通信性能，RoUB 把 UB 网络接口转换成 RDMA verbs 接口让原有 RDMA 应用无缝迁移。软件架构只有北向接口层与南向适配层两层，南向适配层支持跨代际演进。一个跨文档结论是灵衢有两个层次的 Socket 兼容：OS 参考设计的 UMS 对接内核态 Socket 抽象层，而本章的 Socket 属于用户态 Socket over UB，两者不是同一条路径。全章没有任何带宽或时延数值。用于回答「现有 socket 或 RDMA 应用怎么迁到 UB、KV Cache 的通信走哪条」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Service-Core-SW-Arch-RD-2.0-zh.pdf/2.0.0
  role: primary
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: supporting
created_at: '2026-11-15T22:41:52Z'
updated_at: '2026-11-15T22:41:52Z'
platforms: [a3, "950"]
aliases:
- UBS Comm
- UB Service Core Communication
- 灵衢系统高阶通信服务
- HCOM
- Hyper Communication Library
- 高性能通信组件
- HCAL
- 异构通信加速库
- RoUB
- RDMA over UB
- verbs
- RDMA Verbs
- Socket over UB
- 用户态 Socket
- Bypass TCP/IP
- 应用零修改
- UB Native API
- URPC
- 统一远端功能调用
- D2H
- CPU-xPU
- UBPU 直接通信
- 借道通信
- KV Cache 通信
- NIXL
- Transfer Engine
- 生态中间件
- 北向接口层
- 南向适配层
- 跨代际演进
- RDMA 应用迁移
- socket 应用迁移
- UMS
- 两个 Socket 层次
---

# UBS Comm 的四条生态兼容路径，以及灵衢其实有两个层次的 Socket 兼容

来源是《灵衢系统高阶服务软件架构参考设计 2.0》（CC BY 4.0，26 页）第 5 章，PDF 文件页序 16~18。
来源字节与同目录 sidecar 的 SHA-256 一致。

## 一、四条路径，按「你的应用现在长什么样」选

| 特性 | 原文 | 适用的存量应用 |
|---|---|---|
| `HCOM` | 「北向提供**统一 UB Native API**，南向支持不同协议的基础通信库，简化编程难度」 | 新写的 C/S 应用 |
| `Socket` | 「**应用零修改**，数据面 **Bypass TCP/IP 协议栈**，Socket over UB 应用透明实现性能提升」 | 存量 socket 应用 |
| `HCAL` | 「提供**跨节点异构通信能力（D2H 等）**，支持 **CPU-xPU 数据直接传输**，提高异构访问效率」 | 异构/推理数据面 |
| `RoUB` | 「支持 **RDMA Verbs 语义接口**，让原有的 RDMA 应用**无缝迁移**到 UB 网络」 | 存量 RDMA 应用 |

§5.3 补充了各自的落法：
- `HCOM`「屏蔽了包括 **RDMA、TCP、URMA、SHM** 等低级 API 的复杂性与差异性」，
  是「适用于高带宽和低延迟网络 **C/S（Client/Server）架构**应用程序的多协议、高性能通信框架」；
- `RoUB`「将 UB 网络接口**转换成 verbs 接口**」；
- `Socket`「通过兼容 Socket 使能客户应用**无感接入**超节点」。

## 二、HCAL 这一条对推理栈最有现实意义

§5.3 第 3 条原文：

> 「`HCAL` 通过 **UBPU（NPU/SSU/DPU/GPU/…）/跨机 CPU 之间直接通信**，**借道通信**提升
> **AI 推理场景下的 KV Cache 通信性能**，同时还可以通过**插件的形态接入到生态中间件 NIXL 和 Transfer Engine 中**。」

**三点值得单记：**

1. **它点名了 KV Cache 的通信**（不是计算、不是存储），这是推理分布式部署里 PD 分离一侧的真实瓶颈；
2. **接入方式是插件，宿主是 `NIXL` 和 `Transfer Engine`**——**这是整份可引灵衢语料里唯一一处点名推理生态中间件的地方**，
   意味着对接点在中间件插件层，而不是要求改推理框架；
3. `UBPU` 在这里被括号展开为 **NPU/SSU/DPU/GPU/…**，**包含 GPU**。

**本仓没有可引材料说明这些插件的可用性、版本或接口**，所以**不能据本卡断言某个推理框架今天就能用上**；
它只说明了设计上的对接位置。

## 三、一个跨文档结论：灵衢有两个层次的 Socket 兼容

- 《OS 参考设计》§5.5 的 **`UMS`**：对接**内核态 Socket 抽象层**实现 Socket 兼容，
  接入方式是把协议族 `AF_INET` 改成 `AF_UB`，或用 `ums_run` 包装启动。
- **本章的 `Socket`**：第 2 章把 UBS Comm 的生态兼容明确写作「**用户态 Socket/Verbs over UB**」，
  §5.1 说它「应用零修改，数据面 Bypass TCP/IP 协议栈」。

**所以这是两条不同层次的路径，不是同一个东西的两种说法**：一条在内核态 socket 抽象层，一条在用户态。
**原文没有说明两者的关系、是否可共存、以及如何选择，记 UNKNOWN。**
但工程上这条区分很要紧：**「改 AF_UB 或 ums_run 包装」属于 UMS 那条路，不要把它当作 UBS Comm 的接入方式。**

## 四、软件架构只有两层

§5.2.2：

1. **北向接口层**：「提供业界主流协议接口，包含**兼容的 Socket 接口**，以及 **UB Native 接口**」，原文括注为 `(HCOM/URPC 等）`（原文此处括号半角起、全角收，按原样照录）；
2. **南向适配层**：「屏蔽应用层和硬件的差异，提供自适应的适配能力，**支持跨代际演进**」。

**`URPC` 在这里与 HCOM 并列为 UB Native 接口**，与本仓既有的 URPC 卡对得上（URPC 是平等的函数调用通道）。
**「支持跨代际演进」是南向适配层的职责**——硬件换代的兼容性被放在这一层，不在应用侧。

## 五、术语表里的一处中英不一致

本文档附录 A：`HCOM` ＝ **高性能通信组件（Hyper Communication Library）**。
**中文写「组件」，英文写 `Library`**；同时 §5.3 又称它为「通信**框架**」。三种说法指同一物，按原样记，不替它统一。
附录 A 另给：`HCAL` ＝ 异构通信加速库（Heterogeneous Communication Acceleration Library）、
`URPC` ＝ 统一远端功能调用（Unified Remote Procedure Call）、`TP` ＝ 传输（Transport）。

## 六、适用边界与未知

- **全章没有任何数值**：没有带宽、时延、消息速率、并发连接数，也没有任何与 TCP/IP 的对比测量。
  「性能提升」「高性能」都是定性表述。
- **没有接口字段**：给了 API 的层次与名字，**没有函数、参数或语义约束**。
- **UMS 与本章 Socket 的关系 UNKNOWN**（见第三节）；
  **NIXL / Transfer Engine 插件的可用性与版本 UNKNOWN**（见第二节）。
- `D2H` 未展开（按上下文是 Device-to-Host，**但原文未写，记 INFERENCE**）。
- 本章**没有说 HCOM/HCAL/RoUB 能不能跨超节点**，跨域能力仍以本仓 scaling-out 那张卡的算子侧判据为准。

## 相关

- [UMS 内核态 Socket 兼容：把存量 TCP 应用骑到 UB 上的两种接入方式](ums_socket_compatibility_over_ub.md)——
  那是**内核态**那一条 Socket 路径，本卡第三节说明两者不是同一条。
  **漏读的后果**：把 `AF_UB`/`ums_run` 当成 UBS Comm 的接入方式。
- [灵衢系统高阶服务 UBS Core 的五个组件，以及 UBS Engine 到底替你挡掉了什么](ubs_core_five_services_and_ubs_engine.md)——
  UBS Comm 是五组件之一；该卡给整体定位与 UBS Engine 的控制面角色。
  **漏读的后果**：把通信服务与控制面职责混在一起。
- [URPC 平等函数调用通道：谁都可以是发起方](urpc_equal_function_call_channel_queue.md)——
  `URPC` 在本章与 `HCOM` 并列为 UB Native 接口。
  **漏读的后果**：以为 UB Native 只有 HCOM 一个入口。
