---
type: Guide
title: CATLASS C++ A5 Kernel 规则
description: 面向 ascend950 的芯片特有约定：Mutex 同步、RegBase VF 封装与访存控制。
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
- '950'
---

# CATLASS C++ A5 Kernel 规则

仅适用于 `target_architecture=ascend950`；通用规则见 [通用开发规则](catlass_cpp_development_rules.md)。

## Mutex 同步

- `Init` 用静态 Tensor 申请和管理片上空间，集中规划地址、大小及复用关系，绑定输入地址和成员、建立 Tensor 视图，并为需要跨流水同步的共享缓冲区指定 `MutexID`。
- `Process` 在任务循环中执行各 stage 的搬运、计算与槽位轮转；各流水访问同一共享缓冲区时使用同一 `MutexID`，在访问前后成对调用 `AscendC::Mutex::Lock` 与 `AscendC::Mutex::Unlock`。A5 优先用 mutex 同步，不用事件 flag 代替。

## RegBase VF 封装

- 将 RegBase 向量计算封装为职责明确的 `__simd_vf__` 函数，通过参数显式传入所需的 `__ubuf__` 指针和标量。
- 每个 vec stage 只允许一个 VF；出现两个时合并为一个。
- 搬运函数只做搬运：如 `LoadInitialState` 只用 `DataCopyPad` 搬入 state，cast 等计算逻辑统一放进 VF。

## VF 内的条件与访存

- 运行时分支判断放在 VF 外层，VF 内用掩码处理尾块。
- 中间结果优先用寄存器传递；仅在对重叠 UB 区域的访问存在硬件无法保证顺序的依赖时使用 `LocalMemBar`。
