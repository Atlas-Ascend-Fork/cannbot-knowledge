---
type: Runbook
title: 1-D DataCopy 需 GlobalTensor 包装裸指针
description: CANN 8.5.1 asc 头文件里 1-D DataCopy 只接受 GlobalTensor<T>，直接传 reinterpret_cast<__gm__
  T*> 会报 no matching function，需 SetGlobalBuffer 包装。
tags:
- task.debugging
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# 1-D DataCopy 需 GlobalTensor 包装裸指针

## 现象

单独写探针 kernel 直测 int32 向量位运算语义时，习惯性用裸 `__gm__` 指针做 1-D 搬运：

```
intprobe_kernel.cpp:27:5: error: no matching function for call to 'DataCopy'
    DataCopy(v, reinterpret_cast<__gm__ int32_t*>(in), eight);
...
kernel_operator_data_copy_intf_impl.h:39:45: note: candidate template ignored:
    could not match 'GlobalTensor<T>' against '__gm__ int32_t *' (aka '__gm__ int *')
__aicore__ inline void __inout_pipe__(MTE2) DataCopy(const LocalTensor<T>& dst, const GlobalTensor<T>& src, ...
```

改成局部变量 `eight` 或换 `uint32_t` 都不解决（重试仍 2 errors），最终必须用 `GlobalTensor` 包装。

## 适用场景

- 工程形态：AscendC MemBase kernel / 探针 kernel 的 GM↔UB 1-D 搬运。
- API 路径：`DataCopy(LocalTensor<T>&, GlobalTensor<T>&, count)` 与反向形式。
- 已验证平台：310B（dav-m300）+ CANN 8.5.1；路线优先级：recommended_fastpath。
- 不适用：2-D `DataCopy(LocalTensor, GlobalTensor, DataCopyParams)` 的 strided 形式（另一话题，见 [多块 strided GM→UB DataCopy 平面错位卡](../precision/dav_m300_strided_datacopy_blockcount_plane_misplacement.md)）。

## 根因

CANN 8.5.1 的 `asc/impl/basic_api/kernel_operator_data_copy_intf_impl.h` 只声明了 `DataCopy(const LocalTensor<T>&, const GlobalTensor<T>&, ...)` 这一族重载，没有以 `__gm__ T*` 为源的 1-D 重载；模板推导无法把裸指针匹配成 `GlobalTensor<T>`，因此报 no matching function。把裸地址交给 `GlobalTensor::SetGlobalBuffer` 包装后即可匹配。

## 解决配方

修改前（编译失败）：

```cpp
LocalTensor<int32_t> v = qin.AllocTensor<int32_t>();
DataCopy(v, reinterpret_cast<__gm__ int32_t*>(in), eight);
...
DataCopy(reinterpret_cast<__gm__ int32_t*>(out), r, fiftysix);
```

修改后（GlobalTensor 包装）：

```cpp
GlobalTensor<int32_t> gin;
gin.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(in));
GlobalTensor<int32_t> gout;
gout.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(out));
LocalTensor<int32_t> v = qin.AllocTensor<int32_t>();
DataCopy(v, gin, eight);
...
DataCopy(gout, r, fiftysix);
```

## 设计决策

正式 kernel 一开始就用 `GlobalTensor<T>` 成员（`x_global_`、`cos_global_` 等）并在 `Init` 里 `SetGlobalBuffer`，所以只有探针 kernel 踩到这个坑；探针按同样方式改造后与正式 kernel 结构一致，便于对照。

## 系统信息

- 平台：310B（Ascend310B1 / dav-m300）
- 工具链：CANN 8.5.1 aarch64-linux / bisheng，`-std=c++17`
- 报错头文件：`/usr/local/Ascend/cann-8.5.1/aarch64-linux/asc/impl/basic_api/kernel_operator_data_copy_intf_impl.h`

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 改用 GlobalTensor 后探针 kernel 构建通过，`libintprobe_npu.so` 安装成功（`[100%] Linking CXX shared library libintprobe_npu.so`）。来源平台：310b；证据等级：tool_observed
- 该 .so 随后在设备上成功执行 7 平面探针并返回结果，说明 1-D 搬运路径正确。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：其他 CANN 版本是否提供 `__gm__ T*` 的 1-D 重载未验证；本结论只对 8.5.1 asc 头文件成立。
- 首轮报错曾尝试「把字面量 8 改成 int32_t 局部变量」，无效——说明根因不是 count 类型而是参数类别，若沿用该方向会继续失败。

## 坏实践

- 按旧版教程写裸指针搬运，先在远程完整构建一轮才发现；探针类代码也应先查本机 `asc` 头文件的重载签名再写。

