# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from argparse import ArgumentParser, _SubParsersAction
from pathlib import Path
from unittest import mock

import yaml


TAG_RE = re.compile(r"\b(?:task|topic|paradigm)(?:\.[a-z][a-z0-9_]*)+\b")

# Vendored dependency copies (source: cann/cannbot-skills) live under
# .agents/skills/ but stay upstream-pristine; repository documentation and
# frontmatter contracts do not apply to them.
VENDORED_SKILLS = ("gitcode-issue-handler", "gitcode-toolkit")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from governance.contracts.knowledge import (  # noqa: E402
    Contract,
    is_bundle_path,
    markdown_targets,
    relative_markdown_links,
)


def first_content_heading(text: str) -> str:
    """Return the first ATX heading outside the Contract code fences."""
    from governance.contracts.checks.links import mask_code

    prose = mask_code(text, inline=False)
    return next(
        (line for line in prose.splitlines() if re.match(r"^#{1,6}(?:[ \t]|$)", line)),
        "",
    )

def retired_a5_card_references(text: str, card: Path, bundle: Path) -> list[tuple[int, str]]:
    """Find obsolete card names without interpreting source names as cards."""
    if "_a5" not in text:
        return []
    from governance.contracts.checks.links import (
        INLINE_LINK_RE,
        REFERENCE_DEFINITION_RE,
        REFERENCE_LINK_RE,
        _markdown_destination,
        _reference_label,
        mask_code,
    )

    def blank(value: str) -> str:
        return "".join("\n" if char == "\n" else " " for char in value)

    def card_target(value: str) -> Path | None:
        from urllib.parse import unquote, urlsplit

        if urlsplit(value).scheme or value.startswith("#"):
            return None
        value = unquote(value.split("#", 1)[0])
        if value.startswith("/"):
            target = bundle / value.lstrip("/")
        elif value.startswith("knowledge/"):
            target = bundle.parent / value
        elif value.startswith(".") or value.endswith(".md"):
            # Markdown file paths are relative even when their first component
            # also names a Bundle domain. Extensionless Concept IDs are separate.
            target = card.parent / value
        elif "/" in value and (bundle / value.split("/", 1)[0]).is_dir():
            target = bundle / value
        else:
            target = card.parent / value
        if target.suffix != ".md":
            target = target.with_name(target.name + ".md")
        target = target.resolve()
        return target if target.is_relative_to(bundle.resolve()) else None

    def accepted_link(value: str) -> bool:
        target = card_target(value)
        return target is None or target.is_file()

    prose = mask_code(text, inline=False)
    prose = re.sub(r"\A---\n.*?\n---\n", lambda m: blank(m.group()), prose, flags=re.DOTALL)
    definitions = {}
    for match in REFERENCE_DEFINITION_RE.finditer(prose):
        definitions.setdefault(_reference_label(match.group(1)), match.group(2) or match.group(3))
    edits = []
    card_links: set[str] = set()
    for match in INLINE_LINK_RE.finditer(prose):
        target = _markdown_destination(match.group(3))
        if accepted_link(target):
            edits.append((match.start(), match.end()))
        else:
            card_links.add(target.split("#", 1)[0])
    for match in REFERENCE_LINK_RE.finditer(prose):
        target = definitions.get(_reference_label(match.group(3) or match.group(2)))
        if target and accepted_link(target):
            edits.append((match.start(), match.end()))
    for match in REFERENCE_DEFINITION_RE.finditer(prose):
        target = match.group(2) or match.group(3)
        if accepted_link(target):
            edits.append((match.start(), match.end()))
        else:
            card_links.add(target.split("#", 1)[0])
    for start, end in sorted(set(edits), reverse=True):
        prose = prose[:start] + blank(prose[start:end]) + prose[end:]
    prose = re.sub(r"https?://[^\s<>()]+", lambda m: blank(m.group()), prose)
    candidate = re.compile(
        r"(?<![a-zA-Z0-9_./-])(?P<ref>[a-zA-Z0-9_./-]*_a5(?:\.md)?)"
        r"(?![a-zA-Z0-9_/-]|\.[a-zA-Z0-9_])"
    )
    failures = []
    for number, line in enumerate(prose.splitlines(), 1):
        for match in candidate.finditer(line):
            reference = match.group("ref")
            target = card_target(reference)
            if target is None or target == card.resolve() or target.is_file():
                continue
            explicit_card = reference in card_links or reference.startswith(("/", "knowledge/")) or (
                reference.endswith(".md") and len(Path(reference).parts) == 1
            ) or (
                not reference.endswith(".md") and "/" in reference and not reference.startswith(".")
                and (bundle / reference.split("/", 1)[0]).is_dir()
            )
            before, after = line[:match.start()], line[match.end():]
            adjacent_card = re.search(r"(?:卡片?|知识页|正式卡)\s*[:：]?\s*[`\"「]*$", before) or re.match(
                r"^[`\"」]*\s*(?:卡片?|知识页|正式卡)", after
            )
            replacement = target.with_name(target.name.removesuffix("_a5.md") + "_950.md")
            renamed_card = replacement.is_file() and re.search(r"(?:见|参阅|参照)\s*[`\"「]*$", before)
            source_context = re.match(r"^[`\"」]*\s*(?:函数|符号|变量|源码|目录)", after)
            relative_card = reference.endswith(".md") and re.search(r"(?:见|参阅|参照|[Ss]ee)\s*[`\"「]*$", before)
            if explicit_card or adjacent_card or ((renamed_card or relative_card) and not source_context):
                failures.append((number, reference))
    return failures


def active_governance_spec_entries(entries: dict[str, str]) -> set[str]:
    """Keep the explicitly inactive refinery preview outside the active Specs."""
    actual = set(entries)
    preview = entries.get("refinery.md")
    if preview is None:
        return actual
    prelude = preview.split("\n## ", 1)[0]
    inactive_markers = ('# 精炼规约(预案)', '第一,这是一份**预览版**', '在仓库接受并通过部署验收(§10)之前一律不启用', '在那之前本文不改变 master 的任何现行治理')
    if all(marker in prelude for marker in inactive_markers):
        actual.remove("refinery.md")
    return actual


class DocumentationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(__file__).resolve().parents[1]
        cls.contract = Contract(cls.root)
        cls.registries = yaml.safe_load(
            (cls.root / "governance/schemas/registries.yaml").read_text(encoding="utf-8")
        )

    def documentation_files(self) -> list[Path]:
        roots = [
            self.root / "README.md",
            self.root / "CONTRIBUTING.md",
            self.root / "AGENTS.md",
            self.root / "CLAUDE.md",
            self.root / "docs",
            self.root / "governance/specs",
            self.root / ".agents/skills",
            self.root / "docs",
            self.root / "recipes",
            self.root / "knowledge",
            self.root / "logs",
        ]
        result: list[Path] = []
        for path in roots:
            if path.is_file():
                result.append(path)
            else:
                result.extend(path.rglob("*.md"))
        vendored_roots = [
            self.root / ".agents/skills" / name for name in VENDORED_SKILLS
        ]
        result = [
            path
            for path in result
            if not any(path.is_relative_to(root) for root in vendored_roots)
        ]
        return sorted(result)

    def external_documentation_files(self) -> list[Path]:
        roots = [
            self.root / "README.md",
            self.root / "CONTRIBUTING.md",
            self.root / "AGENTS.md",
            self.root / "CLAUDE.md",
            self.root / "docs",
            self.root / "governance/specs",
        ]
        roots.extend((self.root / "docs", self.root / "recipes"))
        result: list[Path] = []
        for path in roots:
            if path.is_file():
                result.append(path)
            else:
                result.extend(path.rglob("*.md"))
        return sorted(result)

    def is_fixed_archive_mirror(self, text: str) -> bool:
        framing = re.match(r"\A---\n(?P<metadata>.*?)\n---\n", text, re.DOTALL)
        if framing is None:
            return False
        metadata = yaml.safe_load(framing.group("metadata"))
        if not isinstance(metadata, dict):
            return False
        return self.contract.fixed_archive_mirror(metadata) is not None

    def test_local_markdown_links_resolve(self) -> None:
        failures: list[str] = []
        for document in self.documentation_files():
            bundle = self.root / "knowledge" if document.is_relative_to(self.root / "knowledge") else None
            for target, resolved in relative_markdown_links(document, bundle):
                if not resolved.exists():
                    try:
                        relative = resolved.relative_to(self.root)
                    except ValueError:
                        relative = None
                    if relative is not None and any(
                        relative.is_relative_to(Path(str(definition["root"])))
                        for definition in self.contract.local_sources.values()
                    ):
                        continue
                    failures.append(f"{document.relative_to(self.root)}: {target}")
        self.assertEqual([], failures)

    def test_readme_links_every_governance_spec(self) -> None:
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        missing = [
            spec.name
            for spec in sorted((self.root / "governance/specs").glob("*.md"))
            if f"governance/specs/{spec.name}" not in readme
        ]
        self.assertEqual([], missing)

    def test_local_link_check_uses_bundle_paths_only_within_knowledge(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "knowledge/ops/ascendc/apis"
            directory.mkdir(parents=True)
            (directory / "target.md").write_text("# Target\n", encoding="utf-8")
            card = directory / "card.md"
            card.write_text(
                "[relative](target.md)\n[root](/ops/ascendc/apis/target.md)\n"
                "[encoded](/ops/ascendc/apis/%74arget.md)\n",
                encoding="utf-8",
            )
            readme = root / "README.md"
            readme.write_text("[card](knowledge/ops/ascendc/apis/card.md)\n", encoding="utf-8")
            with mock.patch.object(self, "root", root), mock.patch.object(
                self, "documentation_files", return_value=[card, readme]
            ):
                self.test_local_markdown_links_resolve()
                for document, target in (
                    (card, "/ops/ascendc/apis/missing.md"),
                    (readme, "/ops/ascendc/apis/target.md"),
                ):
                    with self.subTest(document=document.name):
                        before = document.read_text(encoding="utf-8")
                        document.write_text(before + f"[invalid]({target})\n", encoding="utf-8")
                        with self.assertRaises(AssertionError):
                            self.test_local_markdown_links_resolve()
                        document.write_text(before, encoding="utf-8")

    def test_readme_links_all_public_documentation(self) -> None:
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        for directory in ("docs", "recipes"):
            for document in sorted((self.root / directory).rglob("*.md")):
                with self.subTest(document=document.relative_to(self.root)):
                    self.assertIn(document.relative_to(self.root).as_posix(), readme)

    def test_reviewed_model_python_examples_have_valid_syntax(self) -> None:
        required_examples = {
            "knowledge/model/inference/optimizations/rules/dit_cnn_operator_algebraic_rewrite_npu.md",
            "knowledge/model/inference/guides/models/sana_video_deployment.md",
            "knowledge/model/inference/concepts/parallelism/ulysses.md",
        }
        reviewed = required_examples | {
            path.relative_to(self.root).as_posix()
            for path in (self.root / "knowledge/model/inference/concepts").rglob("*.md")
            if path.name != "index.md" and path.parent.name != "models"
        }
        for relative in sorted(reviewed):
            text = (self.root / relative).read_text(encoding="utf-8")
            blocks = list(re.finditer(r"(?ms)^```python\n(.*?)^```", text))
            if relative in required_examples:
                self.assertTrue(blocks, relative)
            for block in blocks:
                line = text[:block.start(1)].count("\n") + 1
                with self.subTest(card=relative, line=line):
                    ast.parse(block.group(1), filename=f"{relative}:{line}")

    def test_readme_concrete_knowledge_path_examples_exist(self) -> None:
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        examples = re.findall(r"(?m)^knowledge/[^\n<>]*\.md$", readme)
        self.assertTrue(examples)
        for relative in examples:
            with self.subTest(path=relative):
                path = self.root / relative
                self.assertTrue(path.is_file(), relative)
                self.contract.derive_card_path(Path(relative))

    def test_operator_templates_render_the_requested_cann_version(self) -> None:
        for producer in ("ops-knowledge-vv-ingest", "ops-knowledge-cv-ingest"):
            template = (
                self.root / ".agents/skills" / producer / "templates/operator-template.md"
            ).read_text(encoding="utf-8")
            for version in ("8.5.0", "9.1.0"):
                with self.subTest(producer=producer, version=version):
                    rendered = template.replace("<CANN_VERSION>", version)
                    frontmatter = rendered.split("```markdown\n---\n", 1)[1].split("\n---\n", 1)[0]
                    metadata = yaml.safe_load(frontmatter)
                    self.assertEqual([version], metadata["cann_versions"])

    def test_api_query_mode_requires_a_separate_unlocated_draft_fallback(self) -> None:
        skill = (
            self.root / ".agents/skills/knowledge-query/SKILL.md"
        ).read_text(encoding="utf-8")
        mode = (
            self.root / ".agents/skills/knowledge-query/modes/api-selection/MODE.md"
        ).read_text(encoding="utf-8")
        ascendc_api = (
            self.root / ".agents/skills/ascendc-api-knowledge-query/SKILL.md"
        ).read_text(encoding="utf-8")
        for text in (skill, mode, ascendc_api):
            self.assertIn("--include-unlocated", text)
            self.assertIn("--status draft", text)
            self.assertIn("已定位", text)
            self.assertIn("不能", text)

    def test_governance_specs_keep_five_focused_entries(self) -> None:
        expected = {"okf.md", "paths.md", "frontmatter.md", "schemas.md", "skills.md"}
        entries = {
            path.name: path.read_text(encoding="utf-8")
            for path in (self.root / "governance/specs").glob("*.md")
        }
        actual = active_governance_spec_entries(entries)
        self.assertEqual(expected, actual)

    def test_okf_reference_is_pinned_and_scoped(self) -> None:
        commit = "fe3268a70e8ca5110a43a8f1dfdf6d1a458cf79f"
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        spec = (self.root / "governance/specs/okf.md").read_text(encoding="utf-8")
        reference = (
            "https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/"
            f"{commit}/okf/SPEC.md"
        )
        self.assertIn(reference, readme)
        self.assertIn(reference, spec)
        self.assertIn("符合 OKF v0.2", readme)
        self.assertIn("Open Knowledge Format", spec)
        self.assertIn("`knowledge/` 是本仓唯一的 OKF Knowledge Bundle", spec)

    def test_okf_terms_distinguish_concept_type_and_profiles(self) -> None:
        spec = (self.root / "governance/specs/okf.md").read_text(encoding="utf-8")
        for term in ("OKF Concept", "OKF `type`", "路径 Profile", "CANNBot Profile", "安装模式"):
            with self.subTest(term=term):
                self.assertIn(term, spec)
        self.assertIn("`type: API` 的卡片仍然是一个 OKF Concept", spec)

    def test_verified_is_not_a_stable_requirement(self) -> None:
        profiles = yaml.safe_load(
            (self.root / "governance/schemas/profiles.yaml").read_text(encoding="utf-8")
        )
        self.assertTrue(
            all("verified" not in profile.get("required", []) for profile in profiles["profiles"].values())
        )
        frontmatter = (self.root / "governance/specs/frontmatter.md").read_text(encoding="utf-8")
        self.assertIn("`status` 和 trust tier 相互独立", frontmatter)

    def test_installation_mode_is_not_called_a_knowledge_profile(self) -> None:
        documents = [
            self.root / "README.md",
            self.root / "CONTRIBUTING.md",
            *sorted((self.root / "governance/specs").glob("*.md")),
        ]
        failures = [path.relative_to(self.root).as_posix() for path in documents if "安装 Profile" in path.read_text(encoding="utf-8")]
        self.assertEqual([], failures)

    def test_installation_and_usage_have_one_documented_entry(self) -> None:
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        guide = (self.root / "docs/installation_and_usage.md").read_text(encoding="utf-8")
        self.assertIn("docs/installation_and_usage.md", readme)
        self.assertNotIn("## 环境准备", readme)
        self.assertNotIn("## 安装到项目", readme)
        self.assertNotIn("## 使用知识库", readme)
        for required in (
            "install.sh",
            "get_resources.sh",
            ".cannbot/knowledge.env",
            "knowledge-query",
            "ascendc-api-knowledge-query",
            "query-ascendc-capi",
            "knowledge/common/platforms/concepts/ascend_910_95.md",
        ):
            self.assertIn(required, guide)
        for client in ("codex", "claude", "opencode", "trae", "cursor", "copilot", "dsh"):
            self.assertIn(f"`{client}`", guide)
        self.assertNotIn("支持 `agents`", guide)
        self.assertNotIn("Linux 或 macOS", guide)
        self.assertNotIn("| bash", guide)
        self.assertIn('-o "$installer_file"', guide)
        self.assertIn("自动按 `requirements.txt` 安装运行依赖", guide)
        self.assertTrue((self.root / "install.sh").is_file())
        self.assertFalse((self.root / "init.sh").exists())

    def test_knowledge_cards_use_okf_core_fields(self) -> None:
        root_index = (self.root / "knowledge/index.md").read_text(encoding="utf-8")
        root_frame = re.match(r"\A---\n(?P<metadata>.*?)\n---\n", root_index, re.DOTALL)
        self.assertIsNotNone(root_frame)
        root_metadata = yaml.safe_load(root_frame.group("metadata"))
        self.assertEqual({"okf_version": "0.2"}, root_metadata)

        failures: list[str] = []
        for card in sorted((self.root / "knowledge").rglob("*.md")):
            if card.name == "index.md" or is_bundle_path(card, self.root):
                continue
            frame = re.match(
                r"\A---\n(?P<metadata>.*?)\n---\n",
                card.read_text(encoding="utf-8"),
                re.DOTALL,
            )
            self.assertIsNotNone(frame, card)
            metadata = yaml.safe_load(frame.group("metadata"))
            if not str(metadata.get("type", "")).strip():
                failures.append(f"{card.relative_to(self.root)}: missing type")
            if metadata.get("status") not in {"draft", "stable", "deprecated"}:
                failures.append(f"{card.relative_to(self.root)}: invalid status")
            for source in metadata.get("sources", []):
                if "resource" not in source or "url" in source:
                    failures.append(f"{card.relative_to(self.root)}: invalid source shape")
        self.assertEqual([], failures)

    def test_ascendc_runbooks_do_not_use_intermediate_repository_sources(self) -> None:
        forbidden_origin = "npu_code_agent/NPU-Kernel-Wiki"
        failures: list[str] = []
        runbooks = self.root / "knowledge/ops/ascendc/runbooks"
        for card in sorted(runbooks.glob("*/*.md")):
            if card.name == "index.md":
                continue
            text = card.read_text(encoding="utf-8")
            metadata = yaml.safe_load(text.split("---", 2)[1])
            for source in metadata.get("sources", []):
                if forbidden_origin in str(source.get("resource", "")):
                    failures.append(card.relative_to(self.root).as_posix())
            if forbidden_origin in text:
                failures.append(card.relative_to(self.root).as_posix())
        self.assertEqual([], failures)

    def test_knowledge_cards_have_no_managed_graph_blocks(self) -> None:
        failures = [str(path.relative_to(self.root))
                    for path in (self.root / "knowledge").rglob("*.md")
                    if not is_bundle_path(path, self.root)
                    and ("cannbot:related" in path.read_text(encoding="utf-8")
                         or "cannbot:api-operator" in path.read_text(encoding="utf-8"))]
        self.assertEqual([], failures)

    def test_fixed_archive_uses_indexes_as_its_only_navigation_documents(self) -> None:
        mirror_roots = (
            self.root / "knowledge/ops/ascendc/apis",
            self.root / "knowledge/ops/ascendc/guides",
        )
        failures: list[str] = []
        support_heading = re.compile(r"(?m)^#{1,6}\s+[^\n]*产品支持情况")
        for base in mirror_roots:
            for card in sorted(base.rglob("*.md")):
                if card.name == "index.md":
                    continue
                text = card.read_text(encoding="utf-8")
                if not self.is_fixed_archive_mirror(text):
                    continue
                if card.name.casefold() == "readme.md":
                    failures.append(f"{card.relative_to(self.root)}: README card")
                if "本文件为文档发布时所需的索引文件" in text:
                    failures.append(f"{card.relative_to(self.root)}: publisher placeholder")
                if support_heading.search(text):
                    failures.append(f"{card.relative_to(self.root)}: product support section")
        self.assertEqual([], failures)

        api_root = self.root / "knowledge/ops/ascendc/apis"
        absent_navigation = (
            api_root / "readme.md",
            api_root / "api_list.md",
            api_root / "ai_cpu_api/ai_cpu_api_list.md",
            api_root / "simd_api/adv_api/adv_api.md",
            api_root / "simd_api/adv_api/adv_api_list.md",
        )
        retained_knowledge = (
            api_root / "simd_api/basic_api/kernel_tiling/tiling_key_list.md",
            api_root
            / "utils_api/prototype_register_management/op_param_def/data_type_list.md",
            api_root
            / "simd_api/basic_api/data_move_guide/overview/overview.md",
            api_root / "simd_api/c_api/c_api_reference.md",
        )
        self.assertTrue(all(not path.exists() for path in absent_navigation))
        self.assertTrue(all(path.is_file() for path in retained_knowledge))

    def body_invocation_pairs(self):
        cached = getattr(type(self), "_body_invocation_pairs", None)
        if cached is None:
            module = self.load_module(
                self.root / ".agents/skills/knowledge-ingest/scripts/api_operator_links.py",
                "documentation_body_invocations",
            )
            with mock.patch.object(module, "source_inputs", return_value=[]):
                items = module.invocations(self.root)[2]
            cached = {(item.api.path, item.operator.path) for item in items}
            type(self)._body_invocation_pairs = cached
        return cached

    def test_api_operator_invocation_navigation_examples_are_present(self) -> None:
        cases = (
            (
                self.root
                / "knowledge/ops/ascendc/apis/utils_api/tiling_template_programming/get_tpl_tiling_key.md",
                "../../../operators/aclnn/cv/objdetect/roi_pooling_with_arg_max_950.md",
            ),
            (
                self.root
                / "knowledge/ops/ascendc/apis/simd_api/basic_api/kernel_tiling/tiling_key_is.md",
                "../../../../operators/aclnn/transformer/moe/moe_token_permute_grad.md",
            ),
        )
        for card, target in cases:
            with self.subTest(card=card.relative_to(self.root)):
                text = card.read_text(encoding="utf-8")
                # A valid body example may now be outside the source-first display cap.
                self.assertIn((card, (card.parent / target).resolve()), self.body_invocation_pairs())
                targets = [target for target, _ in markdown_targets(text)]
                self.assertTrue(any("operators/" in target for target in targets))

    def test_api_operator_navigation_regressions(self) -> None:
        api_root = self.root / "knowledge/ops/ascendc/apis"
        positive_cases = (
            (
                api_root
                / "simd_api/basic_api/data_structures/global_tensor/"
                "set_global_buffer.md",
                "../../../../../operators/aclnn/nn/matmul/"
                "quant_batch_matmul_inplace_add_950.md",
            ),
            (
                api_root
                / "simd_api/adv_api/cube_compute/matmul_kernel/init.md",
                "../../../../../operators/aclnn/nn/matmul/"
                "sparse4to2_quant_matmul_weight_nz.md",
            ),
        )
        for card, target in positive_cases:
            with self.subTest(card=card.relative_to(self.root), target=target):
                self.assertIn((card, (card.parent / target).resolve()), self.body_invocation_pairs())

        negative_cases = (
            (
                api_root
                / "simt_api/math_functions/float_math_functions/expf.md",
                "foreach_expm1_950.md",
            ),
            (
                api_root
                / "simt_api/math_functions/float_math_functions/isfinite.md",
                "hardsigmoid_backward_950.md",
            ),
            (
                api_root
                / "simt_api/math_functions/float_math_functions/isfinite.md",
                "swiglu_group_quant_950.md",
            ),
            (
                api_root
                / "simt_api/math_functions/float_math_functions/isfinite.md",
                "exp_950.md",
            ),
            (
                api_root
                / "simd_api/basic_api/reg_vector_compute/type_conversion/cast.md",
                "logical_not_950.md",
            ),
            (
                api_root
                / "simd_api/basic_api/data_structures/global_tensor/"
                "set_l2_cache_hint.md",
                "mhc_post_950.md",
            ),
        )
        for card, target in negative_cases:
            with self.subTest(card=card.relative_to(self.root), target=target):
                self.assertNotIn(target, card.read_text(encoding="utf-8"))
                self.assertFalse(any(api == card and operator.name == target for api, operator in self.body_invocation_pairs()))

    def test_generic_guides_do_not_inherit_subsection_platform_limits(self) -> None:
        paths = (
            "knowledge/ops/ascendc/guides/getting_started/quick_start/"
            "heterogeneous_system_and_programming_model.md",
            "knowledge/ops/ascendc/guides/programming_guide/programming_model/"
            "programming_model_overview.md",
            "knowledge/ops/ascendc/guides/programming_guide/advanced_programming/"
            "hardware_implementation/basic_architecture.md",
        )
        for relative in paths:
            with self.subTest(card=relative):
                text = (self.root / relative).read_text(encoding="utf-8")
                metadata = yaml.safe_load(text.split("---", 2)[1])
                self.assertEqual("draft", metadata["status"])
                self.assertEqual([], metadata["platforms"])

    def test_ascendc_runbooks_do_not_use_legacy_sections(self) -> None:
        failures = [str(card.relative_to(self.root))
                    for card in (self.root / "knowledge/ops/ascendc/runbooks").glob("*/*.md")
                    if re.search(r"(?m)^## 遗留问题\s*$", card.read_text(encoding="utf-8"))]
        self.assertEqual([], failures)

    def test_knowledge_index_entries_have_descriptions(self) -> None:
        failures: list[str] = []
        for index in sorted((self.root / "knowledge").rglob("index.md")):
            if is_bundle_path(index, self.root):
                continue
            for number, line in enumerate(index.read_text(encoding="utf-8").splitlines(), start=1):
                if line.startswith("- [") and ")：" not in line:
                    failures.append(f"{index.relative_to(self.root)}:{number}")
        self.assertEqual([], failures)

    def test_each_skill_links_its_references(self) -> None:
        failures: list[str] = []
        for skill_file in sorted((self.root / ".agents/skills").rglob("SKILL.md")):
            skill = skill_file.parent
            if skill.name in VENDORED_SKILLS:
                continue
            skill_text = (skill / "SKILL.md").read_text(encoding="utf-8")
            references = skill / "references"
            if not references.exists():
                continue
            for reference in sorted(references.glob("*.md")):
                target = f"references/{reference.name}"
                if target not in skill_text:
                    failures.append(f"{skill.name}: {target}")
        self.assertEqual([], failures)

    def test_skill_frontmatter_contract(self) -> None:
        failures: list[str] = []
        for skill_file in sorted((self.root / ".agents/skills").rglob("SKILL.md")):
            skill = skill_file.parent
            if skill.name in VENDORED_SKILLS:
                continue
            text = (skill / "SKILL.md").read_text(encoding="utf-8")
            parts = text.split("---", 2)
            if len(parts) != 3 or parts[0].strip():
                failures.append(f"{skill.name}: invalid frontmatter delimiters")
                continue
            node = yaml.compose(parts[1])
            if not isinstance(node, yaml.MappingNode):
                failures.append(f"{skill.name}: frontmatter is not a mapping")
                continue
            keys = [key.value for key, _ in node.value]
            if len(keys) != len(set(keys)):
                failures.append(f"{skill.name}: duplicate frontmatter key")
                continue
            metadata = yaml.safe_load(parts[1])
            if not isinstance(metadata, dict) or set(metadata) != {"name", "description"}:
                failures.append(f"{skill.name}: frontmatter requires only name and description")
                continue
            if metadata["name"] != skill.name or not str(metadata["description"]).strip():
                failures.append(f"{skill.name}: invalid name or description")
        self.assertEqual([], failures)

    def test_unified_gate_enables_strict_source_navigation(self) -> None:
        check = (self.root / "check.sh").read_text(encoding="utf-8")
        self.assertIn("--strict-navigation", check)
        self.assertNotIn("bash get_resources.sh", check)
        self.assertNotIn(
            "fixed_archive_docs.py \\\n    --knowledge-root . verify",
            check,
        )

    def test_unified_gate_runs_trace_runbook_contract(self) -> None:
        check = (self.root / "check.sh").read_text(encoding="utf-8")
        self.assertIn("ops-knowledge-trace-ingest/scripts/field_notes_lint.py", check)

    def test_skill_inventory_and_install_scope_are_explicit(self) -> None:
        expected = {
            "knowledge-ingest",
            "knowledge-query",
            "knowledge-lint",
            "knowledge-issue-handler",
            "ascendc-api-knowledge-query",
            "query-ascendc-capi",
            "runtime-api-knowledge-query",
            "ops-knowledge-trace-ingest",
            "model-knowledge-trace-ingest",
            "ops-knowledge-vv-ingest",
            "ops-knowledge-cv-ingest",
            "gitcode-issue-handler",
            "gitcode-toolkit",
        }
        actual = {path.parent.name for path in (self.root / ".agents/skills").rglob("SKILL.md")}
        self.assertEqual(expected, actual)
        for relative in (
            "README.md",
            "AGENTS.md",
            "CONTRIBUTING.md",
            "docs/design_principles.md",
            "docs/installation_and_usage.md",
            "governance/specs/skills.md",
        ):
            text = (self.root / relative).read_text(encoding="utf-8")
            self.assertIn("ops-knowledge-trace-ingest", text, relative)
            self.assertIn("model-knowledge-trace-ingest", text, relative)
            self.assertIn("ascendc-api-knowledge-query", text, relative)
            self.assertIn("query-ascendc-capi", text, relative)
        skills_spec = (self.root / "governance/specs/skills.md").read_text(encoding="utf-8")
        self.assertIn("仓内 trace producer", skills_spec)
        for relative in ("README.md", "governance/specs/skills.md"):
            self.assertIn(
                "knowledge-issue-handler",
                (self.root / relative).read_text(encoding="utf-8"),
                relative,
            )

    def test_trace_ingest_uses_current_repository_contracts(self) -> None:
        root = self.root / ".agents/skills/ops-knowledge-trace-ingest"
        text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted(root.rglob("*"))
            if path.is_file() and path.suffix in {".md", ".py"}
        )
        for forbidden in (
            "build_graph.py",
            "okf:related",
            "graph/edge_judgments.json",
            "--aggregate-only",
            "origin okf",
            "log/README.md",
            "| `verified` | bool |",
            "reference/",
            "图谱增量",
            "补反链",
            "双侧显式标注",
            "trace.curated-review.v1",
            "deprecated: true",
            "* slug.md — description",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)
        self.assertIn("local-graphs.md", text)
        self.assertNotIn("cannbot:related", text)
        self.assertIn("object/object[]", text)
        self.assertIn("trace.curated-review.v2", text)
        self.assertIn("--pre-review", text)
        self.assertIn("--staged-card", text)
        self.assertIn("staged-cards", text)
        self.assertIn("target_path", text)
        self.assertIn("publish_reviewed_cards.py", text)
        self.assertIn("agent-runtime-message", text)
        self.assertIn("sync-indexes", text)
        self.assertNotIn("per-dir materialize already done", text)
        materialize = (
            root / "scripts/materialize_trace_contract.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "--verified requires --ledger, --receipt, and --cards-root",
            materialize,
        )

    def test_knowledge_does_not_refer_to_retired_a5_card_suffix(self) -> None:
        failures: list[str] = []
        for card in sorted((self.root / "knowledge").rglob("*.md")):
            if is_bundle_path(card, self.root):
                continue
            text = card.read_text(encoding="utf-8")
            for number, _ in retired_a5_card_references(text, card, self.root / "knowledge"):
                failures.append(f"{card.relative_to(self.root)}:{number}")
        self.assertEqual([], failures)

    def test_retired_a5_reference_check_accepts_source_names_and_current_cards(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            bundle = Path(temporary) / "knowledge"
            card = bundle / "model/inference/concepts/current_a5.md"
            card.parent.mkdir(parents=True)
            card.write_text("# Current\n")
            (bundle / "ops").mkdir()
            samples = [
                "| fused_deep_moe_a5_base.h | 支持本卡明确实例 |",
                "flags分别见矩阵 | op_kernel/moe_distribute_combine_v2_a5.h |",
                "| csrc/cam_moe_combine_normal_a5.h | 每core固定目标rank |",
                "见 `csrc/op_kernel/fused_deep_moe_a5` 源码目录。",
                "本卡调用 `notify_dispatch_a5` 函数，并描述目标rank。",
                "参见 [source_a5.md](https://example.test/commit/docs/source_a5.md)，本卡保留源码名。",
                "参见 [source_a5.md][src]\n[src]: https://example.test/commit/source_a5.md\n",
                "参见 [current_a5.md](current_a5.md)，这是当前存在的卡片。",
                "`current_a5.md` 文件是本卡。",
                "```python\nold_a5.md  # 仅源码摘录\n```\n",
                "~~~text\n参见 obsolete_a5 卡片\n~~~\n",
                "---\nsources: https://example.test/obsolete_a5.md\n---\n# Current\n",
            ]
            for sample in samples:
                with self.subTest(sample=sample):
                    self.assertEqual([], retired_a5_card_references(sample, card, bundle))

    def test_retired_a5_reference_check_rejects_obsolete_card_references(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            bundle = Path(temporary) / "knowledge"
            card = bundle / "model/inference/concepts/current.md"
            card.parent.mkdir(parents=True)
            (bundle / "ops").mkdir()
            (card.parent / "mla_prolog_950.md").write_text("# Current replacement\n")
            samples = [
                "参见 `mla_prolog_a5.md`。",
                "旧卡 `mla_prolog_a5` 说明了此限制。",
                "尚未生成 `mla_prolog_a5` 正式卡。",
                "详见 model/inference/concepts/mla_prolog_a5。",
                "[旧实现](mla_prolog_a5.md)",
                "[旧实现][old]\n[old]: mla_prolog_a5.md\n",
                "参见 ../mla_prolog_a5.md。",
                "See mla_prolog_a5.md.",
                "参见 `mla_prolog_a5`。",
            ]
            for sample in samples:
                with self.subTest(sample=sample):
                    self.assertTrue(retired_a5_card_references(sample, card, bundle))
            located = "---\ntitle: Example\n---\n\n参见 `mla_prolog_a5.md`。\n"
            self.assertEqual([(5, "mla_prolog_a5.md")], retired_a5_card_references(located, card, bundle))

    def test_retired_a5_reference_check_normalizes_relative_card_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            bundle = Path(temporary) / "knowledge"
            card = bundle / "model/inference/concepts/current.md"
            card.parent.mkdir(parents=True)
            variants = card.parent / "variants"
            variants.mkdir()
            (variants / "current_a5.md").write_text("# Existing relative card\n")
            relative_model = card.parent / "model"
            relative_model.mkdir()
            (relative_model / "current_a5.md").write_text("# Relative directory named model\n")
            for prefix in ("", "./"):
                reference = prefix + "mla_prolog_a5.md"
                with self.subTest(rejected_plain_filename=reference):
                    self.assertEqual([(1, reference)], retired_a5_card_references(f"`{reference}`", card, bundle))
                for reference in (
                    prefix + "variants/mla_prolog_a5.md",
                    prefix + "variants/nested/mla_prolog_a5.md",
                    prefix + "model/mla_prolog_a5.md",
                    prefix + "variants/mla_prolog_a5",
                ):
                    with self.subTest(rejected=reference):
                        text = f"参见旧卡片 `{reference}`。"
                        self.assertEqual([(1, reference)], retired_a5_card_references(text, card, bundle))
                reference = prefix + "variants/mla_prolog_a5.md"
                with self.subTest(rejected_plain_reference=reference):
                    self.assertEqual([(1, reference)], retired_a5_card_references(f"参见 `{reference}`。", card, bundle))
                for text in (
                    f"[旧卡片]({reference})",
                    f"[旧卡片][old]\n[old]: {reference}\n",
                ):
                    with self.subTest(rejected_link=text):
                        self.assertTrue(retired_a5_card_references(text, card, bundle))
                for reference in (
                    prefix + "variants/current_a5.md",
                    prefix + "model/current_a5.md",
                ):
                    with self.subTest(accepted_card=reference):
                        self.assertEqual([], retired_a5_card_references(f"参见卡片 `{reference}`。", card, bundle))
                source = prefix + "csrc/op_kernel/fused_deep_moe_a5"
                with self.subTest(accepted_source=source):
                    self.assertEqual([], retired_a5_card_references(f"见 `{source}` 源码目录。", card, bundle))
                material = prefix + "patterns/domains/port_a3_to_a5.md"
                with self.subTest(accepted_material=material):
                    text = f"promote to canonical OL/P-P entry under `{material}`."
                    self.assertEqual([], retired_a5_card_references(text, card, bundle))

    def test_skill_sources_do_not_contain_agent_vendor_metadata(self) -> None:
        vendor_metadata = sorted(
            path.relative_to(self.root).as_posix()
            for path in (self.root / ".agents/skills").rglob("agents/*")
            if path.is_file()
        )
        self.assertEqual([], vendor_metadata)

    def test_first_content_heading_allows_source_notice_before_h1(self) -> None:
        cases = [('normal', '# Title\n'), ('leading source warning', '> **Source warning**\n\n# Title\n'), ('leading source paragraph', 'Source notice.\n\n# Title\n'), ('backtick code', '```text\n# code only\n```\n# Title\n'), ('tilde code', '~~~text\n# code only\n~~~\n# Title\n')]
        for name, body in cases:
            with self.subTest(name=name):
                self.assertEqual("# Title", first_content_heading(body))

    def test_first_content_heading_rejects_missing_or_later_h1(self) -> None:
        cases = [('H2 before H1', '## Premature\n# Title\n'), ('no heading', 'source notice only\n'), ('only fenced heading', '```text\n# code only\n```\n'), ('empty', '')]
        for name, body in cases:
            with self.subTest(name=name):
                self.assertFalse(first_content_heading(body).startswith("# "))

    def test_explicitly_inactive_refinery_preserves_five_active_specs(self) -> None:
        expected = {"okf.md", "paths.md", "frontmatter.md", "schemas.md", "skills.md"}
        entries = {name: "# Active Spec\n" for name in expected}
        self.assertEqual(expected, active_governance_spec_entries(entries))
        entries["refinery.md"] = (
            self.root / "governance/specs/refinery.md"
        ).read_text(encoding="utf-8")
        self.assertEqual(expected, active_governance_spec_entries(entries))

    def test_spec_filter_rejects_missing_extra_or_active_preview_entries(self) -> None:
        expected = {"okf.md", "paths.md", "frontmatter.md", "schemas.md", "skills.md"}
        entries = {name: "# Active Spec\n" for name in expected}
        preview = (self.root / "governance/specs/refinery.md").read_text(encoding="utf-8")
        self.assertNotEqual(
            expected, active_governance_spec_entries({"refinery.md": preview})
        )
        self.assertNotEqual(
            expected, active_governance_spec_entries({**entries, "unknown.md": preview})
        )
        for marker in ('# 精炼规约(预案)', '第一,这是一份**预览版**', '在仓库接受并通过部署验收(§10)之前一律不启用', '在那之前本文不改变 master 的任何现行治理'):
            with self.subTest(missing_inactive_declaration=marker):
                self.assertNotEqual(
                    expected,
                    active_governance_spec_entries(
                        {**entries, "refinery.md": preview.replace(marker, "", 1)}
                    ),
                )

    def test_markdown_structure(self) -> None:
        failures: list[str] = []
        for document in self.documentation_files():
            text = document.read_text(encoding="utf-8")
            lines = text.splitlines()
            fixed_archive_mirror = self.is_fixed_archive_mirror(text)
            content_start = 0
            if lines and lines[0] == "---":
                try:
                    content_start = lines.index("---", 1) + 1
                except ValueError:
                    failures.append(f"{document.relative_to(self.root)}: unterminated frontmatter")
                    continue
            first = first_content_heading("\n".join(lines[content_start:]))
            if not first.startswith("# "):
                failures.append(f"{document.relative_to(self.root)}: first content heading is not H1")
            if (
                sum(line.startswith("```") for line in lines) % 2
                and not fixed_archive_mirror
            ):
                failures.append(f"{document.relative_to(self.root)}: unbalanced fenced code blocks")
            whitespace_lines = lines
            if fixed_archive_mirror:
                mirror = self.load_module(
                    self.root / ".agents/skills/knowledge-ingest/scripts/fixed_archive_docs.py",
                    "documentation_mirror_whitespace",
                )
                _, navigation = mirror.split_link_suffix(text)
                whitespace_lines = lines[:content_start] + (navigation.splitlines() if navigation else [])
            if any(line != line.rstrip() for line in whitespace_lines):
                failures.append(f"{document.relative_to(self.root)}: trailing whitespace")
        self.assertEqual([], failures)

    def test_external_docs_do_not_expose_skill_script_cli(self) -> None:
        forbidden = (
            "knowledge_query.py",
            "knowledge_ingest.py",
            "knowledge_lint.py",
            "build_graph.py",
            "quick_validate.py",
        )
        failures: list[str] = []
        for document in self.external_documentation_files():
            text = document.read_text(encoding="utf-8")
            for token in forbidden:
                if token in text:
                    failures.append(f"{document.relative_to(self.root)}: {token}")
        self.assertEqual([], failures)

    def test_repository_docs_do_not_describe_an_import_origin(self) -> None:
        forbidden = ("NPU-Kernel-Wiki", "NPU Kernel Wiki", "迁移 pilot", "首批迁移", "旧仓")
        failures: list[str] = []
        for document in self.external_documentation_files():
            # Logs preserve actual source/audit history, not repository positioning.
            if document.is_relative_to(self.root / "logs"):
                continue
            text = document.read_text(encoding="utf-8")
            for token in forbidden:
                if token in text:
                    failures.append(f"{document.relative_to(self.root)}: {token}")
        self.assertEqual([], failures)

    def test_document_archive_fetch_is_portable_and_is_ignored(self) -> None:
        script = (self.root / "get_resources.sh").read_text(encoding="utf-8")
        ignored = (self.root / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("cann-docs-raw/", ignored)
        self.assertIn('${BASH_SOURCE[0]}', script)
        self.assertIn("mktemp -d", script)
        self.assertIn("archive_url", script)
        self.assertIn("--refresh", script)
        self.assertIn('PYTHON_BIN="${CANNBOT_PYTHON:-python3}"', script)
        for non_portable_command in ("readarray", "sha256sum", "realpath"):
            self.assertNotIn(non_portable_command, script)
        self.assertIn("repair_published_code_links", script)
        self.assertIn("repair_fixed_archive.py", script)
        self.assertIn("Refusing to overwrite incomplete source directory", script)

    def test_document_archive_download_refresh_and_failure_preserve_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copy2(self.root / "get_resources.sh", root / "get_resources.sh")
            registry = root / "governance/schemas/registries.yaml"
            registry.parent.mkdir(parents=True)
            registry.write_text("local_sources:\n  cann_docs_raw:\n    archive_url: https://example.invalid/current.tar.gz\n")
            repair = root / ".agents/skills/knowledge-ingest/scripts/repair_fixed_archive.py"
            repair.parent.mkdir(parents=True)
            repair.write_text("raise SystemExit(0)\n")
            source = root / "input/asc-devkit/docs/zh/example.md"
            source.parent.mkdir(parents=True)
            archive = root / "input.tar.gz"
            def package(text):
                source.write_text(text)
                with tarfile.open(archive, "w:gz") as stream:
                    stream.add(root / "input/asc-devkit", arcname="asc-devkit")
            binary = root / "bin"
            binary.mkdir()
            curl = binary / "curl"
            curl.write_text('#!/usr/bin/env bash\nset -eu\nwhile [[ "$1" != "-o" ]]; do shift; done\ncp "$TEST_DOCUMENT_ARCHIVE" "$2"\n')
            curl.chmod(0o755)
            env = {**os.environ, "PATH": str(binary) + os.pathsep + os.environ["PATH"],
                   "TEST_DOCUMENT_ARCHIVE": str(archive)}
            def fetch(*args):
                return subprocess.run(["bash", str(root / "get_resources.sh"), "--docs", *args],
                                      env=env, capture_output=True, text=True)
            package("first publication\n")
            result = fetch()
            self.assertEqual(0, result.returncode, result.stderr)
            restored = root / "cann-docs-raw/asc-devkit/docs/zh/example.md"
            marker = root / "cann-docs-raw/.complete"
            self.assertEqual("first publication\n", restored.read_text())
            self.assertIn("archive_url=https://example.invalid/current.tar.gz", marker.read_text())
            package("changed daily publication\n")
            result = fetch()
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("first publication\n", restored.read_text())
            result = fetch("--refresh")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("changed daily publication\n", restored.read_text())
            archive.write_bytes(b"broken archive")
            result = fetch("--refresh")
            self.assertNotEqual(0, result.returncode)
            self.assertEqual("changed daily publication\n", restored.read_text())
            marker.unlink()
            result = fetch()
            self.assertNotEqual(0, result.returncode)
            self.assertIn("Refusing to overwrite incomplete", result.stderr)

    def test_document_archive_reuses_legacy_marker_without_content_hash_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copy2(self.root / "get_resources.sh", root / "get_resources.sh")
            registry = root / "governance/schemas/registries.yaml"
            registry.parent.mkdir(parents=True)
            registry.write_text("local_sources:\n  cann_docs_raw:\n    archive_url: https://example.invalid/current.tar.gz\n")
            source = root / "cann-docs-raw/docs/example.md"
            source.parent.mkdir(parents=True)
            source.write_text("changed content\n")
            marker = root / "cann-docs-raw/.complete"
            marker.write_text("archive_sha256=old\ntree_sha256=old\n")
            result = subprocess.run(["bash", str(root / "get_resources.sh"), "--docs"],
                                    capture_output=True, text=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("changed content\n", source.read_text())
            self.assertIn("archive_url=https://example.invalid/current.tar.gz", marker.read_text())
            self.assertNotIn("sha256", marker.read_text())

    def test_document_publisher_repairs_allow_changed_counts_but_reject_unknown_tokens(self) -> None:
        module = self.load_module(self.root / ".agents/skills/knowledge-ingest/scripts/repair_fixed_archive.py", "review_repair")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "api/SIMD-API/tensor_api/tensor/tensor.md"
            source = root / relative
            source.parent.mkdir(parents=True)
            prefix = module.UPSTREAM_BASE + str(Path(relative).parent) + "/"
            source.write_text("# Example\n\n```cpp\n" + (prefix + "constexpr int x = 1;\n") * 43 + "```\n")
            self.assertEqual(43, module.repair_tree(root, write=True))
            self.assertEqual(0, module.repair_tree(root, write=False))
            self.assertEqual(0, module.repair_tree(root, write=True))
            source.write_text("# Example\n\n```cpp\n" + prefix + "UnknownToken x;\n```\n")
            before = source.read_bytes()
            with self.assertRaisesRegex(ValueError, "current-directory URLs"):
                module.repair_tree(root, write=True)
            self.assertEqual(before, source.read_bytes())

    def test_ingest_distinguishes_git_and_document_archive_reference(self) -> None:
        skill = (
            self.root / ".agents/skills/knowledge-ingest/SKILL.md"
        ).read_text(encoding="utf-8")
        onboarding = (
            self.root / ".agents/skills/knowledge-ingest/references/source-onboarding.md"
        ).read_text(encoding="utf-8")
        reference = (
            self.root / ".agents/skills/knowledge-ingest/references/official-reference-ingest.md"
        ).read_text(encoding="utf-8")
        incremental = (
            self.root / ".agents/skills/knowledge-ingest/references/incremental-sync.md"
        ).read_text(encoding="utf-8")
        version = (
            self.root / ".agents/skills/knowledge-ingest/references/version-upgrade.md"
        ).read_text(encoding="utf-8")
        spec = (self.root / "governance/specs/skills.md").read_text(encoding="utf-8")

        self.assertIn("Git Reference 批次", skill)
        self.assertIn("文档归档批次不生成 inventory、ledger 或 verification receipt", onboarding)
        self.assertIn("文档归档批次不生成 inventory、ledger 或 verification receipt", reference)
        self.assertIn("文档归档不走本流程", incremental)
        self.assertIn("文档归档刷新后的结构与内容变更", version)
        self.assertIn("文档归档刷新前先保留旧来源", version)
        self.assertIn("文档归档批次按 Registry 的官方 URL 获取", spec)

    def test_documented_tags_are_registered(self) -> None:
        registered = set(self.registries["tags"])
        locations = [
            self.root / "CONTRIBUTING.md",
            self.root / "governance/specs/frontmatter.md",
            self.root / ".agents/skills/knowledge-ingest/SKILL.md",
            self.root / ".agents/skills/knowledge-query/SKILL.md",
            self.root / ".agents/skills/knowledge-lint/SKILL.md",
        ]
        documented = set()
        for path in locations:
            documented.update(TAG_RE.findall(path.read_text(encoding="utf-8")))
        self.assertEqual(set(), documented - registered)

    def test_frontmatter_spec_lists_every_source_role(self) -> None:
        schema = json.loads(
            (self.root / "governance/schemas/frontmatter.schema.json").read_text(encoding="utf-8")
        )
        roles = schema["properties"]["sources"]["items"]["properties"]["role"]["enum"]
        spec = (self.root / "governance/specs/frontmatter.md").read_text(encoding="utf-8")
        self.assertEqual([], [role for role in roles if f"`{role}`" not in spec])

    def test_authoritative_frontmatter_docs_cover_profiles(self) -> None:
        profiles = yaml.safe_load(
            (self.root / "governance/schemas/profiles.yaml").read_text(encoding="utf-8")
        )
        documents = [
            self.root / "governance/specs/frontmatter.md",
            self.root / ".agents/skills/knowledge-ingest/references/frontmatter-profiles.md",
        ]
        for document in documents:
            text = document.read_text(encoding="utf-8")
            with self.subTest(document=document.name):
                for field in profiles["common_required"]:
                    self.assertIn(f"`{field}`", text)
                for profile in profiles["profiles"]:
                    self.assertTrue(
                        f"`{profile}`" in text or f"`{profile}/`" in text,
                        f"{document} does not document profile {profile}",
                    )

    def test_frontmatter_spec_covers_schema_fields_and_enums(self) -> None:
        schema = json.loads(
            (self.root / "governance/schemas/frontmatter.schema.json").read_text(encoding="utf-8")
        )
        spec = (self.root / "governance/specs/frontmatter.md").read_text(encoding="utf-8")
        missing_fields = [field for field in schema["properties"] if f"`{field}`" not in spec]
        self.assertEqual([], missing_fields)
        for field in ("status",):
            with self.subTest(field=field):
                self.assertEqual(
                    [],
                    [value for value in schema["properties"][field]["enum"] if f"`{value}`" not in spec],
                )

    def test_schema_spec_covers_path_contract_identifiers(self) -> None:
        path_spec = (self.root / "governance/specs/paths.md").read_text(encoding="utf-8")
        schema_spec = (self.root / "governance/specs/schemas.md").read_text(encoding="utf-8")
        profiles = yaml.safe_load(
            (self.root / "governance/schemas/profiles.yaml").read_text(encoding="utf-8")
        )
        for section in ("domains", "technologies", "scopes"):
            with self.subTest(section=section):
                self.assertIn(f"`{section}`", schema_spec)
                self.assertEqual(
                    [],
                    [item for item in self.registries[section] if f"`{item}`" not in path_spec],
                )
        self.assertEqual(
            [],
            [profile for profile in profiles["profiles"] if f"`{profile}" not in path_spec],
        )
        path_values: list[str] = []
        for values in self.registries["paths"].values():
            if isinstance(values, dict):
                path_values.extend(values)
                path_values.extend(
                    value for nested in values.values() for value in nested
                )
            else:
                path_values.extend(values)
        self.assertEqual(
            [], [value for value in path_values if f"`{value}`" not in path_spec]
        )

    @staticmethod
    def load_module(path: Path, name: str):
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot import {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    @staticmethod
    def parser_options(parser: ArgumentParser) -> set[str]:
        result: set[str] = set()
        for action in parser._actions:
            result.update(option for option in action.option_strings if option.startswith("--"))
            if isinstance(action, _SubParsersAction):
                for child in action.choices.values():
                    result.update(DocumentationContractTests.parser_options(child))
        return result

    def test_skill_docs_only_use_supported_cli_flags(self) -> None:
        cases = (
            (
                "ingest",
                (
                    (
                        self.root / ".agents/skills/knowledge-ingest/scripts/knowledge_ingest.py",
                        "parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-ingest/scripts/knowledge_graph.py",
                        "parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-ingest/scripts/reference_inventory.py",
                        "parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-ingest/scripts/fixed_archive_docs.py",
                        "parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-ingest/scripts/api_operator_links.py",
                        "parser",
                    ),
                ),
                self.root / ".agents/skills/knowledge-ingest",
            ),
            (
                "query",
                (
                    (
                        self.root / ".agents/skills/knowledge-query/scripts/knowledge_query.py",
                        "build_parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-query/scripts/knowledge_index.py",
                        "parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-query/scripts/retrieval_state.py",
                        "parser",
                    ),
                    (
                        self.root / ".agents/skills/knowledge-query/scripts/retrieval_outcome.py",
                        "parser",
                    ),
                ),
                self.root / ".agents/skills/knowledge-query",
            ),
            (
                "devkit",
                (
                    (self.root / ".agents/skills/query/query-ascendc-capi/scripts/component_search.py", "build_parser"),
                    (self.root / ".agents/skills/query/query-ascendc-capi/scripts/target_coverage.py", "build_parser"),
                ),
                self.root / ".agents/skills/query/query-ascendc-capi",
            ),
            (
                "ascendc_api",
                (
                    (
                        self.root / ".agents/skills/knowledge-query/scripts/knowledge_query.py",
                        "build_parser",
                    ),
                    (
                        self.root / ".agents/skills/ascendc-api-knowledge-query/scripts/resolve_resources.py",
                        "build_parser",
                    ),
                ),
                self.root / ".agents/skills/ascendc-api-knowledge-query",
            ),
            (
                "lint",
                (
                    (
                        self.root / ".agents/skills/knowledge-lint/scripts/knowledge_lint.py",
                        "build_parser",
                    ),
                ),
                self.root / ".agents/skills/knowledge-lint",
            ),
        )
        for name, parsers, docs_root in cases:
            supported: set[str] = set()
            if name == "ingest":
                resource_help = subprocess.run(
                    ["bash", str(self.root / "get_resources.sh"), "--help"],
                    check=True, capture_output=True, text=True,
                )
                supported.update(re.findall(r"--[a-z][a-z0-9-]*", resource_help.stdout))
            for index, (script, parser_factory) in enumerate(parsers):
                module = self.load_module(script, f"documentation_{name}_{index}")
                supported.update(self.parser_options(getattr(module, parser_factory)()))
            documented: set[str] = set()
            for document in docs_root.rglob("*.md"):
                documented.update(re.findall(r"--[a-z][a-z0-9-]*", document.read_text(encoding="utf-8")))
            with self.subTest(skill=name):
                self.assertEqual(set(), documented - supported)

    def test_query_derives_trust_tier_from_okf_verified_events(self) -> None:
        module = self.load_module(
            self.root / ".agents/skills/knowledge-query/scripts/knowledge_query.py",
            "documentation_query_trust",
        )
        self.assertEqual("unverified", module.trust_tier({}))
        self.assertEqual(
            "machine-confirmed",
            module.trust_tier({"verified": {"by": "process:ci", "at": "2026-08-15T08:00:00Z"}}),
        )
        self.assertEqual(
            "human-reviewed",
            module.trust_tier(
                {
                    "verified": [
                        {"by": "process:ci", "at": "2026-08-15T08:00:00Z"},
                        {"by": "human:reviewer", "at": "2026-08-15T09:00:00Z"},
                    ]
                }
            ),
        )

    def test_agent_instruction_files_match(self) -> None:
        agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        claude = (self.root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertEqual(agents, claude)

    def test_is_bundle_path_only_exempts_registered_ascendc_bundles(self) -> None:
        self.assertTrue(
            is_bundle_path(self.root / "knowledge/common/hardware_bundle", self.root)
        )
        self.assertTrue(
            is_bundle_path(self.root / "knowledge/common/hardware_bundle/README.md", self.root)
        )
        self.assertTrue(
            is_bundle_path(self.root / "knowledge/ops/ascendc/wiki_bundle/cards/demo.md", self.root)
        )
        self.assertFalse(
            is_bundle_path(self.root / "knowledge/ops/ascendc/hardware_bundle/README.md", self.root)
        )
        self.assertFalse(
            is_bundle_path(self.root / "knowledge/common/platforms/hardware_bundle/guide.md", self.root)
        )
        self.assertFalse(
            is_bundle_path(Path("/tmp/hardware_bundle/other/guide.md"), self.root)
        )
        self.assertFalse(
            is_bundle_path(Path("/tmp/hardware_bundle/other/guide.md"))
        )
        self.assertFalse(
            is_bundle_path(
                self.root / "knowledge/ops/ascendc/apis/wiki_bundle/guide.md",
                self.root,
            )
        )
        self.assertFalse(
            is_bundle_path(Path("knowledge/ops/ascendc/apis/wiki_bundle/guide.md"))
        )

    def test_ascendc_bundles_exempted_across_all_consumers(self) -> None:
        query_scripts = self.root / ".agents/skills/knowledge-query/scripts"
        if str(query_scripts) not in sys.path:
            sys.path.insert(0, str(query_scripts))
        from retrieval.index import _card_files

        lint_scripts = self.root / ".agents/skills/knowledge-lint/scripts"
        if str(lint_scripts) not in sys.path:
            sys.path.insert(0, str(lint_scripts))
        import content_check as cc

        cards = _card_files(self.root)
        self.assertGreater(len(cards), 10000, "expected full governed corpus to remain indexed")
        leaked = [
            path.relative_to(self.root).as_posix()
            for path in cards
            if is_bundle_path(path, self.root)
            or "hardware_bundle" in path.parts
            or "wiki_bundle" in path.parts
        ]
        self.assertEqual(leaked, [], f"bundle files leaked into retrieval index: {leaked[:5]}")

        lint_script = self.root / ".agents/skills/knowledge-lint/scripts/knowledge_lint.py"
        ingest_script = self.root / ".agents/skills/knowledge-ingest/scripts/knowledge_ingest.py"

        # Synthetic repo test ensures all 4 consumers exempt registered bundles
        # even before the bundle contents are materialized in PR 2/2.
        with tempfile.TemporaryDirectory() as td:
            fake_root = Path(td)
            shutil.copytree(self.root / "governance", fake_root / "governance")
            (fake_root / "artifacts/graphs").mkdir(parents=True, exist_ok=True)
            hw_readme = fake_root / "knowledge/common/hardware_bundle/README.md"
            wiki_readme = fake_root / "knowledge/ops/ascendc/wiki_bundle/README.md"
            hw_readme.parent.mkdir(parents=True, exist_ok=True)
            wiki_readme.parent.mkdir(parents=True, exist_ok=True)
            hw_readme.write_text("# Hardware Bundle\n\nNo OKF frontmatter.\n", encoding="utf-8")
            wiki_readme.write_text("# Wiki Bundle\n\nNo OKF frontmatter.\n", encoding="utf-8")

            self.assertEqual(_card_files(fake_root), [])

            lint_proc = subprocess.run(
                [
                    sys.executable,
                    str(lint_script),
                    "--knowledge-root",
                    str(fake_root),
                    "--card",
                    "knowledge/common/hardware_bundle/README.md",
                ],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                lint_proc.returncode,
                0,
                f"knowledge_lint failed to exempt hardware_bundle README: {lint_proc.stdout}{lint_proc.stderr}",
            )

            selected = cc.select_pages(
                fake_root,
                [
                    "knowledge/common/hardware_bundle/README.md",
                    "knowledge/ops/ascendc/wiki_bundle/README.md",
                ],
            )
            self.assertEqual(selected, [], f"content_check selected exempt bundle pages: {selected}")

            graph_proc = subprocess.run(
                [
                    sys.executable,
                    str(ingest_script),
                    "--knowledge-root",
                    str(fake_root),
                    "build-graph",
                ],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                graph_proc.returncode,
                0,
                f"knowledge_ingest build-graph failed on exempt bundles: {graph_proc.stdout}{graph_proc.stderr}",
            )
            self.assertTrue((fake_root / "artifacts/graphs/graph.json").is_file())

        # Also verify GraphCheck on the live repository root.
        graph_script = self.root / ".gitcode/scripts/graph_check.py"
        with tempfile.TemporaryDirectory() as td:
            graph_out = Path(td) / "graph.json"
            graph_proc = subprocess.run(
                [sys.executable, str(graph_script), "--repo-root", str(self.root), "--output", str(graph_out)],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                graph_proc.returncode,
                0,
                f"GraphCheck failed (bundle exemption drift?): {graph_proc.stdout}{graph_proc.stderr}",
            )
            self.assertTrue(graph_out.is_file())

    def test_ascendc_bundle_admission_gate(self) -> None:
        bundle_specs = (
            ("hardware_bundle", self.root / "knowledge/common/hardware_bundle"),
            ("wiki_bundle", self.root / "knowledge/ops/ascendc/wiki_bundle"),
        )
        if not any(
            (path / "bundle.json").is_file() or (path / "check_bundle.py").is_file()
            for _, path in bundle_specs
        ):
            self.skipTest("Registered bundles not materialized yet")
        shared_spec = self.root / "knowledge/common/skill-spec.json"
        self.assertTrue(shared_spec.is_file(), f"missing shared skill spec: {shared_spec}")
        expected_sha = hashlib.sha256(shared_spec.read_bytes()).hexdigest()
        spec_shas: dict[str, str] = {}
        seen_skills: set[str] = set()
        for bundle_name, bundle_dir in bundle_specs:
            self.assertFalse(
                (bundle_dir / "skill-spec.json").exists(),
                f"duplicate skill-spec.json must not exist inside {bundle_name}/; use shared knowledge/common/skill-spec.json",
            )
            gate = bundle_dir / "check_bundle.py"
            self.assertTrue(gate.is_file(), f"missing bundle admission gate: {gate}")
            result = subprocess.run(
                [sys.executable, str(gate), "--json"],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertTrue(payload.get("ok"), payload)
            self.assertEqual(payload.get("issue_count"), 0, payload)
            spec_shas[bundle_name] = str(payload.get("spec_sha256") or "")
            self.assertEqual(spec_shas[bundle_name], expected_sha, f"{bundle_name} did not load shared skill-spec.json")
            bundle_skills = set(payload.get("skills") or [])
            self.assertTrue(bundle_skills, f"{bundle_name} must declare at least one query skill")
            self.assertEqual(seen_skills & bundle_skills, set(), f"duplicate skill across bundles: {seen_skills & bundle_skills}")
            seen_skills |= bundle_skills
        self.assertEqual(set(spec_shas.values()), {expected_sha}, f"skill-spec.json drift across bundles: {spec_shas}")


if __name__ == "__main__":
    unittest.main()
