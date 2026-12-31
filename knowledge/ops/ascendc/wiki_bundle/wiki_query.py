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

"""Read-only query engine for Ascend C curated wikis and operator-family topics.

Co-located with ``cards/`` and ``build_wiki_index.py`` inside
``cannbot-knowledge/knowledge/ops/ascendc/wiki_bundle/``. Reads the derived
``catalog.json`` and ``topics.json`` from the local cache directory (auto-building
on first read when the cache directory is writable) and never writes inside Git.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

sys.dont_write_bytecode = True

WIKIS_DIR = Path(__file__).resolve().parent
if str(WIKIS_DIR) not in sys.path:
    sys.path.insert(0, str(WIKIS_DIR))

import build_wiki_index as builder  # noqa: E402

DEFAULT_MAX_CHARS = 8000
MIN_JSON_MAX_CHARS = 128
DEFAULT_LIST_LIMIT = 20
_WIKI_TRUNC_HINT = "use --summary, narrower --category/--tag/--limit, or --max-chars 0 for full output"
_KNOWN_COMMANDS = frozenset({"discover", "get", "lookup", "list", "search", "topics"})

ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_.+-]*")
CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
FALLBACK_INFO = {
    "kind": "remote_mcp",
    "name": "cannbot-knowledge",
    "url_env": "CANNBOT_MCP_URL",
    "url": os.environ.get("CANNBOT_MCP_URL") or os.environ.get("ASC_CANNBOT_MCP_URL") or None,
    "hint": "本地精品缓存未命中时，请调用已接入的 cannbot-knowledge MCP（discover/search/read_card）兜底检索全量知识库；服务端地址由环境变量 CANNBOT_MCP_URL 或客户端 MCP 配置注入。",
}


class WikiQueryError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        exit_code: int = 1,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.exit_code = exit_code


def _rebuild_command(cache_base: Path | None) -> str:
    cmd = f"python3 {WIKIS_DIR / 'build_wiki_index.py'}"
    if cache_base is not None:
        cmd += f" --cache-dir {cache_base}"
    return cmd


def read_json(path: Path, label: str, *, cache_base: Path | None = None) -> Any:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise WikiQueryError(
            "corrupt_cache",
            f"failed to read {label} ({path}): {exc}",
            details={"path": str(path), "rebuild_command": _rebuild_command(cache_base)},
        ) from None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WikiQueryError(
            "corrupt_cache",
            f"invalid JSON in {label} ({path}): {exc}",
            details={"path": str(path), "rebuild_command": _rebuild_command(cache_base)},
        ) from None


def load_wiki_config(bundle_dir: Path = WIKIS_DIR) -> dict[str, Any]:
    cfg_path = bundle_dir / "wiki.json"
    data = read_json(cfg_path, "wiki.json")
    if not isinstance(data, dict):
        raise WikiQueryError("invalid_config", f"wiki.json must be a JSON object: {cfg_path}")
    return data


def resolve_platform(raw: str | None, wiki_cfg: dict[str, Any] | None = None) -> str | None:
    if raw is None:
        return None
    cfg = wiki_cfg if wiki_cfg is not None else load_wiki_config()
    platforms = [str(p).strip().lower() for p in (cfg.get("platforms") or []) if str(p).strip()]
    canonical_set = set(platforms)
    aliases = {
        str(k).strip().lower(): str(v).strip().lower()
        for k, v in (cfg.get("platform_aliases") or {}).items()
    }
    prefixes = [
        (str(pair[0]).strip().lower(), str(pair[1]).strip().lower())
        for pair in (cfg.get("platform_prefixes") or [])
        if isinstance(pair, (list, tuple)) and len(pair) == 2
    ]
    ambiguous = {
        str(k).strip().lower(): list(v)
        for k, v in (cfg.get("ambiguous_platforms") or {}).items()
        if isinstance(v, list)
    }

    token = raw.strip().lower()
    if not token:
        raise WikiQueryError(
            "invalid_platform",
            "--platform 不能为空",
            details={"input": raw, "supported": platforms},
            exit_code=2,
        )
    if token in ambiguous:
        candidates = ambiguous[token]
        raise WikiQueryError(
            "ambiguous_platform",
            f"平台 {raw!r} 存在歧义，请指定具体平台族：{', '.join(candidates)}",
            details={"input": raw, "candidates": candidates, "supported": platforms},
            exit_code=2,
        )
    if token in canonical_set:
        return token
    if token in aliases:
        return aliases[token]
    for prefix, target in prefixes:
        if prefix and token.startswith(prefix):
            return target
    raise WikiQueryError(
        "unknown_platform",
        f"未知平台：{raw!r}；支持的平台族：{', '.join(platforms)}",
        details={"input": raw, "supported": platforms},
        exit_code=2,
    )


def validate_meta(meta: Any, target: Path, *, cache_base: Path | None = None) -> dict[str, Any]:
    rebuild = _rebuild_command(cache_base)
    if not isinstance(meta, dict):
        raise WikiQueryError(
            "corrupt_cache",
            f"meta.json must be a JSON object: {target / 'meta.json'}",
            details={"cache_dir": str(target), "rebuild_command": rebuild},
        )
    for field in ("fingerprint", "source_commit"):
        val = meta.get(field)
        if not isinstance(val, str) or not val.strip():
            raise WikiQueryError(
                "corrupt_cache",
                f"meta.json missing non-empty string field {field!r}: {target / 'meta.json'}",
                details={"cache_dir": str(target), "field": field, "rebuild_command": rebuild},
            )
    source_map = meta.get("source_map")
    if source_map is not None and (
        not isinstance(source_map, dict)
        or not all(isinstance(k, str) and isinstance(v, str) for k, v in source_map.items())
    ):
        raise WikiQueryError(
            "corrupt_cache",
            f"meta.json field 'source_map' must be a string mapping: {target / 'meta.json'}",
            details={"cache_dir": str(target), "field": "source_map", "rebuild_command": rebuild},
        )
    return meta


def tokenize(text: str, *, split_compounds: bool = False) -> set[str]:
    lowered = text.lower()
    tokens: set[str] = set()
    for word in ASCII_WORD.findall(lowered):
        tokens.add(word)
        if split_compounds and ("_" in word or "-" in word):
            for part in re.split(r"[_-]+", word):
                if len(part) >= 2:
                    tokens.add(part)
    for run in CJK_RUN.findall(lowered):
        if len(run) <= 2:
            tokens.add(run)
        else:
            tokens.add(run)
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return tokens


def _workspace_install_root(workspace: str | None) -> Path | None:
    if not workspace:
        return None
    ws_cfg = Path(workspace) / ".asc_harness" / "config" / "workspace.json"
    if not ws_cfg.is_file():
        return None
    try:
        doc = json.loads(ws_cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    inst = doc.get("install_root") if isinstance(doc, dict) else None
    if isinstance(inst, str) and inst.strip():
        return Path(inst).expanduser()
    return None


def _resolve_fallback_info(workspace: str | None = None) -> dict[str, Any]:
    url = (os.environ.get("CANNBOT_MCP_URL") or os.environ.get("ASC_CANNBOT_MCP_URL") or "").strip() or None
    configured = bool(url)
    mode = "remote" if url else None

    if not configured and workspace:
        ws_path = Path(workspace)
        ws_mcp = ws_path / ".mcp.json"
        if ws_mcp.is_file():
            try:
                doc = json.loads(ws_mcp.read_text(encoding="utf-8"))
                servers = doc.get("mcpServers") if isinstance(doc, dict) else None
                entry = servers.get("cannbot-knowledge") if isinstance(servers, dict) else None
                if isinstance(entry, dict):
                    configured = True
                    url = entry.get("url") if isinstance(entry.get("url"), str) else url
                    mode = "remote" if url else "local"
            except (OSError, ValueError):
                pass
        if not configured and (ws_path / "opencode.json").is_file():
            try:
                doc = json.loads((ws_path / "opencode.json").read_text(encoding="utf-8"))
                entry = (doc.get("mcp") or {}).get("cannbot-knowledge") if isinstance(doc, dict) else None
                if isinstance(entry, dict) and entry.get("enabled", True):
                    configured = True
                    url = entry.get("url") if isinstance(entry.get("url"), str) else url
                    mode = str(entry.get("type") or ("remote" if url else "local"))
            except (OSError, ValueError):
                pass
        if not configured and (ws_path / ".codex" / "config.toml").is_file():
            try:
                toml_text = (ws_path / ".codex" / "config.toml").read_text(encoding="utf-8")
                if '[mcp_servers."cannbot-knowledge"]' in toml_text or "[mcp_servers.cannbot-knowledge]" in toml_text:
                    configured = True
                    m_url = re.search(r'^\s*url\s*=\s*"([^"]+)"', toml_text, re.MULTILINE)
                    if m_url:
                        url = m_url.group(1).strip()
                    mode = "remote" if url else "local"
            except OSError:
                pass
        if not configured and (ws_path / ".asc_harness" / "config" / "dsh-mcp.patch.yml").is_file():
            try:
                patch_text = (ws_path / ".asc_harness" / "config" / "dsh-mcp.patch.yml").read_text(encoding="utf-8")
                if "cannbot-knowledge" in patch_text:
                    configured = True
                    mode = "remote" if "http" in patch_text else "local"
            except OSError:
                pass

    if not configured:
        dsh_home = Path((os.environ.get("DSH_HOME") or "").strip() or (Path.home() / ".dsh")).expanduser()
        dsh_profiles = dsh_home / "profiles"
        if dsh_profiles.is_dir():
            for patch_file in sorted(dsh_profiles.glob("*/cordis.patch.yml")):
                if configured:
                    break
                try:
                    patch_text = patch_file.read_text(encoding="utf-8")
                except OSError:
                    continue
                if "cannbot-knowledge" not in patch_text:
                    continue
                block_match = re.search(
                    r"(?ms)^\s*cannbot-knowledge\s*:\s*\n(?P<body>(?:^[ \t]+.*\n?)*)", patch_text
                )
                body = block_match.group("body") if block_match else patch_text
                if re.search(r"^\s*enabled\s*:\s*false\b", body, re.MULTILINE | re.IGNORECASE):
                    continue
                configured = True
                m_url = re.search(r"^\s*url\s*:\s*['\"]?([^'\"\s#]+)['\"]?", body, re.MULTILINE)
                if m_url:
                    url = m_url.group(1).strip()
                mode = "remote" if (url and url.startswith("http")) else "local"

    mcp_roots: list[Path] = []
    harness_root = (os.environ.get("ASC_HARNESS") or "").strip()
    if harness_root:
        mcp_roots.append(Path(harness_root).expanduser())
    ws_install = _workspace_install_root(workspace)
    if ws_install is not None:
        mcp_roots.append(ws_install)
    for root in mcp_roots:
        if configured:
            break
        cfg_mcp = root / "config" / "mcp.json"
        if cfg_mcp.is_file():
            try:
                doc = json.loads(cfg_mcp.read_text(encoding="utf-8"))
                if isinstance(doc, dict) and doc.get("enabled"):
                    configured = True
                    mode = str(doc.get("mode") or "remote")
                    if isinstance(doc.get("url"), str) and doc["url"].strip():
                        url = doc["url"].strip()
            except (OSError, ValueError):
                pass

    return {
        **FALLBACK_INFO,
        "configured": configured,
        "mode": mode,
        "url": url,
    }


def _discover_user_wikis_dir(explicit: Path | None = None, *, workspace: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit.expanduser())
    else:
        env_user = (os.environ.get("ASC_HARNESS_USER_WIKI") or "").strip()
        if env_user:
            candidates.append(Path(env_user).expanduser())
        ws_install = _workspace_install_root(workspace)
        if ws_install is not None:
            candidates.append(ws_install / "user" / "wikis")
        harness_root = (os.environ.get("ASC_HARNESS") or "").strip()
        if harness_root:
            candidates.append(Path(harness_root).expanduser() / "user" / "wikis")
        candidates.append(Path.home() / ".asc_harness" / "wikis")
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except (OSError, RuntimeError):
            continue
        if not resolved.is_dir():
            continue
        if (resolved / "catalog.json").is_file():
            return resolved
        try:
            for md in resolved.rglob("*.md"):
                if md.is_file() and md.name.upper() not in ("INDEX.MD", "README.MD", "SKILL.MD"):
                    return resolved
        except OSError:
            continue
    return None


def load_user_cards(user_dir: Path | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load optional read-only user wiki cards without failing shipped queries."""
    if user_dir is None or not user_dir.is_dir():
        return [], []
    resolved_dir = user_dir.resolve()
    cards: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    catalog_path = resolved_dir / "catalog.json"
    if catalog_path.is_file():
        try:
            doc = json.loads(catalog_path.read_text(encoding="utf-8"))
            raw_cards = doc.get("cards") if isinstance(doc, dict) else None
            if not isinstance(raw_cards, list):
                raise ValueError("user catalog.json missing cards list")
            for card in raw_cards:
                if not isinstance(card, dict):
                    continue
                cid = card.get("id")
                raw_rel = card.get("path")
                if not isinstance(cid, str) or not cid.strip() or not isinstance(raw_rel, str) or not raw_rel.strip():
                    continue
                rel_p = Path(raw_rel)
                if rel_p.is_absolute():
                    continue
                target = (resolved_dir / rel_p).resolve()
                if not target.is_relative_to(resolved_dir) or not target.is_file():
                    continue
                item = dict(card)
                item["origin"] = "user"
                item["source_path"] = str(target)
                item["compiled_path"] = str(target)
                cards.append(item)
            return cards, warnings
        except (OSError, ValueError) as exc:
            warnings.append({"code": "user_wikis_invalid_catalog", "message": str(exc), "path": str(catalog_path)})
            return [], warnings

    scripts_dir = WIKIS_DIR / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import wiki_model  # noqa: E402

    for md in sorted(resolved_dir.rglob("*.md")):
        if not md.is_file() or md.name.upper() in ("INDEX.MD", "README.MD", "SKILL.MD"):
            continue
        rel = md.relative_to(resolved_dir).as_posix()
        try:
            parsed = wiki_model.parse_card(md, resolved_dir, rel)
        except Exception as exc:  # noqa: BLE001
            warnings.append({"code": "user_wiki_parse_skipped", "path": str(md), "message": str(exc)})
            continue
        parts = rel.split("/")
        parsed["category"] = parts[0] if len(parts) >= 2 else "user"
        parsed["subcategory"] = parts[1] if len(parts) >= 3 else None
        parsed["origin"] = "user"
        parsed["source_path"] = str(md.resolve())
        parsed["compiled_path"] = str(md.resolve())
        cards.append(parsed)
    return cards, warnings


