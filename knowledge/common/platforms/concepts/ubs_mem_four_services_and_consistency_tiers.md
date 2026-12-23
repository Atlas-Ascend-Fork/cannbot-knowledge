---
type: Concept
title: UBS Mem 的四个服务：MemCache 换带宽弱一致、MemStore 换时延强一致，SHMEM 通算场景的跨机一致性是软件维护的
description: 《灵衢系统高阶服务软件架构参考设计 2.0》第 4 章。灵衢系统高阶内存服务 UBS Mem 提供四个关键特性，它们的差别是明码标价的一致性档位。MemFabric 提供分布式系统的内存统一编址与数据访问基础能力，基于 UB 与 RoCE 网络实现跨机统一虚拟编址、基于 xDMA 实现统一数据访问。SHMEM 提供共享内存服务，通算场景是 CPU 直驱的跨机 C2C 共享内存且由软件实现跨机器 Cache Coherence 维护，智算场景是 NPU 直驱的跨机 D2D 共享内存（原文未说明其一致性由谁维护）。MemCache 支持数据高带宽访问和弱一致性保证，利用 UB 多通路并发实现高带宽，支撑大模型推理 KVCache 等场景。MemStore 支持数据低时延访问和强一致及可靠性保证，利用 UB Memory C2C 实现极低延迟，用于金融等多副本数据内存存储。软件架构只有语义层与基础设施层两层。全章没有任何带宽、时延或一致性窗口的数值。用于回答「跨节点共享内存该选哪个服务、它的一致性由谁保证」。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Service-Core-SW-Arch-RD-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T22:41:52Z'
updated_at: '2026-12-19T07:52:00Z'
platforms: [a3, "950"]
aliases:
- UBS Mem
- UB Service Core Memory
- 灵衢系统高阶内存服务
- MemFabric
- SHMEM
- MemCache
- MemStore
- 统一编址
- 跨机统一虚拟编址
- xDMA
- RoCE
- C2C
- D2D
- CPU 直驱
- NPU 直驱
- Cache Coherence
- 跨机器 Cache Coherence
- 弱一致性
- 强一致
- 多副本
- 高带宽
- 低时延
- KVCache
- KV Cache 缓存
- 多通路并发
- UB Memory C2C
- 语义层
- 基础设施层
- SHMEM API
- MemCache API
- MemStore API
- 共享内存选型
- 跨节点共享内存
- 一致性谁保证
---

# UBS Mem 的四个服务：MemCache 换带宽弱一致、MemStore 换时延强一致，SHMEM 通算场景的跨机一致性是软件维护的

来源是《灵衢系统高阶服务软件架构参考设计 2.0》（CC BY 4.0，26 页）第 4 章，PDF 文件页序 13~15。
来源字节与同目录 sidecar 的 SHA-256 一致。

## 一、四个特性，差别是明码标价的一致性档位

§4.1 原文列出核心职能：

| 特性 | 原文定位 | 一致性/性能取向 |
|---|---|---|
| `MemFabric` | 「在超节点上提供**分布式系统的内存统一编址与数据访问基础能力**」 | 底座，不谈一致性 |
| `SHMEM` | 「在超节点上提供**共享内存服务**」 | 见第二节（通算侧软件维护） |
| `MemCache` | 「提供内存缓存服务，支持**数据高带宽访问、和弱一致性保证**」 | **带宽优先，弱一致** |
| `MemStore` | 「提供内存存储服务，支持**数据低时延访问、和强一致及可靠性保证**」 | **时延优先，强一致** |

**这组对比是本章最可直接用于选型的东西**：`MemCache` 与 `MemStore` 不是性能档位高低之分，
而是**一致性与访问特征的两种取舍**——要带宽就接受弱一致，要强一致就走低时延那条。

§4.3 给了各自的落地说法：
- `MemCache`「利用 UB 的**多通路并发**实现高带宽，支持数据的**弱一致性**内存数据缓存，
  支撑**大模型推理的 KVCache** 等场景高带宽诉求」；
- `MemStore`「利用 **UB Memory C2C** 实现极低延迟的内存数据存储，满足数据的**多副本强一致**、
  极致低延迟与可靠性诉求，用于**金融**等场景的多副本数据内存存储」。

## 二、SHMEM 通算场景的跨机一致性由软件维护，智算场景原文未说明

