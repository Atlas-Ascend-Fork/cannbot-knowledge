#!/usr/bin/env python3
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""构建昇腾 NPU 硬件模型的 SQLite 数据库。

读取 schema.sql 与 data/ 下的 CSV，把数据文件里的稳定标识（架构号、node_key、spec_key 等）
解析成主键，把列表列展开到关联表，从 schema.sql 的注释生成数据字典，最后执行 checks.sql
里的全部校验。只用 Python 标准库，兼容 Python 3.10+。

    python3 build_db.py                          # 构建到默认用户缓存目录
    python3 build_db.py --output hardware.sqlite3 [--force]

默认按数据指纹构建到用户缓存目录（~/.cache/asc_harness/hardware/hardware-<data_version>.sqlite3，
可通过 ASC_HARDWARE_DB、ASC_HARNESS_CACHE_DIR 或 ASC_DEVKIT_CACHE_DIR 覆盖），供查询脚本按需复用或自动构建。
数据文件的写法见 data/README.md。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "1"
MODULE_ROOT = Path(__file__).resolve().parent

# 实体表的业务编码列：CSV 里这一列写编码，入库时落到 code 列（component 按“架构 + node_key”定位）。
KEY_COLUMN = {
    "source_document": ("source_key", "source_key"),
    "npu_arch": ("code", "arch"),
    "product_series": ("code", "series"),
    "product": ("code", "product"),
    "sku": ("code", "sku"),
    "binning": ("code", "code"),
    "sku_code_rule": ("code", "rule"),
    "component_type": ("code", "type"),
    "component": ("node_key", None),
    "unit_dimension": ("code", "dimension"),
    "unit": ("code", "unit"),
    "metric": ("code", "metric"),
    "data_type": ("code", "data_type"),
    "pipeline": ("code", "pipeline"),
    "condition": ("code", "condition"),
    "constraint_category": ("code", "category"),
    "feature": ("code", "feature"),
    "component_spec": ("spec_key", "spec_key"),
    "product_spec": ("spec_key", "spec_key"),
    "binning_spec": ("spec_key", "spec_key"),
    "sku_spec": ("spec_key", "spec_key"),
    "instruction_throughput": ("throughput_key", "throughput_key"),
    "data_path": ("path_key", "path_key"),
    "hardware_constraint": ("code", "code"),
    "arch_change": ("change_key", "change_key"),
}

# 引用列：CSV 列名 -> (被引用的表, 入库后的列名)。被引用表为 None 表示编码本身入库。
REFERENCE = {
    "arch": ("npu_arch", "npu_arch_id"),
    "from_arch": ("npu_arch", "from_arch_id"),
    "to_arch": ("npu_arch", "to_arch_id"),
    "series": ("product_series", "series_id"),
    "product": ("product", "product_id"),
    "sku": ("sku", "sku_id"),
    "binning": ("binning", "binning_id"),
    "rule": ("sku_code_rule", "rule_id"),
    "component": ("component", "component_id"),
    "src": ("component", "src_component_id"),
    "via": ("component", "via_component_id"),
    "dst": ("component", "dst_component_id"),
    "core": ("component", "core_component_id"),
    "parent": ("component", "parent_id"),
    "type": ("component_type", "component_type_id"),
    "dimension": ("unit_dimension", "unit_dimension_id"),
    "unit": ("unit", "unit_id"),
    "metric": ("metric", "metric_id"),
    "data_type": ("data_type", "data_type_id"),
    "src_data_type": ("data_type", "src_data_type_id"),
    "dst_data_type": ("data_type", "dst_data_type_id"),
    "left_data_type": ("data_type", "left_data_type_id"),
    "right_data_type": ("data_type", "right_data_type_id"),
    "baseline_data_type": ("data_type", "baseline_data_type_id"),
    "pipeline": ("pipeline", "pipeline_id"),
    "condition": ("condition", "condition_id"),
    "source": ("source_document", "source_id"),
    "source_a": ("source_document", "source_a_id"),
    "source_b": ("source_document", "source_b_id"),
    "category": ("constraint_category", "category_id"),
    "path": ("data_path", "data_path_id"),
    "related_spec": ("component_spec", "related_spec_id"),
    "constraint": ("hardware_constraint", "constraint_id"),
    "change": ("arch_change", "change_id"),
    "feature": (None, "feature_code"),
}

