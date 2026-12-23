# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]):
    from paired_acceptance import judge


class SerialTimingTests(unittest.TestCase):
    def compare(self, elapsed_a, elapsed_b):
        groups = {"search": ["query"]}
        plan = dict(workload="cli-serial", groups=groups, groups_sha256="g", cases_sha256="c",
                    rounds=3, samples=100, timeout_s=30)
        header = dict(config=plan, run_id="run", corpus="same")

        def samples(elapsed):
            return [
                dict(record="sample", group="search", case="query", round=r, seq=i,
                     latency_ms=10.0, elapsed_ms=elapsed if r == 2 else 1100.0,
                     ok=True, summary="a" * 64, error_kind=None)
                for r in range(1, 4) for i in range(100)
            ]

        return judge(groups, "g", "c", header, samples(elapsed_a), header, samples(elapsed_b))

    def test_one_impossible_round_on_either_side_requires_retest(self):
        for a, b in ((10, 1100), (1100, 10), (1100, 999.99)):
            with self.subTest(a=a, b=b):
                report = self.compare(a, b)
                self.assertEqual(report["overall"], "pending")
                self.assertEqual(report["groups"][0]["metrics"], {})

    def test_serial_total_allows_overhead_and_roundoff(self):
        for elapsed in (1100, 1000, math.nextafter(1000, 0)):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(self.compare(elapsed, elapsed)["overall"], "pass")
