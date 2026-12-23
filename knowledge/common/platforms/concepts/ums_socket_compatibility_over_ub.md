---
type: Concept
title: UMS（灵衢内存语义 Socket）：存量 Socket 应用接入 UB 的内核态兼容层，分叉点在 Socket 抽象层
description: 《灵衢使能操作系统参考设计》第 5.5 章与第 2 章对 UMS 的原文口径：UMS 对接 Socket 抽象层实现 Socket 兼容能力，让使用现有 Socket 接口的应用改用高性能灵衢。第 57 页术语表给出展开「灵衢内存语义 socket（UB Memory based Socket）」。两种接入方式是改协议族 AF_INET 为 AF_UB，或在启动脚本前加 ums_run 包装（原文示例是 gaussdb）；第 2 章另给「应用程序无需修改指二进制无需修改」与「少量修改指通过 preload 或代码少量适配」两档口径的二分。图 5-1 与图 5-9 显示分叉点在内核态 Socket 抽象层：往下既可走 TCP/IP 协议栈到网卡，也可走 UMS 到 uburma&ubcore 再到 UDMA driver 与 UBPU；UMS 内部分 BUFFER 管理（发送/接收）与传输层（连接管理、数据收发）。维测工具 ums_admin 查 link id、link state、sndbuf cnt、rmb cnt。用于回答「存量 socket 应用怎么骑到 UB 上、要改什么、这一层在栈里的位置」。本卡是参考设计口径，不是接口规范：没有 AF_UB 取值、socket 选项、错误码，也没有任何时延、带宽或吞吐数值；UMS 能否跨超节点原文未写。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T14:18:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- UMS
- ums
- 灵衢内存语义 socket
- UB Memory based Socket
- 内存语义 Socket
- Socket 兼容
- Socket 兼容能力
- Socket 兼容层
- socket over UB
- socket 抽象层
- Socket 抽象层分叉
- AF_UB
- AF_INET 改 AF_UB
- 协议族类型
- ums_run
- ums_admin
- link state
- sndbuf cnt
- rmb cnt
- 存量 socket 应用
- 存量 TCP 应用
- TCP/IP APP
- 应用无需修改
- 二进制无需修改
- 少量修改
- preload 接入
- glibc socket 兼容
- 不改代码用 UB
- 老应用迁移到 UB
- 内核态 Socket 加速
- BUFFER 管理
- 传输层连接管理
- gaussdb
---

# UMS（灵衢内存语义 Socket）：存量 Socket 应用接入 UB 的内核态兼容层，分叉点在 Socket 抽象层

来源是《灵衢使能操作系统参考设计》（UB Software Reference Design for OS 2.0，CC BY 4.0，57 页）第 5.5 章
（第 38~39 页）、第 2 章（第 11 页）与第 57 页术语表，来源字节与同目录 sidecar 的 SHA-256 一致。本卡回答「这一层是什么、
怎么接入、在栈里站在哪」，**不是**写代码的依据。

## 1. 先解析名字：UMS 的展开不在第 5 章

第 57 页术语表：**`UMS` = 灵衢内存语义 socket（UB Memory based Socket）**。

§5.5 全章**没有**写出这个展开——只读第 5 章会把 UMS 当成一个无含义的缩写。名字本身就是一条断言：它是
**内存语义**的 socket，不是把 socket 报文塞进 UB 的隧道。

## 2. 它提供什么（p38 §5.5.1 原文）

> UMS 支持对接 Socket 抽象层，实现 Socket 兼容能力，保持现有 Socket 接口使用高性能灵衢，提升性能。

§5.5.2 的组件说明补一句机制：

> UMS：提供 Socket 兼容接口，**在内核态**使用 UB 的 **URMA Jetty 异步通信或 LD/ST 语义**进行通信性能加速。
> uburma&ubcore：内核态 URMA 组件，详见第 5.3 章节。

## 3. 栈内位置：分叉点在 Socket 抽象层（p28 图 5-1、p38 图 5-9，图内细节为【看图所得】）