def ensure_cache(
    cache_base: Path | None = None,
    *,
    read_only: bool = False,
    workspace: str | None = None,
) -> tuple[Path, dict]:
    fp = builder.compute_source_fingerprint()
    candidates = builder.candidate_cache_bases(cache_base, workspace=workspace)
    primary_base = candidates[0] if candidates else builder.default_cache_base(workspace=workspace).expanduser().resolve()
    for base in candidates:
        target = base / fp
        meta_path = target / "meta.json"
        catalog_path = target / "cards" / "catalog.json"
        if meta_path.is_file() and catalog_path.is_file():
            meta = validate_meta(read_json(meta_path, "meta.json", cache_base=cache_base), target, cache_base=cache_base)
            return target, meta
    target = primary_base / fp
    if read_only:
        repair = _rebuild_command(cache_base)
        raise WikiQueryError(
            "cache_missing",
            f"wikis cache missing ({target}); run `{repair}` outside read-only sandbox",
            details={"cache_dir": str(target), "rebuild_command": repair},
            exit_code=1,
        )
    try:
        meta = builder.build_cache(primary_base, force=False, fingerprint=fp)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        raise WikiQueryError(
            "cache_build_failed",
            f"failed to build wikis cache: {exc}",
            details={"cache_dir": str(target), "rebuild_command": _rebuild_command(cache_base)},
        ) from None
    cache_dir_val = meta.get("cache_dir") if isinstance(meta, dict) else None
    resolved_target = Path(cache_dir_val) if isinstance(cache_dir_val, str) and cache_dir_val else target
    validated = validate_meta(meta, resolved_target, cache_base=cache_base)
    return resolved_target, validated


