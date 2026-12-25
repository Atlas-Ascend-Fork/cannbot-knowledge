# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------
"""Cross-session evidence lifetime and changes to inferred target context."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
from unittest.mock import patch

from evals.test_devkit_enhancement import (
    DEMO_DOC, MACHINE_SEARCH, MACHINE_SCRIPTS, REGISTRY, STUB_BUILD_INDEX, STUB_DETECT_CONTEXT,
    DevkitOfflineCase, component_search,
)


class SnapshotLifetimeTests(DevkitOfflineCase):
    def result_file(self, prepared):
        path = self.base / "query.json"
        path.write_text(json.dumps({
            "schema": "asc-search-results/1", "root": prepared["data_root"],
            "source_commit": "artifact:" + prepared["archive_sha256"],
            "cann_version": prepared["cann_version"], "arch": "3510", "platform": "950",
            "count": 1, "results": [{"path": DEMO_DOC}],
        }), encoding="utf-8")
        return path

    def test_another_session_can_update_without_breaking_existing_evidence(self):
        first = self.prepare(session="reader-A")
        self.assert_status(first, "ready")
        result = self.result_file(first)
        self.publish_archive(extra_files={"docs/zh/api/SIMD-API/c_api/second.md": "# second\n"})
        second = self.prepare(session="reader-B")
        self.assert_status(second, "ready")
        self.assertTrue(Path(first["data_root"]).is_dir(), "another session deleted the active snapshot")
        with patch.dict(os.environ, {"CANNBOT_ASC_DEVKIT_CACHE": str(self.cache)}):
            bundle = component_search.read_evidence(self.knowledge_root, result, [DEMO_DOC], registry=REGISTRY)
        self.assertEqual(bundle["source_commit"], "artifact:" + first["archive_sha256"])
        self.assertEqual(len(bundle["files"]), 1)

    def test_old_snapshot_is_retained_while_a_live_session_references_it(self):
        first = self.prepare(session="reader-A")
        self.assert_status(first, "ready")
        old_time = time.time() - component_search.SESSION_MAX_AGE - 60
        os.utime(Path(first["data_root"]).parent, (old_time, old_time))
        self.publish_archive(extra_files={"docs/zh/api/SIMD-API/c_api/second.md": "# second\n"})
        self.assert_status(self.prepare(session="reader-B"), "ready")
        self.assertTrue(Path(first["data_root"]).is_dir(), "a live session must pin its snapshot")

    def test_expired_unreferenced_snapshot_is_reclaimed(self):
        first = self.prepare(session="reader-A")
        self.assert_status(first, "ready")
        old_time = time.time() - component_search.SESSION_MAX_AGE - 60
        os.utime(Path(first["data_root"]).parent, (old_time, old_time))
        for session in (self.cache / "sessions").glob("*.json"):
            os.utime(session, (old_time, old_time))
        self.publish_archive(extra_files={"docs/zh/api/SIMD-API/c_api/second.md": "# second\n"})
        self.assert_status(self.prepare(session="reader-B"), "ready")
        self.assertFalse(Path(first["data_root"]).exists())
        self.assertFalse((self.cache / "indices" / first["archive_sha256"]).exists())

    def test_read_waits_for_cache_preparation_to_finish(self):
        prepared = self.prepare(session="locked-reader")
        self.assert_status(prepared, "ready")
        result = self.result_file(prepared)
        argv = ["read", "--knowledge-root", str(self.knowledge_root), "--registry", str(REGISTRY),
                "--result", str(result), "--paths", DEMO_DOC]
        script = ("from evals.test_devkit_enhancement import component_search\n"
                  "print('started', flush=True)\n"
                  f"raise SystemExit(component_search.main({argv!r}))\n")
        with component_search.preparation_lock(self.cache):
            child = subprocess.Popen([sys.executable, "-u", "-c", script], cwd=component_search.ROOT,
                                     env={**os.environ, "CANNBOT_ASC_DEVKIT_CACHE": str(self.cache)},
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(lambda: child.poll() is None and child.kill())
            self.assertEqual(child.stdout.readline().strip(), "started")
            try:
                child.communicate(timeout=0.2)
            except subprocess.TimeoutExpired:
                pass
            else:
                self.fail("evidence reader did not wait for the cache preparation lock")
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, stderr + stdout)
        self.assertIn("END evidence complete=true", stdout)

    def test_read_does_not_create_cache_metadata_outside_artifacts(self):
        prepared = self.prepare(session="bounded-reader")
        self.assert_status(prepared, "ready")
        result = self.result_file(prepared)
        outside = self.base / "external-cache"
        with patch.dict(os.environ, {"CANNBOT_ASC_DEVKIT_CACHE": str(outside)}):
            with self.assertRaises(ValueError):
                component_search.read_evidence(self.knowledge_root, result, [DEMO_DOC], registry=REGISTRY)
        self.assertFalse(outside.exists(), "read wrote a cache lock outside the artifacts boundary")


class InferredTargetTests(DevkitOfflineCase):
    def setUp(self):
        super().setUp()
        detector = STUB_DETECT_CONTEXT.replace('args.cann_version or "9.2.0"',
                                              'args.cann_version or os.environ.get("TEST_DETECTED_VERSION", "9.2.0")')
        detector = detector.replace('args.platform or "950"',
                                    'args.platform or os.environ.get("TEST_DETECTED_PLATFORM", "950") or None')
        self.publish_archive(extra_files={MACHINE_SCRIPTS + "/detect_context.py": detector})

    def test_same_session_reconfirms_an_inferred_version_after_sdk_switch(self):
        with patch.dict(os.environ, {"TEST_DETECTED_VERSION": "9.2.0"}):
            first = self.prepare(session="sdk-switch", version=None)
        self.assert_status(first, "ready")
        with patch.dict(os.environ, {"TEST_DETECTED_VERSION": "9.3.0"}):
            second = self.prepare(session="sdk-switch", version=None)
        self.assert_status(second, "ready")
        self.assertEqual(second["cann_version"], "9.3.0")
        self.assertNotEqual(second["index_dir"], first["index_dir"])

    def test_unknown_inferred_version_cannot_reuse_a_previously_confirmed_target(self):
        first = self.prepare(session="sdk-removed", version=None)
        self.assert_status(first, "ready")
        with patch.dict(os.environ, {"STUB_CONTEXT_EMPTY": "1"}):
            second = self.prepare(session="sdk-removed", version=None)
        self.assert_status(second, "needs_context")

    def test_explicit_version_does_not_skip_reconfirming_an_inferred_platform(self):
        first = self.prepare(session="platform-removed", platform=None, version="9.2.0")
        self.assert_status(first, "ready")
        with patch.dict(os.environ, {"TEST_DETECTED_PLATFORM": ""}):
            second = self.prepare(session="platform-removed", platform=None, version="9.2.0")
        self.assert_status(second, "needs_context")
        self.assertEqual(second["context"]["cann_version"], "9.2.0")

    def test_inferred_platform_switch_cannot_reuse_950_with_an_explicit_version(self):
        self.assert_status(self.prepare(session="platform-switch", platform=None), "ready")
        with patch.dict(os.environ, {"TEST_DETECTED_PLATFORM": "a2"}):
            second = self.prepare(session="platform-switch", platform=None)
        self.assert_status(second, "unsupported")
        self.assertEqual(second["platform"], "a2")

    def test_explicit_version_stays_fixed_while_only_the_platform_is_reconfirmed(self):
        first = self.prepare(session="fixed-version", platform=None, version="9.2.0")
        self.assert_status(first, "ready")
        requests = list(self.server.requests)
        with patch.dict(os.environ, {"TEST_DETECTED_VERSION": "9.3.0"}):
            with patch.object(component_search, "detect_context", wraps=component_search.detect_context) as detect:
                second = self.prepare(session="fixed-version", platform=None, version="9.2.0")
        self.assert_status(second, "ready")
        detect.assert_called_once()
        self.assertEqual(detect.call_args.args[2:], (None, "9.2.0"))
        self.assertEqual(second["cann_version"], "9.2.0")
        self.assertEqual(second["index_dir"], first["index_dir"])
        self.assertEqual(self.server.requests, requests)

    def test_confirmed_targets_survive_sdk_changes_until_the_caller_changes_version(self):
        first = self.prepare(session="confirmed-target", platform="950", version="9.2.0")
        self.assert_status(first, "ready")
        requests = list(self.server.requests)
        with patch.dict(os.environ, {"TEST_DETECTED_VERSION": "9.3.0", "TEST_DETECTED_PLATFORM": "a2"}):
            with patch.object(component_search, "detect_context", side_effect=AssertionError("explicit target probed")):
                second = self.prepare(session="confirmed-target", platform="950", version="9.2.0")
            third = self.prepare(session="confirmed-target", platform="950", version="9.3.0")
        self.assert_status(second, "ready")
        self.assertEqual(second["index_dir"], first["index_dir"])
        self.assertEqual(second["cann_version"], "9.2.0")
        self.assert_status(third, "ready")
        self.assertEqual(third["cann_version"], "9.3.0")
        self.assertNotEqual(third["index_dir"], first["index_dir"])
        # Only the explicit version switch checks the archive again.
        self.assertEqual(len(self.server.requests), len(requests) + 1)


GAP_SEARCH = textwrap.dedent('''\
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--index-dir", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--gap", required=True)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    index = json.loads((Path(args.index_dir) / "index.json").read_text())
    gaps = json.loads((Path(args.index_dir) / "gaps.json").read_text())
    rows = [{"gap_id": row["id"], "conclusion": row["conclusion"], "hints": row["hints"]}
            for row in gaps["scope_out_gaps"] if args.gap in row["keywords"]]
    print(json.dumps({"schema": "asc-search-results/1", "root": args.root,
                      "source_commit": index["meta"]["source_commit"], "platform": args.platform,
                      "arch": index["meta"]["arch"], "cann_version": index["meta"]["cann_version"],
                      "count": len(rows[:args.limit]), "matched_count": len(rows),
                      "results": rows[:args.limit]}))
''')


class GapQueryTests(DevkitOfflineCase):
    def setUp(self):
        super().setUp()
        ledger = {"scope_out_gaps": [{"id": "fixture-gap", "conclusion": "fixture coverage gap",
                                     "keywords": ["fixture"], "hints": []}], "relation_gaps": []}
        build = STUB_BUILD_INDEX.replace(
            "gaps = b'{\"scope_out_gaps\": [], \"relation_gaps\": []}'",
            "gaps = " + repr(json.dumps(ledger).encode()),
        )
        self.publish_archive(extra_files={MACHINE_SEARCH: GAP_SEARCH,
                                          MACHINE_SCRIPTS + "/build_index.py": build})

    def search_gap(self, keyword, **extra):
        return component_search.search(
            self.knowledge_root, registry=REGISTRY, archive_url=self.server.url,
            platform="950", version="9.2.0", session_id="gap-query",
            filters={"gap": keyword, "limit": 5, **extra},
        )

    def test_gap_query_keeps_target_index_and_native_nonempty_results(self):
        payload = self.search_gap("fixture")
        self.assertEqual(payload.get("schema"), "asc-search-results/1", payload)
        self.assertEqual(payload["cann_version"], "9.2.0")
        self.assertEqual(payload["arch"], "3510")
        self.assertEqual(payload["platform"], "950")
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["results"][0]["gap_id"], "fixture-gap")

    def test_gap_query_keeps_legal_zero_results(self):
        payload = self.search_gap("not-registered")
        self.assertEqual(payload.get("schema"), "asc-search-results/1", payload)
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["results"], [])

    def test_gap_rejects_other_dimensions_before_resource_preparation(self):
        for dimension, value in (("api", "asc_abs"), ("deps_of", "asc_abs"), ("param", "mask"),
                                 ("enum", "mode"), ("operation", "copy"), ("dtype", "float"),
                                 ("kw", "copy"), ("keywords", ["copy"]), ("changed_in", "9.2.0"),
                                 ("convert", ["half", "float"]), ("kind", "related"), ("reverse", True)):
            with self.subTest(dimension=dimension):
                payload = self.search_gap("fixture", **{dimension: value})
                self.assertEqual(payload.get("error_kind"), "invalid_request", payload)
                self.assertIn("gap", payload["error"])
                self.assertIn(dimension.replace("_", "-"), payload["error"])
        self.assertEqual(self.server.requests, [])
        self.assertFalse(self.cache.exists())

    def test_blank_gap_query_is_invalid_before_preparation(self):
        for keyword in ("", "   "):
            with self.subTest(keyword=keyword):
                self.assertEqual(self.search_gap(keyword).get("error_kind"), "invalid_request")
        self.assertEqual(self.server.requests, [])

    def test_gap_command_registry_accepts_valid_and_rejects_invalid_templates(self):
        data = component_search.load_registry(self.knowledge_root, REGISTRY)
        entry = data["components"]["ascendc-devkit"]
        registry = self.base / "component-search.yaml"
        for template in ([], "python", ["python", 1]):
            with self.subTest(template=template):
                entry["search"]["gap_command"] = template
                registry.write_text(component_search.yaml.safe_dump(data))
                payload = component_search.capabilities(self.knowledge_root, registry=registry)
                self.assertEqual(payload.get("error_kind"), "configuration", payload)
                self.assertIn("search.gap_command", payload["error"])
        entry["search"]["gap_command"] = ["{python}", "{search_script}", "--index-dir", "{index_dir}"]
        registry.write_text(component_search.yaml.safe_dump(data))
        self.assertTrue(component_search.capabilities(self.knowledge_root, registry=registry)["available"])
        self.assertEqual(self.server.requests, [])
