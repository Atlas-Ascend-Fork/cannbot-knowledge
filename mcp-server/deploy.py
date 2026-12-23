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
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

import yaml

import server
from retrieval.index import build_index, index_identity, index_path, verify_index
from retrieval.root import repository_state, sha256_file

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
    path = index_path(root)
    if not root.exists() and not root.is_symlink():
        return None
    marker = root / "verified.sha256"
    if root.is_symlink() or marker.is_symlink() or not marker.is_file():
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
        return server.bind_verified_index(root, metadata, identity)
    except (OSError, ValueError, sqlite3.Error, KeyError, yaml.YAMLError):
        return None


def discard(root: Path) -> None:
    # Only directories need write permission for unlink. Never follow a link.
    for parent, _, _ in os.walk(root):
        os.chmod(parent, 0o700)
    shutil.rmtree(root)


def prepare(source: Path, cache: Path) -> server.KnowledgeVersion:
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
            discard(root)
        stage.rename(root)
        return server.bind_verified_index(root, metadata, identity)
    finally:
        if stage.exists():
            discard(stage)


def main() -> int:
    if os.geteuid() == 0:
        raise ValueError("run platform-start.sh as a non-root user for read-only deployment")
    if server._engine_mode() != server.ENGINE_MODE_IN_PROCESS:
        raise ValueError("automatic FTS5 deployment requires the in-process engine")
    if server._SDK_AUTH_SETTINGS is None:
        raise ValueError("CANNBOT_MCP_PUBLIC_URL is required for HTTP transport")
    if any(os.getenv(name) for name in (
        server.READONLY_ENV, server.EXPECTED_COMMIT_ENV, server.EXPECTED_FINGERPRINT_ENV, server.EXPECTED_FTS5_ENV,
    )):
        raise ValueError("explicit release settings require CANNBOT_MCP_READONLY=on")
    source = Path(os.environ.get(server.ENV_KEY) or server.REPO_ROOT).resolve()
    # A mounted artifacts volume can be on a different filesystem. Restrict
    # discovery to this checkout even if the host provided only a source archive.
    os.environ["GIT_CEILING_DIRECTORIES"] = str(source.parent)
    os.environ["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "1"
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    cache = source / "artifacts/mcp-cache"
    if cache.parent.is_symlink() or cache.is_symlink():
        raise ValueError("deployment cache must not be a symlink")
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    if cache.stat().st_uid != os.geteuid() or cache.stat().st_mode & 0o077:
        raise ValueError("deployment cache must be private to the service user")
    # A second instance must not replace the snapshot under a running reader.
    with (cache / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("deployment cache is already in use") from None
        version = prepare(source, cache)
        return server.main(["--transport", "http"], prepared=version)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, sqlite3.Error, yaml.YAMLError) as exc:
        sys.exit(f"[deploy] startup failed: {exc}")