§4.3 原文：

> 「`SHMEM`：用于超节点内共享内存资源服务。**通用计算场景, CPU 直驱的跨机 C2C 共享内存，
> 软件实现跨机器 Cache Coherence 维护**；**智算场景, NPU 直驱的跨机 D2D 共享内存**。」

**两条都要记住：**

1. **通算侧的跨机 Cache Coherence 是「软件实现」的**——这与本仓 OWNERSHIP 那张卡完全对得上：
   那张卡的前提原文是「当节点间硬件**不**具有缓存一致性时 ... 需要通过软硬协同机制保证数据一致性」。
   **对通算场景，两份文档从不同方向说了同一件事：跨节点的缓存一致性不是硬件白送的。**
2. **通算是 CPU 直驱 C2C、智算是 NPU 直驱 D2D**，**驱动方与路径按场景分叉**，不要把一侧的结论搬到另一侧。
3. **智算场景原文只写「NPU 直驱的跨机 D2D 共享内存」，未说明其一致性由谁维护**（UNKNOWN）；不要把通算侧的「软件维护跨机 Cache Coherence」外推到智算场景。

## 三、MemFabric 的底座不止 UB

§4.3 第 1 条原文：「基于 **UB、RoCE** 网络实现 Memory 跨机统一虚拟编址，基于 **xDMA** 实现统一的数据访问，
在此之上构建不同的语义库支撑不同场景的应用。」

**`RoCE` 出现在这里是有意义的**：统一编址的底座**不限于 UB**，也可跑在 RoCE 上。
这意味着 `MemFabric` 这一层的能力**不能反推被管网络一定是 UB**。
`xDMA` 全文仅此 1 次命中且无展开，**记 UNKNOWN**。

## 四、软件架构只有两层

§4.2.2：

1. **语义层**：「通过解耦的服务，提供 **SHMEM API、MemCache API、MemStore API** 等接口和服务
   为 **AI 推理、大数据、数据库、金融**等场景提供共享内存资源、数据缓存、数据存储和**内存语义通信**等能力」
   （原文此处无逗号，断在 PDF 行末，按原样照录）；
2. **基础设施层**：「**屏蔽语义层和硬件的差异**，提供硬件、OS 等的自适配能力，对语义层提供统一编址、数据访问基础能力」。

**注意 `MemFabric` 没有自己的 API 行**——语义层点名的是 SHMEM/MemCache/MemStore 三个 API，
`MemFabric` 是基础设施层那一侧的能力。**四个特性不是四个对等的用户接口。**

## 五、适用边界与未知

- **全章没有任何数值**：没有带宽、时延、副本数、一致性窗口、缓存容量、命中率。
  「高带宽」「极低延迟」都是定性表述，**不能据此做容量或 MFU 估算**。
- **没有接口字段**：只给了 API 的名字（SHMEM API / MemCache API / MemStore API），**没有函数与参数**。
- **弱一致的具体语义未定义**：原文没有说 `MemCache` 的弱一致是哪一种模型（最终一致？读己之写？），
  也没有给可见性窗口，**记 UNKNOWN**。
- `xDMA` 展开 UNKNOWN。本章也**没有说这四个服务是否依赖 UBS Engine 的内存借用**；
  只有 UBS Engine 那一章反向写了「**UBS Mem 调用 UBS Engine 接口**进行内存借用归还」。

## 相关

- [UB 共享内存的 OWNERSHIP 软件一致性契约：硬件不保证一致时，缓存维护的代价由交出权限的一方付](ub_shared_memory_ownership_software_coherence.md)——
  那张卡是「软件怎么维护」的机制（三状态、Clean/Invalidate、谁付代价），本卡是「哪个服务这么做」。
  **漏读的后果**：以为 SHMEM 的跨机共享内存自带硬件一致性。
- [灵衢系统高阶服务 UBS Core 的五个组件，以及 UBS Engine 到底替你挡掉了什么](ubs_core_five_services_and_ubs_engine.md)——
  UBS Mem 是五组件之一，且由它调用 UBS Engine 做内存借用归还。
  **漏读的后果**：不知道内存从哪来、谁借的。
- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  那张卡是 OS 层的访存机制，本卡是其上的服务层语义。
  **漏读的后果**：把服务层的 API 当成底层访存路径本身。