两张图的图内文字 `pdftotext` 抽不到，下面的分层是**渲染页面逐字看图**得到的：

- **图 5-1（UMDK 功能架构）左列**：`TCP/IP APP、UB原生APP` →（`Socket API`）→ 用户态 `socket` →
  **内核态 `Socket抽象层`**，从这里分出**两条向下的路**：
  1. `TCP/IP协议栈` → `网卡驱动` → `网卡`（传统路径）；
  2. **`UMS`** → `uburma&ubcore` → `UDMA driver` → `UBPU（CPU/GPU/NPU/DPU/SSU/...）`。
- 图 5-1 里 **`UMS` 与 `kurpc` 并列**放在内核态 `Connection Mgmt & Communication` 框内，两者都汇入
  `uburma&ubcore`；标在箭头上的是 `URPC内核态API` 与 `URMA内核态API`。
- 图例把 `UMS`、`kurpc`、`uburma&ubcore`、`liburma`、`liburpc` 标为 **UB OS Component**（绿），
  `UDMA driver` 标为 **Vendor Component**，`socket`、`Socket抽象层`、`TCP/IP协议栈`、`网卡驱动` 标为
  **OS Component**——即 socket 侧是**既有 OS 组件**，UB 侧只插在它下面。
- 图 5-1 最右另有一条从用户态直达 `UBPU` 的 **`Load/Store`** 箭头；它属于 UB 原生应用那一列，
  **不是**从 UMS 画出来的。

**这就是「存量应用怎么骑到 UB 上」的机制答案**：应用侧的 `socket` 接口与 `Socket 抽象层`原样不动，
换掉的是抽象层**以下**那一段。

## 4. 模块构成（p38 图 5-9 UMS 模块架构，【看图所得】）

图 5-9 把 §5.5.2 正文没写的内部分工画了出来：`UMS` 盒子里只有两块——

| 子模块 | 图内细分 |
|---|---|
| **BUFFER 管理** | 发送、接收（两个环形标记） |
| **传输层** | 连接管理、数据收发 |

其下依次是 `uburma&ubcore` → `UDMA Driver` → `UBPU（CPU/GPU/NPU/DPU/SSU/...）`，与图 5-1 的 UMS 支路一致。

**一条派生观察（INFERENCE，非原文）**：URMA 自述**无连接**（p29 §5.3.1：「在应用之间无需建立端到端的
连接，大幅降低通信资源开销」），而 socket 是面向连接的接口。图 5-9 把**连接管理**画在 UMS 的传输层里，
说明这份连接状态是 UMS 自己维护的、不是从 URMA 继承的。原文没有这句因果，**是看图与 §5.3.1 并置后的推断**。

## 5. 两种接入方式（p39 §5.5.3 原文）

> 应用可以采用 2 种方式使用 ums：
> 1. 修改应用程序申请 Socket 时的协议族类型。
>    `socketfd = socket(AF_INET, SOCK_STREAM, 0)` → `socketfd = socket(AF_UB, SOCK_STREAM, 0)`
> 2. 修改启动脚本增加 `ums_run`。
>    `ums_run gaussdb -D /data2/lite/data -M primary`

第 2 章（p11）③ Communication 对同一件事给的是**改动量的二分**：

> socket：兼容已有 glibc 等提供 socket 接口的库，应用程序**无需修改或少量修改**（详见注 2）即可通过
> socket 接口实现**两个节点间**通信。
>
> 注 2：应用程序**无需修改指二进制无需修改**，直接可以运行并使用灵衢通信功能。**少量修改指通过 preload
> 或代码少量适配**可使用灵衢通信能力。

**两套说法的对应关系原文没有写**：哪一种方式算「无需修改」、`ums_run` 是不是注 2 说的 `preload`，
**UNKNOWN**，不要替原文配对。能确定的只有：方式 1 要动源码，方式 2 只动启动脚本。

## 6. 维测（p39 §5.5.4 原文）

