---
type: API
title: aclInit
description: "初始化 ACL 环境。标准实现重复初始化会增加引用计数并返回 ACL_ERROR_REPEAT_INITIALIZE，此时不比较配置哈希。IPV350 需按次数配对调用 aclInit 和 aclFinalize。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/02_initialization_and_deinitialization.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_c/common/acl_rt.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime_compact/c_base/src/ref_obj.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/acl_rt_impl_base.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
created_at: '2026-09-15T00:00:00Z'
updated_at: '2026-12-25T07:44:03Z'
platforms:
- '950'
- 'a3'
- 'a2'
- '310b'
- '310p'
- '910'
---

# aclInit

## 功能说明

初始化函数。使用 acl 接口开发应用时，必须先调用 aclInit，否则后续系统内部资源初始化失败。可通过 json 配置文件开启 Dump、Profiling、默认 Device、栈空间等功能。满足默认需求时传入 NULL。

## 函数原型

```c
aclError aclInit(const char *configPath);
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| configPath | 输入 | 配置文件路径（含文件名）的指针，json 格式。传入 NULL 或空 json 使用默认配置。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。标准实现中，以下返回值需要区分处理。

| 返回值 | 触发条件 | 调用方处理 |
| --- | --- | --- |
| `ACL_ERROR_REPEAT_INITIALIZE` | 引用计数大于 0 时再次调用。计数加一后立即返回，未读取或校验本次配置。 | 已确认初始化成功时可以忽略该返回值，继续处理业务。按引用计数管理时仍需释放本次引用。 |
| `ACL_ERROR_INVALID_PARAM` | 引用计数归零后再次初始化，已保存的首次配置哈希非空且与本次配置哈希不一致。 | 保持配置内容一致后重试。 |
| `ACL_ERROR_INTERNAL_ERROR` | 获取 SoC 版本失败（`socName == nullptr`）。 | 检查驱动和固件安装情况。 |
| `ACL_GET_ERRCODE_RTS(rtErr)` | Dump、默认 Device 等内部 RTS 操作失败。 | 结合日志中的内部错误码排查。 |

内部错误码会映射为对外返回的 `aclError`，排查时可结合日志中的内部错误码。

## 约束说明

### 标准实现

同一进程可以多次调用 `aclInit`，各次配置应保持一致。引用计数大于 0 时，只有首次配置生效。配置哈希校验位于重复初始化的提前返回之后，仅在引用计数为 0 时才可能执行。

- 使用 [aclFinalize](acl_finalize.md) 时，按顺序初始化和去初始化。连续调用多次 `aclInit` 后，一次成功的 `aclFinalize` 即可将引用计数清零。
- 使用 [aclFinalizeReference](acl_finalize_reference.md) 时，每次 `aclInit` 都要对应释放一次引用，计数减到 0 才真正去初始化。支持顺序调用和并发调用。
- `aclInitImpl` 全程持有进程级递归互斥锁（`GetAclInitMutex()`）。并发调用时计数更新受锁保护，首次生效的配置取决于调用顺序。需要确定首次配置时，应由调用方串行完成首次初始化。

### IPV350

`aclInit` 与 [aclFinalize](acl_finalize.md) 需要按次数配对。每次成功获取引用都返回 `ACL_SUCCESS`，获取失败返回 `ACL_ERROR_INTERNAL_ERROR`。连续初始化多次时只有第一次配置生效，释放最后一次引用才真正去初始化。完全去初始化后再次调用 `aclInit`，可以使用新的配置。

## 最小调用示例

- [`0_quickstart/0_hello_cann/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/0_hello_cann/main.cpp#L91)
- [`0_quickstart/1_error_handling/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/1_error_handling/main.cpp#L51)
- [`0_quickstart/2_system_info/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/2_system_info/main.cpp#L44)
