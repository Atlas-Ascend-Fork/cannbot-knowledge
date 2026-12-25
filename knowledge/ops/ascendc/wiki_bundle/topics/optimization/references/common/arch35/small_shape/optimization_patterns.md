# A5 小 shape 跨算子优化范式

> 适用架构：`arch35 / DAV_3510 / Ascend950`。950PR、950DT、CANN 版本和物理核数必须从当前环境取证。本文给出候选结构，不把单个设备上的阈值当作通用常数。

本文用于 Gather、Scatter、Transpose、Elementwise、小轴 Reduce 和形状变换等单 case 时延主导的算子。先按 [小 shape 时延优化流程](index.md) 建立基线，再按本页选择候选。

## 1. 先拆开固定开销和数据通路

将一次 kernel 拆成四段并分别记录耗时或可数成本。

| 层次 | 典型成本 | 首选检查 |
| --- | --- | --- |
| 启动与调度 | launch、block 调度、空核 | 空核 floor 和 block sweep |
| Prologue | 参数搬运、队列/流水初始化、描述符构造 | 少量参数直读、去除不必要的队列和流水初始化、轻量 fast path |
| 任务映射 | block 数、Tile 数、尾核 | 自适应分核和 Tile 配置 |
| 数据通路 | GM 直读、UB 中转、SIMD/SIMT 重排、写回 | 以有效字节、连续性和中转成本做分档 |

单个候选只能改变一个主要机制。组合候选需要说明各机制的独立 A/B 结果和交互原因。

## 2. Launch/Grid Bound

### 适用条件

- 单 case 只有几微秒，空核 floor 占比高。
- block 数增加后 Task Duration 近似单调增加。
- block 数少于物理核数时出现明显空闲核。

### 候选公式

```text
active_cores = min(physical_vector_cores, independent_tasks)
blocks = min(active_cores, ceil(work / target_work_per_block))
tiles = ceil(work / tile_elements)
```

`target_work_per_block` 和 `tile_elements` 必须由目标设备与 case sweep 校准。大 shape 通常先测试接近物理核数的 block 配置。小 shape 必须同时测试少于物理核数的配置，因为额外调度成本可能超过并行收益。

### 验证要求

- 扫描至少 4 档 block 数和 Tile 大小组合。
- 记录空核、半核、全核和超核数配置。
- 比较 Task Duration、有效核数、每核任务量和最差 case。
- 运行时查询 Vector Core 数量，禁止把 64 或其他经验值写死。

## 3. 小 tile 合并和二维任务展平

当每 tile 的尾判定、地址构造、valid shape 和循环簿记成本高于实际计算时，增加行块高或一次处理多个独立 batch。尾块仍按真实有效范围写回，不能用 padding 替代边界检查。

当 `(item, chunk)` 相互独立且当前只按 item 分核时，可以展平为线性任务号，让更多 AI Core 参与。任务数少于物理核数时，展平没有收益。递推轴、归约轴和跨核依赖轴必须保留在原 owner 内。

```text
task = block_idx + iteration * block_num
if task < task_count:
    item = task % item_count
    chunk = task // item_count
    process(item, chunk)
```

必须保留 `task < task_count` 守卫，并检查展平后 GM 局部性和尾任务负载。

## 4. 小 tile、非均匀分核和缓冲深度

小 shape 的 tile 选择同时影响搬运和调度。tile 过大时，首块搬入（GM→UB）和尾块搬出（UB→GM）等无法被 double-buffer 流水掩盖的首尾开销占比会升高，且只有少数 tile 可供分核。可以在满足对齐、UB 容量和向量指令粒度的范围内降低 tile，重点比较首块搬入、稳态块以及末块搬出的实际时间。tile 变小时不能只看 tile 循环次数，必须把完整 Task Duration 和尾块边界一起纳入 A/B。

将任务数记为 `T`，有效核数记为 `C`。为避免让大多数核空转，使用商和余数分配任务量：

```text
C = min(requested_cores, physical_cores, T)   # T 和候选核数均为正
base = T // C
extra = T % C
for core in [0, C):
    core_tiles = base + (core < extra ? 1 : 0)
```

