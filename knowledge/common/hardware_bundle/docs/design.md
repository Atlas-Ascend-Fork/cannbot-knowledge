# 建模说明

本文说明昇腾 NPU 硬件模型为什么建成现在这个样子：它要回答哪些问题，分成哪些领域，每个领域里有哪些关键取舍。表和字段的逐项含义见 [表与字段字典](table-dictionary.md)，整体结构见 [物理实体关系图](erd/erd-physical.md)；只想看实体和关系、不关心字段时，见把关联表折叠成多对多连线的 [概念数据模型图](erd/erd-conceptual.md)。

## 模型要回答的问题

写 Ascend C 算子时，下面这些问题需要查硬件参数才能回答：

- 这个型号是哪个架构？某个存储单元多大、要求几字节对齐？
- 手上这颗芯片是哪个规格型号、哪个规格分档？有多少个 Cube Core、多大的内存？
- 数据能不能从 A 直接搬到 B？走哪条流水，带宽多少？
- 某个执行单元支持哪些数据类型？用 FP32 比 FP16 慢多少？
- 用某个单元或接口有哪些必须遵守的限制？
- 从旧架构迁移到新架构，哪些行为变了？

模型把回答这些问题所需的事实整理成一个 SQLite 数据库，并且让每一条都能追溯到文档的某一行。

## 总体结构

模型有 47 张规范化物理表、24 个只读视图，分十一个领域。领域之间的关系是分层的：

```
身份       npu_arch → product_series → product → sku          事实属于哪个架构、哪个型号
           binning、sku_binning、sku_code_rule                 规格分档，规格型号属于哪个档位、怎样编号
拓扑       component_type, component, component_relation      架构由哪些组件组成
词表       unit_dimension, unit, metric, data_type, pipeline, condition
─────────────────────────────────────────────────────────────  以上是事实的骨架
规格       component_spec, product_spec, binning_spec, sku_spec    按主体拆分的四张规范化规格窄表
           instruction_queue, instruction_throughput               队列深度与核内指令每周期吞吐
           arch_dtype, unit_dtype, unit_dtype_conversion,          按语义拆分的五张规范化类型窄表
           cube_mmad_spec, dtype_relative_perf
通路       data_path                                              数据怎么走
约束       hardware_constraint                                    必须满足什么
特性       arch_feature                                           能不能做
变更       arch_change                                            迁移时变了什么
分歧       doc_conflict                                           文档说法不一致的地方
─────────────────────────────────────────────────────────────
来源       source_document                                        每条事实的出处
元数据     schema_meta, data_dictionary                          构建时生成
```

| 领域 | 表 | 回答的问题 |
| --- | --- | --- |
| 身份 `identity` | `npu_arch`、`product_series`、`product`、`sku`、`binning`、`sku_binning`、`sku_code_rule`、`sku_code_rule_segment` | 一个名字对应哪个架构、型号和规格分档；SoC 版本号怎样编号 |
| 拓扑 `topology` | `component_type`、`component`、`component_relation` | 架构里有哪些单元，谁在谁下面，谁和谁在同一个核上 |
| 词表 `vocabulary` | `unit_dimension`、`unit`、`metric`、`data_type`、`pipeline`、`condition` | 指标、单位、类型、条件各是什么意思 |
| 规格 `spec` | `component_spec`、`product_spec`、`binning_spec`、`sku_spec` 及四张 `*_condition` 表、`instruction_queue`、`instruction_throughput`、`arch_dtype`、`unit_dtype`、`unit_dtype_conversion`、`cube_mmad_spec`、`dtype_relative_perf` | 数值是多少，每拍指令吞吐是多少，支持什么类型与量化组合 |
| 通路 `path` | `data_path`、`data_path_condition` | 数据能在哪里之间直接搬运 |
| 约束 `constraint` | `constraint_category`、`hardware_constraint` 及三张关联表 | 使用时必须满足什么 |
| 特性 `feature` | `feature`、`arch_feature` | 架构是否支持某项能力 |
| 变更 `change` | `arch_change`、`arch_change_api` | 迁移到新架构时哪些行为变了 |
| 分歧 `caveat` | `doc_conflict` | 文档之间哪里说法不同，模型怎么取舍 |
| 来源 `provenance` | `source_document` | 事实出自哪里 |
| 元数据 `meta` | `schema_meta`、`data_dictionary` | 版本、指纹和字典 |

