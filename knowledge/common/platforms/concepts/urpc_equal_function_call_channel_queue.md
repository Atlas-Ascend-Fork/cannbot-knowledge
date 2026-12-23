---
type: Concept
title: URPC 平等函数调用编程模型：Channel、Queue 映射 Jetty、函数注册与执行返回（开放标准口径）
description: 《灵衢使能操作系统参考设计》第 5.4 章对 URPC（灵衢统一远程过程调用）的原文口径：它在 URMA 内存语义之上定义 UBPU 之间的互访协议，把任意硬件组件间的工作关系描述为基于内存对象的函数调用；两个特点是平等函数调用（去 CPU 中心化，任一类型 UBPU 可直接调用另一类型）与引用传参（Worker 按参数地址自行搬移数据）。给出 liburpc/kurpc 的用户态与内核态双入口、14 步使用流程、Channel 无损承载 Request/Ack/Response、Queue 按模式映射 Jetty 或 Memory、以及 urpc_admin 维测。用于回答「URPC 这一层提供什么语义、它和 URMA/Jetty 是什么关系、一次远程函数调用要按什么顺序建链」。本卡是参考设计口径，不是接口规范：没有函数签名、参数、错误码，也没有任何时延、带宽或吞吐数值。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T10:30:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- URPC
- urpc
- 统一远程过程调用
- 灵衢统一远程过程调用
- 远程过程调用
- RPC 语义
- 平等函数调用
- 引用传参
- 去 CPU 中心化
- UBPU 互访
- UBPU 之间互访协议
- liburpc
- kurpc
- URPC 用户态 API
- URPC 内核态 API
- 北向 URPC 编程接口
- URPC Channel
- URPC Queue
- URPC Request
- URPC Ack
- URPC Response
- 无损通道
- urpc_init
- urpc_func_register
- urpc_channel_create
- urpc_queue_create
- urpc_server_start
- urpc_channel_queue_add
- urpc_channel_server_attach
- urpc_channel_queue_query
- urpc_func_call
- urpc_func_poll
- urpc_fun_poll
- urpc_func_exec
- urpc_func_return
- urpc_admin
- 函数注册
- 函数调用
- 函数执行
- 函数返回
- 分段时延统计
- 协议转换开销
- 内存对象的函数调用
- UDMA driver
- User UDMA driver
- UMDK
---

# URPC 平等函数调用编程模型：Channel、Queue 映射 Jetty、函数注册与执行返回（开放标准口径）

URMA 解决的是「远端内存怎么读写」，URPC 解决的是「远端的一段功能怎么被调用」。本卡只记《灵衢使能
操作系统参考设计》2.0 第 5.4 章（第 34~38 页）的原文口径，来源是 CC BY 4.0 文档，可对外引用。

## 1. 它要解决的问题（p34 §5.4.1）

原文的出发点是一处**残留开销**：URMA 已经在灵衢平等架构的服务器、机架和集群内，提供了 CPU、GPU、
NPU 之间平等的内存语义通信，「但是在功能层存在不同的协议，XPU 与 XPU 之间进行相互访问操作需要协议
转换开销」。

URPC 就是为消除这层开销而定义的 **UBPU 之间互访协议**。原文的定位句很宽：「灵衢体系下，任意硬件组件
之间的工作关系，均可由 URPC 描述为基于内存对象的函数调用关系」。

## 2. 两个特点（p34 §5.4.1 原文编号）

1. **平等函数调用**：去 CPU 中心化，任一类型 UBPU 可以直接发起对其他类型 UBPU 的函数调用。
2. **引用传参**：支持 Worker 基于参数引用（参数数据地址）发起参数数据搬移。

第 2 点是读懂这一层的关键：调用方传的是**地址**，不是数据；真正的搬移由执行侧（Worker）按该地址发起。
所以一次 URPC 调用的控制信息量与它搬动的数据量**不成正比**，不能按「RPC 消息大小」估算这一层的代价。

## 3. 模块架构（p35 §5.4.2 与图 5-6，图内细节为【看图所得】）

正文只列了三类组件：

- **UDMA driver & User UDMA driver**：由硬件供应商提供的设备驱动，可分别在用户态和内核态接入 UMDK。
- **ubcore & liburma**：内核态与用户态两部分，详见第 5.3 章（即 URMA 那一层）。
- **kurpc & liburpc**：内核态与用户态。提供易用、统一、高效的远程过程调用语义实现数据中心通信，
  为应用提供**北向 URPC 编程接口**。

