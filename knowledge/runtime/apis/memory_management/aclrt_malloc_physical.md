---
type: API
title: aclrtMallocPhysical
description: 申请 Host 或 Device 物理内存，返回物理内存 handle，可配合虚拟内存管理接口使用。
tags:
- task.lookup
- topic.implementation.memory_management
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/11-04_virtual_memory_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/memory.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-04_Structs.md
  role: supporting
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl_vmm.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_mem.cc
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T03:37:43Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---
# aclrtMallocPhysical

## 功能说明

申请 Host 或 Device 物理内存，返回物理内存 handle，可配合虚拟内存管理接口使用。

`aclrtMallocPhysicalImpl` 将 `prop` 转换为 `rtDrvMemProp_t` 后调用 `rtMallocPhysical`。

## 函数原型

```c
aclError aclrtMallocPhysical(aclrtDrvMemHandle *handle, size_t size, const aclrtPhysicalMemProp *prop, uint64_t flags)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| handle | 输出 | 存放物理内存信息的 handle |
| size | 输入 | 物理内存大小，单位为 Byte，须大于 0。建议按 [aclrtMemGetAllocationGranularity](aclrt_mem_get_allocation_granularity.md) 查询到的粒度对齐。 |
| prop | 输入 | 物理内存属性，见 `aclrtPhysicalMemProp`。`handleType` 设为 `ACL_MEM_HANDLE_TYPE_NONE`，`allocationType` 设为 `ACL_MEM_ALLOCATION_TYPE_PINNED`。 |
| flags | 输入 | 预留，固定设置为 0 |

## 返回值说明

返回 0 表示成功，返回其他值表示失败，参见 aclError。

## 约束说明

- Atlas 200I/500 A2 推理产品（310B）的 Ascend RC 形态不支持本接口。
- 在 Atlas A3、Atlas A2、310B、310P 和 910 上，`prop.location.type` 为 `ACL_MEM_LOCATION_TYPE_HOST_NUMA` 时，`prop.memAttr` 不支持普通内存选项（如 `ACL_MEM_NORMAL`）。
- 在 Atlas A3 超节点产品上，`ACL_MEM_LOCATION_TYPE_HOST_NUMA` 与 P2P 内存选项（如 `ACL_MEM_P2P_HUGE`）组合使用时，可申请的最大内存随服务器型号和 BIOS 版本而异。
- `ACL_HBM_MEM_NORMAL`：普通内存，接口内部会按照 `ACL_HBM_MEM_HUGE` 类型申请大页内存。

以下 1 GB 大页选项仅支持 Device 内存。

| `prop.memAttr` | 支持的产品 |
| --- | --- |
| `ACL_MEM_HUGE1G` | 仅 Atlas A3、Atlas A2 系列产品 |
| `ACL_HBM_MEM_HUGE1G` | Ascend 950、Atlas A3、Atlas A2 系列产品 |
| `ACL_MEM_P2P_HUGE1G` | 仅 Atlas A3 系列产品的部分互联形态，以接口实际返回结果为准 |

## 最小调用示例

- [`1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/12_cross_server_physical_memory_sharing_withoutpid/server.cpp#L60)
- [`1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/7_physical_memory_sharing_withpid/proc_a.cpp#L48)
- [`1_basic_features/memory/8_physical_memory_sharing_withoutpid/proc_a.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/memory/8_physical_memory_sharing_withoutpid/proc_a.cpp#L48)
