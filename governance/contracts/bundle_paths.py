# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Lightweight bundle path policy shared without importing YAML contracts."""

from __future__ import annotations

import os
from pathlib import Path


BUNDLE_DIR_NAMES = frozenset({"hardware_bundle", "wiki_bundle"})
BUNDLE_RELATIVE_ROOTS = frozenset(
    {
        ("knowledge", "common", "hardware_bundle"),
        ("knowledge", "ops", "ascendc", "wiki_bundle"),
    }
)


def is_bundle_path(path: Path, root: Path | None = None) -> bool:
    """Return True only when path lies inside a registered vertical *_bundle/ root."""
    if root is not None:
        resolved_root = root.resolve()
        candidate = path.resolve() if path.is_absolute() else (resolved_root / path).resolve()
        try:
            rel = candidate.relative_to(resolved_root)
        except ValueError:
            return False
        parts = rel.parts
        return any(
            len(parts) >= len(prefix) and parts[: len(prefix)] == prefix
            for prefix in BUNDLE_RELATIVE_ROOTS
        )

    normalized = Path(os.path.normpath(str(path)))
    parts = normalized.parts
    if not normalized.is_absolute():
        return any(
            len(parts) >= len(prefix) and parts[: len(prefix)] == prefix
            for prefix in BUNDLE_RELATIVE_ROOTS
        )
    for prefix in BUNDLE_RELATIVE_ROOTS:
        plen = len(prefix)
        for index in range(len(parts) - plen + 1):
            if parts[index : index + plen] == prefix:
                return True
    return False


__all__ = ["BUNDLE_DIR_NAMES", "BUNDLE_RELATIVE_ROOTS", "is_bundle_path"]
