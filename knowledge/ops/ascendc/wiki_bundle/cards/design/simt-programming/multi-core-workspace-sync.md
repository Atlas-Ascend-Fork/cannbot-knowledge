---
title: "SIMT 多核 Workspace 数据交换、VF 间同步与事件依赖链"
summary: "多核 SIMT 算子经由 GM workspace 交换中间结果或衔接多次 VF_CALL 时，须依据实际生产消费流水配对跨核同步与硬件事件链，并核对 SetScheduleMode 及头文件契约，避免缺少屏障导致脏读或死锁。"
use_when:
  - "多核 SIMT 算子需要通过 workspace 汇总中间状态或在单核内连续发起多个 VF_CALL"
  - "SIMT VF 与 Vector/DMA 流水线混用时不确定硬件 event 依赖链与核间同步原语选择"
platforms: [950]
exec_model: [simt]
scope: [kernel, cross-core]
tags: [domain/compute-simt, domain/synchronization, mechanism/pipe-dependency, technique/explicit-sync, api/SetScheduleMode]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/multi-core-sync.md"
---

# SIMT 多核 Workspace 数据交换、VF 间同步与事件依赖链

## 适用条件

适用于 Ascend 950（DAV_3510）平台上已通过算子族选型确认采用 SIMT 编程路线的 Device Kernel 设计与实现阶段。

使用前须通过内核接口查询核对当前目标 CANN SDK 版本下的 SIMT 头文件声明、修饰符和线程数约束，不将 SIMT 实现直接套用到不支持 SIMT VF 的旧架构。

## 要点

### 多核之间交换数据

如果需要多核之间交换数据，需要使用 **workspace**：kernel 侧直接使用 workspace 指针，生产者写、`asc_sync_inter_arrive/asc_sync_inter_wait` 跨核同步后消费者读。

以下同步用于 3510 普通纯 AIV kernel（非 SuperKernel 自动同步），kernel 使用 `__mix__(0, 1)`，所有参与的 AIV 均执行配对的通知/等待，并专用保留 `flag_id=14`。`asc_sync()` 先完成本核各流水，`PIPE_MTE3` 发出跨核通知，`PIPE_S` 等待全部 AIV 到达；tiling 须 `SetScheduleMode(1)`。

```cpp
// Kernel 侧
#include "c_api/asc_simd.h"
__gm__ float* ws = (__gm__ float*)workspace;
// ... 使用 workspace 交换数据 ...
asc_sync();
asc_sync_inter_arrive(PIPE_MTE3, 14);
asc_sync_inter_wait(PIPE_S, 14);  // 全核同步
```

> **tiling 侧**（workspace 大小申请、`SetScheduleMode(1)`）属切分设计，见调用方提供的切分方案；**凡 kernel 有 `asc_sync_inter_arrive/asc_sync_inter_wait` 跨核同步，tiling 必须 `SetScheduleMode(1)`**，否则多流死锁。

### 多个 VF_CALL 之间的同步

1. 同一个 kernel 内多个 `Simt::VF_CALL` 之间**仅能保证 block 内 VF 串行**
2. **不能保证全核同步**
3. 如果 `Simt::VF_CALL` 之间需要全核同步：
   - 在同步的位置加上 `asc_sync()` 及配对的 `asc_sync_inter_arrive/asc_sync_inter_wait`
   - tiling 侧须 `SetScheduleMode(1)`（见 `asc-harness-design-plan-tiling`）

```cpp
// 两阶段 kernel 的标准编排（清零 → 跨核同步 → 累加）
asc_vf_call<InitOutputZeroSimt>(dim3(THREAD_NUM), outputSize, outGradGm);
asc_sync();
asc_sync_inter_arrive(PIPE_MTE3, 14);
asc_sync_inter_wait(PIPE_S, 14);
asc_vf_call<ComputeDeformableOffsetGrad>(dim3(THREAD_NUM), ...);
```

### 同步原语全景

| 原语 | 粒度 | 用途 | 前提 |
|------|------|------|------|
| `asc_syncthreads()` | 核内（block 内） | VF 内线程间同步 | 需配合 CUDA 风格 threadIdx |
| `asc_sync()` + `asc_sync_inter_arrive/asc_sync_inter_wait` | 跨核 | 多核数据交换/阶段分隔 | `__mix__(0, 1)`；tiling 必须 `SetScheduleMode(1)` |
| `asc_sync_notify/asc_sync_wait` | 流水线 | VF 与 MTE2/MTE3/标量间的依赖 | 保留 event id 配对，避免与其他使用者冲突 |
| `asc_sync_data_barrier(mem_dsb_t::DSB_UB)` | 标量→VF | UB 参数可见性 | 传 `__ubuf__` 前 |

### SIMT 与 Vector/DMA 流水线的 event 依赖链

VF 与 MTE2/MTE3/标量之间的数据依赖必须用显式 event，不能靠函数返回顺序：

```cpp
// MTE2_V（加载完成才能算）→ V_MTE3（产出完成才能写回）→ MTE3_MTE2（写回完成才能覆盖输入缓冲）
asc_sync_notify(PIPE_V, PIPE_MTE3, EVENT_ID0);
asc_sync_wait(PIPE_V, PIPE_MTE3, EVENT_ID0);
// outValueGm、finalValues 为 GM/UB 裸指针；以下参数为 Normal 模式。
// blockCount 为块数，blockLen 为每块字节数；GM/UB stride 均为块首到块首的字节距离。
asc_copy_ub2gm_align(outValueGm + gmOffset, finalValues, blockCount, blockLen,
    asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM,
    uint64_t(blockLen) + dstGapBytes,
    ((blockLen + 31) / 32 + srcGapBlocks) * 32);
asc_sync_notify(PIPE_MTE3, PIPE_MTE2, EVENT_ID0);
asc_sync_wait(PIPE_MTE3, PIPE_MTE2, EVENT_ID0);
// 标量写 UB → VF 读：S_V 或 asc_sync_data_barrier(mem_dsb_t::DSB_UB)
```

`dstGapBytes` 为 GM 块间空隙字节数，`srcGapBlocks` 为 UB 块间空隙的 32B 块数；`blockLen` 和两种字节步长须满足该接口的取值范围。不同流水组合各有独立的 event id 池，上例须预留 `EVENT_ID0`，不得与其他未完成的同步对复用。

### 头文件

```cpp
#include "simt_api/device_sync_functions.h"
#include "c_api/asc_simd.h"
```

## 验证与边界

1. 在目标 DAV_3510 环境完成编译与最小 shape 冒烟运行，检查无编译器地址空间警告、寄存器异常溢出或设备侧异常。
2. 覆盖整除、非整除尾块与空张量边界用例，核验输出精度与确定性。
3. 边界：若算子族规则连续且更适合 SIMD/RegBase 向量化，优先走向量主路径，不因存在 SIMT 接口而盲目改写。

## 来源与关联

- 原始参考：[`multi-core-sync.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/multi-core-sync.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../../implementation/sync-and-pipeline/simt-mte-shared-ub-sync.md)。
