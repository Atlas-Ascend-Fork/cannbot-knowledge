# 典型问题与查法

这里列出 44 个 Ascend C 开发中常见的硬件问题。每个问题都给出一条查询命令和一段等价的 SQL，以及从当前数据得到的答案。

由 `scripts/build_docs.py` 根据 `tests/questions.json` 生成，不要手工修改。`tests/test_questions.py` 用同一份文件里的预期答案做回归，数据一改，答案对不上的问题会被指出来。

## 问题一览

| 编号 | 问题 | 查法 |
| --- | --- | --- |
| Q01 | 昇腾 950PR 和 950DT 分别属于哪个架构、哪个产品系列？ | `python3 query.py identity --arch A5` |
| Q02 | 昇腾 950PR 和 950DT 的整芯片规格有什么区别？ | `python3 query.py binning --arch 3510` |
| Q03 | 3510 架构上每个 AIV 的 UB 容量是多少？ | `python3 query.py specs --arch 3510 --component UB --metric capacity` |
| Q04 | 在 3510 上用 SIMD 与 SIMT 混合编程，能用多少 UB？ | `python3 query.py specs --arch 3510 --component UB --metric usable_capacity --evidence verified` |
| Q05 | 2201 架构上默认可用的 UB 有多大？ | `python3 query.py specs --arch 2201 --component UB --metric usable_capacity --kind component` |
| Q06 | 各架构的 UB 里有多少空间是框架预留的？ | `python3 query.py specs --metric reserved_capacity` |
| Q07 | 3510 上使用 L0C Buffer 有哪些对齐要求？ | `python3 query.py constraints --arch 3510 --component L0C --category memory-alignment` |
| Q08 | 2201 的 Fixpipe Buffer 到底按 64B 还是 128B 对齐？ | `python3 query.py conflicts --arch 2201` |
| Q09 | 从 2201 迁移到 3510 后，哪些数据通路被删除了？ | `python3 query.py paths --arch 3510 --status removed` |
| Q10 | 2201 到 3510 在搬运单元上有哪些变更，各影响哪些接口？ | `python3 query.py changes --from 2201 --to 3510 --area move_unit` |
| Q11 | 3510 上 LoadDataWithTranspose 还能做 L1 到 L0A 的转置搬运吗？ | `python3 query.py constraints --arch 3510 --api LoadDataWithTranspose` |
| Q12 | 3510 的 Cube 计算单元支持哪些数据类型？ | `python3 query.py dtype --arch 3510 --unit CUBE --role compute` |
| Q13 | 3510 上 Fixpipe 随路量化可以把 float 和 int32_t 量化成哪些类型？ | `python3 query.py dtype --arch 3510 --unit FIXPIPE --role quantize --support supported` |
| Q14 | Cube 用 FP32、HF32、FP8、MXFP4 计算时，算力相对 FP16 各是多少？ | `python3 query.py dtype --role relative_perf` |
| Q15 | 2201 和 3510 各条指令队列的深度是多少？ | `python3 query.py queue` |
| Q16 | GM 搬到 L1 时，数据块间隔最大能设多少？ | `python3 query.py specs --metric data_block_gap_max` |
| Q17 | 3510 是否支持 SIMT 编程、4:2 结构化稀疏和 int4 的 Cube 计算？ | `python3 query.py features --arch 3510` |
| Q18 | 核间同步可用的 flagId 有多少个？ | `python3 query.py specs --arch 3510 --metric flag_id_count` |
| Q19 | 使用 CrossCoreSetFlag 有哪些会导致错误的硬约束？ | `python3 query.py constraints --arch 3510 --api CrossCoreSetFlag --severity blocking` |
| Q20 | UB 的 bank 是怎么组织的？ | `python3 query.py specs --arch 3510 --component UB --search bank` |
| Q21 | 昇腾 950PR 有哪些规格分档？核数档和内存档分别是多少？ | `python3 query.py binning --product Ascend950PR` |
| Q22 | 模型里登记了哪些文档之间的分歧？ | `python3 query.py conflicts` |
| Q23 | “3510 每个 AIV 的 UB 是 256KB”这条结论的出处是什么？ | `python3 query.py evidence 3510-ub-capacity` |
| Q24 | Ascend910B2 有多少个 Cube Core 和 Vector Core？ | `python3 query.py specs --sku Ascend910B2 --metric cube_core_count,vector_core_count` |
| Q25 | 2201 与 3510 的片上存储容量有什么不同？ | `python3 query.py compare --a 2201 --b 3510 --metrics capacity` |
| Q26 | 哪些整芯片规格不是官方直接给出的？ | `python3 query.py specs --evidence partial --kind product` |
| Q27 | 3510 上数据能直接从 GM 搬到 L0A 吗？ | `python3 query.py paths --arch 3510 --from GM --to L0A` |
| Q28 | 哪些数据类型只有昇腾 950 系列的算子代码才能使用？ | `python3 query.py dtype --arch 3510 --scope arch --data-type hifloat8_t` |
| Q29 | Mmad 在 2201 和 3510 上做 int8 矩阵乘的形状和 K 方向对齐粒度是多少？ | `python3 query.py dtype --arch 3510 --unit CUBE --role compute --data-type int8` |
| Q30 | 核间同步的模式 0、1、2、4 各是什么含义？ | `python3 query.py discover --arch 3510` |
| Q31 | Cube 输出随路量化支持 int32_t 到 bfloat16_t 吗？ | `python3 query.py dtype --role quantize --data-type bfloat16_t` |
| Q32 | Cube 计算支持 int4b_t 的架构有哪些？ | `python3 query.py features --feature cube_int4` |
| Q33 | 在 2201 上使用 UB 有哪些会导致错误的约束？ | `python3 query.py constraints --arch 2201 --component UB --severity blocking` |
| Q34 | Ascend950PR_9579 是多少核、内存多大？ | `python3 query.py specs --sku Ascend950PR_9579 --metric cube_core_count,hbm_capacity` |
| Q35 | Ascend950PR_957b 和 Ascend950PR_9589 的规格有什么不同？ | `python3 query.py compare --a Ascend950PR_957b --b Ascend950PR_9589 --metrics cube_core_count,hbm_capacity,hbm_bandwidth` |
| Q36 | Ascend950PR_957e 这个 SoC 版本是多少核？ | `python3 query.py specs --sku Ascend950PR_957e --metric cube_core_count` |
| Q37 | 昇腾 910_93 系列一个封装里有几个 Die？每个 Die 多少核、多少内存？ | `python3 query.py specs --sku Ascend910_9391 --metric cube_core_count,hbm_capacity` |
| Q38 | SoC 版本号 Ascend950PR_9589、Ascend950DT_95A1 是怎么编号的？ | `python3 query.py identity --arch A5` |
| Q39 | 昇腾 950DT 有哪些内存档位？ | `python3 query.py specs --product Ascend950DT --metric hbm_capacity` |
| Q40 | Ascend910B4 和 Ascend910B3 的内存容量分别是多少？ | `python3 query.py specs --product Ascend910B4 --metric hbm_capacity` |
| Q41 | 规格分档里哪些取值不是官方直接给出的？ | `python3 query.py specs --evidence partial --kind binning` |
| Q42 | 昇腾 950PR 和 950DT 的 L2 Cache 和内存带宽有什么区别？ | `python3 query.py compare --a Ascend950PR --b Ascend950DT --metrics l2_cache_capacity,hbm_bandwidth` |
| Q43 | 3510 上 FP32 的 Exp 指令在 RegBase 与 SIMT 下的核内每周期吞吐和单核微基准实测值各是多少？ | `python3 query.py throughput --arch 3510 --op exp --dtype fp32` |
| Q44 | 3510 上 Cube Mmad / MmadMx 在 FP8、FP4 MX 与 HF32 模式下每拍的矩阵并行度与 k0 分别是多少？ | `python3 query.py dtype --arch 3510 --unit CUBE --role compute` |

## Q01　昇腾 950PR 和 950DT 分别属于哪个架构、哪个产品系列？

**属于**：架构与型号识别

**查询命令**

```bash
python3 query.py identity --arch A5
```

**等价的 SQL**

```sql
SELECT p.code AS product, ps.code AS series, a.code AS arch, a.enum_name, a.dav_code, a.core_mode FROM product p JOIN product_series ps ON ps.series_id = p.series_id JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id WHERE p.code IN ('Ascend950PR', 'Ascend950DT') ORDER BY p.code
```

