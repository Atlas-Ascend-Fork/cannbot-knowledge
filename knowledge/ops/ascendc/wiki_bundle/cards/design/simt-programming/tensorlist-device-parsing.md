---
title: "SIMT 动态 TensorList 输入的 ListTensorDesc 内存布局与核内解析"
summary: "面向 foreach 等动态多张量列表输入算子，按 ListTensorDesc 布局在 Host 侧构造描述结构并在 DAV_3510 SIMT VF 内部直接解析各张量基址、shape 与偏移，减少 Host 逐张量循环下发开销。"
use_when:
  - "开发或优化 TensorList 动态多张量算子，需要在 SIMT VF 内解析每个张量的地址与长度"
  - "权衡在 Host 侧展开每个张量元数据还是借助 ListTensorDesc 在 Device 侧统一解析"
platforms: [950]
exec_model: [simt]
scope: [host, kernel]
tags: [domain/compute-simt, domain/tiling-data, mechanism/tiling-data-layout, api/ListTensorDesc]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/tensorlist-handling.md"
---

# SIMT 动态 TensorList 输入的 ListTensorDesc 内存布局与核内解析

## 适用条件

适用于 Ascend 950（DAV_3510）平台上已通过算子族选型确认采用 SIMT 编程路线的 Device Kernel 设计与实现阶段。

使用前须通过内核接口查询核对当前目标 CANN SDK 版本下的 SIMT 头文件声明、修饰符和线程数约束，不将 SIMT 实现直接套用到不支持 SIMT VF 的旧架构。

## 要点

### 概述

`ListTensorDesc` 是昇腾 C 算子开发中用于描述动态输入/动态输出列表的核心数据结构，主要用于核函数直调场景下手动管理多个 Tensor 的元信息与数据指针。

### ListTensorDesc 内存布局

```
ListTensorDesc:
├── ptrOffset (uint64_t)           // dataPtr 的偏移量
├── tensorDesc[0] (TensorDesc)      // 第 0 个 tensor 的描述
│   ├── dim (uint32_t)
│   ├── index (uint32_t)
│   └── shape[SHAPE_DIM] (uint64_t[])  // SHAPE_DIM 固定为 8
├── tensorDesc[1] (TensorDesc)
│   └── ...
└── dataPtr[TENSOR_DESC_NUM] (uintptr_t[])  // 数据指针数组
```

### Host 侧获取 tensorlist 信息

```cpp
int32_t INPUT_IDX = 0;
auto computeNodeInfoPtr = tilingContext_->GetComputeNodeInfo();
auto idxInstanceInfoPtr = computeNodeInfoPtr->GetInputInstanceInfo(INPUT_IDX);
uint64_t tensorNum = idxInstanceInfoPtr->GetInstanceNum();

for (uint64_t i = 0; i < tensorNum; i++) {
    auto idxTensorShapePtr = tilingContext_->GetDynamicInputShape(INPUT_IDX, i);
    auto idxTensorShape = idxTensorShapePtr->GetStorageShape();
    auto idxTensorDtypePtr = tilingContext_->GetDynamicInputDesc(INPUT_IDX, i);
    auto idxDtype = idxTensorDtypePtr->GetDataType();
}
```

### Host 侧 API

| API | 说明 |
|-----|------|
| `GetInputInstanceInfo(ir_index)` | 获取输入实例化对象 |
| `GetInstanceNum()` | 获取动态输入中实际 tensor 个数 |
| `GetDynamicInputShape(dynamicInputIndex, tensorIndex)` | 获取指定 tensor 的 shape |
| `GetDynamicInputDataType(dynamicInputIndex, tensorIndex)` | 获取指定 tensor 的 dtype |

### Device 侧解析（SIMT VF 内部解析）

```cpp
// 获取第 idx 个 tensor 的 GM 地址
__simt_callee__ inline __gm__ T* SimtGetTensorAddr(GM_ADDR tensorListPtr, int64_t idx) {
    __gm__ uint64_t* dataAddr = reinterpret_cast<__gm__ uint64_t*>(tensorListPtr);
    uint64_t tensorPtrOffset = *dataAddr;
    __gm__ uint64_t* tensorPtr = dataAddr + (tensorPtrOffset >> 3);
    return reinterpret_cast<__gm__ T*>(*(tensorPtr + idx));
}

// 获取第 idx 个 tensor 的第 dim 维大小
__simt_callee__ inline uint64_t SimtGetTensorShape(GM_ADDR tensorListPtr, int64_t idx, uint32_t dim) {
    uint32_t dimSize = *(reinterpret_cast<__gm__ uint64_t*>(tensorListPtr) + 1) & 0xffffffff;
    uint32_t descStructSize = 1 + dimSize;
    __gm__ uint64_t* shapeAddrStart = reinterpret_cast<__gm__ uint64_t*>(tensorListPtr) + 1 + descStructSize * idx;
    __gm__ uint64_t* shapePtr = shapeAddrStart + 1 + dim;
    return *shapePtr;
}
```

### 选择建议

| tensor 个数 | 推荐方式 | 原因 |
|------------|---------|------|
| 有限且已知 | host 侧获取 shape → tilingdata 传递 | 简单直接 |
| 不限或大量 | kernel 内直接解析 | 避免 tilingdata 传递大量 shape |

> **注意**：tensor 的地址信息必须在 kernel 侧进行解析，禁止在 host 侧解析后通过 tilingdata 传递。

## 验证与边界

1. 在目标 DAV_3510 环境完成编译与最小 shape 冒烟运行，检查无编译器地址空间警告、寄存器异常溢出或设备侧异常。
2. 覆盖整除、非整除尾块与空张量边界用例，核验输出精度与确定性。
3. 边界：若算子族规则连续且更适合 SIMD/RegBase 向量化，优先走向量主路径，不因存在 SIMT 接口而盲目改写。

## 来源与关联

- 原始参考：[`tensorlist-handling.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/tensorlist-handling.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](vf-declaration-launch-bound.md)。