图 5-6 另外给出三件正文没写的事实（渲染该页逐字看图所得，`pdftotext` 抽不到图内文字）：

- **双入口**：图中标出 `URPC用户态API` 与 `URPC内核态API` 两个北向入口，分别进 `liburpc`（用户态，
  被图中标为 `存储APP`、`AI APP` 等的上层应用直接调用【看图所得】）与 `kurpc`（内核态，被 `Kernel Module` 调用）。
- **URPC 叠在 URMA 之上**：`liburpc` → `liburma` → `User UDMA driver` → UBPU；内核侧
  `kurpc` → `ubcore` → `UDMA driver` → UBPU。URPC 不是 URMA 的替代，是它的上层。
- **控制面与数据面分离**：图例把箭头分为**控制面**与**数据面**两色，数据面可从 APP 经 `liburma` /
  `User UDMA driver` 直达 UBPU，不经过 `liburpc`；图左另有一条 `Load/Store` 路径绕开整个软件栈直达
  UBPU。这与第 2 节「引用传参」是同一件事的两种画法：**调用走控制面，数据不走**。
- 图中 UBPU 括注为 `CPU/GPU/NPU/DPU/SSU/…`；组件按 `OS Component` / `UB OS Component` /
  `Vendor Component` / `Other component` 分色，`liburpc`、`kurpc`、`liburma`、`ubcore` 属 UB OS
  Component，两个 UDMA driver 属 Vendor Component。

## 4. 使用流程：14 步（pp.36~37 §5.4.3）

原文按 client/server 合并编号，顺序即建链顺序：

| # | 调用 | 侧 | 原文要点 |
|---|---|---|---|
| 1 | `urpc_init` | client & server | 初始化必要的资源 |
| 2 | `urpc_func_register` | server | 注册定制函数，**获取函数 id** |
| 3 | `urpc_channel_create` | client | 创建一个 channel |
| 4 | `urpc_queue_create` | client & server | 创建 queue，**基于传入的模式初始化对应传输层资源（Jetty 或 Memory）** |
| 5 | `urpc_server_start` | server | 资源创建完毕，启动监听线程，允许 client 来 attach |
| 6 | `urpc_channel_queue_add` | client | 将**本地** queue 加入 channel |
| 7 | `urpc_channel_server_attach` | client | channel 挂载到一个 server；client queue 信息交换给 server 并在 server 侧建链，server 的 queue 信息**以及函数信息**交换回 client |
| 8 | `urpc_channel_queue_query` | client | 从 channel 查询 server 交换过来的**远端** queue 信息 |
| 9 | `urpc_channel_queue_add` | client | 将**远端** queue 加入 channel，在 client 侧对 server 的 queue 建链 |
| 10 | `urpc_func_call` | client APP | 发起一个函数调用 |
| 11 | `urpc_fun_poll` | worker | poll 获取 req（参数）、func_id 等函数执行的必要信息 |
| 12 | `urpc_func_exec` | worker | 基于 func_id 和 req 执行定制函数，**回调注册的定制函数**，获取 rsp |
| 13 | `urpc_func_return` | worker | 将 rsp 返回 client 侧 |
| 14 | `urpc_fun_poll` | client APP | 获取 rsp **以及可以释放的 req**，处理 rsp 并释放 req |

两处容易踩的顺序约束：`urpc_channel_queue_add` 出现**两次**（第 6 步加本地、第 9 步加远端），中间必须隔着
attach 与 query——因为远端 queue 信息是 attach 时才换回来的；而函数 id 是 server 在第 2 步注册时产生、
第 7 步随 attach **一并换回 client** 的，client 不另行查询。

第 14 步说明 req 的生命周期由**发起方**回收，且回收时机由 poll 返回的「可以释放」信号决定，不是调用返回
即可释放——与 URMA「操作返回成功仅表示命令已经添加到发送或者接受队列，并不意味着已经全部完成」
是同一种异步纪律。

## 5. 各阶段的原文定义（p37~38 §5.4.3.1~§5.4.3.6）

- **Channel（§5.4.3.1，图 5-8）**：「URPC Channel 是在 Client、Server 之间**无损**传递 URPC
  Request/Ack/Response 的抽象通道」。Client 通过它发 Request，并**从同一个 Channel** 读取 Server 返回的
  对应 Ack/Response。建立三步：create → `urpc_channel_server_attach` 连远端 server → 把本地与远端
  queue 都 add 进来。
