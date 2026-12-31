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

"""查询昇腾 NPU 硬件模型。

模型把昇腾 NPU 各架构的规格、硬件约束、数据通路、数据类型支持、特性与架构变更整理成
一个 SQLite 数据库，每条事实都带来源、行号和原文摘录。本文件是统一的查询入口：

    python3 query.py discover                          # 先看这个：有哪些架构、怎么查
    python3 query.py specs --arch 3510 --component UB
    python3 query.py constraints --arch 2201 --api DataCopy
    python3 query.py compare --a Ascend950PR --b Ascend950DT
    python3 query.py sql "SELECT subject, display FROM v_spec WHERE arch_code = '3510'"
    python3 query.py sources --verify-root asc-devkit=/path/to/asc-devkit

默认按数据指纹将本地 SQLite 数据库缓存到用户缓存目录（~/.cache/asc_harness/hardware/），
缓存缺失时在首次查询时按需自动构建，随后以只读方式打开。只用 Python 标准库，兼容 Python 3.10+。
--format 输出四种格式，默认给人读的表格，--format json 输出带统一信封的结构化结果。
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parent
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import build_db as loader  # noqa: E402

PROGRAM = "query.py"
DEFAULT_LIMIT = 200
MAX_LIMIT = 5000
DEFAULT_MAX_CHARS = 9600
MIN_JSON_MAX_CHARS = 256
HINT_EMPTY = (
    "查不到表示本地硬件事实库没有记载，不代表该能力不存在。"
    "用 discover --arch <架构> 查看覆盖范围；如需查阅长尾 CANN 资料，请调用 cannbot-knowledge MCP 的 search/read_card 兜底补查。"
)
HINT_BUDGET = "已按 --max-chars 紧凑/截断输出；请加过滤条件（--component/--category/--op）、用 --compact 或传 --max-chars 0 / --full 查看全量。"

# 公共错误码集合。
COMMON_CODES = frozenset(
    {
        "invalid_argument",
        "not_found",
        "io_error",
        "state_invalid",
        "internal_error",
        "unsupported",
        "timeout",
        "interrupted",
    }
)

WARNINGS = []  # 本次查询里产生的提醒，随 JSON 信封的 warnings 字段返回


def warn(text):
    WARNINGS.append(text)


COMMANDS = [
    ("discover", "discover [--arch A]", "总览：架构、覆盖范围、条件编码、指标与组件树"),
    ("identity", "identity [--arch A] [--tree]", "架构、系列、型号、规格分档、规格型号及其组件树"),
    (
        "binning",
        "binning [--arch A] [--product P] [--axis X]",
        "规格分档（Binning）：各系列的核数档、内存档，以及归属每个档位的规格型号",
    ),
    (
        "specs",
        "specs [--arch A] [--component K] [--product P] [--sku S] [--binning B] [--metric M]",
        "规格数值。--sku 连同所属规格分档和型号的取值一起给出，看 subject_kind 列区分来自哪一层；"
        "同一对象在不同条件下的取值各占一行，看 conditions 列",
    ),
    ("compare", "compare --a X --b Y [--metrics M,N] [--diff-only]", "并排比较两个架构、型号或规格型号的规格"),
    ("constraints", "constraints [--arch A] [--component K] [--api API] [--category C]", "硬件约束与解决建议"),
    ("paths", "paths [--arch A] [--component K] [--from K --to K] [--status S]", "存储单元之间的数据通路"),
    ("dtype", "dtype [--arch A] [--unit K] [--data-type T] [--role R] [--support S]", "各执行单元支持的数据类型"),
    ("queue", "queue [--arch A] [--core K] [--unit K]", "指令队列深度"),
    (
        "throughput",
        "throughput [--arch A] [--exec-model M] [--api-layer L] [--op OP] [--dtype T] [--unit K]",
        "核内指令理论每周期吞吐与单核发射微基准（SIMD / SIMT / Cube）",
    ),
    ("features", "features [--arch A] [--feature C]", "架构特性支持情况"),
    ("changes", "changes [--from A] [--to A] [--area X] [--api API]", "架构变更与受影响的接口"),
    ("conflicts", "conflicts [--arch A]", "文档之间的分歧与模型的取舍"),
    ("search", "search 文本 [--arch A] [--kind K]", "跨领域全文检索，不确定查哪张表时先用它"),
    ("evidence", "evidence KEY [--arch A]", "一条事实的出处：来源文档、行号、原文摘录与关联记录"),
    ("sources", "sources [--arch A] [--verify-root NAME=PATH]", "来源清单；可对照本地原文逐条复核"),
    ("sql", 'sql ["SELECT ..."] [--file F]', "只读 SQL，只能查，不能改"),
    ("dictionary", "dictionary [--table T] [--search T]", "数据字典：每张表、每个字段的含义"),
    ("check", "check", "对当前数据库运行全部数据校验"),
    ("build", "build [--output F] [--force]", "构建数据库"),
]

LIST_COLUMNS = {
    "specs": "arch_code subject subject_kind metric_code display conditions value_kind bound evidence source",
    "constraints": "arch_code code severity title components conditions apis statement recommendation evidence source",
    "paths": "arch_code path_key src via dst pipeline link_type status bandwidth_display conditions evidence source",
    "dtype": "arch_code unit_key data_type role support paired_data_type matrix_m matrix_k matrix_n k0"
    " relative_kind relative_value baseline_data_type evidence source",
    "queue": "arch_code core_key unit_key pipeline depth meaning evidence source",
    "throughput": "arch_code exec_model api_layer op_name api_name src_dtype dst_dtype unit_key"
    " throughput_display issue_slots issue_cycles value_kind evidence source",
    "features": "arch_code feature_code feature_name support product_scope evidence source",
    "changes": "from_arch to_arch area seq change impact apis related_feature_code related_path_key"
    " related_constraint_code evidence source",
    "conflicts": "arch_code topic statement_a source_a line_a statement_b source_b line_b resolution related_spec_key",
}

COMPACT_COLUMNS = {
    "specs": "subject metric_code display conditions evidence",
    "constraints": "code severity title evidence",
    "paths": "path_key src via dst pipeline status bandwidth_display",
    "dtype": "unit_key data_type role support paired_data_type relative_value",
    "queue": "core_key unit_key pipeline depth",
    "throughput": "exec_model api_layer api_name src_dtype dst_dtype throughput_display issue_slots issue_cycles",
    "features": "feature_code feature_name support product_scope",
    "changes": "from_arch to_arch area change apis",
    "conflicts": "code topic resolution",
    "sources": "source_key title kind local_path status fact_count",
}

JSON_COMPACT_COLUMNS = {
    "specs": "spec_key subject subject_kind metric_code display value_numeric conditions bound evidence source",
    "constraints": "code severity title evidence",
    "paths": "path_key src via dst pipeline status bandwidth_display evidence",
    "dtype": "unit_key data_type role support paired_data_type relative_value evidence",
    "queue": "core_key unit_key pipeline depth evidence",
    "throughput": "exec_model api_layer op_name api_name src_dtype dst_dtype throughput_display issue_slots issue_cycles value_kind",
    "features": "feature_code feature_name support product_scope evidence",
    "changes": "from_arch to_arch area change apis evidence",
    "conflicts": "code topic resolution",
    "sources": "source_key title kind local_path status fact_count",
}

_JSON_BLOAT_COLUMNS = frozenset(
    {
        "source_quote",
        "notes",
        "source_table",
        "metric_name",
        "category_name",
        "npu_arch_id",
        "constraint_id",
        "spec_id",
        "data_path_id",
        "component_id",
        "binning_id",
        "sku_id",
        "product_id",
        "source_id",
        "unit_id",
        "metric_id",
        "source_key",
        "source_line",
    }
)

_THROUGHPUT_DTYPE_ALIASES = {
    "float": "fp32",
    "float32": "fp32",
    "f32": "fp32",
    "half": "fp16",
    "float16": "fp16",
    "f16": "fp16",
    "bfloat16": "bf16",
    "bfloat16_t": "bf16",
    "int8_t": "int8",
    "s8": "int8",
    "i8": "int8",
    "uint8_t": "uint8",
    "u8": "uint8",
    "int16_t": "int16",
    "s16": "int16",
    "uint16_t": "uint16",
    "u16": "uint16",
    "int32_t": "int32",
    "s32": "int32",
    "i32": "int32",
    "uint32_t": "uint32",
    "u32": "uint32",
}

EVIDENCE_LEVELS = {
    "verified": "官方文档或厂商规格明确记载，并已按行号核对原文",
    "partial": "有来源，但属于二手整理、实测数据、口径不全或无法逐字复核",
    "unverified": "来源之间相互矛盾，或没有可复核的出处",
}

SEARCHES = {
    "spec": (
        "SELECT 'spec' AS kind, spec_key AS key, arch_code AS arch, metric_code AS title,"
        " COALESCE(display, value_text) AS detail, COALESCE(conditions, '') AS extra,"
        " evidence, source_key, source_line FROM v_spec WHERE {where}"
        " ORDER BY arch_code, subject, metric_code, conditions LIMIT {limit}",
        ("value_text", "notes", "spec_key", "symbol", "metric_code", "metric_name"),
        "arch_code",
    ),
    "constraint": (
        "SELECT 'constraint', code, arch_code, title, statement, COALESCE(components, ''),"
        " evidence, source_key, source_line FROM v_constraint WHERE {where}"
        " ORDER BY severity, code LIMIT {limit}",
        ("code", "title", "statement", "recommendation", "notes", "apis", "components", "category_name", "conditions"),
        "arch_code",
    ),
    "component": (
        "SELECT 'component', node_key, arch_code, name, COALESCE(base_specs, type_description, ''),"
        " type_code, evidence, source_key, source_line FROM v_component WHERE {where}"
        " ORDER BY arch_code, node_key LIMIT {limit}",
        ("node_key", "name", "base_specs"),
        "arch_code",
    ),
    "path": (
        "SELECT 'path', path_key, arch_code, src || ' -> ' || COALESCE(via || ' -> ', '') || dst,"
        " COALESCE(notes, bandwidth_display, ''), status, evidence, source_key, source_line"
        " FROM v_data_path WHERE {where} ORDER BY path_key LIMIT {limit}",
        ("path_key", "notes", "src", "via", "dst", "link_type", "pipeline"),
        "arch_code",
    ),
    "dtype": (
        "SELECT 'dtype', data_type || '@' || COALESCE(unit_key, 'arch') || ':' || role, arch_code,"
        " data_type || ' ' || role, COALESCE(notes, ''), support, evidence, source_key, source_line"
        " FROM v_dtype_support WHERE {where} ORDER BY arch_code, unit_key, data_type LIMIT {limit}",
        ("data_type", "paired_data_type", "unit_key", "role", "notes"),
        "arch_code",
    ),
    "feature": (
        "SELECT 'feature', feature_code, arch_code, feature_name, COALESCE(description, ''),"
        " COALESCE(notes, ''), support, evidence, source_key, source_line"
        " FROM v_feature WHERE {where} ORDER BY arch_code, feature_code LIMIT {limit}",
        ("feature_code", "feature_name", "description", "notes"),
        "arch_code",
    ),
    "change": (
        "SELECT 'change', change_key, to_arch, area, change, COALESCE(impact, ''), COALESCE(apis, ''),"
        " evidence, source_key, source_line FROM v_change WHERE {where}"
        " ORDER BY to_arch, area, seq LIMIT {limit}",
        ("change_key", "area", "change", "impact", "apis"),
        "to_arch",
    ),
    "conflict": (
        "SELECT 'conflict', code, arch_code, topic, COALESCE(statement_b, ''), COALESCE(resolution, ''),"
        " source_a || ':' || line_a || ' | ' || source_b || ':' || line_b, '', '', NULL"
        " FROM v_conflict WHERE {where} ORDER BY code LIMIT {limit}",
        ("code", "topic", "statement_a", "statement_b", "resolution", "notes"),
        "arch_code",
    ),
    "queue": (
        "SELECT 'queue', core_key || ':' || unit_key || ':' || pipeline, arch_code, unit_name,"
        " COALESCE(meaning, ''), COALESCE(notes, ''), evidence, source_key, source_line"
        " FROM v_queue_depth WHERE {where} ORDER BY arch_code, core_key, unit_key LIMIT {limit}",
        ("core_key", "unit_key", "unit_name", "notes"),
        "arch_code",
    ),
    "throughput": (
        "SELECT 'throughput', throughput_key, arch_code, api_name || ' (' || src_dtype || '->' || dst_dtype || ')',"
        " throughput_display, exec_model || '/' || api_layer || '/' || COALESCE(hw_instruction, ''),"
        " evidence, source_key, source_line FROM v_instruction_throughput WHERE {where}"
        " ORDER BY arch_code, exec_model, api_layer, api_name, src_dtype LIMIT {limit}",
        ("throughput_key", "op_name", "api_name", "src_dtype", "dst_dtype", "hw_instruction", "sub_pipeline", "notes"),
        "arch_code",
    ),
    "condition": (
        "SELECT 'condition', code, '', name, COALESCE(description, ''), condition_type, '', '', NULL"
        " FROM condition WHERE {where} ORDER BY condition_type, code LIMIT {limit}",
        ("code", "name", "description"),
        None,
    ),
    "metric": (
        "SELECT 'metric', code, '', name, COALESCE(description, ''), '', '', '', NULL"
        " FROM metric WHERE {where} ORDER BY code LIMIT {limit}",
        ("code", "name", "description"),
        None,
    ),
    "binning": (
        "SELECT 'binning', binning_code, arch_code, name, COALESCE(description, ''),"
        " COALESCE(skus, ''), evidence, source_key, source_line FROM v_binning WHERE {where}"
        " ORDER BY arch_code, binning_code LIMIT {limit}",
        ("binning_code", "name", "description", "notes", "skus", "products"),
        "arch_code",
    ),
    "sku": (
        "SELECT 'sku', sku_code, arch_code, product_code, COALESCE(binnings, ''), COALESCE(notes, ''),"
        " evidence, source_key, source_line FROM v_sku WHERE {where} ORDER BY arch_code, sku_code LIMIT {limit}",
        ("sku_code", "product_code", "binnings", "notes", "form"),
        "arch_code",
    ),
    "code_rule": (
        "SELECT 'code_rule', rule_code || ':' || segment || '=' || value, arch_code,"
        " rule_code || ' 的 ' || segment || ' 位取 ' || value,"
        " CASE WHEN binning_code IS NULL THEN '不对应规格分档' ELSE '规格分档 ' || binning_code END,"
        " COALESCE(notes, ''), evidence, source_key, source_line FROM v_sku_code_rule WHERE {where}"
        " ORDER BY arch_code, rule_code, segment, value LIMIT {limit}",
        ("rule_code", "segment", "value", "binning_code", "notes", "pattern", "rule_notes"),
        "arch_code",
    ),
    "product": (
        "SELECT 'product', product_code, arch_code, series_name, COALESCE(positioning, ''),"
        " COALESCE(skus, ''), evidence, '', NULL FROM v_product WHERE {where}"
        " ORDER BY arch_code, product_code LIMIT {limit}",
        ("product_code", "series_name", "series_code", "positioning", "unified_call_name", "soc_enum_name"),
        "arch_code",
    ),
}

# 每张带来源的事实表：取（可读标识, 行号, 原文摘录）的 SQL 与参数个数。
FACT_SELECTS = [
    ("component_spec", "SELECT spec_key, source_line, source_quote FROM component_spec WHERE source_id = ?", 1),
    ("product_spec", "SELECT spec_key, source_line, source_quote FROM product_spec WHERE source_id = ?", 1),
    ("binning_spec", "SELECT spec_key, source_line, source_quote FROM binning_spec WHERE source_id = ?", 1),
    ("sku_spec", "SELECT spec_key, source_line, source_quote FROM sku_spec WHERE source_id = ?", 1),
    (
        "instruction_throughput",
        "SELECT throughput_key, source_line, NULL FROM instruction_throughput WHERE source_id = ?",
        1,
    ),
    (
        "arch_dtype",
        "SELECT t.code || '@arch:language', d.source_line, d.source_quote FROM arch_dtype d"
        " JOIN data_type t ON t.data_type_id = d.data_type_id WHERE d.source_id = ?",
        1,
    ),
    (
        "unit_dtype",
        "SELECT t.code || '@' || c.node_key || ':' || d.capability, d.source_line, d.source_quote FROM unit_dtype d"
        " JOIN data_type t ON t.data_type_id = d.data_type_id JOIN component c ON c.component_id = d.component_id"
        " WHERE d.source_id = ?",
        1,
    ),
    (
        "unit_dtype_conversion",
        "SELECT st.code || '->' || dt.code || '@' || c.node_key || ':' || d.conversion_kind, d.source_line,"
        " d.source_quote FROM unit_dtype_conversion d JOIN data_type st ON st.data_type_id = d.src_data_type_id"
        " JOIN data_type dt ON dt.data_type_id = d.dst_data_type_id JOIN component c ON c.component_id = d.component_id"
        " WHERE d.source_id = ?",
        1,
    ),
    (
        "cube_mmad_spec",
        "SELECT lt.code || 'x' || rt.code || '@' || c.node_key || ':' || d.compute_mode, d.source_line, d.source_quote"
        " FROM cube_mmad_spec d JOIN data_type lt ON lt.data_type_id = d.left_data_type_id"
        " JOIN data_type rt ON rt.data_type_id = d.right_data_type_id JOIN component c ON c.component_id = d.component_id"
        " WHERE d.source_id = ?",
        1,
    ),
    (
        "dtype_relative_perf",
        "SELECT dt.code || '/' || bt.code || '@' || c.node_key || ':' || d.relative_kind, d.source_line, d.source_quote"
        " FROM dtype_relative_perf d JOIN data_type dt ON dt.data_type_id = d.data_type_id"
        " JOIN data_type bt ON bt.data_type_id = d.baseline_data_type_id JOIN component c ON c.component_id = d.component_id"
        " WHERE d.source_id = ?",
        1,
    ),
    ("data_path", "SELECT path_key, source_line, source_quote FROM data_path WHERE source_id = ?", 1),
    ("hardware_constraint", "SELECT code, source_line, source_quote FROM hardware_constraint WHERE source_id = ?", 1),
    ("component", "SELECT node_key, source_line, NULL FROM component WHERE source_id = ?", 1),
    (
        "component_relation",
        "SELECT s.node_key || ' ' || r.relation_type || ' ' || d.node_key, r.source_line, NULL"
        " FROM component_relation r JOIN component s ON s.component_id = r.src_component_id"
        " JOIN component d ON d.component_id = r.dst_component_id WHERE r.source_id = ?",
        1,
    ),
    (
        "instruction_queue",
        "SELECT core.node_key || ':' || unit.node_key || ':' || p.code, q.source_line, NULL"
        " FROM instruction_queue q JOIN component core ON core.component_id = q.core_component_id"
        " JOIN component unit ON unit.component_id = q.component_id"
        " JOIN pipeline p ON p.pipeline_id = q.pipeline_id WHERE q.source_id = ?",
        1,
    ),
    (
        "arch_feature",
        "SELECT a.code || ':' || f.feature_code, f.source_line, NULL FROM arch_feature f"
        " JOIN npu_arch a ON a.npu_arch_id = f.npu_arch_id WHERE f.source_id = ?",
        1,
    ),
    ("arch_change", "SELECT change_key, source_line, NULL FROM arch_change WHERE source_id = ?", 1),
    ("npu_arch", "SELECT code, source_line, NULL FROM npu_arch WHERE source_id = ?", 1),
    ("product_series", "SELECT code, source_line, NULL FROM product_series WHERE source_id = ?", 1),
    ("product", "SELECT code, source_line, NULL FROM product WHERE source_id = ?", 1),
    ("sku", "SELECT code, source_line, NULL FROM sku WHERE source_id = ?", 1),
    ("binning", "SELECT code, source_line, NULL FROM binning WHERE source_id = ?", 1),
    (
        "sku_binning",
        "SELECT k.code || ' -> ' || b.code, x.source_line, NULL FROM sku_binning x"
        " JOIN sku k ON k.sku_id = x.sku_id JOIN binning b ON b.binning_id = x.binning_id"
        " WHERE x.source_id = ?",
        1,
    ),
    ("sku_code_rule", "SELECT code, source_line, NULL FROM sku_code_rule WHERE source_id = ?", 1),
    (
        "sku_code_rule_segment",
        "SELECT r.code || ' ' || g.segment || '=' || g.value, g.source_line, NULL"
        " FROM sku_code_rule_segment g JOIN sku_code_rule r ON r.rule_id = g.rule_id"
        " WHERE g.source_id = ?",
        1,
    ),
    (
        "doc_conflict",
        "SELECT code || '（说法 A）', line_a, NULL FROM doc_conflict WHERE source_a_id = ?"
        " UNION ALL SELECT code || '（说法 B）', line_b, NULL FROM doc_conflict"
        " WHERE source_b_id = ?",
        2,
    ),
]


# ------------------------------------------------------------------ 错误
class QueryError(Exception):
    """查询失败。code 使用统一公共错误码，details 给机器读取，data 是已经得到的结果。"""

    def __init__(self, code, message, cause="", actions=(), details=None, data=None):
        super().__init__(message)
        if code not in COMMON_CODES:
            raise ValueError(f"未登记的错误码：{code}")
        self.code, self.message, self.cause = code, message, cause
        self.actions = [{"kind": "step", "text": text} for text in actions]
        self.details = details or {}
        self.data = data

    def as_json(self):
        return {
            "code": self.code,
            "message": self.message,
            "cause": self.cause,
            "actions": self.actions,
            "details": self.details,
        }


class Parser(argparse.ArgumentParser):
    """参数错误抛 QueryError，JSON 模式下也能拿到结构化错误。"""

    def error(self, message):
        raise QueryError("invalid_argument", message, actions=[f"运行 python3 {PROGRAM} --help 查看用法"])


class TextUnavailable(Exception):
    """取不到来源原文（例如没有 pdftotext）。"""


class Filter:
    """WHERE 子句与参数。"""

    def __init__(self):
        self.clauses, self.params = [], []

    def add(self, clause, *params):
        self.clauses.append(f"({clause})")
        self.params.extend(params)

    def where(self):
        return (" WHERE " + " AND ".join(self.clauses)) if self.clauses else ""


def placeholders(count):
    return ", ".join("?" * count)


def escape_like(text):
    return str(text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def add_search(flt, text, columns):
    """每个词都要出现在至少一列里。"""
    for word in str(text).split():
        pattern = f"%{escape_like(word)}%"
        flt.add(" OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in columns), *([pattern] * len(columns)))


def jsonable(value):
    """转成可以严格 JSON 序列化的值：非有限浮点数记为 None，其余类型转成字符串。"""
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item) for item in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return str(value)


# ------------------------------------------------------------------ 名称解析
BUILTIN_ARCH_ALIASES = {"a2": "2201", "a3": "2201", "a5": "3510"}


def fold(text):
    """比较别名用：小写并去掉分隔符，dav-c310、DAV_C310、dav c310 视为相同。"""
    return re.sub(r"[^0-9a-z]+", "", str(text).lower())


def arch_index(connection):
    """别名 -> 架构号集合。

    收进来的名称：架构号、dav 名、枚举名、系列、SocVersion、文档标签、型号、统一调用名、规格型号。
    """
    index = {}

    def put(alias, arch):
        key = fold(alias)
        if key:
            index.setdefault(key, set()).add(arch)

    for code, dav_code, enum_name in connection.execute("SELECT code, dav_code, enum_name FROM npu_arch"):
        for alias in (code, dav_code, enum_name):
            put(alias, code)
    for row in connection.execute(
        "SELECT arch_code, series_code, soc_version, doc_label, product_code,"
        " unified_call_name, soc_enum_name FROM v_product"
    ):
        for alias in row[1:]:
            put(alias, row["arch_code"])
    for sku_code, arch_code in connection.execute("SELECT sku_code, arch_code FROM v_sku"):
        put(sku_code, arch_code)
    for code, arch_code in connection.execute("SELECT binning_code, arch_code FROM v_binning"):
        put(code, arch_code)
    for alias, code in BUILTIN_ARCH_ALIASES.items():
        put(alias, code)
    return index


def arch_choices(connection):
    rows = connection.execute(
        "SELECT a.code, a.dav_code, group_concat(p.product_code, ', ') AS products"
        " FROM npu_arch a LEFT JOIN v_product p ON p.arch_code = a.code"
        " GROUP BY a.code ORDER BY a.code"
    ).fetchall()
    return [f"{row['code']}（{row['dav_code']}：{row['products'] or '无登记型号'}）" for row in rows]


def resolve_arch(connection, token):
    """把架构号、dav 名、枚举名、系列名、型号、统一调用名或规格型号解析成一个架构。"""
    key = fold(token)
    if not key:
        raise QueryError("invalid_argument", "架构不能为空")
    index = arch_index(connection)
    hits = set(index.get(key, ()))
    if not hits and len(key) >= 3:
        # 型号前缀：910b 命中 Ascend910B1~B4，950 命中 Ascend950PR 与 Ascend950DT
        prefixes = (key, "ascend" + key)
        hits = set()
        for alias, archs in index.items():
            if alias.startswith(prefixes):
                hits.update(archs)
    if len(hits) == 1:
        return arch_row(connection, next(iter(hits)))
    if not hits:
        raise QueryError(
            "not_found",
            f"没有与 {token!r} 对应的架构、系列或型号",
            cause="可以输入架构号、dav 名、枚举名、系列名、统一调用名、型号或规格型号。",
            details={"available": arch_choices(connection)},
        )
    raise QueryError(
        "invalid_argument",
        f"{token!r} 可能指多个架构：{'、'.join(sorted(hits))}",
        cause="请改用架构号。",
        details={"candidates": arch_choices(connection)},
    )


def arch_row(connection, code):
    row = connection.execute(
        "SELECT npu_arch_id AS arch_id, code, dav_code, enum_name, name FROM npu_arch WHERE code = ?", (code,)
    ).fetchone()
    if row is None:
        raise QueryError("not_found", f"没有架构 {code!r}")
    return dict(row)


def resolve_product(connection, token):
    rows = connection.execute(
        "SELECT product_code, arch_code FROM v_product WHERE product_code = ? OR product_code = ?",
        (token, "Ascend" + token),
    ).fetchall()
    if len(rows) != 1:
        raise QueryError(
            "not_found",
            f"没有型号 {token!r}",
            details={
                "available": [
                    row["product_code"]
                    for row in connection.execute("SELECT product_code FROM v_product ORDER BY product_code")
                ]
            },
        )
    return dict(rows[0])


AXIS_NAMES = {
    "ai_core": "核数档",
    "memory": "内存档",
    "clock": "主频档",
    "cpu": "AI CPU 配置档",
    "dvpp": "媒体预处理配置档",
}
AXIS_CODES = {name: code for code, name in AXIS_NAMES.items()}


def parse_sku_code(connection, token):
    """没登记的 SoC 版本号按编号规则解析。

    返回的字典里：series_code、arch_code 是规则所在的系列与架构；系列只有一个型号时 product_code 有值；
    binnings 是能从位段确定的规格分档；unknown 是规则没有登记的位段取值。没有规则匹配时返回 None。
    """
    rules = connection.execute(
        "SELECT r.rule_id, r.code, r.pattern, ps.code AS series_code, ps.series_id, a.code AS arch_code"
        " FROM sku_code_rule r JOIN product_series ps ON ps.series_id = r.series_id"
        " JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id ORDER BY r.code"
    ).fetchall()
    for rule in rules:
        match = re.fullmatch(rule["pattern"], token)
        if not match:
            continue
        binnings, unknown = [], []
        for segment, value in match.groupdict().items():
            if value is None:
                continue
            hit = connection.execute(
                "SELECT b.code FROM sku_code_rule_segment g LEFT JOIN binning b ON b.binning_id = g.binning_id"
                " WHERE g.rule_id = ? AND g.segment = ? AND g.value = ?",
                (rule["rule_id"], segment, value),
            ).fetchone()
            if hit is None:
                unknown.append(f"{segment}={value}")  # 规则没有登记这个取值，判断不了它属于哪个档位
            elif hit[0]:
                binnings.append(hit[0])  # 登记了取值但没有对应档位的，不算能解析的档位
        products = [
            row[0]
            for row in connection.execute(
                "SELECT code FROM product WHERE series_id = ? ORDER BY code", (rule["series_id"],)
            )
        ]
        return {
            "sku_code": token,
            "series_code": rule["series_code"],
            "arch_code": rule["arch_code"],
            "product_code": products[0] if len(products) == 1 else None,
            "registered": False,
            "rule": rule["code"],
            "folded": False,
            "binnings": binnings,
            "unknown": unknown,
        }
    return None


def resolve_sku(connection, token):
    """把名字解析成规格型号：已登记的按登记返回；没登记但符合某条编号规则的，按规则解析出系列与档位。"""
    columns = "sku_code, series_code, arch_code, product_code, binnings"
    rows = connection.execute(f"SELECT {columns} FROM v_sku WHERE sku_code = ?", (token,)).fetchall()
    folded = False
    if not rows:
        rows = connection.execute(f"SELECT {columns} FROM v_sku WHERE sku_code = ? COLLATE NOCASE", (token,)).fetchall()
        folded = bool(rows)
    if len(rows) == 1:
        row = dict(rows[0])
        return {
            "sku_code": row["sku_code"],
            "series_code": row["series_code"],
            "arch_code": row["arch_code"],
            "product_code": row["product_code"],
            "registered": True,
            "rule": None,
            "folded": folded,
            "binnings": row["binnings"].split("+") if row["binnings"] else [],
            "unknown": [],
        }
    parsed = parse_sku_code(connection, token)
    if parsed:
        return parsed
    raise QueryError(
        "not_found",
        f"没有规格型号 {token!r}",
        cause="写完整的 SoC 版本号，如 Ascend950PR_9589；各系列登记了哪些档位用 binning 命令查看。",
        details={
            "available": [row["sku_code"] for row in connection.execute("SELECT sku_code FROM v_sku ORDER BY sku_code")]
        },
    )


def resolve_binning(connection, token):
    rows = connection.execute("SELECT code FROM binning WHERE code = ?", (token,)).fetchall()
    if len(rows) != 1:
        raise QueryError(
            "not_found",
            f"没有规格分档 {token!r}",
            details={
                "available": [row["code"] for row in connection.execute("SELECT code FROM binning ORDER BY code")]
            },
        )
    return rows[0][0]


def note_sku_resolution(connection, sku):
    """规格型号的解析结果需要说明时给出提醒：哪些档位是按编号规则推断的，哪些规格轴没有归属。"""
    known = set(sku["binnings"])
    if sku["folded"]:
        warn(f"按不区分大小写匹配到规格型号 {sku['sku_code']}")
    if not sku["registered"]:
        warn(
            f"规格型号 {sku['sku_code']} 没有登记。按编号规则 {sku['rule']} 解析出所属系列 {sku['series_code']}"
            + (f" 和规格分档 {'、'.join(sku['binnings'])}" if known else "")
            + "，这是推断，采信程度为 partial；回答里要写明，并提示用 npu-smi info -t soc_version 核实设备。"
        )
    if sku["unknown"]:
        warn(f"编号规则没有登记位段取值 {'、'.join(sku['unknown'])}，判断不了它属于哪个档位。")
    series_axes = [
        row[0]
        for row in connection.execute(
            "SELECT DISTINCT b.axis FROM binning b JOIN product_series ps ON ps.series_id = b.series_id"
            " WHERE ps.code = ? ORDER BY b.axis",
            (sku["series_code"],),
        )
    ]
    have = {
        row[0]
        for row in connection.execute(
            "SELECT axis FROM binning WHERE code IN (" + placeholders(max(1, len(known))) + ")", list(known) or [""]
        )
    }
    missing = [AXIS_NAMES.get(axis, axis) for axis in series_axes if axis not in have]
    if missing:
        what = "无法从编号确定" if not sku["registered"] else "没有登记它的归属"
        detail = ""
        if sku["registered"] and sku["product_code"]:
            # 型号下这些轴上有档位，只是没有规格型号登记归属：把档位列出来，由使用者对照设备读数
            candidates = [
                f"{row[0]}（{AXIS_NAMES.get(row[1], row[1])}）"
                for row in connection.execute(
                    "SELECT binning_code, axis FROM v_product_binning WHERE product_code = ? AND basis = 'series'"
                    " AND axis IN (" + placeholders(len(missing)) + ") ORDER BY binning_code",
                    [sku["product_code"], *[AXIS_CODES[name] for name in missing]],
                )
            ]
            if candidates:
                detail = f"它的型号下登记了 {'、'.join(candidates)}，但没有规格型号登记归属，判断不了它属于哪个。"
        warn(f"{'、'.join(missing)}{what}，这些规格查不到；{detail}请用 npu-smi info 核对设备读数。")


def public(resolved):
    """给出去的 resolved 不带以下划线开头的内部字段。"""
    return {name: value for name, value in resolved.items() if not name.startswith("_")}


def resolve_component(connection, key, arch):
    """组件标识：完整的 node_key，或末段（UB 匹配 AI_CORE/AIV/UB）。只在同一个架构内解析。"""
    sql = "SELECT component_id, node_key, name, npu_arch_id AS arch_id FROM component WHERE npu_arch_id = ? AND {match}"
    rows = connection.execute(sql.format(match="node_key = ?"), (arch["arch_id"], key)).fetchall()
    if not rows:
        rows = connection.execute(
            sql.format(match="node_key LIKE ? ESCAPE '\\' ORDER BY node_key"),
            (arch["arch_id"], "%/" + escape_like(key)),
        ).fetchall()
    if len(rows) == 1:
        return dict(rows[0])
    if len(rows) > 1:
        raise QueryError(
            "invalid_argument",
            f"组件标识 {key!r} 在架构 {arch['code']} 下不唯一",
            cause="请写完整的 node_key。",
            details={"candidates": [row["node_key"] for row in rows]},
        )
    near = connection.execute(
        "SELECT node_key FROM component WHERE npu_arch_id = ? AND"
        " (node_key LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\')"
        " ORDER BY node_key LIMIT 20",
        (arch["arch_id"], f"%{escape_like(key)}%", f"%{escape_like(key)}%"),
    ).fetchall()
    raise QueryError(
        "not_found",
        f"架构 {arch['code']} 下没有组件 {key!r}",
        actions=[f"python3 {PROGRAM} identity --arch {arch['code']} --tree 查看组件树"],
        details={"similar": [row["node_key"] for row in near]},
    )


def resolve_codes(connection, table, column, text, label, separators=r"[,\s]+"):
    """编码列表逐个核对是否存在。"""
    codes = [code for code in re.split(separators, str(text)) if code]
    known = {row[0] for row in connection.execute(f"SELECT {column} FROM {table}") if row[0]}
    missing = [code for code in codes if code not in known]
    if missing:
        raise QueryError(
            "not_found",
            f"没有{label}：{'、'.join(missing)}",
            details={"unknown": missing, "available": sorted(known)[:80]},
        )
    return codes


def check_choice(connection, table, column, value):
    if value is None:
        return
    known = sorted({row[0] for row in connection.execute(f"SELECT {column} FROM {table}") if row[0]})
    if value not in known:
        raise QueryError(
            "invalid_argument", f"{column} 只能是 {'、'.join(known)}，收到 {value!r}", details={"available": known}
        )


def apply_arch(connection, args, flt, column="_v.arch_code"):
    """处理 --arch / --product / --sku：确定架构并加上架构过滤。"""
    resolved, arch = {}, None
    if getattr(args, "product", None):
        product = resolve_product(connection, args.product)
        arch = arch_row(connection, product["arch_code"])
        resolved["product"] = product["product_code"]
    if getattr(args, "sku", None):
        sku = resolve_sku(connection, args.sku)
        if arch is not None and arch["code"] != sku["arch_code"]:
            raise QueryError("invalid_argument", "型号与规格型号不属于同一架构")
        arch = arch_row(connection, sku["arch_code"])
        resolved["sku"], resolved["_sku"] = sku["sku_code"], sku
        resolved["binnings"] = sku["binnings"]
        resolved["registered"], resolved["rule"] = sku["registered"], sku["rule"]
        note_sku_resolution(connection, sku)
    if getattr(args, "arch", None):
        target = resolve_arch(connection, args.arch)
        if arch is not None and arch["code"] != target["code"]:
            raise QueryError(
                "invalid_argument",
                f"{resolved.get('product') or resolved.get('sku')} 属于架构 {arch['code']}，"
                f"与 --arch {target['code']} 不一致",
            )
        arch = target
        kind = name_kind(connection, args.arch)
        if kind == "product":
            warn(
                f"--arch {args.arch} 按它所属的架构 {arch['code']} 过滤，结果里也包含同一架构下其他型号的整芯片规格；"
                f"只看这个型号用 --product {args.arch}"
            )
        elif kind == "sku":
            warn(f"--arch {args.arch} 按它所属的架构 {arch['code']} 过滤；只看这个规格型号用 --sku {args.arch}")
        elif kind == "binning":
            warn(f"--arch {args.arch} 按它所属的架构 {arch['code']} 过滤；只看这个规格分档用 --binning {args.arch}")
    if arch is not None:
        flt.add(f"{column} = ?", arch["code"])
        resolved["arch"] = arch["code"]
    return arch, resolved


def name_kind(connection, token):
    """--arch 里写的是架构名、型号还是规格型号。型号和系列名都会落到它所属的架构。"""
    key = fold(token)
    for code, dav_code, enum_name in connection.execute("SELECT code, dav_code, enum_name FROM npu_arch"):
        if key in {fold(code), fold(dav_code), fold(enum_name)}:
            return "arch"
    for row in connection.execute("SELECT product_code, unified_call_name FROM v_product"):
        if key in {fold(row[0]), fold(row[1] or "")}:
            return "product"
    for sql, kind in (("SELECT sku_code FROM v_sku", "sku"), ("SELECT code FROM binning", "binning")):
        for (code,) in connection.execute(sql):
            if fold(code) == key:
                return kind
    return "arch"


def require_component(connection, args, arch, option="component"):
    value = getattr(args, option, None)
    if not value:
        return None
    if arch is None:
        raise QueryError(
            "invalid_argument",
            "按组件查询需要先用 --arch 指定架构，或用 --product / --sku 指定型号",
            cause="组件标识只在同一个架构内唯一。",
        )
    return resolve_component(connection, value, arch)


def component_ids(connection, component, subtree):
    """组件自身（或连同全部下级）的 component_id 列表。"""
    if not subtree:
        return [component["component_id"]]
    return [
        row[0]
        for row in connection.execute(
            "SELECT component_id FROM component WHERE npu_arch_id = ? AND node_key LIKE ? ESCAPE '\\'",
            (component["arch_id"], escape_like(component["node_key"]) + "/%"),
        )
    ]


def apply_conditions(connection, args, flt):
    """--conditions 精确匹配一组条件；--with 要求包含某个条件；--unconditional 只要不带条件的行。"""
    resolved = {}
    if getattr(args, "conditions", None) is not None:
        codes = resolve_codes(connection, "condition", "code", args.conditions, "这样的条件编码", r"[+,\s]+")
        signature = "+".join(sorted(codes))
        flt.add("conditions = ?" if signature else "conditions IS NULL", *([signature] if signature else []))
        resolved["conditions"] = signature or "无条件"
    if getattr(args, "unconditional", False):
        flt.add("conditions IS NULL")
        resolved["conditions"] = "无条件"
    for text in getattr(args, "with_", None) or []:
        for code in resolve_codes(connection, "condition", "code", text, "这样的条件编码", r"[+,\s]+"):
            flt.add("('+' || COALESCE(_v.conditions, '') || '+') LIKE ?", f"%+{code}+%")
            resolved.setdefault("with", []).append(code)
    return resolved


# ------------------------------------------------------------------ 数据库
def module_root(args):
    return Path(args.module_root).expanduser() if getattr(args, "module_root", None) else MODULE_ROOT


def open_database(args):
    """打开只读连接。--db 指定的数据库直接使用；默认缓存缺失时按需自动构建。"""
    if args.db:
        path = Path(args.db).expanduser()
        if not path.is_file():
            raise QueryError("not_found", f"数据库不存在：{path}", actions=[f"python3 {PROGRAM} build --output {path}"])
        rebuild = f"python3 {PROGRAM} build --output '{path}' --force"
    else:
        root = module_root(args)
        try:
            path, _ = loader.default_output(root)
        except loader.LoadError as error:
            raise QueryError(
                "state_invalid",
                "硬件模型的数据没有通过校验",
                cause=str(error),
                actions=["按提示修正 data/ 下对应的数据文件后重试"],
            ) from None
        except OSError as error:
            raise QueryError("io_error", "无法定位硬件模型数据库", cause=str(error)) from None
        path = Path(path)
        if not path.is_file():
            try:
                path, _ = loader.ensure_database(output=path, module_root=root, prune_stale=True)
            except loader.LoadError as error:
                raise QueryError(
                    "state_invalid",
                    "硬件模型的数据没有通过校验",
                    cause=str(error),
                    actions=["按提示修正 data/ 下对应的数据文件后重试"],
                ) from None
            except (OSError, sqlite3.Error) as error:
                raise QueryError(
                    "io_error",
                    "自动构建本地硬件事实数据库失败",
                    cause=str(error),
                    actions=[f"python3 {PROGRAM} build --force"],
                ) from None
        rebuild = f"python3 {PROGRAM} build --force"
    try:
        connection = loader.connect_readonly(path)
        connection.row_factory = sqlite3.Row
        meta = dict(connection.execute("SELECT key, value FROM schema_meta"))
    except sqlite3.Error as error:
        raise QueryError(
            "state_invalid", f"{path} 不是可用的硬件模型数据库", cause=str(error), actions=[f"重新构建：{rebuild}"]
        ) from None
    if meta.get("schema_version") != loader.SCHEMA_VERSION:
        connection.close()
        raise QueryError("state_invalid", "数据库的结构版本与当前程序不匹配", actions=[f"重新构建：{rebuild}"])
    info = {
        "path": str(path),
        "data_version": meta.get("data_version"),
        "built_at": meta.get("built_at"),
        "rows": sum(json.loads(meta.get("row_counts", "{}")).values()),
    }
    return connection, info


# ------------------------------------------------------------------ 列表查询
def limit_of(args):
    limit = getattr(args, "limit", DEFAULT_LIMIT)
    if limit is not None and limit < 0:
        raise QueryError(
            "invalid_argument",
            f"--limit 不能为负数：{limit}",
            actions=["传入正整数限制行数，或传入 0 表示不限制"],
        )
    return MAX_LIMIT if limit == 0 else max(1, min(limit, MAX_LIMIT))


def fetch(connection, sql, params, limit):
    """多取一行判断是否截断。返回 (行字典, 是否截断, 全部列名)。"""
    cursor = connection.execute(sql, params)
    rows = cursor.fetchmany(limit + 1)
    truncated = len(rows) > limit
    return [dict(row) for row in rows[:limit]], truncated, [item[0] for item in cursor.description]


def add_source(rows):
    for row in rows:
        if row.get("source_key") is not None and row.get("source_line") is not None:
            row["source"] = f"{row['source_key']}:{row['source_line']}"


def choose_columns(args, available, default):
    if getattr(args, "columns", None):
        wanted = [name.strip() for name in args.columns.split(",") if name.strip()]
        unknown = [name for name in wanted if name not in available]
        if unknown:
            raise QueryError("invalid_argument", f"没有这些列：{'、'.join(unknown)}", details={"available": available})
        return wanted
    cmd = getattr(args, "command", None)
    if getattr(args, "compact", False) and not getattr(args, "full", False):
        compact_spec = (JSON_COMPACT_COLUMNS if args.format == "json" else COMPACT_COLUMNS).get(cmd)
        if compact_spec:
            picked = [name for name in compact_spec.split() if name in available]
            if picked:
                return picked
    if args.format in ("json", "csv") or getattr(args, "full", False):
        return available
    return [name for name in default if name in available]


def project(rows, columns):
    return [{column: row.get(column) for column in columns} for row in rows]


def list_command(view, default, order, build_filter):
    def handler(connection, args):
        flt = Filter()
        resolved = build_filter(connection, args, flt)
        rows, truncated, available = fetch(
            connection, f"SELECT * FROM {view} AS _v{flt.where()} ORDER BY {order}", flt.params, limit_of(args)
        )
        add_source(rows)
        if "source_key" in available and "source_line" in available and "source" not in available:
            available = available + ["source"]
        columns = choose_columns(args, available, default.split())
        data = {
            "count": len(rows),
            "truncated": truncated,
            "limit": limit_of(args),
            "resolved": public(resolved),
            "tables": [{"title": None, "columns": columns, "rows": project(rows, columns)}],
        }
        if resolved.get("_summary"):
            data["conclusion"] = resolved["_summary"]  # 先给结论（如规格型号各关键参数采用的取值），再给明细
        if not rows:
            data["hint"] = HINT_EMPTY
        return data

    return handler


def specs_filter(connection, args, flt):
    arch, resolved = apply_arch(connection, args, flt)
    if args.product:
        # 型号自身的取值，加上它适用的各规格分档的取值（哪些档位适用见 v_product_binning）
        flt.add(
            "(subject_kind = 'product' AND _v.subject = ?) OR (subject_kind = 'binning' AND _v.binning_code IN ("
            "SELECT binning_code FROM v_product_binning WHERE product_code = ?))",
            resolved["product"],
            resolved["product"],
        )
    if args.binning:
        flt.add("subject_kind = 'binning' AND _v.binning_code = ?", resolve_binning(connection, args.binning))
        resolved["binning"] = args.binning
    if args.sku:
        clause, params = sku_scope(connection, resolved["_sku"])
        flt.add(clause, *params)
        if not (
            args.metrics
            or args.component
            or args.subtree
            or getattr(args, "conditions", None)
            or getattr(args, "with_", None)
            or getattr(args, "unconditional", None)
        ):
            # 问的是“这个规格型号的参数是什么”：先给结论，再给全部相关规格
            parameters = sku_parameters(connection, resolved["_sku"])
            param_keys = ("metric_code", "text", "subject_kind", "subject", "evidence", "source")
            resolved["parameters"] = []
            for _, chosen in parameters:
                for row in chosen:
                    resolved["parameters"].append({key: row[key] for key in param_keys})
            resolved["_summary"] = sku_summary(resolved["_sku"], parameters)
    if args.kind:
        flt.add("subject_kind = ?", args.kind)
    component = require_component(connection, args, arch)
    if component:
        resolved["component"] = component["node_key"]
        if args.subtree:
            flt.add(
                "_v.subject = ? OR _v.subject LIKE ? ESCAPE '\\'",
                component["node_key"],
                escape_like(component["node_key"]) + "/%",
            )
        else:
            flt.add("_v.subject = ?", component["node_key"])
    if args.metrics:
        codes = resolve_codes(connection, "metric", "code", args.metrics, "这样的指标")
        flt.add(f"_v.metric_code IN ({placeholders(len(codes))})", *codes)
        resolved["metrics"] = codes
    for option in ("evidence", "value_kind", "bound"):
        if getattr(args, option):
            flt.add(f"_v.{option} = ?", getattr(args, option))
            resolved[option] = getattr(args, option)
    resolved.update(apply_conditions(connection, args, flt))
    if args.search:
        add_search(
            flt,
            args.search,
            [
                "_v.spec_key",
                "_v.metric_code",
                "_v.metric_name",
                "_v.value_text",
                "_v.notes",
                "_v.symbol",
                "_v.derivation",
            ],
        )
    return resolved


def api_clause(connection, flt, symbol, table, id_column):
    """按接口符号过滤：先精确匹配，没有再按包含匹配。"""
    if connection.execute(f"SELECT 1 FROM {table} WHERE api_symbol = ? COLLATE NOCASE LIMIT 1", (symbol,)).fetchone():
        flt.add(
            f"EXISTS (SELECT 1 FROM {table} a WHERE a.{id_column} = _v.{id_column}"
            " AND a.api_symbol = ? COLLATE NOCASE)",
            symbol,
        )
        return symbol
    pattern = f"%{escape_like(symbol)}%"
    if not connection.execute(
        f"SELECT 1 FROM {table} WHERE api_symbol LIKE ? ESCAPE '\\' LIMIT 1", (pattern,)
    ).fetchone():
        raise QueryError(
            "not_found",
            f"没有与接口 {symbol!r} 相关的记录",
            details={
                "available": [
                    row[0] for row in connection.execute(f"SELECT DISTINCT api_symbol FROM {table} ORDER BY 1")
                ]
            },
        )
    flt.add(
        f"EXISTS (SELECT 1 FROM {table} a WHERE a.{id_column} = _v.{id_column} AND a.api_symbol LIKE ? ESCAPE '\\')",
        pattern,
    )
    return pattern


def constraints_filter(connection, args, flt):
    arch, resolved = apply_arch(connection, args, flt)
    component = require_component(connection, args, arch)
    if component:
        ids = component_ids(connection, component, args.subtree)
        flt.add(
            "EXISTS (SELECT 1 FROM constraint_component r WHERE r.constraint_id = _v.constraint_id"
            f" AND r.component_id IN ({placeholders(len(ids))}))",
            *ids,
        )
        resolved["component"] = component["node_key"]
    if args.category:
        category = connection.execute(
            "SELECT code FROM constraint_category WHERE code = ?", (args.category,)
        ).fetchone()
        pattern = args.category if category else f"%{escape_like(args.category)}%"
        flt.add("_v.category_code LIKE ? ESCAPE '\\'", pattern)
        resolved["category"] = args.category
    check_choice(connection, "hardware_constraint", "nature", args.nature)
    check_choice(connection, "hardware_constraint", "severity", args.severity)
    for option, column in (
        ("nature", "nature"),
        ("severity", "severity"),
        ("feature", "feature_code"),
        ("path", "data_path_key"),
    ):
        if getattr(args, option):
            flt.add(f"_v.{column} = ?", getattr(args, option))
            resolved[option] = getattr(args, option)
    if args.api:
        resolved["api"] = api_clause(connection, flt, args.api, "constraint_api", "constraint_id")
    resolved.update(apply_conditions(connection, args, flt))
    if args.search:
        add_search(
            flt,
            args.search,
            [
                "_v.code",
                "_v.title",
                "_v.statement",
                "_v.recommendation",
                "_v.notes",
                "_v.apis",
                "_v.components",
                "_v.category_name",
            ],
        )
    return resolved


def paths_filter(connection, args, flt):
    arch, resolved = apply_arch(connection, args, flt)
    component = require_component(connection, args, arch)
    if component:
        resolved["component"] = component["node_key"]
        if args.subtree:
            flt.add(
                "_v.src LIKE ? ESCAPE '\\' OR _v.via LIKE ? ESCAPE '\\' OR _v.dst LIKE ? ESCAPE '\\'",
                *[escape_like(component["node_key"]) + "%"] * 3,
            )
        else:
            flt.add("_v.src = ? OR _v.via = ? OR _v.dst = ?", *[component["node_key"]] * 3)
    for option, column in (("src", "src"), ("dst", "dst")):
        endpoint = require_component(connection, args, arch, option)
        if endpoint:
            flt.add(f"_v.{column} = ?", endpoint["node_key"])
            resolved[option] = endpoint["node_key"]
    check_choice(connection, "data_path", "status", args.status)
    check_choice(connection, "data_path", "path_kind", args.kind)
    check_choice(connection, "data_path", "link_type", args.link)
    for option, column in (
        ("status", "status"),
        ("kind", "path_kind"),
        ("link", "link_type"),
        ("pipeline", "pipeline"),
    ):
        if getattr(args, option):
            flt.add(f"_v.{column} = ?", getattr(args, option))
            resolved[option] = getattr(args, option)
    resolved.update(apply_conditions(connection, args, flt))
    if args.search:
        add_search(flt, args.search, ["_v.path_key", "_v.notes", "_v.src", "_v.via", "_v.dst"])
    return resolved


def dtype_filter(connection, args, flt):
    arch, resolved = apply_arch(connection, args, flt)
    component = require_component(connection, args, arch, "unit")
    if component:
        flt.add("_v.unit_key = ?", component["node_key"])
        resolved["unit"] = component["node_key"]
    if args.data_type:
        resolved["data_type"] = resolve_data_type(connection, args.data_type)
        flt.add(
            "_v.data_type = ? OR _v.paired_data_type = ? OR _v.baseline_data_type = ?", *[resolved["data_type"]] * 3
        )
    for option in ("role", "support", "scope"):
        if getattr(args, option):
            check_choice(connection, "v_dtype_support", option, getattr(args, option))
            flt.add(f"_v.{option} = ?", getattr(args, option))
            resolved[option] = getattr(args, option)
    if args.search:
        add_search(flt, args.search, ["_v.notes"])
    return resolved


def resolve_data_type(connection, token):
    """数据类型：编码、文档简写（S8、FP16）或省略后缀的写法（int8、fp8_e4m3）。"""
    text = str(token).strip()
    exact = connection.execute(
        "SELECT code FROM data_type WHERE code = ? COLLATE NOCASE OR shorthand = ? COLLATE NOCASE"
        " OR code = ? COLLATE NOCASE",
        (text, text, text + "_t"),
    ).fetchone()
    if exact:
        return exact[0]
    codes = sorted(
        row[0] for row in connection.execute("SELECT code FROM data_type") if row[0].lower().startswith(text.lower())
    )
    if len(codes) == 1:
        return codes[0]
    raise QueryError(
        "not_found",
        f"数据类型 {token!r} 不唯一" if codes else f"没有数据类型 {token!r}",
        details={"candidates": codes}
        if codes
        else {"available": [row[0] for row in connection.execute("SELECT code FROM data_type ORDER BY code")]},
    )


def queue_filter(connection, args, flt):
    arch, resolved = apply_arch(connection, args, flt)
    for option, column in (("core", "core_key"), ("unit", "unit_key")):
        component = require_component(connection, args, arch, option)
        if component:
            flt.add(f"_v.{column} = ?", component["node_key"])
            resolved[option] = component["node_key"]
    if args.pipeline:
        resolve_codes(connection, "pipeline", "code", args.pipeline, "这样的流水线")
        flt.add("_v.pipeline = ?", args.pipeline)
        resolved["pipeline"] = args.pipeline
    return resolved


def throughput_filter(connection, args, flt):
    arch, resolved = apply_arch(connection, args, flt)
    component = require_component(connection, args, arch, "unit")
    if component:
        flt.add("_v.unit_key = ?", component["node_key"])
        resolved["unit"] = component["node_key"]
    for option, column in (
        ("exec_model", "exec_model"),
        ("api_layer", "api_layer"),
        ("value_kind", "value_kind"),
    ):
        val = getattr(args, option)
        if val:
            check_choice(connection, "instruction_throughput", column, val)
            flt.add(f"_v.{column} = ?", val)
            resolved[option] = val
    if args.issue_slots is not None:
        flt.add("_v.issue_slots = ?", args.issue_slots)
        resolved["issue_slots"] = args.issue_slots
    if args.op:
        op_terms = [part.strip().lower() for part in str(args.op).split(",") if part.strip()]
        if op_terms:
            op_clauses = []
            op_params = []
            for q in op_terms:
                like = f"%{escape_like(q)}%"
                op_clauses.append(
                    "(lower(_v.op_name) = ? OR lower(_v.api_name) = ? "
                    "OR lower(_v.op_name) LIKE ? ESCAPE '\\' OR lower(_v.api_name) LIKE ? ESCAPE '\\')"
                )
                op_params.extend([q, q, like, like])
            flt.add(" OR ".join(op_clauses), *op_params)
            resolved["op"] = op_terms if len(op_terms) > 1 else args.op
    if args.dtype:
        dt_terms = [part.strip().lower() for part in str(args.dtype).split(",") if part.strip()]
        if dt_terms:
            dt_clauses = []
            dt_params = []
            for raw_d in dt_terms:
                candidates = [raw_d]
                mapped = _THROUGHPUT_DTYPE_ALIASES.get(raw_d)
                if mapped and mapped not in candidates:
                    candidates.append(mapped)
                for d in candidates:
                    like = f"%{escape_like(d)}%"
                    dt_clauses.append(
                        "(lower(_v.src_dtype) = ? OR lower(_v.dst_dtype) = ? "
                        "OR lower(_v.src_dtype) LIKE ? ESCAPE '\\' OR lower(_v.dst_dtype) LIKE ? ESCAPE '\\')"
                    )
                    dt_params.extend([d, d, like, like])
            flt.add(" OR ".join(dt_clauses), *dt_params)
            resolved["dtype"] = dt_terms if len(dt_terms) > 1 else args.dtype
    if args.search:
        add_search(
            flt,
            args.search,
            ["_v.throughput_key", "_v.op_name", "_v.api_name", "_v.src_dtype", "_v.dst_dtype", "_v.hw_instruction", "_v.notes"],
        )
    return resolved


def features_filter(connection, args, flt):
    _, resolved = apply_arch(connection, args, flt)
    if args.feature:
        codes = resolve_codes(connection, "feature", "code", args.feature, "这样的特性")
        flt.add(f"_v.feature_code IN ({placeholders(len(codes))})", *codes)
        resolved["feature"] = codes
    check_choice(connection, "arch_feature", "support", args.support)
    if args.support:
        flt.add("_v.support = ?", args.support)
        resolved["support"] = args.support
    if args.search:
        add_search(flt, args.search, ["_v.feature_code", "_v.feature_name", "_v.description", "_v.notes"])
    return resolved


def changes_filter(connection, args, flt):
    resolved = {}
    for option, column in (("from_arch", "from_arch"), ("to_arch", "to_arch")):
        if getattr(args, option):
            arch = resolve_arch(connection, getattr(args, option))
            flt.add(f"_v.{column} = ?", arch["code"])
            resolved[option] = arch["code"]
    if args.area:
        flt.add("_v.area LIKE ? ESCAPE '\\'", f"%{escape_like(args.area)}%")
        resolved["area"] = args.area
    if args.api:
        resolved["api"] = api_clause(connection, flt, args.api, "arch_change_api", "change_id")
    if args.search:
        add_search(
            flt,
            args.search,
            [
                "_v.change_key",
                "_v.area",
                "_v.change",
                "_v.impact",
                "_v.apis",
                "_v.related_feature_code",
                "_v.related_path_key",
                "_v.related_constraint_code",
            ],
        )
    return resolved


def conflicts_filter(connection, args, flt):
    _, resolved = apply_arch(connection, args, flt)
    if args.search:
        add_search(
            flt, args.search, ["_v.code", "_v.topic", "_v.statement_a", "_v.statement_b", "_v.resolution", "_v.notes"]
        )
    return resolved


def sku_scope(connection, sku):
    """specs 里属于这个规格型号的行。

    包括它自己的读数、组件在它上面的读数、归属的规格分档的取值、型号对各档位都成立的取值。
    架构级规格（组件、通路）不在这里，用 --arch 查。
    """
    clauses = [
        "subject_kind = 'sku' AND _v.subject = ?",
        "subject_kind = 'sku_component' AND _v.sku_component LIKE ? ESCAPE '\\'",
    ]
    params = [sku["sku_code"], escape_like(sku["sku_code"]) + " 上的 %"]
    if sku["binnings"]:
        clauses.append("subject_kind = 'binning' AND _v.binning_code IN (" + placeholders(len(sku["binnings"])) + ")")
        params += sku["binnings"]
    if sku["product_code"]:
        clauses.append("subject_kind = 'product' AND _v.subject = ?")
        params.append(sku["product_code"])
    return "(" + " OR ".join(clauses) + ")", params


# 规格型号的关键参数，以及写成人话的模板
KEY_METRICS = (
    ("cube_core_count", "{} 个 Cube Core"),
    ("vector_core_count", "{} 个 Vector Core"),
    ("clock_frequency", "主频 {}"),
    ("hbm_capacity", "内存容量 {}"),
    ("hbm_bandwidth", "内存带宽 {}"),
    ("l2_cache_capacity", "L2 {}"),
)


def sku_parameters(connection, sku):
    """规格型号的每个关键参数采用哪一条取值，按“自己的读数、所属档位、型号”的顺序取第一个有登记的一层。

    同一层里同一指标有多行时，有不带条件的就采用那一行，否则全部列出（例如按读、写、拷贝分行的带宽）。
    返回 [(指标编码, [采用的行])]，没有登记的关键参数对应的列表为空。
    """
    scopes = [("sku", "subject_kind = 'sku' AND _v.subject = ?", [sku["sku_code"]])]
    if sku["binnings"]:
        scopes.append(
            (
                "binning",
                "subject_kind = 'binning' AND _v.binning_code IN (" + placeholders(len(sku["binnings"])) + ")",
                list(sku["binnings"]),
            )
        )
    if sku["product_code"]:
        scopes.append(("product", "subject_kind = 'product' AND _v.subject = ?", [sku["product_code"]]))
    names = dict(connection.execute("SELECT code, name FROM condition"))
    result = []
    for metric, template in KEY_METRICS:
        chosen = []
        for _, clause, params in scopes:
            rows = query(
                connection,
                "SELECT subject, subject_kind, metric_code, conditions, display, value_numeric,"
                " evidence, source_key, source_line FROM v_spec AS _v WHERE _v.metric_code = ? AND "
                + clause
                + " ORDER BY _v.conditions",
                [metric, *params],
            )
            if not rows:
                continue
            chosen = [row for row in rows if not row["conditions"]] or sorted(
                rows, key=lambda row: row["value_numeric"] or 0, reverse=True
            )  # 分行的带宽按从大到小列
            for row in chosen:
                codes = row["conditions"].split("+") if row["conditions"] else []
                scope = "、".join(names.get(code, code) for code in codes)
                row["text"] = template.format((scope + " " if scope else "") + row["display"])
                row.pop("conditions")
                row.pop("value_numeric")
            break
        result.append((metric, chosen))
    return result


def sku_summary(sku, parameters):
    """把采用的关键参数写成一句话，供人直接读。"""
    notes = {"product": "型号级"}  # 型号的取值对各档位都成立，不是这个 SKU 专属的
    found = []
    for _, chosen in parameters:
        for row in chosen:
            kind_note = notes.get(row["subject_kind"])
            if kind_note or row["evidence"] != "verified":
                tags = [tag for tag in (kind_note, row["evidence"]) if tag and tag != "verified"]
                found.append(f"{row['text']}（{'，'.join(tags)}）")
            else:
                found.append(row["text"])
    key_metric_map = dict(KEY_METRICS)
    missing = []
    for metric, chosen in parameters:
        if not chosen:
            template = key_metric_map[metric]
            label = template.split(" {}")[0].replace(" 个 Cube Core", "核数").replace(" 个 Vector Core", " Vector 核数")
            missing.append(label)
    text = f"{sku['sku_code']} 的关键参数：" + ("、".join(found) if found else "都没有登记") + "。"
    if missing:
        text += f"没有登记：{'、'.join(missing)}。"
    order = (
        "取值顺序：规格型号自己的读数 > 所属档位 > 型号。"
        if sku["registered"]
        else "该规格型号没有登记，档位是按编号规则推断的；取值顺序：所属档位 > 型号。"
    )
    return text + order + "标 partial 的要连同出处一起说明，标型号级的取值对整个型号成立。"


def scaled(value, giga, giga_name, mega, mega_name):
    """字节数或速率换成好读的写法：达到大单位就用大单位。"""
    if value is None:
        return None
    if value >= giga:
        return f"{value / giga:g} {giga_name}"
    return f"{value / mega:g} {mega_name}"


# 默认列给人看（卡片式输出会跳过空值）；axis 的编码、档位说明只在 JSON、CSV 和 --full 里给出
BINNING_COLUMNS = [
    "arch_code",
    "series_code",
    "binning_code",
    "axis_name",
    "name",
    "cube_core_count",
    "vector_core_count",
    "clock",
    "hbm",
    "bandwidth",
    "l2",
    "sku_count",
    "skus",
    "evidence",
    "source",
    "notes",
]
BINNING_EXTRA = ["axis", "description"]


def binning_rows(connection, where, params):
    rows = query(
        connection,
        "SELECT arch_code, series_code, binning_code, axis, name, cube_core_count,"
        " vector_core_count, clock_frequency_hz, hbm_capacity_bytes, hbm_bandwidth_bytes_per_s, l2_cache_bytes,"
        " sku_count, skus, evidence, source_key, source_line, description, notes FROM v_binning AS _v"
        + where
        + " ORDER BY _v.arch_code, _v.series_code, _v.axis, _v.binning_code",
        params,
    )
    for row in rows:
        row["axis_name"] = AXIS_NAMES.get(row["axis"], row["axis"])
        for name in ("cube_core_count", "vector_core_count"):
            row[name] = int(row[name]) if row[name] is not None else None  # 核数是整数，不用浮点显示
        row["clock"] = scaled(row.pop("clock_frequency_hz"), 1e9, "GHz", 1e6, "MHz")
        row["hbm"] = scaled(row.pop("hbm_capacity_bytes"), 1 << 30, "GiB", 1 << 20, "MiB")
        row["bandwidth"] = scaled(row.pop("hbm_bandwidth_bytes_per_s"), 1e12, "TB/s", 1e9, "GB/s")
        row["l2"] = scaled(row.pop("l2_cache_bytes"), 1 << 30, "GiB", 1 << 20, "MiB")
    return rows


def cmd_binning(connection, args):
    flt = Filter()
    _, resolved = apply_arch(connection, args, flt)
    if args.product:
        # 规格分档按系列登记；按型号看时只列它适用的档位，并说明每个档位是凭什么算到这个型号头上的
        flt.add("_v.binning_code IN (SELECT binning_code FROM v_product_binning WHERE product_code = ?)", args.product)
    if args.axis:
        flt.add("_v.axis = ?", args.axis)
        resolved["axis"] = args.axis
    rows = binning_rows(connection, flt.where(), flt.params)
    extra = list(BINNING_EXTRA)
    if args.product:
        basis = dict(
            connection.execute(
                "SELECT binning_code, basis FROM v_product_binning WHERE product_code = ?", (args.product,)
            ).fetchall()
        )
        for row in rows:
            row["basis"] = {"sku": "规格型号登记的归属", "series": "按系列归属，还没有规格型号登记"}[
                basis[row["binning_code"]]
            ]
        extra.append("basis")
    columns = choose_columns(args, BINNING_COLUMNS + extra, BINNING_COLUMNS)
    data = {
        "count": len(rows),
        "truncated": False,
        "limit": limit_of(args),
        "resolved": public(resolved),
        "tables": [{"title": "规格分档（Binning）", "columns": columns, "rows": project(rows, columns)}],
    }
    if not rows:
        data["hint"] = HINT_EMPTY
    return data


# ------------------------------------------------------------------ discover / identity
def coverage_rows(connection, where, params):
    return [dict(row) for row in connection.execute("SELECT * FROM v_coverage" + where + " ORDER BY arch_code", params)]


def cmd_discover(connection, args):
    arch = resolve_arch(connection, args.arch) if args.arch else None
    code = arch["code"] if arch else None
    where, params = (" WHERE arch_code = ?", [code]) if arch else ("", [])
    own = " WHERE a.code = ?" if arch else ""
    nested = " AND _v.arch_code = ?" if arch else ""
    archs = [
        dict(row)
        for row in connection.execute(
            "SELECT arch_code, name, dav_code, enum_name, core_mode, vector_arch, series_codes, products,"
            " evidence, source_key, source_line, description FROM v_arch" + where + " ORDER BY arch_code",
            params,
        )
    ]
    add_source(archs)
    conditions = {}
    for info in connection.execute("SELECT condition_id, code, name, condition_type, description FROM condition"):
        conditions[info["condition_id"]] = {**dict(info), "archs": set(), "uses": 0}
    # 每个条件被多少条规格、通路、约束使用
    for junction, owner, key in (
        ("component_spec_condition", "component_spec", "spec_id"),
        ("product_spec_condition", "product_spec", "spec_id"),
        ("binning_spec_condition", "binning_spec", "spec_id"),
        ("sku_spec_condition", "sku_spec", "spec_id"),
        ("data_path_condition", "data_path", "data_path_id"),
        ("constraint_condition", "hardware_constraint", "constraint_id"),
    ):
        sql = (
            f"SELECT x.condition_id, a.code AS arch, COUNT(*) AS uses FROM {junction} x"
            f" JOIN {owner} o ON o.{key} = x.{key} JOIN npu_arch a ON a.npu_arch_id = o.npu_arch_id"
            " GROUP BY x.condition_id, a.code"
        )
        for row in connection.execute(sql + (" HAVING a.code = ?" if arch else ""), params):
            item = conditions[row["condition_id"]]
            item["archs"].add(row["arch"])
            item["uses"] += row["uses"]
    used = [item for item in conditions.values() if item["uses"]]
    condition_rows = []
    for item in sorted(used, key=lambda item: (item["condition_type"], item["code"])):
        item["archs"] = ",".join(sorted(item["archs"]))
        condition_rows.append(item)
    metrics = [
        dict(row)
        for row in connection.execute(
            "SELECT m.code, m.name, d.code AS dimension, m.value_type, m.runtime_query, COUNT(*) AS uses"
            " FROM metric m JOIN v_spec s ON s.metric_code = m.code"
            " LEFT JOIN unit_dimension d ON d.unit_dimension_id = m.unit_dimension_id"
            + (" WHERE s.arch_code = ?" if arch else "")
            + " GROUP BY m.metric_id ORDER BY m.code",
            params,
        )
    ]
    depth = "" if arch else " AND node_key NOT LIKE '%/%/%'"
    components = [
        dict(row)
        for row in connection.execute(
            "SELECT arch_code, node_key, name, type_code, parent_key, instance_count FROM v_component AS _v"
            " WHERE 1 = 1" + nested + depth + " ORDER BY _v.arch_code, _v.node_key",
            params,
        )
    ]
    for row in components:
        row["tree"] = "    " * row["node_key"].count("/") + row["node_key"].rsplit("/", 1)[-1]
    return {
        "resolved": {"arch": arch["code"]} if arch else {},
        "evidence_levels": EVIDENCE_LEVELS,
        "tables": [
            {
                "title": "架构",
                "columns": [
                    "arch_code",
                    "dav_code",
                    "enum_name",
                    "core_mode",
                    "vector_arch",
                    "series_codes",
                    "products",
                    "evidence",
                    "source",
                ],
                "rows": archs,
            },
            {
                "title": "各架构登记的事实数（0 表示来源没有记载）",
                "columns": [
                    "arch_code",
                    "components",
                    "arch_specs",
                    "product_specs",
                    "binning_specs",
                    "sku_count",
                    "queue_depths",
                    "throughput_rows",
                    "dtype_rows",
                    "live_paths",
                    "removed_paths",
                    "constraint_count",
                    "feature_count",
                    "incoming_changes",
                    "doc_conflicts",
                ],
                "rows": coverage_rows(connection, where, params),
            },
            {
                "title": "组件" + ("" if arch else "（前两层；加 --arch 查看完整组件树）"),
                "columns": ["arch_code", "tree", "node_key", "type_code", "instance_count"],
                "rows": components,
            },
            {
                "title": "条件编码（规格、通路、约束的 conditions 列由这些编码用 + 连接）",
                "columns": ["condition_type", "code", "name", "archs", "uses", "description"],
                "rows": condition_rows,
            },
            {
                "title": "指标编码",
                "columns": ["code", "name", "dimension", "value_type", "uses", "description"],
                "rows": metrics,
            },
            {
                "title": "查询命令",
                "columns": ["command", "usage", "purpose"],
                "rows": [
                    {"command": name, "usage": f"python3 {PROGRAM} {usage}", "purpose": purpose}
                    for name, usage, purpose in COMMANDS
                    if name not in {"check", "build"}
                ],
            },
        ],
    }


def sku_rows(connection, where, params):
    """规格型号一览（v_sku）：核数换成整数显示。"""
    rows = query(
        connection,
        "SELECT sku_code, form, product_code, arch_code, cube_core_count,"
        " vector_core_count, clock_frequency_hz, hbm_capacity_bytes, hbm_bandwidth_bytes_per_s,"
        " l2_cache_bytes, binnings, evidence, source_key, source_line, notes FROM v_sku AS _v"
        + where
        + " ORDER BY arch_code, sku_code",
        params,
    )
    for row in rows:
        for name in ("cube_core_count", "vector_core_count"):
            row[name] = int(row[name]) if row[name] is not None else None  # 核数是整数，不用浮点显示
    return rows


def code_rule_rows(connection, where, params):
    """编号规则一览：每条规则一行，位段取值与对应的规格分档汇总成一列。"""
    rules = OrderedDict()
    for row in query(
        connection,
        "SELECT * FROM v_sku_code_rule AS _v" + where + " ORDER BY _v.arch_code, _v.rule_code, _v.segment, _v.value",
        params,
    ):
        rule = rules.setdefault(
            row["rule_code"],
            {
                "rule": row["rule_code"],
                "series_code": row["series_code"],
                "arch_code": row["arch_code"],
                "pattern": row["pattern"],
                "evidence": row["rule_evidence"],
                "source": f"{row['rule_source_key']}:{row['rule_source_line']}",
                "notes": row["rule_notes"],
                "segments": [],
            },
        )
        target = row["binning_code"] or "不对应规格分档"
        rule["segments"].append(f"{row['segment']}={row['value']}→{target}")
    for rule in rules.values():
        rule["segments"] = "；".join(rule["segments"])
    return list(rules.values())


def cmd_identity(connection, args):
    flt = Filter()
    arch, resolved = apply_arch(connection, args, flt)
    where, params = flt.where(), flt.params
    tables = [
        {
            "title": "架构",
            "columns": [
                "arch_code",
                "name",
                "dav_code",
                "enum_name",
                "core_mode",
                "vector_arch",
                "evidence",
                "source",
                "description",
            ],
            "rows": query(
                connection,
                "SELECT arch_code, name, dav_code, enum_name, core_mode, vector_arch, evidence,"
                " source_key, source_line, description FROM v_arch AS _v" + where + " ORDER BY arch_code",
                params,
            ),
        },
        {
            "title": "系列与型号",
            "columns": [
                "arch_code",
                "series_code",
                "series_name",
                "soc_version",
                "doc_label",
                "workload",
                "product_code",
                "unified_call_name",
                "soc_enum_name",
                "positioning",
                "evidence",
                "source",
            ],
            "rows": query(
                connection,
                "SELECT ps.code AS series_code, ps.name AS series_name, ps.soc_version,"
                " ps.doc_label, ps.workload, p.code AS product_code, p.unified_call_name,"
                " p.enum_name AS soc_enum_name, COALESCE(p.positioning, ps.positioning) AS positioning,"
                " p.evidence, sd.source_key, p.source_line, a.code AS arch_code FROM product p"
                " JOIN product_series ps ON ps.series_id = p.series_id"
                " JOIN npu_arch a ON a.npu_arch_id = ps.npu_arch_id"
                " JOIN source_document sd ON sd.source_id = p.source_id"
                + where.replace("_v.arch_code", "a.code")
                + " ORDER BY a.code, ps.code, p.code",
                params,
            ),
        },
        {
            "title": "规格型号",
            "columns": [
                "sku_code",
                "form",
                "product_code",
                "arch_code",
                "cube_core_count",
                "vector_core_count",
                "clock_frequency_hz",
                "hbm_capacity_bytes",
                "hbm_bandwidth_bytes_per_s",
                "l2_cache_bytes",
                "binnings",
                "evidence",
                "source",
                "notes",
            ],
            "rows": sku_rows(connection, where, params),
        },
        {
            "title": "规格分档",
            "columns": BINNING_COLUMNS + BINNING_EXTRA,
            "rows": binning_rows(connection, where, params),
        },
        {
            "title": "编号规则",
            "columns": ["rule", "series_code", "arch_code", "pattern", "segments", "evidence", "source", "notes"],
            "rows": code_rule_rows(connection, where, params),
        },
    ]
    if args.tree:
        rows = query(
            connection,
            "SELECT arch_code, node_key, name, type_code, instance_count, is_logical,"
            " evidence, source_key, source_line FROM v_component AS _v" + where + " ORDER BY _v.arch_code, _v.node_key",
            params,
        )
        for row in rows:
            row["tree"] = "    " * row["node_key"].count("/") + row["node_key"].rsplit("/", 1)[-1]
        tables.append(
            {
                "title": "组件树",
                "columns": [
                    "arch_code",
                    "tree",
                    "node_key",
                    "type_code",
                    "instance_count",
                    "is_logical",
                    "evidence",
                    "source",
                ],
                "rows": rows,
            }
        )
    return {"resolved": public(resolved), "tables": tables}


def query(connection, sql, params=()):
    rows = [dict(row) for row in connection.execute(sql, params)]
    add_source(rows)
    return rows


# ------------------------------------------------------------------ compare
def resolve_subject(connection, token):
    for kind, resolver in (("product", resolve_product), ("sku", resolve_sku), ("arch", resolve_arch)):
        try:
            subject = resolver(connection, token)
        except QueryError:
            continue
        code = subject.get("sku_code") or subject.get("product_code") or subject.get("code")
        return {"kind": kind, "code": code, "sku_code": subject.get("sku_code")}
    raise QueryError(
        "not_found", f"没有与 {token!r} 对应的架构、型号或规格型号", details={"available": arch_choices(connection)}
    )


def relation(left, right):
    """两侧取值的比较结果。取值来自规格分档时不能归结为一个数，记为 tiered。"""
    if left is None or right is None:
        return "only_a" if right is None else "only_b"
    if left["tiers"] or right["tiers"]:
        return "tiered"
    a, b = left["own"]["value_numeric"], right["own"]["value_numeric"]
    if a is not None and b is not None:
        return "same" if math.isclose(a, b, rel_tol=1e-9, abs_tol=0.0) else "different"
    return "same" if left["own"]["display"] == right["own"]["display"] else "different"


def compare_cell(entry, tiered):
    """一侧的取值写成一格：型号自身的取值（标“型号级”）在前，各规格分档的取值在后并注明档位。"""
    if entry is None:
        return None
    parts = []
    if entry["own"] is not None:
        parts.append(entry["own"]["display"] + ("（型号级）" if tiered else ""))
    parts += [
        f"{row['display']}（{row['binning_code']}）"
        for row in sorted(entry["tiers"], key=lambda row: row["binning_code"])
    ]
    return "；".join(parts)


def compare_origin(entry, column):
    """一侧用到的采信程度或出处，去重后按取值顺序列出。"""
    if entry is None:
        return None
    rows = ([entry["own"]] if entry["own"] is not None else []) + sorted(
        entry["tiers"], key=lambda row: row["binning_code"]
    )
    if column == "source":
        values = [f"{row['source_key']}:{row['source_line']}" for row in rows]
    else:
        values = [row[column] for row in rows]
    return "、".join(dict.fromkeys(value for value in values if value is not None)) or None


def cmd_compare(connection, args):
    first, second = resolve_subject(connection, args.a), resolve_subject(connection, args.b)
    if first["kind"] != second["kind"]:
        raise QueryError("invalid_argument", "比较双方必须是同一类对象：都是型号、都是规格型号或都是架构")
    metrics = None
    if args.metrics:
        metrics = resolve_codes(connection, "metric", "code", args.metrics, "这样的指标")

    def fetch_subject(subject):
        """{（组件, 指标, 条件）: {"own": 这一层登记的取值, "tiers": 规格分档上的取值}}。

        比较型号时 own 是型号自身的取值，tiers 是适用于这个型号的各规格分档的取值；比较架构、规格型号时只用到 own。
        """
        kind, code = subject["kind"], subject["code"]
        if kind == "arch":
            scopes = [("own", "subject_kind = 'component' AND _v.arch_code = ?", [code])]
        elif kind == "product":
            scopes = [
                ("own", "subject_kind = 'product' AND _v.subject = ?", [code]),
                (
                    "tiers",
                    "subject_kind = 'binning' AND _v.binning_code IN ("
                    "SELECT binning_code FROM v_product_binning WHERE product_code = ?)",
                    [code],
                ),
            ]
        else:
            scopes = [("own",) + sku_scope(connection, resolve_sku(connection, code))]
        found = {}
        for tier, clause, params in scopes:
            sql = (
                "SELECT _v.subject, _v.subject_kind, _v.binning_code, _v.metric_code, _v.metric_name, _v.conditions,"
                " COALESCE(_v.display, _v.value_text) AS display, _v.value_numeric, _v.evidence, _v.source_key,"
                " _v.source_line FROM v_spec AS _v WHERE " + clause
            )
            if metrics:
                sql += f" AND _v.metric_code IN ({placeholders(len(metrics))})"
                params = params + metrics
            for row in connection.execute(sql, params):
                component = row["subject_kind"] in ("component", "sku_component")
                key = (row["subject"] if component else "", row["metric_code"], row["conditions"] or "")
                found.setdefault(key, {"own": None, "tiers": []})
                if tier == "own":
                    found[key]["own"] = row
                elif all(item["binning_code"] != row["binning_code"] for item in found[key]["tiers"]):
                    found[key]["tiers"].append(row)
        return found

    left, right = fetch_subject(first), fetch_subject(second)
    rows = []
    for key in sorted(set(left) | set(right)):
        a, b = left.get(key), right.get(key)
        state = relation(a, b)
        if args.diff_only and state == "same":
            continue
        tiered = state == "tiered"
        rows.append(
            {
                "subject": key[0],
                "metric_code": key[1],
                "metric_name": ((a or b)["own"] or (a or b)["tiers"][0])["metric_name"],
                "conditions": key[2] or None,
                first["code"]: compare_cell(a, tiered),
                second["code"]: compare_cell(b, tiered),
                "relation": state,
                "a_evidence": compare_origin(a, "evidence"),
                "b_evidence": compare_origin(b, "evidence"),
                "a_source": compare_origin(a, "source"),
                "b_source": compare_origin(b, "source"),
            }
        )
    labels = {
        "same": "相同",
        "different": "不同",
        "only_a": f"仅 {first['code']}",
        "only_b": f"仅 {second['code']}",
        "tiered": "随规格分档变化",
    }
    for row in rows:
        row["relation_label"] = labels[row["relation"]]
    data = {
        "count": len(rows),
        "resolved": {"a": first, "b": second},
        "relation_labels": labels,
        "summary": {name: sum(1 for row in rows if row["relation"] == name) for name in labels},
        "tables": [
            {
                "title": f"{first['code']} 与 {second['code']} 的规格对比",
                "columns": [
                    "subject",
                    "metric_code",
                    "conditions",
                    first["code"],
                    second["code"],
                    "relation_label",
                    "a_evidence",
                    "b_evidence",
                    "a_source",
                    "b_source",
                ],
                "rows": rows,
            }
        ],
    }
    if first["kind"] == "product":
        for side, code in (("a", first["code"]), ("b", second["code"])):
            data["resolved"][side]["binnings"] = [
                row[0]
                for row in connection.execute(
                    "SELECT binning_code FROM v_product_binning WHERE product_code = ? ORDER BY axis, binning_code",
                    (code,),
                )
            ]
        data["hint"] = (
            "括号里是取值所在的规格分档，标“型号级”的取值对整个型号成立。标“随规格分档变化”的指标在不同规格分档上"
            "取值不同，不能归结为一个数；要看某个规格型号采用哪个值，用 specs --sku。"
        )
    return data


# ------------------------------------------------------------------ search
RESULT_COLUMNS = ("kind", "key", "arch", "title", "detail", "extra", "evidence", "source_key", "source_line")


def cmd_search(connection, args):
    words = args.text
    if not words:
        raise QueryError("invalid_argument", "检索词不能为空")
    kinds = args.kind.split(",") if args.kind else list(SEARCHES)
    unknown = [kind for kind in kinds if kind not in SEARCHES]
    if unknown:
        raise QueryError(
            "invalid_argument", f"没有 {', '.join(unknown)} 这些领域", details={"available": list(SEARCHES)}
        )
    arch = resolve_arch(connection, args.arch) if args.arch else None
    limit = limit_of(args)
    results = []
    for kind in kinds:
        sql, columns, arch_column = SEARCHES[kind]
        clauses = []
        params = []
        for word in words:
            alts = [part.strip() for part in word.split("|") if part.strip()] or [word]
            sub_clauses = []
            for alt in alts:
                pattern = f"%{escape_like(alt)}%"
                sub_clauses.append(" OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in columns))
                params.extend([pattern] * len(columns))
            clauses.append(" OR ".join(sub_clauses))
        if arch and arch_column:
            clauses.append(f"{arch_column} = ?")
            params.append(arch["code"])
        rows = [
            dict(zip(RESULT_COLUMNS, row))
            for row in connection.execute(
                sql.format(where=" AND ".join(f"({clause})" for clause in clauses), limit=limit), params
            )
        ]
        results.append(rows)
    merged, index = [], 0
    while len(merged) < limit:
        added = False
        for rows in results:
            if index < len(rows):
                merged.append(rows[index])
                added = True
                if len(merged) >= limit:
                    break
        if not added:
            break
        index += 1
    add_source(merged)
    return {
        "count": len(merged),
        "limit": limit,
        "resolved": {"arch": arch["code"]} if arch else {},
        "tables": [
            {
                "title": f"检索：{' '.join(args.text)}",
                "columns": ["kind", "key", "arch", "title", "detail", "extra", "evidence", "source"],
                "rows": merged,
            }
        ],
    }


# ------------------------------------------------------------------ evidence
PROVENANCE = {
    "source_key",
    "source_line",
    "source_quote",
    "source_table",
    "source",
    "source_a",
    "line_a",
    "source_b",
    "line_b",
}


LOOKUPS = {
    "spec": "SELECT * FROM v_spec WHERE spec_key = ?",
    "constraint": "SELECT * FROM v_constraint WHERE code = ?",
    "path": "SELECT * FROM v_data_path WHERE path_key = ?",
    "conflict": "SELECT * FROM v_conflict WHERE code = ?",
    "binning": "SELECT * FROM v_binning WHERE binning_code = ?",
    "throughput": "SELECT * FROM v_instruction_throughput WHERE throughput_key = ?",
}
SOURCE_FIELDS = ("title", "publisher", "tier", "doc_kind", "repo", "path", "url", "commit_hash", "sha256")


def cmd_evidence(connection, args):
    """标识前可以写领域前缀消歧：constraint:3510-transpose-l1-to-l0a 与 conflict:… 是两条不同的记录。"""
    key, kind = args.key, None
    for prefix in ("spec", "constraint", "path", "conflict", "dtype", "binning", "throughput"):
        if key.startswith(prefix + ":"):
            key_start = len(prefix) + 1
            kind, key = prefix, key[key_start:]
    fact = None
    candidates = list(LOOKUPS) if kind is None else ([kind] if kind in LOOKUPS else [])
    for name in candidates:
        row = connection.execute(LOOKUPS[name], (key,)).fetchone()
        if row is not None:
            fact, kind = dict(row), name
            break
    if fact is None and kind in (None, "dtype") and "@" in key:
        name, _, rest = key.partition("@")
        unit, _, role = rest.rpartition(":")
        rows = connection.execute(
            "SELECT * FROM v_dtype_support WHERE data_type = ? AND COALESCE(unit_key, 'arch') = ? AND role = ?"
            + (" AND arch_code = ?" if args.arch else ""),
            (name, unit, role, *([args.arch] if args.arch else [])),
        ).fetchall()
        if len(rows) > 1:
            raise QueryError(
                "invalid_argument",
                f"{key!r} 在多个架构下都有，请加 --arch",
                details={"candidates": sorted({row["arch_code"] for row in rows})},
            )
        if rows:
            fact, kind = dict(rows[0]), "dtype"
    if fact is None:
        raise QueryError(
            "not_found",
            f"没有标识为 {key!r} 的规格、约束、通路、数据类型支持或文档分歧",
            actions=[f"用 python3 {PROGRAM} search 按关键词检索"],
        )
    fields = [
        {"field": name, "value": value}
        for name, value in fact.items()
        if name == "arch_code" or (not name.endswith("_id") and name not in PROVENANCE and value not in (None, ""))
    ]
    pairs = [("source_a", "line_a"), ("source_b", "line_b")] if kind == "conflict" else [("source_key", "source_line")]
    source_fields = []
    for index, (source_column, line_column) in enumerate(pairs):
        if not fact.get(source_column):
            continue
        document = connection.execute(
            "SELECT * FROM source_document WHERE source_key = ?", (fact[source_column],)
        ).fetchone()
        entry = dict(document) if document else {"source_key": fact[source_column]}
        # 文档分歧登记了两种说法，字段名后面注明是哪一种
        suffix = f"（说法 {'AB'[index]}）" if kind == "conflict" and len(pairs) > 1 else ""
        source_fields.append(
            {"document": entry["source_key"], "field": "行号（PDF 为页码）" + suffix, "value": fact[line_column]}
        )
        for name in SOURCE_FIELDS:
            if entry.get(name):
                source_fields.append({"document": entry["source_key"], "field": name + suffix, "value": entry[name]})
        source_fields.append(
            {
                "document": entry["source_key"],
                "field": "原文摘录" + suffix,
                "value": entry.get("source_quote")
                or fact.get("source_quote")
                or "（这条记录没有登记摘录，按行号核对）",
            }
        )
    related = []
    if kind == "spec":
        related += [
            ("约束", row["code"], row["title"])
            for row in connection.execute(
                "SELECT code, title FROM v_constraint WHERE related_spec_key = ?", (fact["spec_key"],)
            )
        ]
        related += [
            ("文档分歧", row["code"], row["topic"])
            for row in connection.execute(
                "SELECT code, topic FROM v_conflict WHERE related_spec_key = ?", (fact["spec_key"],)
            )
        ]
    if kind in ("constraint", "path"):
        column = "related_constraint_code" if kind == "constraint" else "related_path_key"
        related += [
            ("架构变更", row["change_key"], row["change"])
            for row in connection.execute(
                f"SELECT change_key, change FROM v_change WHERE {column} = ?",
                (fact["code"] if kind == "constraint" else fact["path_key"],),
            )
        ]
    if kind == "path":
        related += [
            ("约束", row["code"], row["title"])
            for row in connection.execute(
                "SELECT code, title FROM v_constraint WHERE data_path_id = ?", (fact["data_path_id"],)
            )
        ]
    if kind in ("conflict", "constraint") and fact.get("related_spec_key"):
        related.append(("规格", fact["related_spec_key"], ""))
    return {
        "kind": kind,
        "key": key,
        "tables": [
            {"title": "事实", "columns": ["field", "value"], "rows": fields},
            {"title": "来源", "columns": ["document", "field", "value"], "rows": source_fields},
            {
                "title": "关联记录",
                "columns": ["relation", "key", "summary"],
                "rows": [{"relation": a, "key": b, "summary": c} for a, b, c in related],
            },
        ],
    }


# ------------------------------------------------------------------ sources
_TAG = re.compile(r"<[^>]+>")
_ESCAPE = re.compile(r"\\([_>()*\[\]\\~`|])")


def plain(text):
    """与建库时相同的规范化：去掉 Markdown 与 HTML 标记，折叠空白。"""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("&lt;", "\x01").replace("&gt;", "\x02").replace("&amp;", "&").replace("&nbsp;", " ")
    text = _ESCAPE.sub(lambda match: {"<": "\x01", ">": "\x02"}.get(match.group(1), match.group(1)), text)
    text = re.sub(r"<br\s*/?>", " ", text)
    text = _TAG.sub("", text)
    text = text.replace("**", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip().replace("\x01", "<").replace("\x02", ">")


def squash(text):
    """去掉全部空白与加粗、代码标记，排版差异不影响比较。"""
    return re.sub(r"\s+", "", str(text).replace("**", "").replace("`", ""))


def pdftotext_path():
    return os.environ.get("ASC_PDFTOTEXT") or os.environ.get("ASC_HARNESS_PDFTOTEXT") or shutil.which("pdftotext")


class SourceText:
    """按行号取来源原文：Markdown、JSON 按行，PDF 按页。"""

    def __init__(self, path, kind):
        # source_document.doc_kind 里，白皮书记为 whitepaper，行号一栏是 PDF 页码
        self.path, self.pages = Path(path), {}
        self.pdf = kind in ("whitepaper", "pdf") or self.path.suffix.lower() == ".pdf"
        self.tool = pdftotext_path() if self.pdf else None
        self.lines = None if self.pdf else self.path.read_text(encoding="utf-8", errors="replace").split("\n")

    def unit(self, number):
        """第 number 行（PDF 为第 number 页）的纯文本，已去掉全部空白；不存在时返回 None。"""
        number = int(number)
        if self.pdf:
            if self.tool is None:
                raise TextUnavailable("没有找到 pdftotext，无法按页核对 PDF 原文")
            if number not in self.pages:
                result = subprocess.run(
                    [self.tool, "-layout", "-f", str(number), "-l", str(number), str(self.path), "-"],
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                self.pages[number] = squash(plain(result.stdout.decode("utf-8", errors="replace")))
            return self.pages[number] or None
        if not 1 <= number <= len(self.lines):
            return None
        return squash(plain(self.lines[number - 1])) or None


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_roots(connection, values):
    keys = {row[0] for row in connection.execute("SELECT source_key FROM source_document")}
    repos = {row[0] for row in connection.execute("SELECT DISTINCT repo FROM source_document WHERE repo <> ''")}
    explicit, roots = {}, {}
    for item in values:
        name, separator, path = item.partition("=")
        if not separator or not name or not path:
            raise QueryError("invalid_argument", f"--verify-root 应写成 NAME=PATH，收到 {item!r}")
        if name in keys:
            explicit[name] = Path(path).expanduser()
        elif name in repos or name == "whitepaper":
            roots[name] = Path(path).expanduser()
        else:
            raise QueryError(
                "not_found",
                f"没有名为 {name!r} 的来源或仓库",
                details={"sources": sorted(keys), "repositories": sorted(repos) + ["whitepaper"]},
            )
    return explicit, roots


def verify_source(connection, row, explicit, roots):
    """对照本地文件核对一份来源：文件哈希，以及它支撑的每条事实的行号与原文摘录。"""
    path = explicit.get(row["source_key"])
    if path is None and (
        row["repo"] in roots or (not row["repo"] and row["doc_kind"] == "whitepaper" and "whitepaper" in roots)
    ):
        path = roots[row["repo"] or "whitepaper"] / row["path"]
    if path is None:
        return {
            "local_path": None,
            "status": "not_provided",
            "hash_ok": None,
            "facts_checked": 0,
            "facts_ok": 0,
            "problems": [],
        }
    result = {"local_path": str(path), "hash_ok": None, "facts_checked": 0, "facts_ok": 0, "problems": []}
    if not path.is_file():
        return {**result, "status": "not_found"}
    result["hash_ok"] = sha256_of(path) == row["sha256"]
    text = SourceText(path, row["doc_kind"])
    for table, sql, count in FACT_SELECTS:
        for key, line, quote in connection.execute(sql, (row["source_id"],) * count):
            result["facts_checked"] += 1
            try:
                unit = None if line is None else text.unit(line)
            except (TextUnavailable, OSError, subprocess.SubprocessError) as error:
                return {
                    **result,
                    "status": "verified" if result["hash_ok"] else "hash_mismatch",
                    "note": f"原文未逐条核对：{error}",
                }
            problem = None
            if unit is None:
                problem = "行号超出范围或该行没有内容"
            elif quote and squash(quote) not in unit:
                problem = "该行找不到登记的原文摘录"
            if problem:
                result["problems"].append(
                    {"table": table, "key": key, "line": line, "reason": problem, "quote": (quote or "")[:160]}
                )
            else:
                result["facts_ok"] += 1
    if not result["hash_ok"]:
        status = "hash_mismatch"
    elif result["problems"]:
        status = "quote_mismatch"
    else:
        status = "verified"
    return {**result, "status": status}


def cmd_sources(connection, args):
    flt = Filter()
    _, resolved = apply_arch(connection, args, flt)
    rows = query(
        connection,
        "SELECT source_id, source_key, title, publisher, tier, doc_kind, repo, path, url,"
        " commit_hash, sha256, arch_code, product_scope, retrieved_at, fact_count"
        " FROM v_source AS _v" + flt.where() + " ORDER BY _v.tier, _v.source_key",
        flt.params,
    )
    data = {
        "count": len(rows),
        "resolved": public(resolved),
        "verify": bool(args.verify_root),
        "tables": [
            {
                "title": "来源",
                "columns": [
                    "source_key",
                    "tier",
                    "doc_kind",
                    "repo",
                    "arch_code",
                    "fact_count",
                    "product_scope",
                    "status",
                    "hash_ok",
                    "facts_ok",
                    "facts_checked",
                    "local_path",
                ],
                "rows": rows,
            }
        ],
    }
    if not args.verify_root:
        for row in rows:
            row.update(status="unchecked", local_path=None)
        data["hint"] = "status 为 unchecked 表示只列出清单、没有对照原文。加 --verify-root NAME=PATH 逐份复核。"
        return data
    explicit, roots = parse_roots(connection, args.verify_root)
    summary = {"verified": 0, "hash_mismatch": 0, "quote_mismatch": 0, "not_found": 0, "not_provided": 0}
    for row in rows:
        row.update(verify_source(connection, row, explicit, roots))
        if row["status"] == "verified" and row["facts_checked"] == 0:
            row["note"] = "只核对了文件哈希，原文没有逐条核对"
        summary[row["status"]] = summary.get(row["status"], 0) + 1
    data["summary"] = summary
    failed = summary["hash_mismatch"] + summary["quote_mismatch"] + summary["not_found"]
    if failed:
        raise QueryError(
            "state_invalid",
            f"有 {failed} 份来源与登记的原文不一致",
            cause="以来源清单登记的版本为准；本地文件可能是别的版本，或数据里的行号、摘录需要更新。",
            details={"summary": summary},
            data=data,
        )
    return data


# ------------------------------------------------------------------ sql
FORBIDDEN_TOP_LEVEL = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "REPLACE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "CREATE",
    "DROP",
    "ALTER",
    "VACUUM",
    "REINDEX",
    "ANALYZE",
    "BEGIN",
    "COMMIT",
    "END",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
}
READ_ONLY_ACTIONS = {"SQLITE_SELECT", "SQLITE_READ", "SQLITE_FUNCTION", "SQLITE_RECURSIVE"}


def check_single_statement(sql):
    """去掉注释、字符串与引号标识符后校验只读单条查询语句。

    只能有一条查询，且以 SELECT、WITH 或 VALUES 开头，括号外不能出现写操作或 ATTACH、PRAGMA，
    也不能调用 pragma_xxx() 表值函数。

    pragma_xxx() 表值函数本身是只读的，但不同版本的 SQLite 对它的授权检查不一样，旧版本会多出
    一条针对 sqlite_master 的 UPDATE 检查。为了保证同一句话在所有环境下结果一致，这里一律拒绝；
    表与字段的信息用 dictionary 命令查。
    """
    kept, index, length = [], 0, len(sql)
    while index < length:
        char = sql[index]
        if sql.startswith("--", index):
            end = sql.find("\n", index)
            index = length if end < 0 else end
        elif sql.startswith("/*", index):
            end = sql.find("*/", index + 2)
            if end < 0:
                raise QueryError("invalid_argument", "SQL 里的块注释没有结束")
            index = end + 2
        elif char in "'\"`[":
            close = "]" if char == "[" else char
            end = index + 1
            while True:
                end = sql.find(close, end)
                if end < 0:
                    raise QueryError("invalid_argument", f"SQL 里的 {char} 没有成对")
                if close == "'" and end + 1 < len(sql) and sql[end + 1] == "'":
                    end += 2
                    continue
                break
            kept.append("''")
            index = end + 1
        else:
            kept.append(char)
            index += 1
    code = "".join(kept).strip()
    if code.endswith(";"):
        code = code[:-1].rstrip()
    if ";" in code:
        raise QueryError("invalid_argument", "一次只能执行一条查询语句", cause="分号只能出现在末尾。")
    if not re.match(r"\s*(SELECT|WITH|VALUES)\b", code, re.IGNORECASE):
        raise QueryError(
            "invalid_argument",
            "只允许 SELECT、WITH 或 VALUES 查询",
            cause="这个入口只读：不能修改数据，也不能执行 ATTACH、PRAGMA 等语句。",
        )
    if re.search(r"\bpragma_\w+\s*\(", code, re.IGNORECASE):
        raise QueryError(
            "invalid_argument",
            "查询里不能使用 pragma_xxx() 表值函数",
            cause="不同版本的 SQLite 对它的授权检查不一致。",
            actions=[f"查表与字段：python3 {PROGRAM} dictionary --table <表名>"],
        )
    depth, word = 0, []

    def flush(next_char):
        """检查括号外的一个词。紧跟左括号的是函数名（如 replace(...)），不算语句关键字。"""
        text = "".join(word).upper()
        del word[:]
        return text in FORBIDDEN_TOP_LEVEL and next_char != "("

    for char in code:
        if char.isalnum() or char == "_":
            word.append(char)
            continue
        if word and depth == 0 and flush(char):
            raise QueryError("invalid_argument", "查询里不能带有写操作或 ATTACH、PRAGMA", cause="这个入口只读。")
        depth = depth + 1 if char == "(" else max(0, depth - 1) if char == ")" else depth
    if word and depth == 0 and flush(None):
        raise QueryError("invalid_argument", "查询里不能带有写操作或 ATTACH、PRAGMA", cause="这个入口只读。")
    return sql


def authorizer(action, arg1, arg2, database, trigger):
    """Python 3.11 及以上可用的额外防线：只放行读取类动作。"""
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension":
        return sqlite3.SQLITE_DENY
    names = {getattr(sqlite3, name) for name in READ_ONLY_ACTIONS if hasattr(sqlite3, name)}
    return sqlite3.SQLITE_OK if action in names else sqlite3.SQLITE_DENY


def cmd_sql(connection, args):
    sql = Path(args.file).read_text(encoding="utf-8") if args.file else args.query
    if not sql or not sql.strip():
        raise QueryError("invalid_argument", "SQL 不能为空", actions=["直接写一条 SELECT，或用 --file 指向 .sql 文件"])
    statement = check_single_statement(sql)
    if args.timeout <= 0:
        raise QueryError("invalid_argument", "--timeout 必须是正数")
    connection.execute("PRAGMA query_only = ON")
    guarded = hasattr(connection, "set_authorizer")
    if guarded:
        connection.set_authorizer(authorizer)
    timer = threading.Timer(args.timeout, connection.interrupt)
    timer.start()
    try:
        rows, truncated, columns = fetch(connection, statement, (), limit_of(args))
    except sqlite3.Error as error:
        if "interrupted" in str(error).lower():
            raise QueryError(
                "timeout", f"查询超过 {args.timeout} 秒，已中止", actions=["加过滤条件或索引提示，或调大 --timeout"]
            ) from None
        raise QueryError(
            "invalid_argument",
            "SQL 执行失败",
            cause=str(error),
            actions=[f"用 python3 {PROGRAM} dictionary 查看表与字段"],
        ) from None
    finally:
        timer.cancel()
        if guarded:
            connection.set_authorizer(None)
    return {
        "sql": statement,
        "count": len(rows),
        "truncated": truncated,
        "limit": limit_of(args),
        "tables": [{"title": None, "columns": columns, "rows": rows}],
    }


# ------------------------------------------------------------------ dictionary / check / build
def quote_name(name):
    return "'" + str(name).replace("'", "''") + "'"


def table_detail(connection, name):
    row = connection.execute("SELECT type, sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise QueryError(
            "not_found",
            f"没有表或视图 {name!r}",
            details={
                "available": [
                    item[0]
                    for item in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                        " AND name NOT LIKE 'sqlite_%' ORDER BY name"
                    )
                ]
            },
        )
    info = connection.execute(
        "SELECT domain, comment FROM data_dictionary WHERE table_name = ? AND column_name = ''", (name,)
    ).fetchone()
    comments = {
        column: comment
        for column, comment in connection.execute(
            "SELECT column_name, comment FROM data_dictionary WHERE table_name = ? AND column_name <> ''", (name,)
        )
    }
    foreign = {}
    for item in connection.execute(f"PRAGMA foreign_key_list({quote_name(name)})"):
        foreign.setdefault(item["from"], []).append(f"{item['table']}({item['to']})")
    columns = []
    for item in connection.execute(f"PRAGMA table_info({quote_name(name)})"):
        flags = []
        if item["pk"]:
            flags.append("主键")
        if item["notnull"]:
            flags.append("非空")
        if foreign.get(item["name"]):
            flags.append("外键 " + "; ".join(foreign[item["name"]]))
        columns.append(
            {
                "name": item["name"],
                "type": item["type"],
                "flags": "；".join(flags),
                "default": item["dflt_value"],
                "comment": comments.get(item["name"], ""),
            }
        )
    indexes = []
    for item in connection.execute(f"PRAGMA index_list({quote_name(name)})"):
        indexes.append(
            {
                "name": item["name"],
                "unique": bool(item["unique"]),
                "columns": [
                    part["name"] for part in connection.execute(f"PRAGMA index_info({quote_name(item['name'])})")
                ],
            }
        )
    return {
        "name": name,
        "kind": row["type"],
        "domain": info["domain"] if info else "",
        "comment": info["comment"] if info else "",
        "columns": columns,
        "indexes": indexes,
        "sql": row["sql"] if row["type"] == "view" else None,
    }


def cmd_dictionary(connection, args):
    if args.table:
        names = [args.table]
    else:
        names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                " AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        if args.search:
            pattern = f"%{escape_like(args.search)}%"
            hits = {
                row[0]
                for row in connection.execute(
                    "SELECT DISTINCT table_name FROM data_dictionary WHERE table_name LIKE ? ESCAPE '\\'"
                    " OR comment LIKE ? ESCAPE '\\'",
                    (pattern, pattern),
                )
            }
            names = [name for name in names if name in hits]
            if not names:
                raise QueryError("not_found", f"数据字典里没有与 {args.search!r} 相关的表或字段")
    details = [table_detail(connection, name) for name in names]
    if args.table or args.search or getattr(args, "full", False):
        index_rows = []
        for detail in details:
            for index in detail["indexes"]:
                index_rows.append({"table": detail["name"], **index})
        return {
            "count": len(details),
            "entries": details,
            "tables": [
                {
                    "title": f"{detail['name']}（{detail['domain']} 域）· {detail['kind']}· {one_line(detail['comment'])}",
                    "columns": ["name", "type", "flags", "comment"],
                    "rows": detail["columns"],
                }
                for detail in details
            ]
            + [{"title": "索引", "columns": ["table", "name", "unique", "columns"], "rows": index_rows}],
        }
    rows = [
        {
            "name": detail["name"],
            "kind": detail["kind"],
            "domain": detail["domain"],
            "columns": len(detail["columns"]),
            "summary": one_line(detail["comment"]),
        }
        for detail in details
    ]
    return {
        "count": len(rows),
        "tables": [
            {
                "title": "数据字典（加 --table 查看字段）",
                "columns": ["name", "kind", "domain", "columns", "summary"],
                "rows": rows,
            }
        ],
    }


def one_line(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().split(" 列：")[0]


def cmd_check(connection, args):
    path = module_root(args) / "checks.sql"
    try:
        names = [name for name, _ in loader.parse_checks(path.read_text(encoding="utf-8"))]
        failures = dict(loader.run_checks(connection, path))
    except (loader.LoadError, OSError) as error:
        raise QueryError("internal_error", "校验没有运行完成", cause=str(error)) from None
    rows = [
        {
            "check_name": name,
            "status": "未通过" if name in failures else "通过",
            "detail": "；".join(str(value) for value in failures[name][0]) if name in failures else None,
        }
        for name in names
    ]
    data = {
        "count": len(rows),
        "passed": len(rows) - len(failures),
        "failed": len(failures),
        "tables": [{"title": None, "columns": ["check_name", "status", "detail"], "rows": rows}],
    }
    if failures:
        raise QueryError(
            "state_invalid",
            f"{len(failures)} 项数据校验未通过",
            cause="数据库与 data/ 下的数据不一致，或数据本身有问题。",
            actions=[f"重新构建：python3 {PROGRAM} build --force"],
            data=data,
        )
    return data


def cmd_build(args):
    root = module_root(args)
    explicit = args.output or args.db
    if explicit:
        output = Path(explicit).expanduser()
    else:
        try:
            output, _ = loader.default_output(root)
        except (loader.LoadError, OSError) as error:
            raise QueryError("state_invalid", "无法确定数据库位置", cause=str(error)) from None
    try:
        summary = loader.build(root / "schema.sql", root / "data", output, root / "checks.sql", force=args.force)
    except loader.LoadError as error:
        raise QueryError("state_invalid", "数据没有通过校验，数据库没有更新", cause=str(error)) from None
    except (OSError, sqlite3.Error) as error:
        raise QueryError("io_error", "构建数据库失败", cause=str(error)) from None
    counts = summary["row_counts"]
    return {
        "count": 1,
        "tables": [
            {
                "title": None,
                "columns": ["output", "data_version", "state", "rows", "tables"],
                "rows": [
                    {
                        "output": summary["output"],
                        "data_version": summary["data_version"],
                        "state": "数据未变，沿用已有数据库" if summary["reused"] else "构建完成",
                        "rows": sum(counts.values()),
                        "tables": len(counts),
                    }
                ],
            }
        ],
    }


# ------------------------------------------------------------------ 输出
def char_width(char):
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def display_width(text):
    return sum(char_width(char) for char in text)


def format_value(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else format(value, ".10g")
    if isinstance(value, (dict, list, set)):
        return json.dumps(jsonable(value), ensure_ascii=False)
    return str(value)


def wrap_display(text, width):
    """按显示宽度折行，中文占两列；英文单词尽量不在中间断开。"""
    width = max(4, width)
    lines = []
    for paragraph in str(text).split("\n"):
        line, used = "", 0
        for char in paragraph:
            size = char_width(char)
            if line and used + size > width:
                cut = len(line)
                if char.isascii() and char.isalnum():
                    index = max(
                        (i for i, item in enumerate(line) if not (item.isascii() and item.isalnum())), default=-1
                    )
                    if index >= len(line) // 2:
                        cut = index + 1
                lines.append(line[:cut])
                line = line[cut:]
                used = display_width(line)
            line += char
            used += size
        lines.append(line)
    return lines


def column_widths(columns, rows, width):
    natural = {}
    for column in columns:
        longest = display_width(column)
        for row in rows[:300]:
            first = next(iter(format_value(row.get(column)).split("\n")), "")
            longest = max(longest, min(display_width(first), width))
        natural[column] = longest
    short = [column for column in columns if natural[column] <= 30]
    flex = [column for column in columns if column not in short]
    gap = 3 * (len(columns) - 1)

    def fixed():
        return sum(natural[column] for column in short)

    while short and fixed() + gap + 18 * max(len(flex), 1) > width:
        widest = max(short, key=lambda column: natural[column])
        if natural[widest] <= 10:
            break
        short.remove(widest)
        flex.append(widest)
    widths = {column: natural[column] for column in short}
    if flex:
        share = max(12, (width - gap - fixed()) // len(flex))
        widths.update({column: share for column in flex})
    return widths


def render_human_table(columns, rows, width):
    widths = column_widths(columns, rows, width)
    gap = " | "

    def block(cells):
        height = max(len(cell) for cell in cells)
        for index in range(height):
            print(
                gap.join(
                    cell[index] + " " * max(0, widths[column] - display_width(cell[index]))
                    if index < len(cell)
                    else " " * widths[column]
                    for column, cell in zip(columns, cells)
                ).rstrip()
            )

    block([wrap_display(column, widths[column]) for column in columns])
    print("+".join("-" * widths[column] for column in columns))
    for row in rows:
        block([wrap_display(format_value(row.get(column)), widths[column]) for column in columns])


def markdown_cell(value):
    return format_value(value).replace("|", "\\|").replace("\n", "<br>")


def render_human_cards(columns, rows, width):
    """列太多、排成表格会挤成一团时改用卡片：每条记录一小块，开头三列放在首行。"""
    label = max(display_width(column) for column in columns)
    for index, row in enumerate(rows):
        if index:
            print()
        rest, head = list(columns), []
        while rest and len(head) < 3:
            value = format_value(row.get(rest[0]))
            if value and display_width(value) > 40:
                break
            rest.pop(0)
            if not value:  # 空列（如整芯片指标没有组件）不占首行
                continue
            if value not in head:  # 规格型号的规格里 subject 与 sku_code 相同，首行不重复
                head.append(value)
        print("■ " + " · ".join(head))
        for column in rest:
            value = format_value(row.get(column))
            if not value:
                continue
            for number, line in enumerate(wrap_display(value, width - label - 4)):
                print(f"  {column}  {line}" if number == 0 else " " * (label + 4) + line)


def effective_max_chars(args, output_format=None):
    """计算本次查询的输出字符上限；0 表示不限制。"""
    fmt = output_format or (getattr(args, "format", None) if args is not None else None) or "human"
    explicit = getattr(args, "max_chars", None) if args is not None else None
    if explicit is not None:
        if explicit < 0:
            raise QueryError(
                "invalid_argument",
                f"--max-chars 不能为负数：{explicit}",
                actions=["传入正整数限制输出字符数，或传入 0 表示不限制"],
            )
        if fmt == "json" and 0 < explicit < MIN_JSON_MAX_CHARS:
            raise QueryError(
                "invalid_argument",
                f"--max-chars 在 json 模式下必须为 0（不限）或 >= {MIN_JSON_MAX_CHARS}，收到：{explicit}",
                actions=[f"传入 --max-chars 0 表示不限，或传入 >= {MIN_JSON_MAX_CHARS} 的正整数"],
            )
        return explicit
    if args is None:
        return 0
    cmd = getattr(args, "command", None)
    if cmd in ("check", "build", "evidence"):
        return 0
    if fmt == "json" and cmd in ("discover", "identity", "dictionary") and not getattr(args, "compact", False):
        return 0
    if getattr(args, "full", False):
        return 0
    limit = getattr(args, "limit", DEFAULT_LIMIT)
    if limit == 0 or (isinstance(limit, int) and limit > DEFAULT_LIMIT):
        return 0
    if fmt == "csv":
        return 0
    return DEFAULT_MAX_CHARS


def render_human_compact(columns, rows):
    """紧凑单行输出：不填空白补齐、不截断标识符，最大化信息密度。"""
    print(" | ".join(columns))
    for row in rows:
        cells = [re.sub(r"\s+", " ", format_value(row.get(column))).strip() for column in columns]
        print(" | ".join(cells))


def _render_tables_to_text(data, args, *, force_compact=False):
    output_format = getattr(args, "format", None) or "human"
    cmd = getattr(args, "command", None)
    tables = data.get("tables", [])
    compact_cols = None
    if (
        (force_compact or getattr(args, "compact", False))
        and not getattr(args, "columns", None)
        and not getattr(args, "full", False)
    ):
        spec = COMPACT_COLUMNS.get(cmd)
        if spec:
            compact_cols = spec.split()

    buf = io.StringIO()
    saved_stdout = sys.stdout
    sys.stdout = buf
    try:
        if output_format == "csv":
            writer = csv.writer(sys.stdout, lineterminator="\n")
            names = []
            for table in tables:
                names += [column for column in table["columns"] if column not in names]
            writer.writerow(["table"] + names)
            for table in tables:
                for row in table["rows"]:
                    writer.writerow(
                        [table["title"] or cmd or ""]
                        + [format_value(row.get(column)) for column in names]
                    )
        elif output_format == "markdown":
            for table in tables:
                cols = (
                    [c for c in compact_cols if c in table["columns"]]
                    if compact_cols
                    else table["columns"]
                ) or table["columns"]
                if table["title"]:
                    print(f"\n**{table['title']}**\n")
                if not table["rows"]:
                    print("（没有记录）")
                    continue
                print("| " + " | ".join(cols) + " |")
                print("|" + "|".join(" --- " for _ in cols) + "|")
                for row in table["rows"]:
                    print("| " + " | ".join(markdown_cell(row.get(column)) for column in cols) + " |")
        else:
            width = getattr(args, "width", None) or (
                shutil.get_terminal_size().columns if saved_stdout.isatty() else 200
            )
            if (force_compact or getattr(args, "compact", False)) and getattr(args, "width", None) is None:
                width = min(width, 120)
            if data.get("conclusion"):
                print(data["conclusion"])
                print()
            for index, table in enumerate(tables):
                if index:
                    print()
                if table["title"]:
                    print(table["title"])
                if not table["rows"]:
                    print("（没有记录）")
                    continue
                cols = (
                    [c for c in compact_cols if c in table["columns"]]
                    if compact_cols
                    else table["columns"]
                ) or table["columns"]
                if force_compact or getattr(args, "compact", False):
                    render_human_compact(cols, table["rows"])
                else:
                    widths = column_widths(cols, table["rows"], width)
                    if min(widths.values()) < 24 and len(cols) > 5:
                        render_human_cards(cols, table["rows"], width)
                    else:
                        render_human_table(cols, table["rows"], width)
        if data.get("truncated"):
            print(f"\n结果超过 {data['limit']} 行，已截断。收窄条件，或调大 --limit。")
        if data.get("hint"):
            print(f"\n{data['hint']}")
    finally:
        sys.stdout = saved_stdout
    return buf.getvalue()


def _truncate_text_output(text, max_chars):
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    total = len(text)
    footer = (
        f"\n... [已按 --max-chars={max_chars} 截断（原文 {total} 字符）；"
        "请加过滤条件（--component/--category/--op）、用 --compact 或传 --max-chars 0 / --full 查看全量]\n"
    )
    if len(footer) >= max_chars:
        return f"[truncated {total}>{max_chars}]"[:max_chars] + "\n"
    budget = max_chars - len(footer)
    cut = text[:budget]
    last_nl = cut.rfind("\n")
    if last_nl > budget // 2:
        cut = cut[:last_nl]
    return cut.rstrip() + footer


def render(data, args):
    output_format = getattr(args, "format", None) or "human"
    budget = effective_max_chars(args, output_format)
    rendered = _render_tables_to_text(data, args, force_compact=False)
    if (
        budget > 0
        and len(rendered) > budget
        and output_format in ("human", "markdown")
        and not getattr(args, "full", False)
        and not getattr(args, "columns", None)
    ):
        compacted = _render_tables_to_text(data, args, force_compact=True)
        note = f"\n（已自动切换紧凑列以适配 --max-chars={budget}；传 --full 或 --max-chars 0 查看完整明细）\n"
        rendered = compacted.rstrip("\n") + note
    if budget > 0 and len(rendered) > budget:
        rendered = _truncate_text_output(rendered, budget)
    sys.stdout.write(rendered)


def _dump_json(obj, *, compact=False):
    if compact:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def _active_filter_columns(args):
    """Return columns explicitly filtered by CLI args so JSON compaction never strips them."""
    if args is None:
        return []
    keep = []
    if getattr(args, "api", None):
        keep.append("apis")
    if getattr(args, "category", None):
        keep.append("category_code")
    if getattr(args, "component", None):
        keep.append("components")
    if getattr(args, "value_kind", None):
        keep.append("value_kind")
    return keep


def _apply_json_budget(result, command, max_chars, args=None):
    """在保证 JSON 始终合法且保留核心键的前提下，按 --max-chars 逐级紧凑并按需截断。"""
    pretty = _dump_json(result, compact=False)
    if max_chars <= 0 or len(pretty) <= max_chars:
        return pretty
    compact_full = _dump_json(result, compact=True)
    if len(compact_full) <= max_chars:
        return compact_full

    doc = copy.deepcopy(result)
    orig_chars = len(pretty)
    data = doc.get("data")
    if not isinstance(data, dict):
        return compact_full

    tables = data.get("tables") if isinstance(data.get("tables"), list) else []
    keep_null_cols = {"local_path"} if command == "sources" else set()
    total_rows_orig = sum(len(t.get("rows") or []) for t in tables if isinstance(t, dict))

    # Phase 1: 去掉每行中的空值字段（保留 sources.local_path 等契约空字段）
    if tables:
        for table in tables:
            if not isinstance(table, dict) or not isinstance(table.get("rows"), list):
                continue
            table["rows"] = [
                {k: v for k, v in row.items() if k in keep_null_cols or (v is not None and v != "")}
                if isinstance(row, dict)
                else row
                for row in table["rows"]
            ]
        out_p1 = _dump_json(doc, compact=True)
        if len(out_p1) <= max_chars:
            return out_p1

    # Phase 1.5: 去掉纯内部 ID / 冗长原文摘录等非语义列，完整保留所有业务与过滤列
    if tables:
        bloat = set(_JSON_BLOAT_COLUMNS)
        if command == "sources":
            bloat.discard("source_key")
        elif command == "binning":
            bloat.add("description")
        stripped = False
        for table in tables:
            if not isinstance(table, dict) or not isinstance(table.get("rows"), list):
                continue
            avail = table.get("columns") or []
            kept_cols = [c for c in avail if c not in bloat]
            if kept_cols and len(kept_cols) < len(avail):
                table["columns"] = kept_cols
                table["rows"] = [
                    {k: v for k, v in row.items() if k not in bloat} if isinstance(row, dict) else row
                    for row in table["rows"]
                ]
                stripped = True
        if stripped:
            out_p15 = _dump_json(doc, compact=True)
            if len(out_p15) <= max_chars:
                return out_p15

    # Phase 2: 若命令有紧凑核心列定义，先按核心列投影再判断是否超限（不丢行，并保留显式过滤列）
    compact_spec = JSON_COMPACT_COLUMNS.get(command)
    if compact_spec and tables:
        extra_keep = _active_filter_columns(args)
        wanted = list(dict.fromkeys(compact_spec.split() + extra_keep))
        changed = False
        for table in tables:
            if not isinstance(table, dict) or not isinstance(table.get("rows"), list):
                continue
            avail = table.get("columns") or []
            picked = [c for c in wanted if c in avail]
            if picked and len(picked) < len(avail):
                table["columns"] = picked
                table["rows"] = [
                    {
                        k: row.get(k)
                        for k in picked
                        if k in keep_null_cols or (row.get(k) is not None and row.get(k) != "")
                    }
                    if isinstance(row, dict)
                    else row
                    for row in table["rows"]
                ]
                changed = True
        if changed:
            data["compacted"] = True
            data["max_chars"] = max_chars
            data["original_chars"] = orig_chars
            data.setdefault("hint", HINT_BUDGET)
            out_p2 = _dump_json(doc, compact=True)
            if len(out_p2) <= max_chars:
                return out_p2

    # Phase 3: 逐行裁剪最大表尾部（至少保留 1 行），同步 count/total_count/truncated
    def _mark_truncated():
        cur_total = sum(len(t.get("rows") or []) for t in tables if isinstance(t, dict))
        if "count" in data:
            data["count"] = cur_total
        data["total_count"] = total_rows_orig
        data["returned_count"] = cur_total
        data["truncated"] = True
        data["truncated_by"] = "max_chars"
        data["max_chars"] = max_chars
        data["original_chars"] = orig_chars
        data["hint"] = HINT_BUDGET
        return _dump_json(doc, compact=True)

    while len(_mark_truncated()) > max_chars:
        prunable = [t for t in tables if isinstance(t, dict) and isinstance(t.get("rows"), list) and len(t["rows"]) > 1]
        if not prunable:
            break
        largest = max(prunable, key=lambda t: len(t["rows"]))
        excess = len(_mark_truncated()) - max_chars
        avg_row = max(40, len(_dump_json(largest["rows"][-1], compact=True)))
        drop_n = max(1, min(len(largest["rows"]) - 1, excess // avg_row))
        del largest["rows"][-drop_n:]

    out_p3 = _mark_truncated()
    if len(out_p3) <= max_chars:
        return out_p3

    # Phase 4: 极小 --max-chars 兜底（仍然保证合法 schema_version=1 信封）
    minimal = {
        "schema_version": 1,
        "command": doc.get("command"),
        "ok": bool(doc.get("ok", True)),
        "status": doc.get("status", "success"),
        "exit_code": doc.get("exit_code", 0),
        "warnings": doc.get("warnings", []),
        "error": doc.get("error"),
        "data": {
            "count": 0,
            "total_count": total_rows_orig,
            "truncated": True,
            "truncated_by": "max_chars",
            "max_chars": max_chars,
            "original_chars": orig_chars,
            "tables": [],
        },
    }
    return _dump_json(minimal, compact=True)


def envelope(command, data, error, started, exit_code=None):
    code = (
        exit_code if exit_code is not None else (0 if error is None else (2 if error.code == "invalid_argument" else 1))
    )
    return {
        "schema_version": 1,
        "command": f"hardware {command}".strip(),
        "ok": error is None,
        "status": "interrupted"
        if error is not None and error.code == "interrupted"
        else ("error" if error is not None else "success"),
        "exit_code": code,
        "elapsed_s": round(time.perf_counter() - started, 3),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "warnings": list(WARNINGS),
        "error": error.as_json() if error is not None else None,
        "data": jsonable(data or {}),
    }


def emit(command, output_format, args, data, error, started, exit_code=None):
    if error is not None and error.data is not None:
        data = {**(data or {}), **error.data}
    if output_format == "json":
        result = envelope(command, data, error, started, exit_code)
        budget = 0 if error is not None else effective_max_chars(args, "json")
        print(_apply_json_budget(result, command, budget, args=args))
        return result["exit_code"]
    if data is not None:
        render(data, args or argparse.Namespace(format="human", width=None, command=command))
    for text in WARNINGS:
        print(f"提示：{text}", file=sys.stderr)
    if error is not None:
        print(f"{PROGRAM} {command}: {error.message}", file=sys.stderr)
        print(f"原因：{error.cause}（{error.code}）" if error.cause else f"原因码：{error.code}", file=sys.stderr)
        for index, action in enumerate(error.actions, 1):
            print(f"  {index}. {action['text']}", file=sys.stderr)
        labels = {
            "available": "可选",
            "candidates": "候选",
            "similar": "相近的写法",
            "unknown": "无法识别",
            "summary": "概况",
        }
        for name, value in error.details.items():
            if name not in labels:
                continue
            if isinstance(value, list):
                print(f"{labels[name]}：" + "、".join(str(item) for item in value), file=sys.stderr)
            else:
                print(f"{labels[name]}：" + json.dumps(value, ensure_ascii=False), file=sys.stderr)
    return (
        exit_code
        if exit_code is not None
        else (2 if error is not None and error.code == "invalid_argument" else (1 if error is not None else 0))
    )


def json_requested(argv):
    for index, arg in enumerate(argv):
        if arg == "--json" or arg.startswith("--format=json"):
            return True
        if arg == "--format" and index + 1 < len(argv) and argv[index + 1] == "json":
            return True
    return False


# ------------------------------------------------------------------ 参数
def add_shared(parser, root):
    suppress = None if root else argparse.SUPPRESS
    parser.add_argument(
        "--format",
        choices=("human", "json", "csv", "markdown"),
        default="human" if root else suppress,
        help="输出格式：human 表格（默认）、json 统一信封、csv、markdown 表格",
    )
    parser.add_argument(
        "--json",
        dest="format",
        action="store_const",
        const="json",
        default="human" if root else suppress,
        help="--format json 的简写",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT if root else suppress,
        metavar="N",
        help=f"最多输出多少行，默认 {DEFAULT_LIMIT}，0 表示不限制（上限 {MAX_LIMIT}）",
    )
    parser.add_argument("--columns", default=suppress, metavar="A,B", help="只输出这些列")
    parser.add_argument(
        "--full",
        action="store_true",
        default=False if root else suppress,
        help="输出全部列并取消默认字符上限（表格格式默认只输出常用列）",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        default=False if root else suppress,
        help="紧凑单行表/精简字段输出（省略长文本备注与次要列）",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=None if root else suppress,
        metavar="N",
        help=f"输出字符硬上限，默认 {DEFAULT_MAX_CHARS}（0 表示不限制；--full 或 --limit 0/>{DEFAULT_LIMIT} 自动放开）",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=suppress,
        metavar="N",
        help="表格显示宽度，默认取终端宽度，输出到文件或管道时为 200",
    )
    parser.add_argument("--db", default=suppress, metavar="FILE", help="直接使用这个数据库文件（只读）")
    parser.add_argument("--module-root", default=suppress, metavar="DIR", help="模型目录，默认是本文件所在目录")


def add_arch(parser):
    parser.add_argument(
        "--arch",
        default=None,
        metavar="A",
        help="架构：架构号（3510）、dav 名（dav-c310）、枚举名（DAV_3510）、系列名（A2）、"
        "型号（Ascend950PR）、规格分档或规格型号；后三种按它所属的架构过滤，并在 warnings 里提醒",
    )


def add_conditions(parser):
    parser.add_argument("--conditions", metavar="C+D", help="只看恰好带这一组条件的行，多枚条件用 + 连接")
    parser.add_argument("--with", dest="with_", action="append", metavar="C", help="只看带有这一条件的行，可以重复")
    parser.add_argument("--unconditional", action="store_true", help="只看不带条件的行")


def add_component(parser, flag="--component", dest=None, help_text="组件的 node_key 或末段，如 AI_CORE/AIV/UB、UB"):
    parser.add_argument(flag, dest=dest, default=None, metavar="K", help=help_text)


def add_subtree(parser):
    parser.add_argument("--subtree", action="store_true", help="连同该组件的全部下级组件")


def build_parser():
    parser = Parser(prog=PROGRAM, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_shared(parser, root=True)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    choices = {}
    for name, usage, purpose in COMMANDS:
        choices[name] = sub.add_parser(
            name,
            help=purpose,
            description=f"{purpose}\n\n用法：python3 {PROGRAM} {usage}",
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        add_shared(choices[name], root=False)
    add_arch(choices["discover"])
    add_arch(choices["identity"])
    choices["identity"].add_argument("--tree", action="store_true", help="同时输出组件树")

    tier = choices["binning"]
    add_arch(tier)
    tier.add_argument("--product", metavar="P", help="芯片型号，如 Ascend950PR；只列适用于它的规格分档，并说明依据")
    tier.add_argument(
        "--axis",
        choices=("ai_core", "memory", "clock", "cpu", "dvpp"),
        help="只看这条规格轴：ai_core 核数 / memory 片上内存容量 / clock 主频 / cpu AI CPU 配置 / dvpp 媒体预处理配置",
    )

    spec = choices["specs"]
    add_arch(spec)
    add_component(spec)
    add_subtree(spec)
    spec.add_argument("--product", metavar="P", help="芯片型号，如 Ascend950PR")
    spec.add_argument(
        "--sku",
        metavar="S",
        help="规格型号（SoC 版本号），如 Ascend950PR_9589；连同所属规格分档和型号的取值一起给出，"
        "没登记的名字按编号规则解析",
    )
    spec.add_argument("--binning", metavar="B", help="规格分档编码，如 950pr-cube28、950pr-mem112；用 binning 命令查看")
    spec.add_argument(
        "--kind", choices=("component", "product", "binning", "sku", "sku_component"), help="规格描述的对象类型"
    )
    spec.add_argument("--metric", "--metrics", dest="metrics", metavar="M,N", help="指标编码，见 discover")
    spec.add_argument("--evidence", choices=tuple(EVIDENCE_LEVELS), help="采信程度")
    spec.add_argument("--value-kind", choices=("declared", "measured", "derived"), help="取值来源方式")
    spec.add_argument("--bound", choices=("exact", "max", "min", "typical"), help="取值性质")
    add_conditions(spec)
    spec.add_argument("--search", metavar="TEXT", help="在标识、取值说明和备注里检索")

    compare = choices["compare"]
    compare.add_argument("--a", required=True, metavar="X", help="架构、型号或规格型号")
    compare.add_argument("--b", required=True, metavar="Y", help="同上，类型要与 --a 相同")
    compare.add_argument("--metrics", metavar="M,N", help="只比较这些指标")
    compare.add_argument("--diff-only", action="store_true", help="只输出两边不一致或只有一边有的规格")

    constraint = choices["constraints"]
    add_arch(constraint)
    add_component(constraint)
    add_subtree(constraint)
    constraint.add_argument("--category", metavar="C", help="约束类别编码或其片段，如 memory-alignment")
    constraint.add_argument("--nature", choices=("hard", "soft", "capacity"), help="性质")
    constraint.add_argument("--severity", choices=("blocking", "warning", "info"), help="严重程度")
    constraint.add_argument("--feature", metavar="C", help="与该特性编码相关的约束")
    constraint.add_argument("--path", metavar="K", help="与该数据通路相关的约束")
    constraint.add_argument("--api", metavar="API", help="受影响的接口符号，如 DataCopy")
    add_conditions(constraint)
    constraint.add_argument("--search", metavar="TEXT")

    path = choices["paths"]
    add_arch(path)
    add_component(path, help_text="源、途经或目的之一是该组件的通路")
    add_subtree(path)
    add_component(path, "--from", "src", "源组件")
    add_component(path, "--to", "dst", "目的组件")
    path.add_argument("--status", choices=("supported", "added", "inherited", "conditional", "removed"))
    path.add_argument("--kind", choices=("intra_core", "inter_core"), help="核内或核间")
    path.add_argument("--link", choices=("GM", "SSBuffer"), help="核间链路")
    path.add_argument("--pipeline", metavar="P", help="流水线编码，如 PIPE_MTE1")
    add_conditions(path)
    path.add_argument("--search", metavar="TEXT")

    dtype = choices["dtype"]
    add_arch(dtype)
    add_component(dtype, "--unit", "unit", "执行单元，如 AI_CORE/AIC/CUBE、VECTOR")
    dtype.add_argument("--data-type", metavar="T", help="数据类型编码或简写，如 half、fp16")
    dtype.add_argument(
        "--role",
        choices=(
            "language",
            "compute",
            "load",
            "quantize",
            "dequantize",
            "relative_perf",
            "channel_merge",
            "channel_split",
        ),
    )
    dtype.add_argument("--support", choices=("supported", "unsupported"))
    dtype.add_argument("--scope", choices=("arch", "unit"))
    dtype.add_argument("--search", metavar="TEXT")

    queue = choices["queue"]
    add_arch(queue)
    add_component(queue, "--core", "core", "核，如 AI_CORE/AIC")
    add_component(queue, "--unit", "unit", "执行单元，如 VECTOR")
    queue.add_argument("--pipeline", metavar="P")

    tp = choices["throughput"]
    add_arch(tp)
    add_component(tp, "--unit", "unit", "执行单元，如 AI_CORE/AIV/VECTOR、CUBE、FIXPIPE")
    tp.add_argument("--exec-model", choices=("simd", "simt", "cube"), help="执行模型")
    tp.add_argument(
        "--api-layer",
        choices=("c_api", "reg_api", "simt_api", "cube_mmad", "cube_load", "cube_fixpipe"),
        help="接口层",
    )
    tp.add_argument("--op", metavar="OP", help="逻辑操作名或接口名（不区分大小写），如 exp、asc_exp、mmad")
    tp.add_argument("--dtype", metavar="T", help="输入或输出数据类型片段，如 fp32、half、int8")
    tp.add_argument("--value-kind", choices=("declared", "measured"), help="declared 理论附录 / measured 单核微基准")
    tp.add_argument("--issue-slots", type=int, choices=(0, 1, 2), help="发射槽位：1 单发 / 2 双发 / 0 不适用")
    tp.add_argument("--search", metavar="TEXT", help="全文检索指令名、助记符与备注")

    feature = choices["features"]
    add_arch(feature)
    feature.add_argument("--feature", "--features", dest="feature", metavar="C", help="特性编码")
    feature.add_argument("--support", choices=("supported", "unsupported", "emulated"))
    feature.add_argument("--search", metavar="TEXT")

    change = choices["changes"]
    change.add_argument("--from", dest="from_arch", metavar="A", help="源架构")
    change.add_argument("--to", dest="to_arch", metavar="A", help="目标架构")
    change.add_argument("--area", metavar="X", help="变更领域的片段，如 move_unit")
    change.add_argument("--api", metavar="API", help="受影响的接口符号")
    change.add_argument("--search", metavar="TEXT")

    conflict = choices["conflicts"]
    add_arch(conflict)
    conflict.add_argument("--search", metavar="TEXT")

    search = choices["search"]
    search.add_argument("text", nargs="+", help="检索词，多个词用空格分开，每个词都要出现")
    add_arch(search)
    search.add_argument("--kind", metavar="K", help="只检索这些领域：" + ",".join(SEARCHES))

    evidence = choices["evidence"]
    evidence.add_argument("key", help="规格、约束、通路或文档分歧的标识；数据类型支持写成 类型@单元:角色")
    add_arch(evidence)

    sources = choices["sources"]
    add_arch(sources)
    sources.add_argument(
        "--verify-root",
        action="append",
        metavar="NAME=PATH",
        help="本地原文：NAME 是来源编码（单份文档）、仓名（asc-devkit、AscendNPU-IR、"
        "cannbot-knowledge，PATH 是检出目录）或 whitepaper（PATH 是 PDF）；可以重复",
    )

    sql = choices["sql"]
    sql.add_argument("query", nargs="?", default=None, help="一条 SELECT / WITH / VALUES 查询")
    sql.add_argument("--file", metavar="F", help="从 .sql 文件读取查询")
    sql.add_argument("--timeout", type=float, default=10.0, metavar="S", help="查询超时秒数，默认 10")

    dictionary = choices["dictionary"]
    dictionary.add_argument("--table", metavar="T", help="只看这张表或视图的字段")
    dictionary.add_argument("--search", metavar="TEXT", help="按表名或注释检索")

    build = choices["build"]
    build.add_argument("--output", metavar="F", help="输出数据库路径，默认按数据指纹放在安装根或用户缓存目录")
    build.add_argument("--force", action="store_true", help="即使数据没有变化也重新构建")
    return parser


HANDLERS = {
    "discover": cmd_discover,
    "identity": cmd_identity,
    "binning": cmd_binning,
    "specs": list_command(
        "v_spec",
        LIST_COLUMNS["specs"],
        "CASE _v.subject_kind WHEN 'component' THEN 0 WHEN 'product' THEN 1 WHEN 'binning' THEN 2 WHEN 'sku' THEN 3 ELSE 4 END, "
        "_v.arch_code, _v.subject, _v.metric_code, _v.conditions",
        specs_filter,
    ),
    "compare": cmd_compare,
    "constraints": list_command(
        "v_constraint", LIST_COLUMNS["constraints"], "_v.arch_code, _v.severity, _v.code", constraints_filter
    ),
    "paths": list_command("v_data_path", LIST_COLUMNS["paths"], "_v.arch_code, _v.path_key", paths_filter),
    "dtype": list_command(
        "v_dtype_support", LIST_COLUMNS["dtype"], "_v.arch_code, _v.unit_key, _v.data_type, _v.role", dtype_filter
    ),
    "queue": list_command(
        "v_queue_depth", LIST_COLUMNS["queue"], "_v.arch_code, _v.core_key, _v.unit_key, _v.pipeline", queue_filter
    ),
    "throughput": list_command(
        "v_instruction_throughput",
        LIST_COLUMNS["throughput"],
        "_v.arch_code, _v.exec_model, _v.api_layer, _v.api_name, _v.src_dtype, _v.dst_dtype",
        throughput_filter,
    ),
    "features": list_command("v_feature", LIST_COLUMNS["features"], "_v.arch_code, _v.feature_code", features_filter),
    "changes": list_command("v_change", LIST_COLUMNS["changes"], "_v.to_arch, _v.area, _v.seq", changes_filter),
    "conflicts": list_command("v_conflict", LIST_COLUMNS["conflicts"], "_v.arch_code, _v.code", conflicts_filter),
    "search": cmd_search,
    "evidence": cmd_evidence,
    "sources": cmd_sources,
    "sql": cmd_sql,
    "dictionary": cmd_dictionary,
    "check": cmd_check,
}


# ------------------------------------------------------------------ 入口
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    started = time.perf_counter()
    WARNINGS.clear()
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            try:
                stream.reconfigure(encoding="utf-8")
            except (AttributeError, ValueError):
                pass
    command, args = "", None
    try:
        args = build_parser().parse_args(argv)
        command = args.command
        if getattr(args, "limit", None) is not None and args.limit < 0:
            raise QueryError(
                "invalid_argument",
                f"--limit 不能为负数：{args.limit}",
                actions=["传入正整数限制行数，或传入 0 表示不限制"],
            )
        effective_max_chars(args)
        if command == "build":
            data = cmd_build(args)
        else:
            connection, info = open_database(args)
            try:
                data = {"database": info, **HANDLERS[command](connection, args)}
            finally:
                connection.close()
    except QueryError as error:
        output_format = args.format if args else ("json" if json_requested(argv) else "human")
        return emit(command, output_format, args, error.data, error, started)
    except KeyboardInterrupt:
        return emit(
            command,
            "json" if json_requested(argv) else "human",
            args,
            None,
            QueryError("interrupted", "查询被中断"),
            started,
            exit_code=130,
        )
    except loader.LoadError as error:
        return emit(
            command,
            args.format if args else "human",
            args,
            None,
            QueryError("state_invalid", "数据校验未通过", cause=str(error)),
            started,
        )
    except sqlite3.Error as error:
        return emit(
            command,
            args.format if args else "human",
            args,
            None,
            QueryError("internal_error", "读取数据库失败", cause=str(error)),
            started,
        )
    except OSError as error:
        return emit(
            command,
            args.format if args else "human",
            args,
            None,
            QueryError("io_error", "读写文件失败", cause=str(error)),
            started,
        )
    return emit(command, args.format, args, data, None, started)


if __name__ == "__main__":
    sys.exit(main())
