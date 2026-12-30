---
type: API
title: aclmdlSetDump
description: 设置 Dump 参数（JSON 配置文件路径），控制模型/单算子/异常/溢出 Dump 行为。
tags:
- task.lookup
- task.debugging
- topic.implementation.debugging
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/18_dump_configuration.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/toolchain/dump.cpp
  role: implementation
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

# aclmdlSetDump

## 功能说明

设置 Dump 参数，通过 dumpCfgPath 指定 JSON 配置文件路径。同一个进程内可多次调用，配置覆盖策略使得后调用生效。

先调用 `aclInit`、`aclmdlInitDump`，再设置配置并加载模型。已加载的模型需重新加载，执行结束后调用 `aclmdlFinalizeDump`。

### 配置类型

- **模型 Dump 配置**：导出模型每层算子输入输出，与指定模型比对定位精度。默认不启用。
- **单算子 Dump 配置**：导出单个算子输入输出，与指定算子比对定位精度。默认不启用。
- **异常算子 Dump 配置**：导出异常算子数据，用于 AI Core Error 分析。
- **溢出算子 Dump 配置**：导出溢出算子数据，用于溢出原因分析。
- **算子 Dump Watch 模式**：开启指定算子输出观察模式，排查内存踩踏。
- **算子 Kernel 调测信息 Dump**：导出 Ascend C 算子 Kernel 调测信息。

## 函数原型

```c
aclError aclmdlSetDump(const char *dumpCfgPath)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- |:---:| --- |
| dumpCfgPath | 输入 | 非空的 JSON 配置文件路径，包含文件名。若算子输入或输出包含敏感信息，导出数据可能导致信息泄露。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 模型、单算子、溢出、Watch 和 Kernel 调测信息 Dump 需配置 `dump_path`。异常算子 Dump 可省略该项。
- 异常或溢出 Dump 均不能与模型或单算子 Dump 同时开启。溢出 Dump 仅采集 AI Core 算子。
- Watch 仅对静态图或静态子图中的算子生效，仅支持输出数据，不能同时开启溢出或单算子 Dump。
- `aic_err_detail_dump` 仅支持 Atlas A2/A3，要求驱动版本不低于 25.0.RC1。导出时会暂停相关 AI Core，导出完成后会强制退出 Host 侧业务进程。
- Kernel 调测信息 Dump 仅支持 Ascend 950PR/950DT、Atlas A3、Atlas A2、Atlas 200I/500 A2 推理产品和 Atlas 推理系列产品。
- 多次调用对同一模型采用覆盖策略。

## 最小调用示例

- [`5_performance/adump/2_model_dump_config/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/5_performance/adump/2_model_dump_config/main.cpp#L32)
