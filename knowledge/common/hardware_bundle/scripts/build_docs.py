#!/usr/bin/env python3
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""由模式注释和问题集生成文档：

    docs/table-dictionary.md                        表与字段字典，内容来自 schema.sql 的注释
    docs/question-bank.md                           典型问题、查法与答案，内容来自 tests/questions.json
    docs/sources.md                                 来源清单，内容来自数据库里的来源登记
    skills/asc-harness-query-find-hardware-facts/references/command-cookbook.md
                                                    Skill 随包的命令与 SQL 速查
    skills/asc-harness-query-find-hardware-facts/references/database-reference.md
                                                    Skill 随包的视图、表、字段、键与关系参考

    python3 scripts/build_docs.py                   # 生成全部五份
    python3 scripts/build_docs.py --check           # 只检查生成物是否最新，过期时退出码为 1
    python3 scripts/build_docs.py --db path.sqlite3 # 用指定数据库，不临时构建

这些都是生成物，不要手工修改。改了 schema.sql 的注释、数据或 tests/questions.json 之后重新运行。
只用 Python 标准库，兼容 Python 3.10+。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import build_db as loader  # noqa: E402

SKILL_NAME = "asc-harness-query-find-hardware-facts"


def skill_directory():
    """同仓同目录维护的原子查询 Skill：hardware_bundle/skills/<skill>。"""
    folder = MODULE_ROOT / "skills" / SKILL_NAME
    return folder if folder.is_dir() else None


def targets():
    base = {
        "dictionary": Path("docs") / "table-dictionary.md",
        "questions": Path("docs") / "question-bank.md",
        "sources": Path("docs") / "sources.md",
    }
    skill = skill_directory()
    if skill is None:
        return base
    references = skill / "references"
    base["cookbook"] = Path(os.path.relpath(references / "command-cookbook.md", MODULE_ROOT))
    base["reference"] = Path(os.path.relpath(references / "database-reference.md", MODULE_ROOT))
    return base


DOMAIN_ORDER = [
    "provenance",
    "identity",
    "topology",
    "vocabulary",
    "spec",
    "path",
    "constraint",
    "feature",
    "change",
    "caveat",
    "meta",
]
DOMAIN_LABEL = {
    "provenance": "来源",
    "identity": "身份",
    "topology": "拓扑",
    "vocabulary": "词表",
    "spec": "规格",
    "path": "通路",
    "constraint": "约束",
    "feature": "特性",
    "change": "变更",
    "caveat": "分歧",
    "meta": "元数据",
}
DATA_DIRECTORY = {
    "provenance": "provenance",
    "identity": "identity",
    "topology": "topology",
    "vocabulary": "vocabulary",
    "spec": "spec",
    "path": "path",
    "constraint": "constraint",
    "feature": "feature",
    "change": "change",
    "caveat": "caveat",
    "meta": None,
}

SOURCE_COLUMNS = (
    "source_key",
    "title",
    "publisher",
    "tier",
    "doc_kind",
    "repo",
    "path",
    "url",
    "commit_hash",
    "sha256",
    "arch_code",
    "product_scope",
    "fact_count",
)

CONVENTIONS = [
    "主键都是整数，对外稳定、可读的标识是各表的 `code`、`node_key`、`spec_key`、`throughput_key`、`path_key` 等字段。写 SQL 时用这些字段筛选和连接。",
    "每张事实表都有 `evidence`、`source_id`、`source_line` 三列，说明模型对这一行的采信程度和出处。",
    "数值一律换算成规范单位（字节、字节/拍、字节/秒、赫兹、次/秒、个、次/拍）；`value_text`、`source_quote` 保留原文写法。",
    "`*_condition` 关联表表示“在这几个条件同时成立时”，多枚条件之间是与的关系。没有挂条件的行表示无条件成立，或在默认配置下成立。",
    "查不到不等于零。某个架构没有某个组件时不写 0 值规格，而是不建这个组件，或把通路记为 `removed`、把特性记为 `unsupported`。",
]

COMMON_VIEW_NOTES = {
    "arch_code": "架构号：1001 / 2002 / 2201 / 3002 / 3510",
    "npu_arch_id": "所属架构的整数主键",
    "evidence": "采信程度：verified / partial / unverified",
    "source_key": "来源文档的稳定短标识；与 source_line 一起构成出处",
    "source_line": "来源文档中的行号（PDF 为页码）",
    "source_quote": "来源原文摘录",
    "notes": "备注：口径、推测依据或限制说明",
}

