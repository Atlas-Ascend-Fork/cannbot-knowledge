# 命令与 SQL 速查

命令和 SQL 的示例与速查表。接到同类问题时先按这里的命令查，不要凭记忆回答。示例里的命令在 Skill 目录下运行；从工作区根调用时把 `scripts/hardware_query.py` 换成 Skill 脚本的实际路径。
速查表覆盖不到时，看 [数据库结构参考](database-reference.md) 自己组合只读 SQL。

## 按问题选命令

| 要回答的问题 | 命令参数 |
| --- | --- |
| 有哪些架构、各自覆盖什么 | `discover [--arch A]` |
| 型号属于哪个架构、系列和型号有哪些 | `identity [--arch A] [--tree]` |
| 型号或架构的规格分档 | `binning --arch A [--product P] [--axis axis]` |
| 某个组件的规格或数值（含核内端口与 subbank） | `specs --arch A --component K [--metric M]` |
| 某个型号或规格型号的整芯片参数 | `specs --product P \| specs --sku S` |
| 两个架构、型号或规格型号的差别 | `compare --a X --b Y [--metrics M,N] [--diff-only]` |
| 核内指令理论吞吐与单核发射微基准 | `throughput --arch A [--op OP] [--dtype T] [--model M] [--kind K]` |
| 组件或接口的硬件约束 | `constraints --arch A [--component K] [--api API] [--severity S]` |
| 存储单元之间的数据通路 | `paths --arch A [--from K --to K] [--status S]` |
| 执行单元支持的数据类型、Cube 规格与相对算力 | `dtype --arch A [--unit K] [--role R] [--data-type T]` |
| 指令队列深度 | `queue --arch A [--core K]` |
| 架构特性支持 | `features --arch A [--feature C]` |
| 跨架构迁移变更 | `changes --from A --to B [--area X] [--api API]` |
| 文档分歧登记 | `conflicts [--arch A]` |
| 一条事实的出处与原文摘录 | `evidence KEY [--arch A]` |
| 跨领域全文检索 | `search 关键词 [关键词 ...] [--arch A] [--kind K]` |
| 表、视图与字段含义 | `dictionary [--table T] [--search T]` |
| 只读 SQL | `sql "SELECT ..."` |

## 示例

### 身份与整芯片规格

**昇腾 950PR 和 950DT 分别属于哪个架构、哪个产品系列？**

```bash
python3 scripts/hardware_query.py identity --arch A5
```

```sql
SELECT p.code AS product, ps.code AS series, a.code AS arch, a.enum_name, a.dav_code, a.core_mode FROM product p JOIN product_series ps ON ps.series_id = p.series_id JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id WHERE p.code IN ('Ascend950PR', 'Ascend950DT') ORDER BY p.code
```

两个型号同一架构、同一 SocVersion（ASCEND950），只靠产品系列区分：950PR 面向推荐、Prefill 与多模态推理，950DT 覆盖预训练、后训练与推理全流程。

**昇腾 950PR 有哪些规格分档？核数档和内存档分别是多少？**

```bash
python3 scripts/hardware_query.py binning --product Ascend950PR
```

```sql
SELECT pb.binning_code, b.axis, b.cube_core_count, b.vector_core_count, b.hbm_capacity_bytes, b.hbm_bandwidth_bytes_per_s, b.l2_cache_bytes FROM v_product_binning pb JOIN v_binning b ON b.binning_code = pb.binning_code WHERE pb.product_code = 'Ascend950PR' ORDER BY b.axis, b.binning_code
```

950PR 的核数档（28/32/36/4 核）与内存档（128/112/96/84/24 GB）相互独立；其中 128/112 GB 来自白皮书表 3-1，84/96/24 GB 由 CANN 9.2.2 platform_config 确认。

**Ascend950PR_9579 是多少核、内存多大？**

```bash
python3 scripts/hardware_query.py specs --sku Ascend950PR_9579 --metric cube_core_count,hbm_capacity
```