# 改名列：CSV 列名 -> 入库后的字段名（编码本身入库，不做主键解析）。
RENAMED = {
    "related_feature": "related_feature_code",
    "related_path": "related_path_key",
    "related_constraint": "related_constraint_code",
}

# 列表列：(表, CSV 列) -> (目标关联表, 属主外键列, 条件外键列, 属主表的业务编码列)
LIST_COLUMNS = {
    ("component_spec", "conditions"): ("component_spec_condition", "spec_id", "condition_id", "spec_key"),
    ("product_spec", "conditions"): ("product_spec_condition", "spec_id", "condition_id", "spec_key"),
    ("binning_spec", "conditions"): ("binning_spec_condition", "spec_id", "condition_id", "spec_key"),
    ("sku_spec", "conditions"): ("sku_spec_condition", "spec_id", "condition_id", "spec_key"),
    ("data_path", "conditions"): ("data_path_condition", "data_path_id", "condition_id", "path_key"),
    ("hardware_constraint", "conditions"): ("constraint_condition", "constraint_id", "condition_id", "code"),
}
LIST_SEPARATORS = {"+": re.compile(r"\+"), ";": re.compile(r"\s*;\s*")}

# 不需要数据文件的表：元数据与数据字典在构建时生成，关联表由上面的列表列展开得到。
# data/ 下必须恰好有其余每一张表的数据文件，少了或多了都在构建时报错。
EXPANDED_TABLES = {"schema_meta", "data_dictionary", "constraint_component", "constraint_api", "arch_change_api"} | {
    target for target, _, _, _ in LIST_COLUMNS.values()
}


class LoadError(Exception):
    """数据文件有问题；消息里带上文件与行号。"""


# ------------------------------------------------------------------ schema.sql 解析
def _strip_comment_tail(text):
    """取行尾的 -- 注释（忽略字符串字面量里的 --）。"""
    quote = False
    for index, char in enumerate(text):
        if char == "'":
            quote = not quote
        elif not quote and text.startswith("--", index):
            comment_start = index + 2
            return text[comment_start:].strip()
    return None


def parse_schema(sql):
    """从 schema.sql 取出表与字段注释、表的领域归属。

    返回 {"tables": {表名: {"comment", "domain", "columns": [(字段名, 类型, 注释)]}},
           "views": {视图名: {"comment", "domain"}}}
    """
    lines = sql.split("\n")
    tables, views = {}, {}
    domains = _parse_domains(lines)
    pending = []

    def take_comment():
        nonlocal pending
        kept = [line[2:].strip() for line in pending if not re.fullmatch(r"-{3,}|={3,}", line[2:].strip())]
        pending = []
        return "\n".join(kept)

    index = 0
    while index < len(lines):
        line = lines[index]
        if re.fullmatch(r"-- =+", line.strip()):
            pending = []  # 文件级分隔线之前是文件头的说明，不属于下一张表
        elif line.startswith("--"):
            pending.append(line)
            index += 1
            continue
        match = re.match(r"CREATE TABLE (\w+) \(", line)
        if match:
            comment = take_comment()
            name = match.group(1)
            columns = []
            index += 1
            while index < len(lines) and lines[index] != ");":
                column = re.match(r"\s{2}(\w+)\s+(INTEGER|TEXT|REAL)\b(.*)$", lines[index])
                if column:
                    columns.append((column.group(1), column.group(2), _strip_comment_tail(column.group(3))))
                index += 1
            tables[name] = {"comment": comment, "domain": domains.get(name, ""), "columns": columns}
        elif line.startswith("CREATE VIEW "):
            name = re.match(r"CREATE VIEW (\w+) AS", line).group(1)
            views[name] = {"comment": take_comment(), "domain": domains.get(name, "view")}
        elif line.strip():
            pending = []
        index += 1
    return {"tables": tables, "views": views}


def _parse_domains(lines):
    """解析文件头“表的分组”和“视图的分组”两段，得到 表名或视图名 -> 领域。"""
    domains = {}
    for title, pattern in (
        ("表的分组", r"(\w+)\s+((?:[\w_]+,\s*)*[\w_]+)\s+\(\w+\)"),
        ("视图的分组", r"(\w+)\s+((?:v_\w+,\s*)*v_\w+)"),
    ):
        start = next((i for i, line in enumerate(lines) if line[2:].strip().startswith(title)), None)
        if start is None:
            continue
        chunk = []
        body_start = start + 1
        for line in lines[body_start:]:
            if re.fullmatch(r"-- =+", line.strip()):
                break
            chunk.append(line[2:].strip())
        for domain, names in re.findall(pattern, " ".join(chunk)):
            for name in re.split(r",\s*", names):
                domains[name] = domain
    return domains