## 关键设计

### 架构是事实的作用域

每个架构版本对应一套 AI Core 微结构：指令集、存储层次、数据通路。所以架构号（如 `3510`）是全部事实的作用域。每张事实表都有 `npu_arch_id`，各种标识在一个架构内唯一，例如组件的 `node_key`、规格的 `spec_key`。

规格、通路这些表引用的组件、型号本身已经带有架构。`npu_arch_id` 是冗余存放的，换来两样好处：按架构过滤不必每次连接组件表；“事实与它引用的对象属于同一个架构”可以由触发器直接检查。

### 身份分四层，规格分档挂在系列上

昇腾的芯片有四种名字：架构号、dav 名、枚举名（`DAV_3510`）、统一调用名和 SoC 枚举名。一个架构下还有多个系列、多个型号、多个规格分档。模型把它们分成四层：

```
npu_arch            架构，微结构相同的事实都在这一层
 └ product_series   系列，共用 SocVersion，有统一的定位，如 Atlas A5 推理
    ├ binning       规格分档（Binning），按规格轴登记：核数档、内存档……
    └ product       型号，厂商公布整芯片参数的单位，如 Ascend950PR
       └ sku        规格型号，即 SoC 版本号，如 Ascend950PR_9589
```

这样分的直接原因是昇腾 950。Ascend950PR 和 Ascend950DT 都是 3510 架构，组件、存储层次、通路、队列这些架构级事实完全一样；不同的是整芯片规格。架构级事实登记一次，两个型号共享；整芯片规格分别登记在各自的型号和规格分档上。

### 规格分档与规格型号

芯片按完整规格设计，量产时结合冗余设计衍生出多个规格版本，这就是规格分档（Binning）。昇腾 950PR 的完整规格是 36 个 AI 子系统，对外有 28 核、32 核等版本，内存有 128 GB、112 GB、84 GB 几档。算子的切分策略、多核并行度和内存规划都跟这些数字有关，所以分档是模型里的一等对象，而不是规格型号上的一个标签。

- 分档按规格轴登记。`binning` 的每一行是某系列在某条轴上的一个档位：`ai_core`（核数）、`memory`（内存容量）、`clock`、`cpu`、`dvpp`。同一个 28 核档位的算力表登记一次，同档的规格型号共享。
- 规格型号在每条轴上各归属一个档位。`sku_binning` 记录归属；触发器保证它归属的档位与它同系列，并且同一条轴上只有一个。核数档和内存档是两条独立的轴，不是一一对应的：Ascend950PR_9579 和 Ascend950PR_957b 都是 28 核，内存分别是 128 GB 和 112 GB；Ascend950PR_9589 是 32 核配 128 GB。
- 取值有先后。一个规格型号的参数先取它自己的读数，没有再取所属档位的取值，最后取型号对各档位都成立的取值。`specs --sku` 的结果开头给出按这个顺序采用的取值，明细里列出全部相关的行。
- 型号适用哪些档位。档位登记在系列一级，`v_product_binning` 把它按型号展开：`basis` 为 `sku` 表示该型号的规格型号登记了归属；为 `series` 表示档位还没有任何规格型号登记归属，而它所在的系列只有这一个型号。一个系列有多个型号时不摊派。
- SoC 版本号按编号规则解析。`sku_code_rule` 保存各系列的命名模式，`sku_code_rule_segment` 保存每个位段取值对应的档位。没登记的版本号按规则解析出系列和档位，结果标明是推断。规则是从编译器目标表归纳出来的，厂商没有公开编号规范，采信程度是 `partial`。

