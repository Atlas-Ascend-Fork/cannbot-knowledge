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

"""Paired performance acceptance for a knowledge-query release candidate.

``sample`` replays the existing retrieval cases through two checkouts
(A = original, B = candidate) in alternating order and writes one JSONL file
per side. ``compare`` judges the paired records against a pre-declared group
list: both sides must share the corpus fingerprints and the sampling
configuration, run the same rounds, and record at least 100
samples per round and side. P50, P95, error rate, timeout rate and rejection
rate must not regress (median of the per-round B-A differences <= 0), the
successful throughput must not drop (median >= 0), and every successful sample
of a case must carry the same result digest on both sides. Missing, duplicated,
non-finite or misaligned evidence is reported as pending retest, never as a
pass. Only the declared groups are judged; records carry digests, never result
text. The retrieval code under test is not modified or imported.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import yaml

from run_retrieval import query_arguments

ROOT = Path(__file__).resolve().parents[1]
QUERY = Path(".agents/skills/knowledge-query/scripts/knowledge_query.py")
CASES = ROOT / "evals/retrieval_cases.yaml"
SCHEMA = "paired-acceptance.v1"
SIDES = ("A", "B")
DOWN_METRICS = ("p50_ms", "p95_ms", "error_rate", "timeout_rate", "reject_rate")
UP_METRICS = ("success_throughput",)
STATUS_TEXT = {"pass": "通过", "fail": "不通过", "pending": "待复测"}
RULE_TEXT = {
    **dict.fromkeys(DOWN_METRICS, "B-A 差值中位数 <= 0"),
    "success_throughput": "B-A 差值中位数 >= 0",
}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_groups(path: Path) -> tuple[dict[str, list[str]], str]:
    """Read the pre-declared group list, ``groups: {id: [case ids]}``."""
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, dict) or not groups:
        raise ValueError("group list must declare a nonempty groups mapping")
    for group, ids in groups.items():
        if (
            not isinstance(group, str)
            or not group
            or not isinstance(ids, list)
            or not ids
            or any(not isinstance(item, str) or not item for item in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError(f"group {group!r} must map to a nonempty list of case ids")
    return groups, sha256_text(raw)


def resolve_cases(groups: dict[str, list[str]], path: Path) -> tuple[dict[str, list[dict]], str]:
    """Bind group case ids to the retrieval cases; negative cases are no workload."""
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list):
        raise ValueError("retrieval case file must contain a cases list")
    by_id: dict[str, dict] = {}
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"]:
            raise ValueError("retrieval cases require nonempty string ids")
        if case["id"] in by_id:
            raise ValueError("duplicate case id")
        by_id[case["id"]] = case
    resolved = {}
    for group, ids in groups.items():
        unknown = [item for item in ids if item not in by_id or by_id[item].get("expected_error")]
        if unknown:
            raise ValueError(f"group {group!r} references unknown or expected-error cases: {unknown}")
        resolved[group] = [by_id[item] for item in ids]
    return resolved, sha256_text(raw)


def corpus_of(index: dict[str, Any]) -> str:
    return f"{index['content_fingerprint']}:{index['governance_fingerprint']}"


def query_once(root: Path, case: dict, timeout_s: float) -> dict[str, Any]:
    """Run one search through the checkout's own CLI; keep a digest, not the text."""
    command = [sys.executable, str(root / QUERY), "--knowledge-root", str(root), *query_arguments(case)]
    record = {"ok": False, "error_kind": "cli_error", "summary": None}
    started = time.perf_counter()
    try:
        completed = subprocess.run(command, check=False, text=True, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        record["error_kind"] = "subprocess_timeout"
        return record
    finally:
        record["latency_ms"] = (time.perf_counter() - started) * 1000
    if completed.returncode == 0:
        try:
            payload = json.loads(completed.stdout)
            index = payload["index"]
            if len(payload["hits"]) != payload["count"]:
                raise ValueError
            for key in ("hits", "results"):
                for hit in payload[key]:
                    hit.pop("local_path", None)
            for key in ("built_repository_state", "query_repository_state"):
                index.pop(key, None)
            digest = sha256_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False))
            record.update(ok=True, error_kind=None, summary=digest, index=index)
        except (AttributeError, ValueError, KeyError, TypeError):
            pass
    return record


