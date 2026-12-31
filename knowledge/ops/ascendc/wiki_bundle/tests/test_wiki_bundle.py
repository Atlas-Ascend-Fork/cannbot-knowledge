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

"""Regression tests for the self-contained Ascend C wiki_bundle (including N1-N7 card filename admission)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BUNDLE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BUNDLE_DIR / "scripts"
for _p in (str(BUNDLE_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_wiki_index as wiki_builder  # noqa: E402
import validate as wiki_validate  # noqa: E402
import wiki_query  # noqa: E402


class TestWikiBundle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wiki-bundle-test-")
        self.tmp = Path(self._tmp.name).resolve()
        self.cache = self.tmp / "cache"
        base_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ASC_HARNESS", "ASC_WIKIS_CACHE_DIR", "ASC_DEVKIT_CACHE_DIR", "ASC_HARNESS_USER_WIKI", "CANNBOT_MCP_URL", "ASC_CANNBOT_MCP_URL")
        }
        self.env = dict(
            base_env,
            HOME=str(self.tmp / "home"),
            ASC_HARNESS_CACHE_DIR=str(self.cache),
            PYTHONDONTWRITEBYTECODE="1",
        )
        (self.tmp / "home").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, script: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(BUNDLE_DIR / script), *args],
            cwd=str(BUNDLE_DIR),
            env=self.env if env is None else env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_build_and_reuse_cache(self) -> None:
        p1 = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
        d1 = json.loads(p1.stdout)
        self.assertTrue(d1["ok"])
        self.assertGreaterEqual(d1["compiled_cards"], 300)
        self.assertGreaterEqual(d1["topics_entries"], 2)
        self.assertGreaterEqual(d1["handbook_entries"], 40)
        self.assertTrue((Path(d1["cards_dir"]) / "catalog.json").is_file())
        self.assertTrue((Path(d1["topics_dir"]) / "topics.json").is_file())

        # Second build reuses fingerprint cache cleanly
        p2 = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        d2 = json.loads(p2.stdout)
        self.assertEqual(d2["fingerprint"], d1["fingerprint"])

    def test_query_discover_search_and_topics(self) -> None:
        p_disc = self._run("wiki_query.py", "discover", "--format", "json")
        self.assertEqual(p_disc.returncode, 0, p_disc.stdout + p_disc.stderr)
        disc = json.loads(p_disc.stdout)
        self.assertGreaterEqual(disc["card_count"], 300)
        self.assertIn("reduce", disc["topic_families"])
        self.assertIn("matmul", disc["topic_families"])
        self.assertIn("diagnosis", disc["topic_families"])

        p_lit = self._run("wiki_query.py", "search", "507035", "--match", "literal", "--read-only")
        self.assertEqual(p_lit.returncode, 0, p_lit.stdout + p_lit.stderr)
        lit = json.loads(p_lit.stdout)
        self.assertGreaterEqual(len(lit["results"]), 1)
        self.assertTrue(any("507035" in r["id"] for r in lit["results"]))
        self.assertTrue(Path(lit["results"][0]["source_path"]).is_relative_to(BUNDLE_DIR / "cards"))

        p_top = self._run("wiki_query.py", "topics", "--family", "reduce", "--read-only")
        self.assertEqual(p_top.returncode, 0, p_top.stdout + p_top.stderr)
        top = json.loads(p_top.stdout)
        aspects = {entry["aspect"] for entry in top["families"]["reduce"]}
        self.assertEqual(aspects, {"tiling", "optimization"})
        self.assertGreaterEqual(len(top["handbooks"]["reduce"]), 2)
        self.assertTrue(Path(top["handbooks"]["reduce"][0]["source_path"]).is_file())

        p_mm = self._run("wiki_query.py", "topics", "--family", "matmul", "--read-only")
        self.assertEqual(p_mm.returncode, 0, p_mm.stdout + p_mm.stderr)
        mm = json.loads(p_mm.stdout)
        self.assertGreaterEqual(len(mm["handbooks"]["matmul"]), 3)

    def test_read_only_fails_when_cache_missing(self) -> None:
        p = self._run("wiki_query.py", "discover", "--read-only")
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        payload = json.loads(p.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "cache_missing")
        self.assertIn("build_wiki_index.py", payload["rebuild_command"])

        p_txt = self._run("wiki_query.py", "discover", "--read-only", "--format", "text")
        self.assertNotEqual(p_txt.returncode, 0)
        self.assertNotIn("Traceback", p_txt.stdout + p_txt.stderr)
        self.assertIn("build_wiki_index.py", p_txt.stderr)

    def test_fingerprint_tracks_builder_scripts_and_single_cold_hash(self) -> None:
        sandbox = self.tmp / "fp_bundle"
        shutil.copytree(
            BUNDLE_DIR,
            sandbox,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"),
        )
        fp0 = wiki_builder.compute_source_fingerprint(sandbox)
        builder_copy = sandbox / "build_wiki_index.py"
        builder_copy.write_text(builder_copy.read_text(encoding="utf-8") + "\n# touch\n", encoding="utf-8")
        fp1 = wiki_builder.compute_source_fingerprint(sandbox)
        self.assertNotEqual(fp1, fp0)

        script_copy = sandbox / "scripts" / "wiki_model.py"
        script_copy.write_text(script_copy.read_text(encoding="utf-8") + "\n# touch\n", encoding="utf-8")
        fp2 = wiki_builder.compute_source_fingerprint(sandbox)
        self.assertNotEqual(fp2, fp1)

        calls = 0
        orig_fp = wiki_builder.compute_source_fingerprint

        def counted_fp(*args, **kwargs):
            nonlocal calls
            calls += 1
            return orig_fp(*args, **kwargs)

        cold_base = self.tmp / "cold_wikis"
        with patch.object(wiki_builder, "compute_source_fingerprint", side_effect=counted_fp):
            cache_dir, meta = wiki_query.ensure_cache(cold_base, read_only=False)
        self.assertEqual(calls, 1)
        self.assertTrue((cache_dir / "cards" / "catalog.json").is_file())
        self.assertEqual(meta["fingerprint"], orig_fp())

    def test_concurrent_force_builds_preserve_siblings_and_rollback(self) -> None:
        wikis_base = self.cache / "wikis"
        sibling = wikis_base / "0123456789abcdef"
        sibling.mkdir(parents=True)
        (sibling / "sentinel.txt").write_text("keep-me", encoding="utf-8")

        procs = [
            subprocess.Popen(
                [sys.executable, str(BUNDLE_DIR / "build_wiki_index.py"), "--force", "--format", "json"],
                cwd=str(BUNDLE_DIR),
                env=self.env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(3)
        ]
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            self.assertEqual(proc.returncode, 0, out + err)
            self.assertTrue(json.loads(out)["ok"])

        self.assertTrue((sibling / "sentinel.txt").is_file(), "other fingerprint caches must be preserved")

        # Verify rollback preserves existing cache when os.replace fails on publish
        fp = wiki_builder.compute_source_fingerprint()
        target_dir = wikis_base / fp
        self.assertTrue((target_dir / "meta.json").is_file())
        orig_replace = os.replace
        calls = 0

        def flaky_replace(src, dst):
            nonlocal calls
            calls += 1
            # Call 1 moves target -> backup; Call 2 moves tmp -> target (inject failure!)
            if calls == 2:
                raise OSError("simulated publish failure")
            return orig_replace(src, dst)

        with patch.object(wiki_builder.os, "replace", side_effect=flaky_replace):
            with self.assertRaises(OSError):
                wiki_builder.build_cache(wikis_base, force=True, fingerprint=fp)

        self.assertTrue((target_dir / "meta.json").is_file())
        self.assertTrue((target_dir / "cards" / "catalog.json").is_file())
        p_check = self._run("wiki_query.py", "discover", "--read-only")
        self.assertEqual(p_check.returncode, 0, p_check.stdout + p_check.stderr)
        self.assertTrue(json.loads(p_check.stdout)["ok"])

    def test_platform_resolution_aliases_ambiguous_and_unknown(self) -> None:
        p_950 = self._run("wiki_query.py", "list", "--platform", "950")
        self.assertEqual(p_950.returncode, 0, p_950.stdout + p_950.stderr)
        base_count = len(json.loads(p_950.stdout)["results"])
        self.assertGreater(base_count, 0)

        for alias in ("A5", "3510", "arch3510", "Ascend950DT_9582"):
            with self.subTest(alias=alias):
                p = self._run("wiki_query.py", "list", "--platform", alias, "--read-only")
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertEqual(len(json.loads(p.stdout)["results"]), base_count)
                ps = self._run("wiki_query.py", "search", "UB", "--platform", alias, "--read-only")
                self.assertEqual(ps.returncode, 0, ps.stdout + ps.stderr)
                self.assertGreater(len(json.loads(ps.stdout)["results"]), 0)

        for amb in ("2201", "arch22"):
            with self.subTest(ambiguous=amb):
                p = self._run("wiki_query.py", "list", "--platform", amb, "--read-only")
                self.assertNotEqual(p.returncode, 0)
                payload = json.loads(p.stdout)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error"]["code"], "ambiguous_platform")
                self.assertEqual(payload["error"]["candidates"], ["a2", "a3"])

        for bad in ("unknown_chip_999", ""):
            with self.subTest(bad=bad):
                p = self._run("wiki_query.py", "search", "UB", "--platform", bad, "--read-only")
                self.assertNotEqual(p.returncode, 0)
                payload = json.loads(p.stdout)
                self.assertFalse(payload["ok"])
                self.assertIn("supported", payload["error"])

    def test_invalid_limit_and_unknown_family_rejected(self) -> None:
        self._run("build_wiki_index.py")
        for bad_limit in ("0", "-1"):
            p = self._run("wiki_query.py", "search", "UB", "--limit", bad_limit, "--read-only")
            self.assertNotEqual(p.returncode, 0)
            payload = json.loads(p.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["code"], "invalid_argument")

        p_fam = self._run("wiki_query.py", "topics", "--family", "nonexistent_family", "--read-only")
        self.assertNotEqual(p_fam.returncode, 0)
        payload = json.loads(p_fam.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "unknown_family")
        self.assertIn("reduce", payload["error"]["available"])

    def test_corrupt_cache_and_path_escape_return_structured_json(self) -> None:
        p_build = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)
        cache_dir = Path(json.loads(p_build.stdout)["cache_dir"])
        orig_meta = (cache_dir / "meta.json").read_text(encoding="utf-8")
        orig_cat = (cache_dir / "cards" / "catalog.json").read_text(encoding="utf-8")

        scenarios = [
            ("corrupt_meta_json", lambda: (cache_dir / "meta.json").write_text("{bad json", encoding="utf-8")),
            (
                "missing_meta_fp",
                lambda: (cache_dir / "meta.json").write_text(
                    json.dumps({"source_commit": "abc"}), encoding="utf-8"
                ),
            ),
            (
                "bad_cards_type",
                lambda: (cache_dir / "cards" / "catalog.json").write_text(
                    json.dumps({"cards": "not-a-list"}), encoding="utf-8"
                ),
            ),
            (
                "missing_card_field",
                lambda: (cache_dir / "cards" / "catalog.json").write_text(
                    json.dumps({"cards": [{"id": "x", "path": "a.md"}]}), encoding="utf-8"
                ),
            ),
            (
                "card_path_escape",
                lambda: (cache_dir / "cards" / "catalog.json").write_text(
                    json.dumps(
                        {"cards": [{"id": "x", "title": "t", "summary": "s", "path": "../../etc/passwd"}]}
                    ),
                    encoding="utf-8",
                ),
            ),
        ]
        for label, corrupt in scenarios:
            with self.subTest(scenario=label):
                (cache_dir / "meta.json").write_text(orig_meta, encoding="utf-8")
                (cache_dir / "cards" / "catalog.json").write_text(orig_cat, encoding="utf-8")
                corrupt()
                p = self._run("wiki_query.py", "discover", "--read-only")
                self.assertNotEqual(p.returncode, 0, label)
                self.assertNotIn("Traceback", p.stdout + p.stderr)
                payload = json.loads(p.stdout)
                self.assertFalse(payload["ok"], label)
                self.assertEqual(payload["error"]["code"], "corrupt_cache")

    def test_check_bundle_rejects_manifest_mutations(self) -> None:
        sandbox = self.tmp / "gate_sandbox"
        (sandbox / "common").mkdir(parents=True)
        (sandbox / "ops" / "ascendc").mkdir(parents=True)
        shutil.copy2(
            BUNDLE_DIR.parents[2] / "common" / "skill-spec.json",
            sandbox / "common" / "skill-spec.json",
        )
        target = sandbox / "ops" / "ascendc" / "wiki_bundle"
        shutil.copytree(
            BUNDLE_DIR,
            target,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"),
        )
        base = json.loads((target / "bundle.json").read_text(encoding="utf-8"))
        mutations = [
            ("missing_role", lambda d: d.pop("role")),
            ("missing_cache_namespace", lambda d: d.pop("cache_namespace")),
            ("bad_contract", lambda d: d.__setitem__("contract_version", "wikis.v99")),
            ("empty_build_cache", lambda d: d.__setitem__("build_cache", [])),
            ("shell_build_cache", lambda d: d.__setitem__("build_cache", [["sh", "-c", "true"]])),
            ("escape_skill_path", lambda d: d["skills"]["asc-harness-query-find-wikis"].__setitem__("path", "../../etc")),
        ]
        for label, mutate in mutations:
            with self.subTest(mutation=label):
                mutated = json.loads(json.dumps(base))
                mutate(mutated)
                (target / "bundle.json").write_text(
                    json.dumps(mutated, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                proc = subprocess.run(
                    [sys.executable, str(target / "check_bundle.py"), "--json"],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(proc.returncode, 0, label + ": " + proc.stdout)
                self.assertFalse(json.loads(proc.stdout)["ok"], label)

    def test_check_bundle_passes(self) -> None:
        p = self._run("check_bundle.py", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        payload = json.loads(p.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["issue_count"], 0)
        self.assertGreaterEqual(payload["card_count"], 300)
        self.assertGreaterEqual(payload["handbook_count"], 40)

    def test_card_filename_admission_rules_n1_to_n7(self) -> None:
        """Negative tests proving N1-N7 filename gates block every anti-pattern."""
        config = wiki_validate.load_config(BUNDLE_DIR / "cards")
        topic_cards, families = wiki_validate.load_topic_families(BUNDLE_DIR / "topics" / "families.json")

        def run_check(rel: str, tags: list[str] | None = None, source: str = "shipped") -> list[str]:
            parts = rel.split("/")
            card = {
                "id": rel[:-3],
                "path": rel,
                "category": parts[0],
                "subcategory": parts[1] if len(parts) == 3 else None,
                "tags": tags or ["domain/memory-layout", "mechanism/ub-capacity"],
            }
            errs, _ = wiki_validate.check_filename(
                card, rel, config, source, topic_card_families=topic_cards, known_families=families
            )
            return errs

        # N1: 2-level path forbidden for shipped cards
        errs = run_check("optimization/ub-fusion-reuse.md")
        self.assertTrue(any("[N1]" in e for e in errs), errs)

        # N2: leading digit, uppercase, underscore, >5 segments, >44 chars
        for bad in (
            "debugging/runtime-faults/507035-workspace-oob.md",
            "precision/special-values/FTZ-subnormal-mismatch.md",
            "precision/special-values/ftz_subnormal_mismatch.md",
            "optimization/memory-and-cache/vec-ub-fusion-eliminate-intermediate-roundtrip.md",
        ):
            errs = run_check(bad)
            self.assertTrue(any("[N2]" in e for e in errs), (bad, errs))

        # N3: conjunctions/prepositions/vague fillers banned
        for bad in (
            "precision/verification/golden-and-tolerance.md",
            "design/tiling-principles/colsplit-routing-strategy.md",
        ):
            errs = run_check(bad)
            self.assertTrue(any("[N3]" in e for e in errs), (bad, errs))

        # N4: repeating category or banned subcategory words
        for bad in (
            "optimization/pipeline/state-residency-optimization.md",
            "precision/verification/precision-tolerance-criterion.md",
            "design/simt-programming/simt-dcache-amplification.md",
            "debugging/runtime-faults/workspace-oob-fault.md",
        ):
            errs = run_check(bad)
            self.assertTrue(any("[N4]" in e for e in errs), (bad, errs))

        # N5: non-canonical aliases banned everywhere; canonical codes banned outside migration/
        for bad in (
            "optimization/pipeline/arch35-state-residency.md",
            "migration/arch-differences/3510-dma-changes.md",
            "optimization/pipeline/950-state-residency.md",
        ):
            errs = run_check(bad)
            self.assertTrue(any("[N5]" in e for e in errs), (bad, errs))
        # Valid migration/ prefixed canonical platform names pass
        self.assertEqual(run_check("migration/platform-capabilities/plat-310p-datacopypad-fallback.md"), [])
        self.assertEqual(run_check("migration/arch-differences/diff-a2-950-dma-semantics.md"), [])

        # N6: error/<code> tag requires err-<code>- prefix; orphan err- prefix rejected
        errs_missing_err = run_check(
            "debugging/runtime-faults/recurrent-pointer-oob.md",
            tags=["domain/memory-layout", "symptom/device-error", "mechanism/address-space", "error/507035"],
        )
        self.assertTrue(any("[N6]" in e for e in errs_missing_err), errs_missing_err)
        errs_orphan_err = run_check("debugging/runtime-faults/err-507035-recurrent-pointer.md", tags=["domain/memory-layout"])
        self.assertTrue(any("[N6]" in e for e in errs_orphan_err), errs_orphan_err)

        # N6: topics/families.json card requires op-<family>- prefix; unregistered op- rejected
        custom_topics = {"design/tiling-principles/reduce-colsplit-routing": {"reduce"}}
        card_bad_op = {
            "id": "design/tiling-principles/reduce-colsplit-routing",
            "path": "design/tiling-principles/reduce-colsplit-routing.md",
            "category": "design",
            "subcategory": "tiling-principles",
            "tags": ["domain/tiling", "mechanism/ub-capacity"],
        }
        errs_op, _ = wiki_validate.check_filename(
            card_bad_op, card_bad_op["path"], config, "shipped",
            topic_card_families=custom_topics, known_families={"reduce"},
        )
        self.assertTrue(any("[N6]" in e for e in errs_op), errs_op)
        errs_unreg_op = run_check("optimization/pipeline/op-unknown-state-residency.md")
        self.assertTrue(any("[N6]" in e for e in errs_unreg_op), errs_unreg_op)

        # N7: intra-stem repeated segment & duplicate stem across different subcategories
        errs_dup_seg = run_check("optimization/memory-and-cache/ub-ub-fusion.md")
        self.assertTrue(any("[N7]" in e for e in errs_dup_seg), errs_dup_seg)

        sandbox_cards = self.tmp / "dup_cards"
        shutil.copytree(BUNDLE_DIR / "cards", sandbox_cards)
        src_card = sandbox_cards / "precision/special-values/ftz-subnormal-mismatch.md"
        dup_card = sandbox_cards / "precision/verification/ftz-subnormal-mismatch.md"
        shutil.copy2(src_card, dup_card)
        corp_errs, _ = wiki_validate.validate_root(sandbox_cards, source="shipped", check_index=False)
        self.assertTrue(any("[N7]" in e and "duplicate filename stem" in e for e in corp_errs), corp_errs)

    def test_empty_corpus_fails_loudly_and_zero_hits_emit_explicit_warning(self) -> None:
        p_build = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)
        cache_dir = Path(json.loads(p_build.stdout)["cache_dir"])

        # 1. Valid non-empty corpus with 0 search hits: ok=True, hit_count=0, empty_corpus=False, zero_hits warning
        p_zero = self._run(
            "wiki_query.py", "search", "zz_nonexistent_token_iss23_xyz", "--platform", "950", "--read-only"
        )
        self.assertEqual(p_zero.returncode, 0, p_zero.stdout + p_zero.stderr)
        zero = json.loads(p_zero.stdout)
        self.assertTrue(zero["ok"])
        self.assertEqual(zero["hit_count"], 0)
        self.assertGreaterEqual(zero["corpus_cards"], 300)
        self.assertFalse(zero["empty_corpus"])
        self.assertEqual(zero["results"], [])
        self.assertTrue(any(w.get("code") == "zero_hits" for w in zero["warnings"]), zero)

        # 2. All 10 historical ISS-23 queries must hit on the shipped corpus
        iss23_queries = (
            "RMSNorm dynamic quant per-token reduction 950",
            "SIMT exp 向量 性能",
            "SIMT UB shared 同步 max",
            "SWIGLU",
            "SIMT VF",
            "REGBASE VF",
            "MTE2 MTE3 synchronization GM UB copy",
            "asc_sync_notify asc_sync_wait",
            "scatter latency small shape kernel launch",
            "asc_vf_call __simt_vf__",
        )
        for q in iss23_queries:
            with self.subTest(iss23_query=q):
                pq = self._run("wiki_query.py", "search", q, "--platform", "950", "--read-only")
                self.assertEqual(pq.returncode, 0, pq.stdout + pq.stderr)
                dq = json.loads(pq.stdout)
                self.assertTrue(dq["ok"])
                self.assertFalse(dq["empty_corpus"])
                self.assertGreater(dq["hit_count"], 0, q)
                self.assertEqual(dq["hit_count"], len(dq["results"]))

        # 3. Empty corpus (catalog.json with cards=[]) must NEVER return ok=True or exit 0
        cat_path = cache_dir / "cards" / "catalog.json"
        cat_path.write_text(json.dumps({"cards": []}), encoding="utf-8")
        for sub_args in (
            ("discover", "--read-only"),
            ("list", "--platform", "950", "--read-only"),
            ("search", "SIMT VF", "--platform", "950", "--read-only"),
            ("topics", "--read-only"),
        ):
            with self.subTest(empty_cmd=sub_args[0]):
                pe = self._run("wiki_query.py", *sub_args)
                self.assertNotEqual(pe.returncode, 0, sub_args)
                de = json.loads(pe.stdout)
                self.assertFalse(de["ok"], de)
                self.assertTrue(de["empty_corpus"], de)
                self.assertEqual(de["corpus_cards"], 0)
                if sub_args[0] in ("list", "search"):
                    self.assertEqual(de["hit_count"], 0)
                self.assertEqual(de["error"]["code"], "empty_corpus")
                self.assertTrue(any(w.get("code") == "empty_corpus" for w in de["warnings"]), de)
                self.assertIn("build_wiki_index.py", de["rebuild_command"])

        pe_txt = self._run("wiki_query.py", "search", "SIMT VF", "--read-only", "--format", "text")
        self.assertNotEqual(pe_txt.returncode, 0)
        self.assertIn("empty_corpus", pe_txt.stderr)

    def test_iss24_dav3510_architecture_cards_indexed_and_top_ranked(self) -> None:
        self._run("build_wiki_index.py", "--format", "json")
        expected = (
            ("l0c2ub mix12", "dav-3510", "implementation/sync-and-pipeline/mix12-l0c2ub-double-buffer"),
            ("nd2nz k tail", "dav-3510", "implementation/data-movement/nd2nz-unaligned-k-tail-guard"),
            ("matmul vecin t1", "950", "implementation/compute/matmul-vecin-k-tail-route"),
            ("loadalign unpack half", "950", "implementation/compute/loadalign-unpack-half-lanes"),
            ("bisheng exit70 ice", "950", "debugging/compile-errors/bisheng-exit70-wy-ut-flatten"),
        )
        for query, platform, card_id in expected:
            with self.subTest(query=query, card_id=card_id):
                proc = self._run("wiki_query.py", "search", query, "--platform", platform, "--read-only")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                data = json.loads(proc.stdout)
                self.assertTrue(data["ok"])
                self.assertFalse(data["empty_corpus"])
                self.assertGreater(data["hit_count"], 0)
                self.assertEqual(data["results"][0]["id"], card_id, data["results"][:3])

    def test_bp1_exact_slug_search_and_get_subcommand(self) -> None:
        self._run("build_wiki_index.py", "--format", "json")
        slug_targets = (
            "template-specialization-fastdiv-addressing",
            "compiler-vf-inline-spill-controls",
            "loop-unroll-disassembly-variants",
            "manual-unroll-can-regress",
            "vf-hardware-loop-coding-rules",
            "ub-l1-direct-cv",
        )
        for slug in slug_targets:
            with self.subTest(slug=slug):
                ps = self._run("wiki_query.py", "search", slug, "--read-only")
                self.assertEqual(ps.returncode, 0, ps.stdout + ps.stderr)
                ds = json.loads(ps.stdout)
                self.assertTrue(ds["ok"])
                self.assertGreater(ds["hit_count"], 0)
                self.assertEqual(Path(ds["results"][0]["id"]).name, slug)
                self.assertEqual(ds["results"][0]["score"], 1.0)

                pg = self._run("wiki_query.py", "get", slug, "--read-only")
                self.assertEqual(pg.returncode, 0, pg.stdout + pg.stderr)
                dg = json.loads(pg.stdout)
                self.assertTrue(dg["ok"])
                self.assertEqual(Path(dg["card"]["id"]).name, slug)
                self.assertTrue(Path(dg["card"]["source_path"]).is_file())

                # Exact full ID also works
                full_id = dg["card"]["id"]
                pg_full = self._run("wiki_query.py", "get", full_id, "--read-only")
                self.assertEqual(pg_full.returncode, 0, pg_full.stdout + pg_full.stderr)
                self.assertEqual(json.loads(pg_full.stdout)["card"]["id"], full_id)

        p_miss = self._run("wiki_query.py", "get", "nonexistent-card-slug-bp1", "--read-only")
        self.assertNotEqual(p_miss.returncode, 0)
        dm = json.loads(p_miss.stdout)
        self.assertFalse(dm["ok"])
        self.assertEqual(dm["error"]["code"], "card_not_found")

    def test_bp2_body_preview_indexed_and_handbooks_searchable(self) -> None:
        p_build = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)
        cache_dir = Path(json.loads(p_build.stdout)["cache_dir"])
        catalog = json.loads((cache_dir / "cards" / "catalog.json").read_text(encoding="utf-8"))
        with_preview = [c for c in catalog["cards"] if isinstance(c.get("body_preview"), str) and c["body_preview"].strip()]
        self.assertGreater(len(with_preview), 250)

        for query in ("MC2 JitterDiagnose", "FlashAttention A5 性能优化总览"):
            with self.subTest(handbook_query=query):
                ps = self._run("wiki_query.py", "search", query, "--read-only")
                self.assertEqual(ps.returncode, 0, ps.stdout + ps.stderr)
                ds = json.loads(ps.stdout)
                self.assertTrue(ds["ok"])
                hbs = ds.get("matched_handbooks") or []
                self.assertGreater(len(hbs), 0, ds)
                self.assertTrue(Path(hbs[0]["source_path"]).is_file(), hbs[0])

    def test_bp4_stale_source_map_relocates_to_live_bundle_paths(self) -> None:
        p_build = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)
        cache_dir = Path(json.loads(p_build.stdout)["cache_dir"])

        meta_path = cache_dir / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["source_map"] = {k: f"/stale/docker/build/{k}.md" for k in meta["source_map"]}
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        topics_path = cache_dir / "topics" / "topics.json"
        topics_doc = json.loads(topics_path.read_text(encoding="utf-8"))
        for entries in topics_doc.get("families", {}).values():
            for e in entries:
                e["source_card_path"] = "/stale/docker/build/card.md"
        for hbs in topics_doc.get("handbooks", {}).values():
            for h in hbs:
                h["source_path"] = "/stale/docker/build/hb.md"
        topics_path.write_text(json.dumps(topics_doc, ensure_ascii=False, indent=2), encoding="utf-8")

        ps = self._run("wiki_query.py", "search", "l0c2ub mix12", "--read-only")
        self.assertEqual(ps.returncode, 0, ps.stdout + ps.stderr)
        top_card = json.loads(ps.stdout)["results"][0]
        self.assertTrue(Path(top_card["source_path"]).is_file(), top_card)
        self.assertTrue(Path(top_card["source_path"]).is_relative_to(BUNDLE_DIR / "cards"))

        pt = self._run("wiki_query.py", "topics", "--family", "reduce", "--read-only")
        self.assertEqual(pt.returncode, 0, pt.stdout + pt.stderr)
        td = json.loads(pt.stdout)
        self.assertTrue(Path(td["families"]["reduce"][0]["source_card_path"]).is_file())
        self.assertTrue(Path(td["handbooks"]["reduce"][0]["source_path"]).is_file())

    def test_bp5_user_wikis_merged_readonly_with_shipped_precedence(self) -> None:
        self._run("build_wiki_index.py", "--format", "json")
        user_dir = self.tmp / "user_wikis"
        custom_card = user_dir / "optimization" / "memory-and-cache" / "custom-bp5-ringbuf.md"
        custom_card.parent.mkdir(parents=True)
        custom_card.write_text(
            "---\n"
            "title: Custom BP5 Ringbuf Tile Note\n"
            "platforms: [950]\n"
            "exec_model: [simt]\n"
            "tags: [domain/memory-layout]\n"
            "summary: Personal note for custom_bp5_ringbuf_token verification.\n"
            "use_when: [testing user wikis lookup]\n"
            "---\n\n"
            "## 要点\n\n"
            "- custom_bp5_ringbuf_token stays in UB.\n",
            encoding="utf-8",
        )
        # Colliding ID with shipped card must NOT override shipped card
        collide_card = user_dir / "implementation" / "sync-and-pipeline" / "mix12-l0c2ub-double-buffer.md"
        collide_card.parent.mkdir(parents=True)
        collide_card.write_text(
            "---\n"
            "title: SHADOWED USER COPY\n"
            "platforms: [950]\n"
            "tags: [domain/sync]\n"
            "summary: Must not override shipped card.\n"
            "---\n\n## 要点\n\n- shadowed.\n",
            encoding="utf-8",
        )

        pd = self._run("wiki_query.py", "discover", "--user-wikis-dir", str(user_dir), "--read-only")
        self.assertEqual(pd.returncode, 0, pd.stdout + pd.stderr)
        dd = json.loads(pd.stdout)
        self.assertTrue(dd["user_wikis"]["available"])
        self.assertEqual(dd["user_wikis"]["card_count"], 2)

        ps = self._run(
            "wiki_query.py", "search", "custom_bp5_ringbuf_token", "--user-wikis-dir", str(user_dir), "--read-only"
        )
        self.assertEqual(ps.returncode, 0, ps.stdout + ps.stderr)
        ds = json.loads(ps.stdout)
        self.assertEqual(ds["results"][0]["id"], "optimization/memory-and-cache/custom-bp5-ringbuf")
        self.assertEqual(ds["results"][0]["origin"], "user")

        pg = self._run(
            "wiki_query.py", "get", "mix12-l0c2ub-double-buffer", "--user-wikis-dir", str(user_dir), "--read-only"
        )
        self.assertEqual(pg.returncode, 0, pg.stdout + pg.stderr)
        dg = json.loads(pg.stdout)
        self.assertEqual(dg["card"]["origin"], "shipped")
        self.assertNotEqual(dg["card"]["title"], "SHADOWED USER COPY")

    def test_bp6_cache_probe_falls_back_to_workspace_providers_cache_root(self) -> None:
        ws = self.tmp / "bp6_ws"
        ws_cache_root = self.tmp / "ws_shared_cache"
        (ws / ".asc_harness" / "config").mkdir(parents=True)
        (ws / ".asc_harness" / "config" / "providers.json").write_text(
            json.dumps({"cache_root": str(ws_cache_root)}), encoding="utf-8"
        )
        p_build = self._run("build_wiki_index.py", "--cache-dir", str(ws_cache_root / "wikis"), "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)

        # Simulate shell with ASC_DEVKIT_CACHE_DIR pointing to a different empty dir (no ASC_HARNESS_CACHE_DIR)
        env_bp6 = {k: v for k, v in self.env.items() if k != "ASC_HARNESS_CACHE_DIR"}
        env_bp6["ASC_DEVKIT_CACHE_DIR"] = str(self.tmp / "empty_devkit_cache")
        p_disc = self._run("wiki_query.py", "discover", "--workspace", str(ws), "--read-only", env=env_bp6)
        self.assertEqual(p_disc.returncode, 0, p_disc.stdout + p_disc.stderr)
        dd = json.loads(p_disc.stdout)
        self.assertTrue(dd["ok"])
        self.assertTrue(Path(dd["cache_dir"]).is_relative_to(ws_cache_root / "wikis"))

    def test_bp7_fallback_info_detects_workspace_mcp_config(self) -> None:
        self._run("build_wiki_index.py", "--format", "json")
        ws = self.tmp / "bp7_ws"
        ws.mkdir()
        (ws / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"cannbot-knowledge": {"url": "https://kb.example.invalid/mcp"}}}),
            encoding="utf-8",
        )
        p_disc = self._run("wiki_query.py", "discover", "--workspace", str(ws), "--read-only")
        self.assertEqual(p_disc.returncode, 0, p_disc.stdout + p_disc.stderr)
        fb = json.loads(p_disc.stdout)["fallback"]
        self.assertTrue(fb["configured"])
        self.assertEqual(fb["mode"], "remote")
        self.assertEqual(fb["url"], "https://kb.example.invalid/mcp")

    def test_high_frequency_recipe_cards_recalled_and_within_token_budget(self) -> None:
        import re

        self._run("build_wiki_index.py", "--format", "json")
        targets = (
            ("implementation/compute/regbase-quant-narrow-pack", "asc_float2int32_rn_sat asc_storealign_pack_quarter"),
            ("implementation/compute/regbase-quant-narrow-pack", "DIST_PACK4_B32"),
            ("implementation/data-movement/cube-int8-dn2nz-l0b-layout", "asc_copy_gm2l1_dn2nz asc_copy_l12l0b_transpose"),
            ("implementation/data-movement/cube-int8-dn2nz-l0b-layout", "Cube int8 NZ2ZN"),
            ("implementation/sync-and-pipeline/capi-mte2-scalar-sync", "asc_sync_notify PIPE_MTE2 PIPE_S"),
            ("optimization/compute-efficiency/moe-topk-softmax-vector-sort", "MoE gating topk softmax asc_bitsort asc_mrgsort4"),
            ("debugging/compile-errors/tiling-api-register-link", "libtiling_api TilingDef CheckAlignAndGenPlaceHolder"),
            ("debugging/compile-errors/tiling-api-register-link", "undefined symbol CheckAlignAndGenPlaceHolder"),
        )
        seen_cards = set()
        for card_id, query in targets:
            if card_id not in seen_cards:
                seen_cards.add(card_id)
                txt = (BUNDLE_DIR / "cards" / f"{card_id}.md").read_text(encoding="utf-8")
                cjk = len(re.findall(r"[\u4e00-\u9fff]", txt))
                est_tokens = int(round(cjk * 1.15 + (len(txt) - cjk) / 3.5))
                self.assertLessEqual(est_tokens, 1200, f"{card_id} estimated {est_tokens} tokens > 1200")
            with self.subTest(card_id=card_id, query=query):
                proc = self._run("wiki_query.py", "search", query, "--platform", "950", "--read-only")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                data = json.loads(proc.stdout)
                self.assertTrue(data["ok"])
                self.assertGreater(len(data["results"]), 0, data)
                self.assertEqual(data["results"][0]["id"], card_id, data["results"][:3])

    def test_simt_and_aic_only_topic_cards_recalled(self) -> None:
        """Verify the 5 dav-3510 SIMT and AIC_ONLY topic cards are indexed, recalled, and within token budget."""
        import re

        p_build = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)

        simt_cards = (
            "design/simt-programming/warp-shuffle-vote-reduce",
            "implementation/compute/simt-atomic-tiered-reduction",
            "design/simt-programming/ubuf-shared-budget-pointers",
            "implementation/sync-and-pipeline/simt-simd-hybrid-sync",
            "implementation/tiling-and-launch/aic-only-cube-boundaries",
        )
        for card_id in simt_cards:
            txt = (BUNDLE_DIR / "cards" / f"{card_id}.md").read_text(encoding="utf-8")
            cjk = len(re.findall(r"[\u4e00-\u9fff]", txt))
            est_tokens = int(round(cjk * 1.15 + (len(txt) - cjk) / 3.5))
            self.assertLessEqual(est_tokens, 1200, f"{card_id} estimated {est_tokens} tokens > 1200")

        expectations = (
            ("simt shuffle warp", "design/simt-programming/warp-shuffle-vote-reduce"),
            ("asc_atomic_add", "implementation/compute/simt-atomic-tiered-reduction"),
            ("atomicAdd 返回值", "implementation/compute/simt-atomic-tiered-reduction"),
            ("VF 参数 个数 限制 ubuf 指针", "design/simt-programming/ubuf-shared-budget-pointers"),
            ("SIMT vector load", "design/simt-programming/ubuf-shared-budget-pointers"),
            ("SIMT DCache 默认 大小 静态 UB 248", "design/simt-programming/ubuf-shared-budget-pointers"),
            ("asc_syncthreads sync_workitems SIMT 同步 例子", "implementation/sync-and-pipeline/simt-simd-hybrid-sync"),
            ("SIMT SIMD 混合 同步", "implementation/sync-and-pipeline/simt-simd-hybrid-sync"),
            ("AIC_ONLY cube kernel", "implementation/tiling-and-launch/aic-only-cube-boundaries"),
        )
        for query, expected_id in expectations:
            with self.subTest(query=query):
                p = self._run("wiki_query.py", "search", query, "--platform", "950", "--read-only")
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                hits = json.loads(p.stdout)["results"]
                self.assertGreater(len(hits), 0, f"zero hits for {query!r}")
                top_ids = [h["id"] for h in hits[:3]]
                self.assertIn(expected_id, top_ids, f"expected {expected_id} in top-3 for {query!r}, got {top_ids}")

        replay_queries = (
            "SIMT",
            "simt shuffle warp",
            "SIMT warp shuffle",
            "simt atomic",
            "SIMT atomic",
            "simt ub atomic",
            "atomicAdd 返回值",
            "asc_atomic_add",
            "simt vf",
            "SIMT compile __simt_vf__ VF_CALL",
            "SIMT compile __simt",
            "SIMT vector load",
            "ubuf simt",
            "VF 参数 个数 限制 ubuf 指针",
            "syncthreads 失效 共享 UB",
            "asc_syncthreads sync_workitems SIMT 同步 例子",
            "SIMT DCache 默认 大小 静态 UB 248",
            "SIMT thread count max block warp",
            "simt warp",
            "AIC_ONLY cube kernel",
            "AIC_ONLY cube",
            "SIMT SIMD 混合 同步",
        )
        hits_count = 0
        for q in replay_queries:
            p = self._run("wiki_query.py", "search", q, "--platform", "950", "--read-only")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            if json.loads(p.stdout)["results"]:
                hits_count += 1
        self.assertGreaterEqual(hits_count / len(replay_queries), 0.90)

    def test_output_budget_summary_lookup_alias_and_list_limit(self) -> None:
        """Verify --max-chars, --summary, lookup alias, list --limit, and JSON-safe CLI errors."""
        self._run("build_wiki_index.py", "--format", "json")

        # 1. Large search (--limit 20) is bounded to <= DEFAULT_MAX_CHARS and stays valid JSON
        p_big = self._run(
            "wiki_query.py", "search", "SIMT __ubuf__ 越界 UB 地址空间 32KB", "--platform", "950", "--limit", "20", "--read-only"
        )
        self.assertEqual(p_big.returncode, 0, p_big.stdout + p_big.stderr)
        self.assertLessEqual(len(p_big.stdout.rstrip("\n")), wiki_query.DEFAULT_MAX_CHARS)
        d_big = json.loads(p_big.stdout)
        self.assertTrue(d_big["ok"])
        self.assertGreater(d_big["hit_count"], 0)
        self.assertEqual(d_big["hit_count"], len(d_big["results"]))

        # 2. --max-chars 0 returns full uncompacted output; tiny JSON budget exits 2 cleanly
        p_unlim = self._run(
            "wiki_query.py", "search", "SIMT", "--platform", "950", "--limit", "20", "--max-chars", "0", "--read-only"
        )
        self.assertEqual(p_unlim.returncode, 0, p_unlim.stdout + p_unlim.stderr)
        self.assertGreater(len(p_unlim.stdout), wiki_query.DEFAULT_MAX_CHARS)
        self.assertFalse(json.loads(p_unlim.stdout).get("truncated", False))

        p_tiny = self._run("wiki_query.py", "search", "SIMT", "--max-chars", "64", "--read-only")
        self.assertEqual(p_tiny.returncode, 2)
        self.assertFalse(json.loads(p_tiny.stdout)["ok"])

        # 3. list supports --limit and stays under default budget
        p_list = self._run(
            "wiki_query.py", "list", "--category", "optimization", "--exec-model", "regbase", "--limit", "30", "--read-only"
        )
        self.assertEqual(p_list.returncode, 0, p_list.stdout + p_list.stderr)
        self.assertLessEqual(len(p_list.stdout.rstrip("\n")), wiki_query.DEFAULT_MAX_CHARS)
        d_list = json.loads(p_list.stdout)
        self.assertTrue(d_list["ok"])
        self.assertGreater(d_list["hit_count"], 0)
        self.assertEqual(d_list["limit"], 30)

        # 4. lookup alias works identically to get (by slug and full ID)
        p_lk = self._run("wiki_query.py", "lookup", "mix12-l0c2ub-double-buffer", "--read-only")
        self.assertEqual(p_lk.returncode, 0, p_lk.stdout + p_lk.stderr)
        d_lk = json.loads(p_lk.stdout)
        self.assertTrue(d_lk["ok"])
        self.assertEqual(d_lk["command"], "lookup")
        self.assertEqual(d_lk["card"]["id"], "implementation/sync-and-pipeline/mix12-l0c2ub-double-buffer")

        # 5. --summary trims verbose fields in JSON and prints 1-line entries in text mode
        p_sum_js = self._run("wiki_query.py", "search", "SIMT warp", "--platform", "950", "--summary", "--read-only")
        self.assertEqual(p_sum_js.returncode, 0, p_sum_js.stdout + p_sum_js.stderr)
        d_sum = json.loads(p_sum_js.stdout)
        self.assertTrue(all("use_when" not in r for r in d_sum["results"]))

        p_sum_txt = self._run(
            "wiki_query.py", "search", "SIMT warp", "--platform", "950", "--summary", "--format", "text", "--read-only"
        )
        self.assertEqual(p_sum_txt.returncode, 0, p_sum_txt.stdout + p_sum_txt.stderr)
        self.assertLessEqual(len(p_sum_txt.stdout), 4000)

        # 6. topics without --family stays bounded under default budget and valid JSON
        p_top = self._run("wiki_query.py", "topics", "--read-only")
        self.assertEqual(p_top.returncode, 0, p_top.stdout + p_top.stderr)
        self.assertLessEqual(len(p_top.stdout.rstrip("\n")), wiki_query.DEFAULT_MAX_CHARS)
        self.assertTrue(json.loads(p_top.stdout)["ok"])

        # 7. Unrecognized flag in default JSON mode emits clean JSON error (exit 2)
        p_bad = self._run("wiki_query.py", "list", "--unknown-flag")
        self.assertEqual(p_bad.returncode, 2)
        self.assertEqual(p_bad.stderr.strip(), "")
        d_bad = json.loads(p_bad.stdout)
        self.assertFalse(d_bad["ok"])
        self.assertEqual(d_bad["error"]["code"], "invalid_argument")

    def test_iss51_fault_triage_cards_recalled(self) -> None:
        """Verify VF 6144, bisheng ICE, and 507035/507015 triage/recovery cards are indexed, recalled, and compact."""
        import re

        p_build = self._run("build_wiki_index.py", "--format", "json")
        self.assertEqual(p_build.returncode, 0, p_build.stdout + p_build.stderr)

        cards = (
            "debugging/compile-errors/vf-stack-limit-triage",
            "debugging/compile-errors/bisheng-ice-segfault-triage",
            "debugging/diagnosis-methods/err-507035-isolated-probe-triage",
            "debugging/diagnosis-methods/err-507035-recovery-reset",
        )
        for card_id in cards:
            txt = (BUNDLE_DIR / "cards" / f"{card_id}.md").read_text(encoding="utf-8")
            cjk = len(re.findall(r"[\u4e00-\u9fff]", txt))
            est_tokens = int(round(cjk * 1.15 + (len(txt) - cjk) / 3.5))
            self.assertLessEqual(est_tokens, 2000, f"{card_id} estimated {est_tokens} tokens > 2000")

        top1_checks = (
            ("debugging/compile-errors/vf-stack-limit-triage", ["search", "exceeded vf stack size", "--match", "literal", "--platform", "950"]),
            ("debugging/compile-errors/vf-stack-limit-triage", ["search", "stack size exceeds 6144", "--match", "literal", "--platform", "950"]),
            ("debugging/compile-errors/vf-stack-limit-triage", ["search", "BISHENG_VF_STACK", "--match", "literal", "--platform", "950"]),
            ("debugging/compile-errors/bisheng-ice-segfault-triage", ["search", "Segmentation fault", "--match", "literal", "--platform", "950", "--tag", "symptom/compile-error"]),
            ("debugging/compile-errors/bisheng-ice-segfault-triage", ["search", "Cannot select", "--match", "literal", "--platform", "950"]),
            ("debugging/compile-errors/bisheng-ice-segfault-triage", ["search", "stack smashing", "--match", "literal", "--platform", "950"]),
            ("debugging/diagnosis-methods/err-507035-isolated-probe-triage", ["search", "507035", "--match", "literal", "--platform", "950"]),
            ("debugging/diagnosis-methods/err-507035-isolated-probe-triage", ["search", "507015", "--match", "literal", "--platform", "950"]),
            ("debugging/diagnosis-methods/err-507035-recovery-reset", ["search", "npu-smi set -t reset", "--match", "literal", "--platform", "950"]),
        )
        for expected_id, args in top1_checks:
            with self.subTest(expected_id=expected_id, args=args):
                proc = self._run("wiki_query.py", *args, "--read-only")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                data = json.loads(proc.stdout)
                self.assertTrue(data["ok"])
                self.assertGreater(len(data["results"]), 0, data)
                self.assertEqual(data["results"][0]["id"], expected_id, data["results"][:3])

        for query in ("507035", "507015"):
            with self.subTest(query=query, index=1):
                proc = self._run(
                    "wiki_query.py", "search", query, "--match", "literal", "--platform", "950", "--read-only"
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                hits = json.loads(proc.stdout)["results"]
                self.assertGreaterEqual(len(hits), 2, hits)
                self.assertEqual(hits[1]["id"], "debugging/diagnosis-methods/err-507035-recovery-reset", hits[:3])

        top3_checks = (
            ("debugging/compile-errors/vf-stack-limit-triage", ["search", "寄存器溢出 VF 栈", "--platform", "950"]),
            ("debugging/compile-errors/bisheng-ice-segfault-triage", ["search", "bisheng ICE", "--platform", "950", "--tag", "symptom/compile-error"]),
            ("debugging/diagnosis-methods/err-507035-isolated-probe-triage", ["search", "507015 npu-smi 争用 隔离重跑", "--platform", "950"]),
            ("debugging/diagnosis-methods/err-507035-recovery-reset", ["search", "507035 设备复位 恢复", "--platform", "950"]),
            ("debugging/diagnosis-methods/err-507035-recovery-reset", ["search", "507015 547s docker restart 切卡", "--platform", "950"]),
        )
        for expected_id, args in top3_checks:
            with self.subTest(expected_id=expected_id, args=args):
                proc = self._run("wiki_query.py", *args, "--read-only")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                hits = json.loads(proc.stdout)["results"]
                top_ids = [h["id"] for h in hits[:3]]
                self.assertIn(expected_id, top_ids, f"expected {expected_id} in top-3 for {args}, got {top_ids}")

    def test_detects_global_dsh_profile_mcp_patch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dsh_home = Path(tmp) / "dsh_home"
            patch_dir = dsh_home / "profiles" / "headless"
            patch_dir.mkdir(parents=True)
            (patch_dir / "cordis.patch.yml").write_text(
                "- id: mcp-manager\n"
                "  config:\n"
                "    servers:\n"
                "      cannbot-knowledge:\n"
                "        transport: streamable-http\n"
                "        url: https://knowledge.cannbot.hicann.cn/knowledge-base-mcp/mcp\n"
                "        enabled: true\n",
                encoding="utf-8",
            )
            env = dict(os.environ, DSH_HOME=str(dsh_home), ASC_HARNESS="", ASC_CANNBOT_MCP_URL="", CANNBOT_MCP_URL="")
            cache_dir = Path(tmp) / "wiki-cache"
            proc = subprocess.run(
                [sys.executable, str(BUNDLE_DIR / "wiki_query.py"), "discover", "--format", "json", "--cache-dir", str(cache_dir)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            fb = payload["fallback"]
            self.assertTrue(fb["configured"])
            self.assertEqual(fb["mode"], "remote")
            self.assertEqual(fb["url"], "https://knowledge.cannbot.hicann.cn/knowledge-base-mcp/mcp")


if __name__ == "__main__":
    unittest.main()
