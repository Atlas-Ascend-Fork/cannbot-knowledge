# 模型概览

模型把昇腾 NPU 各架构的硬件事实整理成一个 SQLite 数据库。本文说明它覆盖了什么，以及查之前需要知道的几个概念。视图、表、字段、主键外键与关系的完整说明见 [数据库结构参考](database-reference.md)，也可以运行 `scripts/hardware_query.py dictionary --table 表名`。

## 覆盖的架构

| 架构号 | dav 名 | 枚举名 | AI Core 形态 | 系列 | 型号 |
| --- | --- | --- | --- | --- | --- |
| 1001 | dav-c100 | DAV_1001 | Cube 与 Vector 同核 | Atlas 训练系列 | Ascend910 |
| 2002 | dav-m200 | DAV_2002 | Cube 与 Vector 同核 | Atlas 推理系列 | Ascend310P1、310P3、310P5、310P7、Ascend610 |
| 2201 | dav-c220 | DAV_2201 | AIC 与 AIV 分核，配比 1:2 | Atlas A2、Atlas A3 | Ascend910B1、910B2、910B2C、910B3、910B4、Ascend910_93 |
| 3002 | dav-m300 | DAV_3002 | Cube 与 Vector 同核 | Atlas 200I/500 A2 | Ascend310B1、310B2、310B3、310B4 |
| 3510 | dav-c310 | DAV_3510 | AIC 与 AIV 分核，配比 1:2，AIV 为 Regbase 并支持 SIMT | Atlas A5 | Ascend950PR、Ascend950DT |

2201 和 3510 的事实最全。1001 的来源只有社区整理的参数，`evidence` 多为 `partial`。`discover` 的第二张表列出每个架构在各领域登记了多少条事实，数字为 0 表示来源没有记载。

## 规格分档与规格型号

芯片按完整规格设计，量产时结合冗余设计衍生出多个规格版本，这就是规格分档（Binning）。昇腾 950PR 的完整规格是 36 个 AI 子系统，对外有 28 核、32 核等版本。

| 概念 | 是什么 | 例子 |
| --- | --- | --- |
| 型号 `product` | 厂商公布整芯片参数的单位 | Ascend950PR、Ascend950DT、Ascend910B3 |
| 规格分档 `binning` | 某系列在某条规格轴上的一个档位。轴有核数 `ai_core`、内存容量 `memory`、`clock`、`cpu`、`dvpp` | `950pr-cube28`、`950pr-mem112`、`a2-cube24` |
| 规格型号 `sku` | SoC 版本号，在每条轴上各归属一个档位 | Ascend950PR_957b 属于 `950pr-cube28` 和 `950pr-mem112` |
| 编号规则 `sku_code_rule` | 各系列 SoC 版本号的命名模式，以及每一位的取值对应哪个档位 | 950PR 的版本号里 95 后第一位是核数档位：7 对应 28 核，8 对应 32 核 |

- 核数档和内存档是两条独立的轴。Ascend950PR_9579 和 Ascend950PR_957b 都是 28 核，内存分别是 128 GB 和 112 GB。
- 取值有先后：规格型号的参数先取它自己的读数，其次是它归属的档位，最后是型号。`specs --sku` 开头给出采用的取值。
- `v_product_binning` 按型号展开适用的档位。`basis` 为 `sku` 是它的规格型号登记了归属；为 `series` 是档位还没有任何规格型号登记归属，只是它所在的系列只有这一个型号，这种档位不能直接套到某个规格型号上。
- 没登记的版本号按编号规则解析。规则从编译器目标表归纳，厂商没有公开编号规范，结果是推断。

Ascend 950PR 和 Ascend 950DT 都是 3510 架构，组件、存储层次、数据通路、指令队列、数据类型支持这些架构级事实相同，不同的是规格分档和型号自身的配置：950PR 有 28、32 核两个核数档，内存档 128 GB、112 GB，内存模块 8 个；950DT 有 28、32、36 核三个核数档，内存档 144 GB、96 GB，带宽 4 TB/s，内存模块 4 个。`binning --arch 3510` 一次列出两者的档位，`compare --a Ascend950PR --b Ascend950DT` 把型号自身的取值和各档位的取值并排列出，档位上不同的指标标“随规格分档变化”。

## 领域

| 领域 | 回答什么 | 视图 |
| --- | --- | --- |
| 身份 `identity` | 型号属于哪个架构和系列，有哪些规格分档和规格型号，版本号怎样编号 | `v_arch`、`v_product_binning`、`v_product`、`v_sku`、`v_binning`、`v_sku_code_rule` |
| 拓扑 `topology` | 一个架构由哪些组件组成，谁在谁下面，谁和谁同核 | `v_component` |
| 词表 `vocabulary` | 指标、单位、数据类型、条件编码、流水线的含义 | 无，直接查基表 |
| 规格 `spec` | 按主体拆分的四张规格窄表（组件/型号/分档/SKU）、指令队列深度、核内指令吞吐及五张规范化类型窄表 | `v_spec`、`v_queue_depth`、`v_instruction_throughput`、`v_arch_dtype`、`v_unit_dtype`、`v_unit_dtype_conversion`、`v_cube_mmad_spec`、`v_dtype_relative_perf`、`v_dtype_support` |
| 通路 `path` | 数据能在哪两个存储单元之间直接搬运，走哪条流水 | `v_data_path` |
| 约束 `constraint` | 用某个单元或接口时必须满足什么，不满足会怎样 | `v_constraint`、`v_component_constraint` |
| 特性 `feature` | 架构是否支持某项能力，比如 SIMT、4:2 结构化稀疏 | `v_feature` |
| 变更 `change` | 从一个架构迁移到另一个架构，哪些行为变了、影响哪些接口 | `v_change` |
| 分歧 `caveat` | 文档之间说法不一致的地方，以及模型采用哪一边 | `v_conflict` |
| 来源 `provenance` | 每条事实出自哪份文档的哪一行 | `v_source` |

