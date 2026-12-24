---
type: Runbook
title: 进程卡住与通信超时诊断
description: 从 EI0002、EI0006、EE1002、Notify Wait 与通信字段建立同一操作的依赖图，区分 Notify 互等、参与者缺席、建链不配套、Event 预算到期、编译加载延迟、collective 不一致和端口冲突。
tags: [task.debugging, topic.implementation.debugging, topic.memory]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/hang-reference.md
    role: primary
created_at: "2026-12-19T08:35:00Z"
updated_at: "2026-12-19T08:35:00Z"
platforms: ["950", a3, a2]
aliases: [hang, 卡住, 通信超时, EI0002, EE1002, Notify Wait, HCCL_EXEC_TIMEOUT]
---

# 进程卡住与通信超时诊断

## 触发与材料

入口包括进程卡住、Notify Wait 超时、HCCL 或 Stream 同步超时。先核对同一通信域、操作序号、stream/task/notify、rank 映射和实际生效配置；未提供的对端状态、时钟校准和配置保持未知。

| 字段 | 判读 |
| --- | --- |
| EI0002 | 通信操作超时；需具体 Notify Wait 记录才能选择等待分支 |
| EI0006 | Socket 获取失败；有 wait socket establish timeout 才判建链超时 |
| EE9999 | 通用内部错误，须读内嵌详情 |
| EE1002 | Stream 同步超时；回查流内任务和生产者，不直接判算子死循环 |
| HCCL_EXEC_TIMEOUT | 按版本核对预算、单位、阶段和生效值 |
| ACL_DEVICE_SYNC_TIMEOUT | 核对同步预算和实际调用，不默认与 HCCL 起点相同 |
| notify wait timeout / stuck notify num | 按同次通信域和实体去重，不用行数代 rank 数 |
| localRank / remoteRank | 还需 group、轮次、stream/task/notify 与 Record 身份 |
| streamID / taskID | 关联任务，不是存活任务数或全局顺序 |
| rankSize / rankId | 当前通信域参与集合，不等于全机物理卡集合 |
| GEfinalize | 清理线索，不单独证明进程退出 |

## 通信下发与等待关联

在 plog 中检索 HCCL run failed, base info 和邻近 TaskExceptionHandler，记录 streamID、taskID、tag、AlgType、group、rankSize、rankId、timeStamp、deviceId、index、count、reduceType、src、dst、dataType。

先对齐同一通信域、迭代或操作序号，再比较 collective 类型、count、dtype、归约类型和调用次序。不同轮次或不同操作的参数差异不能拼成一次不一致证据。AllReduce count=1/int64/sum 可以是 barrier 线索，但普通业务也能产生该组合，须由框架调用和 group/序号确认。

等待图要保留操作、事件身份和生效时间区间，沿 Wait 回查 Record。双向箭头本身不证明死锁；只有同一未完成依赖闭环且无法推进，才能确认互等。

## 机制分诊

| 编号 | 方向 | 闭合证据 |
| --- | --- | --- |
| H001 | Notify Wait 互等 | 同一未完成操作的依赖闭环和无法推进的 Record 端 |
| H002 | 参与者未下发通信 | 完整阶段覆盖、匹配 group/序号和缺席原因 |
| H003 | 建链组件不配套 | 双方实际加载版本、兼容契约和具体协议失败 |
| H004 | Event Wait 预算先到期 | Record/Notify 依赖、实际等待、预算和可恢复进展 |
| H005 | 编译或加载延迟 | 阶段映射、持续进展和后续进入记录 |
| H006 | collective 参数或顺序不一致 | group/序号/类型/count/dtype 与各端下发记录 |
| H007 | 拓扑建链端口冲突 | 配置端口、bind 错误、占用进程与时间关联 |
| H008 | Host 加载停滞 | 匹配 PID 的多次堆栈、文件或网络进展与锁依赖 |

版本字符串不同不独自证明不兼容，相同也不证明全栈配套；端口超时本身不证明端口占用。单次堆栈快照不证明长期卡住，也不证明 Device 从未执行。

## 处置方向

确认互等后修正调用顺序或依赖，单独增加 timeout 不能修复不可满足等待。缺席下发按缺席原因处理；编译或加载延迟按预热、缓存、调度或预算处理。collective 不一致追踪分支、异常退出或框架调用；端口冲突先核对实际 IP、端口、进程和防火墙路由，再按版本配置可用端口。

延长超时必须有实际进展、有效依赖和可恢复延迟证据，并注明作用阶段、单位、影响和未验证状态。退出、错配或死锁须解决原因。

## 验证

只有针对性反证才能排除候选；未记录或所测范围未见异常不等于排除。验证区分失败、未执行、覆盖不足和原故障消失且回归通过。一次不复现不能直接宣称解决。

## 失效边界

- 本卡只分析已有日志、堆栈、配置和验证记录，不注入信号、附加进程、连通性探测或业务复跑。
- 错误码含义以现场版本为准；首报者不自动是故障源。
- HIXL/LLM-DataDist 建链需按其专项材料区分控制响应与底层通道阶段，本卡只覆盖实际集合通信。

## 与相邻卡的分工

- [OOM 诊断](oom.md)：OOM 导致生产者异常或等待传播时先沿内存链闭合。
- [进程中断诊断](crash.md)：参与者退出导致等待时先追真实退出原因。
- [CANN 错误码规则](../../rulebooks/errcode.md)：EI0002、EE1002 等错误码入口。
