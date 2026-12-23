---
type: Concept
title: URMA 编程模型：Jetty、Segment、单双边与原子操作、完成记录（开放标准口径，不含 RTP/CTP 端口模式）
description: 《灵衢使能操作系统参考设计》第 5.3 章对 URMA 远程内存访问编程模型的原文口径：执行资源是 Jetty（细分 JFS 发送、JFR 接收、JFC 完成、JFCE 完成事件），内存资源是 Segment（连续 VA 加物理内存，靠 TokenValue 做访问控制），通信分双边消息、单边 read/write、原子 CAS 与 FAA 三类，三类都是非阻塞，完成与否只能靠完成记录（轮询 urma_poll_jfc 或中断 urma_wait_jfc）判断。用于回答「URMA 这一层到底提供什么语义、算子卡里的 urma 标识符对应哪个资源、异步完成怎么判」。本卡是参考设计口径，不是接口规范，没有函数签名、参数、错误码与任何性能数值；开放标准全篇不含 SQE、RTP、CTP，950 卡上的 RTP/CTP 端口模式不由本卡佐证。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T08:40:00Z'
updated_at: '2026-12-11T09:45:00Z'
platforms: [a3, "950"]
aliases:
- URMA
- Unified Remote Memory Access
- URMA 编程模型
- Jetty
- JFS
- JFR
- JFC
- JFCE
- Jetty For Sending
- Jetty For Receiving
- Jetty For Completion
- Jetty For Completion Event
- Segment
- TokenValue
- Token 校验
- 单边操作
- 双边操作
- 原子操作
- CAS
- FAA
- 完成记录
- completion record
- 完成队列
- cqe
- urma_create_jetty
- urma_import_jetty
- urma_register_seg
- urma_import_seg
- urma_post_jetty_send_wr
- urma_post_jetty_recv_wr
- urma_poll_jfc
- urma_rearm_jfc
- urma_wait_jfc
- urma_admin
- urma_perftest
- liburma
- uburma
- ubcore
- UMDK
- 灵衢通信库
- 远程内存访问 怎么用
- Jetty 是什么
- JFS JFR JFC 区别
- 单边和双边的区别
- 异步完成怎么判断
- 操作返回成功是不是完成了
- 远端内存 Token 保护
---

# URMA 编程模型：Jetty、Segment、单双边与原子操作、完成记录

URMA 是 UB 之上的远程内存访问层，目标是「完成两个 UB Entity 之间通信，包括单边 DMA 访问、双边消息
发送和接收」（p29）。它所在的软件栈叫 **UMDK（灵衢通信库）**：「为数据中心网络、超节点内、服务器内
的卡与卡之间提供高性能的通信接口，使能和释放 UB 硬件能力」（p28 §5.1）。

本卡只记参考设计写下的**模型与语义**。它是回答「这一层提供什么」的卡，不是写代码的依据。

## 栈内位置（p28 图 5-1 图题 + p29 图例正文）

- `UDMA driver` / `User UDMA driver`：硬件供应商提供的设备驱动，可分别在用户态和内核态接入 UMDK。
- `uburma` + `ubcore` + `liburma`：含内核态与用户态两部分，**提供单边、双边、原子操作等远端内存操作
  方式**，是应用之间通信的基础；对外两类接口——北向应用编程接口（给应用的通信 API）与南向驱动编程
  接口（给驱动开发者接入 UMDK）。
- `liburpc` + `kurpc`：统一远程过程调用，提供 RPC 语义通信接口（本卡不覆盖，见 [URPC 平等函数调用编程模型](urpc_equal_function_call_channel_queue.md)）。
- `UMS`：对接 Socket 抽象层，实现 Socket 兼容能力。

模块内分工（p30 §5.3.2 图 5-2 图例）：`liburma` 是用户态通信库，提供 **Jetty 管理、Segment 管理、
数据面接口**的北向 API；`uburma` 是用户态库与内核态核心层的消息通信框架；`ubcore` 负责**建链、Jetty、
Segment 等资源申请与状态管理**；`urma admin` 是查询和配置 urma 设备的工具。

## 三条声明特性（p29 §5.3.1）

| 特性 | 原文口径 | 对设计的含义 |
|---|---|---|
| 平等访问 | 任意异构算力设备之间可通过 URMA 实现**免 CPU 介入**直接通信 | 数据面不必经过某一侧 CPU |
| 无连接 | 复用 UB 传输层的可靠服务，应用之间**无需建立端到端连接**，大幅降低通信资源开销 | 不是 socket/QP 式的连接模型 |
| 弱事务序与多路径 | 由**应用程序配置**指定任务保序行为，允许乱序执行与乱序完成，避免任务头阻塞，使能底层多路径传输 | 保序是业务选项，不是默认承诺 |

## 使用流程：四步（p30 §5.3.3）

1. 创建通信所需的 **Jetty**；2. 创建写入读取数据的 **Segment**；3. 采用双边、单边、原子等类型发起通信；
4. 读取相关的**完成记录**。

