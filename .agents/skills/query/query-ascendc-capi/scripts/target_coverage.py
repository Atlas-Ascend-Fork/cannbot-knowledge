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
"""Scope missing-head coverage using the archived component's own parsers.

The component index is never rewritten. Only explicitly unsupported, unreferenced
pages may be excluded; target/shared pages, dependencies and unknowns still block.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import posixpath
import sys


def for_target(index, missing_support, product):
    pending = index["meta"]["pending_no_okf"]
    if type(pending) is not int or pending < 0 or len(missing_support) > pending:
        raise ValueError("missing-head inventory disagrees with component index")
    products = index["views"]["by_product"]
    if not isinstance(products, dict) or not isinstance(products.get(product, []), list):
        raise ValueError("invalid component product coverage")
    needed = set(products.get(product, []))
    remaining = list(needed)
    documents = index.get("documents", {})
    while remaining:
        path = remaining.pop()
        doc = documents.get(path, {})
        links = [dep["path"] for dep in doc.get("dependencies", [])]
        for link in doc.get("navigation", []):
            if "://" not in link and not link.startswith("/"):
                links.append(posixpath.normpath(posixpath.join(str(PurePosixPath(path).parent), link)))
        for target in links:
            if target not in needed:
                needed.add(target)
                remaining.append(target)
    excluded = unknown = 0
    for path, support in missing_support.items():
        target = support.get(product, {}).get("support")
        if target == "不支持" and path not in needed:
            excluded += 1
        elif target not in {"支持", "不支持", "mixed"}:
            unknown += 1
    result = {"pending_no_okf": pending - excluded,
              "product_markers": int(bool(products.get(product)))}
    if pending:
        result.update(pending_outside_target=excluded,
                      pending_unknown=unknown + max(0, pending - len(missing_support)))
    return result


def inspect(data_root, machine_dir, index_dir, product):
    index = json.loads((index_dir / "index.json").read_text(encoding="utf-8"))
    missing = {}
    if index["meta"]["pending_no_okf"]:
        # These implementations and product vocabulary come from the same
        # verified archive as the index; no local copy of their semantics.
        sys.path.insert(0, str(machine_dir / "scripts"))
        from derive import docparse, gate
        from derive.slim_header import split_front_matter

        product_map = gate.load_product_map(machine_dir / "config/product-map.yaml")
        scope = data_root / "docs/zh/api/SIMD-API/c_api"
        if not scope.is_dir():
            raise ValueError("component C API scope is missing")
        for path in sorted(scope.rglob("*.md")):
            metadata, _, body = split_front_matter(path.read_text(encoding="utf-8"))
            if not metadata:
                missing[path.relative_to(data_root).as_posix()] = docparse.doc_product_support(body, product_map)
    return for_target(index, missing, product)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--machine-dir", type=Path, required=True)
    parser.add_argument("--index-dir", type=Path, required=True)
    parser.add_argument("--product", required=True)
    return parser


def main():
    args = build_parser().parse_args()
    print(json.dumps(inspect(args.data_root, args.machine_dir, args.index_dir, args.product), ensure_ascii=False))


if __name__ == "__main__":
    main()
