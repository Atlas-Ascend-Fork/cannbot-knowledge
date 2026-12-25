---
title: "SIMT VF 三层函数声明、LAUNCH_BOUND 与 VF_CALL 参数传递规范"
summary: "编写 Ascend 950 SIMT 核函数时须遵循 __simt_callee__、__simt_vf__ 与 __aicore__ Process 三层结构，显式声明 LAUNCH_BOUND 线程上限并按场景选择 GM_ADDR 直转或 GlobalTensor 传参。"
use_when:
  - "首次编写或重构 __simt_vf__ 向量函数，需要确认 LAUNCH_BOUND 与三层函数修饰符规则"
  - "使用 Simt::VF_CALL 启动 SIMT 线程块时不确定 Dim3 线程数与标量/指针参数传递方式"
platforms: [950]
exec_model: [simt]
scope: [kernel]
tags: [domain/compute-simt, domain/kernel-launch, mechanism/vf-context, api/VF_CALL, api/LAUNCH_BOUND]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/vf-declaration.md"
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/vf-call.md"
---

# SIMT VF 三层函数声明、LAUNCH_BOUND 与 VF_CALL 参数传递规范

## 适用条件

适用于 Ascend 950（DAV_3510）平台上已通过算子族选型确认采用 SIMT 编程路线的 Device Kernel 设计与实现阶段。

使用前须通过内核接口查询核对当前目标 CANN SDK 版本下的 SIMT 头文件声明、修饰符和线程数约束，不将 SIMT 实现直接套用到不支持 SIMT VF 的旧架构。

## 要点

### 声明规范

```cpp
__simt_vf__ __aicore__ LAUNCH_BOUND(thread_num) inline void YourKernel(...);
```

- 必须使用 `__simt_vf__` 标记
- `LAUNCH_BOUND(thread_num)` 可选，默认 1024，必须是编译期常量（决定寄存器分配上限）
- 启动线程数 `Dim3` 可与 `LAUNCH_BOUND` 同源，也可运行时收缩，但必须 ≤ `LAUNCH_BOUND`

### 三层结构：`__simt_callee__` → `__simt_vf__` → `__aicore__` Process

```cpp
// __simt_callee__: 被 VF 调用的设备函数（只能进入 VF 调用链）
__simt_callee__ __aicore__ inline float ComputeOne(float v) { ... }

// __simt_vf__: SIMT 向量化函数（VF），LAUNCH_BOUND 限定每核线程数以控制寄存器占用
template <typename T>
__simt_vf__ __aicore__ LAUNCH_BOUND(1024) inline void OpSimtKernel(int64_t total, __gm__ T* x, __gm__ T* y) { ... }

// __aicore__ Process: 外层标量控制流 + UB 管理 + 发射 VF
__aicore__ inline void Process(...) {
    Simt::VF_CALL<OpSimtKernel<T>>(Simt::Dim3(THREAD_NUM), total, x_gm, y_gm);
}
```

- SIMT VF 内**只能调用 `__simt_callee__` 函数或 `__callee__` 函数**——被 VF 调用的 helper 必须带其中之一，否则无法进入 VF 调用链；`__simt_callee__` 函数内同样只能调用这两类（且可使用 SIMT 内置变量如 `threadIdx`/`blockIdx`）。
- 出处：CANN `simd_simt_hybrid_builtin_keywords.md`（SIMT VF 函数约束）。

### 参数类型支持

| 类型类别 | 支持类型 |
|---------|---------|
| 指针类型 | `__gm__ T*`, `__ubuf__ T*`, `GM_ADDR` |
| 标量类型 | bool, int8_t, int16_t, int32_t, int64_t, uint8_t, uint16_t, uint32_t, uint64_t, float, half, bfloat16_t |
| 返回值 | 必须是 void |

### 线程数选择

线程数分档（2048/1024/512…）、按索引位宽分档、运行时收缩策略属切分设计，见调用方提供的切分方案。kernel 侧只须遵守：`LAUNCH_BOUND(N)` 必须是编译期常量（决定寄存器分配上限），`Simt::Dim3` 运行时值不得超过它。

### 相关文档

- VF 调用与参数传递：[vf-call.md](dcache-128b-sector-amplification.md)
- 线程排布与 grid-stride：[thread-stride-pattern.md](../../implementation/compute/simt-stride-write-conflict.md)

### 调用语法

```cpp
AscendC::Simt::VF_CALL<VFFunction>(AscendC::Simt::Dim3(thread_num), args...);
```

- `VFFunction`：要启动的 SIMT VF 函数（带模板参数）
- `Dim3(thread_num)`：启动线程数，编译期常量或运行时值（如 tiling 自适应）；运行时值必须 ≤ VF 的 `LAUNCH_BOUND`
- `args...`：传递给 VF 函数的参数

### 完整示例

### Add 算子

```cpp
template <typename T>
__simt_vf__ __aicore__ LAUNCH_BOUND(512) inline void OpComputeSimt(
    uint64_t count, __gm__ T* x1, __gm__ T* x2, __gm__ T* y) {
    for (uint64_t index = (uint64_t)(
             AscendC::Simt::GetBlockIdx() * AscendC::Simt::GetThreadNum() + AscendC::Simt::GetThreadIdx());
         index < count;
         index += (AscendC::Simt::GetThreadNum() * AscendC::Simt::GetBlockNum())) {
        y[index] = x1[index] + x2[index];
    }
}

template <typename T>
__aicore__ inline void Process(uint64_t count, GM_ADDR x1, GM_ADDR x2, GM_ADDR y) {
    __gm__ T* x1_gm = (__gm__ T*) x1;
    __gm__ T* x2_gm = (__gm__ T*) x2;
    __gm__ T* y_gm = (__gm__ T*) y;
    AscendC::Simt::VF_CALL<OpComputeSimt<T>>(
        AscendC::Simt::Dim3(512), count, x1_gm, x2_gm, y_gm);
}
```

### 参数传递三种方式

```cpp
// ① 按值传（标量/half 位转换）：host 读出转计算类型后按值传
__aicore__ 入口里读 alpha → float alphaVal;   // 半精度手动位展开成 fp32
Simt::VF_CALL<K>(Simt::Dim3(n), alphaVal, ...);

// ② GM 指针 + 索引（scalar_list）：VF 内按 tensor 序号读
__simt_vf__ void Compute(..., __gm__ T1* scalars_gm, uint32_t tensorIdx, ...) {
    float s = (float)scalars_gm[tensorIdx];
}

// ③ UB 数组（__ubuf__）：shape/stride/magic 参数打包进 UB 再传指针
```

## 验证与边界

1. 在目标 DAV_3510 环境完成编译与最小 shape 冒烟运行，检查无编译器地址空间警告、寄存器异常溢出或设备侧异常。
2. 覆盖整除、非整除尾块与空张量边界用例，核验输出精度与确定性。
3. 边界：若算子族规则连续且更适合 SIMD/RegBase 向量化，优先走向量主路径，不因存在 SIMT 接口而盲目改写。

## 来源与关联

- 原始参考：[`vf-declaration.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/vf-declaration.md)（CANN Open Software License Agreement Version 2.0）。
- 原始参考：[`vf-call.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/vf-call.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](dcache-128b-sector-amplification.md)。
