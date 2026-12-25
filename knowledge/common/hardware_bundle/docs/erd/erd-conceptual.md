# 昇腾 NPU 硬件模型 · 概念数据模型

<!-- 本文件由 scripts/render_erd_conceptual.py 根据 schema.sql 自动生成，请勿手工编辑 -->

共 **31** 个核心实体、**54** 条概念关系（其中 11 条由关联表折叠而成）。

> 读图说明：实线（`--`）表示直接主外键关系，虚线（`..`）表示由关联表折叠而成的多对多/映射关系；完整 47 张物理表与字段见 [物理实体关系图](erd-physical.md)。

```mermaid
erDiagram
    npu_arch {
        string entity "NPU 架构（规格）"
        string example "1001、2201、3510"
    }
    product_series {
        string entity "产品系列（规格）"
        string example "atlas-a2、atlas-a3"
    }
    product {
        string entity "芯片型号（规格）"
        string example "Ascend910B1 / Ascend310P1"
    }
    sku {
        string entity "规格型号（规格）"
        string example "Ascend950PR_957b"
    }
    binning {
        string entity "规格分档（规格）"
        string example "950pr-cube28 / 950pr-cube32"
    }
    sku_code_rule {
        string entity "编号规则（规格）"
        string example "950pr-suffix"
    }
    component {
        string entity "组件（组件）"
        string example "AIC、AIV、UB、L0C"
    }
    unit_dimension {
        string entity "量纲（量纲）"
        string example "data_size、time"
    }
    unit {
        string entity "单位（量纲）"
        string example "GB、KB、B/cycle"
    }
    metric {
        string entity "指标（量纲）"
        string example "capacity、alignment"
    }
    condition {
        string entity "条件（特性）"
        string example "per_aic、per_aiv"
    }
    data_type {
        string entity "数据类型（量纲）"
        string example "int8_t、bfloat16_t"
    }
    pipeline {
        string entity "流水线（组件）"
        string example "PIPE_MTE1、MTE3"
    }
    component_spec {
        string entity "组件规格（规格）"
        string example "3510-ub-capacity=256KB"
    }
    product_spec {
        string entity "型号规格（规格）"
        string example "950PR ai_die_count=2"
    }
    binning_spec {
        string entity "分档规格（规格）"
        string example "950pr-mem128=128GB"
    }
    sku_spec {
        string entity "SKU 规格（规格）"
        string example "Ascend950DT_9582 主频"
    }
    instruction_queue {
        string entity "指令队列（组件）"
        string example "AIC·MTE1 深度=8"
    }
    instruction_throughput {
        string entity "核内指令吞吐（组件）"
        string example "Exp fp32=16 elem/cycle"
    }
    arch_dtype {
        string entity "架构类型支持（特性）"
        string example "3510 支持 fp8/fp4"
    }
    unit_dtype {
        string entity "单元类型能力（特性）"
        string example "VECTOR 支持 bf16"
    }
    unit_dtype_conversion {
        string entity "随路量化转换（特性）"
        string example "FIXPIPE int32→half"
    }
    cube_mmad_spec {
        string entity "Cube 矩阵乘规格（特性）"
        string example "half×half 16×16×16"
    }
    dtype_relative_perf {
        string entity "类型相对算力（特性）"
        string example "FP8=2x FP16"
    }
    data_path {
        string entity "数据通路（组件）"
        string example "3510-L1-TO-UB / 3510-UB-TO-L1"
    }
    hardware_constraint {
        string entity "硬件约束（特性）"
        string example "3510-align-ub"
    }
    constraint_category {
        string entity "约束分类（特性）"
        string example "内存访问、算子使用"
    }
    feature {
        string entity "特性（特性）"
        string example "simt_programming"
    }
    arch_change {
        string entity "架构迁移指引（特性）"
        string example "2201→3510"
    }
    doc_conflict {
        string entity "文档分歧（证据）"
        string example "UB 容量口径分歧"
    }
    source_document {
        string entity "来源文档（证据）"
        string example "devkit-arch-3510"
    }
    npu_arch ||--o{ product_series : "包含系列"
    product_series ||--o{ product : "包含型号"
    product ||--o{ sku : "包含规格型号"
    product_series ||--o{ binning : "派生分档"
    product_series ||--o{ sku_code_rule : "编号规则"
    sku_code_rule ||..o{ binning : "位段对应档位（折叠关联）"
    sku }o..o{ binning : "分档归属（折叠关联）"
    npu_arch ||--o{ component : "包含组件"
    component ||--o{ component : "父子组成"
    component }o..o{ component : "组件间关系（折叠关联）"
    unit_dimension ||--o{ unit : "包含单位"
    unit_dimension ||--o{ metric : "度量量纲"
    unit ||--o{ condition : "区间单位"
    data_type ||--o{ condition : "涉及类型"
    component ||--o{ component_spec : "组件级规格"
    product ||--o{ product_spec : "型号级规格"
    binning ||--o{ binning_spec : "分档级规格"
    sku ||--o{ sku_spec : "SKU 读数"
    component ||--o{ sku_spec : "SKU 组件实测"
    metric ||--o{ component_spec : "度量指标"
    metric ||--o{ product_spec : "度量指标"
    metric ||--o{ binning_spec : "度量指标"
    metric ||--o{ sku_spec : "度量指标"
    unit ||--o{ component_spec : "数值单位"
    component_spec }o..o{ condition : "生效条件（折叠关联）"
    product_spec }o..o{ condition : "生效条件（折叠关联）"
    binning_spec }o..o{ condition : "生效条件（折叠关联）"
    sku_spec }o..o{ condition : "生效条件（折叠关联）"
    component ||--o{ instruction_queue : "所在核 / 执行单元"
    pipeline ||--o{ instruction_queue : "发射流水"
    component ||--o{ instruction_throughput : "核内执行单元吞吐"
    npu_arch ||--o{ arch_dtype : "语言级类型支持"
    data_type ||--o{ arch_dtype : "数据类型"
    component ||--o{ unit_dtype : "单操作数类型能力"
    data_type ||--o{ unit_dtype : "数据类型"
    component ||--o{ unit_dtype_conversion : "随路量化单元"
    data_type ||--o{ unit_dtype_conversion : "源 / 目的类型"
    component ||--o{ cube_mmad_spec : "Cube 矩阵乘单元"
    data_type ||--o{ cube_mmad_spec : "左 / 右操作数类型"
    component ||--o{ dtype_relative_perf : "相对算力单元"
    data_type ||--o{ dtype_relative_perf : "类型 / 基准类型"
    component ||--o{ data_path : "源 / 经由 / 目的"
    pipeline ||--o{ data_path : "搬运流水"
    data_path }o..o{ condition : "生效条件（折叠关联）"
    constraint_category ||--o{ hardware_constraint : "约束分类"
    hardware_constraint }o..o{ component : "涉及组件（折叠关联）"
    hardware_constraint }o..o{ condition : "生效条件（折叠关联）"
    feature ||--o{ hardware_constraint : "关联特性"
    data_path ||--o{ hardware_constraint : "关联通路"
    component_spec ||--o{ hardware_constraint : "关联组件规格"
    npu_arch }o..o{ feature : "特性支持（折叠关联）"
    npu_arch ||--o{ arch_change : "变更前 / 后"
    source_document ||--o{ doc_conflict : "来源甲 / 乙"
    component_spec ||--o{ doc_conflict : "保留取值"
```