例如 29 个核各处理 3 个 tile，共 87 个独立 tile。设备有至少 44 个可用核时，可试用 44 个核，前 43 个核各承担 2 个 tile，最后 1 个核承担 1 个 tile。实现中应根据实际 `core_tiles` 计算首块、稳态块和末块搬出，不能用统一的 `T/C` 向上取整让空 tile 参与流水。任务序号仍须满足 `task < T`，输出地址的 owner 也必须保持唯一。

双缓冲只在同一核至少有两个可重叠 tile 且搬运能够被计算隐藏时保留。按每个核实际的 `core_tiles` 选择路径。仅处理一个 tile 的核可以使用单缓冲，保留搬入、计算和搬出的必要同步。

核数仍需与启动成本共同选择。对非常小的 `T`，按 `C=1, 2, ..., min(T, physical_cores)` 做 sweep，比较完整 Task Duration 和空核 floor。通常先取能覆盖全部 tile 的最少核数，再验证增加核数是否确实降低关键路径。该选择与“尽量用满核”存在取舍，必须按 shape 档位保留运行时门控，不能固定使用全物理核数。

每个候选至少记录 `tile_elements`、首块搬入/稳态搬运/末块搬出次数、`T`、`C`、各核 tile 数、缓冲深度和 Task Duration。正确性覆盖 `T=1`、`T<requested_cores`、`T%C=0`、`T%C=1`、末 tile 不满以及单缓冲和双缓冲切换边界。收益判定使用同一 warmup、repeat、stream 和同步口径，并同时查看最慢核时间，避免平均值掩盖余数核尾部。

## 5. 数据通路分档

| 条件 | 优先候选 | 主要风险 |
| --- | --- | --- |
| 极小 payload，固定开销主导 | GM 直读直写、轻量 SIMT | 离散访问可能放大访存延迟 |
| 中等 payload，GM 跨步明显 | UB 中转、向量化重排、有限双缓冲 | 中转和同步成本超过访存收益 |
| 较大 payload 或稳定带宽需求 | Gather、NDDMA、Transpose 等专用路径 | 初始化、资源占用和尾块复杂度 |

每个档位使用独立 tiling key 或明确运行时门控。门控条件至少包含 shape、dtype、布局、对齐、UB 预算和索引语义。不要因为输入能够放入 UB 就默认全量 staging，也不要在小 shape 无证据时启用双缓冲、复杂队列或参数分组复制。

## 6. Prologue 简化和编译期特化

- 尽量不使用 TilingData。能由 shape、Tile 大小和核号推导的值留在设备侧现算，仅在 kernel 无法从已有入参或编译期常量得到必要的动态信息时传入对应字段。
- 参数结构只保留 kernel 真正需要的最小字段，避免为每个 Tile 搬运重复元数据。
- 小 rank、固定布局、2 次幂除数和固定 dtype 使用编译期特化。
- 简单规则访存可评估 C API 和裸地址，必须绑定目标 SDK 的接口证据。
- 参数分组复制默认关闭，只有 profiling 证明多核同址读取成为瓶颈时才建立独立 A/B。

这些改动属于 Prologue 优化，不能用 Scalar 指令占比下降代替完整 Task Duration 验证。

## 7. 统一实验台账

每个候选至少记录以下字段。

```text
case_id, soc, cann_version, dtype, shape
physical_cores, blocks, tile_elements, tiles_per_core
path, tile, ub_bytes, tiling_bytes, fallback
floor_us, task_duration_us, aiv_time_us
mean_ratio, worst_case_ratio, correctness, decision
```

保留总体均值、分 shape 档位结果和最差单例。总体变快但某个必达 case 明显退化时，不应直接晋升。空核探针和诊断分支在实验结束后必须回滚。

## 8. 常见反模式

- 小 shape 无条件使用全部物理核。
- 用单个 case 的最佳 block 数覆盖所有 shape。
- 直接改原 kernel，导致候选不可回滚。
- 只比较 kernel body，不比较完整 Task Duration。
- 只看平均值，不看最差 case。
- 将 A5 某个 SKU 或 CANN 版本的阈值写成跨环境规则。
