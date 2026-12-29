# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""检查文档生成物、链接和查询示例。"""

from __future__ import annotations

import re
import subprocess
import sys
from urllib.parse import unquote

from support import MODULE, Environment

DOCS = [MODULE / "README.md", MODULE / "data" / "README.md", *sorted((MODULE / "docs").glob("*.md"))]
LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
ERD_FILES = {"erd-physical.md", "erd-conceptual.md"}


def prose_lines(path):
    """Markdown 里代码块之外、行内代码之外的文本。"""
    fence = ""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marker = re.match(r"^\s*(```|~~~)", line)
        if fence:
            if marker and marker[1] == fence:
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        yield number, re.sub(r"`[^`]*`", "", line)


class GeneratedDocuments(Environment):
    def test_generated_documents_are_up_to_date(self):
        process = subprocess.run(
            [sys.executable, str(MODULE / "scripts" / "build_docs.py"), "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

    def test_entity_relationship_diagrams_match_the_schema(self):
        erd = MODULE / "docs" / "erd"
        self.assertEqual({path.name for path in erd.iterdir()}, ERD_FILES)
        process = subprocess.run(
            [sys.executable, str(MODULE / "scripts" / "render_erd.py"), "--output", str(self.root / "erd-physical.md")],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        diagram = (self.root / "erd-physical.md").read_text(encoding="utf-8")
        self.assertEqual(
            diagram,
            (erd / "erd-physical.md").read_text(encoding="utf-8"),
            "docs/erd/erd-physical.md 与 schema.sql 不一致，请重新运行 scripts/render_erd.py",
        )
        self.assertIn("```mermaid\nerDiagram\n", diagram)
        names = [
            row["name"]
            for row in self.sql("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
        ]
        self.assertEqual(len(names), 47)
        for name in names:
            self.assertIn(f"    {name} {{", diagram, f"实体关系图里没有表 {name}")

        process = subprocess.run(
            [
                sys.executable,
                str(MODULE / "scripts" / "render_erd_conceptual.py"),
                "--output",
                str(self.root / "erd-conceptual.md"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        conceptual = (self.root / "erd-conceptual.md").read_text(encoding="utf-8")
        self.assertEqual(
            conceptual,
            (erd / "erd-conceptual.md").read_text(encoding="utf-8"),
            "docs/erd/erd-conceptual.md 与 schema.sql 不一致，请重新运行 scripts/render_erd_conceptual.py",
        )
        self.assertIn("```mermaid\nerDiagram\n", conceptual)


class DocumentExamples(Environment):
    def test_every_sql_example_in_the_agent_guide_runs(self):
        path = MODULE / "docs" / "agent-guide.md"
        blocks = re.findall(r"```sql\n(.*?)```", path.read_text(encoding="utf-8"), re.DOTALL)
        self.assertGreaterEqual(len(blocks), 6)
        for block in blocks:
            with self.subTest(sql=block[:60].replace("\n", " ")):
                result, code, process = self.query("sql", block.strip())
                self.assertEqual(code, 0, process.stdout + process.stderr)
                self.assertTrue(result["ok"], process.stdout)
                self.assertGreater(result["data"]["count"], 0, "示例应当查得出数据")

    def test_relative_links_resolve(self):
        missing = []
        for path in DOCS:
            for number, line in prose_lines(path):
                for target in LINK.findall(line):
                    target = target.split(" ", 1)[0].strip("<>")
                    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
                        continue
                    resolved = path.parent / unquote(target.split("#", 1)[0])
                    if not resolved.exists():
                        missing.append(f"{path.relative_to(MODULE)}:{number}: {target}")
        self.assertEqual(missing, [], "\n".join(missing))

    def test_passing_a_product_name_as_the_architecture_explains_the_scope(self):
        result, code, _ = self.query("specs", "--arch", "Ascend950PR", "--metric", "hbm_capacity")
        self.assertEqual(code, 0)
        self.assertEqual({row["arch_code"] for row in result["data"]["tables"][0]["rows"]}, {"3510"})
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("--product Ascend950PR", result["warnings"][0])
        result, _, _ = self.query("specs", "--arch", "3510", "--metric", "hbm_capacity")
        self.assertEqual(result["warnings"], [])


class DocumentationStyle(Environment):
    def test_every_hand_written_document_is_registered_for_checks(self):
        listed = {path.resolve() for path in DOCS}
        on_disk = {path.resolve() for path in MODULE.glob("*.md")}
        on_disk |= {path.resolve() for path in (MODULE / "docs").glob("*.md")}
        on_disk |= {path.resolve() for path in (MODULE / "data").glob("*.md")}
        self.assertEqual(listed, on_disk)

    def test_documented_view_count_matches_schema(self):
        schema_sql = (MODULE / "schema.sql").read_text(encoding="utf-8")
        actual_views = len(re.findall(r"(?m)^CREATE VIEW\b", schema_sql))
        self.assertEqual(actual_views, 24)
        view_re = re.compile(r"(\d+)\s*(?:个只读视图|个视图|视图)")
        targets = [
            MODULE / "bundle.json",
            MODULE / "docs" / "design.md",
            MODULE / "docs" / "deployment.md",
            MODULE / "skills" / "asc-harness-query-find-hardware-facts" / "SKILL.md",
        ]
        for path in targets:
            text = path.read_text(encoding="utf-8")
            matches = [int(m.group(1)) for m in view_re.finditer(text)]
            self.assertTrue(matches, f"{path.relative_to(MODULE)} missing view count declaration")
            for claimed in matches:
                self.assertEqual(claimed, actual_views, f"{path.relative_to(MODULE)} declares {claimed} != {actual_views}")

    def test_skill_md_stays_within_compact_token_budget(self):
        skill_md = MODULE / "skills" / "asc-harness-query-find-hardware-facts" / "SKILL.md"
        text = skill_md.read_text(encoding="utf-8")
        cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
        non_cjk = len(text) - cjk
        est_tokens = int(cjk * 0.9 + non_cjk / 3.2)
        self.assertLessEqual(len(text.encode("utf-8")), 2200, f"SKILL.md too large: {len(text.encode('utf-8'))} bytes")
        self.assertLessEqual(est_tokens, 600, f"SKILL.md exceeds 600-token budget: ~{est_tokens} tok")
        for required in (
            "unverified",
            "removed",
            "unsupported",
            "--product",
            "conflicts",
            "features",
            "changes",
            "dictionary",
            "--value-kind",
            "references/model-overview.md",
            "$ASC_HARNESS_CACHE_DIR",
        ):
            self.assertIn(required, text, f"SKILL.md missing required guidance anchor: {required}")