- **Queue（§5.4.3.2）**：「Queue 是一份源端或者目的端传输资源，不同场景可映射不同的实体（**Jetty**）」。
  Client 与 Server **都要**调用 `urpc_queue_create`。这句与第 4 步的「Jetty 或 Memory」合起来，就是 URPC
  与 URMA 的接缝：URPC 的 Queue 不是新资源类，是对 URMA Jetty（或纯内存）的一层映射。
- **函数注册（§5.4.3.3）**：Server 端调用 `urpc_func_register`。
- **函数调用（§5.4.3.4）**：`urpc_func_call` 发起；`urpc_func_poll` 获取执行结果。
- **函数执行（§5.4.3.5）**：`urpc_func_poll` 接收请求；`urpc_func_exec` 执行一个已注册的函数并获得结果。
- **函数返回（§5.4.3.6）**：`urpc_func_return` 把执行结果返回到发起方。

## 6. 维测（p38 §5.4.4）

`urpc_admin`：URPC 运行过程中会记录**报文统计、内存占用**等信息，并可**动态开启分段时延统计**；通过
`urpc_admin` 工具进行相关查询和问题定位。这是本章唯一与"时延"有关的内容，它是**工具能力**，不是数值。

## 失效边界

- **全章没有任何性能数值。** 对 §5.4 正文（第 34~38 页）穷举：`Gbps`、`GB/s`、`TB/s`、`<数字>ns`、
  `<数字>us/μs` 命中**均为 0**；「时延/带宽/性能」在 §5.4 内只命中 1 次，就是上面那句
  「动态开启分段时延统计」。因此本卡**不能**用来估算一次远程调用的开销、也不能支撑任何 MFU 或通信占比
  推算。（同一页区内 `urma_perftest` 的时延/带宽字样属 §5.3.4，`Socket`/高性能字样属 §5.5，都不在本卡范围。）
- **符号拼写在原文内部就不一致**：第 11、14 步写 `urpc_fun_poll`（无 c），而 §5.4.3.4 与 §5.4.3.5 写
  `urpc_func_poll`。**这份文档不能确定该符号的准确拼写**，两种写法都已进本卡 aliases；写代码前必须以
  umdk 头文件为准，不要从本卡抄符号。
- **参考设计不是接口规范。** 原文不给函数签名、参数、返回值、错误码、头文件与版本门控；`urpc_*` 名字
  取自使用流程叙述。要写代码请去 umdk 源码（入口见下方「相关」）。
- **本文档未命名任何产品。** 第 5.4 章没有出现任何昇腾/Atlas/950 型号，也**没有任何一句说明昇腾侧是否
  实现 URPC**。卡上标 `a3` / `950` 的依据在文档之外（950 侧 SPEC 已绑定 UB 2.0/UBoE），不是本章说的；
  把本卡当作「昇腾支持 URPC」的证据是误用。
- **图内细节的来源**：图 5-6 的分层、双入口、控制/数据面分色与 `Load/Store` 旁路是**渲染页面看图所得**，
  不是正文；图 5-7（使用流程时序图）与正文 14 步一致，本卡以正文为准；图 5-8（Channel 逻辑图）未取图内细节。
- **版本**：这份参考设计是 **2.0**，灵衢基础规范当前为 **2.1**；跨版本差异未核。
- **范围**：§5.5 UMS（Socket 兼容）不在本卡，已另立 [UMS（灵衢内存语义 Socket）](ums_socket_compatibility_over_ub.md)；
  **URPC 与 UMS 的分工本章未写**——只知道图 5-1 把 `kurpc` 与 `UMS` 并列画在内核态同一个
  `Connection Mgmt & Communication` 框内、两者同经 `uburma&ubcore`，谁该承载什么流量原文没有给判据。

相关：[URMA 编程模型：Jetty、Segment、完成记录](urma_programming_model_jetty_segment_completion.md)——URPC 的
Queue 正是映射到这张卡里的 Jetty；不读它会把 URPC Queue 当成独立资源类，也会漏掉「操作返回成功仅表示命令已经添加到发送或者接受队列，
并不意味着已经全部完成」这条贯穿两层的异步纪律。
[UB（灵衢 / UnifiedBus）开源实现地图](unified_bus_open_source_implementation_map.md)——`liburpc`/`kurpc`
在 umdk 中的实际仓库与路径；漏掉它就会拿本卡的参考设计口径去当接口契约写代码。
[本仓 UB 检索判定规则](unified_bus_reading_rules_in_this_corpus.md)——判定一个 `urpc`/`urma` 标识符属于哪一层；
两卡缺一就会在「标识符不是契约」处停住。