## 实体分类一览

| 分类 | 编码 | 实体（表名与数据示例） |
| --- | --- | --- |
| 规格 | `spec` | `npu_arch` NPU 架构（1001、2201、3510）；`product_series` 产品系列（atlas-a2、atlas-a3）；`product` 芯片型号（Ascend910B1 / Ascend310P1）；`sku` 规格型号（Ascend950PR_957b）；`binning` 规格分档（950pr-cube28 / 950pr-cube32）；`sku_code_rule` 编号规则（950pr-suffix）；`component_spec` 组件规格（3510-ub-capacity=256KB）；`product_spec` 型号规格（950PR ai_die_count=2）；`binning_spec` 分档规格（950pr-mem128=128GB）；`sku_spec` SKU 规格（Ascend950DT_9582 主频） |
| 组件 | `comp` | `component` 组件（AIC、AIV、UB、L0C）；`pipeline` 流水线（PIPE_MTE1、MTE3）；`instruction_queue` 指令队列（AIC·MTE1 深度=8）；`instruction_throughput` 核内指令吞吐（Exp fp32=16 elem/cycle）；`data_path` 数据通路（3510-L1-TO-UB / 3510-UB-TO-L1） |
| 特性 | `feat` | `condition` 条件（per_aic、per_aiv）；`arch_dtype` 架构类型支持（3510 支持 fp8/fp4）；`unit_dtype` 单元类型能力（VECTOR 支持 bf16）；`unit_dtype_conversion` 随路量化转换（FIXPIPE int32→half）；`cube_mmad_spec` Cube 矩阵乘规格（half×half 16×16×16）；`dtype_relative_perf` 类型相对算力（FP8=2x FP16）；`hardware_constraint` 硬件约束（3510-align-ub）；`constraint_category` 约束分类（内存访问、算子使用）；`feature` 特性（simt_programming）；`arch_change` 架构迁移指引（2201→3510） |
| 量纲 | `unit` | `unit_dimension` 量纲（data_size、time）；`unit` 单位（GB、KB、B/cycle）；`metric` 指标（capacity、alignment）；`data_type` 数据类型（int8_t、bfloat16_t） |
| 证据 | `evid` | `doc_conflict` 文档分歧（UB 容量口径分歧）；`source_document` 来源文档（devkit-arch-3510） |

## 折叠与省略说明

- **已折叠的关联表（13 张）**：`sku_binning`（`sku` ↔ `binning`）、`sku_code_rule_segment`（`sku_code_rule` ↔ `binning`）、`component_spec_condition`（`component_spec` ↔ `condition`）、`product_spec_condition`（`product_spec` ↔ `condition`）、`binning_spec_condition`（`binning_spec` ↔ `condition`）、`sku_spec_condition`（`sku_spec` ↔ `condition`）、`data_path_condition`（`data_path` ↔ `condition`）、`constraint_component`（`hardware_constraint` ↔ `component`）、`constraint_condition`（`hardware_constraint` ↔ `condition`）、`arch_feature`（`npu_arch` ↔ `feature`）、`component_relation`（`component` ↔ `component`）、`constraint_api`（接口列表，未画连线）、`arch_change_api`（接口列表，未画连线）。
- **并入实体属性的表**：`component_type`。
- **构建期元数据表**：`schema_meta`、`data_dictionary`。
