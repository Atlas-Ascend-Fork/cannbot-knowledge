---
type: API
title: aclrtSetStreamConfigOpt
description: "向 Stream 配置句柄写入属性值及长度，供 aclrtCreateStreamV2 创建流时使用；与运行中 Stream 属性设置区分。"
tags:
- task.lookup
- topic.implementation
- topic.implementation.api_layer.c_api
status: draft
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/24_other_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_c/runtime/stream.c
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-24T11:39:13Z"
platforms: []
---

# aclrtSetStreamConfigOpt

## 功能说明

本接口仅支持 IPV350。

设置 Stream 配置对象中的属性取值，配合 [aclrtCreateStreamConfigHandle](../operation_apis/aclrt_create_stream_config_handle.md) 和 [aclrtCreateStreamV2](aclrt_create_stream_v2.md) 使用。

## 函数原型

```c
aclError aclrtSetStreamConfigOpt(aclrtStreamConfigHandle *handle, aclrtStreamConfigAttr attr, const void *attrValue, size_t valueSize)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| handle | 输入/输出 | 预先创建的 Stream 配置对象指针 |
| attr | 输入 | 属性类型 |
| attrValue | 输入 | 属性值变量的地址。若属性值本身为指针，传入该指针的地址。 |
| valueSize | 输入 | 按属性值变量的实际类型计算字节数，不能使用 `sizeof(*attrValue)`。 |

| attr | 属性值变量 | attrValue | valueSize |
| --- | --- | --- | --- |
| `ACL_RT_STREAM_PRIORITY` | `uint32_t priority` | `&priority` | `sizeof(priority)` |
| `ACL_RT_STREAM_WORK_SIZE` | `size_t workSize` | `&workSize` | `sizeof(workSize)` |
| `ACL_RT_STREAM_FLAG` | `size_t flag` | `&flag` | `sizeof(flag)` |
| `ACL_RT_STREAM_WORK_ADDR_PTR` | `void *workPtr` | `&workPtr` | `sizeof(workPtr)` |

## 返回值说明

返回 0 表示成功，其他值表示失败。