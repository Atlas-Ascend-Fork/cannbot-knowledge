# 同步与数据一致性

按跨核、Kernel 跨流水和 VF 本地顺序三个域设计同步；不做名称相似但作用域不同的替换。

## 1 核间同步

跨核阶段必须定义参与者、通知/等待模式、workspace 可见性及调度约束。`asc_sync()` 只是核内同步，不能等价替换全核 barrier；无直接等价接口的全核/框架同步调用示例删除，不用单核 API 冒充。需要跨核通信时逐项核对 `asc-devkit: docs/zh/api/SIMD-API/c_api/sync/inter_core_sync/`。

## 2 核内同步

GM/UB 搬运与 VF 是异步流水；用实际 RAW/WAR/WAW 依赖决定是否同步。

### 2.1 概览

| 流水 | 数据流 |
|---|---|
| PIPE_S | 标量控制 |
| PIPE_V | SIMD VF |
| PIPE_MTE2 | GM→UB |
| PIPE_MTE3 | UB→GM |

调用方管理 UB 地址与容量，不存在自动队列 fence 或 C 事件分配器。

### 2.2 核内同步方法

使用 `asc_sync_notify(pipe, tpipe, id)` / `asc_sync_wait(pipe, tpipe, id)` 配对。依据 `asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/asc_sync_notify.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/asc_sync_wait.md`。

#### 2.2.1 asc_sync_notify / asc_sync_wait

```cpp
asc_copy_gm2ub(ubIn, gmIn, bytes);
asc_sync_notify(PIPE_MTE2, PIPE_V, EVENT_ID0);
asc_sync_wait(PIPE_MTE2, PIPE_V, EVENT_ID0);
asc_vf_call<ScaleVf>(ubOut, ubIn, count, scale);
asc_sync_notify(PIPE_V, PIPE_MTE3, EVENT_ID1);
asc_sync_wait(PIPE_V, PIPE_MTE3, EVENT_ID1);
asc_copy_ub2gm(gmOut, ubOut, bytes);
asc_sync_notify(PIPE_MTE3, PIPE_S, EVENT_ID2);
asc_sync_wait(PIPE_MTE3, PIPE_S, EVENT_ID2);
```

`ScaleVf` 见 [VF 规则](vf-programming-rules.md)。此示例使用已预留 float UB，`bytes=count*sizeof(float)` 且为 32 的整数倍；事件已预留、无冲突，指针均满足对齐及容量要求。

#### 2.2.2 持有法则

生产者得到可写权限后才能覆盖槽位，消费者完成所有读取后才能释放复用条件。每种事件在首轮、稳态和末轮保持通知/等待平衡，不能重复通知尚未等待的 ID。

### 2.3 单流水同步 asc_sync_pipe

`asc_sync_pipe(pipe)` 约束指定核内流水，不能替代跨流水事件；支持流水及范围以 `asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/asc_sync_pipe.md` 为准。

### 2.4 VF asc_mem_bar

VF 本地 UB 顺序用 `asc_mem_bar(MEM_TYPE)`，例如 `VST_VLD`；不是模板形式。依据 `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_sync/asc_mem_bar.md`。

### 2.5 不需要同步的情况

独立内存区域之间或已被寄存器依赖保序的计算不默认加 barrier。同流水内的 UB 地址重叠仍按具体 API 约束检查，不把“同流水”泛化成一律无需同步。
