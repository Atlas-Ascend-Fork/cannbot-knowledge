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

"""Read-only wrapper delegating wiki queries to co-located wiki_bundle/wiki_query.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIKI_QUERY = HERE.parents[2] / "wiki_query.py"


def main() -> int:
    if not WIKI_QUERY.is_file():
        print(f"error: missing {WIKI_QUERY}", file=sys.stderr)
        return 1
    return subprocess.run([sys.executable, str(WIKI_QUERY), *sys.argv[1:]]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
