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

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEVKIT = "query-ascendc-capi"
DEVKIT_SOURCE = Path(".agents/skills/query") / DEVKIT
QUERY_SKILLS = {"knowledge-query", "ascendc-api-knowledge-query", "runtime-api-knowledge-query"}
CONTRIBUTOR_SKILLS = QUERY_SKILLS | {
    "knowledge-ingest", "knowledge-lint", "ops-knowledge-vv-ingest", "ops-knowledge-cv-ingest",
}


class DevkitInstallerTests(unittest.TestCase):
    def make_repository(self, root: Path, *, with_knowledge: bool = False) -> None:
        root.mkdir()
        shutil.copy2(ROOT / "install.sh", root / "install.sh")
        (root / "requirements.txt").write_text("\n", encoding="utf-8")
        registry = root / "governance/schemas/registries.yaml"
        registry.parent.mkdir(parents=True)
        registry.write_text("platforms:\n  a2: {}\n  a3: {}\n  '950': {}\n", encoding="utf-8")
        (registry.parent / "component_search.yaml").write_text("{}\n", encoding="utf-8")
        devkit = root / DEVKIT_SOURCE
        (devkit / "scripts").mkdir(parents=True)
        (devkit / "SKILL.md").write_text("fixture\n", encoding="utf-8")
        (devkit / "scripts/component_search.py").write_text(
            "raise SystemExit('component preparation must be lazy')\n", encoding="utf-8"
        )
        (root / "get_resources.sh").write_text(
            "#!/usr/bin/env bash\necho 'knowledge resources must not be fetched' >&2\nexit 91\n",
            encoding="utf-8",
        )
        if with_knowledge:
            (root / "knowledge").mkdir()
            (root / "knowledge/index.md").write_text("# Fixture\n", encoding="utf-8")
            for name in CONTRIBUTOR_SKILLS:
                skill = root / ".agents/skills" / name
                skill.mkdir()
                (skill / "SKILL.md").write_text("fixture\n", encoding="utf-8")
            scripts = root / ".agents/skills/knowledge-query/scripts"
            scripts.mkdir()
            (scripts / "knowledge_index.py").write_text(
                "from pathlib import Path\n"
                "Path(__file__).resolve().parents[4].joinpath('index-used').touch()\n",
                encoding="utf-8",
            )

    def install(self, repository: Path, project: Path, agent: str = "codex", *arguments: str):
        environment = os.environ.copy()
        environment.pop("CANNBOT_KNOWLEDGE_PLATFORM", None)
        environment.pop("CANNBOT_KNOWLEDGE_INSTALL_ROOT", None)
        return subprocess.run(
            ["bash", str(repository / "install.sh"), agent, str(project), *arguments],
            check=False, text=True, capture_output=True, env=environment,
        )

    def assert_prompt_routes_exist(self, project: Path, prompt: Path) -> str:
        content = prompt.read_text(encoding="utf-8")
        routes = re.findall(r"`(\.agents/skills/[^`]+/SKILL\.md)`", content)
        self.assertIn(f".agents/skills/{DEVKIT}/SKILL.md", routes)
        for route in routes:
            self.assertTrue((project / route).is_file(), route)
        self.assertIn("仅支持 950", content)
        self.assertIn("A2/A3", content)
        return content

    def test_devkit_installs_without_query_or_eager_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository)
            project.mkdir()
            result = self.install(repository, project, "codex", "devkit")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual({DEVKIT}, {path.name for path in (project / ".agents/skills").iterdir()})
            self.assertEqual(repository / DEVKIT_SOURCE,
                             (project / ".agents/skills" / DEVKIT).resolve())
            config = (project / ".cannbot/knowledge.env").read_text(encoding="utf-8")
            self.assertIn("CANNBOT_KNOWLEDGE_PROFILE=devkit", config)
            self.assertNotIn("CANNBOT_KNOWLEDGE_PLATFORM", config)
            prompt = self.assert_prompt_routes_exist(project, project / "AGENTS.md")
            self.assertIn("超出本 Skill 范围", prompt)
            self.assertNotIn("Preparing knowledge search index", result.stdout)
            self.assertFalse((repository / "artifacts").exists())

    def test_devkit_does_not_even_verify_an_available_knowledge_index(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository, with_knowledge=True)
            project.mkdir()
            result = self.install(repository, project, "codex", "devkit")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertFalse((repository / "index-used").exists())

    def test_rename_cleans_only_managed_legacy_links(self) -> None:
        legacy = "ascendc-devkit-search"
        for ownership in ("managed", "user-directory", "external-link"):
            with self.subTest(ownership=ownership), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                repository, project = base / "repository", base / "project"
                self.make_repository(repository)
                canonical = project / ".agents/skills" / legacy
                canonical.parent.mkdir(parents=True)
                if ownership == "managed":
                    # Updating the source checkout has already moved this target.
                    canonical.symlink_to(repository / ".agents/skills" / legacy, target_is_directory=True)
                    self.assertFalse(canonical.exists())
                else:
                    owned = canonical if ownership == "user-directory" else base / "external"
                    owned.mkdir()
                    (owned / "SKILL.md").write_text("user Skill\n", encoding="utf-8")
                    if ownership == "external-link":
                        canonical.symlink_to(owned, target_is_directory=True)
                adapter = project / ".claude/skills" / legacy
                adapter.parent.mkdir(parents=True)
                adapter.symlink_to(canonical, target_is_directory=True)

                result = self.install(repository, project, "claude", "devkit")
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(repository / DEVKIT_SOURCE,
                                 (project / ".agents/skills" / DEVKIT).resolve())
                prompt = self.assert_prompt_routes_exist(project, project / "CLAUDE.md")
                self.assertNotIn(legacy, prompt)
                if ownership == "managed":
                    self.assertFalse(canonical.is_symlink())
                    self.assertFalse(adapter.is_symlink())
                else:
                    self.assertEqual("user Skill\n", (canonical / "SKILL.md").read_text())
                    self.assertTrue(adapter.is_symlink())

    def test_devkit_supports_each_client_adapter(self) -> None:
        clients = {
            "codex": (None, "AGENTS.md"),
            "claude": (".claude/skills", "CLAUDE.md"),
            "opencode": (".opencode/skills", "AGENTS.md"),
            "trae": (".trae/skills", ".trae/rules/cannbot-knowledge.md"),
            "cursor": (".cursor/skills", "AGENTS.md"),
            "copilot": (".github/skills", ".github/copilot-instructions.md"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository = base / "repository"
            self.make_repository(repository)
            for client, (adapter, prompt_name) in clients.items():
                with self.subTest(client=client):
                    project = base / client
                    project.mkdir()
                    result = self.install(repository, project, client, "devkit")
                    self.assertEqual(0, result.returncode, result.stderr)
                    prompt = self.assert_prompt_routes_exist(project, project / prompt_name)
                    if adapter:
                        link = project / adapter / DEVKIT
                        self.assertEqual(str(project / ".agents/skills" / DEVKIT), os.readlink(link))
                    if client == "trae":
                        self.assertTrue(prompt.startswith("---\nalwaysApply: true\n---\n"))

    def test_devkit_preserves_explicit_and_existing_non_950_platforms(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository = base / "repository"
            self.make_repository(repository)
            for platform, explicit in (("a2", True), ("a3", False)):
                with self.subTest(platform=platform, explicit=explicit):
                    project = base / platform
                    project.mkdir()
                    arguments = ["devkit"]
                    if explicit:
                        arguments += ["--platform", platform]
                    else:
                        config = project / ".cannbot/knowledge.env"
                        config.parent.mkdir()
                        config.write_text(f"export CANNBOT_KNOWLEDGE_PLATFORM={platform}\n", encoding="utf-8")
                    result = self.install(repository, project, "codex", *arguments)
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertIn(f"CANNBOT_KNOWLEDGE_PLATFORM={platform}",
                                  (project / ".cannbot/knowledge.env").read_text())
                    prompt = self.assert_prompt_routes_exist(project, project / "AGENTS.md")
                    self.assertIn("A2/A3 不调用", prompt)

    def test_prompt_reinstall_recovers_devkit_profile_without_query(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository)
            project.mkdir()
            prompt = project / "AGENTS.md"
            prompt.write_text("user rules\n", encoding="utf-8")
            prompt.chmod(0o640)
            installed = self.install(repository, project, "codex", "devkit")
            self.assertEqual(0, installed.returncode, installed.stderr)
            reinstalled = self.install(repository, project, "codex", "--prompt-action", "reinstall")
            self.assertEqual(0, reinstalled.returncode, reinstalled.stderr)
            text = self.assert_prompt_routes_exist(project, prompt)
            self.assertTrue(text.startswith("user rules\n"))
            self.assertEqual(1, text.count("<!-- cannbot-knowledge:start -->"))
            self.assertEqual(0o640, prompt.stat().st_mode & 0o777)
            uninstalled = self.install(repository, project, "codex", "--prompt-action", "uninstall")
            self.assertEqual(0, uninstalled.returncode, uninstalled.stderr)
            self.assertEqual("user rules", prompt.read_text())
            self.assertTrue((project / ".agents/skills" / DEVKIT).is_symlink())

    def test_profile_switch_cleans_managed_links_and_refreshes_all_prompts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository, with_knowledge=True)
            project.mkdir()
            for client in ("claude", "opencode"):
                installed = self.install(repository, project, client, "contributor", "--skip-resources")
                self.assertEqual(0, installed.returncode, installed.stderr)
            (repository / "index-used").unlink()
            changed = self.install(repository, project, "codex", "devkit")
            self.assertEqual(0, changed.returncode, changed.stderr)
            self.assertFalse((repository / "index-used").exists())
            self.assertEqual({DEVKIT}, {path.name for path in (project / ".agents/skills").iterdir()})
            for adapter in (".claude/skills", ".opencode/skills"):
                self.assertEqual([], list((project / adapter).iterdir()))
            for prompt in ("AGENTS.md", "CLAUDE.md"):
                content = self.assert_prompt_routes_exist(project, project / prompt)
                self.assertNotIn("贡献者附加流程", content)
            restored = self.install(repository, project, "claude", "consumer", "--skip-resources")
            self.assertEqual(0, restored.returncode, restored.stderr)
            self.assertEqual(QUERY_SKILLS, {path.name for path in (project / ".agents/skills").iterdir()})
            for prompt in ("AGENTS.md", "CLAUDE.md"):
                self.assertNotIn(f".agents/skills/{DEVKIT}/SKILL.md", (project / prompt).read_text())

    def test_devkit_preserves_unmanaged_query_without_adding_card_routes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository)
            canonical = project / ".agents/skills"
            canonical.mkdir(parents=True)
            for name in QUERY_SKILLS:
                external = base / name
                external.mkdir()
                (external / "SKILL.md").write_text("user Skill\n", encoding="utf-8")
                (canonical / name).symlink_to(external, target_is_directory=True)
            installed = self.install(repository, project, "codex", "devkit")
            self.assertEqual(0, installed.returncode, installed.stderr)
            for name in QUERY_SKILLS:
                self.assertEqual("user Skill\n", (canonical / name / "SKILL.md").read_text())
            content = self.assert_prompt_routes_exist(project, project / "AGENTS.md")
            routes = re.findall(r"`(\.agents/skills/[^`]+/SKILL\.md)`", content)
            self.assertEqual([f".agents/skills/{DEVKIT}/SKILL.md"], routes)

    def test_devkit_rejects_mcp_before_changing_project(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository)
            project.mkdir()
            for option in ("--with-mcp", "--with-mcp=true"):
                with self.subTest(option=option):
                    result = self.install(repository, project, "codex", "devkit", option)
                    self.assertEqual(2, result.returncode)
                    self.assertIn("devkit", result.stderr)
                    self.assertIn("MCP", result.stderr)
                    self.assertEqual([], list(project.iterdir()))

    def test_devkit_does_not_route_to_api_skills_without_their_query_dependency(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            repository, project = base / "repository", base / "project"
            self.make_repository(repository)
            for name in QUERY_SKILLS - {"knowledge-query"}:
                skill = project / ".agents/skills" / name
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text("requires knowledge-query\n", encoding="utf-8")
            result = self.install(repository, project, "codex", "devkit")
            self.assertEqual(0, result.returncode, result.stderr)
            prompt = self.assert_prompt_routes_exist(project, project / "AGENTS.md")
            routes = re.findall(r"`(\.agents/skills/[^`]+/SKILL\.md)`", prompt)
            self.assertEqual([f".agents/skills/{DEVKIT}/SKILL.md"], routes)

    def test_missing_devkit_source_in_local_checkout_does_not_trigger_a_clone(self) -> None:
        for missing in ("directory", "skill-document"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                repository, project = base / "repository", base / "project"
                self.make_repository(repository, with_knowledge=True)
                source = repository / DEVKIT_SOURCE
                if missing == "directory":
                    shutil.rmtree(source)
                else:
                    (source / "SKILL.md").unlink()
                project.mkdir()
                result = self.install(repository, project, "codex", "devkit",
                                      "--repository-url", str(base / "nonexistent-upstream"))
                self.assertEqual(2, result.returncode, result.stderr)
                self.assertIn("missing skill source", result.stderr)
                self.assertNotIn("Cloning", result.stdout)
                self.assertEqual([], list(project.iterdir()))


if __name__ == "__main__":
    unittest.main()
