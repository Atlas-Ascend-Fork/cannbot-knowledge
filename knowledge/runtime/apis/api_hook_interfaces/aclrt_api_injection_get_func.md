---
type: API
title: aclrtApiInjectionGetFunc
description: 获取指定名称的Runtime接口的原始实现函数指针和当前实现函数指针。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.resource_query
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

# aclrtApiInjectionGetFunc

## 功能说明

获取指定名称的Runtime接口的原始实现函数指针和当前实现函数指针。
在运行时初始化阶段，原始实现指针（`originFunc`）与当前实现指针（`currentFunc`）相等。当调用[aclrtApiInjectionSetFunc](aclrt_api_injection_set_func.md)注入Hook函数后，`currentFunc`指向Hook函数，`originFunc`保持不变。当查询`originFunc`和`currentFunc`不一致时，表示该接口实现已被Hook函数替换。

## 函数原型

```c
aclError aclrtApiInjectionGetFunc(const char* name, aclrtApiFunc* originFunc, aclrtApiFunc* currentFunc)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | :---: | --- |
| name | 输入 | 可注入的 Runtime 接口全名，如 `"aclrtMemcpy"`。名称不能为空，须与可注入接口表中的名称完全匹配。 |
| originFunc | 输出 | 原始函数指针。若不需要可传nullptr。类型定义请参见aclrtApiFunc。 |
| currentFunc | 输出 | 当前函数指针。若不需要可传nullptr。类型定义请参见aclrtApiFunc。 |

## 返回值说明

返回 0 表示成功。启用 Hook 时，名称未匹配到可注入的接口会返回 `ACL_ERROR_INVALID_PARAM`。其他非 0 值也表示失败。

## 约束说明

- 产品不支持 Hook 或构建时未启用 Hook 功能时，返回 `ACL_ERROR_FEATURE_UNSUPPORTED`。
- 调用[aclrtApiInjectionSetFunc](aclrt_api_injection_set_func.md)接口和aclrtApiInjectionGetFunc接口时，需由用户保证多线程调用时序。
