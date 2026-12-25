# Agent 使用指南

这份指南面向直接使用硬件模型的 Agent，讲怎样把问题变成一次查询、怎样读结果，以及怎样给出可以核对的回答。

文中的 `query.py` 指模型目录下的查询入口。它共有 20 个子命令：18 个查询子命令（`discover`、`identity`、`binning`、`specs`、`compare`、`constraints`、`paths`、`dtype`、`queue`、`throughput`、`features`、`changes`、`conflicts`、`search`、`evidence`、`sources`、`dictionary`、`sql`）和 `check`、`build` 两个维护子命令；维护子命令只在模型目录运行，用于跑 `checks.sql` 和重建数据库，不属于 Agent 的查询流程。默认按数据指纹将 SQLite 缓存到 `$ASC_HARNESS_CACHE_DIR/hardware/`（首次查询缺失时按需自动构建），也可通过 `--db` 或环境变量 `ASC_HARDWARE_DB` 指定路径。表、视图、字段和 JOIN 关系可以查 [数据库结构参考](table-dictionary.md) 或运行 `query.py dictionary --table 表名`。

## 工作过程

1. 弄清用户问的是哪个架构、哪个型号；涉及核数、内存这类整芯片参数时，还要弄清是哪个规格型号、哪个规格分档。
2. 优先用现成的子命令查。命令覆盖不了时再写 SQL。
3. 读结果时注意口径、采信程度和取值性质。
4. 回答里带上出处。遇到文档分歧要说明。

不确定怎么查时，先运行 `query.py discover` 看有哪些架构、指标、条件和组件，再运行 `query.py dictionary` 看表和字段的含义。

## 第一步：把用户的说法对应到架构

| 用户的说法 | `--arch` 的值 |
| --- | --- |
| 3510、dav-c310、DAV_3510、`-npu-arch=dav-3510` | `3510` |
| 昇腾 950、A5 | `A5`。有 950PR 和 950DT 两个型号，整芯片规格的问题要区分 |
| 昇腾 950PR、Ascend950PR | `Ascend950PR` |
| 昇腾 910B、A2 | `A2`，对应架构 2201 |
| 昇腾 910_93、A3 | `A3`，对应架构 2201，与 A2 同架构但核数、内存按每个 Die 计 |
| Ascend910B2、Ascend950PR_9589 这样的 SoC 版本号 | 整芯片参数用 `specs --sku`；写进 `--arch` 会落到它所属的架构 |
| 昇腾 310P、2002 | `2002` |
| 昇腾 310B、3002 | `3002` |

型号、系列、架构之间的对应关系以 `query.py identity` 的结果为准，不要靠记忆。名称有歧义时会报错并列出候选值。

`--arch` 的作用范围始终是一个架构。写型号名、规格分档或规格型号也可以，这时按它所属的架构过滤，命令会在 `warnings` 里提醒改用对应的选项。所以查“昇腾 950PR 的整芯片规格”要用 `specs --product Ascend950PR`，写成 `--arch Ascend950PR` 会把 950DT 的也带出来。

整芯片参数分三层：型号自身的取值（AI Die 数、内存模块数、AI CPU 配置），规格分档的取值（核数、算力、内存容量），只对某个规格型号成立的读数（主频、实测带宽）。同一个型号下不同规格型号的核数和内存可以不一样，回答这类问题要落到规格型号：`npu-smi info -t soc_version` 报出的名字就是 SoC 版本号。拿不到设备时，把该型号的各个档位都列出来，说明取值随档位而变。

## 第二步：选命令

`A` 是架构，`K` 是组件（可以写完整路径 `AI_CORE/AIV/UB`，也可以只写在该架构内唯一的末段 `UB`）。

