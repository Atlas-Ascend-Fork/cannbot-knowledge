# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from common import P, R, S

import os

source_arg = os.environ.get("PERF_PROBE_SOURCE_ROOT")
if not source_arg:
    raise SystemExit("Set PERF_PROBE_SOURCE_ROOT to the target implementation headers (reduce/, scan/, conv/, conversion/, gather/, regbase/)")
source_root = Path(source_arg).resolve()
if not source_root.is_dir():
    raise SystemExit(f"Implementation source directory does not exist: {source_root}")
manifest = {"source_root": str(source_root), "sources": []}
for group in ["reduce", "scan", "conv", "conversion", "gather", "regbase"]:
    group_root = source_root / group
    if not group_root.is_dir():
        raise SystemExit(f"Missing implementation group: {group_root}")
    for src in group_root.rglob("*"):
        if not src.is_file() or src.suffix not in {".h", ".hpp"}:
            continue
        dst = P / "include" / group / src.relative_to(group_root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        manifest["sources"].append({
            "source": str(src),
            "materialized": str(dst.relative_to(P)),
            "sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
        })
if not manifest["sources"]:
    raise SystemExit("No implementation headers found")
(P / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
print("Prepared", len(manifest["sources"]), "headers from", source_root)
