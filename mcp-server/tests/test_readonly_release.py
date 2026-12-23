# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See the License in the specific language governing permissions and limitations under the License.
# ----------------------------------------------------------------------------------------------------------

"""Read-only release binding and readiness (CANNBOT_MCP_READONLY).

``CANNBOT_MCP_READONLY=on`` binds the served knowledge root to one
released version before anything is served: the release must already
carry its single index built in place, an expected commit must match
both the index provenance and the HEAD of the real directory, an
expected fingerprint must match the index content fingerprint, and the
knowledge tree plus the index must be file-level read-only. The index
is served in the mode it was built for: plain, or FTS5-accelerated when
the verified file digest is supplied; a missing or wrong digest and
either mode mismatch refuse the release. Any failure refuses startup.
``GET /ready`` reports the bound release (503 once the served directory
drifts from it); the default mutable mode and ``/health`` keep their
previous behaviour.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "mcp-server"))
sys.path.insert(0, str(TESTS_DIR))

import server  # noqa: E402
from retrieval.index import _fts5_available, build_index, verify_index  # noqa: E402
from retrieval.root import sha256_file  # noqa: E402
from test_server import CARD_FIXTURE, build_fixture_index, make_fixture_root  # noqa: E402

SKILL_SCRIPTS = REPO_ROOT / ".agents/skills/knowledge-query/scripts"
CARD = Path("knowledge/ops/ascendc/apis/data_copy_pad.md")


def git(root: Path, *arguments: str) -> str:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    completed = subprocess.run(
        [
            "git", "-C", str(root), "-c", "user.name=release", "-c",
            "user.email=release@example.com", "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null", *arguments,
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )
    completed.check_returncode()
    return completed.stdout.strip()


def release_fixture(target: Path) -> tuple[Path, str]:
    """A committed fixture root whose index was built in place from that commit."""
    root = make_fixture_root(target)
    (root / CARD).write_text(CARD_FIXTURE, encoding="utf-8")
    shutil.copytree(
        SKILL_SCRIPTS,
        root / ".agents/skills/knowledge-query/scripts",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (root / ".gitignore").write_text("artifacts/\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "release")
    head = git(root, "rev-parse", "HEAD")
    build_fixture_index(root)
    return root, head


class ReadonlyReleaseTests(unittest.TestCase):
    def test_only_a_verified_readonly_checkout_can_be_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, head = release_fixture(Path(tmp) / "release")
            digest = verify_index(root)["content_fingerprint"]

            def bind(commit=head, fingerprint=digest):
                return server.verify_readonly_release(
                    root, expected_commit=commit, expected_fingerprint=fingerprint
                )

            with self.assertRaisesRegex(ValueError, "writable"):
                bind()
            with mock.patch.object(server, "_is_writable", return_value=False):
                for commit, fingerprint in [(None, digest), (head, ""), ("0"*40, digest), (head, "0"*64)]:
                    with self.subTest(commit=commit), self.assertRaises(ValueError):
                        bind(commit, fingerprint)
                version = bind()
                self.assertEqual(version.content_fingerprint, digest)
                self.assertIsNone(server._release_drift(version))
                server.index_path(root).unlink()
                self.assertIsNotNone(server._release_drift(version))
                self.assertFalse(server.index_path(root).exists())

    def test_bound_reads_check_the_card_and_invalidate_cached_discovery(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server, "_is_writable", return_value=False):
            root, head = release_fixture(Path(tmp) / "release")
            version = server.verify_readonly_release(
                root, expected_commit=head, expected_fingerprint=verify_index(root)["content_fingerprint"]
            )
            with mock.patch.object(server, "_VERSION", version):
                engine = server.InProcessEngine(root)
                reader = server.CardReader(root, "http")
                self.addCleanup(engine.close)
                self.addCleanup(reader.close)
                self.assertTrue(engine.prewarm())
                first = engine._discover_cached()
                first.clear()
                self.assertIn("index", engine._discover_cached())
                path = "ops/ascendc/apis/data_copy_pad"
                self.assertEqual(reader.read(path, 0, 1)["path"], path)
                (root / CARD).write_text(CARD_FIXTURE + "\nchanged", encoding="utf-8")
                with self.assertRaises(server.StructuredToolError):
                    reader.read(path, 0, 1)
                self.assertIsNotNone(server._release_drift(version))
                with self.assertRaises(server.StructuredToolError):
                    engine._discover_cached()

    @unittest.skipUnless(_fts5_available(), "SQLite lacks FTS5 trigram validation")
    def test_accelerated_release_requires_the_verified_file(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server, "_is_writable", return_value=False):
            root, head = release_fixture(Path(tmp) / "release")
            index = server.index_path(root)
            plain = verify_index(root, full=True)

            def bind(digest=None):
                return server.verify_readonly_release(
                    root, expected_commit=head, expected_fingerprint=plain["content_fingerprint"],
                    expected_fts5_sha256=digest,
                )

            self.assertNotIn("fts5", plain)
            self.assertIsNone(bind().fts5)
            # A plain index cannot pose as the accelerated one, even with its real digest.
            with self.assertRaises(ValueError):
                bind(sha256_file(index))
            build_index(root, fts5=True)
            # One release, one file: the accelerated build replaced the plain index.
            self.assertEqual([index.name], [entry.name for entry in index.parent.iterdir()])
            checked = verify_index(root, full=True, fts5=True)
            expected = checked["verified_sha256"]
            self.assertEqual(1, checked["fts5"])
            self.assertEqual(plain["content_fingerprint"], checked["content_fingerprint"])

            # A missing digest never falls back to the plain mode; a wrong one is refused.
            with self.assertRaises(ValueError):
                bind()
            with self.assertRaises(ValueError):
                bind("0" * 64)
            version = bind(expected)
            self.assertEqual(version.fts5, 1)
            self.assertEqual(version.path, index)
            with mock.patch.object(server, "_VERSION", version):
                engine = server.InProcessEngine(root)
                reader = server.CardReader(root, "http")
                self.addCleanup(engine.close)
                self.addCleanup(reader.close)
                self.assertTrue(engine.prewarm())
                request = server.SearchRequest(query="DataCopyPad", match="literal", platform=["a2"])
                self.assertTrue(engine._search(request)["count"])
                self.assertTrue(reader.read("ops/ascendc/apis/data_copy_pad", 0, 1)["content"])
                replacement = index.with_suffix(".new")
                shutil.copy2(index, replacement)
                os.replace(replacement, index)
                self.assertIsNotNone(server._release_drift(version))
                with self.assertRaises(server.StructuredToolError):
                    engine._search(request)
                with self.assertRaises(server.StructuredToolError):
                    reader.read("ops/ascendc/apis/data_copy_pad", 0, 1)
            # Same schema, cards and version metadata, different file contents.
            with index.open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaises(ValueError):
                bind(expected)
            with self.assertRaises(ValueError):
                bind()

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0 and _fts5_available(),
                         "deployment needs an unprivileged Linux user and SQLite FTS5")
    def test_deployment_reuses_isolated_snapshot_and_rebuilds_on_change(self):
        import deploy

        with tempfile.TemporaryDirectory() as tmp:
            source, head = release_fixture(Path(tmp) / "source")
            local = server.index_path(source)
            original = sha256_file(local)
            cache = source / "artifacts/mcp-cache"
            cache.mkdir(mode=0o700)
            first = deploy.prepare(source, cache)
            try:
                self.assertEqual((first.commit, first.fts5), (head, 1))
                self.assertFalse(server._writable_release_paths(first.root))
                with mock.patch.object(deploy, "build_index", side_effect=AssertionError("rebuilt")):
                    self.assertEqual(deploy.prepare(source, cache).file_identity, first.file_identity)
                first.path.chmod(0o600)
                first.path.write_bytes(b"damaged")
                first.path.chmod(0o400)
                repaired = deploy.prepare(source, cache)
                self.assertEqual(repaired.content_fingerprint, first.content_fingerprint)
                self.assertIsNone(server._release_drift(repaired))
                card = source / CARD
                card.write_text(card.read_text() + "\nNew deployment content\n")
                with mock.patch.object(deploy, "verify_index", side_effect=ValueError("bad build")):
                    with self.assertRaisesRegex(ValueError, "bad build"):
                        deploy.prepare(source, cache)
                self.assertIsNone(server._release_drift(repaired))
                changed = deploy.prepare(source, cache)
                self.assertNotEqual(changed.content_fingerprint, first.content_fingerprint)
                self.assertEqual((changed.root / CARD).read_text(), card.read_text())
                self.assertEqual(sha256_file(local), original)
            finally:
                deploy.discard(first.root)
