---
type: Concept
title: UB 共享内存的 OWNERSHIP 软件一致性契约：三态、两操作，缓存维护只发生在交出权限的一侧
description: 《灵衢使能操作系统参考设计》第 4.3.2 节对跨节点共享内存一致性的原文口径。前提写得很清楚，当节点间硬件不具有缓存一致性时，多个 User 同时读写存在数据一致性风险，需要软硬协同保证。OWNERSHIP 管理一段内存的持有状态，每一段内存在每个节点都有独立的本地状态，三个状态是 Invalid 不能读写、Write 可读可写、Read 只可读；状态转换执行两种操作，Clean 把 dirty 的 CacheLine 写回内存并保留，Invalidate 失效 CacheLine 使后续 CPU 直接从内存读。OBMM 提供 obmm_set_ownership 实现该机制，用户须主动转换状态，须保证同一时刻只有一个使用方写，且对一段内存读写的前后都要调用；内存共享流程另写明仅 Cacheable 模式需要调用。图 4-3 的六条迁移边里只有三条带操作，Write 到 Read 是 Clean、Write 到 Invalid 是 Clean&Invalidate、Read 到 Invalid 是 Invalidate，另外三条标 NA 即不作处理，而那三条恰好都是提升权限的方向。用于回答「两个节点能不能共享一块内存、共享之后我的代码要做什么才不会读到旧数据」。本卡只给状态机与调用义务，不给任何时延或带宽数值。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T16:26:00Z'
updated_at: '2026-11-15T16:26:00Z'
platforms: [a3, "950"]
aliases:
- OWNERSHIP
- ownership 状态
- OWNERSHIP 状态转移
- obmm_set_ownership
- OBMM
- 内存共享
- 超节点内的内存共享
- 跨节点共享内存
- 共享内存一致性
- 数据一致性风险
- 软硬协同
- 缓存一致性
- 节点间硬件不具有缓存一致性
- Clean
- Invalidate
- Clean&Invalidate
- CacheLine 写回
- dirty CacheLine
- Cacheable 模式
- Invalid Write Read 三态
- 单写者
- 同一时刻只能有一个写
- 读到旧数据
- 脏数据
- 共享内存读写前后
- obmm_import char device
- mmap 共享内存
- memid
---

# UB 共享内存的 OWNERSHIP 软件一致性契约：三态、两操作，缓存维护只发生在交出权限的一侧

来源是《灵衢使能操作系统参考设计》（CC BY 4.0）§4.3.2 OWNERSHIP，第 20~21 页，
以及 §4.3.1 内存共享流程第 22 页。来源字节与同目录 sidecar 的 SHA-256 一致。

## 一、前提：这是软件补硬件的一致性，不是硬件一致性

原文第 20 页：

> 「当多个节点需要共享数据进行读写时，则可以由一个节点 EXPORT 出一段内存，其他节点 IMPORT 后使用，
> 形成超节点内的内存共享。**当节点间硬件不具有缓存一致性时**，多个 User 同时读写会存在数据一致性风险，
> 需要通过软硬协同机制保证数据一致性。」

**这一句是整张卡的适用条件**。它既不说 UB 节点间一定没有缓存一致性，也不说一定有；它说的是
「不具有」的那种情形下，一致性由软件负责。把 OWNERSHIP 读成「UB 的缓存一致性协议」是错的——
它是**硬件不一致时的替代约定**。

## 二、三个状态、两种操作

原文第 21 页：「OWNERSHIP 用来管理一段内存的持有状态，**每一段内存在每个节点均拥有独立的本地
OWNERSHIP 状态**。」

| 状态 | 原文定义 |
|---|---|
| Invalid | 「本节点不能对内存进行读写操作」 |
| Write | 「本节点可以对内存进行读操作或者写操作」 |
| Read | 「本节点可以对内存进行读操作」 |

转换时执行的操作只有两种：

- **Clean**：「将 dirty 状态的 CacheLine 写回内存，CacheLine 依然保留。」
- **Invalidate**：「失效指定的 CacheLine，后续 CPU 使用直接从内存读取。」

状态由谁推进，原文也写死了：「**用户需要根据内存读写的诉求主动转换 OWNERSHIP 状态**」。
这不是驱动或硬件自动完成的。

## 三、状态机：六条边，三条带操作，三条 NA

正文给出三条带操作的迁移，并把其余归为 NA：