**答案**

| product | series | arch | enum_name | dav_code | core_mode |
| --- | --- | --- | --- | --- | --- |
| Ascend950DT | atlas-a5-training | 3510 | DAV_3510 | dav-c310 | separated |
| Ascend950PR | atlas-a5-inference | 3510 | DAV_3510 | dav-c310 | separated |

**要点**：两个型号同一架构、同一 SocVersion（ASCEND950），只靠产品系列区分：950PR 面向推荐、Prefill 与多模态推理，950DT 覆盖预训练、后训练与推理全流程。

## Q02　昇腾 950PR 和 950DT 的整芯片规格有什么区别？

**属于**：950PR 与 950DT 区分

**查询命令**

```bash
python3 query.py binning --arch 3510
```

**等价的 SQL**

```sql
SELECT binning_code, series_code, axis, cube_core_count, vector_core_count, hbm_capacity_bytes, hbm_bandwidth_bytes_per_s, sku_count FROM v_binning WHERE arch_code = '3510' ORDER BY series_code, axis, binning_code
```

**答案**

| binning_code | series_code | axis | cube_core_count | vector_core_count | hbm_capacity_bytes | hbm_bandwidth_bytes_per_s | sku_count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 950pr-cube28 | atlas-a5-inference | ai_core | 28 | 56 |  |  | 5 |
| 950pr-cube32 | atlas-a5-inference | ai_core | 32 | 64 |  |  | 5 |
| 950pr-cube36 | atlas-a5-inference | ai_core | 36 | 72 |  |  | 3 |
| 950pr-cube4 | atlas-a5-inference | ai_core | 4 | 8 |  |  | 1 |
| 950pr-mem112 | atlas-a5-inference | memory |  |  | 120259084288 | 1400000000000 | 2 |
| 950pr-mem128 | atlas-a5-inference | memory |  |  | 137438953472 | 1600000000000 | 3 |
| 950pr-mem24 | atlas-a5-inference | memory |  |  | 25769803776 |  | 1 |
| 950pr-mem84 | atlas-a5-inference | memory |  |  | 90194313216 |  | 1 |
| 950pr-mem96 | atlas-a5-inference | memory |  |  | 103079215104 |  | 1 |
| 950dt-cube28 | atlas-a5-training | ai_core | 28 | 56 |  |  | 8 |
| 950dt-cube32 | atlas-a5-training | ai_core | 32 | 64 |  |  | 8 |
| 950dt-cube36 | atlas-a5-training | ai_core | 36 | 72 |  |  | 6 |
| 950dt-cube8 | atlas-a5-training | ai_core | 8 | 16 |  |  | 2 |
| 950dt-mem126 | atlas-a5-training | memory |  |  | 135291469824 |  | 2 |
| 950dt-mem144 | atlas-a5-training | memory |  |  | 154618822656 |  | 4 |
| 950dt-mem16 | atlas-a5-training | memory |  |  | 17179869184 |  | 1 |
| 950dt-mem24 | atlas-a5-training | memory |  |  | 25769803776 |  | 1 |
| 950dt-mem56 | atlas-a5-training | memory |  |  | 60129542144 |  | 2 |
| 950dt-mem64 | atlas-a5-training | memory |  |  | 68719476736 |  | 3 |
| 950dt-mem84 | atlas-a5-training | memory |  |  | 90194313216 |  | 4 |
| 950dt-mem96 | atlas-a5-training | memory |  |  | 103079215104 |  | 7 |

**要点**：规格分档（Binning）登记在系列一级，核数和内存是两条独立的规格轴：950PR 有 28/32/36/4 核和 128/112/96/84/24 GB 档位，950DT 有 28/32/36/8 核和 144/126/96/84/64/56/24/16 GB 档位。950dt-mem144（4 个 SKU）与 950dt-mem96（7 个 SKU，含真机核验的 Ascend950DT_9582）均已由 CANN 9.2.2 platform_config 完成归属登记。

## Q03　3510 架构上每个 AIV 的 UB 容量是多少？

**属于**：存储容量（注意统计口径）

**查询命令**

```bash
python3 query.py specs --arch 3510 --component UB --metric capacity
```

**等价的 SQL**

```sql
SELECT conditions, display, evidence FROM v_spec WHERE arch_code = '3510' AND subject = 'AI_CORE/AIV/UB' AND metric_code = 'capacity' ORDER BY conditions
```

**答案**

| conditions | display | evidence |
| --- | --- | --- |
| per_ai_core | 512 KiB | verified |
| per_aiv | 256 KiB | verified |

**要点**：同一个 UB 有两个口径：架构说明按单个 AIV 记 256KB，白皮书按 AI Core 记 512KB（一个 AI Core 含 2 个 AIV）。回答时要带口径。

## Q04　在 3510 上用 SIMD 与 SIMT 混合编程，能用多少 UB？

**属于**：带条件的规格

**查询命令**

```bash
python3 query.py specs --arch 3510 --component UB --metric usable_capacity --evidence verified
```

**等价的 SQL**

```sql
SELECT conditions, display, value_kind, bound FROM v_spec WHERE arch_code = '3510' AND subject = 'AI_CORE/AIV/UB' AND metric_code = 'usable_capacity' AND evidence = 'verified' ORDER BY conditions
```

**答案**

| conditions | display | value_kind | bound |
| --- | --- | --- | --- |
| disable_asc_reserved_ubuf+disable_vf_stack_reserved_ubuf+simd_simt_mix | 224 KiB | declared | max |
| disable_asc_reserved_ubuf+disable_vf_stack_reserved_ubuf+simd_only | 256 KiB | declared | max |
| per_aiv | 248 KiB | derived | max |

**要点**：默认可用 248KB（256KB 减去框架预留的 2KB 与 VF 栈的 6KB）。两个编译选项都关掉预留后：仅 SIMD 可到 256KB；SIMD 与 SIMT 混合要从 UB 里划出 Data Cache，只剩 224KB。

## Q05　2201 架构上默认可用的 UB 有多大？

**属于**：规格数值换算

**查询命令**

```bash
python3 query.py specs --arch 2201 --component UB --metric usable_capacity --kind component
```

**等价的 SQL**

```sql
SELECT conditions, display, value_numeric, value_numeric / 1024.0 AS kib FROM v_spec WHERE arch_code = '2201' AND subject = 'AI_CORE/AIV/UB' AND subject_kind = 'component' AND metric_code = 'usable_capacity' ORDER BY conditions
```

**答案**

| conditions | display | value_numeric | kib |
| --- | --- | --- | --- |
| disable_asc_reserved_ubuf+per_aiv | 191.75 KiB | 196352 | 191.75 |
| per_aiv | 183.75 KiB | 188160 | 183.75 |

**要点**：UB 总容量 192KB，框架预留 8KB（Ascend C API）和 256B（Cube 与 Vector 融合算子），默认可用 188160 字节。platform_config 里的 ub_size=196608 是总容量，不是可用容量。

## Q06　各架构的 UB 里有多少空间是框架预留的？

**属于**：跨架构对比

**查询命令**

```bash
python3 query.py specs --metric reserved_capacity
```

**等价的 SQL**

```sql
SELECT arch_code, conditions, display FROM v_spec WHERE metric_code = 'reserved_capacity' AND subject LIKE '%/UB' ORDER BY arch_code, conditions
```

**答案**

| arch_code | conditions | display |
| --- | --- | --- |
| 2201 | per_aiv+reserve_asc_api | 8 KiB |
| 2201 | per_aiv+reserve_cv_fusion | 256 B |
| 3510 | per_aiv+reserve_asc_api | 2 KiB |
| 3510 | per_aiv+reserve_vf_stack | 6 KiB |

**要点**：预留用途不同：2201 预留 8KB 给 Ascend C API、256B 给 Cube 与 Vector 融合算子；3510 预留 2KB 给 Ascend C API、6KB 给 VF 栈。

## Q07　3510 上使用 L0C Buffer 有哪些对齐要求？

**属于**：按组件查约束

**查询命令**

```bash
python3 query.py constraints --arch 3510 --component L0C --category memory-alignment
```

**等价的 SQL**

