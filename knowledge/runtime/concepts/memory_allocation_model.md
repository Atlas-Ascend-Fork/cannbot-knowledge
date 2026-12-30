---
type: Concept
title: Memory 分配策略、拷贝语义与虚拟内存模型
description: CANN Runtime 的大页/小页分配策略与内存池、物理内存和虚拟地址解耦及 IPC 共享。区分 aclrtMemcpyAsync 在 H2D/D2H、H2H 场景的同步与异步行为，说明二维复制的方向限制。
tags:
- task.design
- topic.memory
- topic.implementation.memory_management
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/design/modules/memory/memory.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/pool/memory_pool.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/pool/memory_pool_manager.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md
  role: constraint
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-02_Enumerations.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-07_IPC_memory_sharing.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-04_virtual_memory_management.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_base.hpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
created_at: '2026-09-30T04:14:33Z'
updated_at: "2026-12-25T07:09:16Z"
platforms: ['950', a3, a2]
---
# Memory 分配策略、拷贝语义与虚拟内存模型

本卡蒸馏 Runtime 核心层内存管理的关键模型，供选择分配策略、理解同步/异步拷贝差异与虚拟内存接口组合时参考。接口级细节见内存管理 API 卡；本卡聚焦可复用的模型与权衡。

## 分配策略：大页 vs 小页

`aclrtMalloc(devPtr, size, policy)` 的 `policy` 决定页类型与回退策略：

| 策略                           | 语义                                 |
| ------------------------------ | ------------------------------------ |
| `ACL_MEM_MALLOC_HUGE_FIRST`  | 按驱动收到的大小判断，≤ 1 MiB 申请普通页，> 1 MiB 优先申请大页，不足时回退普通页 |
| `ACL_MEM_MALLOC_HUGE_ONLY`   | 仅大页，不足报错                     |
| `ACL_MEM_MALLOC_NORMAL_ONLY` | 仅普通页                               |
| `ACL_MEM_MALLOC_HUGE1G_ONLY` | 仅 1G 大页                           |
| `*_P2P` 变体                 | 对应策略的 P2P 场景版本              |

页大小和可用策略与设备有关。申请时应区分大页优先和仅大页，后者不会回退到普通页。

## 内存池

Runtime 可通过内存池复用内存，减少反复向驱动申请和释放的开销：[`MemoryPool`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/pool/memory_pool.hpp#L23)（`NoCopy`）与 [`MemoryPoolManager`](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/core/src/pool/memory_pool_manager.hpp#L31)（`NoCopy`）。内存池随 Device 创建并归属 Device（见 [Device 资源池](device_lifecycle_and_resources.md)）。

## 拷贝语义：同步 vs 异步

|      | 同步 `aclrtMemcpy`       | 异步 `aclrtMemcpyAsync`                      |
| ---- | -------------------------- | ---------------------------------------------- |
| 行为 | 阻塞 Host 线程直到拷贝完成 | H2D/D2H 使用锁页 Host 内存时可异步下发到指定 Stream。H2D/D2H 识别到非锁页 Host 内存时，先同步 Stream 再同步拷贝 |
| 适用 | 需在接口返回后使用结果 | 满足异步条件且任务依赖允许时，可安排拷贝与计算重叠 |
| 完成确认 | 成功返回后使用结果 | 异步下发后需经 Event/Stream 同步确认完成。同步回退路径在拷贝完成后返回 |

H2D/D2H 需区分锁页 Host 内存（如 `aclrtMallocHost` 申请）与非锁页 Host 内存（如 `malloc` 申请）的返回语义。源码中的非锁页回退执行 `StreamSynchronize(stm, -1)` → `MemCopySync()`。该分支依赖 `IsSupportUserMem()` 支持及地址类型判定，目标环境需结合驱动能力核对。[接口语义](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-03_memory_copy_and_set.md#L146)、[同步回退实现](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc#L2273-L2296)、[地址检查](../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_error.cc#L2841-L2907)

Ascend EP 形态下，`aclrtMemcpyAsync` 的 Host 到 Host 复制不支持异步执行和图捕获。校验通过且需要复制时，先同步 Stream，再同步复制。宽、高均非零时，同步二维复制 `aclrtMemcpy2d` 仅支持 H2D 和 D2H，传入 `ACL_MEMCPY_DEFAULT` 时，若无法推断为这两个方向之一，接口返回失败。

异步下发分支可把拷贝封装为内存类 Task（`TS_TASK_TYPE_MEMCPY`），经 Stream 下发（见 [Task 模型](task_management_model.md)）。具体支持的方向随接口而异。批量拷贝 `aclrtMemcpyBatch*` 一次提交多块，减少下发开销。

## 虚拟内存解耦

物理内存管理把"物理内存"与"虚拟地址"解耦，用于跨进程共享、大内存池等进阶场景：

1. `aclrtMallocPhysical` 分配物理内存，得 handle；
2. `aclrtReserveMemAddress` 预留虚拟地址空间，得 virPtr；
3. `aclrtMapMem` 将 handle 映射到 virPtr，建立可访问映射；
4. 释放顺序：`aclrtUnmapMem` → `aclrtReleaseMemAddress` → `aclrtFreePhysical`。

## IPC 内存共享

进程 A 通过 `aclrtIpcMemGetExportKey` 导出 key，进程 B 通过 `aclrtIpcMemImportByKey` 导入。使用完成后，先由进程 B 调用 `aclrtIpcMemClose`，再由进程 A 调用该接口关闭共享内存。

## 适用条件与失效边界

- 适用：选择分配策略、判断同步/异步拷贝、组合虚拟内存与 IPC 接口。
- 失效边界：页大小（2MB/1G）、策略可用性、带宽类型与 P2P/跨设备能力依赖具体芯片与驱动；策略/方向枚举值以 acl 头文件为准。内存池内部结构随实现演进可能变化。
- 验证方式以 `pool/memory_pool.hpp`、`pool/memory_pool_manager.hpp` 核对池机制，以 `api_error.cc` 核对非锁页拷贝分支，接口语义核对固定版本 API 文档，策略与拷贝方向核对 acl 头文件。设计文档作导读。

## 相关知识

- [Device 生命周期、资源池与回收线程](device_lifecycle_and_resources.md)——内存池归属 Device
- [Task 任务类型、资源管理与下发回收模型](task_management_model.md)——异步拷贝作为内存类 Task
- [内存管理 API](../apis/memory_management/index.md)——分配释放、拷贝、虚拟内存与内存池接口
