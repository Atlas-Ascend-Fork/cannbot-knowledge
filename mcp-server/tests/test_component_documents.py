#!/usr/bin/env python3
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with
# the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Shared read tool for component search hits, through the real MCP SDK client.

A search hit carries a server-issued document_id only when the server could
bind its original entry; read_component_document turns that identifier into
the component's own read-only CLI call. The stub component below follows the
component CLI contract (search and read behind the fixed server options) and
scripts its read outcome from a file, so no official archive is involved.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "mcp-server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import component_documents  # noqa: E402
import server  # noqa: E402

READ = "read_component_document"
DECLARATION = {
    "name": "demo_lookup",
    "description": "Minimal component with one readable hit and one gap.",
    "inputSchema": {"type": "object", "additionalProperties": False,
                    "required": ["query"], "properties": {"query": {"type": "string"}}},
}
STUB = textwrap.dedent(
    '''\
    """Offline stub component: one readable hit and a scripted read-only outcome."""
    import hashlib
    import json
    import sys
    from pathlib import Path

    options = sys.argv[1:]
    root = Path(options[options.index("--knowledge-root") + 1])
    mode = (root / "demo/mode").read_text().strip()
    identity = {"source_commit": "artifact:" + "a" * 64, "platform": "950", "cann_version": "9.2.0",
                "arch": "3510"}
    if mode.startswith("rc0:"):
        # A well-formed envelope that still reports a failure, behind exit code 0.
        failure = {"error": {"status": "error"}, "not_ready": {"status": "not_ready"},
                   "unavailable": {"status": "unavailable"}, "error_kind": {"error_kind": "invalid_request"}}[mode[4:]]
        print(json.dumps({**identity, "schema": "demo/1", "results": [], "files": [], **failure}))
        raise SystemExit(0)
    if options[0] == "search":
        if mode == "search_not_ready":
            print(json.dumps({"status": "not_ready", "reason": "prepare.lock " + str(root)}))
            raise SystemExit(1)
        if mode == "search_invalid":
            print(json.dumps({"status": "error", "error_kind": "invalid_request",
                              "error": "cli detail " + str(root)}))
            raise SystemExit(2)
        if mode.startswith("search_protocol:"):
            # Exit code 0 behind an envelope that is not a native result list.
            payload = {**identity, "schema": "demo-results/1", "count": 2, "results": [
                {"path": "docs/api/demo.md"}, {"gap_id": "gap-1"}]}
            payload.update({"null": {"results": None}, "row": {"results": [1]}, "schema": {"schema": ""},
                            "count": {"count": 1}, "bool": {"count": True}}[mode[16:]])
            print(json.dumps(payload))
            raise SystemExit(0)
        print(json.dumps({**identity, "schema": "demo-results/1", "count": 2, "results": [
            {"path": "docs/api/demo.md", "local_path": str(root / "docs/api/demo.md")}, {"gap_id": "gap-1"}],
            "index": {"marker": "payload-index-detail"}, "request_sha256": "payload-request-detail"}))
    elif mode == "ok":
        text = (root / "docs/api/demo.md").read_text()
        print(json.dumps({**identity, "schema": "demo-evidence/1", "root": str(root), "missing_links": [],
                          "files": [{"path": "docs/api/demo.md", "local_path": str(root / "docs/api/demo.md"),
                                     "sha256": hashlib.sha256(text.encode()).hexdigest(), "line_count": 2,
                                     "complete": True, "text": text, "origin": "selected"}],
                          "received": options}))
    elif mode.startswith("evidence:"):
        # Exit code 0 behind evidence that differs from the binding, the budget or its own hash.
        text = (root / "docs/api/demo.md").read_text()
        page = {"path": "docs/api/demo.md", "sha256": hashlib.sha256(text.encode()).hexdigest(),
                "complete": True, "text": text}
        evidence = {**identity, "schema": "demo-evidence/1", "root": str(root), "files": [page]}
        if mode == "evidence:identity":
            evidence["platform"] = "930"
        else:
            page.update({"hash": {"sha256": "0" * 64}, "incomplete": {"complete": False},
                         "missing": {"sha256": None}, "path": {"text": text + str(root)}}[mode[9:]])
        print(json.dumps(evidence))
    elif mode.startswith("files:"):
        # Exit code 0 with evidence that is not the bound document exactly once.
        pages = {"other": [{"path": "docs/api/other.md"}],
                 "many": [{"path": "docs/api/demo.md"}, {"path": "docs/api/other.md"}], "none": []}[mode[6:]]
        print(json.dumps({**identity, "schema": "demo-evidence/1", "files": pages}))
        raise SystemExit(0)
    elif mode == "too_large":
        print(json.dumps({"status": "error", "error_kind": "invalid_request",
                          "error": "evidence byte budget exceeded " + str(root)}))
        raise SystemExit(2)
    else:
        print(json.dumps({"status": mode, "reason": "server detail " + str(root)}))
        raise SystemExit(1)
    '''
)
TEXT = "# demo\nbody\n"


