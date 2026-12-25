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

"""Read-only wrapper delegating hardware fact & throughput queries to co-located hardware_bundle/query.py."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUERY_COMMANDS = frozenset({
    "discover", "identity", "binning", "specs", "compare", "constraints",
    "paths", "dtype", "queue", "throughput", "features", "changes", "conflicts",
    "search", "evidence", "sources", "sql", "dictionary",
})


def locate_hardware_home() -> Path:
    candidates = []
    for var in ("ASC_HARDWARE_HOME", "ASC_HARNESS_HARDWARE_HOME"):
        if os.environ.get(var):
            candidates.append(Path(os.environ[var]).expanduser())
    # Co-located inside cannbot-knowledge/knowledge/common/hardware_bundle/
    candidates.append(HERE.parents[2])
    for cand in candidates:
        if (cand / "query.py").is_file() and (cand / "schema.sql").is_file():
            return cand.resolve()
    raise SystemExit("error: cannot locate hardware_bundle directory")


def locate_command(argv: list[str]) -> tuple[str | None, bool]:
    """Locate the subcommand while skipping global value-taking flags from query.py."""
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--format")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--limit")
    parser.add_argument("--columns")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--width")
    parser.add_argument("--db")
    parser.add_argument("--module-root")
    try:
        _, rest = parser.parse_known_args(argv)
    except SystemExit:
        return None, False
    if not rest:
        return None, False
    if rest[0] in ("-h", "--help"):
        return None, True
    if rest[0].startswith("-"):
        return None, False
    return rest[0], False


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        hw_home = locate_hardware_home()
        return subprocess.run([sys.executable, str(hw_home / "query.py"), "--help"]).returncode
    cmd, wants_help = locate_command(args)
    if wants_help:
        hw_home = locate_hardware_home()
        return subprocess.run([sys.executable, str(hw_home / "query.py"), "--help"]).returncode
    if not cmd or cmd not in QUERY_COMMANDS:
        print(f"error: unsupported read-only command '{cmd or ''}'", file=sys.stderr)
        return 2
    hw_home = locate_hardware_home()
    return subprocess.run([sys.executable, str(hw_home / "query.py"), *args]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
