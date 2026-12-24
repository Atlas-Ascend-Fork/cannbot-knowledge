---
type: Runbook
title: 进程中断诊断
description: 从信号、退出码、Device subProcPid 与 Stackcore 建立中断事实，区分直接触发点、上游原因与传播结果，并保留 ACLNN executor 生命周期与 x86 对齐异常的判读边界。
tags: [task.debugging, topic.implementation.debugging, topic.implementation.error_handling]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/crash-reference.md
    role: primary
created_at: "2026-12-19T08:35:00Z"
updated_at: "2026-12-19T08:35:00Z"
platforms: ["950", a3, a2]
aliases: [crash, Segmentation fault, Aborted, SIGSEGV, SIGABRT, SIGKILL, 退出码 139]
---

# 进程中断诊断

## 触发与材料

入口包括 Segmentation fault、Aborted、native 信号、明确进程退出或 core。Python 异常退出、Host Linux core、Host tracer Stackcore 与 Device Stackcore 按来源区分。

常见 shell 退出码 139、134、137 可提示 SIGSEGV、SIGABRT、SIGKILL，但须核对实际退出状态和调度记录；程序也可能主动返回这些数值。SIGKILL 不证明 OOM，SIGSEGV 不独自证明空指针，SIGABRT 需追断言或主动 abort 的上游条件。

## 字段与定位

| 字段 | 判读 |
| --- | --- |
| E39999 | 读详情、版本和 Device 进程状态；单码不确认 Device core |
| HDC send/recv error 25、-25、session closed | 会话关闭线索；正常销毁、取消、外部终止和异常需比较 |
| Server destroy success | server 销毁记录，不证明崩溃或谁先关闭 |
| GEfinalize / GEFinalize | 清理线索，须关联 PID/rank 与真实退出记录 |
| subProcPid | Device 子进程线索，同时匹配设备、时间窗和组件，防 PID 复用 |
| stackcore.aicpu_scheduler* | 命名线索，不固定于所有版本，也不说明根因 |
| atrace / native 栈 | 核对来源、线程、符号匹配和覆盖；存在 CANN 帧不直接定责 |

沿 Device、组件、时间窗和 subProcPid 在 slog/dev-os-*/debug/device-os/ 与 stackcore/dev-os-*/ 定位材料。符号与 exe/so 匹配架构、build-id、版本和加载映射后，再解释故障指令与栈帧。

栈顶只定位观测时执行点。strcmp/memcpy 仍可能访问悬空、越界或损坏的非空地址；上游分配、释放、参数流或写入者可能不在当前栈。ABI 入参寄存器在函数内部可被改写，不能把故障点寄存器直接等同原始入参。

## 专项检查

### ACLNN executor 生命周期

ACLNN 二阶段调用附近出现 double free、释放时崩溃或悬空对象时，核对 aclOpExecutor 模式。普通未复用模式由框架在二阶段释放，调用方不能再销毁或使用；启用复用需先成功设置 repeatable，使用结束后由调用方销毁。先确认对象、复用设置和实际 API 返回分支，不能因 free 栈顶直接定责 glibc 或 executor。

### x86 对齐异常

x86 SSE MOVAPS 的内存操作数要求 16 字节对齐，未对齐可通过用户态 #GP 生成 SIGSEGV/SI_KERNEL，该路径不提供实际访存地址。addr 为空不表示访问了地址零；需结合指令、寄存器、si_code/trap 和映射区分对齐、映射与保护异常。该语义不能套用于 AArch64。

## 机制分诊

| 编号 | 方向 | 证据 |
| --- | --- | --- |
| C001 | AICPU/Device 中断 | 匹配异常退出、信号或 Stackcore |
| C002 | HDC 关闭与 Device 状态 | 会话、任务与关闭或退出顺序 |
| C003 | rank 提前退出后等待 | 真实退出原因、生产者依赖、参与集合和可靠时序 |
| C004 | TDT 相关中断 | 组件、subProcPid、时间窗、Stackcore 与符号 |
| C005 | core 材料缺失 | 实际生成、保存、导出、清理证据和转储模式 |

## 处置与验证

先解释直接失败，再比较有证据的上游原因与条件修复。缺少 core、符号或对端日志时，交付已知中断事实、局部机制、候选和缺口；不由工具失败推业务根因。

修复后在原调用方式下核对资源释放次数和完整运行结果；切换复用模式前确认算子与调用满足版本约束。没有原条件和回归记录时，验证只是计划。

## 失效边界

- 本卡只离线分析已有材料，不附加运行进程、修改配置或重新触发崩溃。
- 首个报错 rank 是首报者，不自动是故障源。
- 普通与复用模式的公开契约不保证对应所有商用包，须核对现场配套版本。

## 与相邻卡的分工

- [Coredump 诊断](coredump.md)：core 来源、保存条件和解析链路。
- [进程卡住与通信超时诊断](hang.md)：一个 rank 退出后其他 rank 等待的传播分析。
- [asys 设备维测手册](../../../../tools/concepts/asys.md)：Stackcore 与 coredump 解析工具。