def load_catalog(cache_dir: Path, meta: dict, *, cache_base: Path | None = None) -> tuple[dict, dict]:
    rebuild = _rebuild_command(cache_base)
    catalog_path = cache_dir / "cards" / "catalog.json"
    catalog = read_json(catalog_path, "catalog.json", cache_base=cache_base)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("cards"), list):
        raise WikiQueryError(
            "corrupt_cache",
            f"catalog.json must be an object containing a 'cards' list: {catalog_path}",
            details={"path": str(catalog_path), "rebuild_command": rebuild},
        )
    topics_path = cache_dir / "topics" / "topics.json"
    if topics_path.is_file():
        topics = read_json(topics_path, "topics.json", cache_base=cache_base)
        if not isinstance(topics, dict):
            raise WikiQueryError(
                "corrupt_cache",
                f"topics.json must be a JSON object: {topics_path}",
                details={"path": str(topics_path), "rebuild_command": rebuild},
            )
    else:
        topics = {"families": {}, "handbooks": {}}

    families = topics.get("families")
    if families is None:
        topics["families"] = {}
    elif not isinstance(families, dict):
        raise WikiQueryError(
            "corrupt_cache",
            f"topics.json 'families' must be a JSON object: {topics_path}",
            details={"path": str(topics_path), "rebuild_command": rebuild},
        )
    handbooks = topics.get("handbooks")
    if handbooks is None:
        topics["handbooks"] = {}
    elif not isinstance(handbooks, dict):
        raise WikiQueryError(
            "corrupt_cache",
            f"topics.json 'handbooks' must be a JSON object: {topics_path}",
            details={"path": str(topics_path), "rebuild_command": rebuild},
        )

    source_map = meta.get("source_map")
    if source_map is None:
        source_map = {}
    elif not isinstance(source_map, dict):
        raise WikiQueryError(
            "corrupt_cache",
            "meta.json 'source_map' must be a JSON object",
            details={"cache_dir": str(cache_dir), "rebuild_command": rebuild},
        )

    cards_root = (cache_dir / "cards").resolve()
    live_cards_root = (WIKIS_DIR / "cards").resolve()
    for idx, card in enumerate(catalog["cards"]):
        if not isinstance(card, dict):
            raise WikiQueryError(
                "corrupt_cache",
                f"catalog.json cards[{idx}] must be a JSON object",
                details={"path": str(catalog_path), "index": idx, "rebuild_command": rebuild},
            )
        for field in ("id", "title", "summary", "path"):
            val = card.get(field)
            if not isinstance(val, str) or not val.strip():
                raise WikiQueryError(
                    "corrupt_cache",
                    f"catalog.json cards[{idx}] missing non-empty string field {field!r}",
                    details={"path": str(catalog_path), "index": idx, "field": field, "rebuild_command": rebuild},
                )
        raw_rel = card["path"]
        rel_path = Path(raw_rel)
        if rel_path.is_absolute():
            raise WikiQueryError(
                "corrupt_cache",
                f"card {card['id']!r} path must be relative: {raw_rel!r}",
                details={"card_id": card["id"], "card_path": raw_rel, "rebuild_command": rebuild},
            )
        compiled = (cards_root / rel_path).resolve()
        if not compiled.is_relative_to(cards_root):
            raise WikiQueryError(
                "corrupt_cache",
                f"card {card['id']!r} path escapes cards directory: {raw_rel!r}",
                details={"card_id": card["id"], "card_path": raw_rel, "rebuild_command": rebuild},
            )
        card["compiled_path"] = str(compiled)
        card["origin"] = "shipped"
        live_source = (live_cards_root / rel_path).resolve()
        if live_source.is_relative_to(live_cards_root) and live_source.is_file():
            card["source_path"] = str(live_source)
        elif card["id"] in source_map and Path(source_map[card["id"]]).is_file():
            card["source_path"] = source_map[card["id"]]
        else:
            card["source_path"] = str(compiled)

    # Relocate topic/handbook source paths to current live WIKIS_DIR when container/checkout moved
    live_root = WIKIS_DIR.resolve()
    for entries in (topics.get("families") or {}).values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            rel_c = entry.get("card_path")
            if isinstance(rel_c, str) and rel_c:
                cand = (live_root / rel_c).resolve()
                if cand.is_relative_to(live_root) and cand.is_file():
                    entry["source_card_path"] = str(cand)
    for hbs in (topics.get("handbooks") or {}).values():
        if not isinstance(hbs, list):
            continue
        for hb in hbs:
            if not isinstance(hb, dict):
                continue
            rel_h = hb.get("path")
            if isinstance(rel_h, str) and rel_h:
                cand = (live_root / rel_h).resolve()
                if cand.is_relative_to(live_root) and cand.is_file():
                    hb["source_path"] = str(cand)
    return catalog, topics


