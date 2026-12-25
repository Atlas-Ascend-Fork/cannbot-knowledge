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
        self.env = dict(
            os.environ,
            ASC_HARNESS_CACHE_DIR=str(self.cache),
            PYTHONDONTWRITEBYTECODE="1",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, script: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(BUNDLE_DIR / script), *args],
            cwd=str(BUNDLE_DIR),
            env=self.env,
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


if __name__ == "__main__":
    unittest.main()
