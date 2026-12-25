---
title: 2201 迁 3510：基础 API 与硬件差异对照，高阶 API 基本兼容但查卷积类与 Hccl
summary: 2201（arch22）迁 3510（arch35）时高阶 API 基本兼容，卷积类与部分 Hccl 接口除外；基础 API 兼容子集可直接用，ISASI 专属子集（LoadData、Mmad 等）须逐个改造。硬件上 L1 到 GM、GM 到 L0A/L0B 通路被删，新增 UB 到 L1、L0C 到 UB 与 SIMT；UB bank 从 16x3x4KB 变 8x2x16KB；默认 FTZ 把 Subnormal 当 0。
use_when:
  - 移植后编译报 DataCopy 或 LoadData 没有合适的重载，源码里有 L1 到 GM 或 GM 到 L0A 的直搬
  - 迁移后小数值结果与参考不一致，kernel 用了 Exp、Ln、Sqrt、Div 且没传 config
  - A3 上调好的 UB bank 冲突规避 stride 搬到 950 后不再有效
  - Hccl 通信代码用了 BatchWrite、GetRankId 这类接口，要确认 950 上是否可用
platforms: [a3, 950]
exec_model: [simd, cube]
scope: [kernel]
tags: [domain/migration, domain/compute-cube, symptom/wrong-result, mechanism/api-difference, mechanism/ftz, mechanism/platform-capability, api/DataCopy, api/LoadData, api/Mmad, api/FixpipeParamsArch3510, api/LnConfig, api/SetLoadDataBoundary]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ol_149_arch22_arch35_220x_351x_hardware_delta_reference_s.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/cross_gen_migration_guide/3510_arch_migration/2201_to_3510_guide/basic_api_migration.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/cross_gen_migration_guide/3510_arch_migration/2201_to_3510_guide/advanced_api_migration.md
---

# 2201 迁 3510：基础 API 与硬件差异对照，高阶 API 基本兼容但查卷积类与 Hccl

## 适用条件

- 从 2201 架构（arch22，对应 910B/910_93 一类产品）迁移到 3510 架构（arch35，Ascend 950）时判断哪些接口和硬件行为会变。差异表取自 CANN 官方迁移文档（2201_to_3510_guide 的基础/高阶 API 迁移指导与 220x 到 351x 架构变更汇总）。
- 迁移期最常见的两类信号是编译不过（架构专属 API 用法失效）和小数值精度不齐（Subnormal 默认归零），两者都先查本卡的对照表。
- 官方文档之外的实测结论只在本卡明确标注处引用；未列出的行为以目标版本 SDK 头文件为准。

## 要点

**先按 API 分层定改造量。**

| API 分层 | 跨架构策略 |
| --- | --- |
| 高阶 API | 基本全部兼容，vendor 原语（LayerNorm、SoftMax、RmsNorm 等）两边都能用；例外是卷积计算类高阶 API 当前 3510 不支持 |
| 基础 API 兼容子集 | 跨架构兼容（Add、Mul、DataCopy 基本形态） |
| 基础 API ISASI 子集 | 不兼容，架构专属（cube 的 LoadData、Mmad 等），A3 源码里的每一处都要过一遍 |
| 框架 API | 跨架构兼容（软件实现） |
| 编译器 BuiltIn API | 不保证兼容 |

高阶 vendor 原语跨架构正确但可能明显慢于 RegBase 重写：实测一个算子保留 vendor 原语后性能只有 0.38 倍。保功能可以先用它，保性能要按 RegBase 方案重写。

**基础 API 不兼容项逐条对照。**

| 兼容性问题 | 涉及接口 | 迁移做法 |
| --- | --- | --- |
| Subnormal 浮点数在计算中被视为 0 | Exp、Ln、Reciprocal、Sqrt、Rsqrt、Div | config 模板参数配置 algo；不传 config 的 API 与高阶 API 用编译选项 `--cce-ftz`（默认 true，FTZ 模式；false 保留 Subnormal 软件模拟） |
| 不支持 L1 Buffer 直接搬到 GM | DataCopy | 纯 Cube 场景在 GM 多分配单位矩阵，经 Mmad 到 L0C 再 Fixpipe 到 GM；Vector+Cube 融合场景 L1 到 UB 再到 GM |
| 不支持设置 L1 Buffer 边界值 | SetLoadDataBoundary、LoadData | 删除 SetLoadDataBoundary，把循环读取的 LoadData 手动拆成多条实现地址绕回；2201 的 boundaryValue=0 与 3510 行为等价 |
| Cube 不支持 int4b_t | LoadData、Mmad、LoadDataWithTranspose | 先在 Vector Core 把 int4b_t Cast 成 int8_t（经 half 中转），再按 int8_t 矩阵乘 |
| L0A 分形从 Zz 变 Nz | LoadData、Mmad、LoadDataWithTranspose | 用 LoadData2DParamsV2 描述 M/K 轴范围一次搬运；L0A 沿 M 轴复用时要两次 LoadData 把上下半重排成连续 Nz 子矩阵，Mmad 逻辑不用改 |
| 不支持 4:2 结构化稀疏 | LoadDataWithSparse、MmadWithSparse | 改用 LoadData + Mmad 稠密矩阵乘 |
| 不支持 GM 直达 L0A/L0B | LoadData | 拆成 GM 到 L1、L1 到 L0A/L0B 两步 |
| 不支持直接初始化 L0A/L0B | Fill、LoadData | 先 Fill 初始化 L1，再 LoadData 搬到 L0A/L0B |
| Fixpipe 参数结构体变化 | Fixpipe | FixpipeParamsV220 仍兼容，推荐迁到 FixpipeParamsArch3510；非 NZ2ND 场景 dstStride 单位从 32B 变为 element，需按元素重算；ndNum、srcNdStride、dstNdStride 收敛到 params 子结构 |
| 不支持监视指定范围 UB 读写 | CheckLocalMemoryIA | 调测接口，硬件寄存器已删，直接删除调用 |

