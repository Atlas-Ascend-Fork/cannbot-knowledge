#!/usr/bin/env python3
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with
# the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Server-bound document identifiers for component hits and the shared read tool.

A search hit becomes readable only when the server binds its exact original
entry: component, archive identity, target and public document path. The
document_id is that binding plus an HMAC tag, so it needs no per-query state,
survives server processes that share the dedicated key and cannot be edited
to name another path, component or snapshot. The component's own read-only
CLI re-validates the entry before any text is returned.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import jsonschema
import jsonschema.validators

from component_tools import SHARED_READ_TOOL

ID_KEY_ENV = "CANNBOT_MCP_COMPONENT_ID_KEY"
MAX_BYTES_LIMIT = 1024 * 1024
FORMAT = "cd1"
IDENTITY = ("source_commit", "platform", "arch", "cann_version")
# The longest document_id the shared read tool accepts.
MAX_ID_LENGTH = 4096
SOURCE_COMMIT = re.compile(r"artifact:[0-9a-f]{64}")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_PROCESS_KEY = secrets.token_bytes(32)


class InvalidDocumentId(ValueError):
    """A document_id this server did not issue or no longer recognises."""


@dataclass(frozen=True)
class Document:
    """The original entry one search hit refers to."""

    component: str
    source_commit: str
    platform: str
    cann_version: str
    arch: str
    path: str


@dataclass(frozen=True)
class ReadTool:
    """Declaration of the shared read tool every component is served through."""

    description: str
    schema: dict[str, Any]
    parameters: frozenset[str]
    validator: Any
    name: str = SHARED_READ_TOOL


READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["document_id"],
    "properties": {
        "document_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_ID_LENGTH,
            "description": "document_id copied from a component search result row.",
        },
        "max_bytes": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_BYTES_LIMIT,
            "description": "Byte budget of the returned text; omit for the component default.",
        },
    },
}
READ_TOOL = ReadTool(
    description=(
        "Read the original document for a component search hit before answering questions about "
        "API signatures, usage, parameters or constraints. Copy document_id exactly from the selected "
        "result row. Rows without document_id (including gaps) are leads only and cannot be read. "
        "Returns the text from the original snapshot, its content hash and completeness flag. "
        "If that snapshot is unavailable, search again."
    ),
    schema=READ_SCHEMA,
    parameters=frozenset(READ_SCHEMA["properties"]),
    validator=jsonschema.validators.validator_for(READ_SCHEMA)(READ_SCHEMA),
)


def key() -> bytes:
    """HMAC key for document_ids: the deployment's dedicated key when set,
    otherwise one random key per server process. Never an authentication key."""
    shared = (os.environ.get(ID_KEY_ENV) or "").strip()
    return hashlib.sha256(shared.encode("utf-8")).digest() if shared else _PROCESS_KEY


def issue(document: Document) -> str:
    body = _body(document)
    tag = hmac.new(key(), body, hashlib.sha256).digest()
    return f"{FORMAT}.{_encode(body)}.{_encode(tag)}"


def parse(document_id: str) -> Document:
    try:
        tag, body, signature = document_id.split(".")
        raw = _decode(body)
        expected = hmac.new(key(), raw, hashlib.sha256).digest()
        if tag != FORMAT or not hmac.compare_digest(expected, _decode(signature)):
            raise ValueError("tag mismatch")
        fields = json.loads(raw)
        document = Document(component=fields["c"], source_commit=fields["s"], platform=fields["p"],
                            cann_version=fields["v"], arch=fields["a"], path=fields["d"])
    except (ValueError, KeyError, TypeError):
        raise InvalidDocumentId("document_id was not issued by this deployment") from None
    if not _bound(document):
        raise InvalidDocumentId("document_id names an entry the server would not bind")
    return document


def bind_hits(component: str, payload: dict[str, Any]) -> None:
    """Give every readable row of a native search ``payload`` its document_id.

    Rows are bound only when the payload carries the snapshot identity they
    came from, so an old hit keeps pointing at its original archive.
    """
    rows = payload.get("results")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        row.pop("document_id", None)
        if _path(row.get("path")) and not row.get("gap_id"):
            document = Document(component, payload.get("source_commit"), payload.get("platform"),
                                payload.get("cann_version"), payload.get("arch"), row["path"])
            document_id = mint(document)
            if document_id:
                row["document_id"] = document_id


def mint(document: Document) -> str | None:
    """The document_id of ``document``, or None when the server would not bind
    it or the identifier would not fit the shared read tool's input limit."""
    if not _bound(document):
        return None
    document_id = issue(document)
    return document_id if len(document_id) <= MAX_ID_LENGTH else None


def verified_text(document: Document, payload: Any, max_bytes: int | None) -> str | None:
    """Text of the one page a read-only ``payload`` returns for ``document``.

    None unless the evidence is exactly the bound entry: the same snapshot,
    platform, architecture and full CANN version, one file at the bound path,
    complete, within ``max_bytes`` (or the hard limit) and carrying the SHA-256
    of the text it returns. A mismatch is a protocol failure, never a document.
    """
    if not isinstance(payload, dict):
        return None
    if any(payload.get(field) != getattr(document, field) for field in IDENTITY):
        return None
    files = payload.get("files")
    if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
        return None
    page = files[0]
    text = page.get("text")
    if page.get("path") != document.path or page.get("complete") is not True or not isinstance(text, str):
        return None
    if len(text.encode("utf-8")) > (MAX_BYTES_LIMIT if max_bytes is None else max_bytes):
        return None
    return text if page.get("sha256") == hashlib.sha256(text.encode("utf-8")).hexdigest() else None


def read_command(tool: Any, root: Path, document: Document, max_bytes: int | None = None) -> list[str]:
    """argv of one read-only component read behind the fixed server options."""
    command = [
        "read", "--knowledge-root", str(root), "--component", tool.component,
        "--read-only", "--json", "--source-commit", document.source_commit,
        "--platform", document.platform, "--arch", document.arch,
        "--cann-version", document.cann_version, "--paths", document.path,
    ]
    return command if max_bytes is None else command + ["--max-bytes", str(max_bytes)]


def _bound(document: Document) -> bool:
    return (isinstance(document.source_commit, str) and SOURCE_COMMIT.fullmatch(document.source_commit) is not None
            and _safe(document.component) and _safe(document.platform)
            and _safe(document.cann_version) and _safe(document.arch) and _path(document.path))


def _safe(value: Any) -> bool:
    """A short single token that argparse can never mistake for an option."""
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _path(value: Any) -> bool:
    if not isinstance(value, str) or not 0 < len(value) <= 1024 or value.startswith("-"):
        return False
    if any(character in value for character in ("\\", ":", "\x00")) or not value.isprintable():
        return False
    relative = PurePosixPath(value)
    # Only the plain spelling of a relative file path: "." (and other forms that
    # normalize away) is not a document.
    return (bool(relative.parts) and str(relative) == value
            and not relative.is_absolute() and ".." not in relative.parts)


def _body(document: Document) -> bytes:
    fields = {"c": document.component, "s": document.source_commit, "p": document.platform,
              "v": document.cann_version, "a": document.arch, "d": document.path}
    # Compact UTF-8 keeps a non-ASCII path inside the identifier limit; an identifier
    # issued with the earlier ASCII-escaped body still verifies by its own bytes.
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode(text: str) -> bytes:
    # Only the one spelling _encode produces: the standard decoder also maps
    # padded texts and last characters with unused bits onto the same bytes.
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if _encode(raw) != text:
        raise ValueError("not the canonical base64url spelling")
    return raw
