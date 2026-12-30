---
type: API
title: acldumpRegCallback
description: 注册 Dump 数据回调函数，支持通过回调直接获取 Dump 数据而非落盘。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.callback
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/18_dump_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_dump.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/host/adx_datadump_callback.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/adump/adump/adx_dump_process.cpp
  role: implementation
source_headers:
- include/external/acl/acl_dump.h
created_at: '2026-09-15T00:00:00Z'
updated_at: "2026-12-25T07:09:16Z"
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# acldumpRegCallback

## 功能说明

注册 Dump 数据回调函数。注册后 Dump 数据通过回调函数分发给用户，不再落盘。

- 若 `aclInit` 未启用模型或单算子 Dump，先注册回调，再调用 [aclmdlInitDump](aclmdl_init_dump.md)。模型执行结束后调用 [aclmdlFinalizeDump](aclmdl_finalize_dump.md)，再取消注册。
- 若 `aclInit` 已启用模型或单算子 Dump，仍需配置落盘路径。注册回调后通过回调获取数据，可在模型执行后直接取消注册。

## 函数原型

```c
aclError acldumpRegCallback(int32_t (* const messageCallback)(const acldumpChunk *, int32_t), int32_t flag)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| messageCallback | 输入 | 非空回调函数指针。通过 `acldumpChunk.dataBuf` 和 `bufLen` 读取分片数据及其字节数 |
| flag | 输入 | 回调后是否还落盘，当前仅支持 0（不落盘） |

### acldumpChunk 结构

```c
typedef struct acldumpChunk {
    char       fileName[ACL_DUMP_MAX_FILE_PATH_LENGTH];
    uint32_t   bufLen;
    uint32_t   isLastChunk;
    int64_t    offset;
    int32_t    flag;
    uint8_t    dataBuf[0];
} acldumpChunk;
```

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 已有回调时，重复注册可能返回成功，但不会替换原回调。需要更换时先调用 [acldumpUnregCallback](acldump_unreg_callback.md)。

## 最小调用示例

- [`5_performance/adump/1_adump_callback/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/1_adump_callback/main.cpp#L105)