### 1. Jetty = 执行资源（p31 §5.3.3.1）

「URMA 执行资源管理通过 Jetty 进行。Jetty 主要用于消息语义接收、发送以及内存语义的命令下发。」按用途
细分为 **JFS（Jetty For Sending）**、**JFR（Jetty For Receiving）**、**JFC（Jetty For Completion）**、
**JFCE（Jetty For Completion Event）**。原文写明：在 read / write / send / receive 等操作**之前**必须先
建立相关 Jetty 资源，后续操作都依赖它。

访问控制是 **token 机制**：管理面创建 Jetty 时指定 `TokenValue`，经**用户的安全通道**交换给发送方；发送方
`import Jetty` 时把 `TokenValue` 配置给硬件 UB 设备，数据面报文携带它，接收方收包校验通过后才允许访问。
API：`urma_create_jetty` 建本地 Jetty，`urma_import_jetty` 导入远端 Jetty。

### 2. Segment = 内存资源（p32 §5.3.3.2）

「Segment 是一段连续的 VA 地址空间，同时需分配物理内存来对应到一个 Segment。」**单边操作**时同样靠
Token 机制保护内存安全：注册 Segment 时指定 `TokenValue`，经安全通道交换给发送方，发送方 `import
Segment` 时配置给硬件，数据面单边访问携带并由接收方校验后才操作内存。四个 API：`urma_register_seg`
注册调用方已分配的 VA 地址段（分配与注册是两步，注册接口不负责分配）、`urma_unregister_seg` 注销、`urma_import_seg` 导入远端内存并**获取 target_Segment 与
UBA**、`urma_unimport_seg` 注销远端 Segment。

### 3. 三类通信语义

| 语义 | 原文要点 | 页 |
|---|---|---|
| 双边（消息） | 异步非阻塞；**接收端必须显式接收**；支持一对多（同一 Jetty 向不同远端节点/进程的 Jetty 发送）；本端与远端均支持连续与非连续内存。发送 `urma_post_jetty_send_wr` 经 JFS 提交、`urma_poll_jfc` 轮询后才可复用发送缓存；接收 `urma_post_jetty_recv_wr` 把接收缓存挂入 JFR、轮询后才可读内容。原文建议服务端**批量提交**接收请求，或在 JFR 请求数低于阈值时补充 | p32 |
| 单边（read/write） | 需给出本地与对端地址，**只有本端进程在操作，不需要对端应用感知**；原文分工：双边一般传控制信息，**单边适用于传输大量数据**、实现大规模数据搬移。缓存支持本端连续/非连续与远端连续内存；流程为向 JFS 提交请求后 `urma_poll_jfc` 轮询 `jfc` 中是否有 `cqe` 到来，返回值大于 0 即该次操作完成 | p33 |
| 原子（CAS/FAA） | **CAS**：远端地址原值与比较值相等则写入新值，否则不改；**FAA**：把远端地址的值改为原值加新值的结果并返回原值。流程同单边 | p33 |

### 4. 完成记录：唯一的「做完了」判据（p33–p34 §5.3.3.6）

原文定调：「上述单边、双边和原子操作均为非阻塞方式，**操作返回成功仅表示命令已经添加到发送或者接受
队列，并不意味着已经全部完成**。」操作完成后硬件把完成记录写进 **JFC 完成队列**，用户轮询时读取。

- **轮询**（低时延场景）：`urma_poll_jfc`，非阻塞；完成队列为空时取不到记录。**取到记录不等于当前请求已成功**：
  返回值大于 0 只说明读到了完成记录，还需按下文的 `user_ctx` 把记录匹配回目标操作，并检查状态字段，
  才能判断该操作是否完成且成功。
- **中断**（低频通信场景）：`urma_rearm_jfc` 使能完成事件 → 提交操作 → `urma_wait_jfc` 阻塞等待一个完成
  事件（返回产生事件的 JFC，并默认去使能该 JFC 的完成事件）→ 循环 `urma_poll_jfc` 读到没有新记录 → 回到
  第一步重新开启事件。原文给的收益是**线程睡眠等待、CPU 开销小**。

完成记录自身的字段口径（原文注 1–注 6）：状态字段给出成功与否及出错原因；`completion_len` 是**已成功
执行的数据长度**且**只对数据接收一侧有效**（例如 `URMA_OPC_READ` 或 `URMA_OPC_RECV`）；**JFS 类型**记录
说明数据已发送完成、此后可改或释放本地缓存；**JFR 类型**记录表示可从接收缓存读消息；`notify_data` 标志位
使能时记录还携带立即数；`user_ctx` 等于操作上下文，用来把记录关联回具体某个操作。

### 维测（p34 §5.3.4）