# ------------------------------------------------------------------ 读取数据文件
def data_files(data_dir):
    """{表名: 路径}，按领域分子目录存放，文件名即表名。"""
    files = {}
    for path in sorted(Path(data_dir).glob("*/*.csv")):
        if path.stem in files:
            raise LoadError(f"表 {path.stem} 出现了两个数据文件：{files[path.stem]} 与 {path}")
        files[path.stem] = path
    return files


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration:
            raise LoadError(f"{path}: 空文件") from None
        rows = []
        for number, values in enumerate(reader, start=2):
            if not any(value.strip() for value in values):
                continue
            if len(values) != len(header):
                raise LoadError(f"{path}:{number}: 列数为 {len(values)}，表头为 {len(header)}")
            rows.append((number, dict(zip(header, values))))
    return header, rows


def fingerprint(schema_sql, files, checks_path=None, builder_path=None):
    """数据指纹：schema.sql、全部数据文件，以及可选的 checks.sql 与 build_db.py 内容哈希。"""
    digest = hashlib.sha256()
    digest.update(schema_sql.encode("utf-8"))
    for table in sorted(files):
        digest.update(table.encode("utf-8"))
        digest.update(hashlib.sha256(files[table].read_bytes()).digest())
    if checks_path is not None:
        digest.update(b"\0checks.sql\0")
        digest.update(hashlib.sha256(Path(checks_path).read_bytes()).digest())
    if builder_path is not None:
        digest.update(b"\0build_db.py\0")
        digest.update(hashlib.sha256(Path(builder_path).read_bytes()).digest())
    return digest.hexdigest()[:16]


