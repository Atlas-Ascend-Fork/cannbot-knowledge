---
title: ND 转 NZ 布局转换：随路指令要 256B 对齐，AIV 软件转换与 310P 单条 DMA 是两条替代路径
summary: Matmul 的随路 ND2NZ 指令在内轴非 256B 对齐时带宽利用率低。数据量大时改在 AIV 核做软件转换（实测总耗时 149.82 降到 93.76us）；KV 类数据从上游直接按 NZ 存储；310P 的 Nd2Nz 是 GM 到 UB 到 L1 的软件模拟，GM 已是 L1 镜像布局时改单条 DataCopy 快 1.8 到 3.5 倍。
use_when:
  - msprof 里 Cube 算子 mte2 占比高、等效带宽却很低，输入矩阵内轴非 256B 对齐（例如 N 等于 4095）
  - Nd2Nz 单条 DMA 的输出整片 NaN，DataCopyParams 的 stride 按元素数填了
  - 310P 上在用 DataCopy(L1, GM, Nd2NzParams) 装载操作数，不确定它是不是一条 DMA
  - KV cache 类算子想从源头以 NZ 格式存储，省掉每次加载的转换
platforms: [950, a2, 310p]
exec_model: [cube]
scope: [kernel]
tags: [domain/data-movement, domain/compute-cube, symptom/perf-regression, mechanism/dma-alignment, mechanism/dma-stride, technique/align-tile, api/DataCopy, api/Nd2NzParams, api/DataCopyParams, api/DataCopyPad, api/SyncAll, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/best_practices/matmul_tuning_cases/aiv_nd2nz_conversion.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/310p_gm_to_l1_nd2nz_software_emulation_single_dma.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p60_kv_nz_format_optimization.md
---

# ND 转 NZ 布局转换：随路指令要 256B 对齐，AIV 软件转换与 310P 单条 DMA 是两条替代路径

## 适用条件

- Cube 算子的 GM 操作数装载涉及 ND 到 NZ 转换：随路指令、AIV 核软件转换、上游直接存 NZ、310P 软件模拟的替代，这里给判别与选法。
- 实测参考：AIV 转换来自官方案例（fp16，1024x1024 乘 1024x4095，24 核，MDL 模板）；310P 结论在 Ascend 310P3（dav-m200）与 CANN 9.0.0 上验证；KV NZ 收益为 a2 平台策略卡上的单次数值。
- 随路 ND2NZ 在数据 256B 对齐时是正常路径，这里只覆盖低效判别与替代做法。

## 要点

**判别：mte2 占比高而等效带宽低，先查随路转换的对齐。** Matmul API 内部用随路 ND2NZ 指令同时做格式转换与搬运，输入矩阵内轴（行方向）非 256B 对齐时该指令带宽利用率低，mte2 占比随之抬高。看 msprof 或 msOpProf 的流水图与 mte2 占比；310P 上还要再确认 Nd2Nz 的实现形态（软件模拟，见下）。

**三条路径按条件选。**

| 条件 | 做法 | 实测参考 |
| --- | --- | --- |
| KV 类数据可控制上游存储 | 上游直接按 NZ 存储（[N, D/16, S/16, 16, 16]），LoadB 连续加载、无转换 | a2 上 250us 降到 213us；叠加双页表 210us 降到 178us |
| 内轴非 256B 对齐且数据量大 | AIV 核软件转换：DataCopyPad 搬入 UB，Duplicate 补齐对齐位，逐行 Copy 重排成 NZ 写 workspace，Matmul 读 workspace 的 NZ | 总耗时 149.82us 降到 93.76us，AIC_MTE2 平均 130.77us 降到 22.85us |
| 310P 上 GM 已是 L1 镜像布局 | ND2NZ 重排是恒等变换，改单条 `DataCopy(L1, GM, DataCopyParams)` | 单 case 快 1.8 到 3.5 倍，精度 56/56 保持 |

**AIV 转换的写法与同步。** B 矩阵在 MatmulType 里声明 `CubeFormat::NZ`；AIV 核完成转换与写出后 `SyncAll()`，再 `NotifyEvent<PIPE_MTE3>(4)` 通知，AIC 侧 `WaitEvent(4)` 等待转换完成后再进 Matmul。失效条件明确：矩阵数据总量太小时，AIV 转换无法明显提升有效带宽，引入的多核同步反而使端到端劣化。

**310P 的 Nd2Nz 是软件模拟，不是 DMA。** `DataCopy(L1, GM, Nd2NzParams)` 实际执行 GM 到 UB 的 8KB 临时区搬运、V 管道上的 TransND2NZ 重排、再 UB 到 L1，每个 ND 矩阵前后各一对 `SetFlag`/`WaitFlag`（HardEvent::MTE3_MTE2），即每 8KB 一轮全流水同步；成本是四段之和。burst 数增加只会增加同步轮数。实现结论来自 310P 的 `kernel_operator_data_copy_impl.h` 源码。误读提醒：AIV 编译分支里 plain GM 到 L1 的 DataCopy 报 NOT_SUPPORT，AIC 分支走 `copy_gm_to_cbuf`，不能把 AIV 分支的报错读成 310P 上 plain GM 到 L1 一律不可用。

**单条 DMA 的单位陷阱。** `DataCopyParams` 的 `blockLen`/`srcStride`/`dstStride` 都是 32B DataBlock，不是元素。plane 之间的 gap 按 `planeElems >> 4` 算（一个 32B 块装 16 个 half）：实测首版按元素数错算 gap，少乘 16，输出整片 NaN，表象像数据损坏而不是地址算错。块长字段是 uint16_t，单块上限 65535 个 32B 块，plane 或 gap 超限时回退逐 plane 单发，不能截断。

**GM 不是 L1 镜像布局时先做 prelayout。** 单条 DMA 只在 GM 布局已经是 L1 镜像（[c1][pixel][16] 或 [coBlock][K][16] 形态）时成立；任意 ND 行主序数据要先在 host 侧或前一个 prep kernel 把重排做完，热路径只剩连续搬运。不预排直接替换单条 DMA，读到的是错行错块数据。

## 验证与边界

- AIV 转换数值来自官方文档案例，该文档状态为 draft，数值未在其他来源复核；端到端对比为随路 ND2NZ 149.82us 对 Vector 侧转换 93.76us。
- 310P 的 1.8 到 3.5 倍是同一轮测量的单 case 相对值（4 个 case：约 2.3 倍、3.5 倍、1.8 倍、2.1 倍）；全量 geomean 的提升与其他改动同期落地，不能单独归因。
- a2 的 250 到 213us 与 210 到 178us 是策略卡上的单次数值，未附测量条件。
- 跨代际：软件模拟结论只在 310P（CANN 9.0.0，asc-devkit 固定提交的 impl 源码核对）验证；其他代际的 Nd2Nz 可能是硬件 DMA，不能照搬。
- 误诊对照：另一 conv3d 场景记录 ND2NZ 多 burst 快于 GM 到 UB 分段，通路上下文不同，不要跨场景反推"ND2NZ 快"或"ND2NZ 慢"。

## 来源与关联

- 来源：aiv_nd2nz_conversion.md（`ops/ascendc/guides/operator_practice/best_practices/matmul_tuning_cases/`），支持对齐判别与 AIV 软件转换方案及数值；310p_gm_to_l1_nd2nz_software_emulation_single_dma.md（`ops/ascendc/runbooks/performance/`），支持 310P 软件模拟机制、单条 DMA 替代与单位陷阱；p60_kv_nz_format_optimization.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持上游 NZ 存储路径。
- DataCopy 参数的 stride 单位与尾块取整见 [DataCopyExtParams 的 stride 单位与尾块取整](../../implementation/data-movement/datacopyextparams-stride-tail-round.md)。
- 310P 上缺 DataCopyPad 的替代决策见 [310P 的 DataCopyPad 替代](../../implementation/data-movement/datacopypad-fallback-replacement.md)。
- 把输入常驻片上的另一条路径见 [Matmul 输入预加载到片上](onchip-cache-matmul-preload.md)。
