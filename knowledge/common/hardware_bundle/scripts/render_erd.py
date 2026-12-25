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

"""根据 schema.sql 生成物理实体关系图（Mermaid erDiagram Markdown）。

图完全由 schema.sql 决定，改了模式重新运行即可，不需要手工维护：

    python3 scripts/render_erd.py           # 生成 docs/erd/erd-physical.md
    python3 scripts/render_erd.py --check   # 检查生成物是否与 schema.sql 一致

只用 Python 标准库，无浏览器或外部图形工具依赖。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import build_db as loader  # noqa: E402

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

TABLE = re.compile(r"CREATE TABLE (\w+) \(\n(.*?)\n\);", re.DOTALL)
COLUMN = re.compile(r"^  (\w+)\s+(INTEGER|TEXT|REAL)\b(.*)$", re.M)
FOREIGN = re.compile(r"REFERENCES (\w+)\((\w+)\)")

# 每张事实表都会引用 source_document，各领域事实表也普遍用 npu_arch 圈定架构范围；
# 为避免大量星型汇聚线掩盖业务骨架，这两类外键在字段注释中以 source / arch 标出，
# 仅保留 product_series、component 对 npu_arch 的骨架连线。
HUB = "source_document"
SCOPING = "npu_arch"
SCOPING_LINE_TABLES = ("product_series", "component")


def parse(schema_sql):
    """解析 schema.sql，返回 (tables, edges, self_loops)。"""
    schema = loader.parse_schema(schema_sql)
    tables = {}
    edges = {}
    self_loops = []
    references = []

    for name, body in TABLE.findall(schema_sql):
        composite = re.search(r"^  PRIMARY KEY \(([^)]*)\)", body, re.M)
        primary = {part.strip() for part in composite.group(1).split(",")} if composite else set()
        columns = []
        for column_name, sql_type, rest in COLUMN.findall(body):
            constraints = rest.split("--", 1)[0]
            foreign = FOREIGN.search(constraints)
            if "PRIMARY KEY" in constraints:
                primary.add(column_name)
            nullable = "NOT NULL" not in constraints and column_name not in primary
            marker = None
            if foreign and foreign.group(1) == HUB:
                marker = "source"
            elif foreign and foreign.group(1) == SCOPING and name not in SCOPING_LINE_TABLES:
                marker = "arch"
            columns.append((column_name, sql_type, column_name in primary, bool(foreign), nullable, marker))
            if foreign:
                references.append((name, column_name, foreign.group(1), foreign.group(2), nullable))
        tables[name] = {
            "name": name,
            "domain": schema["tables"][name]["domain"] or "meta",
            "comment": schema["tables"][name]["comment"],
            "columns": columns,
        }

    for child, column_name, parent, target, nullable in references:
        if parent == HUB or (parent == SCOPING and child not in SCOPING_LINE_TABLES):
            continue
        if parent == child:
            self_loops.append((child, column_name, target, nullable))
            continue
        edges.setdefault((parent, child), []).append((column_name, target, nullable))

    return tables, edges, self_loops


def view_summaries(schema_sql):
    """提取 schema.sql 中只读视图的一句话摘要。"""
    rows = []
    for name, view in loader.parse_schema(schema_sql)["views"].items():
        paragraph = (view["comment"] or "").split("\n\n", 1)[0].replace("\n", "")
        summary = paragraph.split("：", 1)[-1] if paragraph.startswith(name) else paragraph
        sentence = summary.split("。", 1)[0]
        rows.append((name, sentence.strip()))
    return rows


def _column_line(column):
    col_name, sql_type, is_pk, is_fk, nullable, marker = column
    key_parts = []
    if is_pk:
        key_parts.append("PK")
    if is_fk:
        key_parts.append("FK")
    key_str = f" {','.join(key_parts)}" if key_parts else ""

    notes = []
    if marker == "source":
        notes.append("ref source_document")
    elif marker == "arch":
        notes.append("ref npu_arch")
    if nullable:
        notes.append("nullable")
    comment_str = ""
    if notes:
        note_text = "; ".join(notes)
        comment_str = f' "{note_text}"'
    return f"        {sql_type} {col_name}{key_str}{comment_str}"


def render(schema_sql):
    """生成完整的物理 ERD Markdown 文档与统计计数。"""
    tables, edges, self_loops = parse(schema_sql)
    views = view_summaries(schema_sql)
    domain_rank = {domain: rank for rank, domain in enumerate(DOMAIN_ORDER)}
    ordered_tables = sorted(tables.values(), key=lambda t: (domain_rank.get(t["domain"], 99), t["name"]))

    source_refs = 0
    arch_refs = 0
    for table in ordered_tables:
        for col in table["columns"]:
            if col[5] == "source":
                source_refs += 1
            elif col[5] == "arch":
                arch_refs += 1
    counts = {
        "tables": len(ordered_tables),
        "columns": sum(len(table["columns"]) for table in ordered_tables),
        "edges": len(edges) + len(self_loops),
        "views": len(views),
        "source": source_refs,
        "arch": arch_refs,
    }

    lines = [
        "# 昇腾 NPU 硬件模型 · 物理实体关系图",
        "",
        "<!-- 本文件由 scripts/render_erd.py 根据 schema.sql 自动生成，请勿手工编辑 -->",
        "",
        f"共 **{counts['tables']}** 张表、**{counts['columns']}** 个字段、"
        f"**{counts['edges']}** 条骨架外键关系、**{counts['views']}** 个只读视图。",
        "",
        "> 读图说明：`PK` 表示主键，`FK` 表示外键；为保持图形清晰，各表对 `source_document` 的 "
        f"{counts['source']} 处溯源引用与各事实表对 `npu_arch` 的 {counts['arch']} 处架构归属引用"
        "在字段注释中以 `ref source_document` / `ref npu_arch` 标出，骨架连线保留 "
        "`product_series` 与 `component` 对 `npu_arch` 的关系。概念层视图见 [概念数据模型图](erd-conceptual.md)。",
        "",
        "```mermaid",
        "erDiagram",
    ]

    for table in ordered_tables:
        lines.append(f"    {table['name']} {{")
        for column in table["columns"]:
            lines.append(_column_line(column))
        lines.append("    }")

    for (parent, child), fks in sorted(edges.items()):
        all_nullable = all(nullable for _, _, nullable in fks)
        connector = "|o--o{" if all_nullable else "||--o{"
        label = ", ".join(col for col, _, _ in fks)
        lines.append(f'    {parent} {connector} {child} : "{label}"')

    for table_name, col_name, _, nullable in sorted(self_loops):
        connector = "|o--o{" if nullable else "||--o{"
        lines.append(f'    {table_name} {connector} {table_name} : "{col_name}"')

    lines += ["```", "", "## 领域分组", "", "| 领域 | 编码 | 数据表 |", "| --- | --- | --- |"]

    for domain in DOMAIN_ORDER:
        members = [table["name"] for table in ordered_tables if table["domain"] == domain]
        if not members:
            continue
        joined = "、".join(f"`{name}`" for name in members)
        lines.append(f"| {DOMAIN_LABEL[domain]} | `{domain}` | {joined} |")

    lines += ["", "## 只读视图（查询时优先使用）", "", "| 视图 | 说明 |", "| --- | --- |"]
    for name, summary in views:
        lines.append(f"| `{name}` | {summary} |")

    lines.append("")
    return "\n".join(lines), counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", default=str(MODULE_ROOT / "schema.sql"), help="模式文件")
    parser.add_argument(
        "--output", default=str(MODULE_ROOT / "docs" / "erd" / "erd-physical.md"), help="输出的 Mermaid Markdown 路径"
    )
    parser.add_argument("--check", action="store_true", help="只检查输出文件是否最新，不写入")
    args = parser.parse_args(argv)

    document, counts = render(Path(args.schema).read_text(encoding="utf-8"))
    output = Path(args.output)
    if args.check:
        if not output.is_file() or output.read_text(encoding="utf-8") != document:
            print(f"{output} 与 schema.sql 不一致，请运行 python3 scripts/render_erd.py", file=sys.stderr)
            return 1
        print(f"{output} 已是最新（{counts['tables']} 张表，{counts['edges']} 条骨架连线）")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8", newline="\n")
    print(f"{output}：{counts['tables']} 张表，{counts['columns']} 个字段，{counts['edges']} 条骨架连线")
    return 0


if __name__ == "__main__":
    sys.exit(main())