# ------------------------------------------------------------------ 构建
class Builder:
    def __init__(self, schema_sql, schema, files):
        self.schema_sql = schema_sql
        self.schema = schema
        self.files = files
        self.data = {}
        self.ids = {}  # 表名 -> 按文件行序分配的主键列表
        self.keys = {}  # 表名 -> {业务编码: id}；component 为 {(arch, node_key): id}

    def load(self):
        for table, path in self.files.items():
            if table not in self.schema["tables"]:
                raise LoadError(f"{path}: 没有对应的表 {table}（请核对 schema.sql 与文件名）")
            self.data[table] = read_csv(path)
            self.keys[table] = {}
        # 先给实体表分配主键，再解析引用，所以读入顺序与依赖顺序无关。
        for table, (_, rows) in self.data.items():
            self.ids[table] = list(range(1, len(rows) + 1))
            code_column, code_csv = KEY_COLUMN.get(table, (None, None))
            if not code_column:
                continue
            for position, (number, row) in enumerate(rows, start=1):
                key = (row.get("arch"), row.get("node_key")) if table == "component" else row.get(code_csv)
                if not key or (isinstance(key, tuple) and not all(key)):
                    raise LoadError(f"{self.files[table]}:{number}: 缺少 {code_csv or code_column}")
                if key in self.keys[table]:
                    raise LoadError(f"{self.files[table]}:{number}: {code_column} 重复：{key}")
                self.keys[table][key] = position

    def resolve(self, table, column, value, path, number, row):
        """把一个引用值解析成主键。组件可以写成“架构:node_key”，行内有 arch 列时只写 node_key。"""
        if value is None or value == "":
            return None
        target_table, _ = REFERENCE[column]
        key = value
        if target_table == "component":
            if ":" in value:
                arch, _, node = value.partition(":")
            else:
                arch, node = row.get("arch"), value
            if not arch:
                raise LoadError(f"{path}:{number}: 引用组件 {value!r} 需要写成 架构:node_key，或在同一行提供 arch 列")
            key = (arch, node)
        if key not in self.keys.get(target_table, {}):
            raise LoadError(f"{path}:{number}: 列 {column} 引用了不存在的 {target_table} 编码 {value!r}")
        return self.keys[target_table][key]

    def convert(self, table, column, sql_type, value):
        if value is None or value == "":
            return None
        if sql_type == "INTEGER":
            try:
                return int(value)
            except ValueError:
                raise LoadError(f"{table}.{column}: 需要整数，得到 {value!r}") from None
        if sql_type == "REAL":
            try:
                return float(value)
            except ValueError:
                raise LoadError(f"{table}.{column}: 需要数值，得到 {value!r}") from None
        return value

    def rows_for(self, table, id_column=None):
        """把一张表的 CSV 行转换成可以直接插入的 (文件行号, 列名列表, 值列表)。

        id_column 是该表的单列整数主键；有主键的表按文件行序显式分配主键，供其他表引用。
        """
        path = self.files[table]
        header, rows = self.data[table]
        columns = {name: sql_type for name, sql_type, _ in self.schema["tables"][table]["columns"]}
        code_column, code_csv = KEY_COLUMN.get(table, (None, None))
        list_only = (table in ("hardware_constraint", "arch_change") and ("applies_to", "affects", "api")) or ()
        for name in header:
            if (
                name not in columns
                and name not in REFERENCE
                and name not in RENAMED
                and (table, name) not in LIST_COLUMNS
                and name != code_csv
                and name not in list_only
            ):
                raise LoadError(f"{path}: 列 {name} 既不是 {table} 的字段，也不是可解析的引用列")
        has_id = bool(id_column)
        for index, (number, row) in enumerate(rows):
            names, values = [], []
            if has_id:
                names.append(id_column)
                values.append(self.ids[table][index])
            for name in header:
                if (table, name) in LIST_COLUMNS or (
                    table in ("hardware_constraint", "arch_change") and name in list_only
                ):
                    continue
                value = row.get(name, "")
                if name == code_csv and code_column != code_csv:
                    target, resolved = code_column, value
                elif name in REFERENCE and REFERENCE[name][1] in columns and REFERENCE[name][1] != id_column:
                    # 只有本表确有对应外键字段时才按引用解析：source_document 的 path 是普通文本，
                    # hardware_constraint 的 path 才指向 data_path；component 的 parent 指向本表的其他节点，
                    # 而 arch_change 的 change 是变更内容（它对应的外键字段恰好是本表主键的名字）。
                    target_table, target = REFERENCE[name]
                    resolved = value if target_table is None else self.resolve(table, name, value, path, number, row)
                else:
                    target, resolved = RENAMED.get(name, name), value
                names.append(target)
                values.append(self.convert(table, target, columns.get(target, "TEXT"), resolved))
            yield number, names, values

    def junction_rows(self, table):
        """展开列表列，产生 (目标表, 列名列表, 值列表)。"""
        path = self.files[table]
        header, rows = self.data[table]
        for (owner, column), (target, owner_column, item_column, owner_key) in LIST_COLUMNS.items():
            if owner != table:
                continue
            if column not in header:
                continue
            if target in self.files:
                raise LoadError(f"{path}: 列 {column} 与数据文件 {self.files[target].name} 只能保留一个")
            for number, row in rows:
                for item in re.split(r"\s*\+\s*", row[column]) if row[column].strip() else []:
                    yield (
                        target,
                        [owner_column, item_column],
                        [self.keys[table][row[owner_key]], self.keys["condition"][item]],
                        number,
                    )
        if table == "hardware_constraint":
            for column, role in (("applies_to", "applies_to"), ("affects", "affects")):
                for number, row in rows:
                    for item in filter(None, (x.strip() for x in row.get(column, "").split(";"))):
                        yield (
                            "constraint_component",
                            ["constraint_id", "component_id", "role"],
                            [
                                self.keys[table][row["code"]],
                                self.resolve(table, "component", item, path, number, row),
                                role,
                            ],
                            number,
                        )
            for number, row in rows:
                for item in filter(None, (x.strip() for x in row.get("api", "").split(";"))):
                    head, _, note = item.partition("|")
                    symbol, _, impact = head.partition(":")
                    if not symbol or impact not in ("removed", "unsupported", "restricted", "affected"):
                        raise LoadError(f"{path}:{number}: api 写法应为 接口:影响|说明，得到 {item!r}")
                    yield (
                        "constraint_api",
                        ["constraint_id", "api_symbol", "impact", "note"],
                        [self.keys[table][row["code"]], symbol.strip(), impact.strip(), note.strip() or None],
                        number,
                    )
        if table == "arch_change":
            for number, row in rows:
                for symbol in filter(None, (x.strip() for x in row.get("api", "").split("+"))):
                    yield (
                        "arch_change_api",
                        ["change_id", "api_symbol"],
                        [self.keys[table][row["change_key"]], symbol],
                        number,
                    )

    def dictionary_rows(self, connection):
        """data_dictionary：表级与字段级注释，外加视图说明与列名。"""
        rows = []
        for name, table in self.schema["tables"].items():
            rows.append((name, table["domain"], "", 0, table["comment"]))
            for ordinal, (column, _, comment) in enumerate(table["columns"], start=1):
                if not comment:
                    raise LoadError(f"schema.sql: {name}.{column} 没有注释，数据字典要求每个字段都有说明")
                rows.append((name, table["domain"], column, ordinal, comment))
        for name, view in self.schema["views"].items():
            fields = [row[1] for row in connection.execute(f"PRAGMA table_info({name})")]
            rows.append((name, view["domain"], "", 0, (view["comment"] or "") + "\n列：" + ", ".join(fields)))
        return rows


