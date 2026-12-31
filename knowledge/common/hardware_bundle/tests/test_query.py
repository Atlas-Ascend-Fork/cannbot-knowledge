# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""query.py：输出信封、名称解析、过滤、只读 SQL 防护、来源复核与错误处理。"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import io
import json
import re
import shutil
import sqlite3
from pathlib import Path

import query
from support import MODULE, Environment, connect, run_cli, run_query, same_rows


def process_message(result):
    return json.dumps(result, ensure_ascii=False)


class Envelope(Environment):
    def test_every_command_returns_the_same_envelope(self):
        commands = [
            ["discover"],
            ["identity"],
            ["specs", "--arch", "3510", "--component", "UB"],
            ["compare", "--a", "Ascend950PR", "--b", "Ascend950DT"],
            ["binning", "--limit", "5"],
            ["constraints", "--limit", "5"],
            ["paths", "--limit", "5"],
            ["dtype", "--limit", "5"],
            ["queue"],
            ["throughput", "--arch", "3510", "--op", "exp", "--limit", "5"],
            ["features"],
            ["changes"],
            ["conflicts"],
            ["search", "UB", "容量"],
            ["evidence", "3510-ub-capacity"],
            ["sources"],
            ["sql", "SELECT 1 AS one"],
            ["dictionary"],
            ["check"],
        ]
        for command in commands:
            with self.subTest(command=command[0]):
                result, code, process = self.query(*command)
                self.assertEqual(code, 0, process.stdout + process.stderr)
                self.assertEqual(result["schema_version"], 1)
                self.assertEqual(result["command"], "hardware " + command[0])
                self.assertEqual(result["ok"], True)
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["exit_code"], 0)
                self.assertEqual(result["error"], None)
                self.assertEqual(result["warnings"], [])
                self.assertIsInstance(result["data"]["tables"], list)
                self.assertIn("path", result["data"]["database"])

    def test_json_alias_may_come_after_the_subcommand(self):
        result, code, _ = run_query(
            "specs",
            "--arch",
            "3510",
            "--component",
            "UB",
            "--metric",
            "capacity",
            "--limit",
            "1",
            "--json",
            database=self.database,
        )
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["count"], 1)

    def test_discover_lists_every_command_and_the_condition_vocabulary(self):
        result, code, _ = self.query("discover", "--arch", "3510")
        self.assertEqual(code, 0)
        titles = [table["title"] for table in result["data"]["tables"]]
        self.assertEqual(titles[0], "架构")
        commands = set()
        conditions = {}
        for table in result["data"]["tables"]:
            for row in table["rows"]:
                if "command" in row:
                    commands.add(row["command"])
                if "uses" in row:
                    conditions[row["code"]] = row
        self.assertIn("compare", commands)
        self.assertIn("evidence", commands)
        self.assertIn("simd_simt_mix", conditions)
        self.assertEqual(conditions["simd_simt_mix"]["condition_type"], "programming_mode")
        self.assertGreater(conditions["simd_simt_mix"]["uses"], 0)
        self.assertEqual(result["data"]["evidence_levels"]["verified"], query.EVIDENCE_LEVELS["verified"])

    def test_other_formats_render_tables(self):
        for fmt in ("markdown", "csv", "human"):
            with self.subTest(fmt=fmt):
                text, code, process = self.query("specs", "--arch", "2201", "--component", "L1", fmt=fmt)
                self.assertEqual(code, 0, process.stderr)
                self.assertIn("AI_CORE/AIC/L1", text)
        text, _, _ = self.query("specs", "--arch", "2201", "--component", "L1", "--format", "markdown", fmt="markdown")
        self.assertTrue(text.lstrip().startswith("| arch_code |"))
        text, _, _ = self.query("specs", "--arch", "2201", "--component", "L1", "--format", "csv", fmt="csv")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0][0], "table")
        self.assertEqual(rows[1][0], "specs")
        self.assertEqual(len(rows), 1 + len(self.rows("specs", "--arch", "2201", "--component", "L1")))

    def test_empty_result_explains_that_missing_is_not_zero(self):
        result, code, _ = self.query("specs", "--arch", "3510", "--metric", "hbm_bandwidth", "--conditions", "mode_4")
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["count"], 0)
        self.assertIn("不代表", result["data"]["hint"])


class NameResolution(Environment):
    def test_arch_aliases(self):
        aliases = {
            "3510": "3510",
            "dav-c310": "3510",
            "DAV_3510": "3510",
            "A5": "3510",
            "950": "3510",
            "950pr": "3510",
            "Ascend950PR": "3510",
            "Ascend950PR_9589": "3510",
            "ascend950pr_9599": "3510",
            "ASCEND950": "3510",
            "2201": "2201",
            "A2": "2201",
            "A3": "2201",
            "910b": "2201",
            "ascend910b1": "2201",
            "Ascend910B2": "2201",
            "2002": "2002",
            "310p": "2002",
            "ascend310p": "2002",
            "3002": "3002",
            "310b": "3002",
            "1001": "1001",
            "910": "1001",
            "ascend910": "1001",
        }
        for alias, arch in aliases.items():
            with self.subTest(alias=alias):
                result, code, process = self.query("specs", "--arch", alias, "--limit", "1")
                self.assertEqual(code, 0, process.stdout + process.stderr)
                self.assertEqual(result["data"]["resolved"]["arch"], arch)
                self.assertEqual(result["data"]["tables"][0]["rows"][0]["arch_code"], arch)

    def test_unknown_arch_lists_the_valid_ones(self):
        result, code, _ = self.query("specs", "--arch", "9999")
        self.assertEqual(code, 1)
        self.assertEqual(result["ok"], False)
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertIn("3510", result["error"]["details"]["available"][-1])

    def test_ambiguous_arch_is_rejected(self):
        result, code, _ = self.query("specs", "--arch", "Ascend9")  # 前缀同时命中 910、910B、950
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")
        for arch in ("1001", "2201", "3510"):
            self.assertIn(arch, result["error"]["message"])
        result, code, _ = self.query("specs", "--arch", "Ascend910")  # 完整的型号名不算歧义
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["resolved"]["arch"], "1001")

    def test_component_matches_by_full_key_or_unique_suffix(self):
        for key in ("AI_CORE/AIV/UB", "UB"):
            with self.subTest(key=key):
                result, code, _ = self.query("specs", "--arch", "3510", "--component", key, "--metric", "capacity")
                self.assertEqual(code, 0)
                self.assertEqual(result["data"]["resolved"]["component"], "AI_CORE/AIV/UB")

    def test_component_needs_an_arch(self):
        result, code, _ = self.query("specs", "--component", "UB")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")
        self.assertIn("--arch", result["error"]["message"])

    def test_unknown_component_suggests_the_tree(self):
        result, code, _ = self.query("specs", "--arch", "2201", "--component", "NOPE")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertTrue(any("--tree" in action["text"] for action in result["error"]["actions"]))

    def test_ambiguous_component_lists_candidates(self):
        result, code, _ = self.query("paths", "--arch", "2201", "--component", "DCACHE")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")
        self.assertEqual(len(result["error"]["details"]["candidates"]), 2)

    def test_subtree_includes_children(self):
        direct = self.rows("specs", "--arch", "3510", "--component", "AI_CORE/AIV/SIMD_REGISTER_FILE")
        subtree = self.rows("specs", "--arch", "3510", "--component", "AI_CORE/AIV/SIMD_REGISTER_FILE", "--subtree")
        self.assertLess(len(direct), len(subtree))
        self.assertTrue(any(row["subject"].endswith("/VECTOR_REGISTER") for row in subtree))

    def test_product_and_sku_selectors(self):
        products = self.rows("specs", "--product", "Ascend950DT", "--metric", "hbm_bandwidth")
        self.assertEqual([row["display"] for row in products], ["4 TB/s"])
        skus = self.rows("specs", "--sku", "Ascend950PR_9589", "--metric", "cube_core_count")
        self.assertEqual([row["display"] for row in skus], ["32"])
        observed = self.rows("specs", "--sku", "Ascend950PR_9579", "--metric", "usable_capacity")
        self.assertTrue(all(row["subject_kind"] == "sku_component" for row in observed))
        self.assertTrue(all(row["sku_code"] == "Ascend950PR_9579" for row in observed))

    def test_conflicting_selectors_are_rejected(self):
        result, code, _ = self.query("specs", "--product", "Ascend950PR", "--arch", "2201")
        self.assertEqual(code, 2)
        self.assertIn("不一致", result["error"]["message"])