```sql
SELECT c.constraint_code, c.conditions, c.severity, c.title FROM v_component_constraint c WHERE c.arch_code = '3510' AND c.component_key = 'AI_CORE/AIC/L0C' AND c.constraint_code LIKE '%align%' ORDER BY c.constraint_code
```

**答案**

| constraint_code | conditions | severity | title |
| --- | --- | --- | --- |
| 3510-align-l0c-mmad | mmad_write_l0c | blocking | Mmad 结果写入 L0C 时按 1024Byte 对齐 |
| 3510-align-l0c-moveout | move_out_l0c | blocking | 从 L0C 搬出时按 64Byte 对齐 |

**要点**：同一条原文（64/1024Byte 对齐）按场景拆成两条：Mmad 写入按 1024B，搬出按 64B。

## Q08　2201 的 Fixpipe Buffer 到底按 64B 还是 128B 对齐？

**属于**：文档分歧

**查询命令**

```bash
python3 query.py conflicts --arch 2201
```

**等价的 SQL**

```sql
SELECT code, topic, statement_a, line_a, statement_b, line_b FROM v_conflict WHERE code = '2201-fixpipe-buffer-alignment'
```

**答案**

| code | topic | statement_a | line_a | statement_b | line_b |
| --- | --- | --- | --- | --- | --- |
| 2201-fixpipe-buffer-alignment | 2201 的 Fixpipe Buffer 对齐要求 | Fixpipe Buffer：128Byte对齐。 | 16 | Fixpipe Buffer \| 2KB \| 64Byte对齐 | 49 |

**要点**：架构说明写 64B，硬件约束表写 128B。模型两者都保留：约束表那条挂在 fixpipe_quant 条件下，做量化时按 128B 更稳妥。

## Q09　从 2201 迁移到 3510 后，哪些数据通路被删除了？

**属于**：架构迁移

**查询命令**

```bash
python3 query.py paths --arch 3510 --status removed
```

**等价的 SQL**

```sql
SELECT path_key, src, dst FROM v_data_path WHERE arch_code = '3510' AND status = 'removed' ORDER BY path_key
```

**答案**

| path_key | src | dst |
| --- | --- | --- |
| 3510-GM-TO-L0A | GM | AI_CORE/AIC/L0A |
| 3510-GM-TO-L0B | GM | AI_CORE/AIC/L0B |
| 3510-L1-TO-GM | AI_CORE/AIC/L1 | GM |
| 3510-L1-TO-L0A-transpose | AI_CORE/AIC/L1 | AI_CORE/AIC/L0A |

**要点**：已删除的通路仍然登记，status 记为 removed。GM 到 L0A/L0B 要拆成 GM 到 L1、L1 到 L0 两步。

## Q10　2201 到 3510 在搬运单元上有哪些变更，各影响哪些接口？

**属于**：架构变更

**查询命令**

```bash
python3 query.py changes --from 2201 --to 3510 --area move_unit
```

**等价的 SQL**

```sql
SELECT seq, change, apis FROM v_change WHERE from_arch = '2201' AND to_arch = '3510' AND area = 'move_unit' ORDER BY seq
```

**答案**

| seq | change | apis |
| --- | --- | --- |
| 1 | 删除L1 Buffer到GM的数据通路。 | DataCopy, DumpTensor |
| 2 | 删除GM到L0A Buffer、L0B Buffer的数据通路。 | LoadData |
| 3 | 新增UB到L1 Buffer的数据通路。 | DataCopy |
| 4 | 新增ND-DMA指令。 | DataCopy |
| 5 | 新增L0C Buffer到UB的单向数据通路。 | Fixpipe |
| 6 | 扩展LoadData搬运指令。 | LoadData |
| 7 | 新增DN分形、L1 Buffer->L0A Buffer不再支持transpose。 | LoadDataWithTranspose |
| 8 | Fixpipe新增NZ2DN随路转换（实现NZ到DN数据格式的随路变换）。 | Fixpipe |
| 9 | DataCopy搬运维度增强。 | DataCopy |
| 10 | 3510架构版本中删除了与L0A Buffer和L0B Buffer初始化相关的硬件指令。 | Fill |

**要点**：变更清单按领域（area）和序号排列，每条都带受影响的接口。

## Q11　3510 上 LoadDataWithTranspose 还能做 L1 到 L0A 的转置搬运吗？

**属于**：特性、约束与通路的交叉核对

**查询命令**

```bash
python3 query.py constraints --arch 3510 --api LoadDataWithTranspose
```

**等价的 SQL**

```sql
SELECT 'constraint' AS kind, code AS key, title AS value FROM v_constraint WHERE code = '3510-transpose-l1-to-l0a' UNION ALL SELECT 'feature', arch_code || ':' || feature_code, support FROM v_feature WHERE feature_code = 'transpose_l1_to_l0a' UNION ALL SELECT 'path', path_key, status FROM v_data_path WHERE path_key = '3510-L1-TO-L0A-transpose' ORDER BY kind, key
```

**答案**

| kind | key | value |
| --- | --- | --- |
| constraint | 3510-transpose-l1-to-l0a | LoadDataWithTranspose 不支持 L1 到 L0A |
| feature | 2201:transpose_l1_to_l0a | supported |
| feature | 3510:transpose_l1_to_l0a | unsupported |
| path | 3510-L1-TO-L0A-transpose | removed |

**要点**：不能。约束、特性、通路三处记录互相印证。性能附录里仍有这条通路的条目，属于未随架构更新的文档，见文档分歧登记。

## Q12　3510 的 Cube 计算单元支持哪些数据类型？

**属于**：数据类型支持

**查询命令**

```bash
python3 query.py dtype --arch 3510 --unit CUBE --role compute
```

**等价的 SQL**

```sql
SELECT DISTINCT data_type FROM v_dtype_support WHERE arch_code = '3510' AND role = 'compute' AND unit_key = 'AI_CORE/AIC/CUBE' AND support = 'supported' ORDER BY data_type
```

**答案**

| data_type |
| --- |
| bfloat16_t |
| float |
| fp4x2_e1m2_t |
| fp4x2_e2m1_t |
| fp8_e4m3fn_t |
| fp8_e5m2_t |
| half |
| hf32 |
| hifloat8_t |
| int8_t |
| uint8_t |

**要点**：int4b_t 在 3510 上不支持（2201 支持）。FP4、FP8 的两种子类型可以混算，各自成行。

## Q13　3510 上 Fixpipe 随路量化可以把 float 和 int32_t 量化成哪些类型？

**属于**：数据类型支持

**查询命令**

```bash
python3 query.py dtype --arch 3510 --unit FIXPIPE --role quantize --support supported
```

**等价的 SQL**

```sql
SELECT d.data_type AS input, (SELECT group_concat(paired_data_type, ', ') FROM ( SELECT DISTINCT paired_data_type FROM v_dtype_support x WHERE x.arch_code = '3510' AND x.role = 'quantize' AND x.unit_key = 'AI_CORE/AIC/FIXPIPE' AND x.support = 'supported' AND x.data_type = d.data_type ORDER BY paired_data_type)) AS outputs FROM v_dtype_support d WHERE d.arch_code = '3510' AND d.role = 'quantize' AND d.unit_key = 'AI_CORE/AIC/FIXPIPE' AND d.support = 'supported' GROUP BY d.data_type ORDER BY d.data_type
```

**答案**

| input | outputs |
| --- | --- |
| float | bfloat16_t, float, fp8_e4m3fn_t, half, hifloat8_t, int8_t, uint8_t |
| int32_t | bfloat16_t, half, int8_t, uint8_t |

**要点**：量化行里 data_type 是输入，paired_data_type 是输出。int32_t 到 bfloat16_t 是 3510 新增的，2201 不支持。

## Q14　Cube 用 FP32、HF32、FP8、MXFP4 计算时，算力相对 FP16 各是多少？

**属于**：数据类型与精度

**查询命令**

```bash
python3 query.py dtype --role relative_perf
```

**等价的 SQL**

```sql
SELECT arch_code, data_type, relative_kind, relative_value, baseline_data_type FROM v_dtype_support WHERE role = 'relative_perf' ORDER BY arch_code, data_type, relative_kind
```

**答案**

| arch_code | data_type | relative_kind | relative_value | baseline_data_type |
| --- | --- | --- | --- | --- |
| 2201 | float | fraction | 0.25 | half |
| 2201 | float | speedup | 2 | float |
| 3510 | float | fraction | 0.0625 | half |
| 3510 | float | speedup | 8 | float |
| 3510 | fp4x2_e2m1_t | speedup | 4 | half |
| 3510 | fp8_e4m3fn_t | speedup | 2 | half |
| 3510 | hf32 | fraction | 0.5 | half |

