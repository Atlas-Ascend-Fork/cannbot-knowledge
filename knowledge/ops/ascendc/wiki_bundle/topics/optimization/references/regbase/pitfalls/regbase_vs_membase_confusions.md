---
title: RegBase 与 MemBase 混淆
purpose: 区分 RegBase VF/寄存器数据流与 MemBase/UB 指针 数据流，避免混用 API 和设计语言。
read_when:
  - 设计或代码同时出现 `UB 指针` compute 和 `矢量寄存器` compute。
  - 审查怀疑工作流走错分支。
keywords:
  - RegBase
  - MemBase
  - UB 指针
next_reads:
  - ../api/regbase_api_reference.md
  - ../dev-experience/regbase_programming_notes.md
  - common_traps.md
depth: foundation
topic_type: pitfall
---

# RegBase 与 MemBase 混淆

## 1. 核心区别

| 维度 | RegBase | MemBase / UB 指针 路径 |
|---|---|---|
| compute 核心 | `__simd_vf__` 内 `矢量寄存器` / `vector_bool` | `UB 指针` 上调用 vector API |
| 中间值 | 尽量留在寄存器 | 常物化到 UB tensor |
| 有效通道控制 | `vector_bool` | API count / mask 语义依具体 API |
| 数据流语言 | UB address -> 寄存器 -> UB address | UB 指针 -> UB 指针 |

## 2. 可以共存的部分

C API 路径用 GM/UB 指针和显式事件组织 staging；历史 C++ 工程使用队列并不证明其数学核心是 MemBase，但那些包装类型不属于 C API。判断 compute 是否进入寄存器级 VF，而不是要求某种队列对象。

## 3. 不应混用的部分

- 在 VF body 内调用只适用于 `UB 指针` 的 API。
- 用 `UB 指针` 中间值替代本应短生命周期的 `矢量寄存器`。
- 设计文档一边说 `asc_vf_call`，一边给出 MemBase API 伪代码。
- 审查时看到 `显式缓冲槽位` 就否定 RegBase。

## 4. 修复方式

- 重新画 Host / Kernel / UB / VF 分层。
- 把 UB staging 和 VF compute 分开写。
- API 映射表标注每个 API 所在层。
- 对不确定 API 回到白名单和参考实现验证。

## 相关文档

- SDK 声明与限制（`skill:asc-harness-query-find-kernel-apis`）
- [regbase_programming_notes](../dev-experience/regbase_programming_notes.md)
- [common_traps](common_traps.md)