class Filters(Environment):
    def test_conditions_exact_with_and_unconditional(self):
        exact = self.rows("specs", "--arch", "3510", "--component", "UB", "--conditions", "per_aiv+reserve_vf_stack")
        self.assertEqual([row["display"] for row in exact], ["6 KiB"])
        atleast = self.rows("specs", "--arch", "3510", "--component", "UB", "--with", "simd_simt_mix")
        self.assertEqual({row["display"] for row in atleast}, {"224 KiB", "216 KiB"})
        plain = self.rows("specs", "--arch", "3510", "--component", "UB", "--unconditional")
        self.assertTrue(all(row["conditions"] is None for row in plain))
        self.assertGreater(len(plain), 0)

    def test_unknown_condition_and_metric_are_reported(self):
        result, code, _ = self.query("specs", "--conditions", "no_such_condition")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertIn("no_such_condition", result["error"]["details"]["unknown"])
        result, code, _ = self.query("specs", "--metric", "no_such_metric")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_invalid_choice_is_rejected_with_the_valid_values(self):
        result, code, _ = self.query("specs", "--bound", "roughly")
        self.assertEqual(code, 2)
        result, code, _ = self.query("constraints", "--severity", "fatal")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")
        self.assertIn("blocking", process_message(result))

    def test_evidence_and_value_kind_filters(self):
        rows = self.rows("specs", "--evidence", "partial", "--value-kind", "measured")
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(row["evidence"] == "partial" and row["value_kind"] == "measured" for row in rows))

    def test_limit_truncates_and_reports_it(self):
        result, code, _ = self.query("specs", "--arch", "2201", "--limit", "5")
        self.assertEqual(result["data"]["count"], 5)
        self.assertTrue(result["data"]["truncated"])
        result, code, _ = self.query("specs", "--arch", "2201", "--limit", "0")
        self.assertFalse(result["data"]["truncated"])
        self.assertEqual(result["data"]["count"], 63)

    def test_columns_selects_a_subset(self):
        result, code, _ = self.query("specs", "--arch", "3510", "--component", "UB", "--columns", "display,conditions")
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["tables"][0]["columns"], ["display", "conditions"])
        self.assertEqual(set(result["data"]["tables"][0]["rows"][0]), {"display", "conditions"})

    def test_unknown_column_is_rejected(self):
        result, code, _ = self.query("specs", "--columns", "nope")
        self.assertEqual(code, 2)
        self.assertIn("spec_key", result["error"]["details"]["available"])

    def test_human_and_json_differ_in_default_columns(self):
        human, _, _ = self.query("specs", "--arch", "3510", "--component", "UB", "--limit", "1", fmt="human")
        as_json, _, _ = self.query("specs", "--arch", "3510", "--component", "UB", "--limit", "1")
        self.assertIn("source_quote", as_json["data"]["tables"][0]["columns"])
        self.assertNotIn("source_quote", human)

    def test_constraints_by_api_component_and_category(self):
        rows = self.rows("constraints", "--api", "DataCopy")
        self.assertTrue(all("DataCopy" in row["apis"] for row in rows))
        rows = self.rows("constraints", "--arch", "3510", "--component", "L0C")
        self.assertTrue(all("AI_CORE/AIC/L0C" in row["components"] for row in rows))
        rows = self.rows("constraints", "--category", "memory-alignment")
        self.assertTrue(all(row["category_code"] == "memory-alignment" for row in rows))

    def test_api_filter_falls_back_to_substring(self):
        rows = self.rows("constraints", "--api", "CrossCore")
        self.assertGreater(len(rows), 0)
        self.assertTrue(all("CrossCore" in row["apis"] for row in rows))
        result, code, _ = self.query("constraints", "--api", "NoSuchApi")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_paths_by_endpoints_and_status(self):
        rows = self.rows("paths", "--arch", "3510", "--from", "GM", "--to", "L1")
        self.assertEqual([row["path_key"] for row in rows], ["3510-GM-TO-L1"])
        rows = self.rows("paths", "--arch", "3510", "--status", "removed")
        self.assertEqual(len(rows), 4)

    def test_dtype_by_unit_and_type(self):
        rows = self.rows("dtype", "--arch", "3510", "--unit", "CUBE", "--data-type", "half", "--role", "compute")
        self.assertEqual([(row["data_type"], row["paired_data_type"]) for row in rows], [("half", "half")])
        self.assertEqual(rows[0]["matrix_k"], 16)
        # 按数据类型过滤的语义是“参与”：data_type、paired_data_type、baseline_data_type 任一命中
        for alias, count in (("int8", 1), ("S8", 1), ("FP16", 1), ("half", 1), ("fp8_e4m3", 3)):
            with self.subTest(alias=alias):
                self.assertEqual(
                    len(
                        self.rows(
                            "dtype",
                            "--arch",
                            "3510",
                            "--unit",
                            "CUBE",
                            "--data-type",
                            alias,
                            "--role",
                            "compute",
                            "--support",
                            "supported",
                        )
                    ),
                    count,
                )
        result, code, _ = self.query("dtype", "--data-type", "fp8")
        self.assertEqual(code, 1)
        self.assertIn("fp8_e4m3fn_t", result["error"]["details"]["candidates"])
        result, code, _ = self.query("dtype", "--data-type", "nope")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_queue_features_changes_conflicts(self):
        rows = self.rows("queue", "--arch", "3510", "--core", "AIV")
        self.assertTrue(all(row["core_key"] == "AI_CORE/AIV" for row in rows))
        rows = self.rows("features", "--feature", "cube_int4,simt_programming")
        self.assertEqual({row["feature_code"] for row in rows}, {"cube_int4", "simt_programming"})
        rows = self.rows("changes", "--from", "2201", "--to", "3510", "--api", "Fixpipe")
        self.assertTrue(all("Fixpipe" in row["apis"] for row in rows))
        rows = self.rows("conflicts", "--arch", "3510")
        self.assertEqual(len(rows), 5)

    def test_search_matches_every_word_across_domains(self):
        rows = self.rows("search", "UB", "容量", "--limit", "40")
        self.assertGreater(len(rows), 0)
        self.assertGreater(len({row["kind"] for row in rows}), 1)
        rows = self.rows("search", "CrossCoreSetFlag", "--kind", "constraint")
        self.assertTrue(all(row["kind"] == "constraint" for row in rows))

    def test_search_rejects_unknown_domain(self):
        result, code, _ = self.query("search", "x", "--kind", "nonsense")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")

    def test_compare_reports_same_different_and_one_sided(self):
        result, code, _ = self.query("compare", "--a", "2201", "--b", "3510", "--metrics", "capacity")
        self.assertEqual(code, 0)
        relations = {row["relation"] for row in result["data"]["tables"][0]["rows"]}
        self.assertEqual(relations, {"same", "different", "only_b"})
        summary = result["data"]["summary"]  # 各比较结果的计数
        self.assertEqual(sum(summary.values()), result["data"]["count"])
        self.assertGreater(summary["different"], 0)
        self.assertGreater(summary["same"], 0)
        self.assertEqual(result["data"]["relation_labels"]["only_b"], "仅 3510")

    def test_compare_requires_the_same_kind_of_subject(self):
        result, code, _ = self.query("compare", "--a", "2201", "--b", "Ascend950DT")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")

    def test_evidence_card(self):
        tables = self.query("evidence", "3510-ub-capacity")[0]["data"]["tables"]
        source = {row["field"]: row["value"] for row in tables[1]["rows"]}
        self.assertEqual(source["行号（PDF 为页码）"], 86)
        self.assertEqual(source["原文摘录"], "256KB")
        self.assertEqual(source["repo"], "asc-devkit")
        self.assertTrue(source["commit_hash"])

    def test_evidence_prefix_disambiguates_constraint_from_conflict(self):
        conflict = self.query("evidence", "conflict:3510-transpose-l1-to-l0a")[0]["data"]
        constraint = self.query("evidence", "constraint:3510-transpose-l1-to-l0a")[0]["data"]
        self.assertEqual(conflict["kind"], "conflict")
        self.assertEqual(constraint["kind"], "constraint")
        result, code, _ = self.query("evidence", "no-such-key")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_evidence_for_dtype_support(self):
        data = self.query("evidence", "half@AI_CORE/AIV/VECTOR:compute", "--arch", "3510")[0]["data"]
        self.assertEqual(data["kind"], "dtype")
        result, code, _ = self.query("evidence", "half@AI_CORE/AIV/VECTOR:compute")
        self.assertIn(code, (0, 2))  # 多个架构都有这个组合时要求加 --arch

    def test_identity_tree(self):
        result, code, _ = self.query("identity", "--tree")
        self.assertEqual(code, 0)
        tree = [table for table in result["data"]["tables"] if table["title"] == "组件树"][0]["rows"]
        self.assertEqual(len({row["arch_code"] for row in tree}), 5)
        self.assertEqual(sum(1 for row in tree if row["arch_code"] == "3510"), 44)

    def test_dictionary(self):
        result, code, _ = self.query("dictionary")
        self.assertGreaterEqual(result["data"]["count"], 60)
        result, code, _ = self.query("dictionary", "--table", "component_spec")
        entry = result["data"]["entries"][0]
        self.assertEqual(entry["kind"], "table")
        self.assertTrue(all(column["comment"] for column in entry["columns"]))
        foreign = {column["name"]: column["flags"] for column in entry["columns"]}
        self.assertIn("外键 npu_arch(npu_arch_id)", foreign["npu_arch_id"])
        self.assertIn("主键", foreign["spec_id"])
        result, code, _ = self.query("dictionary", "--table", "nope")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")


