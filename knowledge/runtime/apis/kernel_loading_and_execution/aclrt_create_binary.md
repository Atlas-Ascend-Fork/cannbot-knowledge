---
type: API
title: aclrtCreateBinary
description: "为 Ascend C 自定义算子创建二进制描述符，保存数据指针和长度，不复制二进制数据。"
tags:
- task.lookup
- topic.implementation.kernel_launch
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/14_Kernel_loading_and_execution.md
    role: primary
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
    role: header
  - resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/kernel.cpp
    role: implementation
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
source_headers:
- include/external/acl/acl_rt.h
---

# aclrtCreateBinary

## 功能说明

为 Ascend C 自定义算子创建 `aclrtBinary` 描述符。描述符保存 `data` 指针和 `dataLen`，不复制二进制数据。使用完毕后调用 [aclrtDestroyBinary](aclrt_destroy_binary.md) 销毁描述符。

## 函数原型

```c
aclrtBinary aclrtCreateBinary(const void *data, size_t dataLen)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| data | 输入 | 存放算子二进制文件（`*.o`）数据的内存地址，不能为空。 |
| dataLen | 输入 | 二进制数据的长度，单位为字节。 |

## 返回值说明

成功时返回 `aclrtBinary` 描述符。若 `data` 为空或描述符分配失败，返回空指针。

## 约束说明

- Ascend EP 标准形态下，`data` 指向 Host 内存。Ascend RC 形态或 Control CPU 开放形态下，`data` 指向 Device 内存。
- IPV350 不支持本接口。
