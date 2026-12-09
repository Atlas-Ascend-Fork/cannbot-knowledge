# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Reject unresolved merge-conflict markers left in published Markdown.

A leftover marker ships garbage to every consumer of the knowledge base and can orphan the
text beneath it, so it is a P0. The rule has to separate a real leftover from a card that
legitimately *writes about* conflict markers; three discriminators do that, each chosen
against the corpus rather than from first principles:

* **Column 0 only.** Cards that discuss conflicts mention the markers inline inside backtick
  code spans, indented in prose; git always writes them at column 0.
* **Fenced blocks are skipped**, using this package's existing fence parser
  (``links.mask_code``) rather than a second one. A runbook may paste a whole conflicted
  file verbatim as an example, and that block is documentation, not a defect. Reuse is the
  point: an earlier version toggled a single boolean on every ``` line, so a four-backtick
  block wrapping a three-backtick one was closed by the inner fence and the example inside
  it was reported. ``mask_code`` tracks the opening fence's character and length and closes
  only on a run of the same character, at least as long, with no info string.
* **A bare ``=======`` is never flagged on its own**, only between an opening and a closing
  marker. On its own it is both a valid Markdown setext H2 underline and a common separator
  bar in pasted compiler output, and the corpus contains several of each.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..knowledge import Contract, Issue
from .links import mask_code

_OPEN = re.compile(r"^<<<<<<<(?: .*)?$")
_CLOSE = re.compile(r"^>>>>>>>(?: .*)?$")
_SEPARATOR = re.compile(r"^=======$")


def _markers(text: str) -> list[tuple[int, str]]:
    """Return the (line number, line) of every unresolved marker in one document.

    Fenced code is removed by ``mask_code``, which blanks it in place: every masked
    character becomes a space and newlines are kept, so line numbers still refer to the
    original document and the reported text is read from that original.
    """
    found: list[tuple[int, str]] = []
    # A separator is only a defect **between** an opening and a closing marker, which is
    # what the module docstring promises. Tracking `inside_conflict` alone promised less:
    # an isolated `<<<<<<<` with no close left the flag true, so the next bare `=======`
    # was reported even though the block never closed -- and a bare `=======` on its own is
    # a valid Markdown setext H2 underline. Reported on !314 by zhanghz1 with the
    # reproduction `<<<<<<< HEAD\n\n标题\n=======\n`, which flagged line 1 (a real
    # leftover) **and** line 4 (a legitimate heading underline). So buffer each candidate
    # and only commit it once the matching close actually arrives; a new opening marker or
    # end-of-file discards the unclosed candidates instead of reporting them.
    pending_separators: list[tuple[int, str]] = []
    inside_conflict = False
    # Split BOTH sides on "\n" only, never str.splitlines(). splitlines() also breaks on
    # \x0b \x0c \r \x1c \x1d \x1e \x85 \u2028 \u2029, while mask_code's blank() keeps
    # only "\n" and turns each of those into a space. One such character inside a fenced
    # block therefore left the masked copy with fewer lines than the original, and the zip
    # misaligned every line after it: innocent prose was reported as a marker and the real
    # leftover marker below it was dropped silently. blank() maps one character to one
    # character and preserves "\n", so the two "\n"-split counts are equal by
    # construction -- measured equal on all 12,946 knowledge/ and logs/ documents -- and
    # strict=True turns any future divergence into a loud failure instead of a silent
    # truncation. Reported on !314 by dqllys with a reproduction; no corpus file trips it
    # today, so the defect was latent rather than active.
    masked = mask_code(text, inline=False).split("\n")
    for number, (raw, scanned) in enumerate(zip(text.split("\n"), masked, strict=True), 1):
        # "\n" splitting keeps a CRLF file's trailing carriage return, which splitlines()
        # used to strip for us; drop it so the anchored patterns and the reported text are
        # unchanged for those files.
        line = raw.rstrip("\r")
        probe = scanned.rstrip("\r")
        if _OPEN.match(probe):
            # A second opening marker means the previous block never closed; its buffered
            # separators are not conflict separators and must not be reported.
            pending_separators.clear()
            inside_conflict = True
            found.append((number, line))
        elif _CLOSE.match(probe):
            if inside_conflict:
                found.extend(pending_separators)
            pending_separators.clear()
            inside_conflict = False
            found.append((number, line))
        elif inside_conflict and _SEPARATOR.match(probe):
            pending_separators.append((number, line))
    # End of file with an unclosed block: drop the candidates. The opening marker itself is
    # already reported above, so the real leftover is still caught; only the ambiguous
    # separator lines are withheld.
    return found


_SCOPE = ("knowledge", "logs")


def _documents(contract: Contract) -> list[Path]:
    """The published surface this rule governs.

    Scoped to `knowledge/` and `logs/` on purpose rather than the whole
    repository: a leftover marker is only a defect where it ships to a
    consumer, and `evals/` legitimately holds conflicted text as test input,
    so a repository-wide walk would flag its fixtures.
    """
    found: list[Path] = []
    for name in _SCOPE:
        root = contract.root / name
        if root.is_dir():
            found.extend(root.rglob("*.md"))
    return sorted(found)


def check_repository(contract: Contract) -> list[tuple[Path, Issue]]:
    results: list[tuple[Path, Issue]] = []
    for path in _documents(contract):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            results.append(
                (path, Issue("conflict_marker.unreadable", f"cannot read document: {exc}"))
            )
            continue
        for number, line in _markers(text):
            results.append(
                (
                    path,
                    Issue(
                        "conflict_marker.unresolved",
                        "unresolved merge-conflict marker must not be published",
                        line=number,
                        details=line.strip(),
                    ),
                )
            )
    return results
