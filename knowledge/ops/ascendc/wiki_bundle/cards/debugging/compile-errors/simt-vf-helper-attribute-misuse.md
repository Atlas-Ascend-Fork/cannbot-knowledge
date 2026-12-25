---
title: SIMT 辅助函数误标 __simt_vf__：VF 入口只能调 __simt_callee__
summary: 被 __simt_vf__ 入口调用的辅助函数也标 __simt_vf__ 时，编译器拒绝 VF 到 VF 的普通函数调用，note 写明只能调 simt_callee 属性的设备函数。__simt_vf__ 只留给 asc_vf_call 启动的顶层入口，被调用的辅助函数改 __simt_callee__，函数体不动。
use_when:
  - 报 no matching function for call，note 是 simt_vf function can only call simt_callee function
  - 每个 dtype 模板实例化的调用点都重复同一报错
  - helper 函数与启动入口标了同一个 __simt_vf__
platforms: [950]
exec_model: [simt]
scope: [kernel]
tags: [domain/compute-simt, symptom/compile-error, mechanism/vf-context, api/asc_vf_call]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/simt_vf_helpers_use_simt_callee.md
---

# SIMT 辅助函数误标 __simt_vf__：VF 入口只能调 __simt_callee__

## 适用条件

- Ascend950（dav-3510）direct-launch 单文件 `.asc` 工程，CANN 9.0.1；`asc_vf_call` 启动 `__simt_vf__` 入口，入口内部再调用设备辅助函数。
- 约束来自 SIMT VF 的设备调用约定，与算子语义无关；其他 CANN 版本、a2/a3 未验证。

## 要点

**判别。** 代码不缺模板实参也不缺声明，各 dtype 的模板实例在调用处全部失败：

```text
error: no matching function for call to 'is_nan_t'
note: candidate function not viable: simt_vf function can only call simt_callee function
9 errors generated.
```

成因是被调用的 helper 与启动入口标了同一个 `__simt_vf__`。编译器 note 已写明拒绝原因是函数属性，不要先去改模板参数、重载或 NaN 位模式实现。

**处理。** 只改属性一行，函数体不动：被 `asc_vf_call` 直接启动的顶层函数保留 `__simt_vf__`，它调用的辅助函数改 `__simt_callee__`：

```cpp
template <typename T>
__simt_callee__ inline bool is_nan_t(T x)   // 之前是 __simt_vf__
```

改完构建恢复 `Linking ASC shared library` 与 `Built target`。

**预防。** 审查时区分"启动入口"与"入口调用的设备 helper"，不要因为两者都在 SIMT 侧执行就共用属性；逐个检查每个 `__simt_vf__` 函数体里的自定义调用是否带 `__simt_callee__`；新增 dtype 模板实例后立即编译全部分支，该错误会在每个实例化点重复出现。

## 验证与边界

- 实测（Ascend950，CANN 9.0.1）：修复前 9 条报错、目标未生成；改一行属性后构建通过，真机测试 42/42 通过，干净重建后同测试集再次 42/42。
- 结论只覆盖 CANN 9.0.1 的 SIMT VF 调用约定；编译器后续版本是否放宽或改名未验证。
- 该修复只恢复调用约定合法性，helper 函数体的数值语义正确性仍须独立测试。

## 来源与关联

- 来源：simt_vf_helpers_use_simt_callee.md（`ops/ascendc/runbooks/compilation/`），支持报错形态、属性修复与验证结论。
- VF 内调用上下文的其他限制见 [LocalMemBar 只能在 VF 内使用](../runtime-faults/err-507035-localmembar-context.md)。
- SIMD 与 SIMT 的选型边界见 [SIMD 与 SIMT 的选型：区分寻址层与数据层](../../implementation/compute/simd-vs-simt-selection.md)。
