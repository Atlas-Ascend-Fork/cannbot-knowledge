# 昇腾 NPU 硬件模型 · 物理实体关系图

<!-- 本文件由 scripts/render_erd.py 根据 schema.sql 自动生成，请勿手工编辑 -->

共 **47** 张表、**427** 个字段、**66** 条骨架外键关系、**24** 个只读视图。

> 读图说明：`PK` 表示主键，`FK` 表示外键；为保持图形清晰，各表对 `source_document` 的 27 处溯源引用与各事实表对 `npu_arch` 的 19 处架构归属引用在字段注释中以 `ref source_document` / `ref npu_arch` 标出，骨架连线保留 `product_series` 与 `component` 对 `npu_arch` 的关系。概念层视图见 [概念数据模型图](erd-conceptual.md)。

```mermaid
erDiagram
    source_document {
        INTEGER source_id PK
        TEXT source_key
        TEXT title
        TEXT publisher
        TEXT tier
        TEXT doc_kind
        TEXT repo "nullable"
        TEXT path "nullable"
        TEXT url "nullable"
        TEXT commit_hash "nullable"
        TEXT sha256 "nullable"
        INTEGER npu_arch_id FK "ref npu_arch; nullable"
        TEXT product_scope "nullable"
        TEXT retrieved_at
        TEXT notes "nullable"
    }
    binning {
        INTEGER binning_id PK
        TEXT code
        INTEGER series_id FK
        TEXT axis
        TEXT name
        TEXT description "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    npu_arch {
        INTEGER npu_arch_id PK
        TEXT code
        TEXT name
        TEXT dav_code "nullable"
        TEXT enum_name "nullable"
        TEXT core_mode
        TEXT vector_arch "nullable"
        TEXT description "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    product {
        INTEGER product_id PK
        TEXT code
        INTEGER series_id FK
        TEXT unified_call_name "nullable"
        TEXT enum_name "nullable"
        TEXT positioning "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    product_series {
        INTEGER series_id PK
        TEXT code
        TEXT name
        INTEGER npu_arch_id FK
        TEXT soc_version "nullable"
        TEXT doc_label "nullable"
        TEXT workload "nullable"
        TEXT positioning "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    sku {
        INTEGER sku_id PK
        TEXT code
        INTEGER product_id FK
        TEXT form "nullable"
        TEXT platform_config_sha "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    sku_binning {
        INTEGER sku_id PK,FK
        INTEGER binning_id PK,FK
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    sku_code_rule {
        INTEGER rule_id PK
        TEXT code
        INTEGER series_id FK
        TEXT pattern
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    sku_code_rule_segment {
        INTEGER rule_id PK,FK
        TEXT segment PK
        TEXT value PK
        INTEGER binning_id FK "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    component {
        INTEGER component_id PK
        INTEGER npu_arch_id FK
        INTEGER component_type_id FK
        INTEGER parent_id FK "nullable"
        TEXT node_key
        TEXT name
        INTEGER instance_count "nullable"
        INTEGER is_logical
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    component_relation {
        INTEGER relation_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER src_component_id FK
        TEXT relation_type
        INTEGER dst_component_id FK
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    component_type {
        INTEGER component_type_id PK
        TEXT code
        TEXT name
        TEXT category
        TEXT description
    }
    condition {
        INTEGER condition_id PK
        TEXT code
        TEXT name
        TEXT condition_type
        TEXT description
        REAL min_value "nullable"
        REAL max_value "nullable"
        INTEGER unit_id FK "nullable"
        INTEGER data_type_id FK "nullable"
    }
    data_type {
        INTEGER data_type_id PK
        TEXT code
        TEXT name
        TEXT category
        INTEGER bit_width "nullable"
        INTEGER element_bytes "nullable"
        INTEGER lanes "nullable"
        INTEGER exponent_bits "nullable"
        INTEGER mantissa_bits "nullable"
        TEXT shorthand "nullable"
        TEXT description "nullable"
    }
    metric {
        INTEGER metric_id PK
        TEXT code
        TEXT name
        INTEGER unit_dimension_id FK "nullable"
        TEXT description
        TEXT runtime_query "nullable"
        TEXT value_type
    }
    pipeline {
        INTEGER pipeline_id PK
        TEXT code
        TEXT name
        TEXT description
    }
    unit {
        INTEGER unit_id PK
        TEXT code
        TEXT name
        INTEGER unit_dimension_id FK
        REAL scale_to_base "nullable"
        INTEGER is_base
        TEXT aliases "nullable"
    }
    unit_dimension {
        INTEGER unit_dimension_id PK
        TEXT code
        TEXT name
        TEXT description
    }
    arch_dtype {
        INTEGER arch_dtype_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER data_type_id FK
        TEXT support
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    binning_spec {
        INTEGER spec_id PK
        TEXT spec_key
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER binning_id FK
        INTEGER metric_id FK
        REAL value_numeric "nullable"
        TEXT value_text "nullable"
        TEXT value_kind
        TEXT bound "nullable"
        INTEGER unit_id FK "nullable"
        TEXT derivation "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_table "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    binning_spec_condition {
        INTEGER spec_id PK,FK
        INTEGER condition_id PK,FK
    }
    component_spec {
        INTEGER spec_id PK
        TEXT spec_key
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER component_id FK
        INTEGER metric_id FK
        REAL value_numeric "nullable"
        TEXT value_text "nullable"
        TEXT value_kind
        TEXT bound "nullable"
        INTEGER unit_id FK "nullable"
        TEXT symbol "nullable"
        TEXT symbol_expr "nullable"
        TEXT derivation "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_table "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    component_spec_condition {
        INTEGER spec_id PK,FK
        INTEGER condition_id PK,FK
    }
    cube_mmad_spec {
        INTEGER mmad_spec_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER component_id FK
        INTEGER left_data_type_id FK
        INTEGER right_data_type_id FK
        TEXT compute_mode
        TEXT support
        INTEGER matrix_m
        INTEGER matrix_k
        INTEGER matrix_n
        INTEGER k0
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    dtype_relative_perf {
        INTEGER relative_perf_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER component_id FK
        INTEGER data_type_id FK
        TEXT compute_mode
        INTEGER baseline_data_type_id FK
        TEXT relative_kind
        REAL relative_value
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    instruction_queue {
        INTEGER queue_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER core_component_id FK
        INTEGER component_id FK
        INTEGER pipeline_id FK
        INTEGER depth "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    instruction_throughput {
        INTEGER throughput_id PK
        TEXT throughput_key
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER component_id FK
        TEXT exec_model
        TEXT api_layer
        TEXT op_name
        TEXT api_name
        TEXT src_dtype
        TEXT dst_dtype
        TEXT sub_pipeline
        TEXT hw_instruction "nullable"
        REAL throughput
        TEXT rate_unit
        INTEGER issue_slots
        REAL issue_cycles
        TEXT value_kind
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    product_spec {
        INTEGER spec_id PK
        TEXT spec_key
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER product_id FK
        INTEGER metric_id FK
        REAL value_numeric "nullable"
        TEXT value_text "nullable"
        TEXT value_kind
        TEXT bound "nullable"
        INTEGER unit_id FK "nullable"
        TEXT derivation "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_table "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    product_spec_condition {
        INTEGER spec_id PK,FK
        INTEGER condition_id PK,FK
    }
    sku_spec {
        INTEGER spec_id PK
        TEXT spec_key
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER sku_id FK
        INTEGER component_id FK "nullable"
        INTEGER metric_id FK
        REAL value_numeric "nullable"
        TEXT value_text "nullable"
        TEXT value_kind
        TEXT bound "nullable"
        INTEGER unit_id FK "nullable"
        TEXT derivation "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_table "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    sku_spec_condition {
        INTEGER spec_id PK,FK
        INTEGER condition_id PK,FK
    }
    unit_dtype {
        INTEGER unit_dtype_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER component_id FK
        INTEGER data_type_id FK
        TEXT capability
        TEXT support
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    unit_dtype_conversion {
        INTEGER conversion_id PK
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER component_id FK
        INTEGER src_data_type_id FK
        INTEGER dst_data_type_id FK
        TEXT conversion_kind
        TEXT support
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    data_path {
        INTEGER data_path_id PK
        TEXT path_key
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER src_component_id FK
        INTEGER via_component_id FK "nullable"
        INTEGER dst_component_id FK
        TEXT path_kind
        INTEGER pipeline_id FK "nullable"
        TEXT link_type "nullable"
        TEXT direction
        TEXT status
        REAL bandwidth "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    data_path_condition {
        INTEGER data_path_id PK,FK
        INTEGER condition_id PK,FK
    }
    constraint_api {
        INTEGER constraint_id PK,FK
        TEXT api_symbol PK
        TEXT impact
        TEXT note "nullable"
    }
    constraint_category {
        INTEGER category_id PK
        TEXT code
        TEXT name
        TEXT description
    }
    constraint_component {
        INTEGER constraint_id PK,FK
        INTEGER component_id PK,FK
        TEXT role
    }
    constraint_condition {
        INTEGER constraint_id PK,FK
        INTEGER condition_id PK,FK
    }
    hardware_constraint {
        INTEGER constraint_id PK
        TEXT code
        INTEGER npu_arch_id FK "ref npu_arch"
        INTEGER category_id FK
        TEXT category_label "nullable"
        TEXT title
        TEXT statement
        TEXT recommendation "nullable"
        TEXT nature
        TEXT severity
        TEXT feature_code FK "nullable"
        INTEGER data_path_id FK "nullable"
        INTEGER related_spec_id FK "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT source_quote "nullable"
        TEXT notes "nullable"
    }
    arch_feature {
        INTEGER npu_arch_id PK,FK "ref npu_arch"
        TEXT feature_code PK,FK
        TEXT support
        TEXT product_scope "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    feature {
        TEXT code PK
        TEXT name
        TEXT description
    }
    arch_change {
        INTEGER change_id PK
        TEXT change_key
        INTEGER from_arch_id FK "ref npu_arch"
        INTEGER to_arch_id FK "ref npu_arch"
        TEXT area
        INTEGER seq
        TEXT change
        TEXT impact "nullable"
        TEXT related_feature_code "nullable"
        TEXT related_path_key "nullable"
        TEXT related_constraint_code "nullable"
        TEXT evidence
        INTEGER source_id FK "ref source_document"
        INTEGER source_line "nullable"
        TEXT notes "nullable"
    }
    arch_change_api {
        INTEGER change_id PK,FK
        TEXT api_symbol PK
    }
    doc_conflict {
        INTEGER conflict_id PK
        TEXT code
        INTEGER npu_arch_id FK "ref npu_arch; nullable"
        TEXT topic
        TEXT statement_a
        INTEGER source_a_id FK "ref source_document"
        INTEGER line_a "nullable"
        TEXT statement_b
        INTEGER source_b_id FK "ref source_document"
        INTEGER line_b "nullable"
        TEXT resolution
        INTEGER related_spec_id FK "nullable"
        TEXT notes "nullable"
    }
    data_dictionary {
        TEXT table_name PK
        TEXT domain
        TEXT column_name PK
        INTEGER ordinal
        TEXT comment
    }
    schema_meta {
        TEXT key PK
        TEXT value "nullable"
    }
    arch_change ||--o{ arch_change_api : "change_id"
    binning ||--o{ binning_spec : "binning_id"
    binning ||--o{ sku_binning : "binning_id"
    binning |o--o{ sku_code_rule_segment : "binning_id"
    binning_spec ||--o{ binning_spec_condition : "spec_id"
    component ||--o{ component_relation : "src_component_id, dst_component_id"
    component ||--o{ component_spec : "component_id"
    component ||--o{ constraint_component : "component_id"
    component ||--o{ cube_mmad_spec : "component_id"
    component ||--o{ data_path : "src_component_id, via_component_id, dst_component_id"
    component ||--o{ dtype_relative_perf : "component_id"
    component ||--o{ instruction_queue : "core_component_id, component_id"
    component ||--o{ instruction_throughput : "component_id"
    component |o--o{ sku_spec : "component_id"
    component ||--o{ unit_dtype : "component_id"
    component ||--o{ unit_dtype_conversion : "component_id"
    component_spec ||--o{ component_spec_condition : "spec_id"
    component_spec |o--o{ doc_conflict : "related_spec_id"
    component_spec |o--o{ hardware_constraint : "related_spec_id"
    component_type ||--o{ component : "component_type_id"
    condition ||--o{ binning_spec_condition : "condition_id"
    condition ||--o{ component_spec_condition : "condition_id"
    condition ||--o{ constraint_condition : "condition_id"
    condition ||--o{ data_path_condition : "condition_id"
    condition ||--o{ product_spec_condition : "condition_id"
    condition ||--o{ sku_spec_condition : "condition_id"
    constraint_category ||--o{ hardware_constraint : "category_id"
    data_path ||--o{ data_path_condition : "data_path_id"
    data_path |o--o{ hardware_constraint : "data_path_id"
    data_type ||--o{ arch_dtype : "data_type_id"
    data_type |o--o{ condition : "data_type_id"
    data_type ||--o{ cube_mmad_spec : "left_data_type_id, right_data_type_id"
    data_type ||--o{ dtype_relative_perf : "data_type_id, baseline_data_type_id"
    data_type ||--o{ unit_dtype : "data_type_id"
    data_type ||--o{ unit_dtype_conversion : "src_data_type_id, dst_data_type_id"
    feature ||--o{ arch_feature : "feature_code"
    feature |o--o{ hardware_constraint : "feature_code"
    hardware_constraint ||--o{ constraint_api : "constraint_id"
    hardware_constraint ||--o{ constraint_component : "constraint_id"
    hardware_constraint ||--o{ constraint_condition : "constraint_id"
    metric ||--o{ binning_spec : "metric_id"
    metric ||--o{ component_spec : "metric_id"
    metric ||--o{ product_spec : "metric_id"
    metric ||--o{ sku_spec : "metric_id"
    npu_arch ||--o{ component : "npu_arch_id"
    npu_arch ||--o{ product_series : "npu_arch_id"
    pipeline |o--o{ data_path : "pipeline_id"
    pipeline ||--o{ instruction_queue : "pipeline_id"
    product ||--o{ product_spec : "product_id"
    product ||--o{ sku : "product_id"
    product_series ||--o{ binning : "series_id"
    product_series ||--o{ product : "series_id"
    product_series ||--o{ sku_code_rule : "series_id"
    product_spec ||--o{ product_spec_condition : "spec_id"
    sku ||--o{ sku_binning : "sku_id"
    sku ||--o{ sku_spec : "sku_id"
    sku_code_rule ||--o{ sku_code_rule_segment : "rule_id"
    sku_spec ||--o{ sku_spec_condition : "spec_id"
    unit |o--o{ binning_spec : "unit_id"
    unit |o--o{ component_spec : "unit_id"
    unit |o--o{ condition : "unit_id"
    unit |o--o{ product_spec : "unit_id"
    unit |o--o{ sku_spec : "unit_id"
    unit_dimension |o--o{ metric : "unit_dimension_id"
    unit_dimension ||--o{ unit : "unit_dimension_id"
    component |o--o{ component : "parent_id"
```

