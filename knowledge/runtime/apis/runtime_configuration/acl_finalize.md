---
type: API
title: aclFinalize
description: 释放进程内 ACL 资源。标准实现一次清零初始化引用计数，IPV350 需与 aclInit 按次数配对。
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
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/dfx/log/liblog/slog/plog/plog_device_log.c
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/env_vars/ASCEND_LOG_DEVICE_FLUSH_TIMEOUT.md
  role: supporting
source_headers:
- include/external/acl/acl_rt.h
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
# aclFinalize

## 功能说明

释放进程内 ACL 使用的资源。在 Ascend 950PR/950DT、Atlas A3、A2、200I/500 A2 推理、推理及训练系列上，顺序调用多次 [aclInit](acl_init.md) 后，一次成功的 aclFinalize 即可清零引用计数。IPV350 要求两者按次数配对，计数减至 0 时才真正去初始化。

- C++ 实现中，`aclFinalizeImpl` 获取递归锁后检查 `aclFinalizeFlag`；若已置位则返回 `ACL_ERROR_REPEAT_FINALIZE`，防止重复去初始化。
- `aclFinalizeInternal` 先结束日志回传、遍历资源统计并调用 `MsprofFinalize`，再依次执行算子编译和模型回调、按需清理 Dump 服务、执行 DVPP 回调、按需注销 Kernel 填充函数并禁用默认 Device，最后执行 OTHER 回调。
- 最终设置 `aclFinalizeFlag = true`、`aclInitRefCount = 0`。
- 在 Ascend EP 标准形态下，涉及 Device 业务日志回传到 Host 时，为等待 ERROR 和 EVENT 日志回传，默认最多等待 2000 ms。可用 `ASCEND_LOG_DEVICE_FLUSH_TIMEOUT` 设置等待上限（0 至 180000 ms），设为 0 可取消这段等待。

## 函数原型

```c
aclError aclFinalize(void);
```

## 参数说明

无。

## 返回值说明

返回 0 表示成功，其他值表示失败。常见失败场景如下。

| 内部错误 | 触发点 | 调用方处理 |
| --- | --- | --- |
| `ACL_ERROR_REPEAT_FINALIZE` | C++ 实现中 aclFinalizeFlag 已置位（已去初始化） | 避免在已去初始化进程上再次调用 |
| `ACL_ERROR_INTERNAL_ERROR` | Dump server uninit 回调失败 | 检查 Dump 配置 |
| `ACL_GET_ERRCODE_RTS(rtErr)` | 内部 RTS 操作失败，例如禁用默认 Device 失败 | 按内部错误码排查 |

对外 `aclError` 数值经错误码映射，排查以日志中的内部符号为准。

## 约束说明

- 应在进程退出前完成去初始化。使用 aclFinalize 时须按对应产品的配对规则调用。支持 [aclFinalizeReference](acl_finalize_reference.md) 的产品也可用该接口按次释放引用。
- 不建议在析构函数中调用，否则进程退出时可能因单例析构顺序未知导致异常。

## 最小调用示例

- [`0_quickstart/0_hello_cann/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/0_hello_cann/main.cpp#L228)
- [`0_quickstart/1_error_handling/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/1_error_handling/main.cpp#L85)
- [`0_quickstart/2_system_info/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/2_system_info/main.cpp#L66)
