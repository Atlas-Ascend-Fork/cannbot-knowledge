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

"""Build derived local cache for Ascend C curated wikis (catalog.json + navigation + topics).

Self-contained inside ``cannbot-knowledge/knowledge/ops/ascendc/wiki_bundle/``.
Reads ``cards/``, ``wiki.json``, and ``topics/families.json`` directly from this
bundle and writes derived indexes ONLY to the local cache directory
(``$ASC_HARNESS_CACHE_DIR/wikis/<fingerprint>/`` or ``~/.cache/asc_harness/wikis/``).
Never modifies any file inside the Git repository.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None

sys.dont_write_bytecode = True

BUNDLE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BUNDLE_DIR.parents[3]
CARDS_SRC_DIR = BUNDLE_DIR / "cards"
TOPICS_SPEC_PATH = BUNDLE_DIR / "topics" / "families.json"
WIKI_SCRIPTS = BUNDLE_DIR / "scripts"
WIKI_CONFIG = BUNDLE_DIR / "wiki.json"

MANAGED_CACHE_RE = re.compile(r"^[0-9a-f]{16}$")

if str(WIKI_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(WIKI_SCRIPTS))

import wiki_model  # noqa: E402


def _workspace_cache_root(
    env: dict[str, str], *, search_cwd: bool, workspace: str | Path | None = None
) -> Path | None:
    candidates: list[Path] = []
    if workspace is not None and str(workspace).strip():
        candidates.append(Path(workspace).expanduser())
    ws_env = (env.get("ASC_WORKSPACE") or "").strip()
    if ws_env:
        candidates.append(Path(ws_env).expanduser())
    elif search_cwd:
        try:
            cwd = Path.cwd().resolve()
            candidates.extend((cwd, *cwd.parents))
        except OSError:
            pass
    for base in candidates:
        cfg = base / ".asc_harness" / "config" / "providers.json"
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        cache_root = data.get("cache_root") if isinstance(data, dict) else None
        if isinstance(cache_root, str) and cache_root.strip():
            return Path(cache_root).expanduser()
    return None


def default_cache_base(env=None, *, workspace: str | Path | None = None) -> Path:
    search_cwd = env is None
    env = os.environ if env is None else env
    if env.get("ASC_WIKIS_CACHE_DIR"):
        return Path(env["ASC_WIKIS_CACHE_DIR"]).expanduser()
    if env.get("ASC_HARNESS_CACHE_DIR"):
        return Path(env["ASC_HARNESS_CACHE_DIR"]).expanduser() / "wikis"
    if env.get("ASC_DEVKIT_CACHE_DIR"):
        return Path(env["ASC_DEVKIT_CACHE_DIR"]).expanduser() / "wikis"
    ws_cache = _workspace_cache_root(env, search_cwd=search_cwd, workspace=workspace)
    if ws_cache is not None:
        return ws_cache / "wikis"
    if env.get("XDG_CACHE_HOME"):
        return Path(env["XDG_CACHE_HOME"]).expanduser() / "asc_harness" / "wikis"
    if sys.platform == "win32" and env.get("LOCALAPPDATA"):
        return Path(env["LOCALAPPDATA"]) / "asc_harness" / "cache" / "wikis"
    home = env.get("HOME") or env.get("USERPROFILE") or Path.home()
    return Path(home) / ".cache" / "asc_harness" / "wikis"


def _workspace_install_root(
    env: dict[str, str], *, search_cwd: bool, workspace: str | Path | None = None
) -> Path | None:
    candidates: list[Path] = []
    if workspace is not None and str(workspace).strip():
        candidates.append(Path(workspace).expanduser())
    ws_env = (env.get("ASC_WORKSPACE") or "").strip()
    if ws_env:
        candidates.append(Path(ws_env).expanduser())
    elif search_cwd:
        try:
            cwd = Path.cwd().resolve()
            candidates.extend((cwd, *cwd.parents))
        except OSError:
            pass
    for base in candidates:
        cfg = base / ".asc_harness" / "config" / "workspace.json"
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        inst = data.get("install_root") if isinstance(data, dict) else None
        if isinstance(inst, str) and inst.strip():
            return Path(inst).expanduser()
    return None


def candidate_cache_bases(
    explicit: Path | None = None, env=None, *, workspace: str | Path | None = None
) -> list[Path]:
    """Ordered unique cache bases to probe when reading a pre-built wikis fingerprint cache."""
    if explicit is not None:
        return [explicit.expanduser().resolve()]
    search_cwd = env is None
    env_map = os.environ if env is None else env
    pinned_wiki_env = bool(env_map.get("ASC_WIKIS_CACHE_DIR") or env_map.get("ASC_HARNESS_CACHE_DIR"))
    raw_candidates: list[Path] = [default_cache_base(env_map, workspace=workspace)]
    if not pinned_wiki_env:
        ws_cache = _workspace_cache_root(env_map, search_cwd=search_cwd, workspace=workspace)
        if ws_cache is not None:
            raw_candidates.append(ws_cache / "wikis")
        ws_install = _workspace_install_root(env_map, search_cwd=search_cwd, workspace=workspace)
        if ws_install is not None:
            raw_candidates.append(ws_install / "cache" / "wikis")
        harness_root = (env_map.get("ASC_HARNESS") or "").strip()
        if harness_root:
            raw_candidates.append(Path(harness_root).expanduser() / "cache" / "wikis")
    seen: set[Path] = set()
    ordered: list[Path] = []
    for cand in raw_candidates:
        try:
            resolved = cand.expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if resolved not in seen:
            seen.add(resolved)
            ordered.append(resolved)
    return ordered


def discover_card_files(bundle_dir: Path = BUNDLE_DIR) -> list[tuple[Path, str]]:
    cards_dir = bundle_dir / "cards"
    if not cards_dir.is_dir():
        raise FileNotFoundError(f"missing cards directory: {cards_dir}")
    return list(wiki_model.card_files(cards_dir))


def compute_source_fingerprint(bundle_dir: Path = BUNDLE_DIR) -> str:
    digest = hashlib.sha256()
    inputs: list[tuple[str, Path]] = [
        ("wiki.json", bundle_dir / "wiki.json"),
        ("topics/families.json", bundle_dir / "topics" / "families.json"),
    ]
    builder_file = bundle_dir / "build_wiki_index.py"
    if builder_file.is_file():
        inputs.append(("build_wiki_index.py", builder_file))
    scripts_dir = bundle_dir / "scripts"
    if scripts_dir.is_dir():
        for path in sorted(scripts_dir.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(scripts_dir).as_posix()
            inputs.append((f"scripts/{rel}", path))
    for path, rel in discover_card_files(bundle_dir):
        inputs.append((f"cards/{rel}", path))
    topics_src = bundle_dir / "topics"
    if topics_src.is_dir():
        for path in sorted(topics_src.rglob("*.md")):
            rel = path.relative_to(topics_src).as_posix()
            inputs.append((f"topics/{rel}", path))
    for label, path in inputs:
        digest.update(label.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:16]


@contextmanager
def _cache_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def git_head(repo_root: Path = REPO_ROOT) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    return res.stdout.strip() if res.returncode == 0 else "working-tree"


def build_topics_view(
    topics_dir: Path,
    families_spec: dict,
    cards_by_id: dict[str, dict],
    source_map: dict[str, str],
    tmp_cards: Path,
    source_commit: str,
    fingerprint: str,
) -> tuple[int, int]:
    topics_dir.mkdir(parents=True, exist_ok=True)
    families_raw = families_spec.get("families") or {}
    handbooks_raw = families_spec.get("handbooks") or {}
    families_out: dict[str, list[dict]] = {}
    handbooks_out: dict[str, list[dict]] = {}
    total_entries = 0
    total_handbooks = 0

    all_family_names = sorted(set(families_raw) | set(handbooks_raw))
    root_lines = [
        "<!-- generated in local cache by build_wiki_index.py -->",
        "# Ascend C 算子族与诊断统一专题索引（原子卡 + 深度分册）",
        "",
        "| 算子族/专题 | 包含视角 | 原子卡数 | 深度分册数 | 入口 |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    for family in all_family_names:
        entries_raw = families_raw.get(family) or []
        resolved_entries = []
        for item in entries_raw:
            card_id = item["card_id"]
            aspect = item.get("aspect", "general")
            if card_id not in cards_by_id:
                raise ValueError(f"topics/families.json references unknown card_id: {card_id!r}")
            card = cards_by_id[card_id]
            resolved_entries.append({
                "slug": Path(card["path"]).stem,
                "aspect": aspect,
                "title": card["title"],
                "platforms": card["platforms"],
                "use_when": card["use_when"],
                "card_id": card_id,
                "card_path": f"cards/{card['path']}",
                "card_abs_path": str((tmp_cards / card["path"]).resolve()),
                "source_card_path": source_map[card_id],
            })
        resolved_entries.sort(key=lambda e: (e["aspect"], e["slug"]))
        total_entries += len(resolved_entries)

        hb_resolved = []
        for hb in handbooks_raw.get(family) or []:
            hb_rel = str(hb["path"])
            hb_abs = (BUNDLE_DIR / "topics" / hb_rel).resolve()
            if not hb_abs.is_file():
                raise ValueError(f"topics/families.json references missing handbook: {hb_rel!r}")
            hb_resolved.append({
                "aspect": hb.get("aspect", "optimization"),
                "title": hb.get("title", Path(hb_rel).stem),
                "platforms": hb.get("platforms") or ["agnostic"],
                "path": f"topics/{hb_rel}",
                "source_path": str(hb_abs),
            })
        total_handbooks += len(hb_resolved)

        aspects = " / ".join(
            sorted({e["aspect"] for e in resolved_entries} | {h["aspect"] for h in hb_resolved})
        ) or "general"
        fam_dir = topics_dir / "families" / family
        fam_dir.mkdir(parents=True, exist_ok=True)
        root_lines.append(
            f"| `{family}` | {aspects} | {len(resolved_entries)} | {len(hb_resolved)} | "
            f"[families/{family}/index.md](families/{family}/index.md) |"
        )
        fam_lines = [
            "<!-- generated in local cache by build_wiki_index.py -->",
            f"# 算子族专题：`{family}`",
            "",
        ]
        if resolved_entries:
            fam_lines.extend([
                "## 原子知识卡",
                "",
                "| 视角 | 标题 | 适用平台 | 卡片路径 |",
                "| --- | --- | --- | --- |",
            ])
            for e in resolved_entries:
                rel_card = os.path.relpath(e["card_abs_path"], str(fam_dir))
                fam_lines.append(
                    f"| `{e['aspect']}` | [{e['title']}]({rel_card}) | {', '.join(e['platforms'])} | `{e['card_path']}` |"
                )
            fam_lines.append("")
        if hb_resolved:
            fam_lines.extend([
                "## 深度设计/优化/诊断分册",
                "",
                "| 视角 | 标题 | 适用平台 | 分册路径 |",
                "| --- | --- | --- | --- |",
            ])
            for h in hb_resolved:
                fam_lines.append(
                    f"| `{h['aspect']}` | {h['title']} | {', '.join(h['platforms'])} | `{h['path']}` |"
                )
        (fam_dir / "index.md").write_text("\n".join(fam_lines) + "\n", encoding="utf-8")
        if resolved_entries:
            families_out[family] = [
                {k: v for k, v in e.items() if k != "card_abs_path"}
                for e in resolved_entries
            ]
        if hb_resolved:
            handbooks_out[family] = hb_resolved

    (topics_dir / "index.md").write_text("\n".join(root_lines) + "\n", encoding="utf-8")
    payload = {
        "schema_version": 1,
        "source_commit": source_commit,
        "fingerprint": fingerprint,
        "families": families_out,
        "handbooks": handbooks_out,
    }
    (topics_dir / "topics.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return total_entries, total_handbooks


def build_cache(
    cache_base: Path | None = None,
    *,
    force: bool = False,
    fingerprint: str | None = None,
) -> dict:
    base = (cache_base or default_cache_base()).expanduser().resolve()
    fp = fingerprint or compute_source_fingerprint(BUNDLE_DIR)
    target_dir = base / fp
    cards_root = target_dir / "cards"
    topics_root = target_dir / "topics"
    meta_path = target_dir / "meta.json"

    if not force and meta_path.is_file() and (cards_root / "catalog.json").is_file():
        return json.loads(meta_path.read_text(encoding="utf-8"))

    base.mkdir(parents=True, exist_ok=True)
    with _cache_lock(base / f".{fp}.lock"):
        if not force and meta_path.is_file() and (cards_root / "catalog.json").is_file():
            return json.loads(meta_path.read_text(encoding="utf-8"))

        card_entries = discover_card_files(BUNDLE_DIR)
        if not card_entries:
            raise RuntimeError(f"no wiki cards found under {CARDS_SRC_DIR}")

        families_spec = json.loads(TOPICS_SPEC_PATH.read_text(encoding="utf-8"))
        commit = git_head(REPO_ROOT)

        tmp_dir = Path(tempfile.mkdtemp(prefix=f".tmp-{fp}-", dir=str(base)))
        tmp_cards = tmp_dir / "cards"
        tmp_topics = tmp_dir / "topics"
        tmp_cards.mkdir(parents=True, exist_ok=True)
        shutil.copy2(WIKI_CONFIG, tmp_cards / "wiki.json")

        source_map: dict[str, str] = {}
        try:
            for src_path, rel in card_entries:
                dst_path = tmp_cards / rel
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)
                source_map[rel[:-3]] = str(src_path.resolve())

            subprocess.run(
                [sys.executable, str(WIKI_SCRIPTS / "build_index.py"), "--root", str(tmp_cards), "--source", "shipped", "--write"],
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [sys.executable, str(WIKI_SCRIPTS / "validate.py"), "--root", str(tmp_cards), "--source", "shipped"],
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [sys.executable, str(WIKI_SCRIPTS / "build_index.py"), "--root", str(tmp_cards), "--source", "shipped", "--check"],
                check=True,
                capture_output=True,
                text=True,
            )

            catalog = json.loads((tmp_cards / "catalog.json").read_text(encoding="utf-8"))
            cards_by_id = {c["id"]: c for c in catalog.get("cards", [])}
            topic_count, handbook_count = build_topics_view(
                tmp_topics, families_spec, cards_by_id, source_map, tmp_cards, commit, fp
            )

            meta_payload = {
                "schema_version": 1,
                "contract_version": "wikis.v1",
                "fingerprint": fp,
                "source_commit": commit,
                "source_root": str(CARDS_SRC_DIR),
                "cache_dir": str(target_dir),
                "cards_dir": str(cards_root),
                "topics_dir": str(topics_root),
                "compiled_cards": len(cards_by_id),
                "topics_entries": topic_count,
                "handbook_entries": handbook_count,
                "source_map": source_map,
            }
            (tmp_dir / "meta.json").write_text(
                json.dumps(meta_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

            backup_dir: Path | None = None
            if target_dir.exists():
                backup_dir = base / f".bak-{fp}-{secrets.token_hex(6)}"
                os.replace(target_dir, backup_dir)
            try:
                os.replace(tmp_dir, target_dir)
            except BaseException:
                if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
                    os.replace(backup_dir, target_dir)
                raise
            else:
                if backup_dir is not None and backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)
            return meta_payload
        finally:
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, help="Override wikis cache base directory")
    parser.add_argument("--force", action="store_true", help="Force rebuild even when fingerprint cache exists")
    parser.add_argument("--format", choices=["json", "text"], default="json")
    args = parser.parse_args()

    meta = build_cache(args.cache_dir, force=args.force)
    if args.format == "json":
        print(json.dumps({"ok": True, **{k: v for k, v in meta.items() if k != "source_map"}}, ensure_ascii=False, indent=2))
    else:
        print(f"wikis cache ready: {meta['compiled_cards']} cards, {meta['topics_entries']} topics -> {meta['cache_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