## 领域分组

| 领域 | 编码 | 数据表 |
| --- | --- | --- |
| 来源 | `provenance` | `source_document` |
| 身份 | `identity` | `binning`、`npu_arch`、`product`、`product_series`、`sku`、`sku_binning`、`sku_code_rule`、`sku_code_rule_segment` |
| 拓扑 | `topology` | `component`、`component_relation`、`component_type` |
| 词表 | `vocabulary` | `condition`、`data_type`、`metric`、`pipeline`、`unit`、`unit_dimension` |
| 规格 | `spec` | `arch_dtype`、`binning_spec`、`binning_spec_condition`、`component_spec`、`component_spec_condition`、`cube_mmad_spec`、`dtype_relative_perf`、`instruction_queue`、`instruction_throughput`、`product_spec`、`product_spec_condition`、`sku_spec`、`sku_spec_condition`、`unit_dtype`、`unit_dtype_conversion` |
| 通路 | `path` | `data_path`、`data_path_condition` |
| 约束 | `constraint` | `constraint_api`、`constraint_category`、`constraint_component`、`constraint_condition`、`hardware_constraint` |
| 特性 | `feature` | `arch_feature`、`feature` |
| 变更 | `change` | `arch_change`、`arch_change_api` |
| 分歧 | `caveat` | `doc_conflict` |
| 元数据 | `meta` | `data_dictionary`、`schema_meta` |