class Binning(Environment):
    """规格分档（Binning）：规格型号继承档位事实、型号看到哪些档位、编号规则、未登记版本号的解析。"""

    GIB = 1 << 30

    def test_a_sku_inherits_the_facts_of_its_binnings(self):
        rows = self.rows(
            "specs", "--sku", "Ascend950PR_9579", "--metric", "hbm_capacity,l2_cache_capacity,cube_core_count"
        )
        found = {row["metric_code"]: row for row in rows}
        self.assertEqual(found["hbm_capacity"]["display"], "128 GiB")  # 28 核的 SKU 也可以是 128 GB
        self.assertEqual(found["l2_cache_capacity"]["display"], "128 MiB")
        self.assertEqual(found["cube_core_count"]["display"], "28")
        self.assertTrue(all(row["subject_kind"] == "binning" for row in rows))
        self.assertEqual(found["hbm_capacity"]["binning_code"], "950pr-mem128")
        self.assertEqual(found["cube_core_count"]["binning_code"], "950pr-cube28")
        self.assertEqual(found["hbm_capacity"]["source"], "whitepaper-ascend950:14")
        self.assertEqual(found["hbm_capacity"]["evidence"], "verified")
        self.assertEqual(found["l2_cache_capacity"]["evidence"], "partial")  # 带宽、L2 归哪条规格轴是推断
        self.assertEqual(found["l2_cache_capacity"]["source_line"], 15)

    def test_the_same_series_has_sku_with_different_memory_tiers(self):
        def resolved(sku):
            result, code, process = self.query("specs", "--sku", sku)
            self.assertEqual(code, 0, process.stdout + process.stderr)
            return {row["metric_code"]: row for row in result["data"]["resolved"]["parameters"]}, result

        low, _ = resolved("Ascend950PR_957b")
        high, _ = resolved("Ascend950PR_9589")
        for sku, rows, capacity, cube, bandwidth in (
            ("Ascend950PR_957b", low, "内存容量 112 GiB", "28 个 Cube Core", "内存带宽 1.4 TB/s"),
            ("Ascend950PR_9589", high, "内存容量 128 GiB", "32 个 Cube Core", "内存带宽 1.6 TB/s"),
        ):
            with self.subTest(sku=sku):
                self.assertEqual(
                    [rows[metric]["text"] for metric in ("cube_core_count", "hbm_capacity", "hbm_bandwidth")],
                    [cube, capacity, bandwidth],
                )
                self.assertEqual(
                    [rows[metric]["subject_kind"] for metric in ("cube_core_count", "hbm_capacity", "hbm_bandwidth")],
                    ["binning"] * 3,
                )
                self.assertEqual(rows["clock_frequency"]["subject_kind"], "sku")  # 主频是它自己的读数
        # 核数档与内存档是两条轴：28 核的 9579 配 128 GB，32 核的 9589 也是 128 GB，28 核的 957b 配 112 GB
        pairs = {
            sku: (rows["cube_core_count"]["text"], rows["hbm_capacity"]["text"])
            for sku, rows in (
                ("Ascend950PR_9579", resolved("Ascend950PR_9579")[0]),
                ("Ascend950PR_957b", low),
                ("Ascend950PR_9589", high),
            )
        }
        self.assertEqual(
            pairs,
            {
                "Ascend950PR_9579": ("28 个 Cube Core", "内存容量 128 GiB"),
                "Ascend950PR_957b": ("28 个 Cube Core", "内存容量 112 GiB"),
                "Ascend950PR_9589": ("32 个 Cube Core", "内存容量 128 GiB"),
            },
        )

    def test_sku_query_states_which_value_applies(self):
        """同一个指标可能同时有档位的标称值和型号级的实测值：结论里只给按取值顺序采用的那一条，并标明层级。"""
        result, _, _ = self.query("specs", "--sku", "Ascend950PR_957b", "--metric", "hbm_bandwidth")
        self.assertNotIn("parameters", result["data"]["resolved"])  # 按指标收窄时只给明细
        listed = {(row["subject_kind"], row["display"]) for row in result["data"]["tables"][0]["rows"]}
        self.assertEqual(listed, {("binning", "1.4 TB/s"), ("product", "1.1 TB/s")})
        result, _, _ = self.query("specs", "--sku", "Ascend950PR_957b")
        parameters = result["data"]["resolved"]["parameters"]
        bandwidth = [row for row in parameters if row["metric_code"] == "hbm_bandwidth"]
        self.assertEqual(
            [(row["text"], row["subject_kind"], row["subject"], row["source"]) for row in bandwidth],
            [("内存带宽 1.4 TB/s", "binning", "950pr-mem112", "whitepaper-ascend950:14")],
        )
        self.assertIn(
            "Ascend950PR_957b 的关键参数：28 个 Cube Core、56 个 Vector Core、主频 1.65 GHz（partial）、"
            "内存容量 112 GiB、内存带宽 1.4 TB/s（partial）、L2 112 MiB（partial）。",
            result["data"]["conclusion"],
        )
        self.assertIn("自己的读数 > 所属档位 > 型号", result["data"]["conclusion"])
        # 958a 没有登记内存档：容量不给结论，带宽只能给型号级的读数并标明
        result, _, _ = self.query("specs", "--sku", "Ascend950PR_958a")
        self.assertEqual(
            {row["metric_code"]: row["text"] for row in result["data"]["resolved"]["parameters"]},
            {
                "cube_core_count": "32 个 Cube Core",
                "vector_core_count": "64 个 Vector Core",
                "hbm_bandwidth": "内存带宽 1.1 TB/s",
            },
        )
        self.assertIn("内存带宽 1.1 TB/s（型号级，partial）", result["data"]["conclusion"])
        self.assertIn("没有登记：主频、内存容量、L2", result["data"]["conclusion"])
        # 带宽按读、写、拷贝分行时全部列出，按从大到小
        result, _, _ = self.query("specs", "--sku", "Ascend910B2")
        self.assertIn(
            "内存带宽 读 1.537 TB/s（partial）、内存带宽 写 1.495 TB/s（partial）、内存带宽 拷贝 1.258 TB/s（partial）",
            result["data"]["conclusion"],
        )
        text, code, process = self.query("specs", "--sku", "Ascend950PR_957b", "--limit", "1", fmt="human")
        self.assertEqual(code, 0, process.stderr)
        self.assertTrue(text.startswith("Ascend950PR_957b 的关键参数："), text)

    def test_sku_overview_resolves_own_readings_first(self):
        rows = self.rows("identity", "--arch", "3510", table=2)
        row = {row["sku_code"]: row for row in rows}["Ascend950PR_9579"]
        self.assertEqual(row["cube_core_count"], 28)
        self.assertEqual(row["hbm_capacity_bytes"], 128 * self.GIB)
        self.assertEqual(row["binnings"], "950pr-cube28+950pr-mem128")
        # 规格型号自己登记的读数优先于档位的取值：给 9579 补一条自己的容量读数，总览里应换成它
        copy = self.root / "own-reading.sqlite3"
        shutil.copyfile(self.database, copy)
        connection = connect(copy)
        connection.execute(
            "INSERT INTO sku_spec (spec_key, npu_arch_id, sku_id, metric_id, value_numeric, value_text, value_kind,"
            " bound, unit_id, evidence, source_id, source_line) VALUES ('Ascend950PR_9579-own-capacity',"
            " (SELECT npu_arch_id FROM npu_arch WHERE code = '3510'),"
            " (SELECT sku_id FROM sku WHERE code = 'Ascend950PR_9579'),"
            " (SELECT metric_id FROM metric WHERE code = 'hbm_capacity'), ?, '120 GiB', 'measured', 'exact',"
            " (SELECT unit_id FROM unit WHERE code = 'B'), 'partial',"
            " (SELECT source_id FROM source_document WHERE source_key = 'card-950-mixed-die'), 27)",
            (120 * self.GIB,),
        )
        own = connection.execute("SELECT hbm_capacity_bytes FROM v_sku WHERE sku_code = 'Ascend950PR_9579'").fetchone()[
            0
        ]
        connection.close()
        self.assertEqual(own, 120 * self.GIB)

    def test_a_product_sees_the_binnings_that_apply_to_it(self):
        pr = self.rows("specs", "--product", "Ascend950PR", "--metric", "hbm_capacity")
        self.assertEqual(
            sorted(row["binning_code"] for row in pr),
            ["950pr-mem112", "950pr-mem128", "950pr-mem24", "950pr-mem84", "950pr-mem96"],
        )
        # 950DT 全部内存档已由 CANN 9.2.2 platform_config 与 9582 实机回读完成 SKU 归属登记
        dt = self.rows("specs", "--product", "Ascend950DT", "--metric", "hbm_capacity")
        self.assertEqual(
            {row["binning_code"]: row["display"] for row in dt},
            {
                "950dt-mem144": "144 GiB",
                "950dt-mem126": "126 GiB",
                "950dt-mem96": "96 GiB",
                "950dt-mem84": "84 GiB",
                "950dt-mem64": "64 GiB",
                "950dt-mem56": "56 GiB",
                "950dt-mem24": "24 GiB",
                "950dt-mem16": "16 GiB",
            },
        )
        basis = {row["binning_code"]: row["basis"] for row in self.rows("binning", "--product", "Ascend950DT")}
        self.assertEqual(basis["950dt-mem144"], "规格型号登记的归属")
        self.assertEqual(basis["950dt-mem96"], "规格型号登记的归属")
        self.assertEqual(basis["950dt-cube28"], "规格型号登记的归属")
        # A2 系列有多个型号：64 GB 档属于 910B2、910B3，不能摊到 910B4 上
        b4 = self.rows("specs", "--product", "Ascend910B4", "--metric", "hbm_capacity")
        self.assertEqual([row["binning_code"] for row in b4], ["a2-mem32"])
        self.assertEqual(
            [row["binning_code"] for row in self.rows("specs", "--product", "Ascend910B2", "--metric", "hbm_capacity")],
            ["a2-mem64"],
        )

    def test_binning_command(self):
        rows = self.rows("binning", "--product", "Ascend950PR")
        self.assertEqual(
            [row["binning_code"] for row in rows],
            [
                "950pr-cube28",
                "950pr-cube32",
                "950pr-cube36",
                "950pr-cube4",
                "950pr-mem112",
                "950pr-mem128",
                "950pr-mem24",
                "950pr-mem84",
                "950pr-mem96",
            ],
        )
        row = rows[5]
        self.assertEqual((row["axis"], row["axis_name"]), ("memory", "内存档"))
        self.assertEqual((row["cube_core_count"], row["vector_core_count"]), (None, None))
        self.assertEqual((row["hbm"], row["bandwidth"], row["l2"]), ("128 GiB", "1.6 TB/s", "128 MiB"))
        self.assertEqual(row["skus"], "Ascend950PR_9579, Ascend950PR_9589, Ascend950PR_9599")
        self.assertEqual(row["evidence"], "verified")
        self.assertEqual(row["basis"], "规格型号登记的归属")
        self.assertEqual(row["notes"], "白皮书表 3-1 按 128/112 两个内存档列出容量。")
        # 整个架构的核数档：950PR 与 950DT 各自成档
        cores = self.rows("binning", "--arch", "3510", "--axis", "ai_core")
        self.assertEqual(
            [(row["binning_code"], row["cube_core_count"], row["sku_count"]) for row in cores],
            [
                ("950pr-cube28", 28, 5),
                ("950pr-cube32", 32, 5),
                ("950pr-cube36", 36, 3),
                ("950pr-cube4", 4, 1),
                ("950dt-cube28", 28, 8),
                ("950dt-cube32", 32, 8),
                ("950dt-cube36", 36, 6),
                ("950dt-cube8", 8, 2),
            ],
        )
        self.assertIsInstance(cores[0]["cube_core_count"], int)
        facts = self.rows("specs", "--binning", "950pr-cube28", "--metric", "total_compute_rate")
        self.assertEqual(len(facts), 5)
        self.assertTrue(all(row["subject"] == "950pr-cube28" and row["subject_kind"] == "binning" for row in facts))
        result, code, _ = self.query("binning", "--product", "Ascend950PR_9589")  # 规格型号不是型号
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_unregistered_sku_is_parsed_by_the_code_rule(self):
        result, code, process = self.query("specs", "--sku", "Ascend950PR_957e", "--metric", "cube_core_count")
        self.assertEqual(code, 0, process.stdout + process.stderr)
        rows = result["data"]["tables"][0]["rows"]
        self.assertEqual(
            [(row["subject_kind"], row["subject"], row["display"]) for row in rows], [("binning", "950pr-cube28", "28")]
        )
        resolved = result["data"]["resolved"]
        self.assertEqual((resolved["sku"], resolved["arch"]), ("Ascend950PR_957e", "3510"))
        self.assertEqual(
            (resolved["binnings"], resolved["registered"], resolved["rule"]), (["950pr-cube28"], False, "950pr-suffix")
        )
        joined = "\n".join(result["warnings"])
        self.assertIn("没有登记", joined)
        self.assertIn("编号规则 950pr-suffix", joined)
        self.assertIn("partial", joined)
        self.assertIn("npu-smi info -t soc_version", joined)
        self.assertIn("内存档无法从编号确定", joined)
        result, code, _ = self.query("specs", "--sku", "Ascend950DT_95B1", "--metric", "cube_core_count")
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["count"], 0)
        self.assertTrue(any("core=B" in text for text in result["warnings"]))
        result, code, _ = self.query("specs", "--sku", "Ascend950XX_1234", "--metric", "cube_core_count")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_registered_names_win_over_the_rule_and_case_is_folded(self):
        result, _, _ = self.query("specs", "--sku", "ascend950pr_9589", "--metric", "cube_core_count")
        self.assertTrue(result["data"]["resolved"]["sku"], "Ascend950PR_9589")
        self.assertEqual(result["data"]["resolved"]["binnings"], ["950pr-cube32", "950pr-mem128"])
        self.assertTrue(any("不区分大小写" in text for text in result["warnings"]))
        rows = self.rows("specs", "--sku", "Ascend910B4-1", "--metric", "cube_core_count")
        self.assertEqual([row["display"] for row in rows], ["20"])
        rows = self.rows("specs", "--sku", "Ascend910_9382", "--metric", "cube_core_count")
        self.assertEqual([(row["display"], row["conditions"]) for row in rows], [("24", "per_die")])

    def test_a3_is_modelled_per_die(self):
        rows = self.rows("specs", "--sku", "Ascend910_9391", "--metric", "cube_core_count,hbm_capacity")
        self.assertEqual(
            {row["metric_code"]: (row["display"], row["conditions"]) for row in rows},
            {"cube_core_count": ("24", "per_die"), "hbm_capacity": ("64 GiB", "per_die")},
        )
        scope = self.rows("specs", "--arch", "2201", "--metric", "device_scope")
        self.assertIn(("Ascend910_93", "die"), [(row["subject"], row["value_text"]) for row in scope])
        scope = self.rows("specs", "--arch", "3510", "--metric", "device_scope,ai_die_count")
        self.assertEqual(
            {(row["subject"], row["metric_code"]): row["display"] for row in scope},
            {
                ("Ascend950PR", "device_scope"): "package",
                ("Ascend950DT", "device_scope"): "package",
                ("Ascend950PR", "ai_die_count"): "2",
                ("Ascend950DT", "ai_die_count"): "2",
            },
        )

    def test_sku_names_resolve_to_their_arch_and_suggest_the_sku_selector(self):
        result, code, _ = self.query("specs", "--arch", "Ascend950PR_957b", "--metric", "hbm_capacity", "--limit", "3")
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["resolved"]["arch"], "3510")
        self.assertTrue(any("--sku Ascend950PR_957b" in text for text in result["warnings"]))

    def test_comparing_skus_compares_the_resolved_facts(self):
        result, code, _ = self.query(
            "compare", "--a", "Ascend950PR_957b", "--b", "Ascend950PR_9589", "--metrics", "hbm_capacity,cube_core_count"
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            result["data"]["resolved"]["a"], {"kind": "sku", "code": "Ascend950PR_957b", "sku_code": "Ascend950PR_957b"}
        )
        rows = result["data"]["tables"][0]["rows"]
        self.assertEqual(
            {row["metric_code"]: row["relation"] for row in rows},
            {"hbm_capacity": "different", "cube_core_count": "different"},
        )
        self.assertEqual(
            {row["metric_code"]: (row["Ascend950PR_957b"], row["Ascend950PR_9589"]) for row in rows},
            {"hbm_capacity": ("112 GiB", "128 GiB"), "cube_core_count": ("28", "32")},
        )

    def test_comparing_products_puts_each_sides_tiers_in_the_cell(self):
        """比较型号时，单元格列出型号自身的取值和各适用规格分档的取值；档位上不同的指标不能归结为一个数。"""
        result, code, _ = self.query(
            "compare",
            "--a",
            "Ascend950PR",
            "--b",
            "Ascend950DT",
            "--metrics",
            "l2_cache_capacity,hbm_bandwidth,memory_module_count,cube_core_count",
        )
        self.assertEqual(code, 0)
        rows = {row["metric_code"]: row for row in result["data"]["tables"][0]["rows"]}
        self.assertEqual(
            rows["l2_cache_capacity"]["Ascend950PR"],
            "112 MiB（950pr-mem112）；128 MiB（950pr-mem128）；16 MiB（950pr-mem24）；96 MiB（950pr-mem96）",
        )
        self.assertEqual(rows["l2_cache_capacity"]["Ascend950DT"], "128 MiB（型号级）")
        self.assertEqual(rows["l2_cache_capacity"]["relation"], "tiered")  # 不能读成“950PR 没有 L2 规格”
        self.assertEqual(
            rows["hbm_bandwidth"]["Ascend950PR"],
            "1.1 TB/s（型号级）；1.4 TB/s（950pr-mem112）；1.6 TB/s（950pr-mem128）",
        )
        self.assertEqual(rows["hbm_bandwidth"]["Ascend950DT"], "4 TB/s（型号级）")
        self.assertEqual(rows["hbm_bandwidth"]["a_source"], "card-950pr-target:82、whitepaper-ascend950:14")
        self.assertEqual(
            (
                rows["memory_module_count"]["Ascend950PR"],
                rows["memory_module_count"]["Ascend950DT"],
                rows["memory_module_count"]["relation"],
            ),
            ("8", "4", "different"),
        )
        self.assertEqual(
            rows["cube_core_count"]["Ascend950DT"],
            "28（950dt-cube28）；32（950dt-cube32）；36（950dt-cube36）；8（950dt-cube8）",
        )
        self.assertEqual(result["data"]["relation_labels"]["tiered"], "随规格分档变化")
        self.assertEqual(result["data"]["summary"], {"same": 0, "different": 1, "only_a": 0, "only_b": 0, "tiered": 3})
        self.assertEqual(
            set(result["data"]["resolved"]["a"]["binnings"]),
            {
                "950pr-cube28",
                "950pr-cube32",
                "950pr-cube36",
                "950pr-cube4",
                "950pr-mem112",
                "950pr-mem128",
                "950pr-mem24",
                "950pr-mem84",
                "950pr-mem96",
            },
        )
        self.assertIn("specs --sku", result["data"]["hint"])
        # 两个系列里都有多个型号时，不能把别的型号的档位算进来
        rows = self.rows(
            "compare", "--a", "Ascend910B3", "--b", "Ascend910B4", "--metrics", "hbm_capacity,cube_core_count"
        )
        self.assertEqual(
            {row["metric_code"]: (row["Ascend910B3"], row["Ascend910B4"]) for row in rows},
            {
                "cube_core_count": ("20（a2-cube20）", "20（a2-cube20）"),
                "hbm_capacity": ("64 GiB（a2-mem64）", "32 GiB（a2-mem32）"),
            },
        )
        self.assertNotIn("conclusion", self.query("compare", "--a", "Ascend910B3", "--b", "Ascend910B4")[0]["data"])

    def test_code_rules_are_listed_and_searchable(self):
        rules = self.rows("identity", "--arch", "A5", table=4)
        self.assertEqual([row["rule"] for row in rules], ["950dt-suffix", "950pr-suffix"])
        self.assertEqual(rules[1]["pattern"], "^Ascend950PR_95(?P<core>[0-9A-Za-z])[0-9A-Za-z]$")
        self.assertEqual(
            rules[1]["segments"], "core=0→950pr-cube4；core=7→950pr-cube28；core=8→950pr-cube32；core=9→950pr-cube36"
        )
        self.assertEqual((rules[1]["evidence"], rules[1]["source"]), ("partial", "ir-target-spec:291"))
        found = self.rows("search", "9581", "--kind", "code_rule")
        self.assertEqual(
            [(row["key"], row["detail"], row["source"]) for row in found],
            [("950dt-suffix:core=8", "规格分档 950dt-cube32", "ir-target-spec:436")],
        )
        titles = [table["title"] for table in self.query("identity")[0]["data"]["tables"]]
        self.assertEqual(titles, ["架构", "系列与型号", "规格型号", "规格分档", "编号规则"])
        commands = set()
        for table in self.query("discover", "--arch", "3510")[0]["data"]["tables"]:
            for row in table["rows"]:
                if "command" in row:
                    commands.add(row["command"])
        self.assertIn("binning", commands)

    def test_the_old_tier_conditions_are_gone(self):
        result, code, _ = self.query("specs", "--conditions", "tier_32cube")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")
        discover = self.query("discover", "--arch", "2201")[0]["data"]["tables"]
        conditions = next(table for table in discover if table["title"].startswith("条件编码"))["rows"]
        self.assertIn("per_die", {row["code"] for row in conditions})
        self.assertFalse({"tier_28cube", "tier_32cube", "tier_36cube"} & {row["code"] for row in conditions})
        metric_rows = next(table for table in discover if table["title"].startswith("指标编码"))["rows"]
        metrics = {row["code"] for row in metric_rows}
        self.assertTrue({"ai_die_count", "device_scope"} <= metrics)
        coverage = next(table for table in discover if table["title"].startswith("各架构登记的事实数"))["columns"]
        self.assertIn("binning_specs", coverage)


