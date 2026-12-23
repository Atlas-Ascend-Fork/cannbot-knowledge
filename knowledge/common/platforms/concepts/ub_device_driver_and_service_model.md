---
type: Concept
title: UB 设备驱动模型与服务模型：ub_bus_type / ub_entity / ub_driver 与 probe、remove 的调用序
description: 《灵衢使能操作系统参考设计》第 3 章对 UB 驱动框架的原文口径。UB 走 Linux 内核标准的 Bus/Device/Driver 模型，新增 ub_bus_type 实体在 OS 启动阶段注册 UB 总线，新增 struct ub_entity 包含 struct device 描述 UB Entity（协议中每个 UB Entity 都会实例化一个），新增 struct ub_driver 包含 struct device_driver。驱动用 ub_register_driver 注册，probe 里的顺序是先 ub_set_hostinfo 设主机信息例如 EID、再 ub_entity_enable 启用 Entity、再 ub_iomap 映射资源空间、再访问配置空间初始化、再 request_irq、最后注册到 nvme 或 netdev 等子系统；remove 按相反次序走回去。另有一条独立的服务总线 ub_service，Bus Controller 与 UB Switch 这类组件把 RAS、hotplug 等公共服务注册上去，该 bus_type 仅定义 match，按 u32 service 服务类型做 ID 匹配。设备树落在 /sys/bus/ub 与 /sys/bus/ub_service；服务设备名「entity 号与 service 号」的复合形式是据图 3-5 单个示例结点（00001:service002）看图推断，原文正文未给命名格式说明，且图 3-5 的总线标签与 §3.4 目录标注存在图文不一致。维测入口是 lsub、setub、sysfs 的 EID/UPI/GUID 与 dmesg。用于回答「写一个 UB 设备驱动要按什么顺序调什么、服务驱动和设备驱动是不是一回事」。本卡不给函数签名与错误码，参考设计没有。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/docs/zh/file/UB-Software-Reference-Design-for-OS-2.0-zh.pdf/2.0.0
  role: primary
created_at: '2026-11-15T16:53:00Z'
updated_at: '2026-12-19T07:37:04Z'
platforms: [a3, "950"]
aliases:
- ub_bus_type
- ub_entity
- struct ub_entity
- ub_driver
- struct ub_driver
- ub_register_driver
- ub_unregister_driver
- ub_set_hostinfo
- ub_unset_hostinfo
- ub_entity_enable
- ub_iomap
- ub_service
- ub_service_bus_type
- ub_service_device
- ub_service_driver
- ub_service_driver_register
- ub_service_driver_unregister
- serviceID
- service 类型匹配
- UB 设备树
- UB 服务设备树
- /sys/bus/ub
- /sys/bus/ub_service
- lsub
- setub
- ubutils
- UPI
- GUID
- dmesg UB
- UB 驱动怎么写
- UB 驱动 probe 顺序
- UB 驱动 remove 顺序
- RAS
- hotplug
- 热插拔服务
- ubase
- ub-hotplug
---

# UB 设备驱动模型与服务模型：ub_bus_type / ub_entity / ub_driver 与 probe、remove 的调用序

来源是《灵衢使能操作系统参考设计》（CC BY 4.0）§3.2.2、§3.2.3、§3.3、§3.4，第 14~17 页。
来源字节与同目录 sidecar 的 SHA-256 一致。

## 一、设备驱动模型：三个新数据结构（§3.2.2，第 14 页）

「UB 设备驱动模型采用 Linux 内核的驱动模型……遵从驱动模型的 Bus/Device/Driver 设计」，新增三者：

1. `ub_bus_type` 实体——「实现驱动模型中 `bus_type` 定义的操作集合，**在 OS 启动阶段将 UB 总线
   注册到系统中**」。
2. `struct ub_entity`（包含 `struct device`）——描述 UB Entity，「**协议中每个 UB Entity 都会
   实例化一个 `ub_entity`**」。
3. `struct ub_driver`（包含 `struct device_driver`）——描述 UB Entity 驱动。