## 只读视图（查询时优先使用）

| 视图 | 说明 |
| --- | --- |
| `v_arch` | 架构总览，每个架构一行（有哪些系列和型号、覆盖了多少事实） |
| `v_product_binning` | 某个芯片型号适用哪些规格分档 |
| `v_product` | 芯片型号及其所属系列、架构 |
| `v_sku` | 规格型号、归属的规格分档及整芯片关键参数 |
| `v_binning` | 规格分档一览，每个档位一行：所属系列与型号、这条轴上的关键参数、归属的 SKU |
| `v_sku_code_rule` | SoC 版本号的编号规则，每个位段取值一行：规则属于哪个系列、这个取值对应哪个规格分档（binning_code 为空表示登记了这个取值，但它不带来新的档位） |
| `v_component` | 组件树，每个节点一行 |
| `v_spec` | 规格统一只读视图（联合 component_spec、product_spec、binning_spec、sku_spec 四张窄表） |
| `v_queue_depth` | 各核的指令队列深度 |
| `v_instruction_throughput` | 核内指令理论吞吐与单核发射微基准视图 |
| `v_arch_dtype` | 各架构语言层面内置数据类型支持视图 |
| `v_unit_dtype` | 各执行单元单操作数类型能力视图（compute / load / store / channel_merge / channel_split） |
| `v_unit_dtype_conversion` | 各单元随路量化与反量化支持视图（src_data_type -> dst_data_type） |
| `v_cube_mmad_spec` | Cube 矩阵乘（Mmad / MmadMx）操作数与每拍并行度视图 |
| `v_dtype_relative_perf` | 数据类型与计算模式相对算力比例视图 |
| `v_dtype_support` | 数据类型支持统一兼容视图（联合五张规范化类型窄表） |
| `v_data_path` | 数据通路清单 |
| `v_constraint` | 约束清单，已汇总涉及的组件、生效条件和受影响的接口 |
| `v_component_constraint` | 按组件列出约束，回答“用这个存储单元要注意什么” |
| `v_feature` | 各架构的特性支持情况，一行一个“架构 + 特性” |
| `v_change` | 架构变更清单，已汇总受影响的接口 |
| `v_conflict` | 文档分歧登记 |
| `v_coverage` | 每个架构在各领域登记了多少条事实 |
| `v_source` | 来源清单及每份来源支撑了多少条事实 |
