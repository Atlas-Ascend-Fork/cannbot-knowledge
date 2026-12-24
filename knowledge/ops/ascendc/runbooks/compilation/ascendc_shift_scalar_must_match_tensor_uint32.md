---
type: Runbook
title: ShiftLeft/ShiftRight 移位量必须与张量同型
description: LocalTensor<uint32_t> 上调 ShiftLeft/ShiftRight 时字面量移位量是 int，模板推导 unsigned
  int vs int 冲突报 no matching function，需 static_cast<uint32_t>。
tags:
- task.debugging
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-21T11:41:55Z'
platforms:
- 310b
---

# ShiftLeft/ShiftRight 移位量必须与张量同型

## 现象

在 310B 上做 fp16 位式解交织，用 `LocalTensor<uint32_t>` 视图调用 `ShiftLeft` / `ShiftRight`（移位量直接写十进制字面量，如 17/13/31），远程 bisheng 构建报：

```
kernel/interleave_rope_kernel.cpp:182:13: error: no matching function for call to 'ShiftLeft'
            ShiftLeft(s1u, uu32, 17, n);
            ^~~~~~~~~
.../kernel_operator_vec_binary_scalar_intf_impl.h:565:24: note: candidate template ignored:
    deduced conflicting types for parameter 'T' ('unsigned int' vs 'int')
__aicore__ inline void ShiftLeft(const LocalTensor<T>& dst, const LocalTensor<T>& src, const T& scalarValue, ...
.../kernel_operator_vec_binary_scalar_intf_impl.h:579:24: note: candidate template ignored:
    requirement 'Std::is_same<unsigned int, int>::value' was not satisfied [with T = unsigned int, U = int, isSetMask = true]
```

同一文件 21 行 error，全部是 shift 调用；改成 `static_cast<uint32_t>(...)` 后 14 处 shift 全部通过、错误归零。

## 适用场景

- 工程形态：AscendC MemBase kernel，位运算解交织/位域拼接。
- API 路径：`ShiftLeft(dst, src, scalarValue, count)` / `ShiftRight(...)` 的 CALCOUNT 重载。
- 已验证平台：310B（dav-m300）+ CANN 8.5.1；路线优先级：recommended_fastpath。
- 不适用：同型字面量（张量是 int32、字面量也是 int）时可直接写。

## 根因

CALCOUNT 重载只有两种形状：`ShiftLeft(const LocalTensor<T>&, const LocalTensor<T>&, const T& scalar, count)`（要求 scalar 与张量同型）和 `ShiftLeft(..., const U& scalar, ...)` 且 `enable_if is_same<PrimT<T>, U>`。张量是 `uint32_t` 而字面量 `17` 是 `int`：第一个候选推导出 `T` 同时为 `unsigned int` 和 `int` 而冲突，第二个候选的 `is_same<uint32_t,int>` 为假，于是没有可行候选。用 `static_cast<uint32_t>` 让 scalar 与 PrimT 一致即可。

## 解决配方

修改前（构建失败）：

```cpp
ShiftLeft(s1u, uu32, 17, n);
ShiftRight(s1u, s1u, 17, n);
ShiftLeft(s1u, s1u, 13, n);
ShiftRight(s2u, uu32, 15, n);
ShiftLeft(s2u, s2u, 31, n);
```

修改后（移位量显式 uint32）：

```cpp
ShiftLeft(s1u, uu32, static_cast<uint32_t>(17), n);
ShiftRight(s1u, s1u, static_cast<uint32_t>(17), n);
ShiftLeft(s1u, s1u, static_cast<uint32_t>(13), n);
ShiftRight(s2u, uu32, static_cast<uint32_t>(15), n);
ShiftLeft(s2u, s2u, static_cast<uint32_t>(31), n);
```

批量修复用正则替换 `(Shift(?:Left|Right)\([^,]+, [^,]+, )(\d+), n\);` → `\1static_cast<uint32_t>(\2), n);`。

## 设计决策

清位一律用 `(x << k) >> k`，其中右移必须是**逻辑移位**，因此张量统一取 `uint32_t` 视图（同一条 `ShiftRight` 在 uint32 视图上是逻辑右移）。这也是移位量必须写成 uint32 的连带原因：张量与标量同型才能匹配 CALCOUNT 重载。

## 系统信息

- 平台：310B（Ascend310B1 / dav-m300 / DAV_3002）
- 工具链：CANN 8.5.1 aarch64-linux / bisheng，`-std=c++17`
- 头文件路径：`/usr/local/Ascend/cann-8.5.1/aarch64-linux/asc/impl/basic_api/kernel_operator_vec_binary_scalar_intf_impl.h`

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 加 `static_cast<uint32_t>` 后构建输出 `14 shifts fixed`，`grep -ci "error:"` 为 0，`libinterleave_rope_npu.so` 安装成功。来源平台：310b；证据等级：tool_observed
- 修复后同一 kernel 的 fp16/bf16 冒烟用例 matched=1.0（说明移位语义本身正确，不只是编译通过）。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：`ShiftRight` 在 int32 视图上是否为算术右移未单独探针验证；本方案只依赖 uint32 视图的逻辑语义，不依赖 int32 行为。
- 其他二元标量算子的 scalar 类型约束未逐一验证（`Adds(int32 标量)` 在 int32 张量上正常）。
- 若张量是 `int32_t` 而移位量也写成 int，本错误不会出现，但若 int32 视图右移为算术移位则清位公式失效（本 trace 未探针验证该语义；本方案只用 uint32 逻辑右移、不依赖 int32 路径）。

## 坏实践

- 先用未加后缀的十进制字面量写了一整套位运算，直到第一次远程构建才暴露；本地无法离线编译 bisheng，导致一次全量构建被浪费。

