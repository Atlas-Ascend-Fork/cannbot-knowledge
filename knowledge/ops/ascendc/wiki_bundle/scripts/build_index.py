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

"""Generate the navigation pages and catalog.json for shipped or user wikis.

The builder only uses the Python standard library. It is a development and
user-side write tool: ``--write`` validates the whole root first and refuses to
write an index for a root that fails validation. The query script only reads
the generated files.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from validate import report, validate_root  # noqa: E402
from wiki_model import (  # noqa: E402
    GENERATED_MARKER,
    SHIPPED_ROOT,
    WikiError,
    category_map,
    content_fingerprint,
    load_config,
    scan_cards,
)

CARD_FIELDS = (
    "id",
    "path",
    "title",
    "summary",
    "body_preview",
    "use_when",
    "category",
    "subcategory",
    "platforms",
    "exec_model",
    "scope",
    "tags",
    "status",
    "sources",
    "related",
    "identifiers",
    "lines",
    "size_bytes",
    "sha256",
)


def group_cards(cards, config):
    """Group cards by configured category and subcategory, keeping configured order."""
    known = category_map(config)
    rows = {row["id"]: row for row in config["categories"]}
    grouped = []
    for name in [row["id"] for row in config["categories"]] + sorted({card["category"] for card in cards} - set(rows)):
        selected = [card for card in cards if card["category"] == name]
        meta = rows.get(name) or {"id": name, "title": name, "summary": f"{name} 相关卡片"}
        children = []
        for sub in [child["id"] for child in meta.get("subcategories") or []] + sorted(
            {card["subcategory"] for card in selected if card["subcategory"]} - set(known.get(name) or {})
        ):
            child_meta = (known.get(name) or {}).get(sub) or {
                "id": sub,
                "title": sub,
                "summary": f"{name} / {sub} 相关卡片",
            }
            children.append(
                {
                    "id": sub,
                    "title": child_meta.get("title") or sub,
                    "summary": child_meta.get("summary") or "",
                    "path": f"{name}/{sub}/index.md",
                    "count": sum(1 for card in selected if card["subcategory"] == sub),
                    "cards": [card for card in selected if card["subcategory"] == sub],
                }
            )
        grouped.append(
            {
                "id": name,
                "title": meta.get("title") or name,
                "summary": meta.get("summary") or "",
                "path": f"{name}/index.md",
                "count": len(selected),
                "cards": [card for card in selected if not card["subcategory"]],
                "children": children,
            }
        )
    return grouped


def _card_line(card, prefix=""):
    """A leaf entry: the title states the problem, the triggers say when the card applies."""
    platforms = "/".join(card["platforms"]) or "agnostic"
    return f"- [{card['title']}]({prefix}{Path(card['path']).name})｜{platforms}｜触发：{'；'.join(card['use_when'])}"


def render_indexes(cards, config, source):
    """Two generated levels: a root routing table down to subcategories, and one listing per subcategory."""
    # Only groups that hold cards get a page; an empty category would be a dead link in the root index.
    grouped = [
        dict(row, children=[child for child in row["children"] if child["count"] > 0])
        for row in group_cards(cards, config)
        if row["count"] > 0
    ]
    shipped = source == "shipped"
    title = config.get("title") if shipped else config.get("title", "用户级 Ascend Harness wikis")
    intro = (
        config.get("description")
        if shipped
        else "用户个人维护的知识卡，格式与随包 wikis 相同；查询时与随包 wikis 一起检索，冲突处以随包 wikis 为准。"
    )
    lines = [
        GENERATED_MARKER,
        "",
        f"# {title}",
        "",
        intro,
        "",
        "先在这张路由表里按手头的情形选子分类，再读该子分类的索引，从卡片清单里挑出对得上的 1 到 3 张，最后打开完整卡片。"
        "索引只用于导航，结论以正文和来源为准。",
        "",
        "| 分类 | 解决什么问题 | 子分类 | 收录什么 | 卡片 |",
        "| --- | --- | --- | --- | ---: |",
    ]
    loose = []
    for row in grouped:
        first = True
        for child in row["children"]:
            lines.append(
                f"| {row['title'] if first else ''} | {row['summary'] if first else ''} | "
                f"[{row['id']}/{child['id']}]({child['path']}) | {child['summary']} | {child['count']} |"
            )
            first = False
        if first:  # a category whose cards sit directly under it still needs a row to be reachable
            lines.append(
                f"| {row['title']} | {row['summary']} | {row['id']} | 直接放在分类下的卡片 | {len(row['cards'])} |"
            )
        loose += row["cards"]
    if loose:
        lines += ["", "## 直接放在分类下的卡片", "", *(_card_line(card, f"{card['category']}/") for card in loose)]
    lines.append("")
    files = {"index.md": "\n".join(lines)}
    for row in grouped:
        for child in row["children"]:
            files[child["path"]] = "\n".join(
                [
                    GENERATED_MARKER,
                    "",
                    f"# {row['title']} / {child['title']}",
                    "",
                    child["summary"],
                    "",
                    "条目依次是卡片标题、适用平台和触发信号；触发信号对得上手头情形的，再打开卡片核对适用条件。",
                    "",
                    *(_card_line(card) for card in child["cards"]),
                    "",
                ]
            )
    return files, grouped


def catalog_text(catalog):
    """Serialize with one compact line per card so that diffs stay readable."""
    head = {key: value for key, value in catalog.items() if key != "cards"}
    cards = catalog["cards"]
    body = json.dumps(head, ensure_ascii=False, indent=1)
    lines = body[: body.rfind("}")].rstrip().splitlines()
    lines[-1] += ","
    lines.append(' "cards": [')
    lines += [
        "  " + json.dumps(card, ensure_ascii=False, sort_keys=True) + ("," if index < len(cards) - 1 else "")
        for index, card in enumerate(cards)
    ]
    lines += [" ]", "}"]
    return "\n".join(lines) + "\n"


def build_catalog(cards, grouped, source):
    return {
        "schema_version": 1,
        "source": source,
        "generator": "wiki_bundle/scripts/build_index.py",
        "content_fingerprint": content_fingerprint(cards),
        "categories": [
            {
                "id": row["id"],
                "title": row["title"],
                "summary": row["summary"],
                "count": row["count"],
                "children": [
                    {
                        "id": child["id"],
                        "title": child["title"],
                        "summary": child["summary"],
                        "path": child["path"],
                        "count": child["count"],
                    }
                    for child in row["children"]
                ],
            }
            for row in grouped
        ],
        "cards": [{key: card[key] for key in CARD_FIELDS} for card in cards],
    }


def source_of(root):
    return "shipped" if Path(root).resolve() == SHIPPED_ROOT.resolve() else "user"


def expected_files(root, *, source=None):
    root = Path(root).resolve()
    config = load_config(root)
    source = source or source_of(root)
    cards, _ = scan_cards(root, config)
    index_files, grouped = render_indexes(cards, config, source)
    files = {name: content.encode("utf-8") for name, content in index_files.items()}
    files["catalog.json"] = catalog_text(build_catalog(cards, grouped, source)).encode("utf-8")
    return files, cards, grouped


def atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def generated_indexes(root):
    for path in Path(root).rglob("index.md"):
        relative = path.relative_to(root)
        if any(
            part in {"scripts", "tests", "docs", "templates", "__pycache__"} or part.startswith(".")
            for part in relative.parts
        ):
            continue
        try:
            first = path.read_text(encoding="utf-8").splitlines()[0]
        except (OSError, UnicodeError, IndexError):
            continue
        if first == GENERATED_MARKER:
            yield path


def write_expected(root, files):
    written = []
    for name, content in files.items():
        target = root / name
        if not target.is_file() or target.read_bytes() != content:
            atomic_write(target, content)
        written.append(name)
    expected = {(root / name).resolve() for name in files}
    for path in generated_indexes(root):
        if path.resolve() not in expected:
            path.unlink()
    return written


def check_expected(root, files):
    root = Path(root)
    problems = []
    for name, content in files.items():
        target = root / name
        if not target.is_file():
            problems.append(f"missing: {name}")
        elif target.read_bytes() != content:
            problems.append(f"out of date: {name}")
    expected = {(root / name).resolve() for name in files}
    for path in generated_indexes(root):
        if path.resolve() not in expected:
            problems.append(f"stale: {path.relative_to(root).as_posix()}")
    return problems


def stats(cards, grouped):
    by_platform, by_model, by_scope, by_facet = {}, {}, {}, {}
    for card in cards:
        for value in card["platforms"]:
            by_platform[value] = by_platform.get(value, 0) + 1
        for value in card["exec_model"] or ["-"]:
            by_model[value] = by_model.get(value, 0) + 1
        for value in card["scope"]:
            by_scope[value] = by_scope.get(value, 0) + 1
        for tag in card["tags"]:
            facet = tag.split("/", 1)[0]
            by_facet[facet] = by_facet.get(facet, 0) + 1
    return {
        "cards": len(cards),
        "bytes": sum(card["size_bytes"] for card in cards),
        "lines": sum(card["lines"] for card in cards),
        "by_category": {row["id"]: row["count"] for row in grouped},
        "by_platform": dict(sorted(by_platform.items())),
        "by_exec_model": dict(sorted(by_model.items())),
        "by_scope": dict(sorted(by_scope.items())),
        "tags_by_facet": dict(sorted(by_facet.items())),
        "linked_cards": sum(1 for card in cards if card["related"]),
        "content_fingerprint": content_fingerprint(cards),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=SHIPPED_ROOT, help="wiki root (default: wiki_bundle/cards)"
    )
    parser.add_argument("--source", choices=("shipped", "user"), default=None)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true", help="validate, then regenerate index.md and catalog.json")
    action.add_argument("--check", action="store_true", help="verify generated files are current")
    action.add_argument("--stats", action="store_true", help="print corpus statistics")
    args = parser.parse_args(argv)
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"wiki root is not a directory: {root}")
    source = args.source or source_of(root)
    try:
        if args.stats:
            files, cards, grouped = expected_files(root, source=source)
            print(json.dumps(stats(cards, grouped), ensure_ascii=False, indent=2))
            return 0
        if args.check:
            files, cards, _ = expected_files(root, source=source)
            problems = check_expected(root, files)
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return 1
            print(f"wiki index is current: {len(cards)} cards")
            return 0
        errors, warnings = validate_root(root, source=source, check_index=False)
        report(errors, warnings)
        if errors:
            print(f"build_index: nothing written, {len(errors)} validation error(s) in {root}", file=sys.stderr)
            return 1
        files, cards, _ = expected_files(root, source=source)
        write_expected(root, files)
        print(f"wrote wiki index: {len(cards)} cards")
        return 0
    except WikiError as error:
        print(f"build_index: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
