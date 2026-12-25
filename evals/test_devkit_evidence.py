# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------
"""Single-call result persistence and bounded snapshot evidence reading."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evals.test_devkit_enhancement import component_search


class QueryOutputTests(unittest.TestCase):
    def invoke(self, arguments, payload):
        stream = io.StringIO()
        with patch.object(component_search, "search", return_value=payload) as search:
            with redirect_stdout(stream):
                code = component_search.main(["search", *arguments])
        return code, stream.getvalue(), search

    def test_output_saves_exact_stdout_and_keeps_summary_semantics(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "results/query.raw.json"
            native = {"schema": "asc-search-results/1", "count": 1,
                      "results": [{"path": "docs/a.md", "signatures": [{"api_name": "demo"}]}]}
            code, stdout, search = self.invoke(["--api", "demo", "--view", "summary", "--output", str(destination)], native)
            self.assertEqual(code, 0, stdout)
            self.assertEqual(destination.read_text(), stdout)
            row = json.loads(stdout)["results"][0]
            self.assertEqual(row["signature_count"], 1)
            self.assertNotIn("signatures", row)
            self.assertEqual(search.call_args.kwargs["filters"], {"api": "demo"})
            self.assertIn("signatures", native["results"][0])

    def test_output_preserves_failure_json_and_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "failure.json"
            native = {"status": "error", "error_kind": "integrity", "error": "test mismatch"}
            code, stdout, _ = self.invoke(["--output", str(destination)], native)
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(stdout), native)
            self.assertEqual(destination.read_text(), stdout)

    def test_output_refuses_overwriting_existing_file_before_search(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "kept.json"
            destination.write_text("keep")
            code, stdout, search = self.invoke(["--output", str(destination)], {})
            self.assertEqual(code, 2)
            search.assert_not_called()
            self.assertEqual(destination.read_text(), "keep")
            self.assertIn("error", json.loads(stdout))

    def test_output_refuses_repository_source(self):
        destination = component_search.ROOT / "evals/new_query_output.json"
        code, stdout, search = self.invoke(["--output", str(destination)], {})
        self.assertEqual(code, 2)
        search.assert_not_called()
        self.assertFalse(destination.exists())
        self.assertIn("error", json.loads(stdout))


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.cache = self.base / "artifacts/cache"
        self.registry = component_search.ROOT / component_search.REGISTRY_RELPATH
        self.root_arguments = ["--knowledge-root", str(self.base), "--registry", str(self.registry)]
        self.sha = "a" * 64
        self.root = self.cache / "snapshots" / self.sha / "devkit"
        self.index = self.cache / "indices" / self.sha / "9.2.0/3510/c_api"
        self.index.mkdir(parents=True)
        self.texts = {"docs/zh/a.md": "# A\n主文。\n[通用约束](common.md#约束)\n[外链](https://example.invalid/)\n",
                      "docs/zh/b.md": "# B\n第二页。\n[通用约束](common.md)\n",
                      "docs/zh/common.md": "# 通用约束\n完整尾部：必须保留。\n"}
        for relative, text in self.texts.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        entry = component_search.component_entry(component_search.ROOT)
        (self.root.parent / ".complete.json").write_text(json.dumps({
            "archive_sha256": self.sha, "cache_contract_sha256": component_search.cache_contract_digest(entry)}))
        self.meta = {"source_commit": "artifact:" + self.sha,
                     "document_sha256": {p: hashlib.sha256(t.encode()).hexdigest() for p, t in self.texts.items()}}
        self.write_meta()
        self.payload = {"schema": "asc-search-results/1", "root": str(self.root),
                        "source_commit": "artifact:" + self.sha, "cann_version": "9.2.0", "arch": "3510", "count": 2,
                        "results": [{"path": "docs/zh/a.md"}, {"path": "docs/zh/b.md"}]}
        self.result = self.base / "query.raw.json"
        self.result.write_text(json.dumps(self.payload))
        env = patch.dict(os.environ, {"CANNBOT_ASC_DEVKIT_CACHE": str(self.cache)})
        env.start()
        self.addCleanup(env.stop)

    def write_meta(self):
        (self.index / "build-meta.json").write_text(json.dumps(self.meta))

    def read(self, paths, **kwargs):
        self.assertTrue(callable(getattr(component_search, "read_evidence", None)), "batch evidence reader is missing")
        return component_search.read_evidence(self.base, self.result, paths, registry=self.registry, **kwargs)

    def test_batch_reads_full_pages_and_deduplicates_requested_local_links(self):
        with patch.object(component_search, "prepare", side_effect=AssertionError("reader must not prepare")):
            bundle = self.read(["docs/zh/a.md", "docs/zh/b.md", "docs/zh/a.md"], follow_links=["通用约束"])
        files = bundle["files"]
        self.assertEqual([r["path"] for r in files], list(self.texts))
        for row in files:
            self.assertEqual(row["text"], self.texts[row["path"]])
            self.assertEqual(row["sha256"], self.meta["document_sha256"][row["path"]])
            self.assertEqual(row["line_count"], len(row["text"].splitlines()))
        self.assertEqual(bundle["source_commit"], self.payload["source_commit"])
        self.assertEqual(bundle["missing_links"], [])

    def test_read_cli_prints_complete_text_and_source(self):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = component_search.main(["read", *self.root_arguments, "--result", str(self.result), "--paths", "docs/zh/a.md",
                                          "--follow-links", "通用约束"])
        self.assertEqual(code, 0, stream.getvalue())
        self.assertIn("完整尾部：必须保留。", stream.getvalue())
        self.assertIn(self.payload["source_commit"], stream.getvalue())
        self.assertIn(str(self.root / "docs/zh/common.md"), stream.getvalue())

    def test_rejects_changed_document(self):
        (self.root / "docs/zh/a.md").write_text("changed")
        with self.assertRaises(component_search.IntegrityError):
            self.read(["docs/zh/a.md"])

    def test_read_cli_accepts_prerelease_and_multisegment_targets(self):
        for version in ("9.3.0-beta.1", "9.2.0.1"):
            with self.subTest(version=version):
                target = self.cache / "indices" / self.sha / version / "3510/c_api"
                target.mkdir(parents=True)
                (target / "build-meta.json").write_text(json.dumps(self.meta))
                self.payload["cann_version"] = version
                self.result.write_text(json.dumps(self.payload))
                stream = io.StringIO()
                with redirect_stdout(stream):
                    code = component_search.main(["read", *self.root_arguments, "--result", str(self.result),
                                                  "--paths", "docs/zh/a.md"])
                self.assertEqual(code, 0, stream.getvalue())
                self.assertIn("CANN=" + version, stream.getvalue())
                self.assertIn("END evidence complete=true", stream.getvalue())

    def test_rejects_wrong_snapshot_identity(self):
        self.payload["source_commit"] = "artifact:" + "b" * 64
        self.result.write_text(json.dumps(self.payload))
        with self.assertRaises((component_search.IntegrityError, ValueError)):
            self.read(["docs/zh/a.md"])

    def test_rejects_escape_symlink_machine_and_nonindexed_documents(self):
        outside = self.base / "outside.md"
        outside.write_text("private")
        (self.root / "docs/zh/link.md").symlink_to(outside)
        (self.root / "docs/zh/unindexed.md").write_text("not indexed")
        for path in [str(outside), "../../outside.md", "docs/zh/link.md", ".agent/skills/asc-search/SKILL.md", "docs/zh/unindexed.md"]:
            with self.subTest(path=path), self.assertRaises((ValueError, component_search.IntegrityError)):
                self.read([path])

    def test_rejects_symlink_even_when_target_was_already_selected(self):
        (self.root / "docs/zh/alias.md").symlink_to(self.root / "docs/zh/a.md")
        with self.assertRaises(component_search.IntegrityError):
            self.read(["docs/zh/a.md", "docs/zh/alias.md"])

    def test_over_budget_fails_without_silent_truncation(self):
        with self.assertRaises(ValueError):
            self.read(["docs/zh/a.md", "docs/zh/common.md"], max_bytes=20)

    def test_external_links_are_not_fetched_and_unmatched_labels_are_reported(self):
        with patch.object(component_search, "open_url", side_effect=AssertionError("reader must not fetch")):
            bundle = self.read(["docs/zh/a.md"], follow_links=["外链", "不存在"])
        self.assertEqual(len(bundle["files"]), 1)
        self.assertEqual(set(bundle["missing_links"]), {"外链", "不存在"})


if __name__ == "__main__":
    unittest.main()
