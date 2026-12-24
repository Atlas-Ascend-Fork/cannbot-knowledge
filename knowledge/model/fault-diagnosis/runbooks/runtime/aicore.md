---
type: Runbook
title: AI Core Error 诊断
description: 从 EZ9999、aicore/aivec error exception 与嵌套字段中提取首错、芯片、core、寄存器、dump 与算子产物，结合 RAS/ECC、输入地址、tiling、args 生命周期和官方案例闭合硬件、索引、精度或软件根因证据链。
tags: [task.debugging, topic.implementation.debugging, topic.precision]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/ai-core-reference.md
    role: primary
created_at: "2026-12-19T08:35:00Z"
updated_at: "2026-12-24T06:35:00Z"
platforms: ["950", a3, a2]
aliases: [AI Core Error, AICore, AI Vector Error, EZ9999, aicore error exception, fault kernel_name]
---

# AI Core Error 诊断

## 触发与材料

入口包括 EZ9999、there is an aicore/aivec error exception、Aicore kernel execute failed、AI Core task timeout、exception dump 和 msaicerr 结果。EZ9999 是上层通用错误码，必须继续提取嵌套字段。

| 字段 | 用法 |
| --- | --- |
| serial number | 同一可比较记录范围内辅助选择首报错候选，不跨进程取全局最小 |
| chipId / dieId / core id | 检查是否同一物理位置重复异常 |
| error code / errorStr | 结合寄存器解码、文字说明、算子类型和 dump，不单看十六进制值 |
| fault kernel_name | 定位报错 kernel 与对应 o/json 产物 |
| device_id / stream_id / task_id | 关联 Device event、健康信息、dump 与上下游任务 |
| hash | 定位算子缓存中的匹配产物 |
| pc start / para base | 供异常地址、指令和参数解析 |
| mte / vec / ifu error info | 区分搬运、Vector 单元和取指侧异常 |

已有材料包括故障时间窗内 plog、Device event 日志、exception dump、算子 o/json、版本信息、rank 主机 Device PID 映射、已有 ECC/RAS 或健康检测记录。材料缺失时说明其限制的具体判断，不用猜测补齐。

## 分诊步骤

1. 在同一任务与可比较记录范围内选首错候选，区分直接异常、上下文中止和框架传播。
2. 用 Device ID 找 slog/dev-os-id/run/event/event_*.log，按现场版本解释 event_id。
3. 结合 errorStr、寄存器、dump 与算子产物解释直接错误机制。
4. 硬件候选核对 ECC/RAS、chip/core 重复性、健康检测和受控换 Device 对照；没有 event 或单次 DMI PASS 不排除硬件，固定 chip/core 也不单独确诊硬件。
5. 索引类算子先确认实际算子、索引轴 dim 及该版本的索引契约。对要求非负索引的接口，从输入或 dump 逐项核对 `0 <= index[i] < input.shape[dim]`（比较的是索引轴的长度，且下界为 0）；允许负索引的接口按其合法区间检查。只有错误码而无输入证据时保留为候选。0x800000 还须结合 errorStr，不能全部判为索引越界。
6. msaicerr 结果必须与故障版本、Device、stream/task、算子产物和 hash 匹配；工具失败不是算子根因。

## 官方识别参考

| 特征 | 候选 |
| --- | --- |
| event_id 0x80E01809/0x80E01801，multi-bit ECC | HBM 多 bit ECC，按版本健康管理定义处置 |
| event_id 0x80C98000，compare_fail_num 非零 | icache 与 GM 校验不一致，区分 icache 跳变与 GM 被改写 |
| data-cache 2-bit ECC | AI Core 硬件事件候选，结合恢复与检测判断持续缺陷 |
| 索引类算子、0x800000、index 超出接口允许区间 | 输入索引越界，反查 index 生产代码 |
| Failed to execute built-in sample operator | 环境、依赖、编译、SoC、工具路径或样例执行失败，先看详细日志 |
| Failed to execute single-operator test case | 区分实际复现、未运行、加载失败和逻辑错误 |
| Atomic add precision overflow | 极端输入或并发误报，隔离并发后复测 |
| input/output memory address abnormal | 核对分配范围、传入地址和生命周期 |
| args before/after execute 不一致 | 参数区可能被越界写坏，用 op_debug_config 检测更早写入者 |
| Failed to get dump data | 区分工具材料缺失、D2H 失败、上下文不可用和地址异常 |
| args 含 Host 地址或空地址 | 追踪算子调用和 Tensor 放置，不能按地址前缀跨产品判断 |

官方案例只作为人工核对参考；现场日志或 msaicerr 特征吻合时仍需版本、设备、首错和输入证据。

## 结论边界

- fault kernel_name 证明故障定位到该任务，不自动证明该 kernel 是最上游根因。
- 首个打印错误的 rank 或 Device 是首报者，不自动是故障源。
- 后发的 stream synchronize、context abort、框架 RuntimeError 和子进程错误通常是传播结果。
- AI Core task timeout 只证明任务未按期完成，不自动证明硬件损坏、网络故障或算子死循环。
- Event Wait 超时必须追踪对应 Event Record 所在流；只有 Wait 端不能闭合因果。
- 多个 Device 相同 kernel 错误不能仅凭数量排除或确认硬件。
- 修复后原条件执行与回归记录才支持解决方案已验证，否则保持验证计划。

## 与相邻卡的分工

- [掉卡诊断](dropcard.md)：设备心跳、RAS/ECC 与物理链路状态分层。
- [进程卡住与通信超时诊断](hang.md)：AI Core Error 后等待与传播的分析。
- [msaicerr 使用手册](../../../../tools/concepts/msaicerr.md) 与 [asys 设备维测手册](../../../../tools/concepts/asys.md)：材料收集、dump 解析与 AI Core Error 分析工具。
- [AI Core Error 系统化诊断工作流](../../../../tools/concepts/aicore_error_diagnosis_workflow.md)：工具管线阶段的完整工作流。