def sdk_call(name: str, arguments: object) -> object:
    from mcp import Client

    async def call() -> object:
        async with Client(server.mcp_server) as client:
            return await client.call_tool(name, arguments)  # type: ignore[arg-type]

    return asyncio.run(call())


def sdk_tools() -> list:
    from mcp import Client

    async def listed() -> list:
        async with Client(server.mcp_server) as client:
            return (await client.list_tools()).tools

    return asyncio.run(listed())


def text_of(result: object) -> str:
    return "\n".join(block.text for block in result.content)  # type: ignore[attr-defined]


def kind_of(result: object) -> str:
    return result.structured_content["error_kind"]  # type: ignore[attr-defined]


class ComponentDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        root = self.base / "knowledge"
        self.root = root
        tools = root / "governance/schemas/component_mcp_tools"
        tools.mkdir(parents=True)
        (root / "governance/schemas/component_search.yaml").write_text(yaml.safe_dump({
            "schema": "component-search/1",
            "components": {"demo": {"status": "active", "mcp": {
                "tool": "component_mcp_tools/demo.yaml", "entrypoint": "demo/component.py"}}},
        }), encoding="utf-8")
        (tools / "demo.yaml").write_text(yaml.safe_dump(DECLARATION), encoding="utf-8")
        (root / "demo").mkdir()
        (root / "demo/component.py").write_text(STUB, encoding="utf-8")
        (root / "docs/api").mkdir(parents=True)
        (root / "docs/api/demo.md").write_text(TEXT, encoding="utf-8")
        self.set_mode("ok")
        saved = (server._COMPONENT_TOOLS, server._COMPONENT_ROOT, server._COMPONENT_SECRETS)
        self.addCleanup(lambda: (
            setattr(server, "_COMPONENT_TOOLS", saved[0]),
            setattr(server, "_COMPONENT_ROOT", saved[1]),
            setattr(server, "_COMPONENT_SECRETS", saved[2]),
        ))
        server.enable_component_tools(root)

    def set_mode(self, mode: str) -> None:
        (self.root / "demo/mode").write_text(mode, encoding="utf-8")

    def search(self) -> object:
        return sdk_call("demo_lookup", {"query": "anything"})

    def document_id(self) -> str:
        result = self.search()
        self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        return result.structured_content["results"][0]["document_id"]  # type: ignore[attr-defined]

    def assert_no_server_paths(self, result: object) -> None:
        exposed = text_of(result) + json.dumps(getattr(result, "structured_content", ""))
        self.assertNotIn(str(self.base), exposed)
        self.assertNotIn("local_path", exposed)

    def test_hit_reads_its_original_document_through_the_shared_tool(self) -> None:
        listed = [tool.name for tool in sdk_tools()]
        self.assertEqual(listed.count(READ), 1)
        self.assertEqual(set(sdk_tools()[listed.index(READ)].input_schema["properties"]),
                         {"document_id", "max_bytes"})
        result = self.search()
        hit, gap = result.structured_content["results"]  # type: ignore[attr-defined]
        self.assertEqual(hit["path"], "docs/api/demo.md")
        self.assertIsInstance(hit["document_id"], str)
        self.assertNotIn("document_id", gap)
        self.assert_no_server_paths(result)
        read = sdk_call(READ, {"document_id": hit["document_id"], "max_bytes": 4096})
        self.assertFalse(read.is_error, text_of(read))  # type: ignore[attr-defined]
        page = read.structured_content["files"][0]  # type: ignore[attr-defined]
        self.assertEqual(page["path"], "docs/api/demo.md")
        self.assertEqual(page["text"], TEXT)
        self.assertEqual(page["sha256"], hashlib.sha256(TEXT.encode()).hexdigest())
        self.assertIs(page["complete"], True)
        self.assertEqual(read.structured_content["source_commit"], "artifact:" + "a" * 64)  # type: ignore[attr-defined]
        self.assertEqual(json.loads(text_of(read)), read.structured_content)  # type: ignore[attr-defined]
        received = read.structured_content["received"]  # type: ignore[attr-defined]
        self.assertEqual(received[received.index("--read-only"):], [
            "--read-only", "--json", "--source-commit", "artifact:" + "a" * 64, "--platform", "950",
            "--arch", "3510", "--cann-version", "9.2.0", "--paths", "docs/api/demo.md",
            "--max-bytes", "4096",
        ])
        self.assertEqual(received[:received.index("--read-only")], [
            "read", "--knowledge-root", "<redacted>", "--component", "demo",
        ])
        self.assert_no_server_paths(read)

    def test_edited_or_foreign_identifier_is_rejected_before_any_process_starts(self) -> None:
        document_id = self.document_id()
        tag, body, signature = document_id.split(".")
        document = component_documents.parse(document_id)
        with mock.patch.dict(os.environ, {component_documents.ID_KEY_ENV: "another-deployment-key"}):
            foreign = component_documents.issue(document)
        edited = [
            document_id[:-1] + ("A" if signature[-1] != "A" else "B"),
            f"{tag}.{body[:-1]}{'A' if body[-1] != 'A' else 'B'}.{signature}",
            body,
            "artifact:" + "a" * 64,
            "/etc/passwd",
            "",
        ]
        with mock.patch.object(
            asyncio, "create_subprocess_exec", side_effect=AssertionError("component process must not start")
        ):
            for candidate in edited + [foreign]:
                with self.subTest(candidate=candidate[:24]):
                    result = sdk_call(READ, {"document_id": candidate})
                    self.assertTrue(result.is_error)  # type: ignore[attr-defined]
                    self.assertEqual(kind_of(result), "invalid_request")
                    self.assertIn("invalid_request", text_of(result))
            for arguments in ({"document_id": document_id, "max_bytes": 0},
                              {"document_id": document_id, "max_bytes": 1048577},
                              {"document_id": document_id, "max_bytes": True},
                              {"document_id": document_id, "paths": ["docs/api/demo.md"]},
                              {"document_id": document_id, "result": "/etc/passwd"},
                              {}):
                with self.subTest(arguments=arguments):
                    result = sdk_call(READ, arguments)
                    self.assertTrue(result.is_error)  # type: ignore[attr-defined]
                    self.assertEqual(kind_of(result), "invalid_request")
                    self.assertIn("rejected the arguments", text_of(result))

    def test_non_canonical_spellings_of_a_valid_identifier_are_rejected(self) -> None:
        document_id = self.document_id()
        issued = document_id.split(".")
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        variants = []
        # Other texts the standard decoder maps onto the same bytes as one issued part.
        for position in (1, 2):
            part = issued[position]
            decoded = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
            for char in alphabet:
                spelling = part[:-1] + char
                padded = spelling + "=" * (-len(spelling) % 4)
                if char != part[-1] and base64.urlsafe_b64decode(padded) == decoded:
                    variants.append(".".join(issued[:position] + [spelling] + issued[position + 1:]))
        # At least the signature (43 characters) has unused bits in its last character.
        self.assertTrue(variants)
        variants += [document_id + "=", document_id + "=="]
        with mock.patch.object(
            asyncio, "create_subprocess_exec", side_effect=AssertionError("component process must not start")
        ):
            for candidate in variants:
                with self.subTest(candidate=candidate[-4:]):
                    result = sdk_call(READ, {"document_id": candidate})
                    self.assertTrue(result.is_error, candidate)  # type: ignore[attr-defined]
                    self.assertEqual(kind_of(result), "invalid_request")

    def test_shared_key_verifies_identifiers_minted_elsewhere(self) -> None:
        with mock.patch.dict(os.environ, {component_documents.ID_KEY_ENV: "deployment-key"}):
            minted = component_documents.issue(component_documents.Document(
                "demo", "artifact:" + "a" * 64, "950", "9.2.0", "3510", "docs/api/demo.md",
            ))
            result = sdk_call(READ, {"document_id": minted})
            self.assertFalse(result.is_error, text_of(result))  # type: ignore[attr-defined]
        self.assertEqual(result.structured_content["files"][0]["path"], "docs/api/demo.md")  # type: ignore[attr-defined]
        # Without max_bytes the component default applies.
        self.assertNotIn("--max-bytes", result.structured_content["received"])  # type: ignore[attr-defined]

    def test_unavailable_snapshot_component_and_content_are_distinguished(self) -> None:
        document_id = self.document_id()
        cases = [
            ("not_ready", READ, "not_ready", "search again"),
            ("unavailable", READ, "unavailable", "not available"),
            ("too_large", READ, "invalid_request", "max_bytes"),
            ("search_not_ready", "demo_lookup", "not_ready", "not ready"),
            ("search_invalid", "demo_lookup", "invalid_request", "rejected the query"),
            # A result envelope behind exit code 0 still fails when it reports a failure.
            ("rc0:error", READ, "protocol", "failed (protocol)"),
            ("rc0:not_ready", READ, "not_ready", "search again"),
            ("rc0:unavailable", READ, "unavailable", "not available"),
            ("rc0:error_kind", READ, "protocol", "failed (protocol)"),
            ("rc0:error", "demo_lookup", "protocol", "failed (protocol)"),
            ("rc0:error_kind", "demo_lookup", "protocol", "failed (protocol)"),
            # Exit code 0 without a native result list is a protocol failure, never a success.
            ("search_protocol:null", "demo_lookup", "protocol", "failed (protocol)"),
            ("search_protocol:row", "demo_lookup", "protocol", "failed (protocol)"),
            ("search_protocol:schema", "demo_lookup", "protocol", "failed (protocol)"),
            ("search_protocol:count", "demo_lookup", "protocol", "failed (protocol)"),
        ]
        for mode, tool, kind, expected in cases:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                result = sdk_call(tool, {"document_id": document_id} if tool == READ else {"query": "q"})
                self.assertTrue(result.is_error)  # type: ignore[attr-defined]
                self.assertEqual(kind_of(result), kind)
                self.assertEqual(result.structured_content["status"], "error")  # type: ignore[attr-defined]
                self.assertIn(expected, text_of(result))
                self.assertIn(f"error_kind={kind}", text_of(result))
                self.assertNotIn("server detail", text_of(result))
                self.assertNotIn("cli detail", text_of(result))
                self.assertNotIn("prepare.lock", text_of(result))
                self.assert_no_server_paths(result)

    def test_search_success_needs_a_schema_a_result_list_and_a_matching_count(self) -> None:
        native = {"schema": "demo-results/1", "results": [{"path": "docs/api/demo.md"}]}
        # count is optional: a minimal component may return the rows alone.
        self.assertTrue(server._component_search_succeeded(native))
        self.assertTrue(server._component_search_succeeded({**native, "count": 1}))
        for changed in ({"schema": ""}, {"count": 0}, {"count": True}, {"count": 1.0},
                        {"results": None}, {"results": [1]}):
            with self.subTest(changed=changed):
                self.assertFalse(server._component_search_succeeded({**native, **changed}))

    def test_read_returns_only_the_bound_document(self) -> None:
        document_id = self.document_id()
        for mode in ("files:other", "files:many", "files:none"):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                result = sdk_call(READ, {"document_id": document_id})
                self.assertTrue(result.is_error, text_of(result))  # type: ignore[attr-defined]
                self.assertEqual(kind_of(result), "protocol")
                self.assertNotIn("files", result.structured_content)  # type: ignore[attr-defined]

    def test_read_evidence_must_match_the_binding_budget_and_its_own_hash(self) -> None:
        document_id = self.document_id()
        for mode, arguments in (("evidence:identity", {}), ("evidence:hash", {}), ("evidence:incomplete", {}),
                                ("evidence:missing", {}), ("evidence:path", {}), ("ok", {"max_bytes": 8})):
            with self.subTest(mode=mode, arguments=arguments):
                self.set_mode(mode)
                result = sdk_call(READ, {"document_id": document_id, **arguments})
                self.assertTrue(result.is_error, text_of(result))  # type: ignore[attr-defined]
                self.assertEqual(kind_of(result), "protocol")
                self.assertNotIn("files", result.structured_content)  # type: ignore[attr-defined]
                self.assert_no_server_paths(result)

    def test_unreadable_rows_never_retain_component_supplied_identifiers(self) -> None:
        payload = {"results": [{"path": "docs/demo.md", "document_id": "old"},
                               {"gap_id": "gap", "document_id": "old"}]}
        component_documents.bind_hits("demo", payload)
        self.assertEqual(payload["results"], [{"path": "docs/demo.md"}, {"gap_id": "gap"}])

    def test_identifiers_are_compact_bounded_and_never_bind_a_bare_dot(self) -> None:
        identity = ("demo", "artifact:" + "a" * 64, "950", "9.2.0", "3510")
        fields = dict(zip("cspvad", (*identity, "docs/api/demo.md")))
        # An identifier issued before the compact encoding still verifies by its original body.
        legacy = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        payload = {"source_commit": identity[1], "platform": "950", "cann_version": "9.2.0", "arch": "3510",
                   "results": [{"path": "docs/中文接口.md"}, {"path": "中" * 1024}, {"path": "."}, {"path": "./docs/a.md"}]}
        with mock.patch.dict(os.environ, {component_documents.ID_KEY_ENV: "deployment-key"}):
            legacy_id = "cd1." + ".".join(component_documents._encode(part) for part in (
                legacy, hmac.new(component_documents.key(), legacy, hashlib.sha256).digest()))
            self.assertEqual(component_documents.parse(legacy_id).path, "docs/api/demo.md")
            component_documents.bind_hits("demo", payload)
            # A path too long to fit the identifier limit is left unreadable rather than truncated.
            self.assertEqual(["document_id" in row for row in payload["results"]], [True, False, False, False])
            document_id = payload["results"][0]["document_id"]
            self.assertLessEqual(len(document_id), 4096)
            self.assertEqual(component_documents.parse(document_id).path, "docs/中文接口.md")

    def test_call_log_keeps_the_component_but_not_the_identifier(self) -> None:
        log_dir = self.base / "calls"
        logger = server.CallLogger()
        logger.configure(log_dir, enabled=True, repo_root=self.root)
        saved, server._LOGGER = server._LOGGER, logger
        self.addCleanup(lambda: setattr(server, "_LOGGER", saved))
        document_id = self.document_id()
        sdk_call(READ, {"document_id": document_id, "max_bytes": 1024})
        forged = sdk_call(READ, {"document_id": "forged", "paths": "user-controlled-name"})
        self.assertIn("rejected the arguments", text_of(forged))
        self.assertNotIn("user-controlled-name", text_of(forged))
        self.set_mode("search_invalid")
        sdk_call("demo_lookup", {"query": "anything"})
        rows = [json.loads(line) for path in log_dir.glob("*.jsonl") for line in path.read_text().splitlines()]
        rows = [row for row in rows if row.get("tool") in (READ, "demo_lookup")]
        self.assertEqual([(row["tool"], row["ok"], row["error_kind"]) for row in rows], [
            ("demo_lookup", True, None), (READ, True, None), (READ, False, "invalid_request"),
            ("demo_lookup", False, "invalid_request"),
        ])
        self.assertEqual(rows[-1]["error"], "demo_lookup rejected the query")
        self.assertEqual(rows[1]["args"], {"component": "demo", "argument_names": ["document_id", "max_bytes"]})
        self.assertEqual(rows[2]["args"], {"argument_names": ["document_id"]})
        self.assertLess(0, rows[1]["latency_ms"])
        # The CLI's own failure text, caller input and native payload bookkeeping stay out of the log.
        written = json.dumps(rows)
        for private in ("user-controlled-name", document_id, "cli detail", "payload-", "prepare.lock"):
            self.assertNotIn(private, written)
        for row in rows:
            self.assertIsNone(row["index"])
            self.assertIsNone(row["request_sha256"])


if __name__ == "__main__":
    unittest.main()
