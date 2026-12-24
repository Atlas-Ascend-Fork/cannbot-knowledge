---
type: Runbook
title: Coredump 官方诊断案例集
description: 收录 oam-tools 固定提交的四条 HIGH 置信度 coredump 案例：通信域析构重复调用 RsRdevDeinit、跨版本 HCCL/HCOMM 通信域类型不兼容、PromptFlashAttentionTilingData 栈溢出、Context 清理残留 Model 触发 ModelDestroyCallback 崩溃。按关键日志特征与崩溃栈匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.implementation.debugging]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-coredump.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-23T06:41:00Z"
platforms: ["950", a3, a2]
aliases: [CASE-CORE-001, CASE-CORE-002, CASE-CORE-003, CASE-CORE-004, RsRdevDeinit, HcclGetRankId, stack-buffer-overflow, ModelDestroyCallback, SIGSEGV]
---

# Coredump 官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的 coredump 案例，用于在同类崩溃出现时按崩溃栈与关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-CORE-001 | 通信域析构阶段 SIGSEGV，栈落在 ibverbs 保护域释放 | RDMA 资源释放路径 + RsIbvDeallocPd 段错误 | RdmaHandleManager 与 HccpPeerManager 重复调用 RsRdevDeinit |
| CASE-CORE-002 | 跨版本 HCCL/HCOMM 组合初始化通信域后 coredump | `HcclGetRankId` 仅支持 `Hccl::Communicator` / `hccl::HcclComm` 两类不兼容类型 | 通信域 ABI 类型错配 |
| CASE-CORE-003 | Tiling 单测栈缓冲区溢出，关 ASAN 后同位置段错误 | `WRITE of size 128` + `PromptFlashAttentionTilingData` 构造帧 | 栈对象体积过大耗尽栈空间 |
| CASE-CORE-004 | 进程退出析构阶段 coredump | `modelID is not record` + ModelDestroyCallback 执行链 | Runtime 析构期触发已失效的回调 |

## 判读要点

### CASE-CORE-001 析构重复释放

崩溃栈位于 RDMA 资源释放并落在 ibverbs 的保护域释放路径时，核对是否存在两个析构流程重复执行 RsRdevDeinit，导致其中一个调用已失效的 ibverbs 函数指针。处置方向是统一资源所有权与析构顺序，以引用计数或幂等保护保证所有释放完成后才关闭 so。

### CASE-CORE-002 跨版本类型不兼容

日志同时出现"仅支持 Hccl::Communicator"与"仅支持 hccl::HcclComm"即可聚焦 HCCL/HCOMM 通信域 ABI 不一致，排除普通业务调用失败。处置方向是统一通信域类型并确保 HCCL 与 HCOMM 使用匹配版本；兼容场景在算子入口识别 hcomm 版本路由到兼容实现。

### CASE-CORE-003 栈对象溢出

ASAN 报栈写越界、崩溃帧固定在大型 TilingData 构造链路、关闭 ASAN 后仍同位置崩溃，即可定位栈空间耗尽而非业务越界。处置方向是把过大对象改为堆分配或其他受控存储，修复后在 ASAN 下回归。

### CASE-CORE-004 析构期回调失效

日志先显示 Runtime 析构进入 Context/Model 清理链路，再显示 ModelDestroyCallback 启动并报 HCOMM modelID 无记录，即为析构顺序失配。处置方向是在回调入口判断 Runtime 是否 exiting，析构阶段跳过用户回调并记录 warning。

## 失效边界

- 案例根因与验证状态以来源案例原文为准；现场版本与案例不一致时按原文标记待核实，不直接套用结论。
- 崩溃栈与案例特征不吻合时回到 [Coredump 诊断](coredump.md) 的链路核对与符号匹配，不强行归类。

## 与相邻卡的分工

- [Coredump 诊断](coredump.md)：Host core/Stackcore 区分、保存链路与解析方法。
- [进程中断诊断](crash.md)：信号、退出码与中断事实链。