**要点**：relative_kind 说明 relative_value 的含义：fraction 是相对基准类型的占比，speedup 是加速倍数。3510 上 FP32 只有 FP16 的 1/16，开 HF32 提升到 8 倍，也就是 FP16 的 1/2。

## Q15　2201 和 3510 各条指令队列的深度是多少？

**属于**：指令队列

**查询命令**

```bash
python3 query.py queue
```

**等价的 SQL**

```sql
SELECT arch_code, core_key, unit_key, pipeline, depth FROM v_queue_depth WHERE depth IS NOT NULL AND arch_code IN ('2201', '3510') ORDER BY arch_code, core_key, unit_key
```

**答案**

| arch_code | core_key | unit_key | pipeline | depth |
| --- | --- | --- | --- | --- |
| 2201 | AI_CORE/AIC | AI_CORE/AIC/CUBE | PIPE_M | 16 |
| 2201 | AI_CORE/AIC | AI_CORE/AIC/FIXPIPE | PIPE_FIX | 32 |
| 2201 | AI_CORE/AIC | AI_CORE/AIC/MTE1 | PIPE_MTE1 | 32 |
| 2201 | AI_CORE/AIC | AI_CORE/AIC/MTE2 | PIPE_MTE2 | 32 |
| 2201 | AI_CORE/AIC | AI_CORE/AIV/MTE3 | PIPE_MTE3 | 32 |
| 2201 | AI_CORE/AIV | AI_CORE/AIV/MTE2 | PIPE_MTE2 | 16 |
| 2201 | AI_CORE/AIV | AI_CORE/AIV/MTE3 | PIPE_MTE3 | 16 |
| 2201 | AI_CORE/AIV | AI_CORE/AIV/VECTOR | PIPE_V | 64 |
| 3510 | AI_CORE/AIC | AI_CORE/AIC/CUBE | PIPE_M | 16 |
| 3510 | AI_CORE/AIC | AI_CORE/AIC/FIXPIPE | PIPE_FIX | 32 |
| 3510 | AI_CORE/AIC | AI_CORE/AIC/MTE1 | PIPE_MTE1 | 32 |
| 3510 | AI_CORE/AIC | AI_CORE/AIC/MTE2 | PIPE_MTE2 | 16 |
| 3510 | AI_CORE/AIV | AI_CORE/AIV/MTE2 | PIPE_MTE2 | 16 |
| 3510 | AI_CORE/AIV | AI_CORE/AIV/MTE3 | PIPE_MTE3 | 16 |
| 3510 | AI_CORE/AIV | AI_CORE/AIV/VECTOR | PIPE_V | 32 |

**要点**：depth 为空表示该核上没有这条队列（例如 AIC 上没有 Vector 队列）。

## Q16　GM 搬到 L1 时，数据块间隔最大能设多少？

**属于**：规格数值与单位

**查询命令**

```bash
python3 query.py specs --metric data_block_gap_max
```

**等价的 SQL**

```sql
SELECT spec_key, display, value_numeric, conditions FROM v_spec WHERE metric_code = 'data_block_gap_max'
```

**答案**

| spec_key | display | value_numeric | conditions |
| --- | --- | --- | --- |
| 2201-l1-data-block-gap-max | 65535 DataBlock | 65535 | gm_to_l1_copy+per_aic |

**要点**：单位是 DataBlock（32 字节），不是字节。

## Q17　3510 是否支持 SIMT 编程、4:2 结构化稀疏和 int4 的 Cube 计算？

**属于**：特性支持

**查询命令**

```bash
python3 query.py features --arch 3510
```

**等价的 SQL**

```sql
SELECT feature_code, support FROM v_feature WHERE arch_code = '3510' AND feature_code IN ('simt_programming', 'regbase', 'cube_structured_sparsity_4_2', 'cube_int4', 'aipp', 'cube_hf32', 'cube_mx', 'event_id_alloc', 'subnormal') ORDER BY feature_code
```

**答案**

| feature_code | support |
| --- | --- |
| aipp | emulated |
| cube_hf32 | supported |
| cube_int4 | unsupported |
| cube_mx | supported |
| cube_structured_sparsity_4_2 | unsupported |
| event_id_alloc | supported |
| regbase | supported |
| simt_programming | supported |
| subnormal | emulated |

**要点**：support 有三档：supported、unsupported、emulated（硬件不支持，由软件仿真实现）。

## Q18　核间同步可用的 flagId 有多少个？

**属于**：同步资源

**查询命令**

```bash
python3 query.py specs --arch 3510 --metric flag_id_count
```

**等价的 SQL**

```sql
SELECT arch_code, subject, conditions, value_numeric FROM v_spec WHERE metric_code = 'flag_id_count' AND arch_code IN ('2201', '3510') ORDER BY arch_code, subject, conditions
```

**答案**

| arch_code | subject | conditions | value_numeric |
| --- | --- | --- | --- |
| 2201 | AI_CORE/AIC | mode_0_1_2+per_aic | 16 |
| 2201 | AI_CORE/AIV | mode_0_1_2+per_aiv | 16 |
| 3510 | AI_CORE/AIC | mode_0_1_2+per_aic | 16 |
| 3510 | AI_CORE/AIC | mode_4+per_aic | 32 |
| 3510 | AI_CORE/AIV | mode_0_1_2+per_aiv | 16 |
| 3510 | AI_CORE/AIV | mode_4+per_aiv | 16 |

**要点**：模式 0、1、2 下每个 AIC、每个 AIV 各 16 个；3510 新增的模式 4 下 AIC 有 32 个、AIV 仍是 16 个。

## Q19　使用 CrossCoreSetFlag 有哪些会导致错误的硬约束？

**属于**：按接口查约束

**查询命令**

```bash
python3 query.py constraints --arch 3510 --api CrossCoreSetFlag --severity blocking
```

**等价的 SQL**

```sql
SELECT v.arch_code, v.code, v.conditions, v.title FROM v_constraint v WHERE v.severity = 'blocking' AND v.apis LIKE '%CrossCoreSetFlag(%' ORDER BY v.arch_code, v.code
```

**答案**

| arch_code | code | conditions | title |
| --- | --- | --- | --- |
| 2002 | 2002-no-inter-core-sync |  | 该硬件架构不支持核间同步 |
| 2201 | 2201-crosscore-consecutive-flagid |  | 不允许连续设置同一个 flagId |
| 2201 | 2201-crosscore-counter-limit |  | CrossCoreSetFlag 计数器超过 15 次需做反向同步 |
| 2201 | 2201-crosscore-flagid-across-modes |  | 同一核上同一 flagId 用于不同同步模式前须完成前一模式的全部同步 |
| 2201 | 2201-crosscore-flagid-consistent |  | 两个接口的 flagId 必须一致（模式 4 需符合对应关系） |
| 2201 | 2201-crosscore-pair |  | CrossCoreSetFlag 与 CrossCoreWaitFlag 必须成对使用 |
| 2201 | 2201-crosscore-pipe-012 | mode_0_1_2 | 模式 0、1、2 的 pipe 不能设为 PIPE_ALL、PIPE_S |
| 3002 | 3002-no-inter-core-sync |  | 该硬件架构不支持核间同步 |
| 3510 | 3510-crosscore-consecutive-flagid |  | 不允许连续设置同一个 flagId |
| 3510 | 3510-crosscore-counter-limit |  | CrossCoreSetFlag 计数器超过 15 次需做反向同步 |
| 3510 | 3510-crosscore-flagid-across-modes |  | 同一核上同一 flagId 用于不同同步模式前须完成前一模式的全部同步 |
| 3510 | 3510-crosscore-flagid-consistent |  | 两个接口的 flagId 必须一致（模式 4 需符合对应关系） |
| 3510 | 3510-crosscore-mix-qualifier |  | 使用核间同步的核函数必须用 mix 函数限定符 |
| 3510 | 3510-crosscore-pair |  | CrossCoreSetFlag 与 CrossCoreWaitFlag 必须成对使用 |
| 3510 | 3510-crosscore-pipe-012 | mode_0_1_2 | 模式 0、1、2 的 pipe 不能设为 PIPE_ALL、PIPE_S |
| 3510 | 3510-crosscore-pipe-4 | mode_4 | 模式 4 的 pipe 不能设为 PIPE_ALL |

