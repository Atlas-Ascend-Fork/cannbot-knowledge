#!/usr/bin/env python3
# -----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# -----------------------------------------------------------------------------------------------------------
"""Standalone CLI and target coverage contracts, independent of Query and cards."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from evals.test_devkit_enhancement import DevkitOfflineCase, MACHINE_SEARCH, STUB_SEARCH, component_search

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents/skills/query/query-ascendc-capi"


class StandaloneDevkitTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((SKILL / "scripts/component_search.py").is_file(), "independent component CLI is missing")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.skill = self.root / ".agents/skills/query/query-ascendc-capi"
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns("__pycache__"))
        registry = self.root / "governance/schemas/component_search.yaml"
        registry.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "governance/schemas/component_search.yaml", registry)

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, str(self.skill / "scripts/component_search.py"), *args],
            cwd=self.root, capture_output=True, text=True, timeout=15,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "ASC_SEARCH_NO_LLM": "1"},
        )

    def test_capabilities_needs_neither_query_nor_cards(self):
        result = self.invoke("capabilities")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["supported_platforms"], ["950"])
        self.assertFalse((self.root / "knowledge").exists())
        self.assertFalse((self.root / ".agents/skills/knowledge-query").exists())
        self.assertFalse((self.root / "artifacts").exists())

    def test_installed_link_resolves_source_checkout_from_another_project(self):
        project = self.root / "project"
        link = project / ".agents/skills/query-ascendc-capi"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.skill, target_is_directory=True)
        decoy = project / "governance/schemas/component_search.yaml"
        decoy.parent.mkdir(parents=True)
        decoy.write_text("invalid project registry\n", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(link / "scripts/component_search.py"), "capabilities"],
            cwd=project, capture_output=True, text=True, timeout=15,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["available"])
        self.assertFalse((project / "artifacts").exists())

    def test_a2_a3_are_rejected_before_resource_preparation(self):
        for platform in ("a2", "a3", "A2", "A3"):
            with self.subTest(platform=platform):
                result = self.invoke("search", "--platform", platform, "--cann-version", "9.2.0", "--api", "asc_abs")
                payload = json.loads(result.stdout)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(payload["status"], "unsupported")
                self.assertNotIn("fallback", payload)
                self.assertFalse((self.root / "artifacts").exists())

    def test_invalid_query_returns_json_without_fallback(self):
        for args in (("--kind", "bogus"), ("--limit", "0"), ("--limit", "invalid"), ("--unknown", "x")):
            with self.subTest(args=args):
                result = self.invoke("search", "--platform", "950", "--api", "asc_abs", *args)
                self.assertEqual(result.returncode, 2, result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["error_kind"], "invalid_request")
                self.assertNotIn("fallback", payload)
                self.assertFalse((self.root / "artifacts").exists())

    def test_registry_new_fields_accept_valid_and_reject_malformed_values(self):
        registry = self.root / "governance/schemas/component_search.yaml"
        original = yaml.safe_load(registry.read_text())
        for field, value in (("supported_platforms", "950"), ("supported_platforms", []),
                             ("validation_command", "python"), ("validation_command", [])):
            with self.subTest(field=field, value=value):
                data = yaml.safe_load(yaml.safe_dump(original))
                entry = data["components"]["ascendc-devkit"]
                (entry if field == "supported_platforms" else entry["coverage"])[field] = value
                registry.write_text(yaml.safe_dump(data))
                payload = json.loads(self.invoke("capabilities").stdout)
                self.assertEqual(payload["error_kind"], "configuration")
                self.assertFalse((self.root / "artifacts").exists())
        registry.write_text(yaml.safe_dump(original))
        self.assertTrue(json.loads(self.invoke("capabilities").stdout)["available"])


class StandalonePreparedTests(DevkitOfflineCase):
    def setUp(self):
        super().setUp()
        self.skill = self.knowledge_root / ".agents/skills/query/query-ascendc-capi"
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns("__pycache__"))
        registry = self.knowledge_root / "governance/schemas/component_search.yaml"
        registry.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "governance/schemas/component_search.yaml", registry)

    def invoke(self, command, *args, env=None, legacy=False):
        script = self.skill / "scripts/component_search.py"
        if legacy:
            script = self.knowledge_root / ".agents/skills/knowledge-query/scripts/component_search.py"
            script.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / ".agents/skills/knowledge-query/scripts/component_search.py", script)
        return subprocess.run(
            [sys.executable, str(script), command, "--archive-url", self.server.url,
             "--session-id", "standalone-test", *args], cwd=self.knowledge_root,
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "ASC_SEARCH_NO_LLM": "1", **(env or {})},
        )

    def test_prepare_and_search_without_query_cards_or_card_index(self):
        result = self.invoke("prepare", "--platform", "950", "--cann-version", "9.2.0")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["arch"], "3510")
        result = self.invoke("search", "--platform", "950", "--cann-version", "9.2.0", "--api", "asc_abs")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema"], "asc-search-results/1")
        self.assertEqual(payload["no_llm"], "0")
        self.assertIn("asc_abs", payload["results"][0]["argv"])
        for relative in ("knowledge", ".agents/skills/knowledge-query", "artifacts/indexes"):
            self.assertFalse((self.knowledge_root / relative).exists())

    def test_project_platform_explicit_override_and_missing_context(self):
        config = self.knowledge_root / ".cannbot/knowledge.env"
        config.parent.mkdir()
        config.write_text("export CANNBOT_KNOWLEDGE_PLATFORM=a2\n")
        result = self.invoke("prepare")
        self.assertEqual(json.loads(result.stdout)["status"], "unsupported")
        self.assertEqual(self.server.requests, [])
        result = self.invoke("prepare", "--platform", "950", "--cann-version", "9.2.0")
        self.assertEqual(result.returncode, 0, result.stdout)
        config.unlink()
        result = self.invoke("prepare", env={"STUB_CONTEXT_EMPTY": "1"})
        self.assertEqual(json.loads(result.stdout)["status"], "needs_context")

    def test_prerelease_and_multisegment_versions_keep_the_requested_target(self):
        for version in ("9.3.0-beta.1", "9.2.0.1"):
            with self.subTest(version=version):
                result = self.invoke("prepare", "--platform", "950", "--cann-version", version)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                prepared = json.loads(result.stdout)
                self.assertEqual(prepared["cann_version"], version)
                meta = json.loads((Path(prepared["index_dir"]) / "index.json").read_text())
                self.assertEqual(meta["meta"]["cann_version"], version)

    def test_cached_release_ready_cannot_satisfy_a_prerelease_target(self):
        release = self.invoke("prepare", "--platform", "950", "--cann-version", "9.3.0")
        self.assertEqual(release.returncode, 0, release.stdout + release.stderr)
        previous = set((self.cache / "sessions").glob("*.json"))
        beta = self.invoke("prepare", "--platform", "950", "--cann-version", "9.3.0-beta.1")
        self.assertEqual(beta.returncode, 0, beta.stdout + beta.stderr)
        records = set((self.cache / "sessions").glob("*.json")) - previous
        self.assertEqual(len(records), 1)
        # Simulate a ready record written by the old truncating implementation.
        next(iter(records)).write_text(release.stdout)
        repeated = self.invoke("prepare", "--platform", "950", "--cann-version", "9.3.0-beta.1")
        self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
        self.assertEqual(json.loads(repeated.stdout)["cann_version"], "9.3.0-beta.1")

    def test_legacy_cli_forwards_success_and_preserves_failure_hint(self):
        result = self.invoke("search", "--platform", "950", "--cann-version", "9.2.0", "--api", "asc_abs", legacy=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["schema"], "asc-search-results/1")
        self.assertIn("Deprecated", result.stderr)
        result = self.invoke("search", "--platform", "a2", "--api", "asc_abs", legacy=True)
        self.assertEqual(json.loads(result.stdout)["fallback"], "knowledge-query")
        self.assertFalse((self.knowledge_root / "knowledge").exists())

    def test_successful_zero_and_gap_results_remain_native_json(self):
        for rows in ([], [{"gap_id": "gap-demo"}]):
            with self.subTest(rows=rows):
                source = STUB_SEARCH.replace('"count": 1,', '"count": ' + str(len(rows)) + ',')
                source = source.replace('"results": [', '"results": ' + repr(rows) + ', "ignored": [')
                self.publish_archive(extra_files={MACHINE_SEARCH: source})
                result = self.invoke("search", "--platform", "950", "--cann-version", "9.2.0", "--api", "asc_abs", "--refresh")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["results"], rows)

    def test_missing_head_scope_is_applied_during_preparation(self):
        path = "docs/zh/api/SIMD-API/c_api/missing.md"
        for support, status in (({"950": {"support": "不支持"}}, "ready"),
                                ({"950": {"support": "支持"}}, "unsupported"),
                                ({}, "unsupported")):
            with self.subTest(support=support):
                self.publish_archive(extra_files={path: json.dumps(support)})
                with patch.dict(os.environ, {"STUB_PENDING_NO_OKF": "1"}):
                    result = self.invoke("prepare", "--platform", "950", "--cann-version", "9.2.0", "--refresh")
                self.assertEqual(json.loads(result.stdout)["status"], status, result.stdout + result.stderr)


class TargetCoverageTests(unittest.TestCase):
    def setUp(self):
        path = SKILL / "scripts/target_coverage.py"
        self.assertTrue(path.is_file(), "target coverage validator is missing")
        spec = importlib.util.spec_from_file_location("standalone_target_coverage", path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    @staticmethod
    def index(pending):
        return {"meta": {"pending_no_okf": pending}, "views": {"by_product": {"950": ["950.md"]}},
                "documents": {"950.md": {"dependencies": []}}}

    def test_explicit_a2_a3_only_missing_head_does_not_block_950(self):
        missing = {"2201.md": {"950": {"support": "不支持"}, "A3": {"support": "支持"}}}
        result = self.module.for_target(self.index(1), missing, "950")
        self.assertEqual(result["pending_no_okf"], 0)
        self.assertEqual(result["pending_outside_target"], 1)

    def test_950_shared_and_unknown_missing_heads_still_block(self):
        missing = {"950.md": {"950": {"support": "支持"}},
                   "shared.md": {"950": {"support": "支持"}, "A3": {"support": "支持"}},
                   "unknown.md": {}}
        result = self.module.for_target(self.index(3), missing, "950")
        self.assertEqual(result["pending_no_okf"], 3)
        self.assertEqual(result["pending_unknown"], 1)

    def test_target_dependency_is_not_excluded_by_product_marker(self):
        index = self.index(1)
        index["documents"]["950.md"]["dependencies"] = [{"path": "shared.md"}]
        missing = {"shared.md": {"950": {"support": "不支持"}}}
        self.assertEqual(self.module.for_target(index, missing, "950")["pending_no_okf"], 1)

    def test_other_product_marker_does_not_prove_target_coverage(self):
        index = self.index(0)
        index["views"]["by_product"] = {"A3": ["2201.md"]}
        self.assertEqual(self.module.for_target(index, {}, "950")["product_markers"], 0)


class MigratedContractTests(unittest.TestCase):
    def test_error_classes_remain_explicit_and_do_not_trigger_fallback(self):
        for exc, kind in ((ValueError("bad argument"), "invalid_request"),
                          (component_search.RegistryError("bad registry"), "configuration"),
                          (PermissionError("denied"), "permission"),
                          (TimeoutError("timeout"), "transient"),
                          (ssl.SSLError("certificate"), "integrity"),
                          (component_search.IntegrityError("hash mismatch"), "integrity"),
                          (component_search.ProtocolError("bad JSON"), "protocol"),
                          (RuntimeError("failed"), "execution")):
            with self.subTest(kind=kind):
                payload = component_search.error_payload(exc)
                self.assertEqual(payload["error_kind"], kind)
                self.assertNotIn("fallback", payload)

    def test_new_platform_and_coverage_contracts_invalidate_cached_state(self):
        original = component_search.component_entry(ROOT)
        baseline = component_search.cache_contract_digest(original)
        for field in ("supported_platforms", "coverage"):
            changed = yaml.safe_load(yaml.safe_dump(original))
            if field == "supported_platforms":
                changed[field].append("a2")
            else:
                changed[field]["validation_command"].append("changed")
            self.assertNotEqual(component_search.cache_contract_digest(changed), baseline)


if __name__ == "__main__":
    unittest.main()
