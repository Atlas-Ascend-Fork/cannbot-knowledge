# FlashAttention 类算子 — 实现层参考(跨核同步 / 按通路选择 L0C 写回 C API / 平台参数)

> 本文承接设计决策，给出 C API 的同步、数据通路和平台约束。只使用公开文档与源码确认的原型，不保留无直接等价 C 接口的高阶参数结构。

## §1 平台 modeId 取值(先确定目标平台)

跨核 C API 通过函数名区分模式，不向模板传 modeId。模式 0：`asc_sync_inter_arrive/wait`（同类核）；模式 1：`asc_sync_subblock_arrive/wait`（同 AI Core 的两个 AIV）；模式 2：`asc_sync_block_arrive/wait`（AIC 与全部 AIV）；模式 4：`asc_sync_intra_arrive/wait`（AIC 与单个 AIV，仅 3510）。模式 4 的参数为 `(pipe_t pipe, uint64_t sync_id)`；模式 0/1/2 的参数为 `(pipe_t pipe, int64_t flag_id)`。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/inter_core_sync/`，声明：`asc-devkit: include/c_api/sync/sync.h`。模式 4 在 AIC 侧 ID 0~15 对应 AIV0 的 0~15，16~31 对应 AIV1 的 0~15；不是旧 C++ 接口的 0~10 / 16~26 范围。

## §2 flagId 冲突与 pipe 约束(asc-devkit 公开文档)

每类跨核事件分配独立 sync_id，避免 task 边界、P-ready 与 buffer-free 复用计数器。模式 4 计数器最多累计 15 次未消费通知。不要照搬已删除的 C++ 高阶对象的内部 flag 保留区作为 C API 约束。

模式 4 的 arrive：AIC 支持 `PIPE_S/M/MTE1/MTE2/FIX`，AIV 支持 `PIPE_S/MTE2/MTE3/V`。wait 的 pipe 参数不生效，但调用仍阻塞后续流水；必须按源文档选择合法参数。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/inter_core_sync/asc_sync_intra_arrive.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/inter_core_sync/asc_sync_intra_wait.md`。其它模式按各自页面核实，不能套用模式 4。

## §3 跨核同步实现骨架(承接 design/execution.md §3.2 的架构模式选择)

核函数采用原型要求的执行空间；模式 4 使用 `__mix__(1, 2)`，不使用 `__cube__` / `__vector__` 核函数包装。先确定生产者、消费者和每个槽位的空闲/就绪事件，再发射通知。

### §3.1 模式 B:双 AIV 全参与(充分利用 Vector 算力)

3510 模式 4：AIC 读取双 AIV 产生的不同半块前分别等待两个 ID；双 AIV 参与者与 ID 映射必须匹配。以下为成对片段，不能在同一个参与者上顺序执行：

AIV1 完成 UB→L1 后：

```cpp
asc_sync_intra_arrive(PIPE_MTE3, 3);
```

AIC 等待对应 AIV1：

```cpp
asc_sync_intra_wait(PIPE_MTE1, 19);
```

缓冲回收需要另一组反向事件。模式 2 仅在所有 AIV 都实际参与时使用。

### §3.2 模式 A(简化替代):单 AIV + AIV1 early-return

只有 AIV0 生产时，在 3510 用模式 4 与 AIC 握手，不能用要求全部 AIV 到达的模式 2 后再让 AIV1 退出。A2/A3 不支持模式 4，须重新设计参与者协议，不提供近似替换。

### §3.3 PIPE 映射约定(FA 4-stage)

| 数据边 | 生产完成流水 | 消费者 |
|---|---|---|
| Cube score→Vector | PIPE_FIX | V1 的 MTE2/V，按实际通路 |
| Vector P→Cube | PIPE_MTE3 | Cube 的 MTE1 |
| Cube PV→Vector | PIPE_FIX | V2 的 MTE2/V |
| 槽位可复用 | 最后一次读取所在流水 | 下一轮写入者 |

跨核信号不替代本核 MTE、VF 和 FIX 的数据依赖事件；wait 的 pipe 不决定消费者仅一条流水被阻塞。

### §3.4 架构模式决策建议

先以单参与者/单槽位验证，再扩展双 AIV 和多槽位。尾 task 的参与者必须继续完成所有已承诺的通知与等待。

## §4 按通路选择 L0C 写回 C API 输出参数(承接 design/execution.md §3.5)

L0C→UB 使用 `asc_copy_l0c2ub`，L0C→GM 使用 `asc_copy_l0c2gm`。3510 的双目标/子块参数按实际原型配置，不传旧 C++ 参数结构。`asc_copy_l0c2gm` 的 ND dst stride 单位元素，src stride 单位 64B；不能把所有 stride 一概视为元素。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_store/asc_copy_l0c2ub.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_store/asc_copy_l0c2gm_arch_3510.md`。L0C 复用前等待 FIX→M，UB 复用前等待最后读者；类型组合按页面核实。

## §5 清单 3(cross-core sync 时序)—— 跨核同步实现自检清单

- 架构支持所选作用域；执行空间匹配。
- arrive 与 wait 的参与者、ID 映射和次数匹配。
- 不复用不同生命周期的信号。
- 记录消费者读完后的 buffer-free 反向事件。
- 尾块、空任务和提前退出不遗漏信号。
- `asc_sync()` 不充当全核 barrier。

## §6 参考资源

`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/inter_core_sync/`、`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/`、`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_compute/mmad_compute/asc_mmad.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_store/`
