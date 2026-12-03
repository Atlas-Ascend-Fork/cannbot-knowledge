---
type: Guide
title: CATLASS C++ A2/A3 Kernel 规则
description: 面向 atlas_a2_a3 的芯片特有约定：事件同步与高维切分掩码复用。
tags:
- task.implementation
- topic.implementation.synchronization
status: stable
sources:
- resource: https://gitcode.com/cann/cannbot-skills/pull/1802
  role: primary
created_at: '2026-11-20T02:09:51Z'
updated_at: '2026-11-20T02:09:51Z'
platforms:
- a2
- a3
---

# CATLASS C++ A2/A3 Kernel 规则

仅适用于 `target_architecture=atlas_a2_a3`；通用规则见 [通用开发规则](catlass_cpp_development_rules.md)。

## 事件同步

- `Init` 用静态 Tensor 申请和管理片上空间，集中规划各 Tensor 的地址、大小与复用关系，完成输入地址/成员绑定、Tensor 视图建立和事件 ID 分配。
- `Process` 设置所需的初始 flag；各 stage 的搬运、计算与槽位轮转中，按核内跨流水依赖配对使用同一类型和 ID 的事件（源流水 `SetFlag`，目标流水 `WaitFlag`），任务循环结束后完成事件收尾和释放。

## 高维切分掩码复用

连续调用支持外部掩码配置的高维切分矢量计算接口，且各次调用在每个 repeat 中参与计算的元素位置相同时：

1. 首个调用前设置 Normal 模式，用 `SetVectorMask` 配置一次掩码；
2. 各次调用使用 `isSetMask=false` 和 `MASK_PLACEHOLDER` 复用该掩码，按实际分块和布局设置 repeat 次数与步长；
3. 整组计算结束后用 `ResetMask` 恢复默认掩码。