def sample(
    a_root: Path,
    b_root: Path,
    groups: dict[str, list[dict]],
    *,
    rounds: int,
    samples: int,
    timeout_s: float,
    config: dict[str, Any],
) -> dict[str, tuple[dict[str, Any], list[dict[str, Any]]]]:
    """Return ``{side: (header, records)}`` from alternating A/B CLI calls."""
    roots = {"A": a_root, "B": b_root}
    corpus: dict[str, str] = {}
    index: dict[str, dict[str, Any]] = {}
    records: dict[str, list[dict[str, Any]]] = {side: [] for side in SIDES}
    first_case = next(iter(groups.values()))[0]
    for side in SIDES:
        warm = query_once(roots[side], first_case, timeout_s)
        if not warm["ok"]:
            raise ValueError(
                f"side {side}: warm-up query failed ({warm['error_kind']}); "
                "prepare the index first"
            )
        corpus[side], index[side] = corpus_of(warm["index"]), warm["index"]
    for round_number in range(1, rounds + 1):
        for group, cases in groups.items():
            # Alternate complete blocks. No calls to the other side during a timed round.
            for side in SIDES if round_number % 2 else SIDES[::-1]:
                rows = []
                start = time.perf_counter()
                for seq in range(samples):
                    case = cases[seq % len(cases)]
                    result = query_once(roots[side], case, timeout_s)
                    if result["ok"] and result.pop("index") != index[side]:
                        raise ValueError(f"side {side}: corpus changed during sampling")
                    rows.append(dict(result, record="sample", group=group, round=round_number,
                                     seq=seq, case=case["id"]))
                elapsed_ms = (time.perf_counter() - start) * 1000
                records[side].extend(dict(row, elapsed_ms=elapsed_ms) for row in rows)
    run_id = uuid.uuid4().hex
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return {
        side: (
            {
                "record": "header",
                "schema": SCHEMA,
                "side": side,
                "created": created,
                "run_id": run_id,
                "corpus": corpus[side],
                "index": index[side],
                "config": config,
            },
            records[side],
        )
        for side in SIDES
    }