规格分档和规格型号不是一回事，也不能互相替代：一个规格型号是各条轴上档位的组合，只在某一颗芯片上读到的数值（主频、实测带宽）记在规格型号上；档位的取值则在同一个档位的所有规格型号之间共享。

### 多 Die 封装的统计口径

一个封装里可以有多个 Die。`device_scope` 说明运行环境里的一个设备是整个封装（`package`）还是一个 Die（`die`），`ai_die_count` 是封装里 AI Die 的个数。昇腾 950 是两个 AI Die 合封、统一访存，核数按整个封装计；Atlas A3 系列（型号 `Ascend910_93`，SoC 版本号形如 `Ascend910_9391`）也是两个 Die 合封，但每个 Die 是独立的逻辑设备，核数和内存按每个 Die 计，相应的行带条件 `per_die`。引用这两类数字时要带上口径。

### 组件是一棵树

`component` 用 `parent_id` 组成树，`node_key` 是从根开始的路径，如 `AI_CORE/AIC/L1`、`AI_CORE/AIV/UB`。同一个名字在不同架构里指向不同的节点，所以查询时要带架构。

`component_type` 是组件类型的词表，说明这一类组件是做什么的。`component_relation` 记录组件之间的关系，目前用来区分两种核形态：2002 这类架构 Cube 与 Vector 同核部署、共享 Scalar（`shares_scalar`），2201 和 3510 则是 AIC 与 AIV 分核、通过 GM 或 SSBuffer 通信。

### 规格按主体拆分为四张规范化窄表

规格域不再把组件、型号、分档、SKU 四类异构主体塞进一张多态宽表，而是按对象拆分为四张结构干净的窄表，再通过只读视图 `v_spec` 统一查询：

- `component_spec`：架构级组件规格（含核内端口、双发槽位、subbank 等能力）；`hardware_constraint` 与 `doc_conflict` 通过外键直接关联本表。
- `product_spec`：对某芯片型号全部档位均成立的整芯片参数（如 `ai_die_count`、`device_scope`、`memory_module_count`）。
- `binning_spec`：某个规格分档固有的整芯片参数（核数、内存容量、标称带宽、L2、算力）。
- `sku_spec`：仅在特定 SKU 上读回的整芯片或组件实测/配置值（如主频、`GetCoreMemSize(UB)`）。
- 指标来自 `metric` 词表，带量纲和运行时接口；取值分为数值（规范单位）或文本两类，去掉了零使用的布尔冗余列。

### 核内指令吞吐统一入库（`instruction_throughput`）

3510（Ascend 950）的核内指令每周期理论吞吐（C API / RegBase / SIMT / Cube & Fixpipe，共 970 条官方文档行）与单核指令发射微基准（4 条实测行）直接纳入本库 `instruction_throughput` 表，并通过 `query.py throughput` 与 `v_instruction_throughput` 对外提供统一查询。表结构和 `checks.sql` 硬约束仅收录核内每周期口径（`elements/cycle`、`B/cycle`、`macs/cycle`、`issue/cycle`），明确排除随场景波动的 GM/HBM/DDR/L2 片外实测带宽。

### 精度与类型支持按语义拆分为五张窄表

精度在硬件层面体现为语言级内置类型、单元单操作数能力、随路量化转换、Cube 矩阵乘分形与相对算力五种完全不同的关系。模型用 `data_type` 词表配合五张窄表分别表达，消除多态列过载与大量空值，同时通过 `v_dtype_support` 联合视图保持 `query.py dtype` 兼容：

- `arch_dtype`：各架构语言层面可用的内置数据类型（76 行）。
- `unit_dtype`：各执行单元单操作数能力（`compute` / `load` / `store` / `channel_merge` / `channel_split`，34 行）。
- `unit_dtype_conversion`：Fixpipe 等单元随路量化/反量化组合（`src_data_type → dst_data_type`，33 行）。
- `cube_mmad_spec`：Cube 矩阵乘（`Mmad` / `MmadMx` / `HF32`）左右操作数与 `matrix_m/k/n`、`k0` 分形粒度（20 行）。
- `dtype_relative_perf`：不同类型/模式相对基准类型的算力比值或加速倍数（7 行）。