def integer_primary_key(connection, table):
    """表的单列整数主键名；联合主键或文本主键返回 None。"""
    keys = [row[1] for row in connection.execute(f"PRAGMA table_info({table})") if row[5]]
    types = [row[2].upper() for row in connection.execute(f"PRAGMA table_info({table})") if row[5]]
    return keys[0] if len(keys) == 1 and types[0] == "INTEGER" else None


def build(schema_path, data_dir, output, checks_path=None, force=False):
    """构建数据库并返回摘要字典。"""
    schema_path, data_dir, output = Path(schema_path), Path(data_dir), Path(output)
    schema_sql = schema_path.read_text(encoding="utf-8")
    schema = parse_schema(schema_sql)
    files = data_files(data_dir)
    expected = set(schema["tables"]) - EXPANDED_TABLES
    missing = sorted(expected - set(files))
    if missing:
        raise LoadError("缺少数据文件：" + ", ".join(f"{t}.csv" for t in missing))
    unexpected = sorted(set(files) - expected)
    if unexpected:
        raise LoadError("数据文件对应不到模式里的表：" + ", ".join(f"{t}.csv" for t in unexpected))
    version = fingerprint(schema_sql, files, checks_path=checks_path, builder_path=Path(__file__))
    if output.exists() and not force:
        existing = None
        try:
            probe = sqlite3.connect(f"file:{output.resolve().as_posix()}?mode=ro", uri=True)
            try:
                existing = dict(probe.execute("SELECT key, value FROM schema_meta")).get("data_version")
            finally:
                probe.close()
        except sqlite3.Error:
            existing = None
        if existing == version:
            return {"output": str(output), "data_version": version, "reused": True, "row_counts": row_counts(output)}
    builder = Builder(schema_sql, schema, files)
    builder.load()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f"{output.name}.{os.getpid()}.tmp")
    if temporary.exists():
        temporary.unlink()
    try:
        connection = sqlite3.connect(temporary, isolation_level=None)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(schema_sql)
            connection.execute("BEGIN")
            for table in files:
                statement = None
                for number, names, values in builder.rows_for(table, integer_primary_key(connection, table)):
                    if statement is None:
                        statement = f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})"
                    try:
                        connection.execute(statement, values)
                    except sqlite3.IntegrityError as error:
                        raise LoadError(f"{files[table]}:{number}: 写入 {table} 失败：{error}") from None
                for target, names, values, number in builder.junction_rows(table):
                    try:
                        connection.execute(
                            f"INSERT INTO {target} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})", values
                        )
                    except sqlite3.IntegrityError as error:
                        raise LoadError(f"{files[table]}:{number}: 展开 {target} 失败：{error}") from None
            connection.executemany(
                "INSERT INTO data_dictionary (table_name, domain, column_name, ordinal, comment)"
                " VALUES (?, ?, ?, ?, ?)",
                builder.dictionary_rows(connection),
            )
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in sorted(schema["tables"])
                if table != "schema_meta"
            }
            meta = {
                "schema_version": SCHEMA_VERSION,
                "data_version": version,
                "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "data_dir": str(data_dir),
                "row_counts": json.dumps(counts, ensure_ascii=False, sort_keys=True),
            }
            connection.executemany("INSERT INTO schema_meta (key, value) VALUES (?, ?)", sorted(meta.items()))
            connection.execute("COMMIT")
            violations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                table, rowid, parent, fkid = violations[0]
                raise LoadError(
                    f"外键校验失败（共 {len(violations)} 处），例如表 {table} 第 {rowid} 行引用了 {parent} 中不存在的记录"
                )
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise LoadError(f"数据库完整性检查未通过：{integrity}")
            failures = run_checks(connection, checks_path) if checks_path else []
            if failures:
                details = "\n".join(f"  - {name}: {len(rows)} 行未通过，例如 {rows[0][-1]}" for name, rows in failures)
                raise LoadError(f"数据校验未通过：\n{details}")
            connection.execute("ANALYZE")
            connection.commit()
        finally:
            connection.close()
        os.replace(temporary, output)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise
    return {"output": str(output), "data_version": version, "reused": False, "row_counts": counts}


