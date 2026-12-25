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

"""Admission & integrity gate for ``knowledge/common/hardware_bundle/`` (stdlib only).

Enforces:
  1. Bundle manifest completeness (``bundle.json``) & contract version (``facts.v1``).
  2. Role isolation: only ``query`` atomic skills allowed inside cannbot-knowledge.
  3. Full Skill admission via shared ``../skill-spec.json`` (naming, frontmatter,
     ``## 交接契约``, ``## 独立验收``, link resolution, zero cross-skill calls, zero workflow coupling).
  4. Zero derived SQLite/cache files committed in Git.
  5. Live isolated temp-cache build + checks.sql + read-only query smoke check (discover + specs + throughput + dtype).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True

BUNDLE_DIR = Path(__file__).resolve().parent
SPEC_PATH = BUNDLE_DIR.parent / "skill-spec.json"
BUNDLE_MANIFEST_PATH = BUNDLE_DIR / "bundle.json"

LINK_RE = re.compile(r"!?\[[^\]]*\]\((<[^>]+>|[^)\s]+)(?:\s+['\"].*?['\"])?\)")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+)(.*?)(\1)")
BLOCK_SCALAR = {">", ">-", ">+", "|", "|-", "|+"}


def load_spec() -> tuple[dict, str]:
    raw = SPEC_PATH.read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def parse_frontmatter(path: Path, issues: list[str]) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        issues.append(f"[Frontmatter] {path.relative_to(BUNDLE_DIR)}: missing opening '---'")
        return {}
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        issues.append(f"[Frontmatter] {path.relative_to(BUNDLE_DIR)}: missing closing '---'")
        return {}
    fields: dict[str, list[str]] = {}
    order: list[str] = []
    key = None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace():
            if key is not None:
                fields[key].append(line.strip())
            continue
        m = re.match(r"([A-Za-z0-9_-]+):[ \t]*(.*)$", line)
        if not m:
            issues.append(f"[Frontmatter] {path.relative_to(BUNDLE_DIR)}: invalid line {line!r}")
            continue
        key, val = m.group(1), m.group(2).strip()
        if key in fields:
            issues.append(f"[Frontmatter] {path.relative_to(BUNDLE_DIR)}: duplicate key {key!r}")
            continue
        fields[key] = [] if val in BLOCK_SCALAR else [val]
        order.append(key)
    out: dict[str, str] = {}
    for k in order:
        v = " ".join(p for p in fields[k] if p).strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1].strip()
        if v:
            out[k] = v
    return out


def check_naming(name: str, category: str, spec: dict, issues: list[str]) -> None:
    naming = spec["naming"]
    if not re.fullmatch(naming["id_regex"], name):
        issues.append(f"[Naming] {name}: fails identifier regex {naming['id_regex']}")
        return
    prefix = naming["prefix_template"].format(category=category)
    if not name.startswith(prefix):
        issues.append(f"[Naming] {name}: must start with {prefix!r}")
        return
    segments = name[len(prefix) :].split("-")
    verbs = set(naming["allowed_verbs"])
    preps = set(naming["forbidden_prepositions"])
    stops = set(naming["forbidden_stopwords"])
    if not segments or segments[0] not in verbs:
        issues.append(
            f"[Naming] {name}: first segment after {prefix!r} must be an allowed verb (got {segments[0] if segments else ''!r})"
        )
    if len(segments) < naming["min_segments_after_category"]:
        issues.append(f"[Naming] {name}: must contain verb + object (>= {naming['min_segments_after_category']} segments)")
    for seg in segments:
        if seg in preps:
            issues.append(f"[Naming] {name}: forbidden preposition {seg!r}")
        elif seg in stops:
            issues.append(f"[Naming] {name}: forbidden stopword {seg!r}")


def _specified(val: str, placeholders: set[str]) -> bool:
    t = val.strip(" \t`。.")
    return t.casefold() not in placeholders and any(c.isalnum() for c in t)


def check_skill_sections_and_links(skill_dir: Path, spec: dict, issues: list[str]) -> None:
    skill_md = skill_dir / "SKILL.md"
    rel_label = skill_md.relative_to(BUNDLE_DIR).as_posix()
    sec = spec["sections"]
    placeholders = set(sec["forbidden_placeholders"])
    handoff_keys = sec["handoff_keys"]
    accept_keys = sec["acceptance_keys"]
    forbidden_wf = spec["coupling"]["forbidden_workflow_patterns"]

    fence = None
    active = None
    h_count = 0
    a_count = 0
    seen_h: set[str] = set()
    seen_a: set[str] = set()

    for idx, line in enumerate(skill_md.read_text(encoding="utf-8").splitlines(), 1):
        m_fence = FENCE_RE.match(line)
        if m_fence:
            tok = m_fence.group(1)
            if fence is None:
                fence = tok[0]
            elif tok[0] == fence:
                fence = None
            continue
        if fence is not None:
            continue

        if re.match(r"^#{1,6}(?:\s|$)", line):
            h = line.rstrip()
            if h == sec["handoff_heading"]:
                active = "handoff"
                h_count += 1
            elif h == sec["acceptance_heading"]:
                active = "accept"
                a_count += 1
            else:
                active = None
            continue

        if "](" in line:
            prose = INLINE_CODE_RE.sub(lambda m: "x" * len(m[0]), line)
            for match in LINK_RE.finditer(prose):
                url = urlsplit(match[1].removeprefix("<").removesuffix(">"))
                target_raw = unquote(url.path)
                if url.scheme == "skill":
                    issues.append(f"[Topology] {rel_label}:{idx}: atomic query skill must not call {match[1]}")
                elif not url.scheme and not url.netloc and target_raw:
                    resolved = (skill_md.parent / target_raw).resolve()
                    if not resolved.is_relative_to(skill_dir.resolve()):
                        issues.append(
                            f"[Topology] {rel_label}:{idx}: cross-package link {target_raw} forbidden in atomic query skill"
                        )
                    elif not resolved.exists():
                        issues.append(f"[Links] {rel_label}:{idx}: broken local link {target_raw}")

        if not active or not line.startswith("- "):
            continue
        parts = line[2:].split(maxsplit=1)
        if not parts:
            continue
        key, val = parts[0], (parts[1].strip() if len(parts) == 2 else "")
        if active == "handoff" and key in handoff_keys:
            if key in seen_h:
                issues.append(f"[Contract] {rel_label}:{idx}: duplicate handoff key {key}")
            seen_h.add(key)
            if not _specified(val, placeholders):
                issues.append(f"[Contract] {rel_label}:{idx}: invalid/placeholder value for {key}")
            elif key in ("输入字段", "输出字段"):
                seen_fields: set[str] = set()
                for item in val.split("、"):
                    fm = re.fullmatch(r"([^（）]+)（([^（）]+)）", item.strip())
                    if not fm or not all(_specified(p, placeholders) for p in fm.groups()):
                        issues.append(f"[Contract] {rel_label}:{idx}: {key} must use '字段名（说明）' separated by '、'")
                        break
                    fname = fm[1].strip()
                    if fname in seen_fields:
                        issues.append(f"[Contract] {rel_label}:{idx}: duplicate field {fname} in {key}")
                    seen_fields.add(fname)
            elif key == "契约版本":
                bm = re.fullmatch(r"随来源（([^（）]+)）", val)
                if not (bm and _specified(bm[1], placeholders)) and not re.fullmatch(r"[vV]?\d+(?:[._-][A-Za-z0-9]+)*", val):
                    issues.append(f"[Contract] {rel_label}:{idx}: invalid 契约版本 {val!r}")
        elif active == "accept" and key in accept_keys:
            if key in seen_a:
                issues.append(f"[Acceptance] {rel_label}:{idx}: duplicate key {key}")
            seen_a.add(key)
            if not _specified(val, placeholders):
                issues.append(f"[Acceptance] {rel_label}:{idx}: invalid value for {key}")

    if h_count != 1:
        issues.append(f"[Contract] {rel_label}: expected exactly 1 '{sec['handoff_heading']}', found {h_count}")
    else:
        for k in handoff_keys:
            if k not in seen_h:
                issues.append(f"[Contract] {rel_label}: missing handoff key {k}")
    if a_count != 1:
        issues.append(f"[Acceptance] {rel_label}: expected exactly 1 '{sec['acceptance_heading']}', found {a_count}")
    else:
        for k in accept_keys:
            if k not in seen_a:
                issues.append(f"[Acceptance] {rel_label}: missing acceptance key {k}")

    for fpath in sorted(skill_dir.rglob("*")):
        if not fpath.is_file() or "__pycache__" in fpath.parts or fpath.suffix.lower() not in {".md", ".py", ".sh"}:
            continue
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        for pat in forbidden_wf:
            if pat in text:
                issues.append(f"[Coupling] {fpath.relative_to(BUNDLE_DIR)}: forbidden workflow coupling {pat!r}")


def check_no_derived_artifacts(spec: dict, issues: list[str]) -> None:
    forbidden_suffixes = set(spec["coupling"]["forbidden_committed_suffixes"])
    forbidden_names = set(spec["coupling"]["forbidden_committed_filenames"])
    for path in sorted(BUNDLE_DIR.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix.lower() in forbidden_suffixes or path.name in forbidden_names:
            issues.append(f"[DerivedArtifact] {path.relative_to(BUNDLE_DIR)}: derived cache must not be committed to Git")


CACHE_NAMESPACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
EXPECTED_MANIFEST = {
    "schema_version": 1,
    "bundle_id": "common-hardware",
    "provider_id": "cannbot-knowledge",
    "role": "hardware_facts_bundle",
    "contract_version": "facts.v1",
    "subpath": "knowledge/common/hardware_bundle",
    "cache_namespace": "hardware",
}
REQUIRED_STRING_FIELDS = (
    "bundle_id",
    "provider_id",
    "role",
    "contract_version",
    "repository",
    "subpath",
    "license",
    "description",
    "cache_namespace",
)


def _validate_build_cache_commands(bundle: dict, issues: list[str], *, prefix: str = "[Manifest]") -> list[list[str]]:
    raw_cmds = bundle.get("build_cache")
    if not isinstance(raw_cmds, list) or not raw_cmds:
        issues.append(f"{prefix} build_cache must be a non-empty list of bundle-local Python commands")
        return []
    bundle_root = BUNDLE_DIR.resolve()
    validated: list[list[str]] = []
    for idx, raw_cmd in enumerate(raw_cmds):
        if not isinstance(raw_cmd, list) or len(raw_cmd) < 2 or not all(isinstance(p, str) and p.strip() for p in raw_cmd):
            issues.append(f"{prefix} build_cache[{idx}] must be a list of non-empty strings starting with 'python3 <script.py>'")
            continue
        if raw_cmd[0] != "python3":
            issues.append(f"{prefix} build_cache[{idx}] must invoke 'python3' directly (got {raw_cmd[0]!r})")
            continue
        script_arg = raw_cmd[1]
        if script_arg.startswith("-") or Path(script_arg).is_absolute():
            issues.append(f"{prefix} build_cache[{idx}] script must be a bundle-local relative .py path (got {script_arg!r})")
            continue
        resolved = (bundle_root / script_arg).resolve()
        if not resolved.is_relative_to(bundle_root) or resolved.suffix.lower() != ".py" or not resolved.is_file():
            issues.append(f"{prefix} build_cache[{idx}] script must resolve to an existing .py file inside bundle: {script_arg!r}")
            continue
        validated.append(list(raw_cmd))
    return validated


def validate_manifest(bundle: object, spec: dict, issues: list[str]) -> list[list[str]]:
    if not isinstance(bundle, dict):
        issues.append("[Manifest] bundle.json must be a JSON object")
        return []
    for field in REQUIRED_STRING_FIELDS:
        val = bundle.get(field)
        if not isinstance(val, str) or not val.strip():
            issues.append(f"[Manifest] missing or empty required string field {field!r}")
    sv = bundle.get("schema_version")
    if isinstance(sv, bool) or sv != EXPECTED_MANIFEST["schema_version"]:
        issues.append(f"[Manifest] schema_version={sv!r}, expected {EXPECTED_MANIFEST['schema_version']!r}")
    for key, expected in EXPECTED_MANIFEST.items():
        if key == "schema_version":
            continue
        actual = bundle.get(key)
        if actual != expected:
            issues.append(f"[Manifest] {key}={actual!r}, expected {expected!r}")
    ns = bundle.get("cache_namespace")
    if isinstance(ns, str) and not CACHE_NAMESPACE_RE.fullmatch(ns):
        issues.append(f"[Manifest] invalid cache_namespace {ns!r}")

    validated_cmds = _validate_build_cache_commands(bundle, issues, prefix="[Manifest]")

    allowed_cats = set(spec["coupling"]["allowed_knowledge_bundle_skill_categories"])
    declared_skills = bundle.get("skills")
    if not isinstance(declared_skills, dict) or not declared_skills:
        issues.append("[Manifest] skills must be a non-empty mapping")
    else:
        skills_root = (BUNDLE_DIR / "skills").resolve()
        for skill_id, meta in sorted(declared_skills.items()):
            if not isinstance(meta, dict):
                issues.append(f"[Manifest] skills[{skill_id!r}] must be an object")
                continue
            if meta.get("category") not in allowed_cats:
                issues.append(f"[Manifest] skills[{skill_id!r}].category={meta.get('category')!r} not in {sorted(allowed_cats)}")
            if meta.get("module") != "hardware":
                issues.append(f"[Manifest] skills[{skill_id!r}].module={meta.get('module')!r}, expected 'hardware'")
            if meta.get("contract_version") != EXPECTED_MANIFEST["contract_version"]:
                issues.append(
                    f"[Manifest] skills[{skill_id!r}].contract_version={meta.get('contract_version')!r}, "
                    f"expected {EXPECTED_MANIFEST['contract_version']!r}"
                )
            rel_path = meta.get("path")
            expected_rel = f"skills/{skill_id}"
            if not isinstance(rel_path, str) or not rel_path.strip() or Path(rel_path).is_absolute():
                issues.append(f"[Manifest] skills[{skill_id!r}].path must be a relative path (got {rel_path!r})")
                continue
            resolved = (BUNDLE_DIR / rel_path).resolve()
            if not resolved.is_relative_to(skills_root) or rel_path != expected_rel:
                issues.append(
                    f"[Manifest] skills[{skill_id!r}].path={rel_path!r} must resolve inside skills/ as {expected_rel!r}"
                )
            elif not (resolved / "SKILL.md").is_file():
                issues.append(f"[Manifest] skills[{skill_id!r}].path missing SKILL.md: {rel_path!r}")
    return validated_cmds


def check_view_count_docs(issues: list[str]) -> int:
    schema_sql = (BUNDLE_DIR / "schema.sql").read_text(encoding="utf-8")
    actual_views = len(re.findall(r"(?m)^CREATE VIEW\b", schema_sql))
    doc_paths = [
        BUNDLE_DIR / "bundle.json",
        BUNDLE_DIR / "docs" / "design.md",
        BUNDLE_DIR / "docs" / "deployment.md",
        BUNDLE_DIR / "skills" / "asc-harness-query-find-hardware-facts" / "SKILL.md",
    ]
    view_re = re.compile(r"(\d+)\s*(?:个只读视图|个视图|视图)")
    for path in doc_paths:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for match in view_re.finditer(text):
            claimed = int(match.group(1))
            if claimed != actual_views:
                issues.append(
                    f"[Docs] {path.relative_to(BUNDLE_DIR)}: declares {claimed} views, but schema.sql defines {actual_views}"
                )
    return actual_views


def run_live_smoke(bundle: dict, issues: list[str]) -> dict:
    smoke_issues: list[str] = []
    valid_cmds = _validate_build_cache_commands(bundle, smoke_issues, prefix="[BuildSmoke]")
    if smoke_issues or not valid_cmds:
        issues.extend(smoke_issues or ["[BuildSmoke] bundle.json declares no valid build_cache command"])
        return {"ok": False}

    with tempfile.TemporaryDirectory(prefix="ck-hw-bundle-") as tmp:
        cache_dir = Path(tmp).resolve() / "cache"
        fake_ws = Path(tmp).resolve() / "ws"
        fake_ws.mkdir(parents=True)
        env = dict(
            os.environ,
            ASC_HARNESS_CACHE_DIR=str(cache_dir),
            ASC_WORKSPACE=str(fake_ws),
            PYTHONDONTWRITEBYTECODE="1",
        )
        built = []
        for raw_cmd in valid_cmds:
            cmd = [sys.executable if p == "python3" else p for p in raw_cmd]
            proc = subprocess.run(cmd, cwd=str(BUNDLE_DIR), env=env, capture_output=True, text=True)
            if proc.returncode != 0:
                issues.append(f"[BuildSmoke] failed: {' '.join(cmd)} -> {proc.stderr[-300:]}")
                return {"ok": False}
            built.append(" ".join(raw_cmd))

        hw_ns = str(bundle.get("cache_namespace") or "hardware")
        sqlite_files = sorted((cache_dir / hw_ns).glob("hardware-*.sqlite3"))
        if not sqlite_files:
            issues.append(f"[BuildSmoke] build_cache produced no hardware-*.sqlite3 under {cache_dir / hw_ns}")
            return {"ok": False, "caches_built": built}
        sqlite_header = sqlite_files[0].read_bytes()[:16]
        if sqlite_header != b"SQLite format 3\x00":
            issues.append(f"[BuildSmoke] generated file is not a valid SQLite database: {sqlite_files[0].name}")
            return {"ok": False, "caches_built": built}

        hw_script = BUNDLE_DIR / "skills/asc-harness-query-find-hardware-facts/scripts/hardware_query.py"
        p_disc = subprocess.run(
            [sys.executable, str(hw_script), "discover", "--format", "json"],
            cwd=str(fake_ws),
            env=env,
            capture_output=True,
            text=True,
        )
        if p_disc.returncode != 0:
            issues.append(f"[QuerySmoke] hardware_query discover failed: {p_disc.stderr[-200:]}")
        else:
            d_hw = json.loads(p_disc.stdout)
            if not d_hw.get("ok") or d_hw.get("command") != "hardware discover":
                issues.append("[QuerySmoke] hardware_query discover returned unexpected contract")

        p_tp = subprocess.run(
            [sys.executable, str(hw_script), "throughput", "--arch", "3510", "--op", "exp", "--format", "json"],
            cwd=str(fake_ws),
            env=env,
            capture_output=True,
            text=True,
        )
        tp_count = 0
        if p_tp.returncode != 0:
            issues.append(f"[QuerySmoke] hardware_query throughput failed: {p_tp.stderr[-200:]}")
        else:
            d_tp = json.loads(p_tp.stdout)
            tp_count = (d_tp.get("data") or {}).get("count", 0)
            if not d_tp.get("ok") or tp_count < 1:
                issues.append("[QuerySmoke] hardware_query throughput returned empty results")

        p_dt = subprocess.run(
            [sys.executable, str(hw_script), "dtype", "--arch", "3510", "--unit", "CUBE", "--format", "json"],
            cwd=str(fake_ws),
            env=env,
            capture_output=True,
            text=True,
        )
        if p_dt.returncode != 0 or ((json.loads(p_dt.stdout).get("data") or {}).get("count", 0) < 1):
            issues.append(f"[QuerySmoke] hardware_query dtype failed: {p_dt.stderr[-200:]}")

        return {
            "ok": len(issues) == 0,
            "caches_built": built,
            "sqlite_artifacts": [p.name for p in sqlite_files],
            "throughput_exp_hits": tp_count,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    issues: list[str] = []
    if (BUNDLE_DIR / "skill-spec.json").exists():
        issues.append("[Structure] duplicate skill-spec.json inside hardware_bundle/; use shared ../skill-spec.json")
    spec, spec_sha = load_spec()
    try:
        bundle = json.loads(BUNDLE_MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        bundle = {}
        issues.append(f"[Manifest] failed to load bundle.json: {exc}")

    manifest_issue_start = len(issues)
    validate_manifest(bundle, spec, issues)
    manifest_ok = len(issues) == manifest_issue_start

    allowed_cats = set(spec["coupling"]["allowed_knowledge_bundle_skill_categories"])
    skills_dir = BUNDLE_DIR / "skills"
    declared_skills = bundle.get("skills") if isinstance(bundle, dict) and isinstance(bundle.get("skills"), dict) else {}
    actual_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir() and not p.name.startswith("."))

    actual_names = {p.name for p in actual_dirs}
    if actual_names != set(declared_skills.keys()):
        issues.append(f"[Bundle] skills/ dirs {sorted(actual_names)} != bundle.json skills {sorted(declared_skills)}")

    seen_lower: set[str] = set()
    for sdir in actual_dirs:
        if sdir.is_symlink():
            issues.append(f"[Structure] {sdir.name}: skill package must be a physical directory")
        meta = declared_skills.get(sdir.name) if isinstance(declared_skills.get(sdir.name), dict) else {}
        cat = meta.get("category", "")
        if cat not in allowed_cats:
            issues.append(
                f"[Boundary] {sdir.name}: category {cat!r} forbidden inside cannbot-knowledge (allowed: {sorted(allowed_cats)})"
            )
        if sdir.name.casefold() in seen_lower:
            issues.append(f"[Naming] duplicate skill name {sdir.name}")
        seen_lower.add(sdir.name.casefold())

        skill_md = sdir / "SKILL.md"
        if not skill_md.is_file():
            issues.append(f"[Structure] {sdir.name}: missing SKILL.md")
            continue
        fm = parse_frontmatter(skill_md, issues)
        if fm.get("name") != sdir.name:
            issues.append(f"[Frontmatter] {sdir.name}: frontmatter name {fm.get('name')!r} != directory name")
        if len(fm.get("description", "")) < spec["frontmatter"]["min_description_length"]:
            issues.append(f"[Frontmatter] {sdir.name}: description too short or empty")
        check_naming(sdir.name, cat, spec, issues)
        check_skill_sections_and_links(sdir, spec, issues)

    view_count = check_view_count_docs(issues)
    check_no_derived_artifacts(spec, issues)
    smoke = None if args.skip_smoke else (run_live_smoke(bundle, issues) if manifest_ok else {"ok": False, "skipped_due_to_manifest_errors": True})

    payload = {
        "ok": len(issues) == 0,
        "bundle_id": bundle.get("bundle_id") if isinstance(bundle, dict) else None,
        "provider_id": bundle.get("provider_id") if isinstance(bundle, dict) else None,
        "contract_version": bundle.get("contract_version") if isinstance(bundle, dict) else None,
        "spec_version": spec.get("spec_version"),
        "spec_sha256": spec_sha,
        "view_count": view_count,
        "skills": sorted(actual_names),
        "smoke": smoke,
        "issue_count": len(issues),
        "issues": issues,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"Bundle={payload['bundle_id']} Contract={payload['contract_version']} "
            f"Skills={len(actual_names)} Issues={len(issues)}"
        )
        for item in issues:
            print(f"  FAIL {item}")
    return 0 if not issues else 1


if __name__ == "__main__":
    raise SystemExit(main())