**要点**：severity 为 blocking 的约束违反后会导致结果错误、挂死或编译失败。2002、3002 不支持核间同步，直接登记为一条 blocking 约束。

## Q20　UB 的 bank 是怎么组织的？

**属于**：存储层次

**查询命令**

```bash
python3 query.py specs --arch 3510 --component UB --search bank
```

**等价的 SQL**

```sql
SELECT arch_code, MAX(CASE WHEN metric_code = 'bank_group_count' THEN CAST(value_numeric AS INTEGER) END) AS groups, MAX(CASE WHEN metric_code = 'banks_per_group' THEN CAST(value_numeric AS INTEGER) END) AS banks_per_group, MAX(CASE WHEN metric_code = 'bank_capacity' THEN CAST(value_numeric AS INTEGER) END) AS bank_bytes, MAX(CASE WHEN metric_code = 'capacity' THEN CAST(value_numeric AS INTEGER) END) AS ub_bytes FROM v_spec WHERE subject = 'AI_CORE/AIV/UB' AND subject_kind = 'component' AND (conditions IS NULL OR conditions = 'per_aiv') AND metric_code IN ('bank_group_count', 'banks_per_group', 'bank_capacity', 'capacity') GROUP BY arch_code ORDER BY arch_code
```

**答案**

| arch_code | groups | banks_per_group | bank_bytes | ub_bytes |
| --- | --- | --- | --- | --- |
| 2201 | 16 | 3 | 4096 | 196608 |
| 3510 | 8 | 2 | 16384 | 262144 |

**要点**：组数 × 每组 bank 数 × 单 bank 容量 正好等于 UB 容量，可以用来交叉检验。

## Q21　昇腾 950PR 有哪些规格分档？核数档和内存档分别是多少？

**属于**：按型号查规格分档

**查询命令**

```bash
python3 query.py binning --product Ascend950PR
```

**等价的 SQL**

```sql
SELECT pb.binning_code, b.axis, b.cube_core_count, b.vector_core_count, b.hbm_capacity_bytes, b.hbm_bandwidth_bytes_per_s, b.l2_cache_bytes FROM v_product_binning pb JOIN v_binning b ON b.binning_code = pb.binning_code WHERE pb.product_code = 'Ascend950PR' ORDER BY b.axis, b.binning_code
```

**答案**

| binning_code | axis | cube_core_count | vector_core_count | hbm_capacity_bytes | hbm_bandwidth_bytes_per_s | l2_cache_bytes |
| --- | --- | --- | --- | --- | --- | --- |
| 950pr-cube28 | ai_core | 28 | 56 |  |  |  |
| 950pr-cube32 | ai_core | 32 | 64 |  |  |  |
| 950pr-cube36 | ai_core | 36 | 72 |  |  |  |
| 950pr-cube4 | ai_core | 4 | 8 |  |  |  |
| 950pr-mem112 | memory |  |  | 120259084288 | 1400000000000 | 117440512 |
| 950pr-mem128 | memory |  |  | 137438953472 | 1600000000000 | 134217728 |
| 950pr-mem24 | memory |  |  | 25769803776 |  | 16777216 |
| 950pr-mem84 | memory |  |  | 90194313216 |  |  |
| 950pr-mem96 | memory |  |  | 103079215104 |  | 100663296 |

**要点**：950PR 的核数档（28/32/36/4 核）与内存档（128/112/96/84/24 GB）相互独立；其中 128/112 GB 来自白皮书表 3-1，84/96/24 GB 由 CANN 9.2.2 platform_config 确认。

## Q22　模型里登记了哪些文档之间的分歧？

**属于**：文档分歧

**查询命令**

```bash
python3 query.py conflicts
```

**等价的 SQL**

```sql
SELECT arch_code, code, topic FROM v_conflict ORDER BY code
```

**答案**

| arch_code | code | topic |
| --- | --- | --- |
| 2002 | 2002-vector-core | 2002（Atlas 推理系列）是否有独立的 Vector Core |
| 2201 | 2201-fixpipe-buffer-alignment | 2201 的 Fixpipe Buffer 对齐要求 |
| 2201 | 2201-ub-ini-vs-doc | platform_config 中的 ub_size 是否等于用户可用 UB 容量 |
| 3510 | 3510-950dt-positioning | 昇腾 950DT 的适用场景 |
| 3510 | 3510-l0a-layout-example | 3510 的 L0A Buffer 分形格式 |
| 3510 | 3510-ssbuffer-size | SSBuffer 的容量 |
| 3510 | 3510-transpose-l1-to-l0a | 3510 上 LoadDataWithTranspose 能否用于 L1 到 L0A |
| 3510 | 3510-ub-size-unit | 昇腾 950 的 UB 容量按什么口径计 |

**要点**：回答涉及这些话题时要提醒用户存在不同说法，并给出模型的取舍。

## Q23　“3510 每个 AIV 的 UB 是 256KB”这条结论的出处是什么？

**属于**：证据与引用

**查询命令**

```bash
python3 query.py evidence 3510-ub-capacity
```

**等价的 SQL**

```sql
SELECT s.spec_key, s.display, s.value_numeric, sd.title, s.source_key, s.source_line, s.source_quote FROM v_spec s JOIN source_document sd ON sd.source_key = s.source_key WHERE s.spec_key = '3510-ub-capacity'
```

**答案**

| spec_key | display | value_numeric | title | source_key | source_line | source_quote |
| --- | --- | --- | --- | --- | --- | --- |
| 3510-ub-capacity | 256 KiB | 262144 | NPU架构版本3510 | devkit-arch-3510 | 86 | 256KB |

**要点**：引用格式是“来源编码:行号”，再加原文摘录。values 统一换算成字节、字节每秒等规范单位，原文写法保留在 value_text 与 source_quote。

## Q24　Ascend910B2 有多少个 Cube Core 和 Vector Core？

**属于**：规格型号参数

**查询命令**

```bash
python3 query.py specs --sku Ascend910B2 --metric cube_core_count,vector_core_count
```

**等价的 SQL**

```sql
SELECT sku_code, product_code, arch_code, binnings, cube_core_count, vector_core_count, clock_frequency_hz, hbm_capacity_bytes FROM v_sku WHERE sku_code = 'Ascend910B2'
```

**答案**

| sku_code | product_code | arch_code | binnings | cube_core_count | vector_core_count | clock_frequency_hz | hbm_capacity_bytes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Ascend910B2 | Ascend910B2 | 2201 | a2-cube24+a2-mem64 | 24 | 48 | 1800000000 | 68719476736 |

**要点**：规格型号的整芯片参数先取它自己的读数，没有再取所属档位的取值：Ascend910B2 属于 24 核档 a2-cube24 和 64 GB 档 a2-mem64。核数来自编译器目标表（verified，档位上的取值引的是该档第一个规格型号 Ascend910B1 的行），主频来自 platform_config 的二手整理、内存容量来自社区知识卡（都是 partial）。

## Q25　2201 与 3510 的片上存储容量有什么不同？

**属于**：跨架构对比

**查询命令**

```bash
python3 query.py compare --a 2201 --b 3510 --metrics capacity
```

**等价的 SQL**

```sql
SELECT subject, MAX(CASE WHEN arch_code = '2201' THEN display END) AS "2201", MAX(CASE WHEN arch_code = '3510' THEN display END) AS "3510" FROM v_spec WHERE metric_code = 'capacity' AND subject_kind = 'component' AND conditions IN ('per_aic', 'per_aiv') AND arch_code IN ('2201', '3510') AND subject IN ('AI_CORE/AIC/L1', 'AI_CORE/AIC/L0A', 'AI_CORE/AIC/L0B', 'AI_CORE/AIC/L0C', 'AI_CORE/AIV/UB') GROUP BY subject ORDER BY subject
```

**答案**

| subject | 2201 | 3510 |
| --- | --- | --- |
| AI_CORE/AIC/L0A | 64 KiB | 64 KiB |
| AI_CORE/AIC/L0B | 64 KiB | 64 KiB |
| AI_CORE/AIC/L0C | 128 KiB | 256 KiB |
| AI_CORE/AIC/L1 | 512 KiB | 512 KiB |
| AI_CORE/AIV/UB | 192 KiB | 256 KiB |

