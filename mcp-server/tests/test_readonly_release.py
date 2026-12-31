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

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_root_managed_snapshot_rejects_owner_and_mode_drift(self):
        version = server.KnowledgeVersion(
            root=Path("/snapshot"), commit=None, content_fingerprint=None,
            governance_fingerprint=None, card_count=None, managed_snapshot=True,
        )
        with mock.patch.object(os, "geteuid", return_value=0), mock.patch.object(Path, "lstat") as lstat:
            for uid, mode, accepted in ((0, 0o400, True), (1000, 0o400, False), (0, 0o600, False)):
                with self.subTest(uid=uid, mode=oct(mode)):
                    lstat.return_value.st_uid = uid
                    lstat.return_value.st_mode = mode
                    self.assertEqual(server._is_writable(version.path, managed_snapshot=True), not accepted)
                    self.assertEqual(server._release_drift(version, metadata={}) is None, accepted)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_root_deploy_main_replaces_only_idle_foreign_cache(self):
        import fcntl

        import deploy

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp).resolve()
            cache = source / "artifacts/mcp-cache"
            cache.mkdir(parents=True, mode=0o700)
            for name in deploy.TREES:
                (source / name).mkdir()
            stale = cache / "old-index"
            stale.touch()
            local = cache.parent / "indexes"
            local.mkdir()
            real_stat = Path.stat

            def stat(path, **kwargs):
                info = real_stat(path, **kwargs)
                if path == cache:
                    uid = 1000 if stale.exists() else 0
                    return mock.Mock(st_uid=uid, st_mode=info.st_mode, st_dev=info.st_dev, st_ino=info.st_ino)
                return info

            with (
                mock.patch.dict(os.environ, {server.ENV_KEY: str(source)}, clear=True),
                mock.patch.object(os, "geteuid", return_value=0),
                mock.patch.object(Path, "stat", autospec=True, side_effect=stat),
                mock.patch.object(server, "_SDK_AUTH_SETTINGS", object()),
                mock.patch.object(deploy, "prepare") as prepare,
                mock.patch.object(server, "main", return_value=0) as serve,
            ):
                with (cache / "lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    with self.assertRaisesRegex(ValueError, "already in use"):
                        deploy.main()
                link = cache / "linked"
                link.symlink_to(local)
                with self.assertRaisesRegex(ValueError, "linked"):
                    deploy.main()
                link.unlink()
                mount = f"1 2 0:1 / {cache}/mounted rw - tmpfs tmpfs rw\n".encode()
                with mock.patch("builtins.open", mock.mock_open(read_data=mount)):
                    with self.assertRaisesRegex(ValueError, "mounted"):
                        deploy.main()
                self.assertTrue(stale.exists())

                def build(root, candidate):
                    self.assertEqual(root, source)
                    self.assertNotEqual(candidate, cache)
                    self.assertTrue(stale.exists())
                    return server.KnowledgeVersion(candidate / "snapshot", None, "v1", None, 1)

                prepare.side_effect = build
                os.environ[server.AUTH_DB_ENV] = str(source / "auth" / "auth.db")
                self.assertEqual(deploy.main(), 0)
                self.assertFalse(stale.exists())
                self.assertEqual(cache.stat().st_mode & 0o777, 0o700)
                self.assertEqual(set(cache.parent.iterdir()), {cache, local})
                cache.chmod(0o750)
                with self.assertRaisesRegex(ValueError, "private to the service user"):
                    deploy.main()
                with mock.patch.object(os, "geteuid", return_value=1000):
                    cache.chmod(0o700)
                    with self.assertRaisesRegex(ValueError, "private to the service user"):
                        deploy.main()
                prepare.assert_called_once()
                serve.assert_called_once_with(
                    ["--transport", "http"],
                    prepared=server.KnowledgeVersion(cache / "snapshot", None, "v1", None, 1), deployed_tools={},
                )

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_auth_overlap_rejected_before_importing_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp).resolve()
            cache = source / "artifacts/mcp-cache"
            cache.mkdir(parents=True, mode=0o700)
            alias = source / "alias"
            alias.symlink_to(cache)
            db = cache / "state.db"
            db.write_bytes(b"existing login state")
            for directory, home in ((cache, source), (alias / "nested", source), (source, cache)):
                with self.subTest(directory=directory, home=home):
                    env = {**os.environ, server.ENV_KEY: str(source), "HOME": str(home),
                           server.AUTH_DB_ENV: str(directory / "auth.db"),
                           "CANNBOT_MCP_PUBLIC_URL": "http://127.0.0.1:8090"}
                    result = subprocess.run(
                        [sys.executable, "-B", str(REPO_ROOT / "mcp-server/deploy.py")],
                        env=env, capture_output=True, text=True, timeout=15,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("move authentication data", result.stderr)
                    self.assertEqual(list(cache.iterdir()), [db])
                    self.assertEqual(db.read_bytes(), b"existing login state")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_failed_migration_keeps_original_cache_and_lock(self):
        from contextlib import ExitStack

        import deploy

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp).resolve()
            for name in deploy.TREES:
                (source / name).mkdir()
            cache = source / "artifacts/mcp-cache"
            cache.mkdir(parents=True, mode=0o700)
            original = cache.stat()
            old_index = cache / "old-index"
            old_index.write_bytes(b"original")
            lock = cache / "lock"
            for existing in (False, True):
                if existing:
                    lock.touch()
                    lock_id = lock.stat()
                with self.subTest(existing_lock=existing), ExitStack() as locks:
                    with mock.patch.object(deploy, "build_index", side_effect=OSError("build failed")):
                        with self.assertRaisesRegex(OSError, "build failed"):
                            deploy.migrate_cache(source, cache, locks)
                    self.assertTrue(os.path.samestat(original, cache.stat()))
                    self.assertEqual(old_index.read_bytes(), b"original")
                    self.assertEqual(list(cache.parent.iterdir()), [cache])
                    self.assertEqual(lock.exists(), existing)
                    if existing:
                        self.assertTrue(os.path.samestat(lock_id, lock.stat()))
                    deploy.lock_cache(cache, locks)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_publish_cleans_sealed_snapshot(self):
        from contextlib import ExitStack

        import deploy

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as locks:
            cache, candidate = Path(tmp) / "cache", Path(tmp) / "new"
            snapshot = cache / "snapshot"
            snapshot.mkdir(parents=True)
            (snapshot / "index").touch(mode=0o400)
            snapshot.chmod(0o500)
            candidate.mkdir()
            old = deploy.CacheIdentity(cache.stat(), deploy.lock_cache(cache, locks))
            new = deploy.CacheIdentity(candidate.stat(), deploy.lock_cache(candidate, locks))
            deploy.publish_cache(cache, candidate, old, new)
            self.assertTrue(new.matches(cache))
            self.assertFalse((Path(tmp) / "previous").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_foreign_cache_requires_delete_access_without_chmod(self):
        from contextlib import ExitStack

        import deploy

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as locks:
            source = Path(tmp)
            cache = source / "cache"
            snapshot = cache / "snapshot"
            snapshot.mkdir(parents=True)
            index = snapshot / "index"
            index.write_bytes(b"original")
            original = snapshot.stat()
            # Simulate a different owner even when the test runner is root.
            def writable(path, mode, *, dir_fd, effective_ids):
                return not os.path.samestat(original, os.fstat(dir_fd))

            with (
                mock.patch.object(os, "geteuid", return_value=cache.stat().st_uid + 1),
                mock.patch.object(os, "fchmod", side_effect=PermissionError("not the owner")) as chmod,
                mock.patch.object(deploy, "prepare") as prepare,
            ):
                with mock.patch.object(os, "access", side_effect=writable):
                    with self.assertRaisesRegex(ValueError, "cannot remove"):
                        deploy.migrate_cache(source, cache, locks)
                prepare.assert_not_called()
                self.assertEqual(index.read_bytes(), b"original")
                self.assertEqual(list(source.iterdir()), [cache])

                # Deletion can be permitted even when chmod is forbidden.
                prepare.return_value = server.KnowledgeVersion(cache / "snapshot", None, "v1", None, 1)
                deploy.migrate_cache(source, cache, locks)
                chmod.assert_not_called()
                self.assertFalse(snapshot.exists())
                self.assertEqual(list(source.iterdir()), [cache])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_publish_failure_restores_cache_without_overwriting_another_instance(self):
        from contextlib import ExitStack

        import deploy

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as locks:
            cache, candidate = Path(tmp) / "cache", Path(tmp) / "new"
            cache.mkdir()
            candidate.mkdir()
            original = cache.stat()
            locked = deploy.lock_cache(cache, locks)
            old = deploy.CacheIdentity(original, locked)
            new = deploy.CacheIdentity(candidate.stat(), deploy.lock_cache(candidate, locks))
            rename = Path.rename

            def fail_publish(path, dest):
                if path == candidate:
                    if occupied:
                        cache.mkdir()
                    raise OSError("publish failed")
                return rename(path, dest)

            for occupied in (False, True):
                with self.subTest(occupied=occupied), mock.patch.object(Path, "rename", fail_publish):
                    with self.assertRaisesRegex(ValueError if occupied else OSError,
                                                "manual recovery" if occupied else "publish failed"):
                        deploy.publish_cache(cache, candidate, old, new)
                    preserved = candidate.parent / "previous" if occupied else cache
                    self.assertTrue(os.path.samestat(original, preserved.stat()))
                    self.assertTrue(os.path.samestat(locked, (preserved / "lock").stat()))
                    if occupied:
                        self.assertFalse(os.path.samestat(original, cache.stat()))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deployment")
    def test_changed_lock_after_publication_preserves_previous_cache(self):
        from contextlib import ExitStack

        import deploy

        for name in ("cache", "previous"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp, ExitStack() as locks:
                cache, candidate = Path(tmp) / "cache", Path(tmp) / "new"
                cache.mkdir()
                candidate.mkdir()
                old = deploy.CacheIdentity(cache.stat(), deploy.lock_cache(cache, locks))
                new = deploy.CacheIdentity(candidate.stat(), deploy.lock_cache(candidate, locks))
                rename = Path.rename

                def replace_lock(path, dest):
                    result = rename(path, dest)
                    if path == candidate:
                        lock = Path(tmp) / name / "lock"
                        lock.unlink()
                        lock.touch()
                    return result

                with mock.patch.object(Path, "rename", replace_lock), self.assertRaisesRegex(
                        ValueError, "previous.*manual recovery"):
                    deploy.publish_cache(cache, candidate, old, new)
                self.assertTrue(os.path.samestat(old.directory, (Path(tmp) / "previous").stat()))

    @unittest.skipUnless(sys.platform.startswith("linux") and _fts5_available(),
                         "deployment needs Linux and SQLite FTS5")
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
                self.assertFalse(server._writable_release_paths(first.root, managed_snapshot=True))
                self.assertIsNone(server._release_drift(first))
                if os.geteuid() == 0:
                    # The managed exception must not apply to manually pinned releases.
                    self.assertTrue(server._is_writable(first.path))
                first.root.chmod(0o700)
                self.assertIsNotNone(server._release_drift(first))
                first.root.chmod(0o500)
                marker = first.root / "verified.sha256"
                marker.chmod(0o600)
                self.assertIsNone(deploy.cached(first.root, deploy.tree_digest(source), head))
                marker.chmod(0o400)
                with mock.patch.object(deploy, "build_index", side_effect=AssertionError("rebuilt")):
                    self.assertEqual(deploy.prepare(source, cache).file_identity, first.file_identity)
                first.root.chmod(0o700)
                marker.unlink()
                first.root.chmod(0o500)
                rebuilt = deploy.prepare(source, cache)
                self.assertTrue(marker.is_file())
                self.assertNotEqual(rebuilt.file_identity, first.file_identity)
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
