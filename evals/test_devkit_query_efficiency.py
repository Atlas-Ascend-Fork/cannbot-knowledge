# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------
"""Warm query reuse and small consumer views retain integrity and evidence."""
from __future__ import annotations

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from evals.test_devkit_enhancement import DEMO_DOC, DevkitOfflineCase, component_search


class WarmQueryTests(DevkitOfflineCase):
    def test_unchanged_ready_cache_skips_full_validation_and_network(self):
        first = self.prepare(session="efficient")
        self.assert_status(first, "ready")
        requests = list(self.server.requests)
        with patch.object(component_search, "validate_index", side_effect=AssertionError("full validation repeated")):
            second = self.prepare(session="efficient")
        self.assertEqual(second, first)
        self.assertEqual(self.server.requests, requests)
        self.assertNotIn("_reuse_guard", second)

    def test_same_size_edit_with_restored_mtime_is_revalidated(self):
        first = self.prepare(session="edit")
        path = Path(first["data_root"]) / DEMO_DOC
        stamp = path.stat()
        text = path.read_text()
        path.write_text(text.replace("demo", "test", 1))
        self.assertNotEqual(text, path.read_text())
        self.assertEqual(path.stat().st_size, stamp.st_size)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with patch.object(component_search, "validate_index", wraps=component_search.validate_index) as validate:
            second = self.prepare(session="edit")
        self.assertGreater(validate.call_count, 0)
        self.assert_status(second, "ready")
        self.assertEqual(second["index_actions"], ["built"])

    def test_missing_guard_does_full_validation_without_network(self):
        self.prepare(session="old-ready")
        path = next((self.cache / "sessions").glob("*.json"))
        record = json.loads(path.read_text())
        record.pop("_reuse_guard", None)
        path.write_text(json.dumps(record))
        requests = list(self.server.requests)
        with patch.object(component_search, "validate_index", wraps=component_search.validate_index) as validate:
            self.assert_status(self.prepare(session="old-ready"), "ready")
        self.assertGreater(validate.call_count, 0)
        self.assertEqual(self.server.requests, requests)

    def test_new_nested_document_cannot_hide_behind_cached_coverage(self):
        first = self.prepare(session="new-doc")
        path = Path(first["data_root"]) / "docs/zh/api/SIMD-API/c_api/new/deep/new.md"
        path.parent.mkdir(parents=True)
        path.write_text("# new unindexed document\n")
        with patch.object(component_search, "validate_index", wraps=component_search.validate_index) as validate:
            second = self.prepare(session="new-doc")
        self.assertGreater(validate.call_count, 0)
        self.assert_status(second, "ready")
        self.assertEqual(second["index_actions"], ["built"])


class SummaryViewTests(unittest.TestCase):
    def payload(self):
        return {"schema": "asc-search-results/1", "root": "/snapshot", "source_commit": "artifact:abc",
                "cann_version": "9.2.0", "arch": "3510", "count": 1, "matched_count": 12,
                "truncated": True, "results": [{"path": "docs/abs.md", "local_path": "/snapshot/docs/abs.md",
                    "title": "abs", "description": "absolute", "why": ["kw:absolute"],
                    "version": ">=9.0.0", "version_context": {"cann_version": "9.2.0", "changes": []},
                    "header_locations": ["/snapshot/include/abs.h"],
                    "example_locations": [{"path": "examples/a", "file": "a.asc", "local_path": "/snapshot/examples/a/a.asc"}],
                    "signatures": [{"api_name": "asc_abs", "params": [{"name": "mask"}]}],
                    "headers": ["abs.h"], "examples": [{"id": "example"}]}]}

    def test_summary_retains_candidate_and_evidence_without_all_signatures(self):
        original = self.payload()
        before = json.dumps(original, sort_keys=True)
        result = component_search.result_view(original, "summary")
        self.assertEqual(result["schema"], original["schema"])
        for key in ("count", "matched_count", "truncated", "root", "source_commit", "cann_version", "arch"):
            self.assertEqual(result[key], original[key])
        row = result["results"][0]
        self.assertEqual(row["path"], "docs/abs.md")
        self.assertEqual(row["header_locations"], ["/snapshot/include/abs.h"])
        self.assertEqual(row["example_locations"], ["/snapshot/examples/a/a.asc"])
        self.assertEqual(row["signature_count"], 1)
        self.assertEqual(row["version_context"], original["results"][0]["version_context"])
        self.assertNotIn("signatures", row)
        self.assertNotIn("examples", row)
        self.assertEqual(json.dumps(original, sort_keys=True), before)

    def test_full_view_is_compatible_and_zero_and_gap_remain_valid(self):
        original = self.payload()
        self.assertEqual(component_search.result_view(original, "full"), original)
        for rows in ([], [{"gap_id": "missing", "conclusion": "no metadata", "hints": ["read scope"]}]):
            source = {"schema": "asc-search-results/1", "count": len(rows), "results": rows}
            result = component_search.result_view(source, "summary")
            self.assertEqual(result["results"], rows)

    def test_summary_preserves_dependency_conditions_and_query_specific_evidence(self):
        source = self.payload()
        evidence = {"condition": "仅在跨流水访问同一地址时需要",
                    "out_of_scope": False,
                    "enum": {"values": ["MODE_A"], "used_by": ["docs/abs.md"]},
                    "version_changes": [{"since": "9.2.0", "kind": "added", "scope": "overload"}]}
        source["results"][0].update(evidence)
        row = component_search.result_view(source, "summary")["results"][0]
        for key, value in evidence.items():
            self.assertIn(key, row)
            self.assertEqual(row[key], value)

    def test_summary_is_not_a_machine_query_dimension(self):
        args = component_search.build_parser().parse_args(["search", "--api", "asc_abs", "--view", "summary"])
        self.assertEqual(args.view, "summary")
        self.assertEqual(component_search._filters_from_args(args), {"api": "asc_abs"})


if __name__ == "__main__":
    unittest.main()