Subnormal 的典型改法，config 是 const 引用型模板参数，实参必须有静态存储期：

```cpp
// 迁移前（2201）：AscendC::Ln<half>(dstLocal, srcLocal, count);
static constexpr AscendC::LnConfig CONFIG = { AscendC::LnAlgo::PRECISION_1ULP_FTZ_FALSE };
AscendC::Ln<half, CONFIG>(dstLocal, srcLocal, count);
```

**硬件通路与存储变化。**

| 变化 | 说明 |
| --- | --- |
| 删除 L1 到 GM 通路 | DataCopy/DumpTensor 从 L1 写 GM 会编译报错 |
| 删除 GM 到 L0A/L0B 通路 | LoadData 不再支持直达，经 L1 中转 |
| 删除 L0A/L0B 硬件初始化 | InitConstValue、Fill 不再直接初始化 |
| 新增 UB 到 L1 直通 | DataCopy 直达，省掉 UB 到 GM 再到 L1 的绕行 |
| 新增 L0C 到 UB | Fixpipe 单向出口 |
| 新增 ND-DMA | DataCopy 扩展的多维 dim+stride 配置 |
| L1 到 L0A 的转置 | 2201 支持 ZZ 到 ZN，3510 仅 DN 格式，LoadDataWithTranspose 语义变化 |
| UB bank 结构 | 16 bank 组 x 3 bank x 4KB 变为 8 bank 组 x 2 bank x 16KB |
| 新增 SSBuffer | 每核标量可访问存储，AIC 与 AIV 都可用 |
| 新增 SIMT 模式 | 最多 2048 线程直访 GM |

A3 上按 16 bank 组 x 4KB 设计的 bank 冲突规避 stride 不能照搬到 950：更宽的 bank（16KB）降低了单 bank 周期压力，但更粗的粒度产生不同的冲突形态，规避模式要按 950 的 bank 模型重推。

**同步与其他变化。** 核内异步流水同步新增 Mutex（类 CPU 锁）；CrossCoreSetFlag/CrossCoreWaitFlag 新增 AIV0/AIV1 单触发 AIC 等待模式；L2 MicroAPI 场景用 LocalMemBar 替代 SetFlag 加 WaitFlag。AIPP 硬件指令被删，SetAippFunctions/LoadImageToLocal 走软件模拟，性能下降。新增数据类型：fp8_e4m3fn_t、fp8_e5m2_t、hifloat8_t、fp4x2_e1m2_t、fp4x2_e2m1_t，以及作 scale 的 fp8_e8m0_t。

**高阶 API 的三个专项核对点。** Matmul 数据类型组合：int4b_t 组合不再支持，fp8/hifloat8/fp8_e8m0 相关组合与 float/bfloat16_t/int8_t 的多组组合为 3510 新增；扩展主要在量化（AscendQuant/AscendDequant/AscendAntiQuant 支持 PRE_TOKEN/PRE_GROUP 量化与 fp4x2/fp8 类型）、归约（ReduceSum 支持 int32/uint32/int64/uint64，ReduceMax/ReduceMin 扩整型与 bfloat16_t）、BroadCast 动态 Shape 等。Hccl：BatchWrite、iterate、Query、InterHcclGroupSync、GetWindowsInAddr、GetWindowsOutAddr、GetRankId、GetRankDim、QueueBarrier、GetQueueNum 在 3510 暂不支持；SetReduceType、AlltoAllvWrite 为新增；模板支持 HCCL_SERVER_TYPE_CCU 服务端类型。

## 验证与边界

- 基础与高阶 API 兼容表来自 CANN 官方迁移文档（basic_api_migration、advanced_api_migration，2201_to_3510_guide），属于文档结论，非本卡实测。
- 硬件差异汇总（通路增删、bank 结构、同步、SIMT、新 dtype）来自官方 220x 到 351x 架构变更文档的转录汇总；该汇总自身的使用记录是单次观测，但内容为官方文档原文，可信度以官方文档为准。
- vendor 原语 0.38 倍性能来自单个算子（ada_layer_norm 形态）的实测，是量级参考，不是普适倍数。
- wiki 的平台映射把 2201/arch22 归为 a2 或 a3 的模糊平台；本卡按 A3 到 950 的迁移场景记录，2201 侧行为对 910B 同样成立，未单独上板核对。
- 每一行的精确参数语义（LoadData2DParamsV2 的字段单位、Fixpipe 的 NZ2ND 布局等）以目标 CANN 版本的头文件与官方样例为准，换版本先抽查一两个代表接口。

## 来源与关联

- 来源：basic_api_migration.md 与 advanced_api_migration.md（`ops/ascendc/guides/cross_gen_migration_guide/3510_arch_migration/2201_to_3510_guide/`），支持基础 API 不兼容项表、Subnormal config 写法与高阶 API 兼容结论；ol_149_arch22_arch35_220x_351x_hardware_delta_reference_s.md（`ops/ascendc/runbooks/compilation/`），支持 API 分层策略、硬件通路增删、bank 结构与同步变化。
- Subnormal 的行为细节与失效边界见 [Exp 溢出与 FTZ](../../precision/special-values/exp-overflow-ftz-clamp.md)。
- 迁移工作量分级决策见[迁移分级决策树](porting-tier-decision-tree.md)。
- 按架构子目录隔离专属 API 见[架构子目录隔离](arch-subdirectory-isolation.md)。
