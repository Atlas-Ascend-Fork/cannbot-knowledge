---
type: Concept
title: msnpureport 设备维测手册：导出、配置、产物与故障排查
description: 覆盖 msnpureport 单次导出、常驻导出、脚本导出、配置查询与设置、工具日志、产物目录和常见故障排查，保留 root 与容器边界、Device 逻辑 ID 语义、并发限制、定位配置恢复规则和产品支持差异。
tags: [task.debugging, task.lookup, topic.implementation.debugging, topic.architecture]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/export-one-time.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/export-permanent.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/auto-export-script.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/config-query.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/config-set-log.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/config-set-aicore.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/tool-log-config.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/output-layout.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/product-support.md
    role: constraint
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-msnpureport/references/troubleshooting.md
    role: supporting
created_at: "2026-12-19T07:53:00Z"
updated_at: "2026-12-24T06:20:00Z"
platforms: ["950", a3, a2]
aliases: [msnpureport, Device 侧日志导出, 黑匣子, stackcore, vmcore, 常驻导出]
---

# msnpureport 设备维测手册：导出、配置、产物与故障排查

msnpureport 是驱动内置的 Device 侧维测工具，用于在 Host 上导出 Control CPU 与非 Control CPU 系统日志、黑匣子、coredump 调用栈、Host 驱动内核日志等材料，并查询或设置 Device 日志级别、AI Core 维测配置。本卡是固定提交参考文档的使用手册；命令路由的短摘要见既有卡 [msnpureport Device 侧维测信息导出与配置命令](msnpureport_export_and_device_config.md)。

## 能力总览

| 目标 | 命令入口 | 关键边界 |
| --- | --- | --- |
| 一次性导出现有 Device 维测材料 | `msnpureport report [options]` | root；普通容器仅 Host 驱动内核日志 |
| 任务运行前布防并连续导出 | `msnpureport report --permanent [options]` | 一个 Device 不支持并发；普通容器不支持 |
| 按间隔脚本化导出并自动老化 | `msnpureport_auto_export.sh <interval> <capacity> <path>` | 脚本不支持容器；不建议并发 |
| 查询 Device 维测配置 | `msnpureport config --get [--device <id>]` | 不指定 Device 时默认 Device 0 |
| 设置日志级别 | `msnpureport config --set --log ...` | 可用模块名先从查询输出确认 |
| 设置 AI Core 维测配置 | `config --set --accelerator_recover\|--singlecommit\|--aic_switch\|--aiv_switch\|--icachecheck` | 建议业务退出后执行，定位后恢复 |
| 控制工具自身日志 | `report --print <0\|1>`、`report --log_level <level>` | 不影响 Device 侧系统日志 |
| 查看帮助与版本 | `msnpureport help\|version`、`<subcommand> --help` | 无权限限制 |

msnpureport 仅适用于 Ascend EP 形态，不支持昇腾虚拟化实例。工具位于 Driver 安装目录 `driver/tools/`；容器场景需将 `/usr/local/Ascend/driver/tools` 加入 PATH，并给命令加 `--docker`。单次导出与常驻导出要求 root 执行，且当前目录不能让普通用户访问；脚本导出对日志存储路径有同样的权限要求，应避开加锁目录。

## 导出模式

### 单次导出

```sh
msnpureport report [options]
```

`msnpureport report` 为方式一；不带子命令的 `msnpureport [options]` 为方式二，导出能力一致，`-d/--device` 仅支持通过方式一传入。部分产品存在 SMP 工作模式（多个 Device 共用一个 OS 组成一组），此时指定组内任意 Device ID 会导出该 OS 下所有 Device 的日志。

不指定导出范围参数时已包含系统日志、coredump 调用栈、黑匣子日志、事件调度维测、Host 驱动内核日志和 Device OS 日志。`-a` 在此基础上增加黑匣子设备事件信息，`-f` 再增加黑匣子存储空间中的历史维测信息。三者的差异只集中在黑匣子材料，不要用 `-f` 代表“更完整的所有日志”。

