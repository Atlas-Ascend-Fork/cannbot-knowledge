#!/usr/bin/env python3
"""Query the prepared cannbot-knowledge index and return governed card locators."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from retrieval.index import (  # noqa: E402
    IndexedCard,
    index_tokenizer,
    literal_scores,
    load_cards,
    load_contract,
    open_index,
    phrase_matches,
    posting_scores,
    query_tokens,
)
from retrieval.root import (  # noqa: E402
    atomic_create_json,
    canonical_json_sha256,
    extract_knowledge_root,
    local_markdown_link,
    PLATFORM_ENV_KEY,
    project_env_value,
    repository_state,
    resolve_root,
)


sys.dont_write_bytecode = True
SEARCH_SCHEMA = "knowledge-search.v5"
BILINGUAL_SEARCH_SCHEMA = "knowledge-search.v6"
RECEIPT_SCHEMA = "cannbot-knowledge-search.v3"
SEARCH_STATUSES = ("stable", "draft", "deprecated", "all")
SEARCH_MATCHES = ("text", "literal")
FILTER_FIELDS = (
    "domain",
    "technology",
    "profile",
    "task",
    "tags",
    "platforms",
    "include_unlocated",
    "include_shared",
    "source_technology",
    "target_technology",
    "status",
)


class QueryArgumentParser(argparse.ArgumentParser):
    """Route CLI syntax errors through the query error contract."""

    def error(self, message: str) -> None:
        raise ValueError(message)


def load_governance(root: Path) -> tuple[dict[str, object], set[str]]:
    registries = yaml.safe_load(
        (root / "governance/schemas/registries.yaml").read_text(encoding="utf-8")
    )
    profiles = yaml.safe_load(
        (root / "governance/schemas/profiles.yaml").read_text(encoding="utf-8")
    )
    if not isinstance(registries, dict) or not isinstance(profiles, dict):
        raise ValueError("governance registries and profiles must be mappings")
    profile_values = profiles.get("profiles")
    if not isinstance(profile_values, dict):
        raise ValueError("profiles.yaml must define a profiles mapping")
    return registries, set(profile_values)


def verification_events(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    value = metadata.get("verified")
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [event for event in value if isinstance(event, dict)]
    return []


def trust_tier(metadata: dict[str, Any]) -> str:
    events = verification_events(metadata)
    if any(str(event.get("by", "")).startswith("human:") for event in events):
        return "human-reviewed"
    if events:
        return "machine-confirmed"
    return "unverified"


def task_tag(registries: dict[str, object], value: str | None) -> str | None:
    if not value:
        return None
    candidate = value if value.startswith("task.") else f"task.{value}"
    task = (registries.get("tags") or {}).get(candidate)
    if not isinstance(task, dict) or task.get("dimension") != "task":
        raise ValueError(f"unknown task: {value}")
    return candidate


def registry_keys(registries: dict[str, object], section: str) -> set[str]:
    values = registries.get(section)
    if not isinstance(values, dict):
        raise ValueError(f"registries.yaml must define a {section} mapping")
    return set(values)


def validate_filters(registries: dict[str, object], args: argparse.Namespace) -> None:
    if args.domain and args.domain not in registry_keys(registries, "domains"):
        raise ValueError(f"unknown domain: {args.domain}")
    technologies = registry_keys(registries, "technologies")
    routes = technologies | registry_keys(registries, "scopes")
    if args.technology and args.technology not in routes:
        raise ValueError(f"unknown technology or scope: {args.technology}")
    if args.include_shared and args.technology not in technologies:
        raise ValueError("--include-shared requires a concrete technology")
    if args.source_technology and args.source_technology not in technologies:
        raise ValueError(f"unknown source technology: {args.source_technology}")
    if args.target_technology and args.target_technology not in technologies:
        raise ValueError(f"unknown target technology: {args.target_technology}")
    platforms = registry_keys(registries, "platforms")
    unknown_platforms = sorted(set(args.platform) - platforms)
    if unknown_platforms:
        valid_ids = ", ".join(sorted(platforms))
        raise ValueError(
            f"unknown platforms: {', '.join(unknown_platforms)} "
            f"(valid IDs: {valid_ids}; omit --platform to use "
            "CANNBOT_KNOWLEDGE_PLATFORM when configured)"
        )
    tags = registry_keys(registries, "tags")
    unknown_tags = sorted(set(args.tag) - tags)
    if unknown_tags:
        raise ValueError(f"unknown tags: {', '.join(unknown_tags)}")
    if args.include_unlocated and args.platform:
        raise ValueError("--include-unlocated cannot be combined with --platform")
    if args.include_unlocated and args.status not in {"draft", "all"}:
        raise ValueError("--include-unlocated requires --status draft or all")
    all_platforms = getattr(args, "all_platforms", False)
    if all_platforms and args.domain != "runtime":
        raise ValueError("--all-platforms requires --domain runtime")
    if all_platforms and args.platform:
        raise ValueError("--all-platforms cannot override an explicit or project default platform")
    if all_platforms and args.include_unlocated:
        raise ValueError("--all-platforms cannot be combined with --include-unlocated")
    platform_identification = args.technology == "platforms"
    if not args.platform and not args.include_unlocated and not platform_identification and not all_platforms:
        raise ValueError(
            "platform is required; determine a target platform, use the platforms scope "
            "for identification, or explicitly request draft --include-unlocated cards"
        )


def apply_default_platform(args: argparse.Namespace) -> None:
    """Use the installed project platform only when search has no explicit one."""
    if (
        args.command != "search"
        or args.platform
        or args.include_unlocated
        or args.technology == "platforms"
    ):
        return
    configured = project_env_value(PLATFORM_ENV_KEY)
    if configured:
        args.platform = [configured]


def matches(
    card: IndexedCard,
    args: argparse.Namespace,
    mapped_task: str | None,
    selected_route_domains: set[str],
) -> bool:
    metadata = card.metadata
    if args.status != "all" and metadata.get("status") != args.status:
        return False
    if args.domain and card.domain != args.domain:
        return False
    if args.technology:
        route_matches = card.technology == args.technology
        shared_matches = (
            args.include_shared
            and card.technology == "shared"
            and card.domain in selected_route_domains
            and (
                card.profile != "interoperability"
                or args.technology
                in {
                    metadata.get("source_technology"),
                    metadata.get("target_technology"),
                }
            )
        )
        if not route_matches and not shared_matches:
            return False
    if args.card_type and card.profile != args.card_type:
        return False
    card_tags = set(metadata.get("tags") or [])
    required_tags = set(args.tag or [])
    if mapped_task:
        required_tags.add(mapped_task)
    if not required_tags.issubset(card_tags):
        return False
    if args.include_unlocated:
        if card.profile == "glossaries" or metadata.get("platforms"):
            return False
    elif args.platform and card.profile != "glossaries":
        platforms = set(metadata.get("platforms") or [])
        if "agnostic" not in platforms and not set(args.platform).issubset(platforms):
            return False
    elif (
        getattr(args, "all_platforms", False)
        and card.profile != "glossaries"
        and not metadata.get("platforms")
    ):
        # Runtime explicitly opts into the union of registered platform candidates.
        # Empty-platform drafts remain exclusive to --include-unlocated.
        return False
    if args.source_technology and metadata.get("source_technology") != args.source_technology:
        return False
    if args.target_technology and metadata.get("target_technology") != args.target_technology:
        return False
    return True


def index_provenance(
    metadata: dict[str, Any],
    root: Path,
    *,
    include_current_repository: bool = False,
) -> dict[str, Any]:
    result = {
        "schema_version": metadata["schema_version"],
        "index_version": metadata["index_version"],
        "content_fingerprint": metadata["content_fingerprint"],
        "governance_fingerprint": metadata["governance_fingerprint"],
        "card_count": metadata["card_count"],
        "posting_count": metadata["posting_count"],
        "built_repository_state": metadata.get("repository_state"),
    }
    if include_current_repository:
        result["query_repository_state"] = repository_state(root)
    return result


def discover_payload(
    root: Path,
    cards: list[IndexedCard],
    index_metadata: dict[str, Any],
) -> dict[str, Any]:
    """Assemble the knowledge-discovery.v1 payload (shared with in-process consumers)."""
    return {
        "schema_version": "knowledge-discovery.v1",
        "root": str(root),
        "cards": len(cards),
        "domains": dict(sorted(Counter(card.domain for card in cards).items())),
        "technologies": dict(
            sorted(Counter(card.technology or "none" for card in cards).items())
        ),
        "types": dict(
            sorted(Counter(str(card.metadata.get("type")) for card in cards).items())
        ),
        "profiles": dict(sorted(Counter(card.profile for card in cards).items())),
        "statuses": dict(
            sorted(Counter(str(card.metadata.get("status")) for card in cards).items())
        ),
        "index": index_provenance(index_metadata, root),
    }


def discover(
    root: Path,
    cards: list[IndexedCard],
    index_metadata: dict[str, Any],
    args: argparse.Namespace,
) -> int:
    result = discover_payload(root, cards, index_metadata)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"root: {result['root']}")
        print(f"cards: {result['cards']}")
        for key in ("domains", "technologies", "types", "profiles", "statuses"):
            print(
                f"{key}: "
                + ", ".join(f"{name}={count}" for name, count in result[key].items())
            )
    return 0


def request_payload(args: argparse.Namespace, mapped_task: str | None) -> dict[str, Any]:
    filters = {
        "domain": args.domain,
        "technology": args.technology,
        "profile": args.card_type,
        "task": mapped_task,
        "tags": args.tag,
        "platforms": args.platform,
        "include_unlocated": args.include_unlocated,
        "include_shared": args.include_shared,
        "source_technology": args.source_technology,
        "target_technology": args.target_technology,
        "status": args.status,
    }
    if getattr(args, "scope", None) is not None:
        filters["scope"] = args.scope
    if getattr(args, "all_platforms", False):
        filters["all_platforms"] = True
    payload = {
        "query": args.query,
        "decision": args.decision,
        "match": args.match,
        **filters,
        "filters": filters,
        "limit": args.limit,
    }
    alt_query = getattr(args, "alt_query", None)
    if alt_query is not None:
        payload["alt_query"] = alt_query
    return payload


def search_args_from_request(request: dict[str, Any]) -> argparse.Namespace:
    """Reconstruct strict search arguments from an audit receipt request."""
    filters = request.get("filters")
    if not isinstance(filters, dict):
        raise ValueError("receipt request.filters must be an object")
    missing = [
        field
        for field in ("query", "decision", "match", "limit", *FILTER_FIELDS)
        if field not in request
    ]
    missing_filters = [field for field in FILTER_FIELDS if field not in filters]
    if missing or missing_filters:
        names = [*(f"request.{field}" for field in missing), *(f"filters.{field}" for field in missing_filters)]
        raise ValueError("receipt request is missing fields: " + ", ".join(names))
    for field in FILTER_FIELDS:
        if request.get(field) != filters.get(field):
            raise ValueError(f"receipt request.{field} must equal request.filters.{field}")
    if ("scope" in request or "scope" in filters) and (
        "scope" not in request or "scope" not in filters or request["scope"] != filters["scope"]
    ):
        raise ValueError("receipt request.scope must equal request.filters.scope")
    if ("all_platforms" in request or "all_platforms" in filters) and (
        not isinstance(request.get("all_platforms"), bool)
        or not isinstance(filters.get("all_platforms"), bool)
        or request["all_platforms"] != filters["all_platforms"]
    ):
        raise ValueError("receipt request.all_platforms must equal the boolean request.filters.all_platforms")

    query = request.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("receipt request.query must be a non-empty string")
    decision = request.get("decision")
    if decision is not None and (not isinstance(decision, str) or not decision.strip()):
        raise ValueError("receipt request.decision must be null or a non-empty string")
    match = request.get("match")
    if match not in {"text", "literal"}:
        raise ValueError("receipt request.match must be text or literal")
    alt_query = request.get("alt_query")
    if alt_query is not None and (not isinstance(alt_query, str) or not alt_query.strip()):
        raise ValueError("receipt request.alt_query must be null or a non-empty string")
    if alt_query is not None and match != "text":
        raise ValueError("receipt request.alt_query requires request.match to be text")
    status = filters.get("status")
    if status not in {"stable", "draft", "deprecated", "all"}:
        raise ValueError("receipt request.status is invalid")
    limit = request.get("limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("receipt request.limit must be a positive integer")

    optional_fields = (
        "domain",
        "technology",
        "profile",
        "task",
        "source_technology",
        "target_technology",
    )
    for field in optional_fields:
        value = filters.get(field)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"receipt request.{field} must be a string or null")
    list_fields = ("tags", "platforms")
    for field in list_fields:
        value = filters.get(field)
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError(f"receipt request.{field} must be a string list")
    for field in ("include_unlocated", "include_shared"):
        if not isinstance(filters.get(field), bool):
            raise ValueError(f"receipt request.{field} must be boolean")

    return argparse.Namespace(
        command="search",
        query=query,
        alt_query=alt_query,
        decision=decision,
        domain=filters["domain"],
        technology=filters["technology"],
        card_type=filters["profile"],
        task=filters["task"],
        tag=list(filters["tags"]),
        platform=list(filters["platforms"]),
        all_platforms=filters.get("all_platforms", False),
        include_unlocated=filters["include_unlocated"],
        include_shared=filters["include_shared"],
        source_technology=filters["source_technology"],
        target_technology=filters["target_technology"],
        status=status,
        match=match,
        limit=limit,
        json=True,
        text=False,
        receipt=None,
        scope=request.get("scope"),
        scope_json=None,
        scope_file=None,
    )


def search_candidates(
    root: Path,
    cards: list[IndexedCard],
    args: argparse.Namespace,
    governance: tuple[dict[str, object], set[str]] | None = None,
) -> tuple[dict[int, IndexedCard], str | None, Any]:
    """Share declared eligibility and Scope parsing without doing text ranking.

    ``governance`` lets a caller that holds the registries of an immutable
    release pass them in; ``None`` loads them from ``root`` as usual.
    """
    args.platform = [platform.lower() for platform in args.platform]
    registries, profiles = (
        load_governance(root) if governance is None else governance
    )
    if args.card_type and args.card_type not in profiles:
        raise ValueError(f"unknown knowledge type: {args.card_type}")
    validate_filters(registries, args)
    scope_registry = None
    raw_scope = getattr(args, "scope", None)
    scope_text = getattr(args, "scope_json", None)
    scope_file = getattr(args, "scope_file", None)
    if raw_scope is not None or scope_text is not None or scope_file is not None:
        contract, _ = load_contract(root)
        scope_registry = contract.scope_registry
        if scope_file is not None:
            scope_text = Path(scope_file).read_text(encoding="utf-8")
        args.scope = (
            contract.parse_scope(scope_text, query=True)
            if scope_text is not None
            else scope_registry.normalize(raw_scope, query=True)
        )
    mapped_task = task_tag(registries, args.task)
    selected_route = None
    if args.technology:
        selected_route = (registries.get("technologies") or {}).get(args.technology)
        selected_route = selected_route or (registries.get("scopes") or {}).get(
            args.technology
        )
    selected_route_domains = (
        set(selected_route.get("domains", [])) if isinstance(selected_route, dict) else set()
    )
    eligible = {
        card.doc_id: card
        for card in cards
        if matches(card, args, mapped_task, selected_route_domains)
    }
    return eligible, mapped_task, scope_registry


def rank_scores(
    raw_scores: dict[int, float],
    eligible: dict[int, IndexedCard],
    scope_registry,
    args: argparse.Namespace,
) -> tuple[list[tuple[float, IndexedCard]], dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Apply Scope filtering, trust-tier weighting and the shared sort key."""
    ranked: list[tuple[float, IndexedCard]] = []
    scope_matches: dict[int, dict[str, Any]] = {}
    scope_conflicts: list[dict[str, Any]] = []
    for doc_id, score in raw_scores.items():
        card = eligible.get(doc_id)
        if card is None or score <= 0:
            continue
        if scope_registry is not None:
            applicability = scope_registry.compare(args.scope, card.metadata.get("scope"))
            scope_matches[doc_id] = applicability
            if applicability["state"] == "conflict":
                scope_conflicts.append({"path": card.path, "scope_match": applicability})
                continue
        tier = trust_tier(card.metadata)
        if tier == "unverified":
            score *= 0.8
        elif tier == "machine-confirmed":
            score *= 0.9
        ranked.append((score, card))
    ranked.sort(key=lambda item: (
        -item[0],
        0 if scope_registry is None or scope_matches[item[1].doc_id]["state"] == "match" else 1,
        item[1].path,
    ))
    return ranked, scope_matches, scope_conflicts