VIEW_COLUMN_NOTES = {
    ("v_arch", "npu_arch_id"): "架构主键",
    ("v_arch", "name"): "架构正式名称",
    ("v_arch", "enum_name"): "架构枚举名，写作 DAV_<架构号>",
    ("v_arch", "description"): "架构的概括说明",
    ("v_arch", "series_codes"): "该架构下的产品系列编码，逗号分隔",
    ("v_arch", "products"): "该架构下的芯片型号，逗号分隔",
    ("v_arch", "components"): "该架构登记的组件数",
    ("v_arch", "arch_specs"): "该架构的组件级规格数",
    ("v_arch", "data_paths"): "该架构登记的数据通路数",
    ("v_arch", "constraint_count"): "该架构的硬件约束数",
    ("v_arch", "feature_count"): "该架构的特性记录数",
    ("v_arch_dtype", "arch_dtype_id"): "架构内置类型主键",
    ("v_arch_dtype", "data_type"): "Ascend C 内置数据类型编码",
    ("v_arch_dtype", "support"): "支持情况：supported / unsupported / emulated",
    ("v_binning", "binning_id"): "规格分档主键",
    ("v_binning", "binning_code"): "规格分档编码，如 950pr-cube28",
    ("v_binning", "series_code"): "所属产品系列编码",
    ("v_binning", "series_name"): "所属产品系列名称",
    ("v_binning", "name"): "分档显示名，如 28 个 Cube Core 档",
    ("v_binning", "description"): "分档含义说明",
    ("v_binning", "products"): "该系列下的芯片型号，逗号分隔",
    ("v_binning", "skus"): "归属该档位的规格型号，逗号分隔",
    ("v_binning", "sku_count"): "归属该档位的规格型号数",
    ("v_binning", "cube_core_count"): "该档位的 Cube Core 数",
    ("v_binning", "vector_core_count"): "该档位的 Vector Core 数",
    ("v_binning", "clock_frequency_hz"): "该档位主频，赫兹",
    ("v_binning", "hbm_capacity_bytes"): "该档位内存容量，字节",
    ("v_binning", "hbm_bandwidth_bytes_per_s"): "该档位内存带宽，字节/秒",
    ("v_binning", "l2_cache_bytes"): "该档位 L2 Cache 容量，字节",
    ("v_change", "change_id"): "变更记录主键",
    ("v_change", "from_arch"): "变更前架构号",
    ("v_change", "to_arch"): "变更后架构号",
    ("v_change", "apis"): "受影响的接口名，逗号分隔",
    ("v_component", "name"): "组件名称",
    ("v_component", "type_code"): "组件类型编码",
    ("v_component", "type_category"): "组件类型分类",
    ("v_component", "type_description"): "组件类型说明",
    ("v_component", "parent_key"): "父组件 node_key；顶层为空",
    ("v_component", "base_specs"): "该组件无条件规格的“指标=值”摘要，分号分隔",
    ("v_component_constraint", "component_key"): "组件 node_key",
    ("v_component_constraint", "role"): "关系：applies_to 直接针对该组件 / affects 违反后波及该组件",
    ("v_component_constraint", "constraint_code"): "约束编码",
    ("v_component_constraint", "title"): "约束标题",
    ("v_component_constraint", "conditions"): "约束生效条件编码，用 + 连接",
    ("v_conflict", "conflict_id"): "分歧记录主键",
    ("v_conflict", "code"): "分歧编码",
    ("v_conflict", "statement_a"): "来源甲的说法",
    ("v_conflict", "statement_b"): "来源乙的说法",
    ("v_conflict", "source_a"): "来源甲的 source_key",
    ("v_conflict", "source_b"): "来源乙的 source_key",
    ("v_conflict", "related_spec_key"): "相关组件规格的 spec_key",
    ("v_constraint", "constraint_id"): "约束主键",
    ("v_constraint", "code"): "约束编码",
    ("v_constraint", "category_code"): "约束类别编码",
    ("v_constraint", "category_name"): "约束类别名称",
    ("v_constraint", "title"): "约束标题",
    ("v_constraint", "feature_code"): "关联的特性编码",
    ("v_constraint", "data_path_key"): "关联的数据通路 path_key",
    ("v_constraint", "related_spec_key"): "关联的组件规格 spec_key",
    ("v_constraint", "components"): "适用或波及的组件 node_key（波及项带“[波及]”前缀），分号分隔",
    ("v_constraint", "conditions"): "生效条件编码，用 + 连接",
    ("v_constraint", "apis"): "受影响接口及影响类型，如 DataCopy(removed)，分号分隔",
    ("v_coverage", "arch_code"): "架构号",
    ("v_coverage", "components"): "组件数",
    ("v_coverage", "arch_specs"): "组件级规格数（含 SKU 组件实测）",
    ("v_coverage", "product_specs"): "型号、分档与整芯片 SKU 规格数",
    ("v_coverage", "binning_specs"): "规格分档级规格数",
    ("v_coverage", "sku_count"): "规格型号数",
    ("v_coverage", "queue_depths"): "指令队列记录数",
    ("v_coverage", "throughput_rows"): "核内指令吞吐与发射微基准记录数",
    ("v_coverage", "dtype_rows"): "五张数据类型规范化窄表的总记录数",
    ("v_coverage", "live_paths"): "现存数据通路数",
    ("v_coverage", "removed_paths"): "已删除数据通路数",
    ("v_coverage", "constraint_count"): "硬件约束数",
    ("v_coverage", "feature_count"): "特性记录数",
    ("v_coverage", "incoming_changes"): "指向该架构的迁移变更数",
    ("v_coverage", "doc_conflicts"): "文档分歧登记数",
    ("v_cube_mmad_spec", "mmad_spec_id"): "Cube 矩阵乘规格主键",
    ("v_cube_mmad_spec", "unit_key"): "Cube 执行单元 node_key",
    ("v_cube_mmad_spec", "left_data_type"): "左矩阵操作数数据类型编码",
    ("v_cube_mmad_spec", "right_data_type"): "右矩阵操作数数据类型编码",
    ("v_cube_mmad_spec", "compute_mode"): "矩阵乘计算模式：standard / hf32 / mx",
    ("v_cube_mmad_spec", "support"): "支持情况：supported / unsupported / emulated",
    ("v_data_path", "src"): "源组件 node_key",
    ("v_data_path", "via"): "途经组件 node_key，可为空",
    ("v_data_path", "dst"): "目的组件 node_key",
    ("v_data_path", "pipeline"): "流水线编码，如 PIPE_MTE1",
    ("v_data_path", "bandwidth_display"): "带宽的可读写法，如 64 B/cycle",
    ("v_data_path", "conditions"): "生效条件编码，用 + 连接",
    ("v_dtype_relative_perf", "relative_perf_id"): "相对算力记录主键",
    ("v_dtype_relative_perf", "unit_key"): "执行单元 node_key",
    ("v_dtype_relative_perf", "data_type"): "被比较的数据类型编码",
    ("v_dtype_relative_perf", "compute_mode"): "计算模式：standard / hf32 / mx",
    ("v_dtype_relative_perf", "baseline_data_type"): "相对算力的基准数据类型",
    ("v_dtype_relative_perf", "relative_kind"): "relative_value 的含义：fraction 占比 / speedup 倍数",
    ("v_dtype_relative_perf", "relative_value"): "相对取值，配合 relative_kind 与 baseline_data_type 读",
    ("v_dtype_support", "scope"): "记录层级：unit 计算或搬运单元 / arch 架构（语言层面）",
    ("v_dtype_support", "unit_key"): "执行单元 node_key；scope=arch 时为空",
    ("v_dtype_support", "data_type"): "数据类型编码；quantize/dequantize 行表示输入类型",
    ("v_dtype_support", "paired_data_type"): "配对类型；Cube 计算是右操作数，随路量化是输出类型",
    ("v_dtype_support", "role"): "用途：compute / load / store / quantize / dequantize / channel_merge / channel_split / relative_perf / language",
    ("v_dtype_support", "support"): "支持情况：supported / unsupported / emulated",
    ("v_dtype_support", "matrix_m"): "Cube 每拍计算的 M 方向并行度 cube_m",
    ("v_dtype_support", "matrix_k"): "Cube 每拍计算的 K 方向并行度 cube_k",
    ("v_dtype_support", "matrix_n"): "Cube 每拍计算的 N 方向并行度 cube_n",
    ("v_dtype_support", "k0"): "L0 上 K 方向最小分形大小，决定 Mmad 对 K 的对齐粒度",
    ("v_dtype_support", "relative_kind"): "relative_value 的含义：fraction 相对基准的比值 / speedup 相对基准的加速倍数",
    ("v_dtype_support", "relative_value"): "相对取值，配合 relative_kind 与 baseline_data_type 读",
    ("v_dtype_support", "baseline_data_type"): "相对算力的基准数据类型",
    ("v_feature", "feature_code"): "特性编码",
    ("v_feature", "feature_name"): "特性名称",
    ("v_feature", "description"): "特性说明",
    ("v_feature", "support"): "支持情况：supported / unsupported / emulated",
    ("v_feature", "product_scope"): "特性适用的产品范围（原文）",
    ("v_instruction_throughput", "throughput_id"): "核内指令吞吐记录主键",
    ("v_instruction_throughput", "unit_key"): "执行单元 node_key，如 AI_CORE/AIV/VECTOR 或 AI_CORE/AIV/SIMT_VF",
    ("v_instruction_throughput", "throughput_display"): "带单位的吞吐可读写法，如 128 elem/cycle 或 0.4996 issue/cycle",
    ("v_product", "product_id"): "芯片型号主键",
    ("v_product", "product_code"): "芯片型号编码",
    ("v_product", "series_code"): "所属产品系列编码",
    ("v_product", "series_name"): "所属产品系列名称",
    ("v_product", "soc_enum_name"): "SocVersion 枚举名",
    ("v_product", "positioning"): "型号定位说明",
    ("v_product", "skus"): "该型号的规格型号，逗号分隔",
    ("v_product", "binnings"): "该型号适用的规格分档，逗号分隔",
    ("v_product", "ai_die_count"): "封装内 AI Die 个数",
    ("v_product", "device_scope"): "一个设备的范围：package 整个封装 / die 单个 Die",
    ("v_product", "spec_count"): "型号级规格条目数",
    ("v_product_binning", "product_id"): "芯片型号主键",
    ("v_product_binning", "product_code"): "芯片型号编码",
    ("v_product_binning", "binning_id"): "规格分档主键",
    ("v_product_binning", "binning_code"): "规格分档编码",
    ("v_product_binning", "basis"): "适用依据：sku 有规格型号登记归属；series 无规格型号归属且该系列只有一个型号",
    ("v_queue_depth", "core_key"): "核组件 node_key，如 AI_CORE/AIC",
    ("v_queue_depth", "unit_key"): "执行单元 node_key",
    ("v_queue_depth", "unit_name"): "执行单元名称",
    ("v_queue_depth", "pipeline"): "流水线编码",
    ("v_queue_depth", "meaning"): "depth 的文字解释；depth 为空时表示该核没有这条队列",
    ("v_sku", "sku_id"): "规格型号主键",
    ("v_sku", "sku_code"): "SoC 版本号（规格型号编码）",
    ("v_sku", "product_code"): "所属芯片型号",
    ("v_sku", "series_code"): "所属产品系列",
    ("v_sku", "binnings"): "归属的规格分档编码，用 + 连接",
    ("v_sku", "cube_core_count"): "按“规格型号自身→所属档位”解析后的 Cube Core 数",
    ("v_sku", "vector_core_count"): "按“规格型号自身→所属档位”解析后的 Vector Core 数",
    ("v_sku", "clock_frequency_hz"): "解析后的主频，赫兹",
    ("v_sku", "hbm_capacity_bytes"): "解析后的内存容量，字节",
    ("v_sku", "hbm_bandwidth_bytes_per_s"): "解析后的内存带宽，字节/秒",
    ("v_sku", "l2_cache_bytes"): "解析后的 L2 Cache 容量，字节",
    ("v_sku_code_rule", "rule_code"): "编号规则编码",
    ("v_sku_code_rule", "series_code"): "适用产品系列",
    ("v_sku_code_rule", "rule_evidence"): "编号规则本身的采信程度",
    ("v_sku_code_rule", "rule_source_key"): "编号规则的来源",
    ("v_sku_code_rule", "rule_source_line"): "编号规则在来源中的行号",
    ("v_sku_code_rule", "rule_notes"): "编号规则的备注",
    ("v_sku_code_rule", "binning_code"): "该取值对应的规格分档；无对应为空",
    ("v_sku_code_rule", "binning_axis"): "对应分档的规格轴",
    ("v_sku_code_rule", "evidence"): "位段取值的采信程度",
    ("v_sku_code_rule", "source_key"): "位段取值的来源",
    ("v_sku_code_rule", "source_line"): "位段取值在来源中的行号",
    ("v_sku_code_rule", "notes"): "位段取值的备注",
    ("v_source", "source_id"): "来源主键",
    ("v_source", "title"): "文档标题",
    ("v_source", "arch_code"): "文档主体描述的架构；跨架构为空",
    ("v_source", "product_scope"): "原文声明适用的产品范围",
    ("v_source", "fact_count"): "该来源支撑的事实条数",
    ("v_spec", "spec_key"): "全局唯一稳定标识，按主体分别存于 component_spec / product_spec / binning_spec / sku_spec",
    ("v_spec", "subject"): "规格描述的对象：组件 node_key、芯片型号、规格分档或规格型号编码",
    ("v_spec", "sku_code"): "登记或实测在具体规格型号上时的规格型号编码",
    ("v_spec", "binning_code"): "规格分档编码（subject_kind=binning 时）",
    ("v_spec", "subject_kind"): "对象类型：component / product / binning / sku / sku_component",
    ("v_spec", "sku_component"): "规格型号上的组件实测描述",
    ("v_spec", "metric_code"): "指标编码",
    ("v_spec", "metric_name"): "指标名称",
    ("v_spec", "runtime_query"): "运行时取值的接口，如 GetCoreMemSize(CoreMemType::UB)；无法运行时获取的为空",
    ("v_spec", "value_numeric"): "数值型取值，已换算成规范单位",
    ("v_spec", "value_text"): "文本型取值，或原文写法",
    ("v_spec", "unit_code"): "规范单位编码",
    ("v_spec", "conditions"): "生效条件编码，用 + 连接；为空表示无条件或默认配置",
    ("v_spec", "value_kind"): "取值来源方式：declared 文档直接给出 / measured 设备上实测 / derived 由其他取值推导",
    ("v_spec", "bound"): "取值性质：exact 恰好等于 / max 上限 / min 下限 / typical 典型值或标称值",
    ("v_spec", "evidence"): "采信程度：verified / partial / unverified",
    ("v_spec", "symbol"): "源码或编译选项中的符号名，如 ASC_UB_SIZE",
    ("v_spec", "symbol_expr"): "符号的取值表达式",
    ("v_spec", "derivation"): "推导型取值的算式",
    ("v_spec", "source_table"): "来源中的表名或章节名",
    ("v_spec", "display"): "按原文/常用单位渲染的可读取值，如 256 KiB、432 Tops",
    ("v_spec", "notes"): "备注：口径、推测依据或限制说明",
    ("v_unit_dtype", "unit_dtype_id"): "单元单操作数能力主键",
    ("v_unit_dtype", "unit_key"): "执行单元 node_key",
    ("v_unit_dtype", "data_type"): "数据类型编码",
    ("v_unit_dtype", "capability"): "单元能力：compute / load / store / channel_merge / channel_split",
    ("v_unit_dtype", "support"): "支持情况：supported / unsupported / emulated",
    ("v_unit_dtype_conversion", "conversion_id"): "随路转换主键",
    ("v_unit_dtype_conversion", "unit_key"): "执行单元 node_key",
    ("v_unit_dtype_conversion", "src_data_type"): "输入数据类型编码",
    ("v_unit_dtype_conversion", "dst_data_type"): "输出数据类型编码",
    ("v_unit_dtype_conversion", "conversion_kind"): "转换方向：quantize / dequantize",
    ("v_unit_dtype_conversion", "support"): "支持情况：supported / unsupported / emulated",
}

