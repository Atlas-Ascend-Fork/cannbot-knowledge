# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------
"""Published component targets, read-only search and snapshot evidence contracts."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from contextlib import ExitStack, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

from evals.test_devkit_enhancement import COMPONENT_SEARCH, DEMO_DOC, REGISTRY, DevkitOfflineCase, component_search


class ReadonlyDevkitTests(DevkitOfflineCase):
    def test_runtime_isolates_incomplete_sibling_but_governance_rejects_it(self):
        registry = self.base / "registry.yaml"
        registry.write_text(REGISTRY.read_text(encoding="utf-8").replace(
            "components:\n", "components:\n  next-component:\n    status: pending\n", 1), encoding="utf-8")
        with self.assertRaises(component_search.RegistryError):
            component_search.load_registry(self.knowledge_root, registry)
        result = component_search.prepare(self.knowledge_root, registry=registry, archive_url=self.server.url,
                                          platform="950", version="9.2.0", publish=True)
        self.assert_status(result, "ready")
        info = component_search.capabilities(self.knowledge_root, registry=registry)
        self.assertTrue(info["ready_targets"])
        self.assertNotIn("next-component", info["components"])
        self.assertEqual(component_search.capabilities(
            self.knowledge_root, component="next-component", registry=registry)["status"], "error")
        answer = component_search.search(self.knowledge_root, registry=registry, platform="950",
                                         version="9.2.0", filters={"api": "asc_abs"}, no_prepare=True)
        self.assertTrue(answer["results"])

    def test_other_versions_remain_readable_during_build_and_repair(self):
        current = self.publish()
        run = component_search.run
        for operation in ("build", "repair"):
            started, resume = Event(), Event()

            def paused_run(*args, **kwargs):
                if kwargs.get("timeout") == 600:
                    started.set()
                    if not resume.wait(15):
                        raise RuntimeError("build did not resume")
                return run(*args, **kwargs)

            with self.subTest(operation=operation), patch.object(component_search, "run", paused_run), \
                    ThreadPoolExecutor(2) as pool:
                preparing = pool.submit(self.publish, "9.3.0")
                try:
                    self.assertTrue(started.wait(10))
                    self.assertTrue(pool.submit(self.query).result(5)["results"])
                    self.assertTrue(pool.submit(self.read_identity, current).result(5)["files"])
                    self.assert_status(pool.submit(self.query, version="9.3.0").result(5), "not_ready")
                finally:
                    resume.set()
                prepared = preparing.result(15)
                self.assertTrue(self.query(version="9.3.0")["results"])
                if operation == "build":
                    (Path(prepared["index_dir"]) / "index.json").unlink()

    def test_readonly_search_rejects_another_archive_but_allows_unbound_candidates(self):
        self.publish()
        payload = self.query()
        payload["source_commit"] = "artifact:" + "0" * 64
        with patch.object(component_search.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
            self.assertEqual(self.query()["error_kind"], "protocol")
            del payload["source_commit"]
            run.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
            self.assertEqual(self.query(), payload)

    def test_deployment_reuses_only_verified_unchanged_targets_without_writing(self):
        if os.name != "posix":
            self.skipTest("requires POSIX change timestamps")
        current = self.publish()
        path = self.cache / component_search.READY_TARGETS_FILE
        catalog = json.loads(path.read_text())
        valid = catalog["targets"][0]
        valid.pop("_reuse_guard")
        invalid = valid.copy()
        del invalid["arch"]
        catalog["targets"].insert(0, invalid)
        path.write_text(json.dumps(catalog))
        before = self.cache_state()
        with self.forbid_mutation(), patch.object(component_search, "validate_index",
                                                  wraps=component_search.validate_index) as validate:
            info = component_search.capabilities(self.knowledge_root, registry=REGISTRY)
            self.assertEqual(len(info["ready_targets"]), 1)
            self.assertEqual(len(info["readiness_errors"]), 1)
            validate.assert_called_once()
        self.assertEqual(before, self.cache_state())
        with patch.dict(os.environ, {component_search.GUARDS_ENV: info["validated_guards"][0]}):
            with self.forbid_mutation(), patch.object(component_search, "validate_index", side_effect=AssertionError):
                self.assertTrue(self.query()["results"])
                self.assertTrue(self.read_identity(current)["files"])
            (Path(current["index_dir"]) / "index.json").unlink()
            self.assert_status(self.query(), "not_ready")

    def test_pending_blocks_existing_search_and_evidence_until_reactivated(self):
        registry = self.base / "registry.yaml"
        active = REGISTRY.read_text(encoding="utf-8")
        prepared = self.publish()
        common = ["--knowledge-root", str(self.knowledge_root), "--registry", str(registry),
                  "--platform", "950", "--cann-version", "9.2.0"]
        commands = (["search", "--no-prepare", *common, "--api", "asc_abs"],
                    ["read", "--read-only", "--json", *common, "--source-commit",
                     "artifact:" + prepared["archive_sha256"], "--paths", DEMO_DOC])
        for status in ("active", "pending", "active"):
            registry.write_text(active.replace("status: active", "status: " + status), encoding="utf-8")
            with self.forbid_mutation() as stack:
                if status == "pending":
                    stack.enter_context(patch.object(component_search, "consumer_cache", side_effect=AssertionError))
                info = component_search.capabilities(self.knowledge_root, registry=registry)
                self.assertEqual(info["status"], status)
                self.assertEqual(bool(info["ready_targets"]), status == "active")
                for command in commands:
                    stream = io.StringIO()
                    with redirect_stdout(stream):
                        code = component_search.main(command)
                    payload = json.loads(stream.getvalue())
                    if status == "pending":
                        self.assertNotEqual(code, 0)
                        self.assert_status(payload, "unavailable")
                        self.assertNotIn("results", payload)
                        self.assertNotIn("files", payload)
                    else:
                        self.assertEqual(code, 0, payload)
                        self.assertTrue(payload.get("results") or payload.get("files"))

    def test_unchanged_publication_reuses_validation_across_readonly_operations(self):
        if os.name != "posix":
            self.skipTest("requires POSIX change timestamps")
        ready = self.publish()
        with self.forbid_mutation(), patch.object(component_search, "validate_index", side_effect=AssertionError):
            self.assertTrue(self.query()["results"])
            self.assertTrue(component_search.capabilities(self.knowledge_root, registry=REGISTRY)["ready_targets"])
            self.assertTrue(self.read_identity(ready)["files"])

    def test_old_publication_or_unavailable_guard_requires_validation(self):
        self.publish()
        path = self.cache / component_search.READY_TARGETS_FILE
        catalog = json.loads(path.read_text())
        for legacy in (False, True):
            if legacy:
                catalog["targets"][0].pop("_reuse_guard", None)
                path.write_text(json.dumps(catalog))
            with self.forbid_mutation() as stack:
                if not legacy:
                    stack.enter_context(patch.object(component_search, "reuse_guard", return_value=None))
                validate = stack.enter_context(patch.object(component_search, "validate_index",
                                                            wraps=component_search.validate_index))
                self.assertTrue(self.query()["results"])
                validate.assert_called_once()

    def publish(self, version="9.2.0", *, refresh=False):
        result = component_search.prepare(
            self.knowledge_root, registry=REGISTRY, archive_url=self.server.url,
            platform="950", version=version, session_id="deployment:" + version, publish=True, refresh=refresh,
        )
        self.assert_status(result, "ready")
        return result

    def query(self, **kwargs):
        return component_search.search(
            self.knowledge_root, registry=REGISTRY, platform="950", version=kwargs.pop("version", "9.2.0"),
            filters={"api": "asc_abs"}, no_prepare=True, **kwargs,
        )

    def cache_state(self):
        return {p.relative_to(self.cache).as_posix(): (
            p.stat().st_mtime_ns, p.stat().st_mode,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None,
        ) for p in [self.cache, *self.cache.rglob("*")] if "__pycache__" not in p.parts}

    def forbid_mutation(self):
        stack = ExitStack()
        for name in ("prepare", "open_url", "write_json", "build_index", "mark_snapshot_used",
                     "prune_session_cache", "prune_stale_cache"):
            stack.enter_context(patch.object(component_search, name, side_effect=AssertionError(name)))
        return stack

    def test_empty_cache_is_not_ready_and_capabilities_does_not_create_cache(self):
        self.assertEqual(component_search.capabilities(self.knowledge_root, registry=REGISTRY)["ready_targets"], [])
        with self.forbid_mutation():
            self.assert_status(self.query(), "not_ready")
        self.assertFalse(self.cache.exists())

    def test_search_reuses_native_results_without_network_session_or_cache_writes(self):
        self.publish()
        regular = component_search.search(
            self.knowledge_root, registry=REGISTRY, archive_url=self.server.url,
            platform="950", version="9.2.0", session_id="deployment:9.2.0", filters={"api": "asc_abs"},
        )
        before = self.cache_state()
        self.server.requests.clear()
        with self.forbid_mutation():
            actual = self.query(session_id="new-mcp-request")
        self.assertEqual(actual, regular)
        for view in ("full", "summary"):
            self.assertEqual(component_search.result_view(actual, view), component_search.result_view(regular, view))
        self.assertEqual(self.server.requests, [])
        self.assertEqual(before, self.cache_state())

    def test_single_prepare_publishes_multiple_full_versions_without_batch_mode(self):
        self.publish()
        self.publish("9.3.0-beta.1")
        self.publish("9.2.0.1")
        with self.forbid_mutation():
            info = component_search.capabilities(self.knowledge_root, registry=REGISTRY)
            self.assertEqual({r["cann_version"] for r in info["ready_targets"]}, {"9.2.0", "9.3.0-beta.1", "9.2.0.1"})
            for version in ("9.2.0", "9.3.0-beta.1", "9.2.0.1"):
                self.assertEqual(self.query(version=version)["schema"], "asc-search-results/1")
            self.assert_status(self.query(version="9.3.0"), "not_ready")

    def test_capabilities_and_search_both_reject_missing_index(self):
        prepared = self.publish()
        (Path(prepared["index_dir"]) / "index.json").unlink()
        with self.forbid_mutation():
            info = component_search.capabilities(self.knowledge_root, registry=REGISTRY)
            self.assertEqual(info["ready_targets"], [])
            self.assertEqual(info["readiness_errors"], [
                {"platform": "950", "cann_version": "9.2.0", "arch": "3510", "error_kind": "integrity"}])
            self.assert_status(self.query(), "not_ready")

    def test_broken_catalog_only_recovered_by_successful_explicit_prepare(self):
        original = self.publish()
        path = self.cache / component_search.READY_TARGETS_FILE
        self.publish_archive(extra_files={DEMO_DOC: "---\nchanged: fixture\n---\n# changed\n"})
        old = time.time() - 2 * component_search.SESSION_MAX_AGE
        os.utime(Path(original["data_root"]).parent, (old, old))
        for session in (self.cache / "sessions").glob("*.json"):
            os.utime(session, (old, old))
        for broken in (b"{", b'{"targets":null}', b"\xff"):
            with self.subTest(broken=broken):
                path.write_bytes(broken)
                with self.forbid_mutation():
                    self.assert_status(self.query(), "not_ready")
                    info = component_search.capabilities(self.knowledge_root, registry=REGISTRY)
                    self.assertEqual(info["ready_targets"], [])
                local = component_search.search(
                    self.knowledge_root, registry=REGISTRY, archive_url=self.server.url,
                    platform="950", version="9.3.0", filters={"api": "asc_abs"}, refresh=True,
                )
                self.assertTrue(local["results"])
                self.assertEqual(path.read_bytes(), broken)
                self.publish("9.3.0", refresh=True)
                self.assertTrue(Path(original["index_dir"]).exists())
                self.assertTrue(self.query(version="9.3.0")["results"])
                self.assert_status(self.query(), "not_ready")

    def test_invalid_evidence_selection_does_not_report_snapshot_failure(self):
        prepared = self.publish()
        for path in ("not-a-doc.md", "include/c_api/foo.h", "../outside.md"):
            stream = io.StringIO()
            with self.subTest(path=path), self.forbid_mutation(), redirect_stdout(stream):
                code = component_search.main([
                    "read", "--read-only", "--json", "--knowledge-root", str(self.knowledge_root),
                    "--registry", str(REGISTRY), "--source-commit", "artifact:" + prepared["archive_sha256"],
                    "--platform", "950", "--cann-version", "9.2.0", "--paths", path,
                ])
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(stream.getvalue())["error_kind"], "invalid_request")

    def test_published_contract_change_is_not_silently_repaired(self):
        prepared = self.publish()
        path = Path(prepared["index_dir"]) / ".component-contract.json"
        path.write_text('{"cache_contract_sha256": "changed"}')
        with self.forbid_mutation():
            self.assert_status(self.query(), "not_ready")

    def test_damaged_index_with_restored_mtime_cannot_reuse_published_validation(self):
        prepared = self.publish()
        path = Path(prepared["index_dir"]) / "index.json"
        stamp = path.stat()
        path.write_bytes(b"!" + path.read_bytes()[1:])
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with self.forbid_mutation():
            self.assert_status(self.query(), "not_ready")
            with self.assertRaises(component_search.TargetNotReady):
                self.read_identity(prepared)

    def test_evidence_budget_failure_is_a_request_error(self):
        prepared = self.publish()
        stream = io.StringIO()
        with self.forbid_mutation(), redirect_stdout(stream):
            code = component_search.main([
                "read", "--read-only", "--json", "--knowledge-root", str(self.knowledge_root),
                "--registry", str(REGISTRY), "--source-commit", "artifact:" + prepared["archive_sha256"],
                "--platform", "950", "--cann-version", "9.2.0", "--paths", DEMO_DOC, "--max-bytes", "1",
            ])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stream.getvalue())["error_kind"], "invalid_request")

    def test_published_snapshot_is_not_pruned_after_session_expiry(self):
        first = self.publish()
        self.publish_archive(extra_files={DEMO_DOC: "---\nchanged: fixture\n---\n# changed\n"})
        self.publish("9.3.0")
        old = time.time() - 2 * component_search.SESSION_MAX_AGE
        for p in (self.cache / "sessions").glob("*.json"):
            os.utime(p, (old, old))
        os.utime(Path(first["data_root"]).parent, (old, old))
        with component_search.preparation_lock(self.cache):
            component_search.prune_stale_cache(self.cache, "f" * 64)
        self.assertTrue(Path(first["index_dir"]).is_dir())

    def test_readonly_cli_new_process_uses_published_target(self):
        self.publish()
        self.server.requests.clear()
        proc = subprocess.run(
            [sys.executable, "-B", str(COMPONENT_SEARCH), "search", "--no-prepare",
             "--knowledge-root", str(self.knowledge_root), "--registry", str(REGISTRY),
             "--platform", "950", "--cann-version", "9.2.0", "--api", "asc_abs"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["schema"], "asc-search-results/1")
        self.assertEqual(self.server.requests, [])

    def test_no_prepare_rejects_refresh_or_archive_override(self):
        self.publish()
        for kwargs in ({"refresh": True}, {"archive_url": self.server.url}):
            with self.subTest(kwargs=kwargs), self.forbid_mutation():
                result = self.query(**kwargs)
                self.assertEqual(result.get("error_kind"), "invalid_request")

    def test_readonly_cache_works_with_ordinary_user_and_read_only_permissions(self):
        if os.name != "posix":
            self.skipTest("Unix mode-bit permissions are required")
        prepared = self.publish()
        self.base.chmod(0o755)
        resources = [self.cache, *self.cache.rglob("*")]
        modes = {path: path.stat().st_mode & 0o777 for path in resources}
        for path in resources:
            path.chmod(0o555 if path.is_dir() else 0o444)
        identity = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
        common = ["--knowledge-root", str(self.knowledge_root), "--registry", str(REGISTRY),
                  "--platform", "950", "--cann-version", "9.2.0"]
        try:
            for operation in (["search", "--no-prepare", *common, "--api", "asc_abs"],
                              ["read", "--read-only", "--json", *common, "--source-commit",
                               "artifact:" + prepared["archive_sha256"], "--paths", DEMO_DOC]):
                proc = subprocess.run([sys.executable, "-B", str(COMPONENT_SEARCH), *operation],
                                      capture_output=True, text=True, timeout=30, cwd=self.base, **identity)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn("schema", json.loads(proc.stdout))
        finally:
            for path, mode in modes.items():
                path.chmod(mode)

    def test_readonly_mode_requires_explicit_target(self):
        self.publish()
        for platform, version in ((None, "9.2.0"), ("950", None)):
            with self.subTest(platform=platform, version=version), self.forbid_mutation():
                result = component_search.search(self.knowledge_root, registry=REGISTRY,
                                                platform=platform, version=version, filters={"api": "asc_abs"}, no_prepare=True)
                self.assertEqual(result.get("error_kind"), "invalid_request")

    def read_identity(self, prepared, paths=None):
        return component_search.read_evidence(
            self.knowledge_root, None, paths or [DEMO_DOC], registry=REGISTRY, read_only=True,
            source_commit="artifact:" + prepared["archive_sha256"], platform="950", version="9.2.0", arch="3510",
        )

    def test_evidence_reads_original_snapshot_without_result_file_or_writes(self):
        prepared = self.publish()
        before = self.cache_state()
        with self.forbid_mutation():
            bundle = self.read_identity(prepared)
        self.assertEqual(bundle["schema"], "asc-devkit-evidence/1")
        self.assertEqual(bundle["source_commit"], "artifact:" + prepared["archive_sha256"])
        page = bundle["files"][0]
        self.assertEqual(page["text"], (Path(prepared["data_root"]) / DEMO_DOC).read_text())
        self.assertTrue(page["complete"])
        self.assertEqual(before, self.cache_state())

    def test_evidence_remains_bound_to_original_snapshot_after_new_publication(self):
        original = self.publish()
        self.publish_archive(extra_files={"docs/zh/new.md": "---\napi: new\n---\n# new\n"})
        current = self.publish(refresh=True)
        self.assertNotEqual(original["archive_sha256"], current["archive_sha256"])
        with self.forbid_mutation():
            evidence = self.read_identity(original)
        self.assertEqual(evidence["source_commit"], "artifact:" + original["archive_sha256"])

    def test_evidence_rejects_changed_document_and_unsafe_paths(self):
        prepared = self.publish()
        for path in ("../../outside.md", str(Path(prepared["data_root"]) / DEMO_DOC)):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.read_identity(prepared, [path])
        (Path(prepared["data_root"]) / DEMO_DOC).write_text("changed")
        with self.assertRaises(component_search.TargetNotReady):
            self.read_identity(prepared)

    def test_read_cli_returns_json_without_result_file(self):
        prepared = self.publish()
        stream = io.StringIO()
        with self.forbid_mutation(), redirect_stdout(stream):
            code = component_search.main([
                "read", "--read-only", "--json", "--knowledge-root", str(self.knowledge_root),
                "--registry", str(REGISTRY), "--source-commit", "artifact:" + prepared["archive_sha256"],
                "--platform", "950", "--arch", "3510", "--cann-version", "9.2.0", "--paths", DEMO_DOC,
            ])
        self.assertEqual(code, 0, stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue())["schema"], "asc-devkit-evidence/1")

    def test_entrypoint_declaration_rejects_unsafe_paths(self):
        entry = component_search.component_entry(self.knowledge_root, registry=REGISTRY)
        for path in ("/tmp/search.py", "../search.py", "C:\\search.py", "script.sh"):
            broken = deepcopy(entry)
            broken["mcp"]["entrypoint"] = path
            with self.subTest(path=path), self.assertRaises(component_search.RegistryError):
                component_search.validate_component_entry("ascendc-devkit", broken)
