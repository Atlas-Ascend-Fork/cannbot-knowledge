---
type: API
title: aclrtApiInjectionSetFunc
description: 将指定名称的Runtime接口指向对应的Hook函数实现。设置后，调用该Runtime接口时将跳转到Hook函数执行。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/27_api_hook_interfaces.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/dfx.cpp
  role: implementation
source_headers:
- include/external/acl/acl_rt.h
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

# aclrtApiInjectionSetFunc

## 功能说明

将指定名称的Runtime接口指向对应的Hook函数实现。设置后，调用该Runtime接口时将跳转到Hook函数执行。
可通过本接口注入Hook函数，实现对Runtime接口调用的拦截和统计。若需恢复原始行为，可调用本接口并传入原始函数指针。原始函数指针可通过[aclrtApiInjectionGetFunc](aclrt_api_injection_get_func.md)获取。

## 函数原型

```c
aclError aclrtApiInjectionSetFunc(const char* name, aclrtApiFunc func)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| name | 输入 | 可注入的 Runtime 接口全名，如 `"aclrtMemcpy"`。名称不能为空，须与可注入接口表中的名称完全匹配。 |
| func | 输入 | Hook 函数指针，类型为 `aclrtApiFunc`，不能为空。 |

## 返回值说明

返回 0 表示成功。启用 Hook 时，名称未匹配到可注入的接口会返回 `ACL_ERROR_INVALID_PARAM`。其他非 0 值也表示失败。

## 约束说明

- 本接口建议在调用对应的Runtime接口之前调用，需由用户保证接口调用的时序。
- 调用aclrtApiInjectionSetFunc接口和[aclrtApiInjectionGetFunc](aclrt_api_injection_get_func.md)接口时，需由用户保证多线程调用时序。
- 仅支持可注入接口表中以 `aclrt` 或 `aclmdlRI` 开头的接口，不支持[aclInit](../runtime_configuration/acl_init.md)、[aclFinalize](../runtime_configuration/acl_finalize.md)等接口。
- 产品不支持 Hook 或构建时未启用 Hook 功能时，返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。
