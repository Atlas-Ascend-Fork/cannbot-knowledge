---
type: Concept
title: Kernel 二进制加载与执行模型
description: "说明按名称查找 Kernel 及设备加载时机。按标识查找的 aclrtBinaryGetFunctionByEntry 为预留接口，暂不支持。"
tags:
- task.design
- topic.architecture
- topic.implementation.kernel_launch
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/modules/kernel/kernel.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/program.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/kernel.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/binary_loader.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
  role: implementation
created_at: '2026-09-30T00:00:00Z'
updated_at: '2026-12-26T02:22:34Z'
platforms: ['950', a3, a2, 310b, 310p, '910']
---

# Kernel 二进制加载与执行模型

`aclrtBinaryLoadFromFile` 和 `aclrtBinaryLoadFromData` 加载二进制并返回句柄。通过句柄查找核函数时，Runtime 根据加载方式和当前 Device 的状态决定是否需要加载设备侧二进制。

## 注册与对象关系

- [`BinaryLoader::Load`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/binary_loader.cc#L563) 解析加载选项，区分 CPU 与非 CPU 路径。CPU 路径可使用 `PlainProgram`，非 CPU 路径通过 `ElfProgram` 解析 ELF。
- [`Program`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/program.hpp#L96) 管理二进制、核函数名称映射和按 tilingKey 排序的表。[`Kernel`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/inc/kernel/kernel.hpp#L46) 保存所属 Program、核函数名称及偏移等信息。
- [`KernelTable::Lookup`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel.cc#L307) 用 stub 二分查找 Kernel。这条路径与下表中基于二进制句柄的查找入口分开。

## 按名称或标识查找核函数

| 接口 | 查找依据 | 实现 |
| --- | --- | --- |
| `aclrtBinaryGetFunction` | 核函数名称 `kernelName` | [`BinaryGetFunctionByName`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/runtime.cc#L5412) 调用 [`GetKernelByName`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc#L424) 查询 `kernelNameMap_` |
| `aclrtBinaryGetFunctionByEntry`（预留接口，暂不支持） | 核函数标识 `funcEntry` | [`BinaryGetFunctionByEntry`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc#L943) 先调用 `CopySoAndNameToCurrentDevice`，再调用 [`GetKernelByTillingKey`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc#L456)，以 `funcEntry` 作为 tilingKey 二分查找 |

## 设备加载与执行地址

按名称查找时，设备不支持 `RT_FEATURE_XPU` 才会在查找前调用 `CopySoAndNameToCurrentDevice`。按标识查找时，入口直接调用该方法。调用该方法不代表一定发生二进制复制。

- [`CopySoAndNameToCurrentDevice`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc#L1496) 在未使用新加载流程或当前 Device 已有对应指针时直接返回。进入加载分支后，非 CPU 内核在未启用懒加载时调用 `Load2Device`。
- 启用懒加载时，[`Kernel::GetFunctionDevAddr`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/kernel.cc#L103) 经 [`CheckLoaded2Device`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc#L699) 按需触发设备加载。[`Load2Device`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/kernel/program.cc#L708) 检查当前 Device 是否已有二进制基地址，已有则直接返回。
- 获取设备执行地址时，Runtime 将当前 Device 上的二进制对齐基地址与核函数偏移相加。若第二个偏移非零，还会计算第二个地址。

## 适用条件与失效边界

- 查找失败时，先确认使用的是核函数名称还是标识，并核对加载句柄与当前 Context 所属的 Device。
- 分析设备加载时机时，需同时核对 CPU 或非 CPU 路径、懒加载选项及设备端已有的加载状态。

## 相关知识

- [Task 任务类型、资源管理与下发回收模型](task_management_model.md)——内核执行作为计算类 Task 下发
- [Stream SQ/CQ 异步执行与任务回收机制](stream_sqcq_async_mechanism.md)——Kernel 任务经 Stream 下发
- [Kernel 加载与执行 API](../apis/kernel_loading_and_execution/index.md)——二进制加载、核函数查询、参数组装与启动接口