```sql
SELECT k.sku_code AS sku, k.binnings, CAST(k.cube_core_count AS INTEGER) AS cube_cores, k.hbm_capacity_bytes / 1073741824 AS hbm_gib FROM v_sku k WHERE k.sku_code = 'Ascend950PR_9579'
```

规格型号在每条规格轴上归属一个档位，核数和内存容量分别从所属档位取。28 核的 SKU 也可以配 128 GB，核数档和内存档不是一一对应的。

### 规格、口径与对比

**3510 架构上每个 AIV 的 UB 容量是多少？**

```bash
python3 scripts/hardware_query.py specs --arch 3510 --component UB --metric capacity
```

```sql
SELECT conditions, display, evidence FROM v_spec WHERE arch_code = '3510' AND subject = 'AI_CORE/AIV/UB' AND metric_code = 'capacity' ORDER BY conditions
```

同一个 UB 有两个口径：架构说明按单个 AIV 记 256KB，白皮书按 AI Core 记 512KB（一个 AI Core 含 2 个 AIV）。回答时要带口径。

**在 3510 上用 SIMD 与 SIMT 混合编程，能用多少 UB？**

```bash
python3 scripts/hardware_query.py specs --arch 3510 --component UB --metric usable_capacity --evidence verified
```

```sql
SELECT conditions, display, value_kind, bound FROM v_spec WHERE arch_code = '3510' AND subject = 'AI_CORE/AIV/UB' AND metric_code = 'usable_capacity' AND evidence = 'verified' ORDER BY conditions
```

默认可用 248KB（256KB 减去框架预留的 2KB 与 VF 栈的 6KB）。两个编译选项都关掉预留后：仅 SIMD 可到 256KB；SIMD 与 SIMT 混合要从 UB 里划出 Data Cache，只剩 224KB。

**2201 与 3510 的片上存储容量有什么不同？**

```bash
python3 scripts/hardware_query.py compare --a 2201 --b 3510 --metrics capacity
```

```sql
SELECT subject, MAX(CASE WHEN arch_code = '2201' THEN display END) AS "2201", MAX(CASE WHEN arch_code = '3510' THEN display END) AS "3510" FROM v_spec WHERE metric_code = 'capacity' AND subject_kind = 'component' AND conditions IN ('per_aic', 'per_aiv') AND arch_code IN ('2201', '3510') AND subject IN ('AI_CORE/AIC/L1', 'AI_CORE/AIC/L0A', 'AI_CORE/AIC/L0B', 'AI_CORE/AIC/L0C', 'AI_CORE/AIV/UB') GROUP BY subject ORDER BY subject
```

3510 的 L0C 从 128KB 翻倍到 256KB，UB 从 192KB 增到 256KB；L1、L0A、L0B 没变。3510 还新增了 L0A_MX、L0B_MX、SIMT 寄存器文件等存储单元。

### 核内指令吞吐与端口参数

**3510 上 FP32 的 Exp 指令在 RegBase 与 SIMT 下的核内每周期吞吐和单核微基准实测值各是多少？**

```bash
python3 scripts/hardware_query.py throughput --arch 3510 --op exp --dtype fp32
```

```sql
SELECT api_layer, api_name, throughput_display, issue_slots, issue_cycles, value_kind, evidence FROM v_instruction_throughput WHERE arch_code = '3510' AND op_name IN ('exp', 'expf') AND src_dtype = 'fp32' ORDER BY api_layer, value_kind
```

instruction_throughput 统一收录 3510 核内每周期理论吞吐与单核稳态微基准（严格不含 GM/HBM 外存带宽）；RegBase Exp 理论为 4 拍双发（每拍 16 个 fp32 元素），单 AIV 实测 0.4996 issue/cycle 与之吻合。

**3510 上 Cube Mmad / MmadMx 在 FP8、FP4 MX 与 HF32 模式下每拍的矩阵并行度与 k0 分别是多少？**

```bash
python3 scripts/hardware_query.py dtype --arch 3510 --unit CUBE --role compute
```