def text_query_scores(
    connection,
    index_metadata: dict[str, Any],
    eligible: dict[int, IndexedCard],
    scope_registry,
    args: argparse.Namespace,
    query_text: str,
) -> tuple[list[tuple[float, IndexedCard]], dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Rank one text query against the shared eligible set without applying the limit."""
    normalized_query = query_text.lower().strip()
    phrase_ids = phrase_matches(connection, normalized_query)
    tokenizer = index_tokenizer(index_metadata)
    raw_scores = posting_scores(
        connection,
        query_tokens(normalized_query, tokenizer=tokenizer, connection=connection),
        tokenizer=tokenizer,
    )
    for doc_id in phrase_ids:
        raw_scores[doc_id] = raw_scores.get(doc_id, 0.0) + 4.0
    return rank_scores(raw_scores, eligible, scope_registry, args)


def result_entry(
    rank: int,
    score: float,
    card: IndexedCard,
    root: Path,
    args: argparse.Namespace,
    scope_state: dict[str, Any] | None,
) -> dict[str, Any]:
    metadata = card.metadata
    result = {
        "rank": rank,
        "score": score,
        "match_basis": args.match,
        "path": card.path,
        "local_path": str(root / card.relative_path),
        "card_lines": card.card_lines,
        "card_sha256": card.card_sha256,
        "title": metadata.get("title"),
        "description": metadata.get("description"),
        "domain": card.domain,
        "technology": card.technology,
        "type": metadata.get("type"),
        "profile": card.profile,
        "status": metadata.get("status"),
        "trust_tier": trust_tier(metadata),
        "platforms": metadata.get("platforms"),
        "tags": metadata.get("tags"),
        "sources": metadata.get("sources", [])[:2],
        "created_at": metadata.get("created_at"),
        "updated_at": metadata.get("updated_at"),
    }
    for field in (
        "cann_versions",
        "aliases",
        "verified",
        "source_technology",
        "target_technology",
        "replaced_by",
        "scope",
    ):
        if field in metadata:
            result[field] = metadata[field]
    if scope_state is not None:
        result["scope_match"] = scope_state
    return result


def bilingual_rank_fusion(
    ranked_original: list[tuple[float, IndexedCard]],
    ranked_alt: list[tuple[float, IndexedCard]],
) -> list[dict[str, Any]]:
    """Interleave two full rankings by rank without summing raw scores.

    Positions alternate original-first (original #1, alt #1, original #2, ...);
    a card already taken keeps its earliest position and later legs skip it.
    Each entry records its per-leg rank and raw score for audit.
    """
    details: dict[int, dict[str, Any]] = {}
    for leg, ranked in (("original", ranked_original), ("alt", ranked_alt)):
        for position, (score, card) in enumerate(ranked, start=1):
            entry = details.setdefault(
                card.doc_id, {"card": card, "ranks": {}, "scores": {}}
            )
            entry["ranks"][leg] = position
            entry["scores"][leg] = score
    ordered: list[dict[str, Any]] = []
    included: set[int] = set()
    for position in range(max(len(ranked_original), len(ranked_alt))):
        for ranked in (ranked_original, ranked_alt):
            if position >= len(ranked):
                continue
            card = ranked[position][1]
            if card.doc_id in included:
                continue
            included.add(card.doc_id)
            ordered.append(details[card.doc_id])
    return ordered


def search_payload(
    root: Path,
    cards: list[IndexedCard],
    index_metadata: dict[str, Any],
    connection,
    args: argparse.Namespace,
    *,
    include_current_repository: bool,
    governance: tuple[dict[str, object], set[str]] | None = None,
) -> dict[str, Any]:
    eligible, mapped_task, scope_registry = search_candidates(
        root, cards, args, governance
    )
    normalized_query = args.query.lower().strip()
    if not normalized_query:
        raise ValueError("--query must not be empty")
    alt_query = getattr(args, "alt_query", None)
    bilingual = alt_query is not None
    if bilingual:
        normalized_alt = alt_query.lower().strip()
        if args.match != "text":
            raise ValueError(
                "--alt-query requires --match text; literal queries must not be rewritten"
            )
        if not normalized_alt:
            raise ValueError("--alt-query must not be empty")
        if normalized_alt == normalized_query:
            raise ValueError("--alt-query must differ from --query")

    scope_matches: dict[int, dict[str, Any]] = {}
    scope_conflicts: list[dict[str, Any]] = []
    results = []
    if bilingual:
        ranked_original, matches_original, conflicts_original = text_query_scores(
            connection, index_metadata, eligible, scope_registry, args, args.query
        )
        ranked_alt, matches_alt, conflicts_alt = text_query_scores(
            connection, index_metadata, eligible, scope_registry, args, alt_query
        )
        scope_matches = {**matches_original, **matches_alt}
        seen_conflicts = set()
        for conflict in sorted(
            conflicts_original + conflicts_alt, key=lambda item: item["path"]
        ):
            if conflict["path"] not in seen_conflicts:
                seen_conflicts.add(conflict["path"])
                scope_conflicts.append(conflict)
        fused = bilingual_rank_fusion(ranked_original, ranked_alt)[: args.limit]
        for rank, entry in enumerate(fused, start=1):
            card = entry["card"]
            best_leg = min(entry["ranks"], key=lambda leg: entry["ranks"][leg])
            result = result_entry(
                rank,
                round(entry["scores"][best_leg], 3),
                card,
                root,
                args,
                scope_matches.get(card.doc_id) if scope_registry is not None else None,
            )
            result["bilingual"] = {
                "original_rank": entry["ranks"].get("original"),
                "alt_rank": entry["ranks"].get("alt"),
                "score_leg": best_leg,
                "original_score": (
                    round(entry["scores"]["original"], 3)
                    if "original" in entry["scores"]
                    else None
                ),
                "alt_score": (
                    round(entry["scores"]["alt"], 3)
                    if "alt" in entry["scores"]
                    else None
                ),
            }
            results.append(result)
    else:
        if args.match == "literal":
            ranked, scope_matches, scope_conflicts = rank_scores(
                literal_scores(connection, normalized_query),
                eligible,
                scope_registry,
                args,
            )
        else:
            ranked, scope_matches, scope_conflicts = text_query_scores(
                connection, index_metadata, eligible, scope_registry, args, args.query
            )
        ranked = ranked[: args.limit]
        for rank, (score, card) in enumerate(ranked, start=1):
            results.append(
                result_entry(
                    rank,
                    round(score, 3),
                    card,
                    root,
                    args,
                    scope_matches.get(card.doc_id) if scope_registry is not None else None,
                )
            )

    request = request_payload(args, mapped_task)
    request_sha256 = canonical_json_sha256(request)
    provenance = index_provenance(
        index_metadata,
        root,
        include_current_repository=include_current_repository,
    )
    payload = {
        "schema_version": BILINGUAL_SEARCH_SCHEMA if bilingual else SEARCH_SCHEMA,
        "request_sha256": request_sha256,
        "request": request,
        "query": args.query,
        "match": args.match,
        "filters": request["filters"],
        "limit": args.limit,
        "count": len(results),
        "index": provenance,
        "results": results,
        "hits": results,
    }
    if bilingual:
        payload["alt_query"] = alt_query
        payload["fusion"] = {
            "method": "rank-interleave",
            "order": ["original", "alt"],
            "original_hits": len(ranked_original),
            "alt_hits": len(ranked_alt),
        }
    if scope_registry is not None:
        payload["scope_filter"] = {
            "enabled": True,
            "query_scope": args.scope,
            "excluded_count": len(scope_conflicts),
            "excluded": sorted(scope_conflicts, key=lambda item: item["path"]),
        }
    return payload


def search(
    root: Path,
    cards: list[IndexedCard],
    index_metadata: dict[str, Any],
    connection,
    args: argparse.Namespace,
) -> int:
    payload = search_payload(
        root,
        cards,
        index_metadata,
        connection,
        args,
        include_current_repository=bool(args.receipt),
    )
    request = payload["request"]
    request_sha256 = payload["request_sha256"]
    provenance = payload["index"]
    results = payload["results"]
    if args.receipt:
        receipt = {
            "schema_version": RECEIPT_SCHEMA,
            "knowledge_root": str(root),
            "knowledge_commit": provenance["query_repository_state"]["commit"],
            "knowledge_dirty": provenance["query_repository_state"]["dirty"],
            "request": request,
            "request_sha256": request_sha256,
            "index": provenance,
            "result": payload,
        }
        atomic_create_json(Path(args.receipt), receipt)
    if args.text:
        for hit in results:
            print(f"[{hit['rank']}] {local_markdown_link(hit['title'], hit['local_path'])}")
            print(f"  path: {hit['path']}")
            print(f"  local_path: {hit['local_path']} ({hit['card_lines']} lines)")
            print(f"  description: {hit['description']}")
            if "bilingual" in hit:
                print(
                    "  bilingual: "
                    f"original rank {hit['bilingual']['original_rank']}, "
                    f"alt rank {hit['bilingual']['alt_rank']}"
                )
            if "scope_match" in hit:
                print(f"  scope_match: {hit['scope_match']['state']}")
                if hit["scope_match"]["state"] == "unknown":
                    print("  适用性待确认: " + json.dumps(hit["scope_match"], ensure_ascii=False))
        if not results:
            print("no matches")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    result = QueryArgumentParser(
        prog="knowledge_query",
        allow_abbrev=False,
        description=__doc__,
        epilog="Global root option accepted anywhere: --knowledge-root PATH.",
    )
    result.add_argument("--knowledge-root", help=argparse.SUPPRESS)
    commands = result.add_subparsers(
        dest="command", required=True, parser_class=QueryArgumentParser
    )
    discover_cmd = commands.add_parser("discover", allow_abbrev=False)
    discover_cmd.add_argument("--json", action="store_true")
    search_cmd = commands.add_parser("search", allow_abbrev=False)
    search_cmd.add_argument("--query", required=True)
    search_cmd.add_argument("--decision")
    search_cmd.add_argument("--domain")
    search_cmd.add_argument("--technology")
    search_cmd.add_argument("--type", dest="card_type")
    search_cmd.add_argument("--task")
    search_cmd.add_argument("--tag", action="append", default=[])
    search_cmd.add_argument(
        "--platform",
        action="append",
        default=[],
        help=(
            "Registry platform ID (e.g. a2, a3, 950, 910, 310p, 310b, agnostic); "
            "defaults to CANNBOT_KNOWLEDGE_PLATFORM when configured"
        ),
    )
    search_cmd.add_argument(
        "--all-platforms", action="store_true",
        help="Runtime-only candidate search; requires --domain runtime and no explicit or project default platform",
    )
    search_cmd.add_argument("--include-unlocated", action="store_true")
    search_cmd.add_argument("--include-shared", action="store_true")
    search_cmd.add_argument("--source-technology")
    search_cmd.add_argument("--target-technology")
    scope_input = search_cmd.add_mutually_exclusive_group()
    scope_input.add_argument("--scope-json", help="Explicit confirmed Scope as JSON/YAML; unknown applicability is retained")
    scope_input.add_argument("--scope-file", help="Read explicit confirmed query Scope from a JSON/YAML file")
    search_cmd.add_argument(
        "--status",
        choices=SEARCH_STATUSES,
        default="stable",
    )
    search_cmd.add_argument("--match", choices=SEARCH_MATCHES, default="text")
    search_cmd.add_argument(
        "--alt-query",
        help=(
            "Optional alternate-language query for bilingual dual search; requires "
            "--match text, shares all filters and Scope, interleaves per-leg ranks"
        ),
    )
    search_cmd.add_argument("-k", "--k", "--limit", dest="limit", type=int, default=10)
    output = search_cmd.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="JSON is the default")
    output.add_argument("--text", action="store_true")
    search_cmd.add_argument("--receipt")
    return result


def main(argv: list[str] | None = None) -> int:
    connection = None
    try:
        cleaned, explicit = extract_knowledge_root(sys.argv[1:] if argv is None else argv)
        args = build_parser().parse_args(cleaned)
        if getattr(args, "limit", 1) < 1:
            raise ValueError("--limit must be greater than zero")
        apply_default_platform(args)
        root = resolve_root(explicit, __file__)
        connection, index_metadata = open_index(
            root,
            full=bool(getattr(args, "receipt", None)),
        )
        cards = load_cards(connection)
        if args.command == "discover":
            return discover(root, cards, index_metadata, args)
        return search(root, cards, index_metadata, connection, args)
    except (OSError, ValueError, yaml.YAMLError, sqlite3.Error) as exc:
        error = json.dumps(
            {"error": {"type": exc.__class__.__name__, "message": str(exc)}},
            ensure_ascii=False,
        )
        print(error)
        print(error, file=sys.stderr)
        return 2
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
