# Double Buffering / 双缓冲流水线优化设计

## 1. 优化目标

对 memory-bound 的逐元素算子，以两个独占 UB 槽位交替承担搬入、计算和搬出，使不同 tile 的 MTE2、Vector、MTE3 工作重叠。收益取决于实际流水与数据量，需同 case 的 A/B 测量。

单缓冲按 `LOAD → COMPUTE → STORE → 复用` 串行；双缓冲允许一个槽位计算或搬出时，另一个槽位搬入。计算、写回与槽位复用均用 C API 事件明确建立依赖。

## 2. 存储与同步

| 依赖 | 通知与等待 | 目的 |
|---|---|---|
| MTE2 → V | `asc_sync_notify/wait(PIPE_MTE2, PIPE_V, id)` | 计算只读已完成搬入的数据 |
| V → MTE3 | `asc_sync_notify/wait(PIPE_V, PIPE_MTE3, id)` | 搬出只读已完成计算的数据 |
| MTE3 → MTE2 | `asc_sync_notify/wait(PIPE_MTE3, PIPE_MTE2, id)` | 上轮搬出完成后才覆盖同一槽位 |
| 同一流水 | `asc_sync_pipe(pipe)` | 核对该流水内的指令依赖 |

每个槽位预留独立事件 ID。首轮必须产生“槽位可用”事件；结束时等待最后一次写回并消费所有复用事件。不能只加正向事件而遗漏反向复用保护。

## 3. UB 预算与 tiling

`required_ub = buffer_num × sum(align_up(tile_bytes_per_tensor, required_alignment)) + scratch + padding`。

增加槽位后重新求 tile 大小和尾块，不能假定所有 dtype 的 tile 都恰好减半。片上存储采用编译期数组或统一地址规划中的一种，不能将冲突的分配方式混用。原地计算还须证明输入与输出的覆盖顺序安全。

## 4. C API 核心循环

下面是单 AIV 的 FP32 示例：输入和输出 GM 区间不重叠，输出为 `x+x`。每个槽位容量为 256 个 float，尾拍的完整寄存器读取落在已预留 UB 内，只有有效元素写回 GM。`AddUb` 由 [C API 基础片段](../common/c_api_primitives.md) 定义；实际算子需用其对应的寄存器运算链代替。

```cpp
#include "c_api/asc_simd.h"
// AddUb 的定义见 C API 基础片段，须包含在同一翻译单元中。
__vector__ __global__ __aicore__ void DoubleInput(
    __gm__ float* x, __gm__ float* y, uint32_t count)
{
    asc_init();
    constexpr uint32_t tile = 256;
    __ubuf__ float ping[tile];
    __ubuf__ float pong[tile];
    asc_sync_notify(PIPE_MTE3, PIPE_MTE2, EVENT_ID0);
    asc_sync_notify(PIPE_MTE3, PIPE_MTE2, EVENT_ID1);
    for (uint32_t off = 0, turn = 0; off < count; ++turn) {
        const uint32_t len = count - off < tile ? count - off : tile;
        const event_t id = (turn & 1) ? EVENT_ID1 : EVENT_ID0;
        __ubuf__ float* slot = (turn & 1) ? pong : ping;
        asc_sync_wait(PIPE_MTE3, PIPE_MTE2, id);
        asc_copy_gm2ub_align(slot, x + off, len * sizeof(float));
        asc_sync_notify(PIPE_MTE2, PIPE_V, id);
        asc_sync_wait(PIPE_MTE2, PIPE_V, id);
        AddUb(slot, slot, slot, len);
        asc_sync_notify(PIPE_V, PIPE_MTE3, id);
        asc_sync_wait(PIPE_V, PIPE_MTE3, id);
        asc_copy_ub2gm_align(y + off, slot, len * sizeof(float));
        asc_sync_notify(PIPE_MTE3, PIPE_MTE2, id);
        off += len;
    }
    asc_sync_wait(PIPE_MTE3, PIPE_MTE2, EVENT_ID0);
    asc_sync_wait(PIPE_MTE3, PIPE_MTE2, EVENT_ID1);
    asc_sync();
}
```

多核实现先划分每核 GM 范围，再对该范围执行相同槽位协议。输入、输出分离的计算链可分别规划读槽和写槽，并按各自最后消费者设置反向事件。事件对不能与其他子流程冲突。

## 5. 选型与边界

- 全量数据可一次驻留 UB、单 tile 或计算主导时，先比较单缓冲，双缓冲不保证收益。
- Cube/Vector 融合的多级缓冲依据 L1/L0/UB 数据流和生产消费关系决定，不按固定“三缓冲”套用。
- 只有缓冲槽位增加而流水仍严格串行时，无法获得预取收益；以 timeline 确认重叠。
- 非对齐长度使用 `asc_copy_gm2ub_align` / `asc_copy_ub2gm_align` 的真实字节数，并核对完整末拍 UB 容量。多块搬运另行核对 stride 单位。

## 6. 验证

覆盖空输入、单 tile、两 tile、奇偶 tile 数、非对齐尾块及多个 dtype；检查输出、槽位复用与事件排空。随后在相同环境、相同用例和计时协议下比较单/双缓冲。C API 文档来源为 devkit 仓相对路径 `include/c_api/sync/sync.h`、`include/c_api/vector_datamove/vector_datamove.h`，以目标 SDK 的实际支持为准。