```sql
SELECT left_data_type, right_data_type, compute_mode, matrix_m, matrix_k, matrix_n, k0 FROM v_cube_mmad_spec WHERE arch_code = '3510' AND left_data_type IN ('fp8_e4m3fn_t', 'fp4x2_e2m1_t', 'hf32') AND left_data_type = COALESCE(CASE WHEN left_data_type = 'hf32' THEN 'hf32' ELSE right_data_type END, right_data_type) ORDER BY compute_mode, left_data_type
```

Cube 矩阵乘规格已独立建模为 cube_mmad_spec（只读视图 v_cube_mmad_spec），显式区分 standard / hf32 / mx 三种计算模式；同时保留兼容视图 v_dtype_support 供 dtype 子命令跨角色查询。

### 约束与数据通路

**3510 上使用 L0C Buffer 有哪些对齐要求？**

```bash
python3 scripts/hardware_query.py constraints --arch 3510 --component L0C --category memory-alignment
```

```sql
SELECT c.constraint_code, c.conditions, c.severity, c.title FROM v_component_constraint c WHERE c.arch_code = '3510' AND c.component_key = 'AI_CORE/AIC/L0C' AND c.constraint_code LIKE '%align%' ORDER BY c.constraint_code
```

同一条原文（64/1024Byte 对齐）按场景拆成两条：Mmad 写入按 1024B，搬出按 64B。

**使用 CrossCoreSetFlag 有哪些会导致错误的硬约束？**

```bash
python3 scripts/hardware_query.py constraints --arch 3510 --api CrossCoreSetFlag --severity blocking
```

```sql
SELECT v.arch_code, v.code, v.conditions, v.title FROM v_constraint v WHERE v.severity = 'blocking' AND v.apis LIKE '%CrossCoreSetFlag(%' ORDER BY v.arch_code, v.code
```

severity 为 blocking 的约束违反后会导致结果错误、挂死或编译失败。2002、3002 不支持核间同步，直接登记为一条 blocking 约束。

**从 2201 迁移到 3510 后，哪些数据通路被删除了？**

```bash
python3 scripts/hardware_query.py paths --arch 3510 --status removed
```

```sql
SELECT path_key, src, dst FROM v_data_path WHERE arch_code = '3510' AND status = 'removed' ORDER BY path_key
```

已删除的通路仍然登记，status 记为 removed。GM 到 L0A/L0B 要拆成 GM 到 L1、L1 到 L0 两步。

### 数据类型、特性与同步

**3510 的 Cube 计算单元支持哪些数据类型？**

```bash
python3 scripts/hardware_query.py dtype --arch 3510 --unit CUBE --role compute
```

```sql
SELECT DISTINCT data_type FROM v_dtype_support WHERE arch_code = '3510' AND role = 'compute' AND unit_key = 'AI_CORE/AIC/CUBE' AND support = 'supported' ORDER BY data_type
```

int4b_t 在 3510 上不支持（2201 支持）。FP4、FP8 的两种子类型可以混算，各自成行。

**Cube 用 FP32、HF32、FP8、MXFP4 计算时，算力相对 FP16 各是多少？**

```bash
python3 scripts/hardware_query.py dtype --role relative_perf
```

```sql
SELECT arch_code, data_type, relative_kind, relative_value, baseline_data_type FROM v_dtype_support WHERE role = 'relative_perf' ORDER BY arch_code, data_type, relative_kind
```

relative_kind 说明 relative_value 的含义：fraction 是相对基准类型的占比，speedup 是加速倍数。3510 上 FP32 只有 FP16 的 1/16，开 HF32 提升到 8 倍，也就是 FP16 的 1/2。

**3510 是否支持 SIMT 编程、4:2 结构化稀疏和 int4 的 Cube 计算？**

```bash
python3 scripts/hardware_query.py features --arch 3510
```

