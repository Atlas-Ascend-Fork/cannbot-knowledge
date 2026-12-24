---
type: Concept
title: CANN 日志规则
description: 定义 CANN 标准日志行格式、模块名、应用类与系统类日志路径、常用环境变量、plog 字段、Host/Device 时间关系和日志轮转判读边界，用于在日志评估阶段先确定材料类型与时序可信度。
tags: [task.lookup, task.debugging, topic.implementation.error_handling, topic.implementation.debugging]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/log-spec.md
    role: primary
created_at: "2026-12-19T08:27:00Z"
updated_at: "2026-12-19T08:27:00Z"
platforms: ["950", a3, a2]
aliases: [CANN 日志格式, plog, slog, ASCEND_GLOBAL_LOG_LEVEL, ASCEND_PROCESS_LOG_PATH]
---

# CANN 日志规则

本卡保存 CANN 日志的结构化判读规则，用于回答“这行日志是谁打的、材料在哪里、时间能否比较、缺失能否归因”。具体字段、路径、默认值和行为必须与现场版本和部署形态核对；本文中的关键日志序列是机制示意，不是所有版本都会逐字打印的固定文本。

## 标准日志行

标准行格式为：

~~~text
[Level] ModuleName(PID,PName):DateTimeMS [FileName:LineNumber]LogContent
~~~

示例：

~~~text
[ERROR] TEFUSION(12940,atc):2021-10-17-05:54:07.599.074 [tensor_engine/te_fusion/pywrapper.cc:33]InitPyLogger Failed to import te.platform.log_util
~~~

| 字段 | 判读 |
| --- | --- |
| Level | 日志级别，常见 ERROR、WARNING、INFO、DEBUG |
| ModuleName | 产生日志的模块，如 GE、TEFUSION、ACL、HCCL、SCHE、RUNTIME、AICPU、HCCP、PROF |
| PID/PName | 模块进程 ID 与进程名 |
| DateTimeMS | 时间戳，示例格式为年-月-日-时:分:秒.毫秒.微秒 |
| FileName:LineNumber | 调用日志接口的源码位置 |
| LogContent | 模块具体消息 |

只靠 ModuleName 不能确定根因；先保留完整行、进程身份、时间与上下文，再进入对应模块或错误码判读。

## 日志分类与路径

Ascend EP 形态下日志分为应用类日志与系统类日志。应用类日志由 AI 应用产生，常见根路径为 $HOME/ascend/log/：

| 路径 | 内容 |
| --- | --- |
| debug/plog | Host 侧调试日志，常见 GE、FE、AI CPU、TBE/HCCL、AscendCL、Runtime、Driver 用户态 |
| run/plog | Host 侧运行日志 |
| debug/device-id | Device 侧调试日志，常见 AI CPU、HCCP 等组件 |
| run/device-id | Device 侧运行日志 |
| security | Host 与 Device 侧安全日志 |

系统类日志反映 Device 侧系统运行信息，需用 msnpureport 导出到 Host 侧查看。Device 应用日志是否回传落盘取决于版本、配置和服务状态；容器内的设备可见性与权限也要单独核对。容器里缺少文件只说明当前材料不可见，不能推出设备没有报错。

## 常用环境变量

| 环境变量 | 作用 |
| --- | --- |
| ASCEND_GLOBAL_LOG_LEVEL | 全局日志级别，示例口径 0=DEBUG、1=INFO、2=WARNING、3=ERROR |
| ASCEND_PROCESS_LOG_PATH | 指定应用类日志落盘路径 |
| ASCEND_SLOG_PRINT_TO_STDOUT | 同时打印到屏幕，示例 1 为开启 |
| ASCEND_HOST_LOG_FILE_NUM | Host 日志文件留存数量，按现场版本核对有效值 |
| ASCEND_LOG_DEVICE_FLUSH_TIMEOUT | Device 日志回传超时，核对版本支持与单位后设置 |
| ASCEND_LOG_SYNC_SAVE | 日志拥塞时不丢弃日志，示例 1 为开启，会影响性能 |
| ASCEND_WORK_PATH | 设置单机独享文件（含日志）的存储路径 |

采集或复跑工具可能覆盖常规日志配置。例如来源所述 asys launch 会设置 ASCEND_HOST_LOG_FILE_NUM=1000；因此分析缺失日志时，要记录执行时的环境变量与采集工具配置，不能按默认配置推断。

## plog 关键字段

正常执行序列可按阶段读：图构建、算子编译、图加载、任务下发、任务完成。关键字段包括 graph_id、task_id、stream_id、op 或 op_type、shape、dtype、retcode、time_cost、cost。

graph_id 不是全局图数量；task_id 不是全局唯一任务数量；两者都要结合进程、会话、设备和生命周期解释。retcode=0 通常表示该处操作成功，但不能抹掉之前或并行流中的错误；异步任务中应从首个报错算子开始排查。

## Host 与 Device 时间

Host 时间与 Device 时间可能有偏移和漂移。跨端排序前先核对时钟来源、时区、同步策略、缓冲和异步上报。没有校准或可关联事件时，不能把两端时间戳直接排成因果链。

即使时间可比，首尾日志的跨度也不是 Kernel 时长。应使用同一对象、同一阶段的开始和结束事件，并保持计时口径一致。

## 日志缺失与轮转

各组件可能使用不同轮转策略，不能用统一的文件大小或保留数量解释所有缺失。排查时记录实际版本、有效路径、文件大小和数量配置、运行用户、采集范围，以及全部轮转与压缩文件。

文件缺失只说明当前材料不可见。只有在有轮转记录、配置证据或时间覆盖证据时，才可归因为轮转；不能据此认定没有更早错误，也不能虚构日志序列补证据链。

## 失效边界

- 本卡来自固定提交的日志规范参考，覆盖 9.0.0-beta.2 社区版文档口径；字段、路径、默认值与行为以现场版本和部署形态为准。
- msnpureport 是导出工具，不是日志协议名；来源中的历史拼写 msnupreport 或旧参数名只作为历史材料识别，不作为当前命令规范。
- stackcore、黑匣子、coretrace 等二进制材料不按普通文本日志判读，须用匹配工具解析。
- 本卡只定义日志判读规则，不包含各模块错误码含义；错误码判读见 [CANN 错误码规则](errcode.md)。

## 与相邻卡的分工

- [msnpureport 设备维测手册](../../../tools/concepts/msnpureport.md)：Device 系统日志与维测材料的导出命令、产物目录和恢复边界。
- [asys 设备维测手册](../../../tools/concepts/asys.md)：日志与维测材料的一键收集、复跑采集和解析入口。
- [CANN 错误码规则](errcode.md)：日志中的错误码体系、模块映射与候选排查方向。