class ReadOnlySql(Environment):
    REJECTED = [
        "DELETE FROM component_spec",
        "UPDATE component_spec SET value_numeric = 1",
        "INSERT INTO component_spec (spec_key) VALUES ('x')",
        "DROP TABLE component_spec",
        "CREATE TABLE t (x)",
        "ALTER TABLE component_spec ADD COLUMN x",
        "VACUUM",
        "VACUUM INTO '/tmp/nowhere.sqlite'",
        "REINDEX",
        "ANALYZE",
        "PRAGMA journal_mode",
        "PRAGMA user_version = 3",
        "ATTACH DATABASE '/tmp/nowhere.sqlite' AS other",
        "DETACH DATABASE main",
        "BEGIN",
        "COMMIT",
        "SELECT 1; DELETE FROM component_spec",
        "SELECT 1; ATTACH DATABASE '/tmp/nowhere.sqlite' AS other",
        "WITH x AS (SELECT 1) INSERT INTO component_spec (spec_key) VALUES ('x')",
        "WITH x AS (SELECT 1) DELETE FROM component_spec",
        "WITH x AS (SELECT 1) UPDATE component_spec SET value_numeric = 1",
        "/* 注释 */ DELETE FROM component_spec",
        "\n\t DELETE FROM component_spec",
        "SELECT replace('a', 'a', 'b'); DELETE FROM component_spec",
        "EXPLAIN DELETE FROM component_spec",
        "VALUES (1); DELETE FROM component_spec",
        "SELECT * FROM pragma_table_info('component_spec')",
        "select * from PRAGMA_FOREIGN_KEY_LIST ('component_spec')",
    ]

    def test_rejected_statements(self):
        for statement in self.REJECTED:
            with self.subTest(statement=statement):
                result, code, process = self.query("sql", statement)
                self.assertEqual(code, 2, process.stdout)
                self.assertEqual(result["ok"], False)
                self.assertEqual(result["error"]["code"], "invalid_argument")

    def test_accepted_statements(self):
        statements = [
            "SELECT 1 AS one",
            "SELECT ';' AS semi, 'a--b' AS dash, 2 /* ; */ AS two",
            "-- 只是一条查询\nSELECT 2 AS two",
            "SELECT replace('abc', 'b', 'x') AS replaced, printf('%d', 7) AS printed",
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 5) SELECT sum(n) AS total FROM r",
            "VALUES (1), (2)",
            "SELECT count(*) AS n FROM v_spec WHERE arch_code = '3510';",
            'SELECT "spec_key" FROM v_spec LIMIT 1',
            "SELECT 'pragma_table_info(x)' AS text, replace('a', 'a', 'b') AS replaced",
        ]
        for statement in statements:
            with self.subTest(statement=statement):
                result, code, process = self.query("sql", statement)
                self.assertEqual(code, 0, process.stdout + process.stderr)
                self.assertEqual(result["data"]["count"] > 0, True)

    def test_sql_error_is_reported_as_invalid_argument(self):
        for statement in (
            "SELECT no_such_column FROM v_spec",
            "SELECT * FROM no_such_table",
            "SELECT 1 +",
            "SELECT 'unterminated",
            "SELECT load_extension('/tmp/x')",
        ):
            with self.subTest(statement=statement):
                result, code, _ = self.query("sql", statement)
                self.assertEqual(code, 2)
                self.assertEqual(result["error"]["code"], "invalid_argument")

    def test_empty_sql_is_rejected(self):
        result, code, _ = self.query("sql", "")
        self.assertEqual(code, 2)
        result, code, _ = self.query("sql", "--model-root")
        self.assertEqual(code, 2)

    def test_slow_query_is_interrupted(self):
        result, code, _ = self.query(
            "sql",
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT sum(n) FROM r",
            "--timeout",
            "0.5",
        )
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "timeout")

    def test_database_file_is_untouched_by_queries(self):
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        for statement in self.REJECTED[:8] + ["SELECT count(*) FROM v_spec"]:
            self.query("sql", statement)
            self.query("specs", "--limit", "3")
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).hexdigest(), before)

    def test_check_statement_guard_directly(self):
        for statement in ("SELECT 1", "  with x as (select 1) select * from x", "values(1)"):
            self.assertEqual(query.check_single_statement(statement), statement)
        for statement in (
            "select 1; select 2",
            "delete from t",
            "with x as (select 1) replace into t values (1)",
            "replace into t values (1)",
            "update t set x = 1 where 1;",
        ):
            with self.subTest(statement=statement), self.assertRaises(query.QueryError):
                query.check_single_statement(statement)


