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
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

WIKIS_DIR = Path(__file__).resolve().parent
if str(WIKIS_DIR) not in sys.path:
    sys.path.insert(0, str(WIKIS_DIR))

import build_wiki_index as builder  # noqa: E402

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


def tokenize(text: str) -> set[str]:
    lowered = text.lower()
    tokens = set(ASCII_WORD.findall(lowered))
    for run in CJK_RUN.findall(lowered):
        if len(run) <= 2:
            tokens.add(run)
        else:
            tokens.add(run)
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return tokens


def ensure_cache(cache_base: Path | None = None, *, read_only: bool = False) -> tuple[Path, dict]:
    base = (cache_base or builder.default_cache_base()).expanduser().resolve()
    fp = builder.compute_source_fingerprint()
    target = base / fp
    meta_path = target / "meta.json"
    catalog_path = target / "cards" / "catalog.json"
    if meta_path.is_file() and catalog_path.is_file():
        meta = validate_meta(read_json(meta_path, "meta.json", cache_base=cache_base), target, cache_base=cache_base)
        return target, meta
    if read_only:
        repair = _rebuild_command(cache_base)
        raise WikiQueryError(
            "cache_missing",
            f"wikis cache missing ({target}); run `{repair}` outside read-only sandbox",
            details={"cache_dir": str(target), "rebuild_command": repair},
            exit_code=1,
        )
    try:
        meta = builder.build_cache(base, force=False, fingerprint=fp)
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
        if card["id"] in source_map:
            card["source_path"] = source_map[card["id"]]
    return catalog, topics


