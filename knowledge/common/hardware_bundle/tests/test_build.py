# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

"""build_db.py 与 checks.sql：构建与复用、数据指纹、数据问题定位、注释与数据字典覆盖。"""

from __future__ import annotations

import csv
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from support import MODULE, Environment, connect, loader, query, run_cli, run_query

COPIED = ("schema.sql", "checks.sql", "build_db.py", "query.py")


def copy_module(target):
    """把构建所需的最小文件集复制到临时目录，供破坏数据的用例使用。"""
    shutil.copytree(MODULE / "data", target / "data")
    for name in COPIED:
        shutil.copyfile(MODULE / name, target / name)


def edit_csv(path, editor):
    """editor 接收 (字段名 -> 值) 字典，就地修改；返回被改动的行号（含表头，从 1 开始）。"""
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
        names = list(rows[0].keys())
    changed = None
    for index, row in enumerate(rows, start=2):
        if editor(row):  # editor 只改命中的行，返回 True 表示命中
            changed = index
            break
    assert changed, "没有找到要修改的行"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, names, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return changed


def build(module, output, *extra):
    process = subprocess.run(
        [sys.executable, str(module / "build_db.py"), "--output", str(output), *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return process.returncode, process.stdout + process.stderr


class Build(Environment):
    def test_build_then_reuse(self):
        module = self.root / "reuse"
        copy_module(module)
        output = module / "hardware.sqlite3"
        code, text = build(module, output)
        self.assertEqual(code, 0, text)
        self.assertIn("构建完成", text)
        stamp = output.stat().st_mtime_ns
        code, text = build(module, output)
        self.assertEqual(code, 0, text)
        self.assertIn("沿用已有数据库", text)
        self.assertEqual(output.stat().st_mtime_ns, stamp)
        code, text = build(module, output, "--force")
        self.assertEqual(code, 0, text)
        self.assertIn("构建完成", text)

    def test_summary_json(self):
        process = subprocess.run(
            [sys.executable, str(MODULE / "build_db.py"), "--output", str(self.database), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        summary = json.loads(process.stdout)
        self.assertTrue(summary["reused"])
        self.assertEqual(summary["output"], str(self.database))
        self.assertEqual(summary["row_counts"]["component_spec"], 163)
        self.assertEqual(summary["row_counts"]["product_spec"], 16)
        self.assertEqual(summary["row_counts"]["binning_spec"], 138)
        self.assertEqual(summary["row_counts"]["sku_spec"], 66)
        self.assertEqual(summary["row_counts"]["instruction_throughput"], 974)
        self.assertEqual(
            summary["row_counts"]["arch_dtype"]
            + summary["row_counts"]["unit_dtype"]
            + summary["row_counts"]["unit_dtype_conversion"]
            + summary["row_counts"]["cube_mmad_spec"]
            + summary["row_counts"]["dtype_relative_perf"],
            170,
        )
        # 四张规格分档与编号规则的表：28 个档位、51 个规格型号各归属核数档，40 个再归属内存档
        self.assertEqual(summary["row_counts"]["binning"], 28)
        self.assertEqual(summary["row_counts"]["sku"], 51)
        self.assertEqual(summary["row_counts"]["sku_binning"], 88)
        self.assertEqual(summary["row_counts"]["sku_code_rule"], 4)
        self.assertEqual(summary["row_counts"]["sku_code_rule_segment"], 19)

    def test_fingerprint_follows_schema_and_data(self):
        schema = (MODULE / "schema.sql").read_text(encoding="utf-8")
        files = loader.data_files(MODULE / "data")
        base = loader.fingerprint(schema, files)
        self.assertEqual(len(base), 16)
        self.assertEqual(loader.fingerprint(schema, dict(files)), base)
        self.assertNotEqual(loader.fingerprint(schema + "\n", files), base)
        with_all = loader.fingerprint(schema, files, checks_path=MODULE / "checks.sql", builder_path=MODULE / "build_db.py")
        self.assertEqual(len(with_all), 16)
        self.assertNotEqual(with_all, base)

    def test_fingerprint_tracks_checks_sql_and_build_db(self):
        module = self.root / "fp-track"
        copy_module(module)
        output = module / "hardware.sqlite3"
        p1 = subprocess.run(
            [sys.executable, str(module / "build_db.py"), "--output", str(output), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(p1.returncode, 0, p1.stderr)
        s1 = json.loads(p1.stdout)
        self.assertFalse(s1["reused"])

        # Modify checks.sql -> fingerprint changes and cache is not reused
        checks_file = module / "checks.sql"
        checks_file.write_text(checks_file.read_text(encoding="utf-8") + "\n-- touch checks\n", encoding="utf-8")
        p2 = subprocess.run(
            [sys.executable, str(module / "build_db.py"), "--output", str(output), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(p2.returncode, 0, p2.stderr)
        s2 = json.loads(p2.stdout)
        self.assertNotEqual(s2["data_version"], s1["data_version"])
        self.assertFalse(s2["reused"])

        # Modify build_db.py -> fingerprint changes and cache is not reused
        builder_file = module / "build_db.py"
        builder_file.write_text(builder_file.read_text(encoding="utf-8") + "\n# touch builder\n", encoding="utf-8")
        p3 = subprocess.run(
            [sys.executable, str(module / "build_db.py"), "--output", str(output), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(p3.returncode, 0, p3.stderr)
        s3 = json.loads(p3.stdout)
        self.assertNotEqual(s3["data_version"], s2["data_version"])
        self.assertFalse(s3["reused"])

        # Unchanged re-run reuses cache
        p4 = subprocess.run(
            [sys.executable, str(module / "build_db.py"), "--output", str(output), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(p4.returncode, 0, p4.stderr)
        s4 = json.loads(p4.stdout)
        self.assertEqual(s4["data_version"], s3["data_version"])
        self.assertTrue(s4["reused"])

    def test_negative_limit_rejected_and_zero_allowed(self):
        result, code, proc = self.query("specs", "--arch", "3510", "--limit", "-1")
        self.assertEqual(code, 2, proc.stdout + proc.stderr)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "invalid_argument")

        result0, code0, proc0 = self.query("specs", "--arch", "3510", "--component", "UB", "--limit", "0")
        self.assertEqual(code0, 0, proc0.stdout + proc0.stderr)
        self.assertTrue(result0["ok"])
        self.assertGreater(result0["data"]["count"], 0)

    def test_hardware_query_wrapper_supports_global_flags_before_command(self):
        wrapper = MODULE / "skills/asc-harness-query-find-hardware-facts/scripts/hardware_query.py"
        for argv in (
            ["--format", "json", "specs", "--arch", "3510", "--component", "UB", "--db", str(self.database)],
            ["--limit", "3", "--format", "json", "specs", "--arch", "3510", "--db", str(self.database)],
            ["--db", str(self.database), "--format", "json", "sql", "SELECT 1 AS ok"],
        ):
            with self.subTest(argv=argv):
                proc = subprocess.run([sys.executable, str(wrapper), *argv], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                payload = json.loads(proc.stdout)
                self.assertTrue(payload["ok"])
        # Non-read-only command must still be blocked even after global flags
        bad = subprocess.run(
            [sys.executable, str(wrapper), "--format", "json", "build"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(bad.returncode, 2)

    def test_check_bundle_rejects_manifest_mutations(self):
        sandbox = self.root / "bundle-gate"
        sandbox.mkdir(parents=True)
        shutil.copy2(MODULE.parent / "skill-spec.json", sandbox / "skill-spec.json")
        target_bundle = sandbox / "hardware_bundle"
        shutil.copytree(
            MODULE,
            target_bundle,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"),
        )
        base_manifest = json.loads((target_bundle / "bundle.json").read_text(encoding="utf-8"))
        mutations = [
            ("missing_role", lambda d: d.pop("role")),
            ("missing_repository", lambda d: d.pop("repository")),
            ("missing_cache_namespace", lambda d: d.pop("cache_namespace")),
            ("bad_contract", lambda d: d.__setitem__("contract_version", "facts.v99")),
            ("empty_build_cache", lambda d: d.__setitem__("build_cache", [])),
            ("shell_build_cache", lambda d: d.__setitem__("build_cache", [["sh", "-c", "true"]])),
            ("escape_build_cache", lambda d: d.__setitem__("build_cache", [["python3", "../outside.py"]])),
        ]
        for label, mutate in mutations:
            with self.subTest(mutation=label):
                mutated = json.loads(json.dumps(base_manifest))
                mutate(mutated)
                (target_bundle / "bundle.json").write_text(
                    json.dumps(mutated, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                proc = subprocess.run(
                    [sys.executable, str(target_bundle / "check_bundle.py"), "--json"],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(proc.returncode, 0, label + ": " + proc.stdout)
                payload = json.loads(proc.stdout)
                self.assertFalse(payload["ok"], label)

    def test_unknown_arch_in_a_reference_is_reported_with_file_and_line(self):
        module = self.root / "bad-arch"
        copy_module(module)

        def wrong_arch(row):
            if row["spec_key"] == "3510-ub-capacity":
                row["arch"] = "9999"
                return True
            return False

        line = edit_csv(module / "data/spec/component_spec.csv", wrong_arch)
        code, text = build(module, module / "hardware.sqlite3")
        self.assertEqual(code, 1)
        self.assertIn("component_spec.csv", text)
        self.assertIn(f":{line}", text)
        self.assertIn("9999", text)
        self.assertFalse((module / "hardware.sqlite3").exists())

    def test_unknown_component_is_reported_with_file_and_line(self):
        module = self.root / "bad-component"
        copy_module(module)

        def wrong_component(row):
            if row["path_key"] == "3510-GM-TO-L1":
                row["src"] = "AI_CORE/NOPE"
                return True
            return False

        edit_csv(module / "data/path/data_path.csv", wrong_component)
        code, text = build(module, module / "hardware.sqlite3")
        self.assertEqual(code, 1)
        self.assertIn("data_path.csv", text)
        self.assertIn("AI_CORE/NOPE", text)

    def test_failed_check_blocks_the_build_and_names_the_check(self):
        module = self.root / "bad-check"
        copy_module(module)

        def drop_quote(row):
            if row["spec_key"] == "3510-ub-layout":
                row["source_quote"] = ""
                return True
            return False

        edit_csv(module / "data/spec/component_spec.csv", drop_quote)
        code, text = build(module, module / "hardware.sqlite3")
        self.assertEqual(code, 1)
        self.assertIn("数据校验未通过", text)
        self.assertIn("采信程度为 verified 的规格必须带原文摘录", text)
        self.assertIn("3510-ub-layout", text)
        self.assertFalse((module / "hardware.sqlite3").exists())

    def test_missing_or_unexpected_data_files_are_reported(self):
        for name in ("data/spec/cube_mmad_spec.csv", "data/feature/arch_feature.csv", "data/spec/component_spec.csv"):
            with self.subTest(missing=name):
                module = self.root / ("missing-" + Path(name).stem)
                copy_module(module)
                (module / name).unlink()
                code, text = build(module, module / "hardware.sqlite3")
                self.assertEqual(code, 1)
                self.assertIn(Path(name).name, text)
                self.assertFalse((module / "hardware.sqlite3").exists())
        module = self.root / "unexpected"
        copy_module(module)
        shutil.copyfile(module / "data/spec/component_spec.csv", module / "data/spec/no_such_table.csv")
        code, text = build(module, module / "hardware.sqlite3")
        self.assertEqual(code, 1)
        self.assertIn("no_such_table.csv", text)

    def test_no_temporary_files_are_left_behind(self):
        leftovers = [path.name for path in self.database.parent.iterdir() if path.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])


class Schema(Environment):
    def test_every_table_and_column_has_a_comment_in_the_ddl(self):
        sql = (MODULE / "schema.sql").read_text(encoding="utf-8")
        tables = re.findall(r"CREATE TABLE (\w+) \(\n(.*?)\n\);", sql, re.DOTALL)
        self.assertEqual(len(tables), 47)
        for name, body in tables:
            with self.subTest(table=name):
                for line in body.split("\n"):
                    if not line.strip() or line.lstrip().upper().startswith(
                        ("PRIMARY KEY", "UNIQUE", "CHECK", "FOREIGN KEY")
                    ):
                        continue
                    self.assertRegex(line, r"^  \w+\s+(INTEGER|TEXT|REAL)\b.*--\s*\S", f"{name}: {line}")

    def test_data_dictionary_is_complete_in_the_database(self):
        connection = connect(self.database)
        objects = connection.execute(
            "SELECT name, type AS kind FROM sqlite_master WHERE type IN ('table', 'view')"
            " AND name NOT LIKE 'sqlite_%' AND name <> 'schema_meta' ORDER BY name"
        ).fetchall()
        self.assertGreaterEqual(len(objects), 46)
        for obj in objects:
            with self.subTest(object=obj["name"]):
                described = connection.execute(
                    "SELECT count(*) FROM data_dictionary WHERE table_name = ? AND column_name = '' AND comment <> ''",
                    (obj["name"],),
                ).fetchone()[0]
                self.assertEqual(described, 1)
                if obj["kind"] != "table":
                    continue
                for column in connection.execute(f"PRAGMA table_info({obj['name']})").fetchall():
                    comment = connection.execute(
                        "SELECT comment FROM data_dictionary WHERE table_name = ? AND column_name = ?",
                        (obj["name"], column["name"]),
                    ).fetchone()
                    self.assertIsNotNone(comment, f"{obj['name']}.{column['name']} 不在数据字典里")
                    self.assertTrue((comment[0] or "").strip(), f"{obj['name']}.{column['name']} 没有注释")
        connection.close()

    def test_check_names_are_unique_and_numbered_in_the_documentation(self):
        checks = loader.parse_checks((MODULE / "checks.sql").read_text(encoding="utf-8"))
        self.assertEqual(len(checks), 35)
        self.assertEqual(len({name for name, _ in checks}), len(checks))

    def test_queries_cannot_write_even_without_the_guard(self):
        connection = loader.connect_readonly(self.database)
        for statement in (
            "DELETE FROM component_spec",
            "CREATE TABLE t (x)",
            "INSERT INTO data_dictionary VALUES ('a','','',0,'')",
        ):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.OperationalError):
                connection.execute(statement)
        connection.close()


class DatabaseLocation(Environment):
    def test_default_output_follows_the_environment(self):
        schema = (MODULE / "schema.sql").read_text(encoding="utf-8")
        files = loader.data_files(MODULE / "data")
        version = loader.fingerprint(schema, files, checks_path=MODULE / "checks.sql", builder_path=MODULE / "build_db.py")
        explicit = loader.default_output(MODULE, {"ASC_HARDWARE_DB": "/x/custom.sqlite3"})
        self.assertEqual(explicit, (Path("/x/custom.sqlite3"), version))
        legacy = loader.default_output(MODULE, {"ASC_HARNESS_HARDWARE_DB": "/x/legacy.sqlite3"})
        self.assertEqual(legacy, (Path("/x/legacy.sqlite3"), version))
        path, _ = loader.default_output(MODULE, {"ASC_HARNESS_CACHE_DIR": "/harness-cache"})
        self.assertEqual(path, Path("/harness-cache/hardware") / f"hardware-{version}.sqlite3")
        path, _ = loader.default_output(MODULE, {"ASC_DEVKIT_CACHE_DIR": "/custom-cache"})
        self.assertEqual(path, Path("/custom-cache/hardware") / f"hardware-{version}.sqlite3")
        path, _ = loader.default_output(MODULE, {"XDG_CACHE_HOME": "/cache"})
        self.assertEqual(path, Path("/cache/asc_harness/hardware") / f"hardware-{version}.sqlite3")
        path, _ = loader.default_output(MODULE, {"HOME": "/home/me"})
        self.assertEqual(path, Path("/home/me/.cache/asc_harness/hardware") / f"hardware-{version}.sqlite3")
        self.assertEqual(
            loader.EXPANDED_TABLES,
            {
                "schema_meta",
                "data_dictionary",
                "constraint_component",
                "constraint_api",
                "arch_change_api",
                "component_spec_condition",
                "product_spec_condition",
                "binning_spec_condition",
                "sku_spec_condition",
                "data_path_condition",
                "constraint_condition",
            },
        )
        self.assertEqual(len(loader.data_files(MODULE / "data")), 47 - len(loader.EXPANDED_TABLES))

    def test_queries_auto_build_default_cache_on_first_use(self):
        cache_dir = self.root / "auto-cache"
        result, code, process = run_query(
            "specs",
            "--arch",
            "3510",
            "--component",
            "UB",
            "--metric",
            "capacity",
            env={"ASC_DEVKIT_CACHE_DIR": str(cache_dir), "ASC_HARNESS_CACHE_DIR": "", "ASC_HARDWARE_DB": "", "ASC_HARNESS_HARDWARE_DB": ""},
        )
        self.assertEqual(code, 0, process.stdout + process.stderr)
        self.assertEqual(result["data"]["count"], 2)
        built = Path(result["data"]["database"]["path"])
        self.assertTrue(built.is_file())
        self.assertEqual(built.parent.resolve(), (cache_dir / "hardware").resolve())

        stamp = built.stat().st_mtime_ns
        result2, code2, process2 = run_query(
            "specs",
            "--arch",
            "3510",
            "--component",
            "UB",
            "--metric",
            "capacity",
            env={"ASC_DEVKIT_CACHE_DIR": str(cache_dir), "ASC_HARNESS_CACHE_DIR": "", "ASC_HARDWARE_DB": "", "ASC_HARNESS_HARDWARE_DB": ""},
        )
        self.assertEqual(code2, 0, process2.stdout + process2.stderr)
        self.assertEqual(built.stat().st_mtime_ns, stamp)

    def test_ensure_database_reuses_unchanged_data_and_rebuilds_on_change(self):
        cache_dir = self.root / "cache-update"
        env = {"ASC_DEVKIT_CACHE_DIR": str(cache_dir)}
        database, first = loader.ensure_database(module_root=MODULE, env=env)
        stamp = database.stat().st_mtime_ns
        database2, second = loader.ensure_database(module_root=MODULE, env=env)
        self.assertTrue(second["reused"])
        self.assertEqual(database2, database)
        self.assertEqual(database.stat().st_mtime_ns, stamp)

        changed = self.root / "changed-module"
        copy_module(changed)

        def edit_note(row):
            if row["spec_key"] == "3510-ub-capacity":
                row["notes"] = "updated note"
                return True
            return False

        edit_csv(changed / "data/spec/component_spec.csv", edit_note)
        new_database, rebuilt = loader.ensure_database(module_root=changed, env=env)
        self.assertFalse(rebuilt["reused"])
        self.assertNotEqual(new_database, database)
        self.assertTrue(new_database.is_file())
        self.assertFalse(database.exists())

    def test_explicit_env_database_never_prunes_sibling_databases(self):
        custom_dir = self.root / "custom-db-dir"
        custom_dir.mkdir(parents=True, exist_ok=True)
        backup = custom_dir / "hardware-backup.sqlite3"
        stale_like = custom_dir / "hardware-0123456789abcdef.sqlite3"
        backup.write_bytes(b"keep-backup")
        stale_like.write_bytes(b"keep-stale-like")
        target = custom_dir / "hardware-local.sqlite3"

        result, code, process = run_query(
            "specs",
            "--arch",
            "3510",
            "--component",
            "UB",
            "--metric",
            "capacity",
            env={"ASC_HARDWARE_DB": str(target), "ASC_HARNESS_HARDWARE_DB": ""},
        )
        self.assertEqual(code, 0, process.stdout + process.stderr)
        self.assertEqual(result["data"]["count"], 2)
        self.assertTrue(target.is_file())
        self.assertTrue(backup.is_file())
        self.assertTrue(stale_like.is_file())

    def test_managed_cache_pruning_preserves_non_fingerprint_files(self):
        cache_dir = self.root / "managed-cache"
        hw_dir = cache_dir / "hardware"
        hw_dir.mkdir(parents=True, exist_ok=True)
        backup = hw_dir / "hardware-backup.sqlite3"
        stale_fp = hw_dir / "hardware-0123456789abcdef.sqlite3"
        backup.write_bytes(b"keep-backup")
        stale_fp.write_bytes(b"stale-fingerprint")
        env = {"ASC_DEVKIT_CACHE_DIR": str(cache_dir), "ASC_HARDWARE_DB": "", "ASC_HARNESS_HARDWARE_DB": ""}

        database, _ = loader.ensure_database(module_root=MODULE, env=env)
        self.assertTrue(database.is_file())
        self.assertTrue(backup.is_file())
        self.assertFalse(stale_fp.exists())

    def test_build_command_reports_the_fingerprint(self):
        result, code, _ = self.query("build")
        self.assertEqual(code, 0)
        row = result["data"]["tables"][0]["rows"][0]
        self.assertEqual(row["state"], "数据未变，沿用已有数据库")
        self.assertRegex(row["data_version"], r"^[0-9a-f]{16}$")
        self.assertEqual(row["tables"], 46)


class BinningSchema(Environment):
    """规格分档、规格型号的归属与编号规则：写入约束，以及三者之间的一致性。"""

    def writable(self):
        target = self.root / self.id().rsplit(".", 1)[-1] / "copy.sqlite3"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.database, target)
        connection = sqlite3.connect(target)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        self.addCleanup(connection.close)
        return connection

    @staticmethod
    def key(connection, sql, params=()):
        rows = connection.execute(sql, params).fetchall()
        assert len(rows) == 1, (sql, params, len(rows))
        return rows[0][0]

    def join(self, connection, sku, binning):
        connection.execute(
            "INSERT INTO sku_binning (sku_id, binning_id, evidence, source_id) VALUES (?, ?, 'verified',"
            " (SELECT source_id FROM source_document WHERE source_key = 'ir-target-spec'))",
            (
                self.key(connection, "SELECT sku_id FROM sku WHERE code = ?", (sku,)),
                self.key(connection, "SELECT binning_id FROM binning WHERE code = ?", (binning,)),
            ),
        )

    def test_a_sku_joins_only_a_binning_of_its_own_series(self):
        connection = self.writable()
        self.join(connection, "Ascend950PR_958a", "950pr-mem128")  # 同一系列，可以
        # 拿内存档来试：它和这些规格型号已有的核数档不同轴，拦下来的只会是系列这条约束
        with self.assertRaises(sqlite3.IntegrityError, msg="950PR 的规格型号不能归属 950DT 的档位") as caught:
            self.join(connection, "Ascend950PR_958c", "950dt-mem144")
        self.assertIn("同一系列", str(caught.exception))
        with self.assertRaises(sqlite3.IntegrityError, msg="A2 与 A3 是两个系列") as caught:
            self.join(connection, "Ascend910B2C", "a3-mem64")
        self.assertIn("同一系列", str(caught.exception))

    def test_a_sku_has_at_most_one_binning_on_each_axis(self):
        connection = self.writable()
        with self.assertRaises(sqlite3.IntegrityError, msg="32 核的规格型号不能再归属 28 核档") as caught:
            self.join(connection, "Ascend950PR_958a", "950pr-cube28")
        self.assertIn("同一条规格轴上只能归属一个档位", str(caught.exception))
        self.join(connection, "Ascend950PR_958a", "950pr-mem84")  # 内存档与已有的核数档不同轴，可以
        with self.assertRaises(sqlite3.IntegrityError, msg="第二条内存档不行") as caught:
            self.join(connection, "Ascend950PR_958a", "950pr-mem128")

    def test_a_rule_segment_points_to_a_binning_of_the_rule_series(self):
        connection = self.writable()
        segment = self.key(connection, "SELECT rule_id FROM sku_code_rule WHERE code = '950pr-suffix'")
        foreign = self.key(connection, "SELECT binning_id FROM binning WHERE code = '950dt-cube28'")
        with self.assertRaises(sqlite3.IntegrityError) as caught:
            connection.execute(
                "UPDATE sku_code_rule_segment SET binning_id = ? WHERE rule_id = ? AND segment = 'core'"
                " AND value = '7'",
                (foreign, segment),
            )
        self.assertIn("档位必须属于规则所在的系列", str(caught.exception))

    def test_spec_arch_triggers_and_external_bw_guardrail(self):
        connection = self.writable()
        metric = self.key(connection, "SELECT metric_id FROM metric WHERE code = 'cube_core_count'")
        source = self.key(connection, "SELECT source_id FROM source_document WHERE source_key = 'ir-target-spec'")
        with self.assertRaises(sqlite3.IntegrityError, msg="档位必须与规格同架构") as caught:
            connection.execute(
                "INSERT INTO binning_spec (spec_key, npu_arch_id, binning_id, metric_id,"
                " value_numeric, value_kind, evidence, source_id) VALUES (?, (SELECT npu_arch_id FROM npu_arch"
                " WHERE code = '3510'), ?, ?, 40, 'declared', 'verified', ?)",
                (
                    "x-foreign-binning",
                    self.key(connection, "SELECT binning_id FROM binning WHERE code = 'a2-cube24'"),
                    metric,
                    source,
                ),
            )
        self.assertIn("规格分档所属架构必须与 npu_arch_id 一致", str(caught.exception))
        # instruction_throughput rejects non-per-cycle bandwidth units like GB/s or TB/s
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO instruction_throughput (throughput_key, npu_arch_id, component_id, exec_model, api_layer,"
                " op_name, api_name, src_dtype, dst_dtype, sub_pipeline, throughput, rate_unit, issue_slots,"
                " issue_cycles, value_kind, evidence, source_id, source_line) VALUES ('bad-hbm',"
                " (SELECT npu_arch_id FROM npu_arch WHERE code = '3510'),"
                " (SELECT component_id FROM component WHERE npu_arch_id = (SELECT npu_arch_id FROM npu_arch WHERE code = '3510') AND node_key = 'AI_CORE/AIV/VECTOR'),"
                " 'simd', 'reg_api', 'hbm_bw', 'hbm', 'fp32', 'fp32', 'vector_alu', 1.6, 'TB/s', 1, 1.0, 'measured', 'partial', ?, 1)",
                (source,),
            )

    def test_code_rules_agree_with_the_registered_skus(self):
        """已登记的规格型号都要能按它所在系列的编号规则解析出来，解析出的档位与登记的归属一致。"""
        connection = connect(self.database)
        rules = connection.execute(
            "SELECT rule_code, pattern, series_code, segment FROM v_sku_code_rule ORDER BY rule_code, segment, value"
        ).fetchall()
        self.assertEqual(
            sorted({rule["rule_code"] for rule in rules}), ["950dt-suffix", "950pr-suffix", "a2-suffix", "a3-suffix"]
        )
        self.assertEqual(len(rules), 19)
        for rule in {rule["rule_code"]: rule for rule in rules}.values():
            groups = set(re.compile(rule["pattern"]).groupindex)
            segments = {row["segment"] for row in rules if row["rule_code"] == rule["rule_code"]}
            self.assertEqual(groups, segments, f"{rule['rule_code']}：正则里的命名分组要与位段一致")
        for sku in connection.execute("SELECT sku_code, series_code, binnings FROM v_sku ORDER BY sku_code"):
            with self.subTest(sku=sku["sku_code"]):
                parsed = query.parse_sku_code(connection, sku["sku_code"])
                self.assertIsNotNone(parsed, "已登记的规格型号没有符合任何编号规则")
                self.assertEqual(parsed["series_code"], sku["series_code"])
                self.assertEqual(parsed["unknown"], [], "位段取值没有登记")
                # 核数档从编号解析；内存档来源是设备读数或社区资料，编号规则解析不出来
                core = {code for code in sku["binnings"].split("+") if "cube" in code}
                self.assertEqual(set(parsed["binnings"]), core)

    def test_checks_catch_binning_mistakes(self):
        """checks.sql 里与档位有关的校验：空档位、没有归属的规格型号、同轴取值重复、重复规格、来源行号。"""

        def drop_row(path, match):
            """match 接收行字典，返回 True 表示删掉这一行。"""

            def apply(rows):
                index = next(i for i, row in enumerate(rows) if match(row))
                del rows[index]

            transform_csv(path, apply)

        def bin_of(code):
            return lambda row: row["spec_key"].startswith(code + "-")

        cases = [
            (
                "binning-unused",
                [
                    ("data/spec/binning_spec.csv", lambda path: drop_row(path, bin_of("950pr-mem84"))),
                    (
                        "data/identity/sku_binning.csv",
                        lambda path: drop_row(path, lambda row: row["binning"] == "950pr-mem84"),
                    ),
                ],
                "规格分档必须登记了规格、归属它的规格型号或指向它的编号规则位段",
            ),
            (
                "sku-without-binning",
                [
                    (
                        "data/identity/sku_binning.csv",
                        lambda path: drop_row(path, lambda row: row["sku"] == "Ascend950PR_958a"),
                    )
                ],
                "每个规格型号至少归属一个规格分档",
            ),
            (
                "binning-duplicate-value",
                [("data/spec/binning_spec.csv", lambda path: edit_csv(path, same_value))],
                "同一条规格轴上，两个档位在同一指标上的取值不能相同",
            ),
            (
                "duplicate-spec",
                [
                    (
                        "data/spec/binning_spec.csv",
                        lambda path: duplicate_row(path, lambda row: row["spec_key"] == "a2-cube20-cube-core-count"),
                    )
                ],
                "同一对象、同一指标、同一组条件下只能有一条规格",
            ),
            (
                "identity-source-line",
                [("data/identity/sku_binning.csv", lambda path: edit_csv(path, zero_line))],
                "规格型号归属、规格分档、编号规则及其位段的来源行号必须是正整数",
            ),
        ]
        for name, edits, expected in cases:
            with self.subTest(check=name):
                module = self.root / ("check-" + name)
                copy_module(module)
                for relative, edit in edits:
                    edit(module / relative)
                code, text = build(module, module / "hardware.sqlite3")
                self.assertEqual(code, 1, text)
                self.assertIn(expected, text)
                self.assertFalse((module / "hardware.sqlite3").exists())


def same_value(row):
    if row["spec_key"] == "950pr-mem112-hbm-capacity":
        row.update(value_numeric="137438953472", value_text="128GB")  # 与 128 GB 档的取值相同
        return True
    return False


def zero_line(row):
    if row["sku"] == "Ascend950PR_9579" and row["binning"] == "950pr-mem128":
        row["source_line"] = "0"
        return True
    return False


def duplicate_row(path, match):
    def apply(rows):
        index = next(i for i, row in enumerate(rows) if match(row))
        copy = dict(rows[index])
        copy["spec_key"] += "-again"
        rows.insert(index, copy)

    transform_csv(path, apply)


def transform_csv(path, apply):
    """apply 就地修改行字典列表（可以删行、插行），然后把整个文件写回去。"""
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        names, rows = reader.fieldnames, list(reader)
    apply(rows)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, names, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