**要点**：3510 的 L0C 从 128KB 翻倍到 256KB，UB 从 192KB 增到 256KB；L1、L0A、L0B 没变。3510 还新增了 L0A_MX、L0B_MX、SIMT 寄存器文件等存储单元。

## Q26　哪些整芯片规格不是官方直接给出的？

**属于**：证据等级

**查询命令**

```bash
python3 query.py specs --evidence partial --kind product
```

**等价的 SQL**

```sql
SELECT spec_key, display, value_kind, source_key FROM v_spec WHERE evidence = 'partial' AND subject_kind = 'product' ORDER BY spec_key
```

**答案**

| spec_key | display | value_kind | source_key |
| --- | --- | --- | --- |
| Ascend310P3-ai-core-count | 8 | declared | mindcluster-vnpu-templates |
| Ascend910_93-ai-die-count | 2 | declared | card-910c-target |
| Ascend910_93-device-scope | die | declared | card-a3-die-memory |
| Ascend950PR-hbm-bandwidth-measured | 1.1 TB/s | measured | card-950pr-target |

**要点**：evidence 为 partial 的行来自社区整理或实测。950PR 的 1.1TB/s 是型号级的实测值，各内存档的标称带宽 1.4/1.6TB/s 挂在规格分档上；引用时要说明是哪一个。

## Q27　3510 上数据能直接从 GM 搬到 L0A 吗？

**属于**：数据通路与迁移

**查询命令**

```bash
python3 query.py paths --arch 3510 --from GM --to L0A
```

**等价的 SQL**

```sql
SELECT 'path' AS kind, path_key AS key, status AS value FROM v_data_path WHERE path_key = '3510-GM-TO-L0A' UNION ALL SELECT 'constraint', code, title FROM v_constraint WHERE data_path_key IN ('3510-GM-TO-L0A', '3510-GM-TO-L0B') UNION ALL SELECT 'change', change_key, change FROM v_change WHERE related_constraint_code = '3510-path-gm-to-l0a-removed' ORDER BY kind, key
```

**答案**

| kind | key | value |
| --- | --- | --- |
| change | 2201-to-3510-02-gm-l0a-buffer-l0b-buffer | 删除GM到L0A Buffer、L0B Buffer的数据通路。 |
| constraint | 3510-path-gm-to-l0a-removed | GM 到 L0A Buffer 的数据通路已删除 |
| constraint | 3510-path-gm-to-l0b-removed | GM 到 L0B Buffer 的数据通路已删除 |
| path | 3510-GM-TO-L0A | removed |

**要点**：不能。要先 GM 到 L1，再 L1 到 L0A/L0B。通路、约束、变更清单三处都能查到。

## Q28　哪些数据类型只有昇腾 950 系列的算子代码才能使用？

**属于**：语言层数据类型

**查询命令**

```bash
python3 query.py dtype --arch 3510 --scope arch --data-type hifloat8_t
```

**等价的 SQL**

```sql
SELECT data_type FROM v_dtype_support WHERE scope = 'arch' AND arch_code = '3510' AND data_type NOT IN (SELECT data_type FROM v_dtype_support WHERE scope = 'arch' AND arch_code <> '3510') ORDER BY data_type
```

**答案**

| data_type |
| --- |
| complex32 |
| complex64 |
| fp4x2_e1m2_t |
| fp4x2_e2m1_t |
| fp8_e4m3fn_t |
| fp8_e5m2_t |
| fp8_e8m0_t |
| hifloat8_t |
| int4x2_t |

**要点**：语言层能用，不代表每个计算单元都能处理；单元层面的支持要看 scope 为 unit 的行。

## Q29　Mmad 在 2201 和 3510 上做 int8 矩阵乘的形状和 K 方向对齐粒度是多少？

**属于**：Cube 计算形状

**查询命令**

```bash
python3 query.py dtype --arch 3510 --unit CUBE --role compute --data-type int8
```

**等价的 SQL**

```sql
SELECT arch_code, data_type, paired_data_type, matrix_m, matrix_k, matrix_n, k0 FROM v_dtype_support WHERE role = 'compute' AND unit_key LIKE '%/CUBE' AND data_type IN ('int8_t', 'half', 'float', 'hf32') ORDER BY arch_code, data_type
```

**答案**

| arch_code | data_type | paired_data_type | matrix_m | matrix_k | matrix_n | k0 |
| --- | --- | --- | --- | --- | --- | --- |
| 2201 | float | float | 16 | 4 | 16 | 8 |
| 2201 | half | half | 16 | 16 | 16 | 16 |
| 2201 | hf32 | float | 16 | 8 | 16 | 8 |
| 2201 | int8_t | int8_t | 16 | 32 | 16 | 32 |
| 3510 | float | float | 16 | 1 | 16 | 8 |
| 3510 | half | half | 16 | 16 | 16 | 16 |
| 3510 | hf32 | float | 16 | 8 | 16 | 8 |
| 3510 | int8_t | int8_t | 16 | 32 | 16 | 32 |

**要点**：matrix_m、matrix_k、matrix_n 是 Cube 每拍计算的形状，k0 是 L0 上 K 方向的最小分形大小，决定 Mmad 对 K 的对齐粒度。

## Q30　核间同步的模式 0、1、2、4 各是什么含义？

**属于**：条件词表

**查询命令**

```bash
python3 query.py discover --arch 3510
```

**等价的 SQL**

```sql
SELECT code, name, description FROM condition WHERE condition_type = 'sync_mode' ORDER BY code
```

**答案**

| code | name | description |
| --- | --- | --- |
| mode_0 | 同步模式 0 | AI Core 核间的同步控制。 |
| mode_0_1_2 | 同步模式 0、1、2 | 核间同步模式为 0、1 或 2。 |
| mode_1 | 同步模式 1 | AI Core 内部 AIV 核之间的同步控制。 |
| mode_2 | 同步模式 2 | AI Core 内部 AIC 与所有 AIV 之间的同步控制。 |
| mode_4 | 同步模式 4 | AI Core 内部 AIC 与单个 AIV 之间的同步控制，950 新增。 |

**要点**：规格与约束的 conditions 列由这些编码用 + 连接，含义查 condition 表。

## Q31　Cube 输出随路量化支持 int32_t 到 bfloat16_t 吗？

**属于**：数据类型支持（跨架构）

**查询命令**

```bash
python3 query.py dtype --role quantize --data-type bfloat16_t
```

**等价的 SQL**

```sql
SELECT arch_code, support FROM v_dtype_support WHERE role = 'quantize' AND data_type = 'int32_t' AND paired_data_type = 'bfloat16_t' ORDER BY arch_code
```

**答案**

| arch_code | support |
| --- | --- |
| 2201 | unsupported |
| 3510 | supported |

**要点**：2201 不支持，3510 新增支持。对应的特性记录是 fixpipe_int32_to_bf16。

## Q32　Cube 计算支持 int4b_t 的架构有哪些？

**属于**：特性支持（跨架构）

**查询命令**

```bash
python3 query.py features --feature cube_int4
```

**等价的 SQL**

```sql
SELECT arch_code, support FROM v_feature WHERE feature_code = 'cube_int4' ORDER BY arch_code
```

**答案**

| arch_code | support |
| --- | --- |
| 2201 | supported |
| 3510 | unsupported |

**要点**：只有 2201 支持；从 2201 迁到 3510 的算子如果用了 int4b_t 的 Mmad，需要改数据类型。

## Q33　在 2201 上使用 UB 有哪些会导致错误的约束？

**属于**：按组件查约束

**查询命令**

```bash
python3 query.py constraints --arch 2201 --component UB --severity blocking
```

**等价的 SQL**

```sql
SELECT constraint_code, title, conditions FROM v_component_constraint WHERE arch_code = '2201' AND component_key = 'AI_CORE/AIV/UB' AND severity = 'blocking' ORDER BY constraint_code
```

**答案**

| constraint_code | title | conditions |
| --- | --- | --- |
| 2201-align-ub | UB 需要 32Byte 对齐 |  |
| 2201-move-datablock-fractal | 搬到 UB 的数据按 DataBlock 对齐，其余按分形要求搬运 |  |
| 2201-vector-data-ub-32b | Vector 计算单元的数据来自 UB，要求 32 字节对齐 |  |