def load_side(path: Path, side: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read one side's JSONL: a header line followed by sample records."""
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        header, *samples = [json.loads(line) for line in lines]
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    except ValueError as exc:
        raise ValueError(f"{path}: malformed JSONL: {exc}") from exc
    if (
        not isinstance(header, dict)
        or header.get("schema") != SCHEMA
        or not header.get("run_id")
        or header.get("record") != "header"
        or header.get("side") != side
        or not isinstance(header.get("corpus"), str)
        or not re.fullmatch("[0-9a-f]{64}:[0-9a-f]{64}", header["corpus"])
        or not isinstance(header.get("index"), dict)
        or header["corpus"] != corpus_of(header["index"])
        or not isinstance(header.get("config"), dict)
    ):
        raise ValueError(f"{path}: first line must be a header record for side {side}")
    return header, samples


def group_rounds(samples: list[dict[str, Any]], group: str, problems: list[str]) -> dict[int, dict[int, dict]]:
    """Index one side's records of a group as ``{round: {seq: record}}``."""
    rounds: dict[int, dict[int, dict]] = {}
    for record in samples:
        if not isinstance(record, dict) or record.get("group") != group:
            continue
        round_number, seq = record.get("round"), record.get("seq")
        if type(round_number) is not int or type(seq) is not int or round_number < 1 or seq < 0:
            problems.append("记录的 round/seq 非法")
        elif seq in rounds.setdefault(round_number, {}):
            problems.append(f"第 {round_number} 轮存在重复样本")
        else:
            rounds[round_number][seq] = record
    return rounds


def record_problem(record: dict[str, Any]) -> str | None:
    ok, latency, kind, summary = (record.get(key) for key in ("ok", "latency_ms", "error_kind", "summary"))
    elapsed = record.get("elapsed_ms")
    if (record.get("record") != "sample" or "error_kind" not in record
            or type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed <= 0):
        return "轮次用时或记录类型无效"
    if not isinstance(record.get("case"), str) or not record["case"]:
        return "记录缺少 case"
    if not isinstance(ok, bool):
        return "记录的 ok 非布尔值"
    if isinstance(latency, bool) or not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency <= 0 or latency > elapsed:
        return "记录的 latency_ms 不是非负有限数"
    if ok:
        if kind is not None or not isinstance(summary, str) or not re.fullmatch("[0-9a-f]{64}", summary):
            return "成功记录缺少结果摘要"
    elif not isinstance(kind, str) or not kind:
        return "失败记录缺少 error_kind"
    return None


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile, the same definition as mcp-server/analyze_logs.py."""
    ordered = sorted(values)
    return ordered[min(len(ordered), max(1, math.ceil(fraction * len(ordered)))) - 1]


def round_metrics(records: dict[int, dict[str, Any]]) -> dict[str, float]:
    latencies = [record["latency_ms"] for record in records.values()]
    kinds = [record["error_kind"] or "" for record in records.values()]
    total = records[0]["elapsed_ms"]
    return {
        "p50_ms": percentile(latencies, 0.5),
        "p95_ms": percentile(latencies, 0.95),
        "error_rate": sum(bool(kind) and not kind.endswith(("_timeout", "_overload")) for kind in kinds) / len(kinds),
        "timeout_rate": sum(kind.endswith("_timeout") for kind in kinds) / len(kinds),
        "reject_rate": sum(kind.endswith("_overload") for kind in kinds) / len(kinds),
        "success_throughput": (
            sum(record["ok"] for record in records.values()) / (total / 1000) if total > 0 else math.nan
        ),
    }


def judge(
    groups: dict[str, list[str]],
    groups_sha256: str,
    cases_sha256: str,
    header_a: dict[str, Any],
    samples_a: list[dict[str, Any]],
    header_b: dict[str, Any],
    samples_b: list[dict[str, Any]],
) -> dict[str, Any]:
    pairing = []
    plan = header_a["config"]
    if header_a["corpus"] != header_b["corpus"] or header_a["run_id"] != header_b["run_id"]:
        pairing.append("两侧语料或批次不一致")
    if (plan != header_b["config"] or plan.get("groups") != groups or plan.get("groups_sha256") != groups_sha256
            or plan.get("cases_sha256") != cases_sha256
            or type(plan.get("timeout_s")) not in (int, float) or not math.isfinite(plan["timeout_s"])
            or plan["timeout_s"] <= 0 or not plan.get("workload")):
        pairing.append("采样计划与声明不一致或信息不完整")
    n_rounds, n_samples = plan.get("rounds"), plan.get("samples")
    if type(n_rounds) is not int or type(n_samples) is not int or n_rounds < 3 or n_samples < 100:
        pairing.append("至少需要 3 轮，每轮每组每侧至少 100 个样本")
    declared = set(groups)
    ignored = sum(
        1
        for samples in (samples_a, samples_b)
        for record in samples
        if not isinstance(record, dict) or record.get("group") not in declared
    )
    entries = []
    if ignored:
        pairing.append("存在未声明分组或无效记录")
    for group, case_ids in groups.items():
        problems = list(pairing)
        rounds_a = group_rounds(samples_a, group, problems)
        rounds_b = group_rounds(samples_b, group, problems)
        common = sorted(set(rounds_a) & set(rounds_b))
        if (len(common) != n_rounds or common != list(range(1, len(common) + 1))
                or set(rounds_a) != set(rounds_b)):
            problems.append("轮次不符合采样计划")
        mismatches = set()
        seen: dict[str, str] = {}
        for round_number in common:
            a, b = rounds_a[round_number], rounds_b[round_number]
            if (len(a) != n_samples or len(a) < len(case_ids) or set(a) != set(b)
                    or sorted(a) != list(range(len(a)))):
                problems.append(f"第 {round_number} 轮样本编号、数量或用例覆盖不完整")
                continue
            for seq, left in a.items():
                right = b[seq]
                case = case_ids[seq % len(case_ids)]
                if any(record_problem(row) or row.get("case") != case for row in (left, right)):
                    problems.append(f"第 {round_number} 轮样本内容或用例顺序错误")
                elif left["elapsed_ms"] != a[0]["elapsed_ms"] or right["elapsed_ms"] != b[0]["elapsed_ms"]:
                    problems.append(f"第 {round_number} 轮计时不一致")
                elif not left["ok"]:
                    problems.append(f"第 {round_number} 轮基线缺少成功样本")
                elif not right["ok"] or left["summary"] != right["summary"]:
                    mismatches.add(case)
                elif seen.setdefault(case, left["summary"]) != left["summary"]:
                    mismatches.add(case)
        if not problems and plan["workload"] == "cli-serial":
            # The round clock encloses every call, including failed requests.
            for side, rounds in (("A", rounds_a), ("B", rounds_b)):
                for round_number, records in rounds.items():
                    elapsed = records[0]["elapsed_ms"]
                    latency_sum = sum(row["latency_ms"] for row in records.values())
                    if elapsed < latency_sum and not math.isclose(elapsed, latency_sum, rel_tol=1e-9):
                        problems.append(f"{side} 侧第 {round_number} 轮总耗时小于串行请求耗时之和")
        entry: dict[str, Any] = {"group": group, "status": "pass", "problems": [],
                                 "summary_mismatch": sorted(mismatches), "metrics": {}}
        if not problems:
            per_side = {
                side: {round_number: round_metrics(rounds[round_number]) for round_number in common}
                for side, rounds in (("A", rounds_a), ("B", rounds_b))
            }
            for metric in DOWN_METRICS + UP_METRICS:
                a_values = [per_side["A"][round_number][metric] for round_number in common]
                b_values = [per_side["B"][round_number][metric] for round_number in common]
                diffs = [b - a for a, b in zip(a_values, b_values)]
                if not all(math.isfinite(value) for value in a_values + b_values):
                    problems.append(f"指标 {metric} 不是有限数")
                    continue
                diff_median = statistics.median(diffs)
                entry["metrics"][metric] = {
                    "a_rounds": a_values, "b_rounds": b_values,
                    "a_median": statistics.median(a_values),
                    "b_median": statistics.median(b_values),
                    "diff_median": diff_median,
                    "pass": diff_median >= 0 if metric in UP_METRICS else diff_median <= 0,
                }
        if problems:
            entry["status"], entry["problems"] = "pending", sorted(set(problems))
        elif entry["summary_mismatch"] or not all(item["pass"] for item in entry["metrics"].values()):
            entry["status"] = "fail"
        entries.append(entry)
    statuses = [entry["status"] for entry in entries]
    overall = "fail" if "fail" in statuses else "pending" if "pending" in statuses else "pass"
    return {
        "schema": SCHEMA,
        "overall": overall,
        "corpus": {"A": header_a["corpus"], "B": header_b["corpus"]},
        "config": {"A": header_a["config"], "B": header_b["config"]},
        "index": {"A": header_a.get("index"), "B": header_b.get("index")},
        "ignored_samples": ignored,
        "groups": entries,
    }


def render(report: dict[str, Any]) -> str:
    lines = [f"配对性能验收：{STATUS_TEXT[report['overall']]}"]
    for side in SIDES:
        lines.append(f"语料 {side}：{report['corpus'][side]}")
        lines.append(f"配置 {side}：{json.dumps(report['config'][side], ensure_ascii=False, sort_keys=True)}")
    for entry in report["groups"]:
        lines.append(f"分组 {entry['group']}：{STATUS_TEXT[entry['status']]}")
        lines.extend(f"  - {problem}" for problem in entry["problems"])
        if entry["summary_mismatch"]:
            lines.append(f"  - 结果摘要不一致的用例：{', '.join(entry['summary_mismatch'])}")
        for metric, values in entry["metrics"].items():
            verdict = "通过" if values["pass"] else "不通过"
            lines.append(
                f"  {metric}：A 中位 {values['a_median']:.4g}，B 中位 {values['b_median']:.4g}，"
                f"B-A 差值中位 {values['diff_median']:+.4g}（要求 {RULE_TEXT[metric]}）{verdict}"
            )
    verified = [entry["group"] for entry in report["groups"] if entry["status"] == "pass"]
    unverified = [f"{entry['group']}（{STATUS_TEXT[entry['status']]}）" for entry in report["groups"] if entry["status"] != "pass"]
    lines.append(f"已验证分组：{', '.join(verified) or '无'}")
    lines.append(f"未测或待复测分组：{', '.join(unverified) or '无'}")
    lines.append(f"分组未声明、未判定的记录数：{report['ignored_samples']}")
    return "\n".join(lines)


def run_sample(args: argparse.Namespace) -> int:
    groups, groups_sha256 = read_groups(args.groups)
    resolved, cases_sha256 = resolve_cases(groups, args.cases)
    if args.a_root.resolve() == args.b_root.resolve():
        raise ValueError("A and B must be distinct checkouts")
    if args.rounds < 1 or args.samples < 1 or not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("--rounds, --samples and --timeout must be positive")
    config = {
        "workload": "cli-serial",
        "rounds": args.rounds,
        "samples": args.samples,
        "warmup": 1,
        "timeout_s": args.timeout,
        "cases_sha256": cases_sha256,
        "groups_sha256": groups_sha256,
        "groups": groups,
    }
    args.out_dir.mkdir(parents=True, exist_ok=False)
    sides = sample(
        args.a_root, args.b_root, resolved, rounds=args.rounds, samples=args.samples, timeout_s=args.timeout, config=config
    )
    for side, (header, records) in sides.items():
        with (args.out_dir / f"{side}.jsonl").open("w", encoding="utf-8") as stream:
            for record in (header, *records):
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(
        f"SAMPLED rounds={args.rounds} samples={args.samples} groups={len(resolved)} "
        f"records_per_side={len(sides['A'][1])} out_dir={args.out_dir}"
    )
    return 0


def run_compare(args: argparse.Namespace) -> int:
    groups, digest = read_groups(args.groups)
    _, cases_sha256 = resolve_cases(groups, args.cases)
    header_a, samples_a = load_side(args.a, "A")
    header_b, samples_b = load_side(args.b, "B")
    report = judge(groups, digest, cases_sha256, header_a, samples_a, header_b, samples_b)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render(report))
    return 0 if report["overall"] == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sampler = commands.add_parser("sample", help="Replay the retrieval cases through checkouts A and B.")
    sampler.add_argument("--groups", type=Path, required=True, help="Declared group list: groups: {id: [case ids]}.")
    sampler.add_argument("--cases", type=Path, default=CASES, help="Retrieval case file shared by both sides.")
    sampler.add_argument("--a-root", type=Path, required=True, help="Original checkout (its own CLI and index).")
    sampler.add_argument("--b-root", type=Path, required=True, help="Candidate checkout (its own CLI and index).")
    sampler.add_argument("--out-dir", type=Path, required=True, help="Writes A.jsonl and B.jsonl here.")
    sampler.add_argument("--rounds", type=int, default=3)
    sampler.add_argument("--samples", type=int, default=100, help="Samples per round, group and side.")
    sampler.add_argument("--timeout", type=float, default=30.0, help="Per-call CLI timeout in seconds.")
    comparison = commands.add_parser("compare", help="Judge paired A/B records against the group list.")
    comparison.add_argument("--groups", type=Path, required=True, help="The same declared group list used for sampling.")
    comparison.add_argument("--cases", type=Path, default=CASES, help="Frozen cases used for both sides.")
    comparison.add_argument("--a", type=Path, required=True, help="Side A records (original).")
    comparison.add_argument("--b", type=Path, required=True, help="Side B records (candidate).")
    comparison.add_argument("--json", action="store_true", help="Print the machine-readable report.")
    args = parser.parse_args(argv)
    try:
        return run_sample(args) if args.command == "sample" else run_compare(args)
    except (OSError, KeyError, TypeError, OverflowError, ValueError, yaml.YAMLError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"overall": "pending", "error": type(exc).__name__}))
        else:
            print(f"待复测，输入或采样无效 ({type(exc).__name__})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
