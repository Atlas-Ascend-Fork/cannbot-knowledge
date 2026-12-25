# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""测试公共部分：在临时目录构建一次数据库，所有用例通过 query.py 的入口运行查询。"""

from __future__ import annotations

__all__ = ["Environment", "MODULE", "loader", "query", "run_query", "run_cli", "same_rows", "normalise", "connect"]

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

import build_db as loader  # noqa: E402
import query  # noqa: E402

_STATE = {}


class Process:
    """与 subprocess.CompletedProcess 同形的结果对象。"""

    def __init__(self, stdout, stderr, returncode):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def _prefix(database, fmt):
    argv = ["--db", str(database)] if database else ["--module-root", str(MODULE)]
    return argv + (["--format", fmt] if fmt else [])


def _environment(env):
    environ = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    environ.update(env or {})
    return environ


def run_cli(*args, database=None, fmt="json", env=None):
    """用真实的子进程运行 query.py，返回 (JSON 或文本, 退出码, 子进程结果)。"""
    argv = [sys.executable, str(MODULE / "query.py")] + _prefix(database, fmt) + [str(arg) for arg in args]
    process = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", env=_environment(env))
    return (json.loads(process.stdout) if fmt == "json" else process.stdout), process.returncode, process


def run_query(*args, database=None, fmt="json", env=None):
    """在同一进程里调用 query.main，返回 (JSON 或文本, 退出码, 结果对象)。

    比 subprocess 快得多，走的却是与命令行完全相同的参数解析、查询与输出代码。
    """
    saved = {name: os.environ.get(name) for name in (env or {})}
    os.environ.update(_environment(env))
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = query.main(_prefix(database, fmt) + [str(arg) for arg in args])
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    process = Process(out.getvalue(), err.getvalue(), code)
    return (json.loads(process.stdout) if fmt == "json" else process.stdout), code, process


class Environment(unittest.TestCase):
    """整份测试只构建一次数据库，放在临时目录里，不碰用户缓存。"""

    @classmethod
    def setUpClass(cls):
        if "database" not in _STATE:
            _STATE["temporary"] = tempfile.TemporaryDirectory(prefix="npu-hardware-")
            root = Path(_STATE["temporary"].name)
            database = root / "hardware.sqlite3"
            result, code, process = run_cli("build", "--output", str(database))
            assert code == 0 and result["ok"], process.stdout + process.stderr
            _STATE.update(database=database, root=root)
        cls.database = _STATE["database"]
        cls.root = _STATE["root"]

    def query(self, *args, fmt="json"):
        return run_query(*args, database=self.database, fmt=fmt)

    def rows(self, *args, table=0):
        """运行查询命令并断言成功，返回指定序号的结果表。"""
        result, code, process = self.query(*args)
        self.assertEqual(code, 0, process.stdout + process.stderr)
        self.assertTrue(result["ok"], process.stdout)
        return result["data"]["tables"][table]["rows"]

    def sql(self, statement):
        return self.rows("sql", statement)


def normalise(value):
    """比较用的规范化：数值统一成 float，其余原样。"""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value)
    return value


def same_rows(actual, expected, ordered=False):
    left = [tuple(normalise(value) for value in row) for row in actual]
    right = [tuple(normalise(value) for value in row) for row in expected]
    return left == right if ordered else sorted(left, key=repr) == sorted(right, key=repr)


def connect(database):
    """直接以读写方式打开数据库副本，用于构造被篡改的数据。"""
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    return connection