`urma_admin`：URMA 通过 **sysfs** 呈现设备不同粒度资源的属性（Jetty 资源各种属性、端口状态等），该工具可
命令行查询与配置部分属性（例如更新 eid）。`urma_perftest`：时延与带宽性能工具，覆盖收发、读、写、原子
四类语义，每种支持时延与带宽测试。

## 失效边界

- **开放标准不含 SQE / RTP / CTP。** 对这份 57 页文档做大小写不敏感穷举：`sqe` 0 次、`rtp` 0 次、`ctp` 0 次；
  `cqe` 只在 p33 单边操作的轮询句里出现。因此[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)
  里关于 URMA 异步、Jetty SQE/CQE 与 RTP/CTP 端口数的那部分（本处转述，不逐字引）
  **不由本卡佐证**——它是 950
  芯片侧 SPEC 的主张，和标准侧是两个对象。能对上的只有 Jetty 这个资源名与「异步/完成记录」这个机制。
- **参考设计不是接口规范。** 本卡列出的 `urma_*` 名字取自原文使用流程，文档**不给**函数签名、参数、返回值、
  错误码、头文件与版本门控。要写代码请去 umdk 源码（入口见[UB 开源实现地图](unified_bus_open_source_implementation_map.md)），
  不要从本卡推 API 行为。
- **版本**：这份参考设计是 **2.0**，而灵衢基础规范当前为 **2.1**；跨版本差异未核。
- **本文档未命名任何产品**：`Ascend`、`昇腾`、`Atlas`、`950`、`910` 命中均为 0（仅版权页有华为/Huawei 商标
  声明）。卡上标 `a3` / `950` 的依据在文档之外（950 侧 SPEC 已绑定 UB 2.0/UBoE），不是本文档说的。
- **图内文字未读**：图 5-2（URMA 模块架构）、5-3（使用流程）、5-4（Jetty 管理）、5-5（Segment 使用模型）的
  图内标注 `pdftotext` 抽不到；本卡只用了图题与正文图例，这四张图的图内细节仍是 UNKNOWN。图 5-1（UMDK
  功能架构）此后已渲染读过，图内分层记在 [UMS 卡](ums_socket_compatibility_over_ub.md)（标注【看图所得】），
  本卡正文仍只用它的图题与 p29 图例。
- **无任何数值**：全章没有时延、带宽、队列深度、Jetty/Segment 数量上限。`urma_perftest` 只是工具名，不含
  实测数据。硬件侧的「64 UB jetty」这类容量数字在 950 SPEC 卡上，不在标准里。
- **范围**：URPC（p34 §5.4）已另立 [URPC 平等函数调用编程模型](urpc_equal_function_call_channel_queue.md)——它的 Queue 正是
  映射到本卡的 Jetty，两卡接缝在那里；UMS（§5.5）已另立 [UMS（灵衢内存语义 Socket）：存量 Socket 应用接入 UB 的内核态兼容层](ums_socket_compatibility_over_ub.md)——
它在内核态落到的正是本卡的 `uburma&ubcore`，而本卡的「无连接」与它自带的连接管理是那处接缝。UB Memory 同步原语（Load/Store/Atomic*）是 950 SPEC
  侧的另一组语义，本章未写。

相关：[UB 双义术语表](../../glossaries/unified_bus_and_unified_buffer_terminology.md)——URMA 的定义与别名条目（本卡是它点名的「编程模型」那张卡）；不读它会把算子卡里的裸 `UB` 当成片上缓冲，或把 `urma_*` 标识符当接口契约。
[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)——950 芯片侧 SPEC 的 URMA/UBoE 数值与 `64 UB jetty` 资源上限；漏掉它会以为标准给了端口模式和数量，漏掉本卡则会把 SPEC 的缩写当成标准术语。
[本仓 UB 检索判定规则](unified_bus_reading_rules_in_this_corpus.md)——判定算子卡里的 `urma` 标识符属于哪一层；本卡提供它所缺的那一层接口语义，两卡缺一就会在"标识符不是契约"处停住。
[UB RAS 的故障三分类与两条上报通路](ub_ras_fault_classes_and_reporting_paths.md)——本卡给 Jetty/JFC 这些资源的**正常**语义，
那张给它们**出错时**的语义：`Jetty 或者 JFC 溢出`是协议 B 类故障（需处理该单元的全部资源），恢复接口是
`urma_get_async_event`/`urma_ack_async_event`（管理面）与 `urma_poll_jfc`/`urma_cr_status`（数据面）；
不读它就只知道怎么用、不知道出错时谁通知你、要清理到什么粒度。
[UB 内存管理的 Home/User 访存模型](ub_memory_home_user_access_paths.md)——第 4 章 §4.2.2 把「**URMA 引擎**」
点名为 User 侧异步访存的两种发起方式之一，而它要用的是内存侧的访存凭据多元组 `{EID，TokenID，UBA}`；
不读它会以为 Jetty/Segment 这一套就是远端内存的全部入口，漏掉 EXPORT/IMPORT 与 UB Decoder 那条同步通路。
