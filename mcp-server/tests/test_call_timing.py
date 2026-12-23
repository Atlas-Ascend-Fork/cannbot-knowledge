# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""Per-call stage timing: _logged_call publishes one timing dict per call,
the in-process engine's worker reads it under a copy of the call's context,
and the call row keeps the total latency_ms plus the stages that actually
ran - for failed calls too.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(TESTS_DIR.parent))

from test_retrieval_engine import engine_fixture_root  # noqa: E402

import server  # noqa: E402


class CallTimingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = engine_fixture_root(Path(self.temporary.name) / "timing")
        self.engine = server.InProcessEngine(self.root)
        self.addCleanup(self.engine.close)
        self.log_dir = Path(self.temporary.name) / "logs"
        self.logger = server.CallLogger()
        self.logger.configure(self.log_dir, enabled=True, repo_root=self.root)
        saved = (server._LOGGER, server._ENGINE, server._READER)
        self.addCleanup(
            lambda: (
                setattr(server, "_LOGGER", saved[0]),
                setattr(server, "_ENGINE", saved[1]),
                setattr(server, "_READER", saved[2]),
            )
        )
        server._LOGGER = self.logger
        server._ENGINE = self.engine
        server._READER = server.CardReader(root=self.root, transport="http")

    def _rows(self) -> list[dict]:
        rows: list[dict] = []
        for path in sorted(self.log_dir.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        return rows

    def test_search_row_keeps_total_latency_and_engine_stages(self) -> None:
        request = server.SearchRequest(query="DataCopyPad", platform=["950"])

        def call() -> dict:
            return asyncio.run(
                server._logged_call(
                    "search",
                    {"query": "DataCopyPad"},
                    lambda: self.engine.search(request),
                )
            )

        self.assertTrue(call()["results"])
        # cold call: no resident card set yet, so nothing was verified and
        # the load itself counts as execution
        cold_row = self._rows()[-1]
        self.assertTrue(cold_row["ok"])
        self.assertEqual(["execute_ms", "queue_ms"], sorted(cold_row["timings"]))

        self.assertTrue(call()["results"])
        row = self._rows()[-1]
        self.assertTrue(row["ok"])
        self.assertIsInstance(row["latency_ms"], float)
        self.assertEqual(
            ["execute_ms", "queue_ms", "verify_ms"], sorted(row["timings"])
        )
        for value in row["timings"].values():
            self.assertIsInstance(value, float)
            self.assertGreaterEqual(value, 0.0)
        # the per-call timing context never outlives the call
        self.assertIsNone(server.call_timing.get())

    def test_failed_call_keeps_total_latency_and_finished_stages(self) -> None:
        broken = server.InProcessEngine(Path(self.temporary.name) / "no-index")
        self.addCleanup(broken.close)
        server._ENGINE = broken
        request = server.SearchRequest(query="x", platform=["950"])
        with self.assertRaises(server.ToolError):
            asyncio.run(
                server._logged_call("search", {"query": "x"}, lambda: broken.search(request))
            )
        row = self._rows()[-1]
        self.assertFalse(row["ok"])
        self.assertIsInstance(row["latency_ms"], float)
        # no resident card set yet, so nothing was verified; the queue and
        # the failed execution still carry their stage timings
        self.assertEqual(["execute_ms", "queue_ms"], sorted(row["timings"]))
        self.assertIsNone(server.call_timing.get())

    def test_read_card_row_keeps_read_stage(self) -> None:
        asyncio.run(
            server.read_card(path="ops/ascendc/apis/data_copy_pad", offset=0, limit=10)
        )
        row = self._rows()[-1]
        self.assertTrue(row["ok"])
        self.assertEqual(["read_ms"], list(row["timings"]))
        self.assertIsNone(server.call_timing.get())

    def test_engine_outside_logged_call_records_no_timing(self) -> None:
        payload = asyncio.run(self.engine.discover())
        self.assertTrue(payload["cards"])
        self.assertEqual([], self._rows())


if __name__ == "__main__":
    unittest.main()