| 问题 | 命令 |
| --- | --- |
| 有哪些架构，各自覆盖了什么 | `discover [--arch A]` |
| 某个型号属于哪个架构，有哪些组件 | `identity --arch A [--tree]` |
| SoC 版本号怎样编号，某一位代表哪个档位 | `identity --arch A`，看“编号规则”表 |
| 某个存储单元的规格 | `specs --arch A --component K [--metric M]` |
| 某个型号或规格型号的整芯片参数 | `specs --product 型号`、`specs --sku 规格型号`（开头给出采用的取值） |
| 某个型号或架构有哪些规格分档，各档的关键参数 | `binning --product 型号`、`binning --arch A [--axis ai_core|memory]` |
| 某个规格分档的全部取值 | `specs --binning 档位编码` |
| 只看某个口径，比如按单个 AIV 计 | `specs … --conditions per_aiv` |
| 两个架构、型号或规格型号的差别 | `compare --a X --b Y [--metrics M,N] [--diff-only]`。比较型号时，单元格列出型号自身的取值（标“型号级”）和各规格分档的取值（括号里是档位） |
| 用某个单元要注意什么 | `constraints --arch A --component K` |
| 某个接口有什么限制 | `constraints --arch A --api 接口名` |
| 两个单元之间能不能直接搬运 | `paths --arch A --from K --to K` |
| 某个单元支持的数据类型 | `dtype --arch A --unit K [--role R] [--data-type T]` |
| 指令队列深度 | `queue --arch A` |
| 核内指令理论每周期吞吐与单核微基准 | `throughput --arch A [--exec-model simd\|simt\|cube] [--op exp] [--dtype fp32]` |
| 是否支持某项特性 | `features --arch A [--feature C]` |
| 迁移到新架构的变化 | `changes --from A --to B [--area 领域] [--api 接口]` |
| 文档里的分歧 | `conflicts [--arch A]` |
| 一条事实的出处 | `evidence KEY` |
| 不确定查哪张表 | `search 关键词 [关键词 …]` |

[典型问题与查法](question-bank.md) 列了四十四个典型问题的命令、SQL 和答案，遇到相似的问题先查它。

## 第三步：读懂结果

| 列 | 怎么读 |
| --- | --- |
| `conditions` | 取值成立的前提，多枚条件用 `+` 连接。为空表示无条件或在默认配置下成立 |
| `display` | 按原文写法换算好的数值，如 `256 KiB`、`432 Tops`。回答时用它 |
| `value_numeric`、`unit_code` | 规范单位下的数值。容量是字节，频率是赫兹，算力是次每秒 |
| `value_kind` | `declared` 文档直接给出，`measured` 实测，`derived` 由其他规格算出 |
| `bound` | `exact` 确定值，`max` 上限，`min` 下限，`typical` 典型值 |
| `evidence` | `verified` 已对照官方原文核对，`partial` 有来源但属于社区整理、实测或口径不全，`unverified` 来源矛盾或无法复核 |
| `source` | 出处，写成 `来源编码:行号`。用这条事实的标识运行 `evidence` 可以看到原文摘录 |
| `status` | 通路的状态。`supported` 可用，`removed` 新架构已删除，`added` 新增，`conditional` 有条件支持 |
| `severity` | 约束的严重程度。`blocking` 违反后会出错、挂死或编译失败，`warning` 可能出错或降速，`info` 了解即可 |

## 第四步：需要时自己写 SQL

`query.py sql "SELECT …"` 执行一条只读查询，较长的语句放在 `.sql` 文件里用 `--file`。

### 通用规则

- 先查视图。视图把编码换成了名称，把多对多的条件、组件、接口汇总成一列。
- 筛选和展示用稳定的标识（`arch_code`、`subject`、`spec_key`），表与表之间连接用 `*_id`。
- 一定要带架构。同一个 `node_key`、`spec_key` 的前缀在每个架构里各有一份，组件的 `node_key` 只有加上架构才唯一。
- `display` 只在视图里有，基表存的是规范单位的数值。
- 出处在视图里是 `source_key` 和 `source_line` 两列，`source` 是命令输出时拼出来的，视图里没有这一列。

### 例一：某个组件的全部规格

```sql
SELECT metric_code, display, conditions, value_kind, bound, evidence
FROM v_spec
WHERE arch_code = '3510' AND subject = 'AI_CORE/AIV/UB'
ORDER BY metric_code, conditions;
```

`subject` 是规格描述的对象。`subject_kind` 说明它是组件、型号、规格分档还是规格型号，`sku_code` 非空表示这是在某个规格型号上登记或实测的数值。

### 例二：连同下级组件一起查

```sql
SELECT subject, metric_code, display, conditions
FROM v_spec
WHERE arch_code = '3510'
  AND (subject = 'AI_CORE/AIV' OR subject LIKE 'AI_CORE/AIV/%')
ORDER BY subject, metric_code;
```