def score_card(card: dict, query: str, *, match_mode: str = "smart") -> float:
    q_low = query.strip().lower()
    if not q_low:
        return 1.0
    card_id_low = str(card.get("id", "")).strip().lower()
    stem_low = Path(card_id_low).name if card_id_low else ""
    if q_low and (q_low == card_id_low or q_low == stem_low):
        return 1.0
    fields = {
        "id": (card.get("id", ""), 6.0),
        "title": (card.get("title", ""), 5.0),
        "use_when": (" ".join(card.get("use_when") or []), 3.0),
        "identifiers": (" ".join(card.get("identifiers") or []), 3.0),
        "tags": (" ".join(card.get("tags") or []), 2.5),
        "summary": (card.get("summary", ""), 2.0),
        "body": (card.get("body_preview", ""), 1.5),
    }
    if match_mode == "literal":
        best = 0.0
        for text, weight in fields.values():
            if q_low in text.lower():
                best = max(best, min(1.0, weight / 5.0))
        if best == 0.0:
            source_path = Path(card.get("source_path") or card["compiled_path"])
            if source_path.is_file() and q_low in source_path.read_text(encoding="utf-8").lower():
                return 0.75
        return round(best, 4)

    q_tokens = tokenize(query)
    if not q_tokens:
        return 0.0
    total = 0.0
    matched_q_tokens: set[str] = set()
    max_weight = sum(weight for _, weight in fields.values()) + 2.0
    for text, weight in fields.values():
        f_tokens = tokenize(text, split_compounds=True)
        if not f_tokens:
            continue
        hit = q_tokens & f_tokens
        if hit:
            matched_q_tokens |= hit
            total += weight * (len(hit) / len(q_tokens))
    if q_low in card.get("title", "").lower() or q_low in card_id_low:
        total += 2.0
    if not matched_q_tokens and total == 0.0:
        return 0.0
    coverage = len(matched_q_tokens) / len(q_tokens)
    return round(min(1.0, (total / max_weight) * (0.5 + 0.5 * coverage)), 4)


def search_handbooks(
    topics: dict[str, Any],
    query: str,
    *,
    platform: str | None = None,
    match_mode: str = "smart",
    limit: int = 5,
) -> list[dict[str, Any]]:
    q_low = query.strip().lower()
    if not q_low:
        return []
    q_tokens = tokenize(query)
    scored: list[tuple[float, dict[str, Any]]] = []
    for family, hbs in sorted((topics.get("handbooks") or {}).items()):
        if not isinstance(hbs, list):
            continue
        for hb in hbs:
            if not isinstance(hb, dict):
                continue
            if platform:
                plats = [str(p).lower() for p in (hb.get("platforms") or [])]
                if platform.lower() not in plats and "agnostic" not in plats:
                    continue
            hb_fields = (
                (str(hb.get("title", "")), 5.0),
                (str(family), 3.0),
                (str(hb.get("path", "")), 2.5),
                (str(hb.get("aspect", "")), 1.5),
            )
            score = 0.0
            if match_mode == "literal":
                for text, w in hb_fields:
                    if q_low in text.lower():
                        score = max(score, min(1.0, w / 5.0))
            elif q_tokens:
                total = 0.0
                matched: set[str] = set()
                max_w = sum(w for _, w in hb_fields) + 1.5
                for text, w in hb_fields:
                    f_toks = tokenize(text, split_compounds=True)
                    hit = q_tokens & f_toks
                    if hit:
                        matched |= hit
                        total += w * (len(hit) / len(q_tokens))
                if q_low in str(hb.get("title", "")).lower():
                    total += 1.5
                if matched or total > 0.0:
                    cov = len(matched) / len(q_tokens)
                    score = round(min(1.0, (total / max_w) * (0.5 + 0.5 * cov)), 4)
            if score > 0:
                scored.append(
                    (
                        score,
                        {
                            "family": family,
                            "aspect": hb.get("aspect"),
                            "title": hb.get("title"),
                            "platforms": hb.get("platforms") or [],
                            "path": hb.get("path"),
                            "source_path": hb.get("source_path"),
                            "score": score,
                        },
                    )
                )
    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("path") or "")))
    return [item for _, item in scored[:limit]]


def filter_cards(
    cards: list[dict],
    *,
    platform: str | None = None,
    category: str | None = None,
    exec_model: str | None = None,
    tag: str | None = None,
) -> list[dict]:
    out = []
    for c in cards:
        if platform:
            plats = [p.lower() for p in (c.get("platforms") or [])]
            if platform.lower() not in plats and "agnostic" not in plats:
                continue
        if category and c.get("category") != category:
            continue
        if exec_model:
            models = [m.lower() for m in (c.get("exec_model") or [])]
            if exec_model.lower() not in models:
                continue
        if tag and tag not in (c.get("tags") or []):
            continue
        out.append(c)
    return out


def _shorten_text(text: str, max_len: int = 120) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_len:
        return clean
    end_idx = max_len - 3
    return clean[:end_idx].rstrip() + "..."