COOKBOOK_GROUPS = [
    ("身份与整芯片规格", ["Q01", "Q21", "Q34"]),
    ("规格、口径与对比", ["Q03", "Q04", "Q25"]),
    ("核内指令吞吐与端口参数", ["Q43", "Q44"]),
    ("约束与数据通路", ["Q07", "Q19", "Q09"]),
    ("数据类型、特性与同步", ["Q12", "Q14", "Q17"]),
    ("分歧、出处与自由 SQL", ["Q08", "Q23", "Q20"]),
]

COOKBOOK_COMMANDS = [
    ("有哪些架构、各自覆盖什么", "discover [--arch A]"),
    ("型号属于哪个架构、系列和型号有哪些", "identity [--arch A] [--tree]"),
    ("型号或架构的规格分档", "binning --arch A [--product P] [--axis axis]"),
    ("某个组件的规格或数值（含核内端口与 subbank）", "specs --arch A --component K [--metric M]"),
    ("某个型号或规格型号的整芯片参数", "specs --product P | specs --sku S"),
    ("两个架构、型号或规格型号的差别", "compare --a X --b Y [--metrics M,N] [--diff-only]"),
    ("核内指令理论吞吐与单核发射微基准", "throughput --arch A [--op OP] [--dtype T] [--model M] [--kind K]"),
    ("组件或接口的硬件约束", "constraints --arch A [--component K] [--api API] [--severity S]"),
    ("存储单元之间的数据通路", "paths --arch A [--from K --to K] [--status S]"),
    ("执行单元支持的数据类型、Cube 规格与相对算力", "dtype --arch A [--unit K] [--role R] [--data-type T]"),
    ("指令队列深度", "queue --arch A [--core K]"),
    ("架构特性支持", "features --arch A [--feature C]"),
    ("跨架构迁移变更", "changes --from A --to B [--area X] [--api API]"),
    ("文档分歧登记", "conflicts [--arch A]"),
    ("一条事实的出处与原文摘录", "evidence KEY [--arch A]"),
    ("跨领域全文检索", "search 关键词 [关键词 ...] [--arch A] [--kind K]"),
    ("表、视图与字段含义", "dictionary [--table T] [--search T]"),
    ("只读 SQL", 'sql "SELECT ..."'),
]

