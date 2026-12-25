# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""典型 Agent 问题集：每个问题的 SQL 答案与查询命令结果都要与写死的预期值一致。"""

from __future__ import annotations

import json
from pathlib import Path

from support import Environment, same_rows

QUESTIONS = json.loads((Path(__file__).resolve().parent / "questions.json").read_text(encoding="utf-8"))


def contains_row(rows, expected):
    """rows 里是否有一行包含 expected 的全部字段（数值按浮点比较）。"""
    for row in rows:
        if all(_equal(row.get(key), value) for key, value in expected.items()):
            return True, row
    return False, None


def _equal(actual, expected):
    if isinstance(expected, (int, float)) and not isinstance(expected, bool) and isinstance(actual, (int, float)):
        return float(actual) == float(expected)
    return actual == expected


class QuestionBank(Environment):
    def test_question_ids_are_unique(self):
        identifiers = [question["id"] for question in QUESTIONS]
        self.assertEqual(len(identifiers), len(set(identifiers)))

    def test_sql_answers_match_expectations(self):
        for question in QUESTIONS:
            with self.subTest(question=question["id"]):
                result, code, process = self.query("sql", question["sql"])
                self.assertEqual(code, 0, process.stdout + process.stderr)
                table = result["data"]["tables"][0]
                self.assertEqual(table["columns"], question["expect_sql"]["columns"])
                self.assertTrue(
                    same_rows(
                        table["rows"] and [list(row.values()) for row in table["rows"]],
                        question["expect_sql"]["rows"],
                        question["expect_sql"].get("ordered", False),
                    ),
                    f"{question['id']} {question['question']}\n实际：{table['rows']}\n预期：{question['expect_sql']['rows']}",
                )

    def test_commands_match_expectations(self):
        for question in QUESTIONS:
            with self.subTest(question=question["id"]):
                result, code, process = self.query(*question["command"])
                self.assertEqual(code, 0, process.stdout + process.stderr)
                self.assertTrue(result["ok"], process.stdout)
                expect = question["expect_command"]
                table = result["data"]["tables"][expect["table"]]
                if "count" in expect:
                    self.assertEqual(
                        len(table["rows"]),
                        expect["count"],
                        f"{question['id']} 返回 {len(table['rows'])} 行，预期 {expect['count']} 行",
                    )
                for expected in expect["rows"]:
                    found, _ = contains_row(table["rows"], expected)
                    self.assertTrue(found, f"{question['id']} 找不到 {expected}，实际：{table['rows']}")

    def test_every_question_has_provenance_and_a_note(self):
        for question in QUESTIONS:
            with self.subTest(question=question["id"]):
                self.assertTrue(question["note"].strip())
                self.assertIn("FROM", question["sql"].upper())

    def test_questions_cover_the_main_domains(self):
        domains = {question["command"][0] for question in QUESTIONS}
        self.assertLessEqual(
            {
                "identity",
                "specs",
                "constraints",
                "paths",
                "dtype",
                "throughput",
                "features",
                "changes",
                "conflicts",
                "compare",
                "evidence",
                "binning",
            },
            domains,
        )