```sql
SELECT feature_code, support FROM v_feature WHERE arch_code = '3510' AND feature_code IN ('simt_programming', 'regbase', 'cube_structured_sparsity_4_2', 'cube_int4', 'aipp', 'cube_hf32', 'cube_mx', 'event_id_alloc', 'subnormal') ORDER BY feature_code
```

support 有三档：supported、unsupported、emulated（硬件不支持，由软件仿真实现）。

### 分歧、出处与自由 SQL

**2201 的 Fixpipe Buffer 到底按 64B 还是 128B 对齐？**

```bash
python3 scripts/hardware_query.py conflicts --arch 2201
```

```sql
SELECT code, topic, statement_a, line_a, statement_b, line_b FROM v_conflict WHERE code = '2201-fixpipe-buffer-alignment'
```

架构说明写 64B，硬件约束表写 128B。模型两者都保留：约束表那条挂在 fixpipe_quant 条件下，做量化时按 128B 更稳妥。

**“3510 每个 AIV 的 UB 是 256KB”这条结论的出处是什么？**

```bash
python3 scripts/hardware_query.py evidence 3510-ub-capacity
```

```sql
SELECT s.spec_key, s.display, s.value_numeric, sd.title, s.source_key, s.source_line, s.source_quote FROM v_spec s JOIN source_document sd ON sd.source_key = s.source_key WHERE s.spec_key = '3510-ub-capacity'
```

引用格式是“来源编码:行号”，再加原文摘录。values 统一换算成字节、字节每秒等规范单位，原文写法保留在 value_text 与 source_quote。

**UB 的 bank 是怎么组织的？**

```bash
python3 scripts/hardware_query.py specs --arch 3510 --component UB --search bank
```

```sql
SELECT arch_code, MAX(CASE WHEN metric_code = 'bank_group_count' THEN CAST(value_numeric AS INTEGER) END) AS groups, MAX(CASE WHEN metric_code = 'banks_per_group' THEN CAST(value_numeric AS INTEGER) END) AS banks_per_group, MAX(CASE WHEN metric_code = 'bank_capacity' THEN CAST(value_numeric AS INTEGER) END) AS bank_bytes, MAX(CASE WHEN metric_code = 'capacity' THEN CAST(value_numeric AS INTEGER) END) AS ub_bytes FROM v_spec WHERE subject = 'AI_CORE/AIV/UB' AND subject_kind = 'component' AND (conditions IS NULL OR conditions = 'per_aiv') AND metric_code IN ('bank_group_count', 'banks_per_group', 'bank_capacity', 'capacity') GROUP BY arch_code ORDER BY arch_code
```

组数 × 每组 bank 数 × 单 bank 容量 正好等于 UB 容量，可以用来交叉检验。

## 写 SQL 时的规则

- 只能执行一条以 `SELECT`、`WITH` 或 `VALUES` 开头的语句；写操作、`PRAGMA`、`ATTACH` 会被拒绝。
- 优先查视图：`v_spec`、`v_instruction_throughput`、`v_cube_mmad_spec`、`v_unit_dtype_conversion`、`v_dtype_relative_perf`、`v_dtype_support`、`v_constraint`、`v_data_path`、`v_sku`、`v_binning` 等已把编码换成可读名称并汇总条件。
- 表之间用整数外键 `*_id` 连接；筛选和展示用 `arch_code`、`node_key`、`spec_key`、`throughput_key`、`binning_code`、`sku_code` 等稳定标识。
- 一定要带架构过滤（如 `arch_code = '3510'`）。同一 `node_key`、`spec_key` 在不同架构下各有一份。
- `conditions` 是由 `+` 连接的条件编码；回答数值时要带上口径，`display` 是原文单位的可读写法。
- 核内指令吞吐表不收录依赖具体负载的 GM/HBM/DDR/L2 片外实测带宽；片外参数仅在规格分档与 SKU 表中按标称/设备口径查。
- 表、视图、字段和 JOIN 关系的完整说明见 [数据库结构参考](database-reference.md)；不确定列名时用 `dictionary --table 表名`。