def row_counts(database):
    connection = connect_readonly(database)
    try:
        return json.loads(connection.execute("SELECT value FROM schema_meta WHERE key = 'row_counts'").fetchone()[0])
    finally:
        connection.close()


def connect_readonly(database):
    """以只读方式打开数据库；文件不存在或不是数据库时抛出 sqlite3.Error。"""
    path = Path(database)
    if not path.is_file():
        raise sqlite3.OperationalError(f"数据库不存在：{path}")
    # 路径按 URI 规则转义，目录名里的空格、#、% 等字符不会破坏连接串。
    return sqlite3.connect("file:" + urllib.parse.quote(path.resolve().as_posix(), safe="/:") + "?mode=ro", uri=True)


# ------------------------------------------------------------------ 校验
def parse_checks(text):
    """checks.sql -> [(名称, SQL)]。每段以 “-- check: 名称” 开头。"""
    checks, name, buffer = [], None, []
    for line in text.split("\n"):
        match = re.match(r"--\s*check:\s*(.+)", line)
        if match:
            if name is not None:
                checks.append((name, "\n".join(buffer).strip()))
            name, buffer = match.group(1).strip(), []
        elif name is not None and not line.startswith("--"):
            buffer.append(line)
    if name is not None:
        checks.append((name, "\n".join(buffer).strip()))
    return [(name, sql) for name, sql in checks if sql]


def run_checks(connection, checks_path):
    """逐项执行校验，返回未通过的 [(名称, 命中行)]。每项校验是一条必须返回 0 行的 SELECT。"""
    failures = []
    for name, sql in parse_checks(Path(checks_path).read_text(encoding="utf-8")):
        try:
            rows = connection.execute(sql).fetchall()
        except sqlite3.Error as error:
            raise LoadError(f"校验 {name} 执行失败：{error}") from None
        if rows:
            failures.append((name, rows))
    return failures


def check(database, checks_path):
    connection = connect_readonly(database)
    try:
        failures = run_checks(connection, checks_path)
    finally:
        connection.close()
    names = [name for name, _ in parse_checks(Path(checks_path).read_text(encoding="utf-8"))]
    return names, failures


# ------------------------------------------------------------------ 数据库定位
def _workspace_cache_root(env, *, search_cwd):
    candidates = []
    ws_env = (env.get("ASC_WORKSPACE") or "").strip()
    if ws_env:
        candidates.append(Path(ws_env).expanduser())
    elif search_cwd:
        try:
            cwd = Path.cwd().resolve()
            candidates.extend((cwd, *cwd.parents))
        except OSError:
            pass
    for base in candidates:
        cfg = base / ".asc_harness" / "config" / "providers.json"
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        cache_root = data.get("cache_root") if isinstance(data, dict) else None
        if isinstance(cache_root, str) and cache_root.strip():
            return Path(cache_root).expanduser()
    return None


def default_cache_dir(env=None):
    """默认用户缓存根目录：优先 ASC_HARNESS_CACHE_DIR / ASC_DEVKIT_CACHE_DIR，其次工作区 providers.json，其次 XDG/平台缓存目录。"""
    search_cwd = env is None
    env = os.environ if env is None else env
    if env.get("ASC_HARNESS_CACHE_DIR"):
        return Path(env["ASC_HARNESS_CACHE_DIR"]).expanduser()
    if env.get("ASC_DEVKIT_CACHE_DIR"):
        return Path(env["ASC_DEVKIT_CACHE_DIR"]).expanduser()
    ws_cache = _workspace_cache_root(env, search_cwd=search_cwd)
    if ws_cache is not None:
        return ws_cache
    if env.get("XDG_CACHE_HOME"):
        return Path(env["XDG_CACHE_HOME"]).expanduser() / "asc_harness"
    if sys.platform == "win32" and env.get("LOCALAPPDATA"):
        return Path(env["LOCALAPPDATA"]) / "asc_harness" / "cache"
    home = env.get("HOME") or env.get("USERPROFILE") or Path.home()
    return Path(home) / ".cache" / "asc_harness"