- `Write -> Invalid`：执行 **Clean&Invalidate**，「确保修改的数据写回内存，并且 CacheLine 已经失效」。
- `Write -> Read`：执行 **Clean**，「确保修改的数据写回内存，同时保留 CacheLine 加速后续的 read 操作」。
- `Read -> Invalid`：执行 **Invalidate**，「确保 CacheLine 失效，且不影响内存数据」。
- 「其他（图 4-3 中标注 NA 的状态迁移）：**不作处理**。」

图 4-3 的六条有向边逐条读出如下（**【看图所得】**，第 21 页渲染后逐字看；`pdftotext` 抽不到图内文字）：

| 迁移 | 图内标注 |
|---|---|
| Write → Read | `Clean` |
| Read → Write | `NA` |
| Write → Invalid | `Clean&Invalidate` |
| Invalid → Write | `NA` |
| Read → Invalid | `Invalidated` |
| Invalid → Read | `NA` |

**把两边对齐之后得到的结构性读法**：带缓存操作的三条边全部是**降低本节点权限**的方向
（Write→Read、Write→Invalid、Read→Invalid），而三条 `NA` 全部是**提升权限**的方向
（Read→Write、Invalid→Read、Invalid→Write）。也就是说，这套约定里**缓存维护的代价由交出权限的一方付**，
取得权限的一方在状态机上不作处理。

两点必须按原文记，不要外推：

1. `NA` 的含义是原文给的「**不作处理**」，即该迁移不执行 Clean/Invalidate，**不是**该迁移被禁止。
2. 图内 `Read → Invalid` 标的是 `Invalidated`（过去式），正文同一条写的是 `Invalidate`。
   以正文的 `Invalidate` 为准，此处记作一处图文措辞差异，不另作解释。

## 四、调用义务：接口、单写者、以及一个把义务收窄的限定

- 接口：「OBMM 提供 **`obmm_set_ownership`** 接口实现上述 OWNERSHIP 机制。」
- 单写者：「用户在使用共享内存时，需保证**同一时刻只能有一个共享内存的使用方进行写操作**。」
  这是用户的义务，机制本身不仲裁。
- 读写前后都要调：「除此之外，针对一段内存读写的前后均需要使用 `obmm_set_ownership` 维护数据的一致性。」
- **限定**：§4.3.1 内存共享流程第 5 步（第 22 页）写的是「通过 `obmm_set_ownership` 在读写之前或之后进行
  OWNERSHIP 状态变更（**仅 Cacheable 模式需要调用**）维护一致性」。
  所以这条义务**绑定在 Cacheable 模式上**；非 Cacheable 模式下是否、以及如何保证一致性，
  原文没有写，本仓记为 **UNKNOWN**。

## 五、共享与借用走的不是同一条上线路径

同在第 22 页：共享场景「Home 侧调用流程同内存借用步骤，User 侧调用 `obmm_import` 接口将内存
**上线到一个设备（char device）**，用户通过 `mmap` 的方式获取 VA 地址，直接使用远端内存」。

对比内存借用（第 20 页）可以上线到 **NUMA node** 或 char device 两者之一——
**共享场景原文只给了 char device 这一条**。借用流程里 UBPRM 只需填 Home 与 User 的信息，
共享流程则是「根据 Home 和**每一个 User** 的拓扑和路由信息填充 mem desc」。

## 六、适用边界与未知

- **没有任何性能数值**：第 4 章全章没有时延/带宽/吞吐数字，本卡给的是正确性契约，
  不能用来估算共享内存的代价，更不能用来算 MFU。
- **没有给失败语义**：`obmm_set_ownership` 的返回值、失败码、以及违反单写者约定时的实际表现，
  原文都没有写，是 UNKNOWN 不是「不会失败」。
- **没有给跨超节点口径**：原文这一节的措辞是「形成**超节点内**的内存共享」。
  共享能否跨超节点，本节没有写。
- **参考设计不是产品能力声明**：不要据本卡断言某台机器上的节点间硬件是否具有缓存一致性——
  那是每个具体平台的事实，本卡只给「不具有时怎么办」。

## 相关

- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  那张卡讲怎么把远端内存接上（EXPORT/IMPORT、凭据、上线形态），本卡讲接上之后怎么不读到旧数据。
  只读那张会以为 IMPORT 成功就可以多方读写。
- [UB 跨节点内存借用与远近端非对称：同一个 UB 域内可用，但不等价](ub_cross_node_memory_borrowing_and_locality.md)——
  本卡管正确性，那张管代价。两者都满足才谈得上把一块内存放到别的节点。