> `ums_admin`：通过 `ums_admin` 查询通信链路状态信息，包括 **link id、link state、sndbuf cnt、rmb cnt** 等。

这四项是**链路状态**，不是性能计数：没有速率、没有时延、没有丢包。

## 失效边界

- **§5.5 全章没有任何性能数值。** 对第 38~39 页穷举：`Gbps`、`GB/s`、`TB/s`、`MB/s`、`<数字>ns`、
  `<数字>us/μs`、「带宽」、「吞吐」命中**均为 0**；「性能」3 次全是定性措辞（「高性能灵衢」「提升性能」
  「通信性能加速」）。同页区内唯一一次「时延」属 §5.4.4 的 `urpc_admin`，**不在本节**。因此本卡
  **不能**支撑任何加速比、MFU 或通信占比推算——原文说「提升性能」而不给数值。
- **跨超节点与否：UNKNOWN。** §5.5 全章 `超节点`、`跨超节点`、`UBoE` 命中**均为 0**；第 2 章对 socket
  只说「**两个节点间**通信」。注意同一页**对 UBComm Lib 却明写「超节点内节点间通信」**——两处限定语不同，
  但**「没加限定」不等于「可以跨」**，不要据此推 UMS 能跨超节点。要判某条链路能不能跨，见下方 scaling out 卡。
- **`TCP` 这个词只存在于图里。** 全文 `pdftotext` 对 `TCP` 命中 **0**，但图 5-1 与图 5-9 的顶框都写着
  `TCP/IP APP`。本卡用「存量 socket 应用 / TCP/IP 应用」这个说法的依据是**图内文字**【看图所得】，
  正文从未出现 `TCP`。
- **两种加速语义的选择条件未写。** §5.5.2 说 UMS 在内核态用「URMA Jetty 异步通信**或** LD/ST 语义」，
  但图 5-9 只画了一条经 `uburma&ubcore` 的下行路径，图 5-1 的 `Load/Store` 旁路画在 UB 原生应用那一列。
  **什么条件下走哪一种，原文没写，UNKNOWN。**
- **参考设计不是接口规范。** 没有 `AF_UB` 的取值与头文件、没有 socket 选项与错误码、没有 `ums_run` 的
  参数说明、没有版本门控。全文 `AF_UB` 只出现 **1 次**（就是那行示例），`gaussdb` 也只出现 1 次，是**举例**，
  不是支持清单。写代码请以 umdk 源码为准。
- **本文档未命名任何产品**（同族卡已穷举核过：`Ascend`/`昇腾`/`Atlas`/`950`/`910` 命中 0，仅版权页有商标
  声明）。卡上标 `a3` / `950` 的依据在文档之外（950 侧 SPEC 已绑定 UB 2.0/UBoE），不是本章说的。
- **版本**：这份参考设计是 **2.0**，灵衢基础规范当前为 **2.1**；跨版本差异未核。
- **范围**：本卡只覆盖 §5.5 与第 2 章 socket 条目。至此第 5 章三件套（URMA/URPC/UMS）在本仓齐了。

相关：[URMA 编程模型：Jetty、Segment、完成记录](urma_programming_model_jetty_segment_completion.md)——UMS 在内核态
落到的正是这张卡里的 `uburma&ubcore`；不读它会把 Socket 兼容当成一条独立传输，也会漏掉「URMA 无连接」
与 UMS 自带连接管理这处落差。
[URPC 平等函数调用编程模型：Channel、Queue 映射 Jetty](urpc_equal_function_call_channel_queue.md)——图 5-1 里
`UMS` 与 `kurpc` 是并列的两个内核态组件；两者的分工原文未写，缺这张卡就会把「RPC 语义」和「Socket 兼容」
混成一层。
[超节点 scaling out：可跨的边界由最窄的那一层决定](superpod_scaling_out_narrowest_layer_decides.md)——本卡给的是
socket 这一条控制/存量应用路径，判断某个通信能不能跨机、跨超节点要用那张卡的判据；只看本卡会把
「socket 能通」误读成「这条路能跨超节点」。
