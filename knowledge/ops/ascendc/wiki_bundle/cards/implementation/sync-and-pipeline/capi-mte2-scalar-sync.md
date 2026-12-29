---
title: C API 的 PIPE_MTE2 与 PIPE_S 核内显式同步
summary: C API 经 asc_copy_gm2ub_align 把索引/标志搬进 UB 供标量读时，asc_sync_mte2 与 PIPE_MTE2→PIPE_V 不约束标量管，须成对调 asc_sync_notify/wait(PIPE_MTE2, PIPE_S, id)；复写 UB 补反边。
use_when:
  - 预取 slot_mapping 或 finished 进 UB 后标量读到 0 或旧值
  - 调 asc_sync_pipe(PIPE_S) 报错或循环漏配平挂死 507014
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/synchronization, domain/data-movement, mechanism/pipe-dependency, mechanism/event-counting, api/asc_sync_notify, api/asc_sync_wait, api/PIPE_MTE2, api/PIPE_S, api/asc_copy_gm2ub_align]
status: stable
sources:
  - asc-devkit@f0163f918570fe7d3d63c034ce28b80ade33bf08:include/c_api/sync/sync.h
---

# C API 的 PIPE_MTE2 与 PIPE_S 核内显式同步

## 适用条件

- Ascend 950（dav-3510）C API 中标量管 `PIPE_S` 读 MTE2 搬入 UB 的元数据（`slot_mapping`、`finished`）；仅裸 `__gm__` 只读 host 预写数据时免同步。

## 要点

`asc_sync_mte2` 只管 `PIPE_MTE3`/`PIPE_V` 不管 `PIPE_S`，`asc_sync_pipe(PIPE_S)` 非法；须在外层核函数用 `asc_sync_notify/wait` 建 `(PIPE_MTE2, PIPE_S)` 序（每对流水 8 个 `EVENT_ID0..7`）：

```cpp
asc_copy_gm2ub_align(ub_slots, slot_mapping, T * slot_bytes); // 32B 对齐 UB
asc_sync_notify(PIPE_MTE2, PIPE_S, EVENT_ID0);
asc_sync_wait(PIPE_MTE2, PIPE_S, EVENT_ID0);
uint64_t slot = reinterpret_cast<__ubuf__ int64_t*>(ub_slots)[t];
// 若同 MTE2 兼供 PIPE_V 则拆 EVENT_ID1/ID0；循环复写 UB 前补反边：
asc_sync_notify(PIPE_S, PIPE_MTE2, EVENT_ID0);
asc_sync_wait(PIPE_S, PIPE_MTE2, EVENT_ID0);
```

| 报错/现象 | 根因 | 修复 |
| --- | --- | --- |
| 标量读 UB 为 0/旧值 | 仅用 `PIPE_MTE2→PIPE_V` 或 `asc_sync_mte2` | 补 `asc_sync_notify/wait(PIPE_MTE2, PIPE_S, id)` |
| `asc_sync_pipe(PIPE_S)` 错 | 单管屏障不支持 `PIPE_S` | 改用跨管 `asc_sync_notify/wait` |
| 挂死 507014 | 同 `(pipe,tpipe,id)` 连续 notify 未 wait | 严格 1:1 配平并守卫尾轮 |

## 验证与边界

- 950（dav-3510）KvCacheAppend 与 MoeGatingTopKSoftmax 均 20/20 通过，与 `compare.asc` 一致；禁止在 `__simd_vf__` 内调用。

## 来源与关联

- 来源：sync.h（`asc-devkit`）。
- 关联：[标量读 GM 同步](scalar-read-dma-sync.md)、[事件方向](event-direction-producer-consumer.md)、[kernel 末尾同步](kernel-exit-sync-before-return.md)。
