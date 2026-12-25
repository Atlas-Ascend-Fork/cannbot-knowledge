#!/usr/bin/env python3
# -----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# -----------------------------------------------------------------------------------------------------------

"""Deprecated CLI forwarding to the independent Ascend C DevKit search Skill."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


def main(argv=None):
    script = Path(__file__).resolve().parents[2] / "query/query-ascendc-capi/scripts/component_search.py"
    print("Deprecated component CLI: use query/query-ascendc-capi/scripts/component_search.py.", file=sys.stderr)
    process = subprocess.run([sys.executable, str(script), *(sys.argv[1:] if argv is None else argv)],
                             text=True, capture_output=True, check=False)
    if process.stderr:
        print(process.stderr, end="", file=sys.stderr)
    try:
        payload = json.loads(process.stdout)
    except ValueError:
        print(process.stdout, end="")
    else:
        # Preserve the old CLI failure hint for one migration version. It was
        # never an instruction to run another search automatically.
        if payload.get("status") in {"error", "unsupported", "unavailable", "needs_context"}:
            payload["fallback"] = "knowledge-query"
        if "available" in payload:
            payload["human_extension"] = ""
        print(json.dumps(payload, ensure_ascii=False))
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