**要点**：v_component_constraint 按“架构 + 组件”列出约束，role 区分约束直接针对该组件（applies_to）还是违反后会波及它（affects）。

## Q34　Ascend950PR_9579 是多少核、内存多大？

**属于**：规格型号参数（继承所属档位）

**查询命令**

```bash
python3 query.py specs --sku Ascend950PR_9579 --metric cube_core_count,hbm_capacity
```

**等价的 SQL**

```sql
SELECT k.sku_code AS sku, k.binnings, CAST(k.cube_core_count AS INTEGER) AS cube_cores, k.hbm_capacity_bytes / 1073741824 AS hbm_gib FROM v_sku k WHERE k.sku_code = 'Ascend950PR_9579'
```

**答案**

| sku | binnings | cube_cores | hbm_gib |
| --- | --- | --- | --- |
| Ascend950PR_9579 | 950pr-cube28+950pr-mem128 | 28 | 128 |

**要点**：规格型号在每条规格轴上归属一个档位，核数和内存容量分别从所属档位取。28 核的 SKU 也可以配 128 GB，核数档和内存档不是一一对应的。

## Q35　Ascend950PR_957b 和 Ascend950PR_9589 的规格有什么不同？

**属于**：规格型号对比

**查询命令**

```bash
python3 query.py compare --a Ascend950PR_957b --b Ascend950PR_9589 --metrics cube_core_count,hbm_capacity,hbm_bandwidth
```

**等价的 SQL**

```sql
SELECT k.code AS sku, b1.code AS core_tier, b2.code AS memory_tier FROM sku k JOIN sku_binning x1 ON x1.sku_id = k.sku_id JOIN binning b1 ON b1.binning_id = x1.binning_id AND b1.axis = 'ai_core' JOIN sku_binning x2 ON x2.sku_id = k.sku_id JOIN binning b2 ON b2.binning_id = x2.binning_id AND b2.axis = 'memory' WHERE k.code IN ('Ascend950PR_957b', 'Ascend950PR_9589') ORDER BY k.code
```

**答案**

| sku | core_tier | memory_tier |
| --- | --- | --- |
| Ascend950PR_957b | 950pr-cube28 | 950pr-mem112 |
| Ascend950PR_9589 | 950pr-cube32 | 950pr-mem128 |

**要点**：compare 比较规格型号时用的是按取值顺序解析后的规格（自己的读数、所属档位、型号）。两个 SKU 的差别只在归属的档位上：957b 是 28 核 + 112 GB，9589 是 32 核 + 128 GB。

## Q36　Ascend950PR_957e 这个 SoC 版本是多少核？

**属于**：未登记的规格型号按编号规则解析

**查询命令**

```bash
python3 query.py specs --sku Ascend950PR_957e --metric cube_core_count
```

**等价的 SQL**

```sql
SELECT rule_code, segment, value, binning_code FROM v_sku_code_rule WHERE rule_code = '950pr-suffix' ORDER BY value
```

**答案**

| rule_code | segment | value | binning_code |
| --- | --- | --- | --- |
| 950pr-suffix | core | 0 | 950pr-cube4 |
| 950pr-suffix | core | 7 | 950pr-cube28 |
| 950pr-suffix | core | 8 | 950pr-cube32 |
| 950pr-suffix | core | 9 | 950pr-cube36 |

**要点**：没登记的 SoC 版本号按编号规则解析：95 后面第一位是核数档位（7 对应 28 核、8 对应 32 核、9 对应 36 核、0 对应 4 核）。这是推断，结果里带 partial 并提示用 npu-smi info -t soc_version 核实设备；内存档无法从编号确定。

## Q37　昇腾 910_93 系列一个封装里有几个 Die？每个 Die 多少核、多少内存？

**属于**：A3 双 Die

**查询命令**

```bash
python3 query.py specs --sku Ascend910_9391 --metric cube_core_count,hbm_capacity
```

**等价的 SQL**

```sql
SELECT metric_code AS metric, display FROM v_spec WHERE subject = 'Ascend910_93' AND subject_kind = 'product' AND metric_code IN ('ai_die_count', 'device_scope')
```

**答案**

| metric | display |
| --- | --- |
| ai_die_count | 2 |
| device_scope | die |

**要点**：A3 一个封装里有两个 Die，每个 Die 是独立的逻辑设备，核数和内存按每个 Die 计（条件 per_die）。950 也是两个 AI Die 合封，但统一访存、是一个设备（device_scope 为 package），核数按整个封装计。

## Q38　SoC 版本号 Ascend950PR_9589、Ascend950DT_95A1 是怎么编号的？

**属于**：编号规则

**查询命令**

```bash
python3 query.py identity --arch A5
```

**等价的 SQL**

```sql
SELECT r.code AS rule, ps.code AS series, r.pattern, r.evidence FROM sku_code_rule r JOIN product_series ps ON ps.series_id = r.series_id ORDER BY r.code
```

**答案**

| rule | series | pattern | evidence |
| --- | --- | --- | --- |
| 950dt-suffix | atlas-a5-training | ^Ascend950DT_95(?P<core>[0-9A-Za-z])[0-9A-Za-z]$ | partial |
| 950pr-suffix | atlas-a5-inference | ^Ascend950PR_95(?P<core>[0-9A-Za-z])[0-9A-Za-z]$ | partial |
| a2-suffix | atlas-a2 | ^Ascend910B(?P<core>[1-4])(?P<variant>C\|-1)?$ | partial |
| a3-suffix | atlas-a3 | ^Ascend910_93(?P<core>[0-9])[0-9A-Za-z]$ | partial |

**要点**：编号规则从编译器目标表归纳，厂商没有公开编号规范，证据等级为 partial。950 的 95、A3 的 93 是代际位，其后一位是核数档位，末位是子型号位；A2 的 Ascend910B 后一位是核数档位（1、2 为 24 核，3、4 为 20 核）。子型号位和内存容量的对应关系没有公开来源，规则不解析内存档。

## Q39　昇腾 950DT 有哪些内存档位？

**属于**：按型号查内存档位

**查询命令**

```bash
python3 query.py specs --product Ascend950DT --metric hbm_capacity
```

**等价的 SQL**

```sql
SELECT binning_code, basis FROM v_product_binning WHERE product_code = 'Ascend950DT' ORDER BY binning_code
```

**答案**

| binning_code | basis |
| --- | --- |
| 950dt-cube28 | sku |
| 950dt-cube32 | sku |
| 950dt-cube36 | sku |
| 950dt-cube8 | sku |
| 950dt-mem126 | sku |
| 950dt-mem144 | sku |
| 950dt-mem16 | sku |
| 950dt-mem24 | sku |
| 950dt-mem56 | sku |
| 950dt-mem64 | sku |
| 950dt-mem84 | sku |
| 950dt-mem96 | sku |

**要点**：型号适用哪些档位看 v_product_binning：basis 为 sku 表示它的规格型号已登记归属。950DT 全部 8 个内存档（含白皮书 144/96 GiB 及 CANN 9.2.2 细分档位）均已通过 CANN 9.2.2 platform_config 与 Ascend950DT_9582 实机回读完成 SKU 归属登记。

## Q40　Ascend910B4 和 Ascend910B3 的内存容量分别是多少？

**属于**：同一系列不同型号的内存档

**查询命令**

```bash
python3 query.py specs --product Ascend910B4 --metric hbm_capacity
```

**等价的 SQL**

```sql
SELECT p.code AS product, pb.binning_code, pb.basis FROM v_product_binning pb JOIN product p ON p.code = pb.product_code JOIN binning b ON b.code = pb.binning_code WHERE b.axis = 'memory' ORDER BY p.code, pb.binning_code
```

**答案**

| product | binning_code | basis |
| --- | --- | --- |
| Ascend910B2 | a2-mem64 | sku |
| Ascend910B3 | a2-mem64 | sku |
| Ascend910B4 | a2-mem32 | sku |
| Ascend910_93 | a3-mem64 | sku |
| Ascend950DT | 950dt-mem126 | sku |
| Ascend950DT | 950dt-mem144 | sku |
| Ascend950DT | 950dt-mem16 | sku |
| Ascend950DT | 950dt-mem24 | sku |
| Ascend950DT | 950dt-mem56 | sku |
| Ascend950DT | 950dt-mem64 | sku |
| Ascend950DT | 950dt-mem84 | sku |
| Ascend950DT | 950dt-mem96 | sku |
| Ascend950PR | 950pr-mem112 | sku |
| Ascend950PR | 950pr-mem128 | sku |
| Ascend950PR | 950pr-mem24 | sku |
| Ascend950PR | 950pr-mem84 | sku |
| Ascend950PR | 950pr-mem96 | sku |

