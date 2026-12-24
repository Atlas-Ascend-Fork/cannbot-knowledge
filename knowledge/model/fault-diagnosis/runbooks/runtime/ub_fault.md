---
type: Runbook
title: UB 灵衢链路故障诊断
description: 从 ub_fault 入口、[UB]/[UB_PORT]/灵衢模块标识的 EventID 与 ras_code、EI0018 UB CQE 错误出发，先分流传输与等待、HIXL 注册、Unified Buffer 混淆三类入口，再按两端日志与故障阶段定位链路、内存注册或资源生命周期根因；全程只读已有材料，不执行采集、端口复位、配置变更或业务复跑。
tags: [task.debugging, topic.data_movement.communication.collective_communication, topic.implementation.debugging]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/fault-flows/ub-fault-flow.md
    role: primary
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/fault-flows/common-flow.md
    role: supporting
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-23T06:41:00Z"
platforms: ["950", a3]
aliases: [ub_fault, UB, 灵衢, Unified Bus, EI0018, UB CQE ERROR, UB_PORT, "103900", DfxLinkType::UB]
---

# UB 灵衢链路故障诊断

## 触发与材料

入口场景为 `ub_fault`：带 `[UB]`、`[UB_PORT]` 或灵衢模块标识的 EventID、`ras_code`；EI0018、`UB CQE ERROR`、UB 任务执行失败或 UB 链路/任务带非零完成错误码；HIXL 连接、注册或传输前检查失败。材料来自已有的 Dmsg.log、dmesg、kernel.log 或 msnpureport 归档。

先确认哪次访问失败、哪一端报告了异常、该异常如何影响业务。全程只读已有材料，不执行采集、端口复位、配置变更或业务复跑。单独的通用事件字段无法确定所属模块，须按设备型号与版本对应的公开错误码说明核对含义；公开说明未覆盖现场型号或固件版本时保留原文并标记含义待核实。

## 现象分流

| 现场原文或上下文 | 下一步 |
| --- | --- |
| 带 `[UB]`、`[UB_PORT]` 或灵衢模块标识的 EventID、`ras_code` | 记录原文与故障时间，按型号与版本核对错误码含义 |
| EI0018、`UB CQE ERROR`、UB 任务执行失败、UB 链路或任务带非零完成错误码 | 进入传输与等待判读，关联提交、完成和等待记录 |
| HIXL 连接、注册或传输前检查失败 | 查 HIXL 与 UB/URMA 资源，确认是否已提交数据请求 |
| 仅有通信超时或 RoCE CQE | 分别走超时或网络判读，找到同次操作的 UB 证据后再进入本流 |
| `UB memory overflow`、GM/UB 搬运、UB Fusion | 先分辨 Unified Bus 与 Unified Buffer：编译期按容量错误码核对，运行期按 AI Core 访问核对，融合精度问题走精度流 |

`UB memory overflow` 与 GM/UB 搬运类报错中的 "UB" 常指 Unified Buffer 而非灵衢总线，分流错层会把存储判读强加到链路问题上。

## 排查流程

1. 对照本端和远端日志，确认故障发生在启动、建链、运行、拆链还是恢复阶段；记录版本、主机、设备、端口、连接标识、请求方向和业务结果。只有一端日志时注明缺失的一端；时钟未对齐时只排各端局部顺序，不机械排序。
2. 从已有归档回查故障时段，记录 EventID、`ras_code`、原文位置、发生与恢复时间；排除地址、配置列表和历史告警。重复上报同一事件时只计一条证据。
3. 对链路和传输异常，核对同一端口和路径的连接状态、路由变更、链路质量、对端状态和请求顺序；保留两端原始记录。
4. 若访问在建链或拆链附近失败，对照两端的注册范围、读写权限、提交和注销时间，确认请求发出时覆盖整个访问区间且完成前资源仍有效。无法关联到业务失败时，注明告警影响未证实。

## 传输与等待

遇到 EI0018（`Execution_Error_UB_CQE`），保留两端 server、device、IP 和完整 Reason，核实现场组件版本，检查对端是否提前退出。

1. 记录通信库的 stream、task、notify id、remote rank、链路类型和 `rtCqErrorType/rtCqErrorCode`；区分报告者、被报告者与实际请求方向，完成错误码和 EventID 分开解读。
2. 用同一条记录里的 `Task run failed` 和 UB `taskType` 确认执行失败，或将非零 `rtCqErrorCode` 与 UB 任务或 `DfxLinkType::UB` 关联。配置解析失败、初始化失败和零计数不能证明传输失败。
3. 按操作标识关联 UB 写失败、对应 notify 未到达和等待方超时。非零完成错误只能说明该任务的完成状态，不能直接指定物理故障卡；若等待的是另一个 notify，分开追踪；查对端提前退出、资源释放或端口变化等竞争原因。
4. 对照官方案例中传输前注册检查、CQE 和版本相关的既有结论。没有提交证据时不推断链路故障；验证须覆盖建链、实际传输、数据校验和等待完成。

## 失效边界

- 本卡只读已有材料，不做端口复位、配置变更或复跑；诊断结论按首错原文位置、直接机制、上游触发与实现根因分层表达，未证实项保留为待定。
- 事件含义以现场设备型号与固件版本的公开错误码说明为准；覆盖不足时保留原文标记待核实，不按相近事件名类推。
- 首报错端不自动是故障源；仅一端日志时注明缺口，不把单端证据写成双端闭环。

## 与相邻卡的分工

- [UB 双义术语表](../../../../common/glossaries/unified_bus_and_unified_buffer_terminology.md)：Unified Bus（灵衢互联）与 Unified Buffer（片上缓冲）的缩写消歧与检索去向。
- [UB RAS 的故障三分类与两条上报通路](../../../../common/platforms/concepts/ub_ras_fault_classes_and_reporting_paths.md)：ras_code 对应的故障影响面分级（A/B/C 类）与上报路径。
- [UB 官方诊断案例集](ub_cases.md)：传输前注册、CQE 错误码与版本相关的已定界案例。
- [CANN 错误码规则](../../rulebooks/errcode.md)：EI0018/EI0002 与六位错误码体系。
- [CANN 日志规则](../../rulebooks/log.md)：日志路径、时间口径与轮转边界。
- [进程卡住与通信超时诊断](hang.md)：仅有通信超时或 RoCE CQE 时先按超时流判读。
- [AI Core Error 诊断](aicore.md)：`UB memory overflow` 等 Unified Buffer 运行期访问异常。
