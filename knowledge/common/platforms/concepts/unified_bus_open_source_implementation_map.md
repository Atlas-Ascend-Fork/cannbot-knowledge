---
type: Concept
title: UB（灵衢 / UnifiedBus）开源实现地图与读码入口
description: UB 互联的开源实现分内核态、用户态与集群服务三层，给出每层的仓库、路径与固定提交：openEuler 内核 drivers/ub（含 urma 下的 ubcore/uburma/ubagg/ulp、CONFIG_UB_URMA 门控）、用户态 umdk（URMA/CAM/URPC/ULOCK/USOCK）与 ubs-comm/libcdma/libummu；并勘误官方组件页上两个取不到仓的仓名（cdma/ummu 的实际仓名带 lib 前缀）。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/zh/software/ub-os-component
  role: primary
- resource: https://gitcode.com/openeuler/kernel/blob/2b50f1b30b6f6b508fec40de7337d1434bfff447/drivers/ub/Kconfig
  role: implementation
- resource: https://gitcode.com/openeuler/kernel/blob/2b50f1b30b6f6b508fec40de7337d1434bfff447/drivers/ub/Makefile
  role: implementation
- resource: https://gitcode.com/openeuler/kernel/blob/2b50f1b30b6f6b508fec40de7337d1434bfff447/drivers/ub/urma/Makefile
  role: implementation
- resource: https://gitcode.com/openeuler/umdk/blob/c96871f358246c04625edb6e288c0d4109c25d40/README.md
  role: primary
- resource: https://gitcode.com/openeuler/libcdma/blob/d41ea368ba9e7bc8cf846043c2867802f4d29ffd/README.md
  role: implementation
- resource: https://gitcode.com/openeuler/libummu/blob/1586fd035d292e3d47dfc3a80987b9fed12eef57/README.md
  role: implementation
created_at: '2026-11-14T21:08:00Z'
updated_at: '2026-11-15T16:56:00Z'
platforms: ["950"]
aliases:
- UB 源码在哪
- UnifiedBus 源码
- 灵衢 源码
- ubcore 源码
- uburma 源码
- liburma 从哪来
- umdk
- ubs-comm
- libcdma
- libummu
- CONFIG_UB_URMA
- drivers/ub
- openEuler UB
---

# UB（灵衢 / UnifiedBus）开源实现地图与读码入口

**要搞清 UB 的真实行为，读 openEuler，不要读本仓。** 本仓关于 UB 的内容只有三类：
950 白皮书的互联规格（厂商主张）、容器部署时的驱动库与设备节点现象、以及维测文件口径。
协议栈本身的实现是开源的，分三层，下表给出可读入口与**固定提交**。

本卡只定位代码与组件边界，不复述实现细节；UB 与片上 Unified Buffer 的名词消歧见
[UB 双义术语表](../../glossaries/unified_bus_and_unified_buffer_terminology.md)。

## 一、内核态：openEuler 内核 `drivers/ub/`

仓库 `https://gitcode.com/openeuler/kernel`，默认分支 `OLK-6.6`，固定提交
`2b50f1b30b6f6b508fec40de7337d1434bfff447`。

`drivers/ub/Makefile` 的实际组成——`ubus/`、`ubfi/`、`obmm/` 是 `obj-y` 恒编，其余由各自
`CONFIG` 门控：

| 目录 | 门控 | 职责（按官方组件页） |
|---|---|---|
| `drivers/ub/ubus/` | 恒编 | UB 总线枚举、设备创建与管理、错误处理、热插拔、中断 |
| `drivers/ub/ubfi/` | 恒编 | 解析 BIOS 上报的 UBRT 表，注册 platform device，创建 Bus Controller |
| `drivers/ub/obmm/` | 恒编 | 内存借出（EXPORT/IMPORT）与一致性维护接口，仅用于内存共享 |
| `drivers/ub/urma/` | `CONFIG_UB_URMA` | URMA 内核侧，下含 `ubcore/`、`ubagg/`、`uburma/`、`ulp/` |
| `drivers/ub/urma/hw/udma/` | `CONFIG_UB_UDMA` | 厂商 UDMA 设备驱动 |
| `drivers/ub/ubase/`、`cdma/`、`sentry/`、`ubdevshm/`、`ubmempfd/`、`ubaseproxy/` | 各自 `CONFIG_UB_*` | UBASE、CDMA、Sentry、设备共享内存、内存 pfd、UBASE 代理 |

两条来自 `drivers/ub/Kconfig` 原文的关键事实：

- `menuconfig UB` 的提示串是 `UB (UnifiedBus) support`，**`depends on ARM64`**，**`default n`**
  （"By Default this option is closed"）。即该提交上 UB 顶层开关仍限 ARM64 且默认关闭。
- `config UB_URMA` 是 `tristate`、**`default m`**，help 原文 "Unified remote memory access(URMA)
  support. This is the kernel side of the userspace urma support... You will also need **liburma
  from umdk**" —— 内核侧与用户态 umdk 的依赖关系由内核自己声明，不是推测。

另有官方组件页给出的非 `drivers/ub` 路径：`drivers/firmware/uvb`（内核态 UBIOS 协议）、
`drivers/fwctl/ub`（`ubctl` 工具的驱动）、`drivers/iommu/hisilicon/ummu-core`（TokenID 管理与
UnifiedBus Basic Specification 2.0 定义的高级能力配置）。

