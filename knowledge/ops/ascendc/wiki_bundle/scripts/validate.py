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

"""Validate wiki cards: format, controlled metadata and content-quality gates.

The format gates keep cards parseable and searchable. The quality gates reject
the patterns that make a card useless for routing: template summaries and
trigger lists, upstream process vocabulary, tags without evidence in the text,
near-duplicate summaries and cards that never link to their neighbours.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from wiki_frontmatter import FrontmatterError, parse_frontmatter  # noqa: E402
from wiki_model import (  # noqa: E402
    MODULE_ROOT,
    SECTIONS,
    SHIPPED_ROOT,
    WikiError,
    card_files,
    category_map,
    load_config,
    parse_card,
    scan_cards,
)

SOURCES_SECTION = SECTIONS[-1]

ALLOWED_FIELDS = {"title", "summary", "use_when", "platforms", "exec_model", "scope", "tags", "status", "sources"}
SOURCE_PATTERN = re.compile(r"([a-z0-9][a-z0-9-]*)@([0-9a-f]{40}|[0-9a-f]{64}):[^\s]+")
USER_SOURCE = re.compile(r"(evaluate|session|manual):[^\s]+")
URL = re.compile(r"https?://[^\s]+")
ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_.+-]*")
CJK_RUN = re.compile(r"[一-鿿]+")
PLATFORM_NAMES = {
    "950": [r"950", r"3510", r"arch35", r"(?<![a-z0-9])a5(?![a-z0-9])", r"dav[-_]c310"],
    "a2": [r"910b[0-9]?", r"(?<![a-z0-9])a2(?![a-z0-9])", r"2201", r"arch22", r"dav[-_](?:2201|c220)"],
    "a3": [r"910_93", r"(?<![a-z0-9])a3(?![a-z0-9])", r"910c"],
    "310p": [r"310p", r"dav[-_]m200", r"(?<!\d)2002(?!\d)"],
    "310b": [r"310b", r"dav[-_]m300", r"(?<!\d)3002(?!\d)"],
    "910": [r"(?<!\d)910(?!b|_|\d|c)"],
}


def tokens(text):
    result = set()
    for word in ASCII_WORD.findall(str(text or "").casefold()):
        if len(word) >= 2:
            result.add(word)
    for run in CJK_RUN.findall(str(text or "")):
        if len(run) >= 2:
            result.update(first + second for first, second in zip(run, run[1:]))
        else:
            result.add(run)
    return result


def containment(left, right):
    """How much of the smaller token set is contained in the larger one."""
    a, b = tokens(left), tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _nonempty_list(value):
    return _list(value) and len(value) > 0 and all(item.strip() for item in value)


def check_metadata(card, rel, config, source, limits, text):
    meta, errors, warnings = card["_meta"], [], []
    missing = ALLOWED_FIELDS - meta.keys()
    extra = meta.keys() - ALLOWED_FIELDS
    if missing:
        errors.append(f"{rel}: missing frontmatter fields: {', '.join(sorted(missing))}")
    if extra:
        errors.append(f"{rel}: unknown frontmatter fields: {', '.join(sorted(extra))}")

    title = meta.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append(f"{rel}: title must be a non-empty string")
    elif not limits.get("min_title_chars", 8) <= len(title) <= limits.get("max_title_chars", 70):
        errors.append(
            f"{rel}: title must be {limits.get('min_title_chars', 8)}..{limits.get('max_title_chars', 70)} characters"
        )
    # The generated index prints titles and triggers as link text; '](' inside them would render as a link.
    if isinstance(title, str) and "](" in title:
        errors.append(f"{rel}: title contains '](' and would render as a link in the index")

    summary = meta.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        errors.append(f"{rel}: summary must be a non-empty string")
    else:
        if not limits.get("min_summary_chars", 50) <= len(summary) <= limits.get("max_summary_chars", 240):
            errors.append(
                f"{rel}: summary must be {limits.get('min_summary_chars', 50)}.."
                f"{limits.get('max_summary_chars', 240)} characters"
            )
        for prefix in config.get("summary_prefix_stoplist") or []:
            if prefix in summary[:24]:
                errors.append(f"{rel}: summary starts with a boilerplate prefix {prefix!r}; state the trigger directly")
                break
        if summary.rstrip().endswith(("…", "...")):
            errors.append(f"{rel}: summary ends with an ellipsis; finish the sentence")

    use_when = meta.get("use_when")
    if not _nonempty_list(use_when):
        errors.append(f"{rel}: use_when must be a non-empty list of strings")
        use_when = []
    if not limits.get("min_use_when", 2) <= len(use_when) <= limits.get("max_use_when", 4):
        errors.append(f"{rel}: use_when needs {limits.get('min_use_when', 2)}..{limits.get('max_use_when', 4)} items")
    for item in use_when:
        if not limits.get("min_use_when_chars", 6) <= len(item) <= limits.get("max_use_when_chars", 110):
            errors.append(
                f"{rel}: use_when item must be {limits.get('min_use_when_chars', 6)}.."
                f"{limits.get('max_use_when_chars', 110)} characters: {item[:40]!r}"
            )
        if any(pattern in item for pattern in config.get("template_patterns") or []):
            errors.append(f"{rel}: use_when item is a template phrase, not a trigger signal: {item[:40]!r}")
        if "](" in item:
            errors.append(f"{rel}: use_when item contains '](' and would render as a link in the index: {item[:40]!r}")
        if isinstance(summary, str) and containment(item, summary) >= limits.get("use_when_overlap", 0.5):
            errors.append(f"{rel}: use_when item restates the summary; write a concrete signal instead: {item[:40]!r}")
        if isinstance(title, str) and containment(item, title) >= limits.get("use_when_overlap", 0.5):
            errors.append(f"{rel}: use_when item restates the title; write a concrete signal instead: {item[:40]!r}")

    platforms = meta.get("platforms")
    allowed_platforms = set(config.get("platforms") or [])
    if not _nonempty_list(platforms):
        errors.append(f"{rel}: platforms must be a non-empty list")
        platforms = []
    else:
        unknown = sorted(set(platforms) - allowed_platforms)
        if unknown:
            errors.append(f"{rel}: unknown platforms: {', '.join(unknown)}")
        if len(platforms) != len(set(platforms)):
            errors.append(f"{rel}: duplicate platforms")
        if len(set(platforms)) == 1 and platforms[0] != "agnostic":
            names = PLATFORM_NAMES.get(platforms[0], [re.escape(platforms[0])])
            if not any(re.search(name, text, re.IGNORECASE) for name in names):
                errors.append(
                    f"{rel}: platforms lists only {platforms[0]!r} but the card never names that platform; "
                    "state where it was verified in 适用条件 or widen platforms to where it applies"
                )

    exec_model = meta.get("exec_model")
    allowed_models = set((config.get("exec_models") or {}).keys())
    if not _list(exec_model):
        errors.append(f"{rel}: exec_model must be a list (use [] for host or toolchain only cards)")
    else:
        unknown = sorted(set(exec_model) - allowed_models)
        if unknown:
            errors.append(f"{rel}: unknown exec_model values: {', '.join(unknown)}")
        if len(exec_model) != len(set(exec_model)):
            errors.append(f"{rel}: duplicate exec_model values")

    scope = meta.get("scope")
    allowed_scopes = set((config.get("scopes") or {}).keys())
    if not _nonempty_list(scope):
        errors.append(f"{rel}: scope must be a non-empty list")
    else:
        unknown = sorted(set(scope) - allowed_scopes)
        if unknown:
            errors.append(f"{rel}: unknown scope values: {', '.join(unknown)}")
        if len(scope) != len(set(scope)):
            errors.append(f"{rel}: duplicate scope values")

    tags = meta.get("tags")
    facets = set(config.get("tag_facets") or [])
    values = config.get("tag_values") or {}
    rules = config.get("tag_rules") or {}
    if not _nonempty_list(tags):
        errors.append(f"{rel}: tags must be a non-empty list")
        tags = []
    else:
        if not limits.get("min_tags", 3) <= len(tags) <= limits.get("max_tags", 12):
            errors.append(f"{rel}: tags count must be {limits.get('min_tags', 3)}..{limits.get('max_tags', 12)}")
        if len(tags) != len(set(tags)):
            errors.append(f"{rel}: duplicate tags")
        per_facet = {}
        for tag in tags:
            match = re.fullmatch(r"([a-z0-9-]+)/([A-Za-z0-9][A-Za-z0-9_.-]*)", tag)
            if match is None:
                errors.append(f"{rel}: invalid tag {tag!r}; expected facet/value")
                continue
            facet, value = match.group(1), match.group(2)
            per_facet.setdefault(facet, []).append(value)
            if facet in ("api", "error"):
                if value not in text:
                    errors.append(f"{rel}: {facet} tag {tag!r} has no evidence in the card text")
                continue
            if facet == "tool":
                tools = values.get("tool") or {}
                if value not in tools:
                    errors.append(f"{rel}: unknown tool tag value {value!r}")
                elif not any(str(alias).casefold() in text.casefold() for alias in tools[value]):
                    errors.append(f"{rel}: tool tag {tag!r} has no evidence in the card text")
                continue
            if facet not in facets:
                errors.append(f"{rel}: unknown tag facet {facet!r}")
                continue
            if value not in values.get(facet, []):
                errors.append(f"{rel}: unknown {facet} tag value {value!r}")
        for facet, (low, high) in rules.items():
            count = len(per_facet.get(facet, []))
            if not low <= count <= high:
                errors.append(f"{rel}: needs {low}..{high} {facet}/* tags, found {count}")
        if card.get("category") == "debugging" and not per_facet.get("symptom"):
            errors.append(f"{rel}: debugging cards need a symptom/* tag")

    statuses = set(config.get("statuses") or [])
    status = meta.get("status")
    if status not in statuses:
        errors.append(f"{rel}: invalid status {status!r}")
    elif source == "shipped" and status != "stable":
        errors.append(f"{rel}: shipped cards must have status stable")

    sources = meta.get("sources")
    if not _nonempty_list(sources):
        errors.append(f"{rel}: sources must be a non-empty list")
        sources = []
    else:
        for item in sources:
            if URL.fullmatch(item) or SOURCE_PATTERN.fullmatch(item):
                continue
            if source == "user" and USER_SOURCE.fullmatch(item):
                continue
            errors.append(f"{rel}: invalid source reference {item!r}")
        tail = card["_plain"].get(SECTIONS[-1], "")
        for item in sources:
            name = item.rsplit("/", 1)[-1].rstrip(")") if "/" in item else item
            if name and name not in tail:
                errors.append(f"{rel}: 来源与关联 does not list source {item}")
    return errors, warnings


def shipped_ids():
    """Ids of the shipped cards, for ``shipped:<id>`` links in user-level wikis."""
    try:
        return frozenset(rel[:-3] for _, rel in card_files(SHIPPED_ROOT))
    except OSError:
        return frozenset()


def check_body(card, config, limits, *, single=False, source="user"):
    rel = card["path"]
    errors, warnings = [], []
    headings = card["headings"]
    if headings != list(SECTIONS):
        errors.append(f"{rel}: level-2 headings must be exactly {list(SECTIONS)}; found {headings}")
    minimum = config.get("min_prose_chars") or {}
    for name, count in minimum.items():
        written = len("".join(card["_lines"].get(name, [])).strip())
        if written < count:
            errors.append(f"{rel}: section {name} has only {written} characters; needs {count}")
    if not limits.get("min_card_lines", 25) <= card["lines"] <= limits.get("max_card_lines", 200):
        errors.append(
            f"{rel}: card must be {limits.get('min_card_lines', 25)}..{limits.get('max_card_lines', 200)} lines "
            f"({card['lines']})"
        )
    if card["size_bytes"] > limits.get("max_card_bytes", 14000):
        errors.append(f"{rel}: card exceeds {limits.get('max_card_bytes', 14000)} bytes")
    prose = "\n".join((card["title"], card["summary"], " ".join(card["use_when"]), card["_prose"]))
    for pattern in config.get("banned_patterns") or []:
        if pattern in prose:
            errors.append(f"{rel}: banned process vocabulary {pattern!r}")
    for pattern in config.get("banned_regexes") or []:
        if re.search(pattern, card["_body"]) or re.search(pattern, "\n".join((card["title"], card["summary"]))):
            errors.append(f"{rel}: matches banned pattern {pattern!r}")
    targets = {other["id"] for other in (card.get("_all_ids") or [])}
    known_shipped = None
    for linked in card["_link_problems"]:
        errors.append(linked)
    for linked in card["related"]:
        if not linked.startswith("shipped:"):
            if linked not in targets:
                (warnings if single else errors).append(f"{rel}: link to unknown card {linked}")
            continue
        if source != "user":
            errors.append(f"{rel}: shipped:<id> links are only valid in user-level wikis")
            continue
        if known_shipped is None:
            known_shipped = shipped_ids()
        if not known_shipped:
            warnings.append(f"{rel}: cannot verify {linked}; shipped wikis are not readable from this checkout")
        else:
            shipped_prefix_len = len("shipped:")
            shipped_name = linked[shipped_prefix_len:]
            if shipped_name not in known_shipped:
                errors.append(f"{rel}: link to unknown shipped card {shipped_name}")
    card_low = (limits.get("card_count") or [0])[0]
    if not card["related"]:
        # A mature shipped corpus always has neighbours to point at; a sparse/incremental or personal root may not.
        (errors if source == "shipped" and not single and card_low > 0 else warnings).append(
            f"{rel}: no link to a related card"
        )
    return errors, warnings


def load_topic_families(topics_path):
    """Return ({card_id: {family, ...}}, {family, ...}) from topics/families.json if available."""
    if topics_path is None or not Path(topics_path).is_file():
        return None, None
    data = json.loads(Path(topics_path).read_text(encoding="utf-8"))
    families = data.get("families") or {}
    card_to_families = {}
    for fam, entries in families.items():
        for entry in entries or []:
            cid = entry.get("card_id")
            if cid:
                card_to_families.setdefault(cid, set()).add(fam)
    return card_to_families, set(families.keys())


def check_filename(card, rel, config, source, *, topic_card_families=None, known_families=None):
    """Enforce declarative N1-N7 wiki card path and filename naming rules."""
    rules = config.get("card_naming") or {}
    if not rules:
        return [], []
    errors, warnings = [], []
    parts = rel.split("/")
    filename = parts[-1]
    stem = filename[:-3] if filename.endswith(".md") else filename
    category = card.get("category") or parts[0]
    subcategory = card.get("subcategory")

    # N1: Shipped cards must live inside a registered subcategory (<category>/<subcategory>/<stem>.md)
    if source == "shipped" and rules.get("require_subcategory_for_shipped", True) and len(parts) != 3:
        errors.append(
            f"{rel}: [N1] shipped card must use <category>/<subcategory>/<slug>.md (3-level path)"
        )

    # N2: Strictly lowercase ASCII kebab-case, letter-leading, bounded length & segment count
    stem_regex = rules.get("stem_regex")
    if stem_regex and not re.fullmatch(stem_regex, stem):
        errors.append(
            f"{rel}: [N2] filename stem {stem!r} must match {stem_regex!r} "
            "(lowercase ASCII kebab-case, starting with a letter, 2..5 segments)"
        )
    min_chars = rules.get("min_stem_chars", 8)
    max_chars = rules.get("max_stem_chars", 44)
    if not (min_chars <= len(stem) <= max_chars):
        errors.append(
            f"{rel}: [N2] filename stem {stem!r} length {len(stem)} outside allowed {min_chars}..{max_chars}"
        )
    segments = [seg for seg in stem.split("-") if seg]
    min_segs = rules.get("min_segments", 2)
    max_segs = rules.get("max_segments", 5)
    if not (min_segs <= len(segments) <= max_segs):
        errors.append(
            f"{rel}: [N2] filename stem {stem!r} has {len(segments)} segments; expected {min_segs}..{max_segs}"
        )

    # N7 (intra-stem): Disallow duplicate tokens inside a single filename
    seen_segs = set()
    for seg in segments:
        if seg in seen_segs:
            errors.append(f"{rel}: [N7] filename stem {stem!r} repeats segment {seg!r}")
        seen_segs.add(seg)

    # N3: Disallow sentence connectors, prepositions, articles, and vague filler nouns
    forbidden_words = set(rules.get("forbidden_words") or [])
    for seg in segments:
        if seg in forbidden_words:
            errors.append(
                f"{rel}: [N3] filename stem {stem!r} contains forbidden stopword/filler {seg!r}; "
                "use concise subject-focus keywords"
            )

    # N4: Disallow repeating the card's own category or subcategory vocabulary in the filename
    cat_banned = set((rules.get("category_banned_words") or {}).get(category) or [])
    sub_key = f"{category}/{subcategory}" if subcategory else ""
    sub_banned = set((rules.get("subcategory_banned_words") or {}).get(sub_key) or [])
    for seg in segments:
        if seg in cat_banned:
            errors.append(
                f"{rel}: [N4] filename stem {stem!r} repeats category word {seg!r} (already in {category}/)"
            )
        elif seg in sub_banned:
            errors.append(
                f"{rel}: [N4] filename stem {stem!r} repeats subcategory word {seg!r} (already in {sub_key}/)"
            )

    # N5: Ban non-canonical platform aliases everywhere; canonical platform codes allowed only in migration/
    banned_aliases = set(rules.get("banned_platform_aliases") or [])
    canonical_platforms = {p for p in (config.get("platforms") or []) if p != "agnostic"}
    allowed_plat_cats = set(rules.get("canonical_platforms_allowed_categories") or ["migration"])
    for seg in segments:
        if seg in banned_aliases:
            errors.append(
                f"{rel}: [N5] filename stem {stem!r} embeds non-canonical platform alias {seg!r}; "
                "record platform scope in frontmatter 'platforms:' instead"
            )
        elif seg in canonical_platforms and category not in allowed_plat_cats:
            errors.append(
                f"{rel}: [N5] filename stem {stem!r} embeds platform code {seg!r} outside {sorted(allowed_plat_cats)}; "
                "record platform scope in frontmatter 'platforms:' instead"
            )

    # N6: Controlled semantic prefixes (err-<code>-, op-<family>-, plat-/diff-)
    err_prefix = rules.get("error_prefix", "err")
    err_code_re = re.compile(rules.get("error_code_regex", r"^(?:\d{4,8}|e[a-z]?\d{3,6})$"))
    err_cats = set(rules.get("error_prefix_categories") or ["debugging"])
    err_exempt_subs = set(rules.get("error_prefix_exempt_subcategories") or ["diagnosis-methods"])
    tags = card.get("tags") or []
    structured_err_codes = []
    for tag in tags:
        if isinstance(tag, str) and tag.startswith("error/"):
            code_raw = tag.split("/", 1)[1]
            code_norm = re.sub(r"[^a-z0-9]+", "", code_raw.casefold())
            if err_code_re.fullmatch(code_norm):
                structured_err_codes.append(code_norm)

    if category in err_cats and subcategory not in err_exempt_subs and structured_err_codes:
        expected_prefixes = [f"{err_prefix}-{code}-" for code in structured_err_codes]
        if not any(stem.startswith(pref) for pref in expected_prefixes):
            errors.append(
                f"{rel}: [N6] debugging card with error tag(s) {structured_err_codes} must start filename with "
                f"{' or '.join(repr(p) for p in expected_prefixes)}"
            )
    if segments and segments[0] == err_prefix:
        if category not in err_cats:
            errors.append(f"{rel}: [N6] '{err_prefix}-' filename prefix is only valid under {sorted(err_cats)}")
        elif len(segments) < 3 or not err_code_re.fullmatch(segments[1]):
            errors.append(f"{rel}: [N6] '{err_prefix}-' prefix must be followed by a structured error code and subject")
        elif segments[1] not in structured_err_codes:
            errors.append(
                f"{rel}: [N6] filename prefix '{err_prefix}-{segments[1]}-' has no matching error/{segments[1]} tag"
            )

    fam_prefix = rules.get("family_prefix", "op")
    card_id = card["id"]
    if topic_card_families is not None:
        assigned_families = topic_card_families.get(card_id) or set()
        if assigned_families:
            expected = [f"{fam_prefix}-{fam}-" for fam in sorted(assigned_families)]
            if not any(stem.startswith(pref) for pref in expected):
                errors.append(
                    f"{rel}: [N6] operator-family topic card for {sorted(assigned_families)} must start filename with "
                    f"{' or '.join(repr(p) for p in expected)}"
                )
        if segments and segments[0] == fam_prefix:
            matched_fam = [fam for fam in (known_families or set()) if stem.startswith(f"{fam_prefix}-{fam}-")]
            if not matched_fam:
                errors.append(
                    f"{rel}: [N6] '{fam_prefix}-' filename prefix does not match any family registered in topics/families.json"
                )
            elif card_id not in topic_card_families:
                errors.append(
                    f"{rel}: [N6] '{fam_prefix}-' prefixed card {card_id!r} must be registered in topics/families.json"
                )

    mig_prefixes = set(rules.get("migration_prefixes") or ["plat", "diff"])
    if segments and segments[0] in mig_prefixes:
        if category not in allowed_plat_cats:
            errors.append(
                f"{rel}: [N6] '{segments[0]}-' filename prefix is only valid under {sorted(allowed_plat_cats)}"
            )
        elif segments[0] == "plat":
            if len(segments) < 3 or segments[1] not in canonical_platforms:
                errors.append(
                    f"{rel}: [N6] 'plat-' prefix must be followed by a canonical platform {sorted(canonical_platforms)}"
                )
        elif segments[0] == "diff":
            if (
                len(segments) < 4
                or segments[1] not in canonical_platforms
                or segments[2] not in canonical_platforms
                or segments[1] == segments[2]
            ):
                errors.append(
                    f"{rel}: [N6] 'diff-' prefix must use two distinct canonical platforms: diff-<from>-<to>-<focus>"
                )

    return errors, warnings


def check_card(card, config, source, root, *, single=False, topic_card_families=None, known_families=None):
    rel = card["path"]
    limits = config.get("limits") or {}
    text = "\n".join((card["title"], card["summary"], " ".join(card["use_when"]), card["_body"]))
    name_errors, name_warnings = check_filename(
        card, rel, config, source, topic_card_families=topic_card_families, known_families=known_families
    )
    errors, warnings = check_metadata(card, rel, config, source, limits, text)
    more_errors, more_warnings = check_body(card, config, limits, single=single, source=source)
    return name_errors + errors + more_errors, name_warnings + warnings + more_warnings


def check_corpus(cards, config, source):
    errors, warnings = [], []
    limits = config.get("limits") or {}
    # N7: Enforce global filename stem uniqueness across all categories/subcategories
    stems = {}
    for card in cards:
        stem = Path(card["path"]).stem.casefold()
        if stem in stems:
            errors.append(f"{card['path']}: [N7] duplicate filename stem {stem!r} also used by {stems[stem]}")
        stems.setdefault(stem, card["path"])
    if source != "shipped":
        return sorted(set(errors)), sorted(set(warnings))
    card_low, card_high = limits.get("card_count", [0, 10**9])
    if not card_low <= len(cards) <= card_high:
        errors.append(f"corpus has {len(cards)} cards; expected {card_low}..{card_high}")
    cat_low, cat_high = limits.get("category_count", [0, 10**9])
    per_category = {}
    for card in cards:
        per_category[card["category"]] = per_category.get(card["category"], 0) + 1
    for name, count in sorted(per_category.items()):
        if not cat_low <= count <= cat_high:
            errors.append(f"category {name} has {count} cards; expected {cat_low}..{cat_high}")
    for row in config.get("categories") or []:
        if row["id"] not in per_category:
            if cat_low > 0:
                errors.append(f"category {row['id']} has no cards")
        for child in row.get("subcategories") or []:
            if card_low > 0 and not any(
                card["category"] == row["id"] and card["subcategory"] == child["id"] for card in cards
            ):
                warnings.append(f"subcategory {row['id']}/{child['id']} has no cards")
    share_limit = limits.get("max_tag_share", 0.5)
    min_share_cards = limits.get("min_tag_share_cards", 10)
    usage = {}
    for card in cards:
        for tag in card["tags"]:
            usage[tag] = usage.get(tag, 0) + 1
    if len(cards) >= min_share_cards:
        for tag, count in sorted(usage.items()):
            if count / len(cards) > share_limit:
                errors.append(
                    f"tag {tag} is on {count}/{len(cards)} cards and cannot discriminate; drop it or split the topic"
                )
    if card_low > 0:
        for facet, values in (config.get("tag_values") or {}).items():
            if facet == "tool":
                continue
            known = {f"{facet}/{value}" for value in values}
            for tag in sorted(known - set(usage)):
                warnings.append(f"vocabulary tag {tag} is not used by any card")
    summaries = [(card["path"], tokens(card["summary"])) for card in cards if card["summary"]]
    threshold = limits.get("summary_overlap", 0.75)
    for index, (path_a, a) in enumerate(summaries):
        next_index = index + 1
        for path_b, b in summaries[next_index:]:
            union = len(a | b)
            if union and len(a & b) / union >= threshold:
                errors.append(f"near-duplicate summaries: {path_a} and {path_b}")
    titles = {}
    for card in cards:
        key = card["title"].casefold()
        if key in titles:
            errors.append(f"{card['path']}: duplicate title also used by {titles[key]}")
        titles.setdefault(key, card["path"])
    return sorted(set(errors)), sorted(set(warnings))


def _resolve_topics_path(root, topics_path):
    if topics_path is not None:
        return Path(topics_path).expanduser().resolve()
    default_topics = MODULE_ROOT / "topics" / "families.json"
    if Path(root).resolve() == SHIPPED_ROOT.resolve() and default_topics.is_file():
        return default_topics
    return None


def validate_card_file(path, root, source=None, topics_path=None):
    """Validate one card; links to cards that do not exist yet are reported as warnings."""
    root = Path(root).resolve()
    path = Path(path).resolve()
    try:
        config = load_config(root)
    except WikiError as error:
        return [str(error)], []
    source = source or ("shipped" if root == SHIPPED_ROOT.resolve() else "user")
    rel = path.relative_to(root).as_posix()
    parts = rel.split("/")
    known = category_map(config)
    problems = []
    if parts[0] not in known:
        problems.append(f"{rel}: unknown category {parts[0]!r}")
    elif len(parts) == 3 and parts[1] not in known[parts[0]]:
        problems.append(f"{rel}: unknown subcategory {parts[1]!r} in {parts[0]}")
    try:
        card = parse_card(path, root, rel)
    except (OSError, FrontmatterError) as error:
        return problems + [f"{rel}: {error}"], []
    card["category"] = parts[0]
    card["subcategory"] = parts[1] if len(parts) == 3 else None
    others, _ = scan_cards(root, config, strict=False)
    card["_all_ids"] = [{"id": other["id"]} for other in others if other["id"] != card["id"]]
    topic_card_families, known_families = load_topic_families(_resolve_topics_path(root, topics_path))
    errors, warnings = check_card(
        card,
        config,
        source,
        root,
        single=True,
        topic_card_families=topic_card_families,
        known_families=known_families,
    )
    return problems + errors, warnings


def validate_root(root, *, source=None, check_index=True, topics_path=None):
    root = Path(root).resolve()
    try:
        config = load_config(root)
    except WikiError as error:
        return [str(error)], []
    source = source or ("shipped" if root == SHIPPED_ROOT.resolve() else "user")
    cards, errors = scan_cards(root, config, strict=False)
    warnings = []
    all_ids = [{"id": card["id"]} for card in cards]
    topic_card_families, known_families = load_topic_families(_resolve_topics_path(root, topics_path))
    for card in cards:
        card["_all_ids"] = all_ids
        card_errors, card_warnings = check_card(
            card,
            config,
            source,
            root,
            topic_card_families=topic_card_families,
            known_families=known_families,
        )
        errors.extend(card_errors)
        warnings.extend(card_warnings)
    corpus_errors, corpus_warnings = check_corpus(cards, config, source)
    errors.extend(corpus_errors)
    warnings.extend(corpus_warnings)
    if check_index:
        from build_index import check_expected, expected_files  # imported here to avoid a module cycle

        try:
            errors.extend(check_expected(root, expected_files(root, source=source)[0]))
        except WikiError as error:
            errors.append(str(error))
    return sorted(set(errors)), sorted(set(warnings))


def report(errors, warnings, stream=sys.stderr):
    for warning in warnings:
        print(f"warning: {warning}", file=stream)
    for error in errors:
        print(error, file=stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=SHIPPED_ROOT)
    parser.add_argument("--source", choices=("shipped", "user"), default=None)
    parser.add_argument("--topics", type=Path, default=None, help="optional topics/families.json for op-<family>- prefix checks")
    parser.add_argument("--skip-index", action="store_true")
    parser.add_argument("--card", type=Path, help="validate a single card; missing link targets become warnings")
    parser.add_argument("--warnings", action="store_true", help="fail on warnings as well")
    args = parser.parse_args(argv)
    if args.card is not None:
        errors, warnings = validate_card_file(args.card, args.root, args.source, topics_path=args.topics)
    else:
        root = args.root.expanduser().resolve()
        if not root.is_dir():
            parser.error(f"wiki root is not a directory: {root}")
        errors, warnings = validate_root(
            root, source=args.source, check_index=not args.skip_index, topics_path=args.topics
        )
    report(errors, warnings)
    if errors or (args.warnings and warnings):
        return 1
    target = args.card if args.card is not None else args.root
    print(f"wiki validation passed: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