def _card_record(card: dict[str, Any], *, score: float | None = None, summary_mode: bool = False) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "id": card["id"],
        "origin": card.get("origin", "shipped"),
    }
    if score is not None:
        rec["score"] = score
    rec["title"] = card["title"]
    rec["summary"] = _shorten_text(card["summary"], 120) if summary_mode else card["summary"]
    if not summary_mode and score is not None:
        rec["use_when"] = card.get("use_when", [])
    rec["platforms"] = card.get("platforms", [])
    rec["tags"] = card.get("tags", [])
    rec["source_path"] = card.get("source_path")
    if not summary_mode or not rec["source_path"]:
        rec["compiled_path"] = card["compiled_path"]
    return rec


def _apply_text_budget(text: str, *, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    total = len(text)
    footer = f"\n... [truncated to <= {max_chars} chars (original {total} chars); {_WIKI_TRUNC_HINT}]"
    if len(footer) >= max_chars:
        return f"[truncated {total}>{max_chars}]"[:max_chars]
    budget = max_chars - len(footer)
    cut = text[:budget]
    last_nl = cut.rfind("\n")
    if last_nl > budget // 2:
        cut = cut[:last_nl]
    return cut.rstrip() + footer


def _dump_json(obj: Any, *, compact: bool = False) -> str:
    if compact:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _compact_wiki_item(item: dict[str, Any], *, level: int = 1) -> bool:
    changed = False
    if item.get("source_path") and "compiled_path" in item:
        item.pop("compiled_path", None)
        changed = True
    if "use_when" in item:
        item.pop("use_when", None)
        changed = True
    summary = item.get("summary")
    if isinstance(summary, str) and len(summary) > 120:
        item["summary"] = _shorten_text(summary, 120)
        changed = True
    if level >= 2:
        if "summary" in item:
            item.pop("summary", None)
            changed = True
        tags = item.get("tags")
        if isinstance(tags, list) and len(tags) > 3:
            item["tags"] = tags[:3]
            changed = True
    return changed


def _apply_json_budget(payload: dict[str, Any], *, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    if 0 < max_chars < MIN_JSON_MAX_CHARS:
        raise WikiQueryError(
            "invalid_argument",
            f"--max-chars 在 json 模式下必须为 0（不限）或 >= {MIN_JSON_MAX_CHARS}，收到：{max_chars}",
            details={"max_chars": max_chars, "min_json_max_chars": MIN_JSON_MAX_CHARS},
            exit_code=2,
        )
    pretty = _dump_json(payload, compact=False)
    if max_chars <= 0 or len(pretty) <= max_chars:
        return pretty
    compact_full = _dump_json(payload, compact=True)
    if len(compact_full) <= max_chars:
        return compact_full

    doc = copy.deepcopy(payload)
    orig_chars = len(pretty)
    total_hits = len(doc["results"]) if isinstance(doc.get("results"), list) else None

    # Phase 1: Semantic compaction before dropping any hit
    for level in (1, 2):
        changed = False
        if isinstance(doc.get("fallback"), dict) and doc.get("hit_count", 0) > 0 and "hint" in doc["fallback"]:
            doc["fallback"] = {
                "configured": doc["fallback"].get("configured"),
                "mode": doc["fallback"].get("mode"),
                "url": doc["fallback"].get("url"),
            }
            changed = True
        if isinstance(doc.get("results"), list):
            for it in doc["results"]:
                if isinstance(it, dict) and _compact_wiki_item(it, level=level):
                    changed = True
        if isinstance(doc.get("card"), dict) and _compact_wiki_item(doc["card"], level=level):
            changed = True
        if changed:
            doc["compacted"] = True
            doc["max_chars"] = max_chars
            doc["original_chars"] = orig_chars
            doc["truncation_hint"] = _WIKI_TRUNC_HINT
            out = _dump_json(doc, compact=True)
            if len(out) <= max_chars:
                return out

    # Phase 2: Tail pruning on results / matched_handbooks / topics while keeping >= 1 top entry
    def _mark_truncated() -> str:
        if isinstance(doc.get("results"), list):
            doc["hit_count"] = len(doc["results"])
            doc["returned_hits"] = len(doc["results"])
            if total_hits is not None:
                doc["total_hits"] = total_hits
        doc["truncated"] = True
        doc["max_chars"] = max_chars
        doc["original_chars"] = orig_chars
        doc["truncation_hint"] = _WIKI_TRUNC_HINT
        return _dump_json(doc, compact=True)

    while len(_mark_truncated()) > max_chars:
        if isinstance(doc.get("matched_handbooks"), list) and len(doc["matched_handbooks"]) > 1:
            doc["matched_handbooks"].pop()
            continue
        if isinstance(doc.get("results"), list) and len(doc["results"]) > 1:
            doc["results"].pop()
            continue
        if isinstance(doc.get("handbooks"), dict) and any(len(v) > 1 for v in doc["handbooks"].values() if isinstance(v, list)):
            largest_fam = max(
                (k for k, v in doc["handbooks"].items() if isinstance(v, list) and len(v) > 1),
                key=lambda k: len(doc["handbooks"][k]),
            )
            doc["handbooks"][largest_fam].pop()
            continue
        if isinstance(doc.get("families"), dict) and len(doc["families"]) > 1:
            last_k = sorted(doc["families"].keys())[-1]
            doc["families"].pop(last_k, None)
            if isinstance(doc.get("handbooks"), dict):
                doc["handbooks"].pop(last_k, None)
            continue
        if isinstance(doc.get("handbooks"), dict) and len(doc["handbooks"]) > 1:
            last_k = sorted(doc["handbooks"].keys())[-1]
            doc["handbooks"].pop(last_k, None)
            continue
        break

    out = _mark_truncated()
    if len(out) <= max_chars:
        return out

    # Phase 3: Tiny-budget minimal always-valid JSON fallback
    minimal: dict[str, Any] = {
        "ok": bool(doc.get("ok", True)),
        "command": doc.get("command"),
        "contract_version": "wikis.v1",
        "hit_count": 0,
        "results": [],
        "truncated": True,
        "max_chars": max_chars,
        "original_chars": orig_chars,
    }
    if total_hits is not None:
        minimal["total_hits"] = total_hits
    out_min = _dump_json(minimal, compact=True)
    if len(out_min) <= max_chars:
        return out_min
    return _dump_json(
        {"ok": bool(doc.get("ok", True)), "command": doc.get("command"), "truncated": True, "max_chars": max_chars},
        compact=True,
    )


def _render_text(payload: dict, *, summary_mode: bool = False) -> str:
    cmd = payload.get("command")
    lines: list[str] = []
    if cmd == "discover":
        lines.append(f"Ascend C Curated Wikis ({payload['contract_version']}, fp={payload['fingerprint']})")
        lines.append(f"Cards: {payload['card_count']} | Topic Families: {', '.join(payload['topic_families']) or 'none'}")
        lines.append(f"Cache: {payload['cache_dir']}")
        for cat, count in sorted(payload["categories"].items()):
            lines.append(f"  - {cat}: {count}")
    elif cmd in ("list", "search"):
        hits = payload.get("results", [])
        hit_count = payload.get("hit_count", len(hits))
        total_hits = payload.get("total_hits", hit_count)
        corpus_cards = payload.get("corpus_cards", 0)
        count_tag = f"{hit_count}/{total_hits}" if total_hits > hit_count else str(hit_count)
        lines.append(f"Hits: {count_tag} (corpus={corpus_cards} cards, fp={payload['fingerprint']})")
        for item in hits:
            score = f" [score={item['score']}]" if "score" in item else ""
            read_path = item.get("source_path") or item.get("compiled_path") or ""
            if summary_mode:
                lines.append(f"- {item['id']}{score} | {item['title']} -> {read_path}")
            else:
                lines.append(f"- {item['id']}{score} | {item['title']}")
                lines.append(f"  platforms={item['platforms']} tags={item['tags']}")
                lines.append(f"  read: {read_path}")
        if not payload.get("empty_corpus") and not hits:
            lines.append(f"Fallback: {payload['fallback']['hint']}")
        matched_hbs = payload.get("matched_handbooks") or []
        if matched_hbs:
            lines.append(f"Matched Topic Handbooks ({len(matched_hbs)}):")
            for h in matched_hbs:
                lines.append(f"  - [{h['family']}/{h['aspect']}] {h['title']} -> {h['source_path']}")
    elif cmd in ("get", "lookup"):
        c = payload.get("card") or {}
        lines.append(f"{c.get('id')} | {c.get('title')}")
        lines.append(f"  origin={c.get('origin')} platforms={c.get('platforms')} tags={c.get('tags')}")
        if c.get("summary"):
            lines.append(f"  summary: {c['summary']}")
        lines.append(f"  read: {c.get('source_path') or c.get('compiled_path')}")
    elif cmd == "topics":
        fams = payload.get("families", {})
        hbs = payload.get("handbooks", {})
        for fam in sorted(set(fams) | set(hbs)):
            c_list = fams.get(fam) or []
            h_list = hbs.get(fam) or []
            lines.append(f"[{fam}] ({len(c_list)} cards, {len(h_list)} handbooks)")
            for e in c_list:
                lines.append(f"  - [card/{e['aspect']}] {e['title']} -> {e['source_card_path']}")
            for h in h_list:
                lines.append(f"  - [handbook/{h['aspect']}] {h['title']} -> {h['source_path']}")
    return "\n".join(lines)


def emit(payload: dict, fmt: str, *, max_chars: int = DEFAULT_MAX_CHARS, summary_mode: bool = False) -> None:
    if fmt == "json":
        print(_apply_json_budget(payload, max_chars=max_chars))
        return
    rendered = _render_text(payload, summary_mode=summary_mode)
    print(_apply_text_budget(rendered, max_chars=max_chars))
    if payload.get("empty_corpus"):
        print(
            f"WARNING [empty_corpus]: shipped-wikis corpus has 0 cards; rebuild: {payload.get('rebuild_command', '')}",
            file=sys.stderr,
        )


def resolve_workspace(explicit: str | None = None) -> str | None:
    if explicit:
        return str(Path(explicit).expanduser().resolve())
    env_ws = os.environ.get("ASC_WORKSPACE", "").strip()
    if env_ws:
        return str(Path(env_ws).expanduser().resolve())
    cwd = Path.cwd().resolve()
    for cand in (cwd, *cwd.parents):
        if (cand / ".asc_harness").is_dir():
            return str(cand)
    return None


def emit_error(command: str | None, err: WikiQueryError, fmt: str) -> int:
    payload: dict[str, Any] = {
        "ok": False,
        "command": command,
        "contract_version": "wikis.v1",
        "error": {
            "code": err.code,
            "message": err.message,
            **err.details,
        },
    }
    if "rebuild_command" in err.details:
        payload["rebuild_command"] = err.details["rebuild_command"]
    if fmt == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"error[{err.code}]: {err.message}", file=sys.stderr)
        if "candidates" in err.details:
            print(f"candidates: {', '.join(err.details['candidates'])}", file=sys.stderr)
        if "available" in err.details:
            print(f"available: {', '.join(err.details['available'])}", file=sys.stderr)
        if "supported" in err.details:
            print(f"supported: {', '.join(err.details['supported'])}", file=sys.stderr)
        if "rebuild_command" in err.details:
            print(f"rebuild: {err.details['rebuild_command']}", file=sys.stderr)
    return err.exit_code


def _explicit_text_requested(argv: list[str]) -> bool:
    for idx, tok in enumerate(argv):
        if tok == "--format=text":
            return True
        if tok == "--format" and idx + 1 < len(argv) and argv[idx + 1] == "text":
            return True
    return False


def _detect_command(argv: list[str]) -> str | None:
    value_opts = {"--cache-dir", "--user-wikis-dir", "--workspace", "--format", "--max-chars"}
    skip = False
    for tok in argv:
        if skip:
            skip = False
            continue
        if tok in value_opts:
            skip = True
            continue
        if tok.startswith("-"):
            continue
        if tok in _KNOWN_COMMANDS:
            return tok
        return None
    return None


class _WikiArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that emits structured JSON errors when JSON output is active."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._active_cmd: str | None = None
        self._want_text: bool = False

    def parse_known_args(self, args: Any = None, namespace: Any = None):
        raw = list(sys.argv[1:] if args is None else args)
        if self._active_cmd is None:
            self._active_cmd = _detect_command(raw)
        if not self._want_text:
            self._want_text = _explicit_text_requested(raw)
        return super().parse_known_args(args, namespace)

    def error(self, message: str) -> NoReturn:
        cmd = self._active_cmd
        if cmd is None:
            parts = self.prog.split()
            if len(parts) >= 2 and parts[-1] in _KNOWN_COMMANDS:
                cmd = parts[-1]
        if not self._want_text:
            err = WikiQueryError(
                "invalid_argument",
                message,
                details={"hint": "Run `wiki_query.py <subcommand> --help` to inspect valid flags."},
                exit_code=2,
            )
            emit_error(cmd, err, "json")
            self.exit(2)
        super().error(message)


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cache-dir", type=Path, default=argparse.SUPPRESS)
    common.add_argument("--user-wikis-dir", type=Path, default=argparse.SUPPRESS)
    common.add_argument("--workspace", default=argparse.SUPPRESS)
    common.add_argument(
        "--read-only",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Fail instead of auto-building missing cache",
    )
    common.add_argument("--format", choices=["json", "text"], default=argparse.SUPPRESS)
    common.add_argument(
        "--summary",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Compact summary fields (omit use_when and redundant compiled_path)",
    )
    common.add_argument(
        "--max-chars",
        type=int,
        default=argparse.SUPPRESS,
        help=f"Hard output character ceiling (default: {DEFAULT_MAX_CHARS}; 0 = unlimited)",
    )

    parser = _WikiArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_WikiArgumentParser)

    sub.add_parser("discover", parents=[common])

    p_get = sub.add_parser("get", parents=[common], help="Look up one card by exact ID, slug, or title")
    p_get.add_argument("card_id", help="Exact card ID (category/subcategory/slug), unique slug, or title")

    p_lookup = sub.add_parser("lookup", parents=[common], help="Alias of `get`: look up one card by ID, slug, or title")
    p_lookup.add_argument("card_id", help="Exact card ID (category/subcategory/slug), unique slug, or title")

    p_list = sub.add_parser("list", parents=[common])
    p_list.add_argument("--platform")
    p_list.add_argument("--category")
    p_list.add_argument("--exec-model")
    p_list.add_argument("--tag")
    p_list.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIST_LIMIT,
        help=f"Maximum cards to return (default: {DEFAULT_LIST_LIMIT}; 0 = unlimited)",
    )

    p_search = sub.add_parser("search", parents=[common])
    p_search.add_argument("query")
    p_search.add_argument("--platform")
    p_search.add_argument("--category")
    p_search.add_argument("--exec-model")
    p_search.add_argument("--tag")
    p_search.add_argument("--match", choices=["smart", "literal"], default="smart")
    p_search.add_argument("--limit", type=int, default=8)

    p_topics = sub.add_parser("topics", parents=[common])
    p_topics.add_argument("--family")

    args = parser.parse_args(argv)
    cache_dir_opt = getattr(args, "cache_dir", None)
    user_wikis_opt = getattr(args, "user_wikis_dir", None)
    read_only = getattr(args, "read_only", False)
    fmt = getattr(args, "format", "json")
    summary_mode = bool(getattr(args, "summary", False))
    max_chars = getattr(args, "max_chars", DEFAULT_MAX_CHARS)

    try:
        if max_chars < 0:
            raise WikiQueryError(
                "invalid_argument",
                f"--max-chars 不能为负数，收到：{max_chars}",
                details={"max_chars": max_chars},
                exit_code=2,
            )
        if fmt == "json" and 0 < max_chars < MIN_JSON_MAX_CHARS:
            raise WikiQueryError(
                "invalid_argument",
                f"--max-chars 在 json 模式下必须为 0（不限）或 >= {MIN_JSON_MAX_CHARS}，收到：{max_chars}",
                details={"max_chars": max_chars, "min_json_max_chars": MIN_JSON_MAX_CHARS},
                exit_code=2,
            )
        workspace = resolve_workspace(getattr(args, "workspace", None))
        wiki_cfg = load_wiki_config()
        resolved_platform: str | None = None
        if args.command in ("list", "search"):
            resolved_platform = resolve_platform(args.platform, wiki_cfg)
        if args.command == "search" and args.limit <= 0:
            raise WikiQueryError(
                "invalid_argument",
                f"--limit 必须 >= 1，收到：{args.limit}",
                details={"limit": args.limit},
                exit_code=2,
            )
        if args.command == "list" and args.limit < 0:
            raise WikiQueryError(
                "invalid_argument",
                f"--limit 不能为负数，收到：{args.limit}",
                details={"limit": args.limit},
                exit_code=2,
            )

        cache_dir, meta = ensure_cache(cache_dir_opt, read_only=read_only, workspace=workspace)
        catalog, topics = load_catalog(cache_dir, meta, cache_base=cache_dir_opt)
        shipped_cards = catalog["cards"]
        user_dir = _discover_user_wikis_dir(user_wikis_opt, workspace=workspace)
        user_cards, user_warnings = load_user_cards(user_dir)
        shipped_ids = {c["id"] for c in shipped_cards}
        cards = list(shipped_cards) + [c for c in user_cards if c["id"] not in shipped_ids]

        corpus_cards = len(shipped_cards)
        empty_corpus = corpus_cards == 0
        rebuild_cmd = _rebuild_command(cache_dir_opt)
        fallback_info = _resolve_fallback_info(workspace)
        empty_warning = {
            "code": "empty_corpus",
            "message": "shipped-wikis corpus has 0 cards; verify cannbot-knowledge wiki_bundle/cards and rebuild cache.",
            "rebuild_command": rebuild_cmd,
        }
        zero_hit_warning = {
            "code": "zero_hits",
            "message": "0 local wiki hits; broaden query/filters or use remote cannbot-knowledge MCP fallback.",
        }

        if args.command == "discover":
            cats: dict[str, int] = {}
            for c in shipped_cards:
                cats[c.get("category", "unknown")] = cats.get(c.get("category", "unknown"), 0) + 1
            payload: dict[str, Any] = {
                "ok": not empty_corpus,
                "command": "discover",
                "contract_version": "wikis.v1",
                "workspace": workspace,
                "fingerprint": meta["fingerprint"],
                "source_commit": meta["source_commit"],
                "cache_dir": str(cache_dir),
                "card_count": corpus_cards,
                "corpus_cards": corpus_cards,
                "empty_corpus": empty_corpus,
                "user_wikis": {
                    "available": len(user_cards) > 0,
                    "dir": str(user_dir) if user_dir else None,
                    "card_count": len(user_cards),
                },
                "categories": cats,
                "topic_families": sorted(set(topics.get("families", {}).keys()) | set(topics.get("handbooks", {}).keys())),
                "handbook_count": sum(len(v) for v in (topics.get("handbooks") or {}).values()),
                "warnings": ([empty_warning] if empty_corpus else []) + user_warnings,
                "fallback": fallback_info,
            }
            if empty_corpus:
                payload["error"] = dict(empty_warning)
                payload["rebuild_command"] = rebuild_cmd
            emit(payload, fmt, max_chars=max_chars, summary_mode=summary_mode)
            return 1 if empty_corpus else 0
        elif args.command in ("get", "lookup"):
            if empty_corpus:
                payload = {
                    "ok": False,
                    "command": args.command,
                    "contract_version": "wikis.v1",
                    "fingerprint": meta["fingerprint"],
                    "card_id": args.card_id,
                    "corpus_cards": 0,
                    "empty_corpus": True,
                    "warnings": [empty_warning] + user_warnings,
                    "error": dict(empty_warning),
                    "rebuild_command": rebuild_cmd,
                }
                emit(payload, fmt, max_chars=max_chars, summary_mode=summary_mode)
                return 1
            target_id = args.card_id.strip().removesuffix(".md")
            exact = [c for c in cards if c["id"].casefold() == target_id.casefold()]
            if not exact:
                exact = [c for c in cards if Path(c["id"]).name.casefold() == target_id.casefold()]
            if not exact:
                exact = [c for c in cards if c["title"].strip().casefold() == target_id.casefold()]
            if not exact:
                raise WikiQueryError(
                    "card_not_found",
                    f"未找到知识卡：{args.card_id!r}",
                    details={"card_id": args.card_id, "corpus_cards": corpus_cards},
                    exit_code=1,
                )
            if len(exact) > 1:
                raise WikiQueryError(
                    "ambiguous_card_id",
                    f"卡片标识 {args.card_id!r} 匹配到多张卡片，请传完整 ID",
                    details={"card_id": args.card_id, "candidates": [c["id"] for c in exact]},
                    exit_code=2,
                )
            c = exact[0]
            card_obj = _card_record(c, summary_mode=summary_mode)
            if not summary_mode:
                card_obj["use_when"] = c.get("use_when", [])
            emit(
                {
                    "ok": True,
                    "command": args.command,
                    "contract_version": "wikis.v1",
                    "fingerprint": meta["fingerprint"],
                    "corpus_cards": corpus_cards,
                    "empty_corpus": False,
                    "card": card_obj,
                    "warnings": user_warnings,
                },
                fmt,
                max_chars=max_chars,
                summary_mode=summary_mode,
            )
            return 0
        elif args.command == "list":
            filtered = filter_cards(
                cards, platform=resolved_platform, category=args.category, exec_model=args.exec_model, tag=args.tag
            )
            total_hits = len(filtered)
            selected = filtered if args.limit == 0 else filtered[: args.limit]
            results = [_card_record(c, summary_mode=summary_mode) for c in selected]
            hit_count = len(results)
            warnings = ([empty_warning] if empty_corpus else ([zero_hit_warning] if hit_count == 0 else [])) + user_warnings
            payload = {
                "ok": not empty_corpus,
                "command": "list",
                "contract_version": "wikis.v1",
                "fingerprint": meta["fingerprint"],
                "hit_count": hit_count,
                "total_hits": total_hits,
                "limit": args.limit,
                "corpus_cards": corpus_cards,
                "empty_corpus": empty_corpus,
                "results": results,
                "warnings": warnings,
                "fallback": fallback_info,
            }
            if total_hits > hit_count:
                payload["truncated"] = True
                payload["truncation_hint"] = f"showing {hit_count}/{total_hits} cards; narrow filters or raise --limit"
            if empty_corpus:
                payload["error"] = dict(empty_warning)
                payload["rebuild_command"] = rebuild_cmd
            emit(payload, fmt, max_chars=max_chars, summary_mode=summary_mode)
            return 1 if empty_corpus else 0
        elif args.command == "search":
            filtered = filter_cards(
                cards, platform=resolved_platform, category=args.category, exec_model=args.exec_model, tag=args.tag
            )
            scored = []
            for c in filtered:
                s = score_card(c, args.query, match_mode=args.match)
                if s > 0:
                    scored.append((s, c))
            scored.sort(key=lambda pair: (-pair[0], 0 if pair[1].get("origin") == "shipped" else 1, pair[1]["id"]))
            hits = [_card_record(c, score=s, summary_mode=summary_mode) for s, c in scored[: args.limit]]
            matched_handbooks = search_handbooks(
                topics, args.query, platform=resolved_platform, match_mode=args.match, limit=5
            )
            hit_count = len(hits)
            warnings = (
                [empty_warning]
                if empty_corpus
                else ([zero_hit_warning] if hit_count == 0 and not matched_handbooks else [])
            ) + user_warnings
            payload = {
                "ok": not empty_corpus,
                "command": "search",
                "contract_version": "wikis.v1",
                "fingerprint": meta["fingerprint"],
                "query": args.query,
                "hit_count": hit_count,
                "total_hits": len(scored),
                "corpus_cards": corpus_cards,
                "empty_corpus": empty_corpus,
                "results": hits,
                "matched_handbooks": matched_handbooks,
                "warnings": warnings,
                "fallback": fallback_info,
            }
            if empty_corpus:
                payload["error"] = dict(empty_warning)
                payload["rebuild_command"] = rebuild_cmd
            emit(payload, fmt, max_chars=max_chars, summary_mode=summary_mode)
            return 1 if empty_corpus else 0
        elif args.command == "topics":
            fams = topics.get("families", {})
            hbs = topics.get("handbooks", {})
            available = sorted(set(fams.keys()) | set(hbs.keys()))
            if args.family:
                if args.family not in available:
                    raise WikiQueryError(
                        "unknown_family",
                        f"未知专题族：{args.family!r}",
                        details={"family": args.family, "available": available},
                        exit_code=2,
                    )
                fams = {k: v for k, v in fams.items() if k == args.family}
                hbs = {k: v for k, v in hbs.items() if k == args.family}
            payload = {
                "ok": not empty_corpus,
                "command": "topics",
                "contract_version": "wikis.v1",
                "fingerprint": meta["fingerprint"],
                "corpus_cards": corpus_cards,
                "empty_corpus": empty_corpus,
                "families": fams,
                "handbooks": hbs,
                "warnings": ([empty_warning] if empty_corpus else []) + user_warnings,
            }
            if empty_corpus:
                payload["error"] = dict(empty_warning)
                payload["rebuild_command"] = rebuild_cmd
            emit(payload, fmt, max_chars=max_chars, summary_mode=summary_mode)
            return 1 if empty_corpus else 0
    except WikiQueryError as err:
        return emit_error(args.command, err, fmt)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
        return emit_error(
            args.command,
            WikiQueryError(
                "internal_error",
                str(exc),
                details={"rebuild_command": _rebuild_command(cache_dir_opt)},
            ),
            fmt,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