用命令更简单：`specs --arch 3510 --component AI_CORE/AIV --subtree`。

### 例三：两个架构并排比较

```sql
SELECT subject, conditions,
       MAX(CASE WHEN arch_code = '2201' THEN display END) AS a2201,
       MAX(CASE WHEN arch_code = '3510' THEN display END) AS a3510
FROM v_spec
WHERE metric_code = 'capacity' AND subject IN ('AI_CORE/AIC/L0C', 'AI_CORE/AIV/UB')
  AND arch_code IN ('2201', '3510')
GROUP BY subject, conditions
ORDER BY subject, conditions;
```

某一侧为空，表示那个架构在这个口径下没有记载，不是数值为零。`compare --a 2201 --b 3510 --metrics capacity` 做的是同一件事。

### 例四：按接口找约束

```sql
SELECT v.arch_code, v.code, v.title, v.severity, v.conditions
FROM v_constraint v
JOIN constraint_api ca ON ca.constraint_id = v.constraint_id
WHERE ca.api_symbol = 'LoadDataWithTranspose' AND v.arch_code = '3510';
```

一条约束可以影响多个接口，接口清单在关联表 `constraint_api` 里。`v_constraint` 的 `apis` 列是汇总后的写法，适合看，不适合用来精确筛选。

### 例五：哪些架构支持某项特性

```sql
SELECT arch_code, support, evidence
FROM v_feature
WHERE feature_code = 'cube_int4'
ORDER BY arch_code;
```

`support` 有三档：`supported`、`unsupported`、`emulated`（硬件不支持，由软件仿真）。某个架构没有这一行，表示来源没有明确说明。

### 例六：随路量化的输出类型

```sql
SELECT data_type, paired_data_type
FROM v_dtype_support
WHERE arch_code = '3510' AND unit_key = 'AI_CORE/AIC/FIXPIPE'
  AND role = 'quantize' AND support = 'supported'
ORDER BY data_type, paired_data_type;
```

量化行里 `data_type` 是输入，`paired_data_type` 是输出。算力差别看 `role = 'relative_perf'` 的行。

### 例七：迁移后被删除的通路

```sql
SELECT src, dst, pipeline, status
FROM v_data_path
WHERE arch_code = '3510' AND status = 'removed'
ORDER BY path_key;
```

被删除的通路保留在表里，状态是 `removed`，没有带宽。

### 例八：把条件拆开看

```sql
SELECT s.spec_key, v.display, group_concat(c.code, ' + ') AS conditions
FROM component_spec s
JOIN v_spec v ON v.spec_key = s.spec_key
JOIN component_spec_condition sc ON sc.spec_id = s.spec_id
JOIN "condition" c ON c.condition_id = sc.condition_id
WHERE v.arch_code = '3510' AND v.metric_code = 'usable_capacity'
GROUP BY s.spec_id
ORDER BY s.spec_id;
```

`condition` 是 SQL 的保留字，要加双引号。只想按条件筛选时不必自己连接，用 `specs --with 条件`（带有这一条件）或 `specs --conditions A+B`（恰好是这一组条件）。

### 例九：一个规格型号的参数取自哪一层

```sql
SELECT subject_kind, binning_code, metric_code, display, value_kind, evidence
FROM v_spec
WHERE metric_code IN ('clock_frequency', 'cube_core_count', 'hbm_capacity')
  AND (sku_code = 'Ascend950PR_957b'
       OR binning_code IN ('950pr-cube28', '950pr-mem112'))
ORDER BY metric_code, subject_kind;
```

结果是四行：主频登记在规格型号自己身上，核数来自它归属的核数档，内存容量来自它归属的内存档。`specs --sku Ascend950PR_957b` 做的是同一件事，并且先给出采用的取值：规格型号自己的读数优先，其次是它归属的档位，最后是型号。上面这条语句里的档位编码来自 `sku_binning`；没登记归属的轴上不要替它选档位。

### 例十：一个型号适用哪些规格分档

```sql
SELECT binning_code, axis, basis
FROM v_product_binning
WHERE product_code = 'Ascend950PR'
ORDER BY axis, binning_code;
```

`basis` 是 `sku`，表示该型号的规格型号登记了这个归属；是 `series`，表示档位还没有任何规格型号登记归属，只是它所在的系列只有这一个型号。后一种档位不能直接套到某个规格型号上。