「UB Entity 插入后，会生成对应的 `ub_entity`，设备管理**自动匹配**对应的设备驱动 `ub_driver`，对用户呈现如下设备树」

## 二、设备树：UB 与 PCI 并排挂在 /sys/bus/ 下（图 3-3，【看图所得】，第 15 页）

图内文字 `pdftotext` 抽不到，故渲染该页逐字读：

```
/sys/bus/
├── pci              (OS Component)
│   ├── devices → 0000:00:04.0
│   └── drivers → uhci_hcd
└── ub               (UB OS Component)
    ├── devices → 0001            (Vendor Component)
    └── drivers → ubase           (Vendor Component)
```

三条可用的读法：**UB 是和 `pci` 平级的一条总线**，目录结构完全照搬 `devices`/`drivers`；
**设备号形态不同**，PCI 是 BDF `0000:00:04.0`，UB 是短号 `0001`；
**总线与目录是 UB OS 组件，叶子（具体设备与驱动）是 Vendor 组件**——图里 `0001` 与 `ubase` 都标黄。

## 三、服务模型：另一条只做匹配的总线（§3.2.3，第 15~16 页）

「UB 设备服务管理用于在 UB 组件(如 **Bus Controller、UB Switch**)驱动中注册公共的 UB 设备服务，
比如 **RAS、热插拔**等。设备服务在 UB 组件驱动中根据组件能力注册到 `ub_service` 总线，
并与 UB 设备服务驱动进行匹配」。三个数据结构与设备侧同构：服务总线实体、
`struct ub_service_device`（含 `struct device`，「针对协议中 RAS、hotplug 等创建 `ub_service_device` 实例」）、
`struct ub_service_driver`（含 `struct device_driver`）。

关键限定：「此框架**仅提供服务的注册/注销功能**，因此 `bus_type` **仅定义了 match 操作接口**，
此接口采用 **ID 匹配机制，依据 service 的服务类型进行匹配**，对用户呈现如下设备树」

图 3-4「UB 设备服务模型」（**【看图所得】**，第 15 页）给出正文没有的**字段级**信息：

- `struct ub_service_driver` 内有 `u32 service;` 与一个 `probe`，其形参是 `struct ub_service_device *dev`；
- `struct ub_service_device` 内有 `struct ub_entity *uentity;`、`u32 service;`、`void *priv_data;`；
- 厂商侧以 `struct xxx_ub_service_driver` / `struct xxx_ub_service_device` 内嵌上述结构的方式扩展。

**两边都带 `u32 service` 这一点，正是正文所说「依据 service 的服务类型进行匹配」的落点**；
而 `ub_service_device` 持有 `struct ub_entity *uentity`，说明一个服务实例始终挂在某个 Entity 上。

服务设备树（图 3-5，**【看图所得】**，第 16 页）：`devices` 下是 `00001:service002`，
`drivers` 下是 `ub-hotplug`（Vendor Component）。**据这一个示例结点推断，服务设备名是「entity 号 : service 号」的复合形式**（原文正文未给出命名格式的文字说明，此处是看图推断），
与上面两个字段一一对应。

## 四、使用流程：probe 与 remove 的调用序（§3.3，第 16~17 页）

注册用 `ub_register_driver`（「一般在驱动模块的 init 函数中调用」）。
总线探测到设备并匹配到驱动后，probe 里通常依次：

1. `ub_set_hostinfo` 设置主机信息，**例如 EID**；
2. `ub_entity_enable` 启用 UB Entity；
3. `ub_iomap` 映射资源空间；
4. 访问设备配置空间进行设备初始化；
5. `request_irq` 注册 IRQ 处理程序；
6. 注册到其他子系统（原文举例 **nvme 或 netdev**）。

remove 里按相反方向走回去：从其他子系统取消注册 → 禁用 IRQ 并 `free_irq` → `iounmap` 释放资源空间
→ 调用 `ub_entity_enable` **禁用**设备 → `ub_unset_hostinfo` 清除主机信息；整个模块卸载时
`ub_unregister_driver`。原文另有一条注：「**上述步骤并非所有驱动程序都需要调用**，驱动开发者需要
根据自己的设备功能和设计调整初始化和移除步骤。」

