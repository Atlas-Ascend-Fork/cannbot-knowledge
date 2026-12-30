---
type: API
title: aclrtCreateStream
description: "C 单参数接口，显式创建最高优先级的 Stream，不能指定优先级或 flag。可创建的数量受已有 Stream 占用情况影响。"
tags:
- task.lookup
- topic.implementation.resource_lifecycle
- topic.implementation.api_layer.c_api
status: stable
sources:
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/docs/zh/api_ref/06_stream_management.md
  role: primary
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/include/external/acl/acl_rt.h
  role: header
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/acl/aclrt_impl/stream.cpp
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/api_c_stream.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/config/arch5162/dev_info_reg.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/api/impl/api_impl.cc
  role: implementation
- resource: cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/src/runtime/driver/npu_driver_res.cc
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

# aclrtCreateStream

## 功能说明

显式创建一个最高优先级的 Stream，用于下发任务。如需指定优先级或 flag，请使用 [aclrtCreateStreamWithConfig](aclrt_create_stream_with_config.md)。

每个 Context 都有一个隐式创建的默认 Stream，优先级也为最高。

## 函数原型

```c
aclError aclrtCreateStream(aclrtStream *stream)
```

## 参数说明

| 参数名 | 输入/输出 | 说明 |
| --- | --- | --- |
| stream | 输出 | 接收 Stream 句柄的指针，不能为空。 |

## 返回值说明

返回 0 表示成功，其他值表示失败。

## 约束说明

- 950、A3、A2 的 Stream 总数上限为 1984，310P 为 1024，310B 为 512，910 为 2048。计算还能显式创建的数量时，需扣除已有的 Stream，包括默认 Stream。
- Hisilicon5162A 支持本接口。可通过 [aclrtGetStreamAvailableNum](aclrt_get_stream_available_num.md) 查询当前 Device 上剩余可用的 Stream 数量。该数量随资源占用情况变化，不能用静态配置值推算。
- Atlas 训练系列产品（910）在多进程场景下接近上限时可能创建失败，建议分批创建或清理冗余 Stream。
- IPV350 不支持。

## 最小调用示例

- [`0_quickstart/0_hello_cann/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/0_hello_cann/main.cpp#L101)
- [`0_quickstart/4_custom_kernel_launch/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/0_quickstart/4_custom_kernel_launch/main.cpp#L48)
- [`1_basic_features/device/0_device_normal/main.cpp`](../../../../cann-runtime-raw/runtime/26da5db6598567508909715ff2d07bfc37c27e94/example/1_basic_features/device/0_device_normal/main.cpp#L22)

## 配套 API 与常见组合

- [aclrtMemcpyAsync](../memory_management/aclrt_memcpy_async.md)——创建出的 Stream 作为异步拷贝等任务的下发队列，拷贝完成时机由该 Stream 的后续同步决定
- [aclrtSynchronizeStream](aclrt_synchronize_stream.md)——阻塞等待本 Stream 上已下发任务全部完成，是读取异步结果前的必经同步
- [aclrtDestroyStream](aclrt_destroy_stream.md)——与创建配对，在资源回收阶段销毁；普通销毁会先等待任务完成