SQL_RULES = [
    "只能执行一条以 `SELECT`、`WITH` 或 `VALUES` 开头的语句；写操作、`PRAGMA`、`ATTACH` 会被拒绝。",
    "优先查视图：`v_spec`、`v_instruction_throughput`、`v_cube_mmad_spec`、`v_unit_dtype_conversion`、`v_dtype_relative_perf`、`v_dtype_support`、`v_constraint`、`v_data_path`、`v_sku`、`v_binning` 等已把编码换成可读名称并汇总条件。",
    "表之间用整数外键 `*_id` 连接；筛选和展示用 `arch_code`、`node_key`、`spec_key`、`throughput_key`、`binning_code`、`sku_code` 等稳定标识。",
    "一定要带架构过滤（如 `arch_code = '3510'`）。同一 `node_key`、`spec_key` 在不同架构下各有一份。",
    "`conditions` 是由 `+` 连接的条件编码；回答数值时要带上口径，`display` 是原文单位的可读写法。",
    "核内指令吞吐表不收录依赖具体负载的 GM/HBM/DDR/L2 片外实测带宽；片外参数仅在规格分档与 SKU 表中按标称/设备口径查。",
    "表、视图、字段和 JOIN 关系的完整说明见 [数据库结构参考](database-reference.md)；不确定列名时用 `dictionary --table 表名`。",
]


