---
type: Runbook
title: OOM 诊断
description: 从 EL0004、HBM allocation failed、requested/available、退出码 137 和内核 OOM 记录出发，区分 Device 容量、Host OOM Kill、框架预算、生命周期与业务需求变化，并给出按证据选择的验证方向。
tags: [task.debugging, topic.memory, topic.implementation.debugging]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/oom-reference.md
    role: primary
created_at: "2026-12-19T08:35:00Z"
updated_at: "2026-12-19T08:35:00Z"
platforms: ["950", a3, a2]
aliases: [OOM, EL0004, HBM allocation failed, Out of memory, 退出码 137, 内存不足]
---

# OOM 诊断

## 触发与材料

入口包括 EL0004、HBM allocation failed、memory not enough、Out of memory、内核或 cgroup OOM 记录、退出码 137，以及日志中可见的 requested/available、total/used/free、reserved/allocated。没有 core 文件不阻止首节点分析，但会限制生命周期与直接调用点判断。

先对齐 host、PID、rank、Device、任务和阶段。跨源时钟没有校准依据时，用通信标识、任务依赖和局部顺序关联，不机械排序。

## 字段判读

| 字段 | 判读 |
| --- | --- |
| EL0004 / HBM allocation failed | 只说明某次分配失败；核对分配方、侧别、大小、对象和可用容量 |
| requested / available | 必须来自同一请求、分配器、时刻和单位；available 不等于物理 HBM 剩余量 |
| memory not enough / Out of memory | 回查最内层失败、框架配额和实际请求，不能只看框架外层报错 |
| total / used / free / reserved / allocated | 核对采样阶段、统计口径和包含关系；事后低占用不证明当时不缺内存 |
| 内核或 cgroup OOM 记录 | 关联被杀 PID、容器限制、时间和实际失败 |
| 退出码 137 | 常见 SIGKILL 线索，也可能是程序主动返回该数值；须核对退出记录 |
| GEfinalize / GEFinalize | 清理线索，不单独证明提前退出或 OOM |

## 分诊机制

| 方向 | 闭合证据 |
| --- | --- |
| O001 Device 容量不足 | 同次失败请求与有效可用容量，区分配额、异常尺寸和碎片 |
| O002 Host OOM Kill | 匹配进程的内核或 cgroup OOM 记录及终止关系，不能只用 137 |
| O003 版本变更相关 | 变更前后可比输入、并发、阶段、配置和记录；同现不等于因果 |
| O004 残留分配或进程 | 已失效对象/进程归属及未释放记录，区分缓存与有效工作 |
| O005 框架预算或内存池 | 同次失败请求、实际生效配额、活跃量和其他组件预算 |
| O006 业务参数改变需求 | shape、batch、并发或生命周期变化与峰值需求对应 |
| O007 OOM 后退出或等待 | 生产者异常、真实退出和对应等待操作的因果关联 |

物理 HBM、框架预算、活跃对象、缓存预留、其他进程和执行资源配额分别解释。SQ/CQ 等执行资源失败不能改写为 HBM 容量不足；图、模型、stream 编号也不代表存活对象数量。

## 处置方向

按证据选择：降低实际内存需求、修正异常尺寸、调整有效配额、释放可回收缓存、修复生命周期或隔离残留对象。降低框架预算只有在证实框架预留挤占其他组件、且活跃工作集仍可满足时才考虑；释放未占用缓存不能释放仍活跃 Tensor。

Host cgroup、Device 容量、框架配额和驱动执行资源是不同约束，不能互相替换处方。仅重启后恢复不能证明残留，更不能直接建议终止有效业务。

## 验证

用原失败输入、相同阶段、并发和相关边界，核对分配是否成功、输出正确性和内存回归。只有验证通过才记录已解决范围；失败、未执行和覆盖不足分别说明。

## 失效边界

- 本卡只分析已有日志、配置、内存曲线和验证记录，不在诊断阶段清理现场、调整配额或复跑任务。
- GB 与 GiB、包含关系和瞬时峰值必须一致；不同口径不能直接比较。
- 首报错 rank 或 Device 不自动是故障源；材料缺失只限制对应判断，不能写成已排除。

## 与相邻卡的分工

- [CANN 错误码规则](../../rulebooks/errcode.md)：EL0004 的错误码体系与入口。
- [CANN 日志规则](../../rulebooks/log.md)：日志路径、时间口径与轮转边界。
- [进程卡住与通信超时诊断](hang.md)：OOM 后其他 rank 等待或退出的传播分析。