**要点**：同一个系列里的不同型号可以归属不同的内存档：Ascend910B2、Ascend910B3 是 64 GB，Ascend910B4 是 32 GB。

## Q41　规格分档里哪些取值不是官方直接给出的？

**属于**：证据等级

**查询命令**

```bash
python3 query.py specs --evidence partial --kind binning
```

**等价的 SQL**

```sql
SELECT spec_key, display, value_kind, source_key FROM v_spec WHERE evidence = 'partial' AND subject_kind = 'binning' ORDER BY spec_key
```

**答案**

| spec_key | display | value_kind | source_key |
| --- | --- | --- | --- |
| 950dt-mem126-hbm-capacity | 126 GiB | declared | cann922-platform-config-950 |
| 950dt-mem16-hbm-capacity | 16 GiB | declared | cann922-platform-config-950 |
| 950dt-mem24-hbm-capacity | 24 GiB | declared | cann922-platform-config-950 |
| 950dt-mem56-hbm-capacity | 56 GiB | declared | cann922-platform-config-950 |
| 950dt-mem64-hbm-capacity | 64 GiB | declared | cann922-platform-config-950 |
| 950dt-mem84-hbm-capacity | 84 GiB | declared | cann922-platform-config-950 |
| 950pr-mem112-hbm-bandwidth | 1.4 TB/s | declared | whitepaper-ascend950 |
| 950pr-mem112-l2-cache-capacity | 112 MiB | declared | whitepaper-ascend950 |
| 950pr-mem128-hbm-bandwidth | 1.6 TB/s | declared | whitepaper-ascend950 |
| 950pr-mem128-l2-cache-capacity | 128 MiB | declared | whitepaper-ascend950 |
| 950pr-mem24-hbm-capacity | 24 GiB | declared | cann922-platform-config-950 |
| 950pr-mem24-l2-cache-capacity | 16 MiB | declared | cann922-platform-config-950 |
| 950pr-mem84-hbm-capacity | 84 GiB | measured | card-950-mixed-die |
| 950pr-mem96-hbm-capacity | 96 GiB | declared | cann922-platform-config-950 |
| 950pr-mem96-l2-cache-capacity | 96 MiB | declared | cann922-platform-config-950 |
| a2-mem32-hbm-capacity | 32 GiB | declared | card-910b-target |
| a2-mem64-hbm-capacity | 64 GiB | declared | card-910b-target |
| a3-mem64-hbm-capacity | 64 GiB | declared | card-a3-die-memory |

**要点**：白皮书未写明对应关系的 950PR 带宽/L2 归档、CANN 9.2.2 platform_config 补齐的 950DT/950PR 细分内存档及社区知识卡来源（A2/A3/950PR 84G）按约定标为 partial。

## Q42　昇腾 950PR 和 950DT 的 L2 Cache 和内存带宽有什么区别？

**属于**：型号对比（含规格分档）

**查询命令**

```bash
python3 query.py compare --a Ascend950PR --b Ascend950DT --metrics l2_cache_capacity,hbm_bandwidth
```

**等价的 SQL**

```sql
SELECT p.code AS product, COALESCE(pb.basis, 'product') AS from_tier, v.metric_code, v.display, v.evidence FROM v_spec v JOIN product p ON (v.subject_kind = 'product' AND p.code = v.subject) OR (v.subject_kind = 'binning' AND p.code IN (SELECT x.product_code FROM v_product_binning x WHERE x.binning_code = v.binning_code)) LEFT JOIN v_product_binning pb ON pb.product_code = p.code AND pb.binning_code = v.binning_code WHERE p.code IN ('Ascend950PR', 'Ascend950DT') AND v.metric_code IN ('l2_cache_capacity', 'hbm_bandwidth') ORDER BY p.code, v.metric_code, v.binning_code
```

**答案**

| product | from_tier | metric_code | display | evidence |
| --- | --- | --- | --- | --- |
| Ascend950DT | product | hbm_bandwidth | 4 TB/s | verified |
| Ascend950DT | product | l2_cache_capacity | 128 MiB | verified |
| Ascend950PR | product | hbm_bandwidth | 1.1 TB/s | partial |
| Ascend950PR | sku | hbm_bandwidth | 1.4 TB/s | partial |
| Ascend950PR | sku | hbm_bandwidth | 1.6 TB/s | partial |
| Ascend950PR | sku | l2_cache_capacity | 112 MiB | partial |
| Ascend950PR | sku | l2_cache_capacity | 128 MiB | partial |
| Ascend950PR | sku | l2_cache_capacity | 16 MiB | partial |
| Ascend950PR | sku | l2_cache_capacity | 96 MiB | partial |

**要点**：比较型号时，单元格先列型号自身的取值（标“型号级”），再列各适用规格分档的取值并注明档位。950DT 型号级标称 L2 为 128 MiB（部分细分 SKU 为 112/32 MiB，查具体 SKU 用 specs --sku）；950PR 的 L2 随内存档为 128/112/96/16 MiB，标称带宽为 1.6 或 1.4 TB/s（partial），另有型号级社区实测值 1.1 TB/s。

## Q43　3510 上 FP32 的 Exp 指令在 RegBase 与 SIMT 下的核内每周期吞吐和单核微基准实测值各是多少？

**属于**：核内指令吞吐

**查询命令**

```bash
python3 query.py throughput --arch 3510 --op exp --dtype fp32
```

**等价的 SQL**

```sql
SELECT api_layer, api_name, throughput_display, issue_slots, issue_cycles, value_kind, evidence FROM v_instruction_throughput WHERE arch_code = '3510' AND op_name IN ('exp', 'expf') AND src_dtype = 'fp32' ORDER BY api_layer, value_kind
```

**答案**

| api_layer | api_name | throughput_display | issue_slots | issue_cycles | value_kind | evidence |
| --- | --- | --- | --- | --- | --- | --- |
| reg_api | Exp | 16 elements/cycle | 2 | 4 | declared | verified |
| reg_api | Exp | 0.4996 issue/cycle | 2 | 4 | measured | partial |
| simt_api | expf | 32 elements/cycle | 0 | 1 | declared | verified |

**要点**：instruction_throughput 统一收录 3510 核内每周期理论吞吐与单核稳态微基准（严格不含 GM/HBM 外存带宽）；RegBase Exp 理论为 4 拍双发（每拍 16 个 fp32 元素），单 AIV 实测 0.4996 issue/cycle 与之吻合。

## Q44　3510 上 Cube Mmad / MmadMx 在 FP8、FP4 MX 与 HF32 模式下每拍的矩阵并行度与 k0 分别是多少？

**属于**：数据类型与精度

**查询命令**

```bash
python3 query.py dtype --arch 3510 --unit CUBE --role compute
```

**等价的 SQL**

```sql
SELECT left_data_type, right_data_type, compute_mode, matrix_m, matrix_k, matrix_n, k0 FROM v_cube_mmad_spec WHERE arch_code = '3510' AND left_data_type IN ('fp8_e4m3fn_t', 'fp4x2_e2m1_t', 'hf32') AND left_data_type = COALESCE(CASE WHEN left_data_type = 'hf32' THEN 'hf32' ELSE right_data_type END, right_data_type) ORDER BY compute_mode, left_data_type
```

**答案**

| left_data_type | right_data_type | compute_mode | matrix_m | matrix_k | matrix_n | k0 |
| --- | --- | --- | --- | --- | --- | --- |
| hf32 | float | hf32 | 16 | 8 | 16 | 8 |
| fp4x2_e2m1_t | fp4x2_e2m1_t | mx | 16 | 64 | 16 | 64 |
| fp8_e4m3fn_t | fp8_e4m3fn_t | standard | 16 | 32 | 16 | 32 |

**要点**：Cube 矩阵乘规格已独立建模为 cube_mmad_spec（只读视图 v_cube_mmad_spec），显式区分 standard / hf32 / mx 三种计算模式；同时保留兼容视图 v_dtype_support 供 dtype 子命令跨角色查询。