## 查之前要知道的概念

### 组件用层级路径表示

组件的 `node_key` 是从芯片根开始的路径，例如 `AI_CORE/AIV/UB`、`AI_CORE/AIC/L1`、`L2`。`--component` 可以写完整路径，也可以只写末段（如 `UB`），只要在该架构内唯一。加 `--subtree` 连同下级组件一起查。`identity --arch A --tree` 列出一个架构的全部组件。

### 规格按主体拆分为四张规范化窄表

规格域分为 `component_spec`、`product_spec`、`binning_spec`、`sku_spec` 四张窄表，通过统一视图 `v_spec` 查询，每一行回答：某个对象在某项指标上等于多少。

- 对象有四种：组件（3510 的 UB 容量）、芯片型号（950PR 的 AI Die 个数）、规格分档（28 核档的算力、112 GB 档的容量）、规格型号（只对某个版本成立的读数，如它的主频）。
- 指标用编码表示，如 `capacity`、`alignment`、`cube_compute_rate`。全部编码及含义见 `discover` 的指标表。
- 同一个对象在同一指标上可能有多个取值，差别在条件。例如 3510 的 UB 容量，`per_aiv` 口径是 256 KiB，`per_ai_core` 口径是 512 KiB。回答时必须带上 `conditions`。

常用的条件类型：

| 类型 | 例子 | 含义 |
| --- | --- | --- |
| 统计口径 `scope` | `per_aiv`、`per_aic`、`per_ai_core`、`per_die` | 数值按哪个单位计；`per_die` 是按封装里的单个 Die 计 |
| 数据格式 `data_format` | `fmt_fp16_bf16`、`fmt_int8` | 算力等指标对应的计算格式 |
| 场景 `scenario` | `reserve_vf_stack`、`fixpipe_quant` | 在什么使用场景下 |
| 编译选项 `compile_option` | `disable_asc_reserved_ubuf` | 开启某个编译选项之后 |
| 同步模式 `sync_mode` | `mode_0`、`mode_4` | 核间同步的模式 |

### 数值的口径

数值列统一换算成规范单位（字节、赫兹、字节/秒、次/秒、个）。`v_spec` 的 `display` 列把它还原成原文的写法，如 `256 KiB`、`432 Tops`。另有三列说明数值的可信程度：

| 列 | 取值 |
| --- | --- |
| `value_kind` | `declared` 文档直接给出 / `measured` 实测 / `derived` 由其他规格算出 |
| `bound` | `exact` 确定值 / `max` 上限 / `min` 下限 / `typical` 典型值 |
| `evidence` | `verified` 已对照官方原文核对 / `partial` 有来源但属于社区整理、实测或口径不全 / `unverified` 来源矛盾或无法复核 |

### 多 Die 封装的口径

一个封装里可以有多个 Die。型号上的 `device_scope` 说明运行环境里的一个设备是整个封装（`package`）还是一个 Die（`die`），`ai_die_count` 是封装里 AI Die 的个数。昇腾 950 是两个 AI Die 合封、统一访存，核数按整个封装计；A3 系列（型号 `Ascend910_93`）也是两个 Die 合封，但每个 Die 是独立的逻辑设备，核数和内存按每个 Die 计，相应的行带条件 `per_die`。

### 查不到不等于不支持

某个架构没有某个组件时，模型不写 0 值规格，而是不建这个组件。被删除的通路记为 `status = removed`，不支持的能力在特性表里记为 `unsupported`。查询没有返回行，只说明来源没有记载。

### 约束的结构

`hardware_constraint` 的一行是一条约束：`statement` 是约束本身，`recommendation` 是解决办法，`nature` 区分硬件限制（`hard`）、建议（`soft`）和容量上限（`capacity`），`severity` 区分 `blocking`、`warning`、`info`。一条约束可以适用到多个组件、影响多个接口、带多个条件，这些在 `v_constraint` 里已经汇总成一列。

### 数据类型支持与核内指令吞吐

数据类型支持按语义拆分为五张窄表：`arch_dtype`（语言级）、`unit_dtype`（单元单操作数能力）、`unit_dtype_conversion`（随路量化/反量化输入输出对）、`cube_mmad_spec`（Cube Mmad/MmadMx 矩阵并行度与 `k0`）、`dtype_relative_perf`（相对算力比例），同时保留联合视图 `v_dtype_support` 供 `dtype` 子命令统一检索。3510 核内每周期指令吞吐与单核发射微基准统一存放在 `instruction_throughput`（视图 `v_instruction_throughput`，子命令 `throughput`），禁止混入受负载波动的 GM/HBM/DDR/L2 片外实测带宽。