class Sources(Environment):
    def test_listing_without_roots_is_not_a_verification(self):
        result, code, _ = self.query("sources")
        self.assertEqual(code, 0)
        rows = result["data"]["tables"][0]["rows"]
        self.assertEqual(len(rows), 44)
        self.assertTrue(all(row["local_path"] is None and row["status"] == "unchecked" for row in rows))
        self.assertIn("--verify-root", result["data"]["hint"])

    def test_3510_instruction_throughput_and_oncore_ports(self):
        rows = self.rows("throughput", "--arch", "3510", "--op", "exp", "--dtype", "fp32")
        self.assertGreaterEqual(len(rows), 3)
        by_layer = {(r["api_layer"], r["value_kind"]): r for r in rows}
        self.assertEqual(by_layer[("reg_api", "declared")]["throughput"], 16.0)
        self.assertEqual(by_layer[("simt_api", "declared")]["throughput"], 32.0)
        self.assertEqual(by_layer[("reg_api", "measured")]["throughput"], 0.4996)

        ub_ports = self.rows("specs", "--arch", "3510", "--component", "UB", "--metric", "subbanks_per_bank,subbank_width,ub_vl_reads_per_cycle")
        by_m = {r["metric_code"]: r["value_numeric"] for r in ub_ports}
        self.assertEqual(by_m, {"subbanks_per_bank": 4.0, "subbank_width": 8.0, "ub_vl_reads_per_cycle": 2.0})

    def test_3510_ssbuffer_and_oncore_verified_facts(self):
        result, code, _ = self.query("specs", "--arch", "3510", "--component", "SSBUFFER")
        self.assertEqual(code, 0)
        by_key = {row["spec_key"]: row for row in result["data"]["tables"][0]["rows"]}
        self.assertEqual(by_key["3510-ssbuffer-capacity"]["value_numeric"], 3072.0)
        self.assertEqual(by_key["3510-ssbuffer-capacity"]["evidence"], "verified")
        self.assertEqual(by_key["3510-ssbuffer-capacity-non-mix"]["value_numeric"], 1024.0)
        self.assertEqual(by_key["3510-ssbuffer-alignment"]["value_numeric"], 32.0)

        warp_res, code, _ = self.query("specs", "--arch", "3510", "--metric", "warp_size")
        self.assertEqual(code, 0)
        self.assertEqual(warp_res["data"]["tables"][0]["rows"][0]["value_numeric"], 32.0)

        cons_res, code, _ = self.query("constraints", "--arch", "3510")
        self.assertEqual(code, 0)
        codes = {row["code"] for row in cons_res["data"]["tables"][0]["rows"]}
        self.assertTrue({
            "3510-ssbuffer-alignment-and-dirty",
            "3510-ssbuffer-mix-mode-sharing",
            "3510-reg-write-and-ub-vl-port-limit",
            "3510-ub-subbank-gather-scatter",
            "3510-vf-stack-limit-and-reg-spill",
            "3510-vf-loop-induction-uint16",
            "3510-addrspace-pointer-deref",
        }.issubset(codes))

    def test_3510_vf_language_hard_constraints(self):
        rows = self.rows("constraints", "--arch", "dav-3510", "--category", "language")
        by_code = {row["code"]: row for row in rows}
        self.assertEqual(set(by_code), {"3510-vf-loop-induction-uint16", "3510-addrspace-pointer-deref"})
        self.assertEqual(by_code["3510-vf-loop-induction-uint16"]["severity"], "blocking")
        self.assertEqual(by_code["3510-vf-loop-induction-uint16"]["evidence"], "verified")
        self.assertIn("uint16_t", by_code["3510-vf-loop-induction-uint16"]["statement"])
        self.assertIn("for (uint16_t i = 0; i < repeat_times; ++i)", by_code["3510-vf-loop-induction-uint16"]["recommendation"])
        self.assertEqual(by_code["3510-addrspace-pointer-deref"]["severity"], "blocking")
        self.assertEqual(by_code["3510-addrspace-pointer-deref"]["evidence"], "verified")
        self.assertIn("不具备标量直接访问能力", by_code["3510-addrspace-pointer-deref"]["statement"])
        self.assertIn("__cbuf__", by_code["3510-addrspace-pointer-deref"]["statement"])

    def test_3510_vf_stack_and_vector_register_budget_facts(self):
        # 显式 --max-chars 0 全量查 specs --arch dav-3510 优先返回组件规格，确保 VF 栈、矢量寄存器与安全水位完整返回
        result, code, process = self.query("specs", "--arch", "dav-3510", "--max-chars", "0")
        self.assertEqual(code, 0, process.stdout + process.stderr)
        rows = result["data"]["tables"][0]["rows"]
        self.assertEqual(rows[0]["subject_kind"], "component")
        by_key = {row["spec_key"]: row for row in rows if row["subject_kind"] == "component"}
        self.assertEqual(by_key["3510-ub-reserved-vf-stack"]["value_numeric"], 6144.0)
        self.assertEqual(by_key["3510-ub-reserved-vf-stack"]["evidence"], "verified")
        self.assertEqual(by_key["3510-vectorregister-count"]["value_numeric"], 32.0)
        self.assertEqual(by_key["3510-vectorregister-count"]["evidence"], "verified")
        self.assertEqual(by_key["3510-vectorregister-safe-live-count"]["value_numeric"], 24.0)
        self.assertEqual(by_key["3510-vectorregister-safe-live-count"]["bound"], "max")
        self.assertEqual(by_key["3510-vectorregister-safe-live-count"]["evidence"], "partial")

        # 默认 --max-chars 下 specs --arch dav-3510 保持紧凑合法 JSON 且首行仍为 component
        capped, code, process = self.query("specs", "--arch", "dav-3510")
        self.assertEqual(code, 0, process.stdout + process.stderr)
        self.assertLessEqual(len(process.stdout.rstrip("\n")), query.DEFAULT_MAX_CHARS)
        self.assertEqual(capped["data"]["tables"][0]["rows"][0]["subject_kind"], "component")

        cons = self.rows("constraints", "--arch", "dav-3510", "--component", "UB")
        vf_cons = [row for row in cons if row["code"] == "3510-vf-stack-limit-and-reg-spill"]
        self.assertEqual(len(vf_cons), 1)
        self.assertEqual(vf_cons[0]["severity"], "blocking")
        self.assertEqual(vf_cons[0]["evidence"], "partial")
        self.assertIn("6144", vf_cons[0]["statement"])
        self.assertIn("24", vf_cons[0]["recommendation"])

        human, code, process = run_cli("specs", "--arch", "dav-3510", database=self.database, fmt="human")
        self.assertEqual(code, 0, process.stderr)
        self.assertLessEqual(len(human), query.DEFAULT_MAX_CHARS)
        self.assertIn("reserved_capacity", human)
        self.assertIn("6 KiB", human)
        self.assertIn("register_count", human)
        self.assertIn("vector_reg_safe_live_count", human)

    def test_max_chars_compact_and_multi_op_throughput_budget(self):
        # 1. constraints --arch 3510 默认在 human 与 json 下均控制在 <= DEFAULT_MAX_CHARS 且保留完整约束码
        c_json, code, proc = self.query("constraints", "--arch", "3510")
        self.assertEqual(code, 0, proc.stderr)
        self.assertLessEqual(len(proc.stdout.rstrip("\n")), query.DEFAULT_MAX_CHARS)
        self.assertGreaterEqual(len(c_json["data"]["tables"][0]["rows"]), 50)

        c_human, code, proc = run_cli("constraints", "--arch", "3510", database=self.database, fmt="human")
        self.assertEqual(code, 0, proc.stderr)
        self.assertLessEqual(len(c_human), query.DEFAULT_MAX_CHARS)
        self.assertIn("3510-vf-stack-limit-and-reg-spill", c_human)

        # 2. throughput --op 支持逗号多值与 --dtype 别名，一次返回多指令紧凑表
        tp_rows = self.rows("throughput", "--arch", "3510", "--exec-model", "simd", "--op", "exp,div,mul", "--dtype", "float")
        ops_found = {r["op_name"] for r in tp_rows}
        self.assertTrue({"exp", "div", "mul"}.issubset(ops_found), ops_found)

        tp_human, code, proc = run_cli(
            "throughput", "--arch", "3510", "--exec-model", "simd", "--op", "exp,div,mul", "--dtype", "fp32", "--compact",
            database=self.database, fmt="human",
        )
        self.assertEqual(code, 0, proc.stderr)
        self.assertLessEqual(len(tp_human), query.DEFAULT_MAX_CHARS)
        self.assertIn("|", tp_human)

        # 3. 显式 --limit 1000 自动放开默认 max_chars（兼容 P0 hardware_probe.py 全量抓取）
        probe_res, code, proc = self.query("specs", "--arch", "3510", "--limit", "1000")
        self.assertEqual(code, 0, proc.stderr)
        self.assertGreater(len(probe_res["data"]["tables"][0]["rows"]), 200)
        self.assertFalse(probe_res["data"].get("truncated"))

        # 4. search 支持 | 或逻辑，且非法 --max-chars 返回 exit 2
        or_res, code, proc = self.query("search", "threads|线程数|warp", "--arch", "3510")
        self.assertEqual(code, 0, proc.stderr)
        self.assertGreater(len(or_res["data"]["tables"][0]["rows"]), 0)
        self.assertLessEqual(len(proc.stdout.rstrip("\n")), query.DEFAULT_MAX_CHARS)

        _, bad_neg, _ = self.query("constraints", "--arch", "3510", "--max-chars", "-1")
        self.assertEqual(bad_neg, 2)
        _, bad_tiny, _ = self.query("constraints", "--arch", "3510", "--max-chars", "64")
        self.assertEqual(bad_tiny, 2)

    def test_3510_live_9582_and_verified_mx_buffers(self):
        mx_res, code, _ = self.query("specs", "--arch", "3510", "--component", "L0A_MX", "--metric", "capacity")
        self.assertEqual(code, 0)
        self.assertEqual(mx_res["data"]["tables"][0]["rows"][0]["value_numeric"], 4096.0)
        self.assertEqual(mx_res["data"]["tables"][0]["rows"][0]["evidence"], "verified")

        mx_b, code, _ = self.query("specs", "--arch", "3510", "--component", "L0B_MX", "--metric", "capacity")
        self.assertEqual(code, 0)
        self.assertEqual(mx_b["data"]["tables"][0]["rows"][0]["value_numeric"], 4096.0)
        self.assertEqual(mx_b["data"]["tables"][0]["rows"][0]["evidence"], "verified")

        dt_res, code, _ = self.query("specs", "--sku", "Ascend950DT_9582")
        self.assertEqual(code, 0)
        params = {row["metric_code"]: row["text"] for row in dt_res["data"]["resolved"]["parameters"]}
        self.assertEqual(params["cube_core_count"], "32 个 Cube Core")
        self.assertEqual(params["hbm_capacity"], "内存容量 96 GiB")
        self.assertEqual(params["clock_frequency"], "主频 1.65 GHz")
        self.assertEqual(params["l2_cache_capacity"], "L2 128 MiB")

        obs = self.rows("specs", "--sku", "Ascend950DT_9582", "--metric", "usable_capacity")
        obs_by_sub = {row["subject"]: row["value_numeric"] for row in obs}
        self.assertEqual(obs_by_sub["AI_CORE/AIV/UB"], 253952.0)
        self.assertEqual(obs_by_sub["AI_CORE/AIC/L1"], 524288.0)
        self.assertEqual(obs_by_sub["AI_CORE/AIC/L0C"], 262144.0)
        self.assertEqual(obs_by_sub["AI_CORE/AIC/BIAS_TABLE"], 4096.0)
        self.assertEqual(obs_by_sub["AI_CORE/AIC/FIXPIPE_BUFFER"], 4096.0)

    def test_unknown_root_name_lists_valid_ones(self):
        result, code, _ = self.query("sources", "--verify-root", "nope=/tmp")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertIn("asc-devkit", result["error"]["details"]["repositories"])
        self.assertIn("whitepaper", result["error"]["details"]["repositories"])
        result, code, _ = self.query("sources", "--verify-root", "asc-devkit")
        self.assertEqual(code, 2)

    def test_missing_file_and_hash_mismatch(self):
        result, code, _ = self.query("sources", "--verify-root", "devkit-arch-3510=/nonexistent/file.md")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "state_invalid")
        row = [row for row in result["data"]["tables"][0]["rows"] if row["source_key"] == "devkit-arch-3510"][0]
        self.assertEqual(row["status"], "not_found")
        target = self.root / "wrong.md"
        target.write_text("这不是原文\n", encoding="utf-8")
        result, code, _ = self.query("sources", "--verify-root", f"devkit-arch-3510={target}")
        self.assertEqual(code, 1)
        row = [row for row in result["data"]["tables"][0]["rows"] if row["source_key"] == "devkit-arch-3510"][0]
        self.assertEqual(row["hash_ok"], False)
        self.assertEqual(row["status"], "hash_mismatch")

    def test_quote_check_uses_the_same_normalisation_as_the_build(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        source = dict(connection.execute("SELECT * FROM v_source WHERE source_key = 'devkit-arch-3510'").fetchone())
        # 用数据库里登记的行号与摘录重建一份“原文”，哈希按登记值放行，复核必须全部通过
        lines = {}
        for table, sql, count in query.FACT_SELECTS:
            for _key, line, quote in connection.execute(sql, (source["source_id"],) * count):
                lines.setdefault(line, []).append(quote or "这一行只有行号，没有登记摘录")
        text = "\n".join(
            "**`" + "` **".join(lines.get(number, ["占位"])) + "`**" for number in range(1, max(lines) + 1)
        )
        rebuilt = self.root / "rebuilt.md"
        rebuilt.write_text(text, encoding="utf-8")
        original = query.sha256_of

        def fake_sha256(_path):
            return source["sha256"]

        query.sha256_of = fake_sha256
        try:
            result = query.verify_source(connection, source, {"devkit-arch-3510": rebuilt}, {})
        finally:
            query.sha256_of = original
        connection.close()
        self.assertEqual(result["status"], "verified", result["problems"][:3])
        self.assertEqual(result["facts_checked"], sum(map(len, lines.values())))
        self.assertEqual(result["facts_ok"], sum(map(len, lines.values())))
        self.assertEqual(result["facts_checked"], source["fact_count"])

    def test_tampered_quote_is_detected(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        source = dict(connection.execute("SELECT * FROM v_source WHERE source_key = 'devkit-arch-3510'").fetchone())
        rebuilt = self.root / "tampered.md"
        rebuilt.write_text("什么都没有\n", encoding="utf-8")
        original = query.sha256_of

        def fake_sha256(_path):
            return source["sha256"]

        query.sha256_of = fake_sha256
        try:
            result = query.verify_source(connection, source, {"devkit-arch-3510": rebuilt}, {})
        finally:
            query.sha256_of = original
        connection.close()
        self.assertEqual(result["status"], "quote_mismatch")
        self.assertGreater(len(result["problems"]), 100)
        self.assertTrue(
            all("找不到" in problem["reason"] or "超出" in problem["reason"] for problem in result["problems"])
        )

    def test_every_table_with_a_source_is_covered_by_the_verifier(self):
        connection = sqlite3.connect(self.database)
        tables = set()
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({name})")}
            if name != "source_document" and columns & {"source_id", "source_a_id", "source_b_id"}:
                tables.add(name)
        connection.close()
        self.assertEqual(tables, {table for table, _, _ in query.FACT_SELECTS})

    def test_normalisation_ignores_markdown_and_whitespace_only(self):
        self.assertEqual(query.squash(query.plain("[UB](x.md) 容量 **256KB**<br>下一行")), "UB容量256KB下一行")
        self.assertEqual(query.plain("a &lt;b> c"), "a <b> c")
        self.assertEqual(query.plain("x \\> y"), "x > y")
        self.assertEqual(query.plain("<div>`code`</div>"), "code")


class Failures(Environment):
    def test_usage_errors_use_exit_code_two_and_json_envelope(self):
        result, code, _ = self.query("no-such-command")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "invalid_argument")
        result, code, _ = self.query()
        self.assertEqual(code, 2)
        result, code, _ = self.query("specs", "--limit", "abc")
        self.assertEqual(code, 2)
        text, code, process = self.query("specs", "--limit", "abc", fmt="human")
        self.assertEqual(code, 2)
        self.assertIn("原因码：invalid_argument", process.stderr)

    def test_real_command_line_processes_behave_the_same(self):
        result, code, process = run_cli(
            "specs", "--arch", "3510", "--component", "UB", "--metric", "capacity", database=self.database
        )
        self.assertEqual(code, 0, process.stderr)
        self.assertEqual(result["data"]["count"], 2)
        result, code, process = run_cli("specs", "--arch", "nope", database=self.database)
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")
        text, code, process = run_cli(
            "specs", "--arch", "3510", "--component", "UB", "--limit", "3", database=self.database, fmt="human"
        )
        self.assertEqual(code, 0, process.stderr)
        self.assertIn("AI_CORE/AIV/UB", text)
        text, code, process = run_cli("--help", database=None, fmt=None)
        self.assertEqual(code, 0)
        self.assertIn("discover", text)

    def test_missing_database_file(self):
        result, code, _ = run_query("discover", database=self.root / "missing.sqlite3")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_found")

    def test_foreign_database_is_rejected(self):
        other = self.root / "other.sqlite3"
        sqlite3.connect(other).close()
        result, code, _ = run_query("discover", database=other)
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "state_invalid")

    def test_tampered_database_fails_check(self):
        tampered = self.root / "tampered.sqlite3"
        shutil.copyfile(self.database, tampered)
        connection = connect(tampered)
        connection.execute("UPDATE component_spec SET source_quote = NULL WHERE spec_key = '3510-ub-capacity'")
        connection.commit()
        connection.close()
        result, code, _ = run_query("check", database=tampered)
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "state_invalid")
        failed = [row for row in result["data"]["tables"][0]["rows"] if row["status"] == "未通过"]
        self.assertEqual([row["check_name"] for row in failed], ["采信程度为 verified 的规格必须带原文摘录"])

    def test_check_passes_on_a_fresh_database(self):
        result, code, _ = self.query("check")
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["failed"], 0)
        self.assertEqual(result["data"]["passed"], 35)
        self.assertEqual(result["data"]["count"], 35)


