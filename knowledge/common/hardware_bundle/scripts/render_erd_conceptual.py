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

"""根据 schema.sql 生成概念数据模型图（Mermaid erDiagram Markdown）。

概念图只回答“有哪些实体、实体之间是什么关系”：关联表（sku_binning、spec_condition、
arch_feature 等）折叠成实体之间的多对多连线，物理字段一律省略。

图的内容与 schema.sql 保持强校验：脚本启动时检查 schema 里的每张表要么是实体、
要么是被折叠的关联表、要么是构建时生成的元数据表，模式变了而图没跟上会直接报错：

    python3 scripts/render_erd_conceptual.py           # 生成 docs/erd/erd-conceptual.md
    python3 scripts/render_erd_conceptual.py --check   # 检查生成物是否与 schema.sql 一致

只用 Python 标准库，无浏览器或外部图形工具依赖。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import build_db as loader  # noqa: E402

GROUP_ORDER = ["spec", "comp", "feat", "unit", "evid"]
GROUP_LABEL = {"spec": "规格", "comp": "组件", "feat": "特性", "unit": "量纲", "evid": "证据"}

# ---- 实体表：表名 -> (中文名, 分类, 数据示例)
ENTITIES = {
    "npu_arch": ("NPU 架构", "spec", ["1001、2201、3510"]),
    "product_series": ("产品系列", "spec", ["atlas-a2、atlas-a3"]),
    "product": ("芯片型号", "spec", ["Ascend910B1", "Ascend310P1"]),
    "sku": ("规格型号", "spec", ["Ascend950PR_957b"]),
    "binning": ("规格分档", "spec", ["950pr-cube28", "950pr-cube32"]),
    "sku_code_rule": ("编号规则", "spec", ["950pr-suffix"]),
    "component": ("组件", "comp", ["AIC、AIV、UB、L0C"]),
    "unit_dimension": ("量纲", "unit", ["data_size、time"]),
    "unit": ("单位", "unit", ["GB、KB、B/cycle"]),
    "metric": ("指标", "unit", ["capacity、alignment"]),
    "condition": ("条件", "feat", ["per_aic、per_aiv"]),
    "data_type": ("数据类型", "unit", ["int8_t、bfloat16_t"]),
    "pipeline": ("流水线", "comp", ["PIPE_MTE1、MTE3"]),
    "component_spec": ("组件规格", "spec", ["3510-ub-capacity=256KB"]),
    "product_spec": ("型号规格", "spec", ["950PR ai_die_count=2"]),
    "binning_spec": ("分档规格", "spec", ["950pr-mem128=128GB"]),
    "sku_spec": ("SKU 规格", "spec", ["Ascend950DT_9582 主频"]),
    "instruction_queue": ("指令队列", "comp", ["AIC·MTE1 深度=8"]),
    "instruction_throughput": ("核内指令吞吐", "comp", ["Exp fp32=16 elem/cycle"]),
    "arch_dtype": ("架构类型支持", "feat", ["3510 支持 fp8/fp4"]),
    "unit_dtype": ("单元类型能力", "feat", ["VECTOR 支持 bf16"]),
    "unit_dtype_conversion": ("随路量化转换", "feat", ["FIXPIPE int32→half"]),
    "cube_mmad_spec": ("Cube 矩阵乘规格", "feat", ["half×half 16×16×16"]),
    "dtype_relative_perf": ("类型相对算力", "feat", ["FP8=2x FP16"]),
    "data_path": ("数据通路", "comp", ["3510-L1-TO-UB", "3510-UB-TO-L1"]),
    "hardware_constraint": ("硬件约束", "feat", ["3510-align-ub"]),
    "constraint_category": ("约束分类", "feat", ["内存访问、算子使用"]),
    "feature": ("特性", "feat", ["simt_programming"]),
    "arch_change": ("架构迁移指引", "feat", ["2201→3510"]),
    "doc_conflict": ("文档分歧", "evid", ["UB 容量口径分歧"]),
    "source_document": ("来源文档", "evid", ["devkit-arch-3510"]),
}

# ---- 被折叠的关联表：表名 -> (实体甲, 实体乙)；只挂接口名的表不产生连线，记 None
FOLDED = {
    "sku_binning": ("sku", "binning"),
    "sku_code_rule_segment": ("sku_code_rule", "binning"),
    "component_spec_condition": ("component_spec", "condition"),
    "product_spec_condition": ("product_spec", "condition"),
    "binning_spec_condition": ("binning_spec", "condition"),
    "sku_spec_condition": ("sku_spec", "condition"),
    "data_path_condition": ("data_path", "condition"),
    "constraint_component": ("hardware_constraint", "component"),
    "constraint_condition": ("hardware_constraint", "condition"),
    "arch_feature": ("npu_arch", "feature"),
    "component_relation": ("component", "component"),
    "constraint_api": None,
    "arch_change_api": None,
}

# ---- 构建时生成的元数据表，没有业务关系，不画入
META = ("schema_meta", "data_dictionary")

# ---- 在概念图中合并到其他实体的表（如组件类型并入组件的分类属性）
SIMPLIFIED_OUT = ("component_type",)

# ---- 关系：(甲表, 乙表, 甲端基数, 乙端基数, 是否由关联表折叠, 说明文字)
ONE, MANY = "1", "N"
RELATIONS = [
    # 身份域：架构 -> 系列 -> 型号 -> SKU，系列还派生分档与编号规则
    ("npu_arch", "product_series", ONE, MANY, False, "包含系列"),
    ("product_series", "product", ONE, MANY, False, "包含型号"),
    ("product", "sku", ONE, MANY, False, "包含规格型号"),
    ("product_series", "binning", ONE, MANY, False, "派生分档"),
    ("product_series", "sku_code_rule", ONE, MANY, False, "编号规则"),
    ("sku_code_rule", "binning", ONE, MANY, True, "位段对应档位"),
    ("sku", "binning", MANY, MANY, True, "分档归属"),
    # 拓扑域：组件归属架构，组成父子树及静态组件间关系
    ("npu_arch", "component", ONE, MANY, False, "包含组件"),
    ("component", "component", ONE, MANY, False, "父子组成"),
    ("component", "component", MANY, MANY, True, "组件间关系"),
    # 词表域：量纲管单位与指标，条件挂在单位与数据类型上
    ("unit_dimension", "unit", ONE, MANY, False, "包含单位"),
    ("unit_dimension", "metric", ONE, MANY, False, "度量量纲"),
    ("unit", "condition", ONE, MANY, False, "区间单位"),
    ("data_type", "condition", ONE, MANY, False, "涉及类型"),
    # 规格域：四张按对象拆分的规范化规格窄表 + 队列 + 核内吞吐 + 五张规范化类型窄表
    ("component", "component_spec", ONE, MANY, False, "组件级规格"),
    ("product", "product_spec", ONE, MANY, False, "型号级规格"),
    ("binning", "binning_spec", ONE, MANY, False, "分档级规格"),
    ("sku", "sku_spec", ONE, MANY, False, "SKU 读数"),
    ("component", "sku_spec", ONE, MANY, False, "SKU 组件实测"),
    ("metric", "component_spec", ONE, MANY, False, "度量指标"),
    ("metric", "product_spec", ONE, MANY, False, "度量指标"),
    ("metric", "binning_spec", ONE, MANY, False, "度量指标"),
    ("metric", "sku_spec", ONE, MANY, False, "度量指标"),
    ("unit", "component_spec", ONE, MANY, False, "数值单位"),
    ("component_spec", "condition", MANY, MANY, True, "生效条件"),
    ("product_spec", "condition", MANY, MANY, True, "生效条件"),
    ("binning_spec", "condition", MANY, MANY, True, "生效条件"),
    ("sku_spec", "condition", MANY, MANY, True, "生效条件"),
    ("component", "instruction_queue", ONE, MANY, False, "所在核 / 执行单元"),
    ("pipeline", "instruction_queue", ONE, MANY, False, "发射流水"),
    ("component", "instruction_throughput", ONE, MANY, False, "核内执行单元吞吐"),
    ("npu_arch", "arch_dtype", ONE, MANY, False, "语言级类型支持"),
    ("data_type", "arch_dtype", ONE, MANY, False, "数据类型"),
    ("component", "unit_dtype", ONE, MANY, False, "单操作数类型能力"),
    ("data_type", "unit_dtype", ONE, MANY, False, "数据类型"),
    ("component", "unit_dtype_conversion", ONE, MANY, False, "随路量化单元"),
    ("data_type", "unit_dtype_conversion", ONE, MANY, False, "源 / 目的类型"),
    ("component", "cube_mmad_spec", ONE, MANY, False, "Cube 矩阵乘单元"),
    ("data_type", "cube_mmad_spec", ONE, MANY, False, "左 / 右操作数类型"),
    ("component", "dtype_relative_perf", ONE, MANY, False, "相对算力单元"),
    ("data_type", "dtype_relative_perf", ONE, MANY, False, "类型 / 基准类型"),
    # 通路域：通路的源、经由、目的都是组件，搬运由流水线负责
    ("component", "data_path", ONE, MANY, False, "源 / 经由 / 目的"),
    ("pipeline", "data_path", ONE, MANY, False, "搬运流水"),
    ("data_path", "condition", MANY, MANY, True, "生效条件"),
    # 约束域：分类之下是约束，组件、条件、特性、通路、组件规格都挂在约束上
    ("constraint_category", "hardware_constraint", ONE, MANY, False, "约束分类"),
    ("hardware_constraint", "component", MANY, MANY, True, "涉及组件"),
    ("hardware_constraint", "condition", MANY, MANY, True, "生效条件"),
    ("feature", "hardware_constraint", ONE, MANY, False, "关联特性"),
    ("data_path", "hardware_constraint", ONE, MANY, False, "关联通路"),
    ("component_spec", "hardware_constraint", ONE, MANY, False, "关联组件规格"),
    # 特性与变更：特性按架构支持，变更记录前后两个架构
    ("npu_arch", "feature", MANY, MANY, True, "特性支持"),
    ("npu_arch", "arch_change", ONE, MANY, False, "变更前 / 后"),
    # 分歧域：每条分歧挂来源甲乙与模型保留的组件规格取值
    ("source_document", "doc_conflict", ONE, MANY, False, "来源甲 / 乙"),
    ("component_spec", "doc_conflict", ONE, MANY, False, "保留取值"),
]


def _connector(mark_a, mark_b, folded):
    left = "||" if mark_a == ONE else "}o"
    right = "||" if mark_b == ONE else "o{"
    stroke = ".." if folded else "--"
    return f"{left}{stroke}{right}"


def render(schema_sql):
    """校验 schema 覆盖度并生成概念数据模型 Mermaid Markdown。"""
    tables = set(loader.parse_schema(schema_sql)["tables"])
    unknown = sorted(tables - set(ENTITIES) - set(FOLDED) - set(META) - set(SIMPLIFIED_OUT))
    missing = sorted((set(ENTITIES) | set(FOLDED)) - tables)
    if unknown or missing:
        raise SystemExit(
            f"schema.sql 与概念图不一致：图里缺 {unknown}，图里多 {missing}；请同步 ENTITIES / FOLDED / META。"
        )

    lines = [
        "# 昇腾 NPU 硬件模型 · 概念数据模型",
        "",
        "<!-- 本文件由 scripts/render_erd_conceptual.py 根据 schema.sql 自动生成，请勿手工编辑 -->",
        "",
        f"共 **{len(ENTITIES)}** 个核心实体、**{len(RELATIONS)}** 条概念关系（其中 "
        f"{sum(1 for _, _, _, _, folded, _ in RELATIONS if folded)} 条由关联表折叠而成）。",
        "",
        f"> 读图说明：实线（`--`）表示直接主外键关系，虚线（`..`）表示由关联表折叠而成的多对多/映射关系；"
        f"完整 {len(tables)} 张物理表与字段见 [物理实体关系图](erd-physical.md)。",
        "",
        "```mermaid",
        "erDiagram",
    ]

    for name, (title, group, examples) in ENTITIES.items():
        sample_text = " / ".join(examples)
        lines.append(f"    {name} {{")
        lines.append(f'        string entity "{title}（{GROUP_LABEL[group]}）"')
        lines.append(f'        string example "{sample_text}"')
        lines.append("    }")

    for name_a, name_b, mark_a, mark_b, folded, label in RELATIONS:
        conn = _connector(mark_a, mark_b, folded)
        suffix = "（折叠关联）" if folded else ""
        lines.append(f'    {name_a} {conn} {name_b} : "{label}{suffix}"')

    lines += ["```", "", "## 实体分类一览", "", "| 分类 | 编码 | 实体（表名与数据示例） |", "| --- | --- | --- |"]

    for group in GROUP_ORDER:
        members = [
            f"`{name}` {title}（{' / '.join(examples)}）"
            for name, (title, item_group, examples) in ENTITIES.items()
            if item_group == group
        ]
        lines.append(f"| {GROUP_LABEL[group]} | `{group}` | {'；'.join(members)} |")

    folded_rows = []
    for table_name, pair in FOLDED.items():
        if pair is None:
            folded_rows.append(f"`{table_name}`（接口列表，未画连线）")
        else:
            folded_rows.append(f"`{table_name}`（`{pair[0]}` ↔ `{pair[1]}`）")

    simplified_text = "、".join(f"`{name}`" for name in SIMPLIFIED_OUT)
    meta_text = "、".join(f"`{name}`" for name in META)
    lines += [
        "",
        "## 折叠与省略说明",
        "",
        f"- **已折叠的关联表（{len(FOLDED)} 张）**：{'、'.join(folded_rows)}。",
        f"- **并入实体属性的表**：{simplified_text}。",
        f"- **构建期元数据表**：{meta_text}。",
        "",
    ]
    return "\n".join(lines), len(ENTITIES), len(RELATIONS)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", default=str(MODULE_ROOT / "schema.sql"), help="模式文件")
    parser.add_argument(
        "--output", default=str(MODULE_ROOT / "docs" / "erd" / "erd-conceptual.md"), help="输出的 Mermaid Markdown 路径"
    )
    parser.add_argument("--check", action="store_true", help="只检查输出文件是否最新，不写入")
    args = parser.parse_args(argv)

    document, entity_count, rel_count = render(Path(args.schema).read_text(encoding="utf-8"))
    output = Path(args.output)
    if args.check:
        if not output.is_file() or output.read_text(encoding="utf-8") != document:
            print(f"{output} 与 schema.sql 不一致，请运行 python3 scripts/render_erd_conceptual.py", file=sys.stderr)
            return 1
        print(f"{output} 已是最新（{entity_count} 个实体，{rel_count} 条关系）")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8", newline="\n")
    print(f"{output}：{entity_count} 个实体，{rel_count} 条关系")
    return 0


if __name__ == "__main__":
    sys.exit(main())