## 二、用户态：umdk 及其周边

仓库 `https://gitcode.com/openeuler/umdk`，分支 `master`，固定提交
`c96871f358246c04625edb6e288c0d4109c25d40`。README 自述为 "Lingqu UnifiedBus Memory
Development Kit"，以内存语义为核心，覆盖超节点内、服务器内卡间与数据中心网络。五个组件：

| 组件 | 职责（README 原文口径） |
|---|---|
| URMA | 统一内存语义，提供单边/双边/原子远程内存操作；分北向应用 API 与南向驱动 API |
| CAM | 超节点通信加速库，**北向对接 vllm、SGLang、VeRL，南向对接昇腾超节点硬件与组网** |
| URPC | 统一远程过程调用，主机间与设备间的 RPC 及加速；该层的编程语义见 [URPC 平等函数调用编程模型](urpc_equal_function_call_channel_queue.md) |
| ULOCK | 统一状态同步，含分布式锁（DLock） |
| USOCK | 兼容标准 socket API，使 TCP 应用零修改获得 UB 通信性能 |

模块加载顺序（README 安装段）：先 `ubfi` → `ummu-core` → `ummu` → `ubus` → 厂商 `hisi_ubus`
→ `ubase` → `unic` → `cdma`，装包后 `modprobe ubcore`、`modprobe uburma`，再 insmod `udma`；
需要多路径时 `modprobe ubagg`。构建要求 kernel 6.6，且依赖 `kernel-devel`
（README 注释原文："ubcore is necessary from openEuler kernel"）。

其余已核实存在的用户态仓：`https://gitcode.com/openeuler/ubs-comm`
（`f51cfac2497fb86d485416db6e161330a66d61b9`，基于超节点的 socket/verbs over UB 通信协议）、
`https://gitcode.com/openeuler/libcdma`（`d41ea368ba9e7bc8cf846043c2867802f4d29ffd`，用户态
CDMA 异步远程内存读写）、`https://gitcode.com/openeuler/libummu`、
`https://gitcode.com/openeuler/ubutils`、`https://gitcode.com/openeuler/ubctl`。

## 三、集群服务层

openEuler 的 UB Service Core 项目（SIG `sig-UB-ServiceCore`）给出五类集群级服务：
UBS Engine（内存与 DPU 资源池化调度、主节点选举、N-1 高可用，官方称其为 UB 计算系统的
控制面参考实现）、UBS Virt、UBS Mem、UBS Comm、UBS IO。

## 四、仓名勘误：官方组件页的两个仓名取不到仓

官方组件页把两个组件的仓库写成 `openeuler/cdma` 与 `openeuler/ummu`，而实际存在的仓是
**`openeuler/libcdma`** 与 **`openeuler/libummu`**（见本卡 `sources` 中的两个仓地址）。
照抄组件页的路径会得到不存在的仓；按 `lib` 前缀的实际仓名访问才取得到。两个实际仓的存在性绑定到
`libcdma` `d41ea368ba9e7bc8cf846043c2867802f4d29ffd` 与 `libummu` `1586fd035d292e3d47dfc3a80987b9fed12eef57`
（2026-11-15 解析默认分支 HEAD）。

## 失效边界

- 本卡是**代码位置与组件边界**，不是实现行为。`ubcore`、`uburma`、`ulp`、`ubagg` 的内部实现
  **未阅读**，任何关于其数据面行为、接口语义或性能的说法都不能引用本卡。
- **UnifiedBus 协议规范文档本身未绑定**。`ummu-core` 的职责描述提到 "UnifiedBus Basic
  Specification 2.0"，但本卡没有该文档的获取口径、版本与字节校验，规范条文一律 UNKNOWN。
- **CANN / HCCL 是否经 `liburma` 走 UB 未实测**。本仓只有"容器缺 `liburma`/`libummu` 时
  `Init UB context failed`"与"950DT 容器模板挂载 `/dev/ummu`、`/dev/uburma`"两类旁证，
  调用路径没有测量；设备节点与内核模块的对应关系是合理推断，不是读到的声明。
- 所有事实绑定到上述固定提交与 `OLK-6.6`/`master` 分支。官方组件页另称 OS 基线为
  openEuler 24.03 LTS SP3（首个支持超节点的版本，基于 6.6 内核增强）；换分支、换版本需重新核对。
- GitHub 上**没有找到官方 UB 组织仓**：`openeuler-mirror/kernel` 是内核镜像，
  `mushroomfu/unifiedbus_source` 是个人快照（自述 Snapshot），**不可作为权威来源引用**。
  Gitee 的 `openeuler/umdk` 已标注迁移，不要再当当前来源。

相关：[UB 双义术语表](../../glossaries/unified_bus_and_unified_buffer_terminology.md)——先判断手上的 UB 是总线还是片上缓冲；
[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)——UB 2.0 的白皮书 SPEC 数值；
[容器内 aclrtSetDevice 507033](../../../ops/ascendc/runbooks/runtime/507033_container_ascend_runtime_device_injection.md)——缺 liburma/libummu 时的现场症状。
[UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity](ub_device_management_standalone_vs_cluster.md)——本卡给 `drivers/ub/ubfi/`、`ubus/` 这些**代码在哪**，那张给同一层的**契约是什么**（UBRT、枚举、EID 分配、单机对集群的设备可见性）；只读本卡会把仓名和模块名当成行为声明。
