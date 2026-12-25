# C API 实施契约

设备侧计算、搬运、同步及寄存器运算使用目标 SDK 支持的 C API。Host 的 aclrt 运行时、编译入口属性、标准 C++、tiling 数据结构和算法辅助函数不属于整算子封装，按目标工程契约保留。

## 接口选择

| 功能 | C API 实施方式 | 必须核对的语义 |
|---|---|---|
| MatMul | `asc_copy_l12l0a` / `asc_copy_l12l0b` → `asc_mmad` → `asc_copy_l0c2gm` | dtype、布局、L1/L0 预算、累加与 Fixpipe 同步 |
| Softmax / LayerNorm / RMSNorm | 用寄存器 load/store、归约、算术、Cast 组合实现 | 统计量、稳定性、运算顺序与外部容差；不调用整算子接口 |
| GM → UB | `asc_copy_gm2ub_align`，严格对齐时可用 `asc_copy_gm2ub` | size 字节数、块起点 stride、UB 尾部容量、padding |
| UB → GM | `asc_copy_ub2gm_align`，严格对齐时可用 `asc_copy_ub2gm` | 写回真实长度、目的范围、stride 与同步 |
| UB → UB | `asc_copy_ub2ub` 或寄存器 load/store | 搬运单位、非对齐边界、重叠区间和读写顺序 |
| 多维 DMA | `asc_ndim_copy_gm2ub` 及对应维度配置接口 | 各维 size/stride 单位、广播轴和目标架构 |
| 片上存储 | 独占的 `__ubuf__` / `__ca__` / `__cb__` / `__cc__` 指针和地址规划 | 对齐、动态内存预算、槽位生命周期；不得混用相互冲突的分配方式 |
| 核内同步 | `asc_sync_notify` / `asc_sync_wait`；同流水用 `asc_sync_pipe` | 生产者与消费者 pipeline、事件 ID、首轮初始化和末轮排空 |
| 跨核同步 | 按通信范围选择 `asc_sync_inter_*` / `asc_sync_intra_*` / `asc_sync_block_*` / `asc_sync_subblock_*` | 参与核、flag ID、次数、调度模式；不同范围不能机械互换 |
| 寄存器计算 | `asc_loadalign*`、`asc_storealign*`、`asc_update_mask_b*`、`asc_add` / `asc_mul` / `asc_exp` 等 | 每拍容量、mask 位宽、Cast 舍入、Pack/Unpack 与目标重载 |
| DMA 原子累加 | `asc_set_atomic_add_*` 与 `asc_disable_dma_atomic` | dtype、初始化和原子模式作用区间 |

这些是接口族导航，不是可直接替换参数的映射表。不同搬运方向使用不同接口；旧接口的 gap、元素数、重复次数不能原样传入新签名。范例中的 `AddUb`、`FillUb`、`Compute` 等自定义函数须在工程内以 C API 实现，不能包装旧基础接口。

## 资料查找

按产品和 CANN 版本用 `asc-harness interfaces discover` 定位 SDK 资料，再用 `asc-harness interfaces read <仓内相对路径>` 核对原型和示例。

API 来源只写 devkit 仓相对路径，例如 `docs/zh/api/SIMD-API/c_api/reg_compute/reg_reduce/asc_reduce_sum.md`、`include/c_api/sync/sync.h`；先定位当前环境实际 devkit 检出，再读取对应文件，不假设知识仓与 devkit 的相邻目录关系。

可复用的本技能内部片段见 [C API 基础片段](c_api_primitives.md)，搬运和循环实例见 [双缓冲设计](../elementwise/double_buffer_design.md)。本技能内部文件仍可用相对链接导航。

## 构建与验证

源码映射用于理解原算子的算法与流水，性能结论以记录的实现和验证范围为准。目标实现及测试驱动均按 C API 入口和参数构建。

同时核对数据布局、单位、生命周期、同步及数值语义。对目标 SDK 做最小编译复核，再执行精度与性能验证；缺少工具链或设备时明确记录未验证项，不沿用历史通过结论。