def score_card(card: dict, query: str, *, match_mode: str = "smart") -> float:
    q_low = query.strip().lower()
    if not q_low:
        return 1.0
    fields = {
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
                best = max(best, weight / 5.0)
        if best == 0.0:
            source_path = Path(card.get("source_path") or card["compiled_path"])
            if source_path.is_file() and q_low in source_path.read_text(encoding="utf-8").lower():
                return 0.75
        return round(best, 4)

    q_tokens = tokenize(query)
    if not q_tokens:
        return 0.0
    total = 0.0
    for text, weight in fields.values():
        f_tokens = tokenize(text)
        if not f_tokens:
            continue
        overlap = len(q_tokens & f_tokens)
        if overlap:
            total += weight * (overlap / len(q_tokens))
    if q_low in card.get("title", "").lower():
        total += 2.0
    return round(min(1.0, total / 5.0), 4)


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


def emit(payload: dict, fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    cmd = payload.get("command")
    if cmd == "discover":
        print(f"Ascend C Curated Wikis ({payload['contract_version']}, fp={payload['fingerprint']})")
        print(f"Cards: {payload['card_count']} | Topic Families: {', '.join(payload['topic_families']) or 'none'}")
        print(f"Cache: {payload['cache_dir']}")
        for cat, count in sorted(payload["categories"].items()):
            print(f"  - {cat}: {count}")
    elif cmd in ("list", "search"):
        hits = payload.get("results", [])
        print(f"Hits: {len(hits)} (fp={payload['fingerprint']})")
        for item in hits:
            score = f" [score={item['score']}]" if "score" in item else ""
            print(f"- {item['id']}{score} | {item['title']}")
            print(f"  platforms={item['platforms']} tags={item['tags']}")
            print(f"  read: {item.get('source_path') or item['compiled_path']}")
        if not hits:
            print(f"Fallback: {payload['fallback']['hint']}")
    elif cmd == "topics":
        fams = payload.get("families", {})
        hbs = payload.get("handbooks", {})
        for fam in sorted(set(fams) | set(hbs)):
            c_list = fams.get(fam) or []
            h_list = hbs.get(fam) or []
            print(f"[{fam}] ({len(c_list)} cards, {len(h_list)} handbooks)")
            for e in c_list:
                print(f"  - [card/{e['aspect']}] {e['title']} -> {e['source_card_path']}")
            for h in h_list:
                print(f"  - [handbook/{h['aspect']}] {h['title']} -> {h['source_path']}")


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


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cache-dir", type=Path, default=argparse.SUPPRESS)
    common.add_argument("--workspace", default=argparse.SUPPRESS)
    common.add_argument(
        "--read-only",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Fail instead of auto-building missing cache",
    )
    common.add_argument("--format", choices=["json", "text"], default=argparse.SUPPRESS)

    parser = argparse.ArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("discover", parents=[common])

    p_list = sub.add_parser("list", parents=[common])
    p_list.add_argument("--platform")
    p_list.add_argument("--category")
    p_list.add_argument("--exec-model")
    p_list.add_argument("--tag")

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
    read_only = getattr(args, "read_only", False)
    fmt = getattr(args, "format", "json")

    try:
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

        cache_dir, meta = ensure_cache(cache_dir_opt, read_only=read_only)
        catalog, topics = load_catalog(cache_dir, meta, cache_base=cache_dir_opt)
        cards = catalog["cards"]

        if args.command == "discover":
            cats: dict[str, int] = {}
            for c in cards:
                cats[c.get("category", "unknown")] = cats.get(c.get("category", "unknown"), 0) + 1
            emit(
                {
                    "ok": True,
                    "command": "discover",
                    "contract_version": "wikis.v1",
                    "workspace": workspace,
                    "fingerprint": meta["fingerprint"],
                    "source_commit": meta["source_commit"],
                    "cache_dir": str(cache_dir),
                    "card_count": len(cards),
                    "categories": cats,
                    "topic_families": sorted(set(topics.get("families", {}).keys()) | set(topics.get("handbooks", {}).keys())),
                    "handbook_count": sum(len(v) for v in (topics.get("handbooks") or {}).values()),
                    "fallback": FALLBACK_INFO,
                },
                fmt,
            )
        elif args.command == "list":
            filtered = filter_cards(
                cards, platform=resolved_platform, category=args.category, exec_model=args.exec_model, tag=args.tag
            )
            emit(
                {
                    "ok": True,
                    "command": "list",
                    "contract_version": "wikis.v1",
                    "fingerprint": meta["fingerprint"],
                    "results": [
                        {
                            "id": c["id"],
                            "title": c["title"],
                            "summary": c["summary"],
                            "platforms": c.get("platforms", []),
                            "tags": c.get("tags", []),
                            "source_path": c.get("source_path"),
                            "compiled_path": c["compiled_path"],
                        }
                        for c in filtered
                    ],
                    "fallback": FALLBACK_INFO,
                },
                fmt,
            )
        elif args.command == "search":
            filtered = filter_cards(
                cards, platform=resolved_platform, category=args.category, exec_model=args.exec_model, tag=args.tag
            )
            scored = []
            for c in filtered:
                s = score_card(c, args.query, match_mode=args.match)
                if s > 0:
                    scored.append((s, c))
            scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
            hits = [
                {
                    "id": c["id"],
                    "score": s,
                    "title": c["title"],
                    "summary": c["summary"],
                    "use_when": c.get("use_when", []),
                    "platforms": c.get("platforms", []),
                    "tags": c.get("tags", []),
                    "source_path": c.get("source_path"),
                    "compiled_path": c["compiled_path"],
                }
                for s, c in scored[: args.limit]
            ]
            emit(
                {
                    "ok": True,
                    "command": "search",
                    "contract_version": "wikis.v1",
                    "fingerprint": meta["fingerprint"],
                    "query": args.query,
                    "results": hits,
                    "fallback": FALLBACK_INFO,
                },
                fmt,
            )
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
            emit(
                {
                    "ok": True,
                    "command": "topics",
                    "contract_version": "wikis.v1",
                    "fingerprint": meta["fingerprint"],
                    "families": fams,
                    "handbooks": hbs,
                },
                fmt,
            )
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