## 第五步：给出处

对关键结论运行 `query.py evidence KEY`，它返回三张表：事实本身、来源文档、关联记录（比如约束关联的特性、通路、规格）。`KEY` 的写法：

| 事实 | `KEY` |
| --- | --- |
| 规格 | `spec_key`，如 `3510-ub-capacity`、`950pr-mem128-hbm-capacity` |
| 规格分档本身 | `binning:档位编码`，如 `binning:950pr-mem128` |
| 约束、通路、文档分歧 | 对应的 `code` 或 `path_key` |
| 数据类型支持 | `类型@单元:角色`，如 `int8_t@AI_CORE/AIC/CUBE:compute` |

回答里引用成“来源编码:行号”加一句原文摘录。用户想自己核对时，用 `query.py sources --verify-root 名称=路径` 可以拿本地原文逐条比对。

## 容易出错的地方

1. 只报一个数。同一个对象常有多个口径的取值。3510 的 UB 是 256 KiB 还是 512 KiB，取决于按单个 AIV 计还是按 AI Core 计。
2. 把查不到当成零。没有返回行表示来源没有记载。不支持会明确写成 `removed` 或 `unsupported`。
3. 把配置文件里的容量当成可用容量。platform_config 里的 `ub_size` 是总容量，可用容量要减去框架预留的部分，用 `usable_capacity` 指标查。
4. 950PR 与 950DT 混用。架构级的事实相同，整芯片规格不同。`--arch Ascend950PR` 的范围是整个 3510 架构，只看一个型号要用 `--product`。
5. 把一个型号的核数、内存当成一个数。昇腾 950PR 有 28 核和 32 核的版本，内存有 128 GB、112 GB、84 GB 几档，核数档和内存档也不是一一对应的。能确定规格型号就用 `specs --sku`；不能确定就列出各档位。拿不准的 SoC 版本号会按编号规则解析，这是推断，回答里要说明并提示用 `npu-smi info -t soc_version` 核实。
6. 漏掉多 Die 的口径。A3 系列的核数和内存按每个 Die 计（条件 `per_die`），一个封装里有两个 Die；昇腾 950 按整个封装计。引用时带上口径。
7. 直接报规范单位的数值。`262144` 对人没有意义，用 `display` 列的 `256 KiB`。
8. 把社区数据当成官方数据。`evidence` 为 `partial` 的数值来自社区整理、实测或推断，引用时要说明。
9. 连接时漏掉架构。不同架构里同名的组件、同前缀的规格是不同的行，只按 `node_key` 连接会得到笛卡尔积。
10. 忽略文档分歧。回答涉及 Fixpipe 对齐、SSBuffer 容量这类话题之前，先运行 `conflicts`。

## 回答的样子

> 3510 上每个 AIV 的 UB 容量是 256 KiB（按单个 AIV 计，出自 asc-devkit 的架构说明第 86 行，原文“256KB”）。白皮书写的 512KB 是按整个 AI Core 计的，一个 AI Core 含两个 AIV，两种说法不矛盾。默认情况下每个 AIV 可用 248 KiB，其余是框架预留的空间。

再举一个规格分档的例子：

> Ascend950PR_957b 有 28 个 Cube Core、56 个 Vector Core，片上内存 112 GB，标称带宽 1.4 TB/s。核数出自昇腾 950 NPU 架构白皮书表 3-1（第 13 页，Cube Core 数量“32/28”），容量出自同一张表第 14 页（“128/112”）。带宽的两个取值白皮书没有写明对应哪个内存档，这里按表内排列顺序归到 112 GB 档，属于推断，请以设备读数为准。同为 28 核的 Ascend950PR_9579 配的是 128 GB、1.6 TB/s，核数不能推出内存档位。

这样一个回答包含数值、口径、出处和容易混淆的地方，对方可以直接拿去用。

## 与其他查询能力的分工

在本仓的能力模块中，Kernel API 的声明、参数和调用示例由 `asc-harness-query-find-kernel-apis` 负责，优化范式和精度标准由 `asc-harness-query-find-wikis` 负责。本模型只回答硬件本身的事实，不涉及具体接口的用法。两者可以互相印证，例如用本模型确认某条通路存在，再用 Kernel API 的 Skill 找到搬运它的接口。