服务驱动侧（§3.3.2）：注册 → 「当对应的 UB 组件设备被探测到后，`ub_service_bus_type` 总线会使用
**serviceID** 匹配对应的驱动，匹配后，则调用对应驱动的 `probe` 函数进行服务初始化」→ 组件设备移除时
执行 `remove` → 卸载模块时 `ub_service_driver_unregister`。

## 五、维测入口（§3.4，第 17 页）

- `ubutils` 给管理员查询与配置 UB Entity 信息和拓扑：**`lsub` 看设备拓扑与设备配置空间，
  `setub` 配置设备空间**。
- sysfs 供管理员查询 UB Entity 信息，原文点名 **`EID`/`UPI`/`GUID`**。
- 设备驱动与服务驱动在初始化、移除等动作会打印日志，用 **`dmesg`** 查。
- 用户态可通过 **`/sys/bus/ub`** 和 **`/sys/bus/ub_service`** 两个目录「查询设备树、设备属性或控制设备
  （**因设备而异**）」。

## 六、原文自身的三处不一致，按原样记录，不替它改

1. **`serivce` 拼写**：§3.2.3 第 1 条写的是 `struct ub_serivce_bus_type`，§3.3.2 第 1 步写的是
   `ub_serivce_driver_register`，而同节第 4 步写的是 `ub_service_driver_unregister`（拼写正确）。
   同一节内注册与注销两端拼法不同。按正确拼写 `ub_service_*` 理解，但**不要据本卡断言真实符号名**。
2. **`ub_entity_enable` 同名承担启用与禁用**：probe 第 2 步「调用 `ub_entity_enable` 启用 UB Entity」，
   remove 第 4 步「调用 `ub_entity_enable` 禁用设备」。原文没有给出区分两者的参数，是 **UNKNOWN**。
3. **图 3-4 里的 `probe` 原型写作 `struct int (*probe)(...)`**，`struct int` 不是合法 C。
   图里的类型写法不能当作声明使用。

另有一处图文不一致：§3.4 明确两个目录是 `/sys/bus/ub` 与 `/sys/bus/ub_service`，而**图 3-5 的
总线节点标的是 `ub` 而非 `ub_service`**。其下的 `00001:service002`、`ub-hotplug` 都是服务层对象，
因此图上的 `ub` 很可能是从图 3-3 沿用的标注——但这是 **INFERENCE，不是原文**；路径以 §3.4 为准。

## 七、适用边界与未知

- **没有函数签名、参数、返回值和错误码**，也没有头文件路径与版本门控。写代码请以实际内核源码为准。
- **没有任何数值**：没有 Entity 数量上限、probe 耗时、中断数。本卡不能用于容量或性能判断。
- **协议细节在签协议门后**：服务类型的取值、RAS 的具体机制归《灵衢基础规范 2.0》，
  该文档许可协议 §4.2 禁止摘引，本仓永不可据它立卡，故这些是 UNKNOWN 不是「没有」。
- **参考设计不是产品能力声明**：不要据本卡断言某台机器上存在 `/sys/bus/ub` 或 `ubase` 驱动。
- **未读**：图 3-2（UB 设备驱动模型）本卡未渲染，其图内细节仍是 UNKNOWN。

## 相关

- [UB 设备管理：单机独享全部设备，集群只拿到分配给本节点的 UB Entity](ub_device_management_standalone_vs_cluster.md)——
  那张说设备从哪来、谁分配、枚举期怎么分 EID，本卡说驱动怎么接上去。
  **漏读的后果**：以为 probe 里 `ub_set_hostinfo` 的 EID 是驱动自己取的，而它来自枚举期分配。
- [UB 内存管理的 Home/User 访存模型：四类导出接口、访存凭据多元组与两种上线形态](ub_memory_home_user_access_paths.md)——
  本卡 probe 第 1 步设置的 EID，就是那张卡访存凭据 `{EID，TokenID，UBA}` 的第一个字段。
  **漏读的后果**：把设备驱动层的 EID 和访存层的 EID 当成两个不相干的标识。
