# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Parse the small YAML-compatible frontmatter subset used by wiki cards.

Only scalar values, inline lists and block lists of scalars are accepted. The
query script never parses cards; this parser is used by the index builder and
the validator.
"""

from __future__ import annotations


class FrontmatterError(ValueError):
    pass


def _strip_quotes(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner.strip()
    return value


def _split_list(value):
    items = []
    current = []
    quote = None
    escaped = False
    for character in value:
        if escaped:
            current.append(character)
            escaped = False
            continue
        if character == "\\" and quote == '"':
            current.append(character)
            escaped = True
            continue
        if quote:
            current.append(character)
            if character == quote:
                quote = None
            continue
        if character in "\"'":
            quote = character
            current.append(character)
        elif character == ",":
            item = _strip_quotes("".join(current))
            if item:
                items.append(item)
            current = []
        else:
            current.append(character)
    if quote:
        raise FrontmatterError("unterminated quoted value in inline list")
    item = _strip_quotes("".join(current))
    if item:
        items.append(item)
    return items


def parse_frontmatter(text):
    """Return (metadata, body) for a card with a leading ``---`` block."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise FrontmatterError("card must start with '---' frontmatter")
    end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if end is None:
        raise FrontmatterError("frontmatter is not closed by '---'")
    metadata = {}
    current = None
    for number, line in enumerate(lines[1:end], 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace():
            stripped = line.strip()
            if current is None or not stripped.startswith("-"):
                raise FrontmatterError(f"line {number}: only scalar block lists are supported")
            value = _strip_quotes(stripped[1:])
            if not value:
                raise FrontmatterError(f"line {number}: empty list item")
            if not isinstance(metadata[current], list):
                raise FrontmatterError(f"line {number}: list item without a list key")
            metadata[current].append(value)
            continue
        if ":" not in line:
            raise FrontmatterError(f"line {number}: expected 'key: value'")
        key, _, raw = line.partition(":")
        key = key.strip()
        if not key or key in metadata:
            raise FrontmatterError(f"line {number}: invalid or duplicate key {key!r}")
        value = raw.strip()
        if value == "":
            metadata[key] = []
            current = key
        elif value.startswith("["):
            if not value.endswith("]"):
                raise FrontmatterError(f"line {number}: inline list is not closed")
            metadata[key] = _split_list(value[1:-1])
            current = None
        else:
            metadata[key] = _strip_quotes(value)
            current = None
    body_start = end + 1
    body = "\n".join(lines[body_start:])
    return metadata, body