| `-t` | 导出内容 | 约束 |
| --- | --- | --- |
| 0 | 系统日志、coredump 调用栈、事件调度、Host 驱动内核日志、Device OS 日志，含黑匣子日志和黑匣子设备事件信息，不含黑匣子存储空间中的历史维测信息 | 不指定导出范围时不含黑匣子设备事件。显式指定 `-t 0` 时包含设备事件，不含黑匣子存储空间中的历史维测信息 |
| 1 | 系统日志、事件调度、Device OS 与其他模块日志 | 模块日志因产品而异 |
| 2 | 黑匣子、黑匣子设备事件、历史维测信息；A2/A3 训练及推理系列还包含当前硬件寄存器信息 | 不支持多进程并发；A2/A3 导出后建议复位芯片 |
| 3 | Device 进程 coredump 调用栈 | — |
| 4 | vmcore | 不支持多进程并发；仅部分产品在 Device OS 心跳丢失时生成 |
| 5 | DVPP、TEE、驱动 proc 等模块日志 | 支持面因产品而异 |
| 6 | Unified Bus 维测信息 | 仅 Ascend 950PR/950DT |
| 7 | AO 区日志 | 仅 Ascend 950PR/950DT |
| 8 | AO 计数 | 仅 Ascend 950PR/950DT |
| 9 | 串口录音 | 仅 Ascend 950PR/950DT |

单次导出支持多进程，建议不超过 4 个；不要在同一路径同一时刻并发导出，避免时间戳目录冲突。黑匣子导出卡住或很慢时，可按目标环境文档执行 `npu-smi set -t reset -i <id> -c <chip_id>` 复位芯片后重试。

### 常驻导出

```sh
msnpureport report --permanent [options]
```

在训练或推理任务启动前执行，用于避免任务过长导致 Device 日志老化或 Device 异常后无法导出。终止时用 `Ctrl+C` 或 `kill -15 <pid>`；PID 可通过 `ps -elf | grep msnpureport` 查询。

数量参数在文件超过设定值后覆盖最早文件；大小参数在单文件超过设定值后滚动新文件。常用控制包括 `--sys_log_num/--sys_log_size`、`--event_log_num/--event_log_size`、`--sec_log_num/--sec_log_size`、`--fw_log_num/--fw_log_size`、`--stackcore_num`、`--bbox_num`、`--fault_event_num`、`--slogd_log_num`、`--app_dir_num`。默认值通常为 10，`stackcore_num` 为 50，`bbox_num` 为 1000，`fault_event_num` 为 10，`slogd_log_num` 为 2，`app_dir_num` 为 8；取值范围以当前版本帮助为准。

`-o/--output` 只能填已存在的相对路径，且不建议指向单次导出留下的时间戳目录。

### 脚本导出

```sh
{Driver安装目录}/driver/tools/msnpureport_auto_export.sh <timeInterval> <logAbsolutePathCapacity> <logAbsolutePath> [logClearFlag]
```

脚本适用于需要自动容量管理与老化的场景，命令行常驻导出更推荐。脚本只接受绝对路径，目录不存在会创建；日志存储路径须满足权限要求且避开加锁目录。`logClearFlag` 默认为 1，即启动时清空路径下旧日志，需保留旧日志时显式设为 0。目录占用超过配置容量一半时，`msnpureport_log_new` 会被移动到 `msnpureport_log_old`，并清空更旧的一轮，因此规划磁盘时按配置容量预留。

`history.log` 与 `message.log` 在 Device 侧同名文件内老化，多次导出后需追加并去重成 `history_new.log`、`message_new.log`；其他按时间戳覆盖的日志直接拷贝覆盖即可。

## 配置查询与设置

```sh
msnpureport config --get [--device <deviceId>]
msnpureport config --set --log -g info
msnpureport config --set --log -m CCE:debug
msnpureport config --set --log -e enable
```

`config --get` 输出 icache 校验范围、TaskSchedule 自动复位、AIC/AIV coremask、AI Core singlecommit、全局日志级别、Event 日志和模块日志级别。可用模块名以输出中的 `Module [xxx]` 为准，不要凭记忆猜测。

| 配置 | 定位用途 | 恢复方式 |
| --- | --- | --- |
| `--accelerator_recover 0` | 保留异常现场以导出更精确寄存器信息 | 必须重启运行环境；重启后默认自动复位 |
| `--singlecommit 1` | AI Core 内部多指令串行执行 | 设为 0，或重启环境 |
| `--aic_switch 0 --coreid <ids>` | 屏蔽指定 AIC 排查坏核 | `--aic_switch 1 --coreid 0xFFFF`，或重启 |
| `--aiv_switch 0 --coreid <ids>` | 屏蔽指定 AIV 排查坏核 | `--aiv_switch 1 --coreid 0xFFFF`，或重启 |
| `--icachecheck <KB>` | 检查出错 PC 附近 icache 与 GM 一致性 | 先记录原值，定位后恢复 |

屏蔽核时最多一次指定 4 个 core ID，任一无效即整条命令报错。涉及核间同步的算子必须一次拿到所需核数，屏蔽后可用核数不足会导致算子失败：用 `config --get` 查看 coremask，用 Host 调试日志 `$HOME/ascend/log/debug/plog/plog-{pid}_*.log` 搜索 `core_num` 获取算子需求。建议仅单算子调用场景使用屏蔽核排查。