### 通路、约束、特性互相印证

这三张表从不同角度描述同一件事，彼此用编码连起来：

- `data_path` 一行是一条通路：源、途经、目的、流水线、方向、状态。新架构已经删除的通路保留下来，`status` 记为 `removed`，用来回答“原来能走的路现在还能不能走”。
- `hardware_constraint` 一行是一条约束，带性质（`hard`、`soft`、`capacity`）、严重程度（`blocking`、`warning`、`info`）和解决建议。一条约束可以适用到多个组件、影响多个接口，分别由 `constraint_component` 和 `constraint_api` 承载。
- `arch_feature` 是能力矩阵，每行是一个“架构 + 特性”，取值 `supported`、`unsupported` 或 `emulated`（硬件不支持，由软件仿真）。

例如“3510 上 LoadDataWithTranspose 能否用于 L1 到 L0A”，通路表记为 `removed`，约束表有一条不支持的约束，特性表记为 `unsupported`。三处记录都有各自的出处，一处文档没有更新时另外两处仍然能给出正确的答案。

### 迁移变更单列一张表

`arch_change` 记录从一个架构到另一个架构的变化：`area` 是变更的方面（如搬运单元），`seq` 是顺序，`change` 和 `impact` 是变化本身及其对开发的影响。每条变更通过 `related_feature`、`related_path`、`related_constraint` 指回特性、通路和约束里对应的记录，受影响的接口在 `arch_change_api` 里。

### 文档分歧显式登记

官方文档之间、官方文档与社区资料之间会有说法不一致的地方。模型不悄悄选一边，而是在 `doc_conflict` 里把两种说法、各自的来源和行号都记下来，`resolution` 写模型采用哪一边、为什么。目前登记了八处，例如 2201 的 Fixpipe Buffer 对齐要求（架构说明写 64 字节，硬件约束表写 128 字节）、3510 的 SSBuffer 容量（早期社区资料 256 KB 与 3 KB 矛盾，现已由官方核间通信文档 `devkit-ssbuffer-3510` 确认总容量 3 KB、非 MIX 模式各 1 KB、32 字节对齐并正式入库）。涉及这些话题的回答应当提醒存在分歧。

### 每条事实都能追溯

`source_document` 登记每份文档：发布方、来源等级、文档类型、所在仓库和路径、取数时固定的提交号、文件哈希。事实表通过 `source_id`、`source_line`、`source_quote` 指向它：哪份文档、第几行、原文是什么。

`evidence` 表达模型对一条事实的采信程度，分三级：`verified` 是官方文档或厂商规格明确记载并已对照原文核对；`partial` 是有来源，但属于社区整理、实测数据或口径不全；`unverified` 是来源之间矛盾或无法复核。来源等级和采信程度是两回事：官方文档里口径不全的数字，采信程度同样是 `partial`。

## 只读视图

视图把常用的连接写好，把编码换成可读名称，把条件汇总成一列。查询时优先用视图。

| 视图 | 用途 |
| --- | --- |
| `v_arch` | 架构总览：有哪些系列和型号，覆盖了多少事实 |
| `v_product_binning` | 每个型号适用哪些规格分档，依据是什么 |
| `v_product`、`v_sku` | 型号及其所属系列、架构、适用的分档；规格型号归属的分档和按取值顺序解析后的整芯片参数 |
| `v_binning` | 规格分档一览：所属系列、这条轴上的关键参数、归属的规格型号 |
| `v_sku_code_rule` | SoC 版本号的编号规则，每个位段取值一行 |
| `v_component` | 组件树，带类型名称 |
| `v_spec` | 规格统一视图（联合四张主体规格表），`display` 列把规范单位换算成好读的写法 |
| `v_queue_depth` | 各核的指令队列深度 |
| `v_instruction_throughput` | 核内指令理论每周期吞吐与单核微基准 |
| `v_arch_dtype`、`v_unit_dtype`、`v_unit_dtype_conversion`、`v_cube_mmad_spec`、`v_dtype_relative_perf` | 五张规范化数据类型支持专用视图 |
| `v_dtype_support` | 数据类型支持统一兼容视图（联合五张窄表） |
| `v_data_path` | 数据通路清单 |
| `v_constraint`、`v_component_constraint` | 约束清单；按组件列出约束 |
| `v_feature` | 特性支持情况 |
| `v_change` | 架构变更清单 |
| `v_conflict` | 文档分歧登记 |
| `v_coverage` | 每个架构在各领域登记了多少条事实 |
| `v_source` | 来源清单及每份来源支撑的事实数 |

