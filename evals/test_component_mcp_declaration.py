# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------
"""Component-owned MCP declaration compatibility with the existing search CLI.

These tests do not implement or exercise an MCP server. They check registration,
complete CLI coverage and the forwarding contract supplied to its maintainers.
"""
from __future__ import annotations

from argparse import _SubParsersAction
from copy import deepcopy
import json
from pathlib import Path
import unittest
import subprocess
import sys

import yaml

from evals.test_devkit_enhancement import DevkitOfflineCase, REGISTRY, component_search


ROOT = Path(__file__).resolve().parents[1]
ENTRY = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))["components"]["ascendc-devkit"]
TOOL_PATH = REGISTRY.parent / ENTRY["mcp"]["tool"]
TOOL = yaml.safe_load(TOOL_PATH.read_text(encoding="utf-8"))
SCHEMA = TOOL["inputSchema"]
PUBLIC = {"platform", "cann_version", "arch", "view"}
PRIVATE = {"help", "knowledge_root", "registry", "component", "archive_url", "session_id", "refresh", "output", "no_prepare"}


def cli_arguments(arguments):
    """Exercise the proposed name mapping; this is a test helper, not a server."""
    result = ["search"]
    for name, value in arguments.items():
        flag = "--" + name.replace("_", "-")
        if isinstance(value, bool):
            if value:
                result.append(flag)
        elif isinstance(value, list):
            result.extend([flag, *value])
        else:
            result.extend([flag, str(value)])
    return result


class ComponentMCPDeclarationTests(unittest.TestCase):
    def test_registry_reference_stays_inside_tool_directory(self):
        relative = Path(ENTRY["mcp"]["tool"])
        self.assertEqual(relative.parts[0], "component_mcp_tools")
        self.assertFalse(relative.is_absolute())
        self.assertNotIn("..", relative.parts)
        self.assertFalse(TOOL_PATH.is_symlink())
        self.assertTrue(TOOL_PATH.is_file())
        self.assertEqual(ENTRY["status"], "active")
        self.assertEqual(TOOL["name"], "query_ascendc_capi")
        self.assertEqual(set(TOOL), {"name", "description", "inputSchema"})
        entrypoint = ROOT / ENTRY["mcp"]["entrypoint"]
        self.assertEqual(entrypoint.suffix, ".py")
        self.assertTrue(entrypoint.is_file())
        self.assertFalse(entrypoint.is_symlink())
        self.assertTrue(entrypoint.resolve().is_relative_to(ROOT))

    def test_every_query_dimension_is_exposed_without_private_controls(self):
        parser = component_search.build_parser()
        subparsers = next(action for action in parser._actions if isinstance(action, _SubParsersAction))
        actions = {action.dest: action for action in subparsers.choices["search"]._actions}
        expected = set(actions) - PRIVATE
        self.assertEqual(set(SCHEMA["properties"]), expected)
        self.assertEqual(set(SCHEMA["required"]), {"platform", "cann_version"})
        self.assertFalse(SCHEMA["additionalProperties"])
        self.assertNotIn("api", SCHEMA["required"])
        self.assertNotIn("filters", ENTRY["search"])

    def test_schema_types_choices_and_defaults_match_cli(self):
        properties = SCHEMA["properties"]
        for name in component_search.STRING_FILTERS:
            self.assertEqual(properties[name]["type"], "string", name)
        self.assertEqual(properties["keywords"]["type"], "array")
        self.assertEqual(properties["keywords"]["minItems"], 1)
        self.assertEqual(properties["convert"]["minItems"], 2)
        self.assertEqual(properties["convert"]["maxItems"], 2)
        self.assertEqual(properties["reverse"]["type"], "boolean")
        self.assertEqual(properties["limit"]["type"], "integer")
        self.assertEqual(properties["limit"]["minimum"], 1)
        for kind in properties["kind"]["enum"]:
            component_search.validate_filters({"kind": kind})
        for view in properties["view"]["enum"]:
            parsed = component_search.build_parser().parse_args(["search", "--view", view])
            self.assertEqual(parsed.view, view)
        parsed = component_search.build_parser().parse_args(["search"])
        self.assertEqual(properties["view"]["default"], parsed.view)
        self.assertEqual(properties["reverse"]["default"], parsed.reverse)
        self.assertNotIn("default", properties["limit"])

    def test_known_and_unknown_api_queries_forward_every_supported_dimension(self):
        cases = (
            {"api": "asc_abs"},
            {"operation": "copy", "keywords": ["GM", "UB"]},
            {"stage": "compute", "category": "vector", "api_class": "math", "dtype": "half",
             "kw": "abs", "feature": "mask", "changed_in": "9.2.0", "convert": ["float", "half"],
             "deps_of": "asc_abs", "kind": "constrained_by", "reverse": True,
             "param": "count", "enum": "mode", "limit": 5},
            {"gap": "同步", "limit": 5},
            {},
        )
        for query in cases:
            with self.subTest(query=query):
                arguments = {"platform": "950", "cann_version": "9.3.0-beta.1", "arch": "3510",
                             "view": "summary", **query}
                parsed = component_search.build_parser().parse_args(cli_arguments(arguments))
                filters = component_search._filters_from_args(parsed)
                self.assertEqual(filters, query)
                component_search.validate_filters(filters)
                self.assertEqual(parsed.cann_version, arguments["cann_version"])

    def test_gap_keeps_the_existing_combination_error(self):
        for extra in ({"api": "asc_abs"}, {"keywords": ["GM"]}, {"reverse": True}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "cannot be combined"):
                component_search.validate_filters({"gap": "同步", **extra})

    def test_registration_preserves_index_identity_and_local_registry_acceptance(self):
        baseline = deepcopy(ENTRY)
        baseline.pop("mcp")
        self.assertEqual(component_search.cache_contract_digest(ENTRY), component_search.cache_contract_digest(baseline))
        component_search.validate_component_entry("ascendc-devkit", ENTRY)


class ComponentMCPForwardingTests(DevkitOfflineCase):
    def test_public_arguments_produce_the_same_native_results_as_local_search(self):
        entrypoint = ROOT / ENTRY["mcp"]["entrypoint"]
        common = ["--knowledge-root", str(self.knowledge_root), "--registry", str(REGISTRY)]
        target = ["--platform", "950", "--cann-version", "9.2.0"]
        session = ["--archive-url", self.server.url, "--session-id", "mcp-declaration"]

        def invoke(args):
            proc = subprocess.run([sys.executable, str(entrypoint), *args, *common],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        self.assert_status(invoke(["prepare", *target, *session]), "ready")
        self.server.requests.clear()
        for query, flags in (
            ({"api": "asc_abs"}, ["--api", "asc_abs"]),
            ({"operation": "copy", "keywords": ["GM", "UB"], "limit": 10},
             ["--operation", "copy", "--keywords", "GM", "UB", "--limit", "10"]),
            ({"gap": "同步", "limit": 5}, ["--gap", "同步", "--limit", "5"]),
        ):
            for view in ("full", "summary"):
                with self.subTest(query=query, view=view):
                    arguments = {"platform": "950", "cann_version": "9.2.0", "view": view, **query}
                    local = invoke(["search", *target, *session, "--view", view, *flags])
                    forwarded = invoke([*cli_arguments(arguments), "--no-prepare"])
                    self.assertEqual(forwarded.get("schema"), "asc-search-results/1", forwarded)
                    self.assertEqual(forwarded, local)
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()