AI 应用进程运行期间不建议执行 `config --set`；这些命令可能让应用异常，应在进程退出后执行。

## 产物目录

导出结果位于执行时当前目录或 `-o` 路径下的时间戳目录。

| 目标 | 优先查看 |
| --- | --- |
| AI 处理器整体运行 | `slog/{dev-os-id}/run/device-os/` 与 `debug/device-os/` |
| 低功耗、Task Scheduler、ISP | `slog/{dev-os-id}/debug/{device-id}/` |
| Device 异常概览 | `hisi_logs/{device-id}/history.log` |
| coredump 调用栈 | `stackcore/{dev-os-id}/`，用 asys 解析 |
| Device OS 心跳丢失后的 vmcore | `hisi_logs/{device-id}/{timestamp}/bin/vmcore` |
| Host 驱动内核日志 | 单次导出 `slog/host/host_kernel.log` |
| 故障触发的 proc/OS 日志 | 连续导出 `system_info/{device-id}/fault_event_{code}_*/` |
| Unified Bus 维测 | `ub_info/{dev-os-id}/`，用 asys 解析；旧布局 `hisi_logs/{device-id}/ub/` 为指向 `ub_info/mami` 的软链接，来源文档标注后续将废弃 |
| AO 与串口材料 | `ao_info/{dev-os-id}/` |

连续导出没有 `slog/host/`、顶层 `message`、`ub_info/`、`ao_info/`，Device OS 日志位于 `fault_event_*/message`。文件名因产品可能是 `stackcore.slogd.*` 或 `coretrace.slogd.*`。

## 常见故障排查

| 现象 | 处置 |
| --- | --- |
| `command not found` | 将 Driver `tools` 目录加入 PATH；容器内还须加 `--docker` |
| 导出失败 | 先确认 root 身份，优先使用普通用户不可访问的专用目录，避开加锁目录；复用已有日志目录前核对清理策略，需保留旧日志时显式设置 `logClearFlag=0`；确需变更加锁属性时须具备授权并在结束后恢复 |
| 日志导出不全 | 在任务启动前改用常驻导出或脚本导出，避免 Device 日志老化或异常后不可导出 |
| 黑匣子导出慢或卡住 | 按目标环境文档复位芯片后重试，保留复位前现场信息 |
| 并发失败 | 单次导出不超过 4 进程；`-t 2`、`-t 4` 不并发；常驻导出按 Device/OS 互斥 |
| 屏蔽核后算子失败 | 查询 coremask 与算子 `core_num`，恢复开关和 `0xFFFF` |
| 配置未恢复 | 按“恢复方式”逐项恢复；日志级别先记录并改回原值 |
| 产物无法解读 | `stackcore`、`ub_info` 交给 asys；错误码按目标版本黑匣子列表解读 |

## 失效边界

- 命令行 `-d/--device` 始终是逻辑 ID；`npu-smi info` 显示的是物理 ID。物理 ID 按从小到大的顺序映射为逻辑 ID 0..n，SMP 分组需按现场实际分组推导。
- 导出类命令不指定 `-d` 时导出所有 Device；查询与设置类命令不指定 `-d` 时默认 Device 0。这两个默认值不能混用。
- 导出目录中的 Device ID 语义因产品而异：950PR/950DT 是逻辑 ID，其余列出的 Atlas 产品是物理 ID。
- 普通容器只能单次导出 Host 驱动内核日志；常驻导出与脚本导出不支持，特权容器的限制不同。
- 本卡覆盖固定提交中的产品支持矩阵；实际版本执行前用 `msnpureport <subcommand> --help` 核对参数，产品支持差异以当前驱动文档为准。
- 本卡只覆盖 msnpureport。黑匣子错误码、故障处置和 AI Core Error 判读不在本卡范围。

## 与相邻卡的分工

- [msnpureport Device 侧维测信息导出与配置命令](msnpureport_export_and_device_config.md)：已标记 deprecated 并由本卡替代（`replaced_by` 指向本卡）；本卡是按固定提交全量参考整理的使用手册。
- [asys 一键式故障信息收集工具的命令路由与使用约束](asys_command_routing_and_constraints.md)（已废弃，由 [asys 设备维测手册](asys.md) 替代）与新增的 [asys 设备维测手册](asys.md)：解析 `stackcore`、`ub_info`、coretrace 并做健康检测。
- [昇腾训练推理工具全景](ascend_tool_landscape_routing.md)：从问题域路由到工具。