def cell(value):
    """Markdown 表格单元里的写法：None 留空，整数形式的浮点数去掉小数点，竖线转义。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    lines += ["| " + " | ".join(cell(value) for value in row) + " |" for row in rows]
    return lines


def open_database(explicit):
    """返回 (连接, 摘要, 临时目录)；没有显式数据库时在临时目录构建一份。"""
    if explicit:
        connection = loader.connect_readonly(explicit)
        try:
            row_counts = json.loads(
                connection.execute("SELECT value FROM schema_meta WHERE key = 'row_counts'").fetchone()[0]
            )
        finally:
            connection.close()
        return loader.connect_readonly(explicit), {"row_counts": row_counts}, None
    temporary = tempfile.TemporaryDirectory(prefix="hardware-docs-")
    path = Path(temporary.name) / "hardware.sqlite3"
    try:
        summary = loader.build(MODULE_ROOT / "schema.sql", MODULE_ROOT / "data", path, MODULE_ROOT / "checks.sql")
    except BaseException:
        temporary.cleanup()
        raise
    return loader.connect_readonly(path), summary, temporary


def schema_info():
    return loader.parse_schema((MODULE_ROOT / "schema.sql").read_text(encoding="utf-8"))


def keys_of(connection, name):
    """字段 -> 键标记：主键，或外键及其指向的表。"""
    marks = {row[1]: "主键" for row in connection.execute(f"PRAGMA table_info({name})") if row[5]}
    for row in connection.execute(f"PRAGMA foreign_key_list({name})"):
        marks[row[3]] = f"外键 → {row[2]}"
    return marks


def table_dictionary(connection, summary):
    schema = schema_info()
    counts = (
        summary["row_counts"]
        if summary
        else json.loads(connection.execute("SELECT value FROM schema_meta WHERE key = 'row_counts'").fetchone()[0])
    )
    order = {domain: rank for rank, domain in enumerate(DOMAIN_ORDER)}
    tables = sorted(schema["tables"], key=lambda name: (order.get(schema["tables"][name]["domain"], 99), name))
    views = sorted(schema["views"], key=lambda name: (order.get(schema["views"][name]["domain"], 99), name))

    lines = [
        "# 表与字段字典",
        "",
        "由 `scripts/build_docs.py` 根据 `schema.sql` 的注释生成，不要手工修改。"
        "想看某个字段的含义，也可以运行 `python3 query.py dictionary --table 表名`。",
        "",
        "## 速览",
        "",
    ]
    rows = []
    for domain in DOMAIN_ORDER:
        members = [name for name in tables if schema["tables"][name]["domain"] == domain]
        owned = [name for name in views if schema["views"][name]["domain"] == domain]
        rows.append(
            [
                DOMAIN_LABEL[domain],
                f"`{domain}`",
                "、".join(f"[{name}](#{name})" for name in members) or "—",
                "、".join(f"[{name}](#{name})" for name in owned) or "—",
            ]
        )
    lines += table(["领域", "编码", "表", "只读视图"], rows)
    lines += ["", "## 阅读约定", ""] + [f"- {item}" for item in CONVENTIONS] + [""]
    for domain in DOMAIN_ORDER:
        members = [name for name in tables if schema["tables"][name]["domain"] == domain]
        owned = [name for name in views if schema["views"][name]["domain"] == domain]
        if not members and not owned:
            continue
        directory = DATA_DIRECTORY[domain]
        lines += [
            f"## {DOMAIN_LABEL[domain]}（`{domain}`）",
            "",
            f"数据文件在 `data/{directory}/`。" if directory else "构建时生成，没有数据文件。",
            "",
        ]
        for name in members:
            info = schema["tables"][name]
            marks = keys_of(connection, name)
            lines += [f'<a id="{name}"></a>', "", f"### `{name}`", "", f"共 {counts.get(name, 0)} 行。", ""]
            lines += [part for part in info["comment"].split("\n") if part.strip()]
            lines += [""]
            lines += table(
                ["字段", "类型", "键", "说明"],
                [[column, kind, marks.get(column, ""), comment] for column, kind, comment in info["columns"]],
            )
            lines += [""]
        if owned:
            lines += [
                "### 本领域的只读视图",
                "",
                "视图把常用的连接写好了，查询时优先用视图。视图的列名和含义见各自的说明。",
                "",
            ]
            for name in owned:
                comment = schema["views"][name]["comment"] or ""
                lines += [f'<a id="{name}"></a>', "", f"#### `{name}`", ""]
                lines += [part for part in comment.split("\n") if part.strip()]
                columns = [row[1] for row in connection.execute(f"PRAGMA table_info({name})")]
                lines += ["", "**列**：" + "、".join(f"`{column}`" for column in columns), ""]
    return "\n".join(lines).rstrip() + "\n"


def view_bases(connection, schema, name):
    row = connection.execute("SELECT sql FROM sqlite_master WHERE type = 'view' AND name = ?", (name,)).fetchone()
    bases = []
    for item in re.findall(r"\b(?:FROM|JOIN)\s+(\w+)", row[0] if row else ""):
        if item in schema["tables"] and item not in bases:
            bases.append(item)
    return bases


def column_notes_for_view(connection, schema, name):
    bases = view_bases(connection, schema, name)
    base_comments = {}
    for base in bases:
        if base not in schema["tables"]:
            continue
        for column, _, comment in schema["tables"][base]["columns"]:
            if comment:
                base_comments.setdefault(column, set()).add(comment)
    notes = []
    for row in connection.execute(f"PRAGMA table_info({name})"):
        column = row[1]
        if (name, column) in VIEW_COLUMN_NOTES:
            note = VIEW_COLUMN_NOTES[(name, column)]
        elif column in COMMON_VIEW_NOTES:
            note = COMMON_VIEW_NOTES[column]
        elif len(base_comments.get(column, ())) == 1:
            note = next(iter(base_comments[column]))
        elif column.endswith("_id"):
            note = "整数主键或外键"
        else:
            note = ""
        notes.append((column, note))
    return notes


def schema_reference(connection, summary):
    schema = schema_info()
    order = {domain: rank for rank, domain in enumerate(DOMAIN_ORDER)}
    tables = sorted(schema["tables"], key=lambda name: (order.get(schema["tables"][name]["domain"], 99), name))
    views = sorted(schema["views"], key=lambda name: (order.get(schema["views"][name]["domain"], 99), name))
    lines = [
        "# 数据库结构与查询参考",
        "",
        "由 `scripts/build_docs.py` 根据 `schema.sql` 和当前数据库生成，不要手工修改。"
        "速查表和示例不够用时，先按本文理解视图、表、字段和关系，再自由组合只读 SQL。",
        "",
        "## 使用约定",
        "",
        "- 先查视图。`v_*` 视图已经完成常用连接、编码到名称的转换和条件汇总；需要更细过滤再回到基表。",
        "- 事实表按 `npu_arch_id` / `arch_code` 归属架构，写 SQL 时一定带上架构条件。",
        "- 表之间用 `*_id` 外键 JOIN；筛选和展示用 `arch_code`、`node_key`、`spec_key`、`throughput_key`、`path_key`、`code` 等字段。",
        "- `conditions` 是 `condition.code` 用 `+` 连接；空值表示无条件或在默认配置下成立。",
        "- 事实行带 `evidence`、`source_key`、`source_line`（命令输出另拼 `source`），`evidence` 取 `verified` / `partial` / `unverified`。",
        "- 没有返回行表示来源没有记载；通路状态 `removed`、特性 `unsupported` 才表示不支持。",
        "- `sql` 只接受一条以 `SELECT`、`WITH` 或 `VALUES` 开头的语句。",
        "",
        "## 领域总览",
        "",
    ]
    rows = []
    for domain in DOMAIN_ORDER:
        members = [name for name in tables if schema["tables"][name]["domain"] == domain]
        owned = [name for name in views if schema["views"][name]["domain"] == domain]
        if not members and not owned:
            continue
        rows.append(
            [
                DOMAIN_LABEL[domain],
                f"`{domain}`",
                "、".join(f"`{name}`" for name in members) or "—",
                "、".join(f"`{name}`" for name in owned) or "—",
            ]
        )
    lines += table(["领域", "编码", "数据表", "只读视图"], rows)
    lines += [
        "",
        "## 表之间的关系",
        "",
        "核心关系链：",
        "- 身份：`npu_arch` → `product_series` → `product` → `sku`；`product_series` 还派生 `binning` 与 `sku_code_rule`。",
        "- 归属：`sku` 通过 `sku_binning` 在每条规格轴上归属一个 `binning`；`sku_code_rule_segment` 把编号位段映射到档位。",
        "- 拓扑：`component` 通过 `parent_id` 组成组件树，其 `component_type_id` 指向 `component_type`。",
        "- 规格窄表：`component_spec`、`product_spec`、`binning_spec`、`sku_spec` 按主体严格分表并统一汇聚为 `v_spec`；`instruction_throughput` 独立建模核内指令理论吞吐与单核微基准。",
        "- 类型窄表：`arch_dtype`、`unit_dtype`、`unit_dtype_conversion`、`cube_mmad_spec`、`dtype_relative_perf` 分别表达五类数据类型关系，并联合为兼容视图 `v_dtype_support`。",
        "- 多对多：`*_spec_condition`、`data_path_condition`、`constraint_condition`、`constraint_component`、`constraint_api`、`arch_change_api`、`arch_feature` 等关联表由列表列展开。",
        "- 溯源：事实表的 `source_id` 指向 `source_document`；`hardware_constraint.related_spec_id` 与 `doc_conflict.related_spec_id` 均强外键引用 `component_spec`。",
        "",
        "### 外键关系（JOIN 路径）",
        "",
    ]
    for name in tables:
        info = schema["tables"][name]
        foreign = connection.execute(f"PRAGMA foreign_key_list({name})").fetchall()
        comments = {column: comment for column, _, comment in info["columns"]}
        for row in sorted(foreign, key=lambda item: (item[3], item[4])):
            parent = schema["tables"].get(row[2], {})
            parent_comment = next((comment for column, _, comment in parent.get("columns", []) if column == row[4]), "")
            comment = comments.get(row[3], "")
            detail = "；".join(
                part for part in (comment, f"被引用列：{parent_comment}" if parent_comment else "") if part
            )
            lines.append(f"- `{name}.{row[3]}` → `{row[2]}.{row[4]}`" + (f"：{detail}" if detail else ""))
    lines.append("")
    lines += ["## 只读视图（优先使用）", ""]
    for domain in DOMAIN_ORDER:
        owned = [name for name in views if schema["views"][name]["domain"] == domain]
        if not owned:
            continue
        lines += [f"### {DOMAIN_LABEL[domain]}（`{domain}`）", ""]
        for name in owned:
            comment = " ".join(
                part.strip() for part in (schema["views"][name]["comment"] or "").splitlines() if part.strip()
            )
            lines += [f"#### `{name}`", "", comment, ""]
            bases = view_bases(connection, schema, name)
            if bases:
                lines += ["涉及表：" + "、".join(f"`{base}`" for base in bases), ""]
            lines += table(["列", "说明"], column_notes_for_view(connection, schema, name))
            lines += [""]
    lines += ["## 数据表与字段", ""]
    for domain in DOMAIN_ORDER:
        members = [name for name in tables if schema["tables"][name]["domain"] == domain]
        if not members:
            continue
        lines += [f"### {DOMAIN_LABEL[domain]}（`{domain}`）", ""]
        for name in members:
            info = schema["tables"][name]
            marks = keys_of(connection, name)
            lines += [f"#### `{name}`", ""]
            lines += [part for part in info["comment"].split("\n") if part.strip()]
            lines += [""]
            lines += table(
                ["字段", "类型", "键", "说明"],
                [[column, kind, marks.get(column, ""), comment] for column, kind, comment in info["columns"]],
            )
            lines += [""]
    return "\n".join(lines).rstrip() + "\n"


def quote(argument):
    """按 shell 规则给一个参数加引号：没有空格或特殊字符就原样输出。"""
    if argument and not any(char in argument for char in " '\"|;()<>$`*?[]"):
        return argument
    return "'" + argument.replace("'", "'\\''") + "'"


def shell(command, entry="query.py"):
    return f"python3 {entry} " + " ".join(quote(part) for part in command)


def skill_shell(command):
    return shell(command, "scripts/hardware_query.py")


def sources_document(connection):
    rows = [
        dict(zip(SOURCE_COLUMNS, row))
        for row in connection.execute(
            "SELECT source_key, title, publisher, tier, doc_kind, repo, path, url, commit_hash, sha256, arch_code,"
            " product_scope, fact_count FROM v_source ORDER BY repo, source_key"
        )
    ]
    lines = [
        "# 来源清单",
        "",
        "由 `scripts/build_docs.py` 根据数据库里的来源登记生成，不要手工修改。登记在 `data/provenance/source_document.csv`。",
        "",
        f"共 {len(rows)} 份来源，支撑 {sum(row['fact_count'] for row in rows)} 条事实（规格、核内指令吞吐、规格分档及其归属、"
        "SoC 版本号的编号规则、通路、约束、数据类型支持、队列深度、特性、架构变更和文档分歧）。",
        "",
        "## 取数时固定的版本",
        "",
    ]
    pins = {}
    for row in rows:
        if row["repo"] and row["commit_hash"]:
            pins.setdefault(row["repo"], set()).add(row["commit_hash"])
        elif row["sha256"]:
            pins.setdefault(row["doc_kind"], set()).add(row["sha256"])
    lines += table(
        ["来源仓库", "固定到的版本"], [[repo, "、".join(sorted(values))] for repo, values in sorted(pins.items())]
    )
    lines += [
        "",
        "仓库文档按提交号固定，在线地址也指向同一个提交。核对时先检出这个提交，再用 `query.py sources --verify-root`。",
        "",
        "## 清单",
        "",
    ]
    groups = {}
    for row in rows:
        groups.setdefault(row["repo"] or row["doc_kind"], []).append(row)
    names = {
        "asc-devkit": "asc-devkit（昇腾官方开发文档）",
        "cannbot-knowledge": "cannbot-knowledge（社区知识卡）",
        "platform-config": "平台配置汇总（platform_config）",
        "whitepaper": "厂商规格（白皮书）",
        "AscendNPU-IR": "AscendNPU-IR（昇腾编译器的目标规格表）",
        "mind-cluster": "mind-cluster（昇腾集群调度开源项目的文档）",
        "microbench": "单核核内微基准实测（RegBase）",
    }
    for repo, items in sorted(groups.items()):
        lines += [f"### {names.get(repo, repo)}", ""]
        lines += table(
            ["来源编码", "标题", "类型", "架构", "事实数", "路径"],
            [
                [
                    f"`{row['source_key']}`",
                    row["title"],
                    row["doc_kind"],
                    row["arch_code"] or "跨架构",
                    row["fact_count"],
                    row["path"],
                ]
                for row in items
            ],
        )
        lines += [""]
    lines += [
        "## 来源等级与采信程度",
        "",
        "来源等级（`tier`）描述文档本身，采信程度（`evidence`）描述模型对某一条事实的信任，两者不是一回事。"
        "官方文档里口径不全的数字，采信程度同样记为 `partial`。",
        "",
    ]
    lines += table(
        ["来源等级", "含义"],
        [
            ["official-doc", "官方文档"],
            ["vendor-spec", "厂商规格（白皮书）"],
            ["knowledge-card", "社区知识卡"],
            ["community-derived", "社区按芯片配置整理"],
        ],
    )
    lines += [
        "",
        "## 怎样复核",
        "",
        "```bash",
        "python3 query.py sources                                           # 只列清单",
        "python3 query.py sources --verify-root asc-devkit=/path/to/asc-devkit",
        "python3 query.py sources --verify-root whitepaper=/path/to/dir-with-the-pdf",
        "python3 query.py sources --verify-root AscendNPU-IR=/path/to/AscendNPU-IR"
        " --verify-root mind-cluster=/path/to/mind-cluster",
        "```",
        "",
        "复核会先比对文件哈希，再逐条到登记的行里找原文摘录。白皮书是 PDF，需要 `pdftotext`，"
        "或者用环境变量 `ASC_PDFTOTEXT` 指定它的路径。",
        "",
    ]
    return "\n".join(lines).rstrip() + "\n"


def question_bank(questions, intro):
    lines = [
        "# 典型问题与查法",
        "",
        intro,
        "",
        "由 `scripts/build_docs.py` 根据 `tests/questions.json` 生成，不要手工修改。"
        "`tests/test_questions.py` 用同一份文件里的预期答案做回归，数据一改，答案对不上的问题会被指出来。",
        "",
        "## 问题一览",
        "",
    ]
    lines += table(
        ["编号", "问题", "查法"], [[item["id"], item["question"], f"`{shell(item['command'])}`"] for item in questions]
    )
    lines.append("")
    for item in questions:
        expected = item["expect_sql"]
        lines += [
            f"## {item['id']}　{item['question']}",
            "",
            f"**属于**：{item['intent']}",
            "",
            "**查询命令**",
            "",
            "```bash",
            shell(item["command"]),
            "```",
            "",
            "**等价的 SQL**",
            "",
            "```sql",
            item["sql"],
            "```",
            "",
            "**答案**",
            "",
        ]
        lines += table(expected["columns"], expected["rows"])
        lines += ["", f"**要点**：{item['note']}", ""]
    return "\n".join(lines).rstrip() + "\n"


def command_cookbook(questions):
    by_id = {item["id"]: item for item in questions}
    lines = [
        "# 命令与 SQL 速查",
        "",
        "命令和 SQL 的示例与速查表。接到同类问题时先按这里的命令查，不要凭记忆回答。"
        "示例里的命令在 Skill 目录下运行；从工作区根调用时把 `scripts/hardware_query.py` 换成 Skill 脚本的实际路径。",
        "速查表覆盖不到时，看 [数据库结构参考](database-reference.md) 自己组合只读 SQL。",
        "",
        "## 按问题选命令",
        "",
    ]
    lines += table(["要回答的问题", "命令参数"], [[question, f"`{usage}`"] for question, usage in COOKBOOK_COMMANDS])
    lines += ["", "## 示例", ""]
    for title, identifiers in COOKBOOK_GROUPS:
        lines += [f"### {title}", ""]
        for identifier in identifiers:
            item = by_id.get(identifier)
            if item is None:
                raise SystemExit(f"build_docs: questions.json 缺少 {identifier}")
            lines += [
                f"**{item['question']}**",
                "",
                "```bash",
                skill_shell(item["command"]),
                "```",
                "",
                "```sql",
                item["sql"],
                "```",
                "",
                f"{item['note']}",
                "",
            ]
    lines += ["## 写 SQL 时的规则", ""] + [f"- {rule}" for rule in SQL_RULES] + [""]
    return "\n".join(lines).rstrip() + "\n"


def render_all(connection, summary):
    questions = json.loads((MODULE_ROOT / "tests" / "questions.json").read_text(encoding="utf-8"))
    outputs = {
        "dictionary": table_dictionary(connection, summary),
        "questions": question_bank(
            questions,
            f"这里列出 {len(questions)} 个 Ascend C 开发中常见的硬件问题。"
            "每个问题都给出一条查询命令和一段等价的 SQL，以及从当前数据得到的答案。",
        ),
        "sources": sources_document(connection),
    }
    if skill_directory() is not None:
        outputs["cookbook"] = command_cookbook(questions)
        outputs["reference"] = schema_reference(connection, summary)
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=None, help="直接用这个数据库文件，不临时构建")
    parser.add_argument("--check", action="store_true", help="只检查生成物是否最新")
    args = parser.parse_args(argv)
    connection, summary, temporary = open_database(args.db)
    try:
        rendered = render_all(connection, summary)
    except (loader.LoadError, OSError, sqlite3.Error) as error:
        print(f"build_docs: {error}", file=sys.stderr)
        return 1
    finally:
        connection.close()
        if temporary is not None:
            temporary.cleanup()
    stale = []
    for name, relative in targets().items():
        path = MODULE_ROOT / relative
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != rendered[name]:
                stale.append(str(relative))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(rendered[name], encoding="utf-8", newline="\n")
            print(f"{path.relative_to(MODULE_ROOT)}")
    if stale:
        print("这些生成物已经过期，请重新运行 scripts/build_docs.py：", file=sys.stderr)
        for item in stale:
            print(f"  {item}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