def default_output(module_root=MODULE_ROOT, env=None, checks_path=None):
    """按数据指纹确定默认数据库位置：默认位于用户缓存目录，可用环境变量覆盖。"""
    env_arg = env
    env = os.environ if env is None else env
    root = Path(module_root)
    files = data_files(root / "data")
    resolved_checks = Path(checks_path) if checks_path is not None else (root / "checks.sql")
    if not resolved_checks.is_file():
        resolved_checks = None
    builder_file = root / "build_db.py"
    if not builder_file.is_file():
        builder_file = Path(__file__)
    version = fingerprint(
        (root / "schema.sql").read_text(encoding="utf-8"),
        files,
        checks_path=resolved_checks,
        builder_path=builder_file,
    )
    explicit_db = env.get("ASC_HARDWARE_DB") or env.get("ASC_HARNESS_HARDWARE_DB")
    if explicit_db:
        return Path(explicit_db).expanduser(), version
    base = default_cache_dir(env_arg)
    return base / "hardware" / f"hardware-{version}.sqlite3", version


MANAGED_DB_NAME = re.compile(r"^hardware-[0-9a-f]{16}\.sqlite3$")


def _is_managed_cache_path(output, env=None):
    """仅当路径位于工具托管的默认缓存目录、未设置显式数据库环境变量且符合指纹命名时返回 True。"""
    env = os.environ if env is None else env
    if env.get("ASC_HARDWARE_DB") or env.get("ASC_HARNESS_HARDWARE_DB"):
        return False
    managed_dir = (default_cache_dir(env) / "hardware").resolve()
    candidate = Path(output).expanduser().resolve()
    return candidate.parent == managed_dir and bool(MANAGED_DB_NAME.fullmatch(candidate.name))


def _prune_stale_databases(output):
    """清理默认缓存目录下旧指纹的硬件数据库文件。"""
    current = Path(output).resolve()
    for stale in current.parent.glob("hardware-*.sqlite3"):
        if stale.resolve() == current or not MANAGED_DB_NAME.fullmatch(stale.name):
            continue
        try:
            stale.unlink()
        except OSError:
            pass


def ensure_database(output=None, module_root=MODULE_ROOT, force=False, env=None, *, prune_stale=False):
    """构建或复用一个显式路径 / 默认用户缓存位置的数据库。"""
    module_root = Path(module_root)
    is_default = output is None
    if is_default:
        output, _ = default_output(module_root, env)
    output = Path(output)
    summary = build(module_root / "schema.sql", module_root / "data", output, module_root / "checks.sql", force=force)
    if (is_default or prune_stale) and _is_managed_cache_path(output, env):
        _prune_stale_databases(output)
    return Path(summary["output"]), summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", default=str(MODULE_ROOT / "schema.sql"), help="模式文件")
    parser.add_argument("--data-dir", default=str(MODULE_ROOT / "data"), help="数据文件目录")
    parser.add_argument("--checks", default=str(MODULE_ROOT / "checks.sql"), help="校验文件")
    parser.add_argument("--output", default=None, help="输出数据库路径（省略时构建到默认用户缓存目录）")
    parser.add_argument("--force", action="store_true", help="即使数据指纹未变也重新构建")
    parser.add_argument("--json", dest="as_json", action="store_true", help="以 JSON 输出摘要")
    args = parser.parse_args(argv)
    try:
        if args.output:
            summary = build(args.schema, args.data_dir, args.output, args.checks, args.force)
        else:
            output, _ = default_output(MODULE_ROOT, checks_path=args.checks)
            summary = build(args.schema, args.data_dir, output, args.checks, args.force)
            if _is_managed_cache_path(output):
                _prune_stale_databases(Path(summary["output"]))
    except (LoadError, OSError, sqlite3.Error) as error:
        print(f"build_db: {error}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    state = "数据未变，沿用已有数据库" if summary["reused"] else "构建完成"
    counts = summary["row_counts"]
    print(f"{state}：{summary['output']}")
    print(f"数据指纹 {summary['data_version']}，共 {sum(counts.values())} 行，{len(counts)} 张表")
    return 0


if __name__ == "__main__":
    sys.exit(main())
