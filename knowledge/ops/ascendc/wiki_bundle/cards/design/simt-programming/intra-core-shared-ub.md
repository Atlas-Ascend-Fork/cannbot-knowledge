---
title: "SIMT 核内多线程共享 UB 缓冲的指针获取、原子与同步约束"
summary: "在 DAV_3510 SIMT VF 内跨线程共享片上 UB 缓冲时，通过 asc_get_phy_buf_addr 获取物理地址并标注 __ubuf__ 或 __local_mem__ 地址空间，多线程并发读写同一槽位必须使用块内屏障与原子操作防止竞争。"
use_when:
  - "SIMT 核内需要让同一 AI Core 的多个线程或 warp 借助片上 UB 做局部归约与数据共享"
  - "把 UB 指针传入 SIMT VF 时出现地址空间修饰不匹配或多线程共享缓冲数据竞争"
platforms: [950]
exec_model: [simt]
scope: [kernel]
tags: [domain/compute-simt, domain/memory-layout, mechanism/address-space, api/asc_get_phy_buf_addr]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/intra-core-shared.md"
---

# SIMT 核内多线程共享 UB 缓冲的指针获取、原子与同步约束

## 适用条件

适用于 Ascend 950（DAV_3510）平台上已通过算子族选型确认采用 SIMT 编程路线的 Device Kernel 设计与实现阶段。

使用前须通过内核接口查询核对当前目标 CANN SDK 版本下的 SIMT 头文件声明、修饰符和线程数约束，不将 SIMT 实现直接套用到不支持 SIMT VF 的旧架构。

## 要点

### 概述

SIMT 核内多线程之间交换数据需要使用 UB buffer。

### 使用步骤

### 1. 在 kernel 中申请 buffer

```cpp
#include "c_api/asc_simd.h"
constexpr uint32_t SHARED_BYTES = 2048;  // 2048 字节
constexpr uint64_t SHARED_OFFSET = 0;   // 本 buffer 独占 [0, 2048) 字节
```

### 2. 获取数据指针

```cpp
__ubuf__ uint32_t* sharedUbPtr =
    reinterpret_cast<__ubuf__ uint32_t*>(asc_get_phy_buf_addr(SHARED_OFFSET));
```

### 3. 传入 SIMT VF 使用

```cpp
Simt::VF_CALL<OpSimt<T>>(Simt::Dim3(THREAD_NUM), ..., sharedUbPtr);
```

### VF 内访问共享内存

```cpp
__simt_vf__ __aicore__ LAUNCH_BOUND(512) inline void OpSimt(
    ..., __ubuf__ uint32_t* sharedData) {
    // 读取共享数据
    uint32_t val = sharedData[0];
    // 写入共享数据（注意：同地址并发写需用原子操作）
    sharedData[Simt::GetThreadIdx()] = val * 2;
}
```

**UB 空间限定符**：`__ubuf__ T*` 与 `__local_mem__ T*` 等价（同一 UB 地址空间，不同命名约定），VF 参数声明两种写法均可。

**按索引写 UB 的完整示例**（每线程写不同地址，无竞争）：

```cpp
__simt_vf__ __aicore__ LAUNCH_BOUND(SIMT_THREAD_NUM) inline void ComputeExpertFirstIndexSimt(
    int32_t elementNum, int32_t expertStart, int32_t expertEnd,
    __gm__ int32_t *sortedExpertIdGmAddr,
    __local_mem__ int32_t *expertFirstIndexLocalAddr)
{
    for (auto i = Simt::GetThreadIdx(); i < elementNum; i += Simt::GetThreadNum()) {
        auto currExpertId = sortedExpertIdGmAddr[i];
        if (currExpertId >= expertEnd) break;
        auto prevExpertId = (i == 0 ? -1 : sortedExpertIdGmAddr[i - 1]);
        if (currExpertId != prevExpertId) {
            expertFirstIndexLocalAddr[currExpertId - expertStart] = i;  // 写 UB
        }
    }
}
```

**线程间竞争**：写同一地址必须用原子操作，见「注意事项」；每线程写不同地址（如上例）则无竞争。

### 注意事项

- 同地址并发写入需使用原子操作（`asc_atomic_add` 等）。`Simt::AtomicAdd` 的 dtype 注意事项：
  - FP32 直接加；**FP16/BF16 需先转 float 再加**
  - **INT8/UINT8/INT16 需先写到 workspace 再搬回**（原子加不支持窄整型直接累加）
- 共享内存大小受 UB 可用空间限制
- 手工规划的 `SHARED_BYTES` 字节须计入动态 UB 预算，与其他 buffer 错开；`asc_get_phy_buf_addr` 不能与数组方式申请 UB 混用。
- 核内共享 buffer 占用 UB，须与 Data Cache 空间一并预算（`ubSize − Data Cache`）；UB/DCache 分配与 `SetDynUBufSize` 属切分设计，见调用方提供的切分方案。

## 验证与边界

1. 在目标 DAV_3510 环境完成编译与最小 shape 冒烟运行，检查无编译器地址空间警告、寄存器异常溢出或设备侧异常。
2. 覆盖整除、非整除尾块与空张量边界用例，核验输出精度与确定性。
3. 边界：若算子族规则连续且更适合 SIMD/RegBase 向量化，优先走向量主路径，不因存在 SIMT 接口而盲目改写。

## 来源与关联

- 原始参考：[`intra-core-shared.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/intra-core-shared.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](dcache-128b-sector-amplification.md)。