class StaticChecks(Environment):
    def test_public_scripts_parse_as_python_310(self):
        scripts = [MODULE / "query.py", MODULE / "build_db.py", *sorted((MODULE / "scripts").glob("*.py"))]
        self.assertGreaterEqual(len(scripts), 4)
        for script in scripts:
            with self.subTest(script=script):
                ast.parse(script.read_text(encoding="utf-8"), feature_version=(3, 10))

    def test_error_codes_are_valid_common_codes(self):
        self.assertTrue(query.COMMON_CODES)
        for code in query.COMMON_CODES:
            self.assertRegex(code, r"^[a-z][a-z0-9_]*$")

    def test_query_imports_only_the_standard_library_and_the_loader(self):
        tree = ast.parse((MODULE / "query.py").read_text(encoding="utf-8"))
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                modules.add(node.module.split(".")[0])
        self.assertEqual(modules - set(__import__("sys").stdlib_module_names) - {"build_db"}, set())

    def test_every_command_has_a_handler_and_a_description(self):
        parser = query.build_parser()
        choices = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction)).choices
        self.assertEqual(set(choices), set(query.HANDLERS) | {"build"})
        self.assertEqual({name for name, _, _ in query.COMMANDS}, set(query.HANDLERS) | {"build"})
        for name, usage, purpose in query.COMMANDS:
            self.assertTrue(usage.startswith(name), usage)
            self.assertTrue(purpose, name)
