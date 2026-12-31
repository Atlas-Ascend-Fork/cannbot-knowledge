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
"""Prepare one private snapshot at HTTP deployment startup. No background updates."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

import component_deploy
import state_store

if TYPE_CHECKING:
    import server

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = str(REPO_ROOT / ".agents/skills/knowledge-query/scripts")
if SKILL_SCRIPTS not in sys.path:
    sys.path.insert(0, SKILL_SCRIPTS)
from retrieval.index import build_index, index_identity, index_path, verify_index  # noqa: E402
from retrieval.root import ENV_KEY, repository_state, sha256_file  # noqa: E402

TREES = ("knowledge", "governance")


def tree_digest(root: Path) -> str:
    """Hash the actual inputs, including navigation cards, regardless of Git or mtimes."""
    digest = hashlib.sha256()
    for name in TREES:
        tree = root / name
        if tree.is_symlink() or not tree.is_dir():
            raise ValueError(f"invalid deployment tree: {tree}")
        for path in sorted(tree.rglob("*")):
            if "__pycache__" in path.relative_to(tree).parts:
                continue
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError(f"unsupported deployment entry: {path}")
            if path.is_file():
                digest.update(os.fsencode(path.relative_to(root)) + b"\0")
                digest.update(bytes.fromhex(sha256_file(path)))
    return digest.hexdigest()


def cached(root: Path, inputs: str, commit: str | None) -> server.KnowledgeVersion | None:
    import server

    path = index_path(root)
    if not root.exists() and not root.is_symlink():
        return None
    marker = root / "verified.sha256"
    if root.is_symlink() or not root.is_dir() or marker.is_symlink():
        raise ValueError(f"unexpected deployment cache at {root}")
    if not marker.exists():
        # Legacy snapshots have no verification marker. Never serve them.
        return None
    if not marker.is_file():
        raise ValueError(f"unexpected deployment cache at {root}")
    try:
        if tree_digest(root) != inputs:
            return None
        identity = index_identity(path)
        if not path.is_file() or path.is_symlink() or sha256_file(path) != marker.read_text().strip():
            return None
        metadata = verify_index(root, fts5=True)
        if metadata["repository_state"]["commit"] != commit:
            return None
        return server.bind_verified_index(root, metadata, identity, managed_snapshot=True)
    except (OSError, ValueError, sqlite3.Error, KeyError, yaml.YAMLError):
        return None


def check_removal(root: Path) -> None:
    """Never clean through a link or across a mount, including Linux bind mounts."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"unexpected deployment cache at {root}")
    with open("/proc/self/mountinfo", "rb") as mounts:
        for line in mounts:
            raw = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), line.split()[4])
            if Path(os.fsdecode(raw)).is_relative_to(root):
                raise ValueError(f"refusing to remove a mounted cache at {root}")

    def fail_walk(error: OSError) -> None:
        raise error

    for directory, dirs, files, fd in os.fwalk(root, onerror=fail_walk):
        # An account switch may allow unlink but not chmod. Do not publish
        # over a foreign cache when we already know we cannot clean it up.
        if os.fstat(fd).st_uid != os.geteuid() and not os.access(
            ".", os.W_OK | os.X_OK, dir_fd=fd, effective_ids=True
        ):
            raise ValueError(f"cannot remove foreign cache directory {directory}, move the cache before startup")
        for name in dirs + files:
            if stat.S_ISLNK(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                raise ValueError(f"refusing to remove a linked cache at {root}")
            if name in {"ready-targets.json", "prepare.lock"}:
                raise ValueError("move component storage out of the deployment cache before startup")
            # The previous account may have used a different environment.
            if name in {"state.db", "apikeys.db", "auth.key", "auth.db"}:
                raise ValueError(f"move authentication data out of the deployment cache: {Path(directory) / name}")


def discard(root: Path) -> None:
    # A sealed snapshot needs writable directories for unlink. Work on
    # directory descriptors so a symlink cannot redirect chmod.
    for _, _, _, fd in os.fwalk(root):
        if os.fstat(fd).st_uid == os.geteuid():
            os.fchmod(fd, 0o700)
    shutil.rmtree(root)


def prepare(source: Path, cache: Path) -> server.KnowledgeVersion:
    import server

    root = cache / "snapshot"
    inputs = tree_digest(source)
    commit = repository_state(source)["commit"]

    def confirm_source() -> None:
        if tree_digest(source) != inputs or repository_state(source)["commit"] != commit:
            raise ValueError("deployment changed during startup, retry with a stable source")

    version = cached(root, inputs, commit)
    if version is not None:
        confirm_source()
        print("[deploy] reusing verified FTS5 snapshot", file=sys.stderr)
        return version

    print("[deploy] building and verifying FTS5 snapshot", file=sys.stderr)
    stage = Path(tempfile.mkdtemp(prefix="build-", dir=cache))
    try:
        for name in TREES:
            shutil.copytree(source / name, stage / name, symlinks=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
        if tree_digest(stage) != inputs:
            raise ValueError("deployment input changed while copying")
        build_index(stage, fts5=True)
        metadata = verify_index(stage, full=True, fts5=True)
        if not metadata["card_count"] or metadata["repository_state"]["commit"] != commit:
            raise ValueError("empty snapshot or inconsistent deployment commit")
        confirm_source()
        (stage / "verified.sha256").write_text(metadata["verified_sha256"] + "\n")
        for entry in stage.rglob("*"):
            entry.chmod(0o500 if entry.is_dir() else 0o400)
        stage.chmod(0o500)
        identity = index_identity(index_path(stage))
        if root.exists():
            check_removal(root)
            discard(root)
        stage.rename(root)
        return server.bind_verified_index(root, metadata, identity, managed_snapshot=True)
    finally:
        if stage.exists():
            discard(stage)


def lock_cache(cache: Path, locks: ExitStack, *, temporary: bool = False) -> os.stat_result:
    # Keep the same lock as older servers. Reject links and special files
    # before using a lock supplied by another account.
    path = cache / "lock"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("invalid deployment cache lock")
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if not path.exists():
        flags |= os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o600)
    locks.callback(os.close, fd)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("invalid deployment cache lock")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError("deployment cache is already in use") from None
    if not os.path.samestat(info, path.lstat()):
        raise ValueError("deployment cache lock changed during startup")
    if temporary and flags & os.O_CREAT:
        # Do not leave a root-owned lock behind on rollback.
        def undo_lock() -> None:
            if path.exists() and os.path.samestat(info, path.lstat()):
                path.unlink()

        locks.callback(undo_lock)
    return info


def check_state_paths(cache: Path) -> None:
    # server initializes SQLite and the signing key during import.
    root = cache.resolve()
    for directory in (state_store.auth_state_dir(), state_store.default_state_dir()):
        if directory.resolve().is_relative_to(root):
            raise ValueError("move authentication data out of the deployment cache before startup")


@dataclass(frozen=True)
class CacheIdentity:
    directory: os.stat_result
    lock: os.stat_result

    def matches(self, path: Path) -> bool:
        return (os.path.samestat(self.directory, path.lstat())
                and os.path.samestat(self.lock, (path / "lock").lstat()))


def publish_cache(cache: Path, candidate: Path, old: CacheIdentity, new: CacheIdentity) -> None:
    """Switch two locked directories, preserving the old one if publication fails."""
    retired = candidate.parent / "previous"
    if cache.parent.is_symlink() or not old.matches(cache) or not new.matches(candidate):
        raise ValueError("deployment cache changed during startup")
    cache.rename(retired)
    try:
        if not old.matches(retired) or os.path.lexists(cache):
            raise ValueError("deployment cache changed during publication")
        candidate.rename(cache)
    except (OSError, ValueError) as exc:
        try:
            if os.path.lexists(cache) or not old.matches(retired):
                raise ValueError("cannot safely restore cache")
            retired.rename(cache)
        except (OSError, ValueError) as rollback:
            raise ValueError(f"check {retired} for manual recovery: {rollback}") from exc
        raise
    try:
        check_removal(retired)
        if not old.matches(retired) or not new.matches(cache):
            raise ValueError("deployment cache changed after publication")
        discard(retired)
    except (OSError, ValueError) as exc:
        raise ValueError(f"check {retired} for manual recovery: {exc}") from exc


def migrate_cache(source: Path, cache: Path, locks: ExitStack) -> server.KnowledgeVersion:
    """Build under a separate lock. Leave the old account's cache in place until binding succeeds."""
    original = cache.lstat()
    check_removal(cache)
    with ExitStack() as old_locks:
        locked = lock_cache(cache, old_locks, temporary=True)
        work = Path(tempfile.mkdtemp(prefix=".mcp-switch-", dir=cache.parent))
        candidate = work / "new"
        candidate.mkdir(mode=0o700)
        created = candidate.lstat()
        try:
            new_lock = lock_cache(candidate, locks)
            version = prepare(source, candidate)
            published = replace(version, root=cache / "snapshot")
            publish_cache(cache, candidate, CacheIdentity(original, locked), CacheIdentity(created, new_lock))
            return published
        finally:
            if candidate.exists() and os.path.samestat(created, candidate.lstat()):
                discard(candidate)
            if not any(work.iterdir()):
                work.rmdir()


def prepare_locked(source: Path, cache: Path, locks: ExitStack) -> server.KnowledgeVersion:
    if cache.parent.is_symlink() or cache.is_symlink():
        raise ValueError("deployment cache must not be a symlink")
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    uid = os.geteuid()
    info = cache.stat()
    if uid == 0 and info.st_uid != uid:
        return migrate_cache(source, cache, locks)
    if info.st_uid != uid or info.st_mode & 0o077:
        raise ValueError("deployment cache must be private to the service user")
    lock_cache(cache, locks)
    return prepare(source, cache)


def main() -> int:
    source = Path(os.environ.get(ENV_KEY) or REPO_ROOT).resolve()
    cache = source / "artifacts/mcp-cache"
    enabled = component_deploy.enabled()
    check_state_paths(cache)
    import server

    if server._engine_mode() != server.ENGINE_MODE_IN_PROCESS:
        raise ValueError("automatic FTS5 deployment requires the in-process engine")
    if server._SDK_AUTH_SETTINGS is None:
        raise ValueError("CANNBOT_MCP_PUBLIC_URL is required for HTTP transport")
    if any(os.getenv(name) for name in (
        server.READONLY_ENV, server.EXPECTED_COMMIT_ENV, server.EXPECTED_FINGERPRINT_ENV, server.EXPECTED_FTS5_ENV,
    )):
        raise ValueError("explicit release settings require CANNBOT_MCP_READONLY=on")
    # A mounted artifacts volume can be on a different filesystem. Restrict
    # discovery to this checkout even if the host provided only a source archive.
    os.environ["GIT_CEILING_DIRECTORIES"] = str(source.parent)
    os.environ["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "1"
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    # A component directory must not be removed during an account switch.
    tools = server.load_tools(source) if enabled else {}
    with ExitStack() as locks:
        version = prepare_locked(source, cache, locks)
        return server.main(["--transport", "http"], prepared=version, deployed_tools=tools)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, sqlite3.Error, yaml.YAMLError) as exc:
        sys.exit(f"[deploy] startup failed: {exc}")