## 数据怎样保持正确

数据分三道关：

1. 表结构自带约束。主键、外键、`CHECK` 和触发器。触发器检查事实与它引用的对象是否属于同一个架构、规格的单位是否与指标同量纲、规格型号与它归属的档位是否同系列且每条轴只有一个、编号规则的位段是否指向本系列的档位。外键全部延迟到事务提交时检查，加载时不必按依赖顺序写入。
2. 构建后运行 `checks.sql`。三十五项检查覆盖引用完整性、四张规格表的 `spec_key` 全局唯一、组件树的结构（唯一的根、没有环、`node_key` 与父子关系一致）、取值的唯一性、单位与量纲、规格分档的完整性、核内指令吞吐禁止混入 GM/HBM/DDR/L2 外存带宽护栏，以及“`verified` 的事实必须带原文摘录”。任何一条不通过，构建就失败，数据库不会生成。
3. 查询期只读。查询入口以只读方式打开数据库，`sql` 命令只接受一条以 `SELECT`、`WITH` 或 `VALUES` 开头的语句，写操作、`PRAGMA`、`ATTACH` 一律拒绝，并且有超时。

另外，`sources --verify-root` 可以拿本地原文逐条复核：先比对文件哈希，再到登记的行里找原文摘录。

## 边界与已知局限

- 覆盖不均匀。2201 和 3510 的事实最全。2002、3002 只有架构说明和约束表里的内容。1001 的来源只有社区整理的参数，采信程度全是 `partial`。`discover` 的覆盖表给出每个架构在各领域的事实数。
- 只收录静态的硬件事实。指令延迟、功耗、微架构时序细节、具体算子的性能数据不在模型的范围内。
- 规格分档的资料不齐。昇腾 950 的核数档来自白皮书和编译器目标表；950PR 与 950DT 的内存档归属（含 950DT 的 144 GB / 96 GB 及 CANN 9.2.2 全部 35 份配置中的细分档位）均已对照 CANN 9.2.2 `platform_config` 与 `Ascend950DT_9582` 实机回读补齐（配置文件与实机读数按约定标为 `partial`；仅编译器目标表独有、CANN 9.2.2 未配置 INI 的 6 个 950PR SKU 保留为空）。白皮书把 950PR 带宽和 L2 的两个取值并列给出，模型按排列顺序和 CANN 9.2.2 / 设备读数归到内存档，采信程度记为 `partial`。310B、310P、910 各型和 A6 的分档与编号没有可靠的公开来源，没有登记；编译器目标表里 310B 各型的核数都是占位值，不采信；早期别名 `Ascend910_95xx` 已由 CANN 9.2.2 `platform_ascendc.h`（第 67 行）确认为 `Deprecated` 且不再提供 `Ascend910_95*.ini`，不单独登记。来自 `platform_config` 或实机接口的规格型号参数采信程度按约定标为 `partial`。
- 仍有跨文档分歧需持续留意。2201 的 Fixpipe Buffer 对齐（64B vs 128B）与 2002 的独立 Vector Core 仍待官方文档进一步统一，见 `doc_conflict`（3510 的 SSBuffer 容量分歧已依据官方核间通信文档 `devkit-ssbuffer-3510` 核实关闭）。
