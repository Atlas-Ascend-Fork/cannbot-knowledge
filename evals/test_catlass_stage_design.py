# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Validate stable knowledge routes, live chip rule IDs and implementation indexes."""

import json
from pathlib import Path, PurePosixPath
import re
import pytest

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = ROOT / "knowledge/ops/catlass"
GUIDES = KNOWLEDGE / "guides"


@pytest.mark.parametrize("arch", ["atlas_a2_a3", "ascend950"])
def test_chip_rules_are_complete_unique_and_routed_by_architecture(arch):
    path = GUIDES / "design" / f"stage_design_{arch}.md"
    text = path.read_text(encoding="utf-8")
    ids = [int(x) for x in re.findall(r"^### R(\d{2})\b", text, re.M)]
    assert ids and ids == list(range(1, len(ids) + 1))
    assert path.name in (GUIDES / "design/index.md").read_text(encoding="utf-8")


def test_shared_precision_and_cpu_alignment_exist():
    precision = (GUIDES / "reference/precision_policy.md").read_text(encoding="utf-8")
    assert "matched_ratio" in precision and "strict_ulp" in precision
    assert (
        ROOT / "knowledge/ops/shared/guides/testing/cpu_reference_alignment.md"
    ).is_file()


def test_catlass_relative_markdown_links():
    for path in KNOWLEDGE.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^\s)]+)\)", text):
            target = target.split("#", 1)[0]
            if not target or "://" in target or target.startswith("<"):
                continue
            if "{" in target or "<" in target:
                continue
            assert (path.parent / target).exists(), (
                f"{path.relative_to(ROOT)} -> {target}"
            )


@pytest.mark.parametrize("language", ["catlass_cpp", "catlass_dsl"])
def test_implementation_reference_index_is_searchable_and_versioned(language):
    folder = GUIDES / "implementation" / language
    data = json.loads((folder / "references.json").read_text(encoding="utf-8"))
    assert data["repository"] == "https://gitcode.com/cann/catlass"
    assert re.fullmatch(r"[0-9a-f]{40}", data["revision"])
    assert "references.json" in (folder / "index.md").read_text(encoding="utf-8")
    tasks = data["tasks"]
    assert tasks and len({t["task"] for t in tasks}) == len(tasks)
    for task in tasks:
        assert task["keywords"] and all(
            isinstance(k, str) and k.strip() for k in task["keywords"]
        )
        assert task["references"]
        for ref in task["references"]:
            path = PurePosixPath(ref["path"])
            assert not path.is_absolute() and ".." not in path.parts
            assert ref["kind"] in {
                "api_doc",
                "guide",
                "api_example",
                "operator_example",
                "source",
            }
            assert ref["symbols"] and ref["note"]
            assert set(ref.get("architectures", [])) <= {"atlas_a2_a3", "ascend950"}
            if language == "catlass_cpp" and "api_style" in ref:
                assert ref["api_style"] in {"tla", "non_tla"}
            elif language == "catlass_dsl":
                assert "api_style" not in ref
                assert set(ref.get("architectures", [])) <= {"ascend950"}
