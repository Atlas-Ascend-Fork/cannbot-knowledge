---
type: API
title: aclUpdateDataBuffer
description: "更新 DataBuffer 描述的地址和大小；旧数据内存仍由用户管理，不再使用时须自行释放。"
tags:
- task.lookup
- topic.memory
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/25-03_Operation_APIs.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_base_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/data_buffer.cpp
  role: implementation
source_headers:
- include/external/acl/acl_base_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T08:39:40Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclUpdateDataBuffer

## 功能说明

更新aclDataBuffer中数据的内存及大小。
更新aclDataBuffer后，之前aclDataBuffer中存放数据的内存如果不使用，需及时释放，否则可能会导致内存泄漏。

## 函数原型

```c
aclError aclUpdateDataBuffer(aclDataBuffer *dataBuffer, void *data, size_t size)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| dataBuffer | 输入 | 通过 [aclCreateDataBuffer](acl_create_data_buffer.md) 创建的描述对象，不能为空。接口在原对象上更新地址和大小。 |
| data | 输入 | 新的数据内存地址。底层内存由用户申请和释放，更新描述对象时不会释放原数据内存。 |
| size | 输入 | 内存大小，单位Byte。<br>如果用户需要使用空tensor，则在申请内存时，内存大小最小为1Byte，以保障后续业务正常运行。 |

## 返回值说明

返回0表示成功，返回其他值表示失败，请参见aclError。
