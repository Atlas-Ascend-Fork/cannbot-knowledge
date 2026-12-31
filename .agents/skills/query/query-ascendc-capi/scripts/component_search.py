#!/usr/bin/env python3
# -----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# -----------------------------------------------------------------------------------------------------------

"""Independent component provisioning and machine search for Ascend C DevKit.

Components registered in ``governance/schemas/component_search.yaml`` publish a
machine search skill inside the official raw archive. This module downloads and
verifies that archive once, extracts only the registered component whitelists,
builds or reuses the machine index, and invokes the component's search entry,
returning its native JSON. Failures remain structured; this entry never invokes
knowledge-card retrieval or depends on a knowledge-card index.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime
import errno
import hashlib
from html.parser import HTMLParser
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import socket
import ssl
import stat
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

if os.name == "nt":
    import msvcrt
else:
    import fcntl

# Component validators import the archived machine core. Read-only requests must
# not create bytecode files in either the checkout or the published snapshot.
sys.dont_write_bytecode = True

import yaml  # noqa: E402 -- disable bytecode writes before importing dependencies

# Installed links resolve to the source checkout. Locate its .agents boundary
# without coupling the repository root to the number of grouping directories.
ROOT = next(parent.parent for parent in Path(__file__).resolve().parents if parent.name == ".agents")
REGISTRY_RELPATH = "governance/schemas/component_search.yaml"
DEFAULT_COMPONENT = "ascendc-devkit"
DEFAULT_ARCHIVE_URL = (
    "https://ascend.devcloud.huaweicloud.com/artifactory/cann-run-mirror/cann-docs/master/"
)
MAX_DIRECTORY_BYTES = 1024 * 1024
MAX_CHECKSUMS_BYTES = 64 * 1024
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
DOWNLOAD_CHUNK = 1024 * 1024
SESSION_MAX_FILES = 128
SESSION_MAX_AGE = 7 * 24 * 60 * 60
READY_TARGETS_FILE = "ready-targets.json"
CHECKSUM_LINE = re.compile(r"([0-9a-fA-F]{64})[ \t]+\*?([^\s/]+\.tar\.gz)[ \t]*$")
TARBALL_LINK = re.compile(r"^[A-Za-z0-9._+-]+\.tar\.gz$")
GUARDS_ENV = "_CANNBOT_MCP_VALIDATED_GUARDS"
TARGET_TOKEN = re.compile(r"[0-9A-Za-z_][0-9A-Za-z_.-]*")
VERSION_ID = re.compile(r"[0-9]+(?:\.[0-9]+)*(?:-[0-9A-Za-z.-]+)?")
STRING_FILTERS = (
    "stage",
    "operation",
    "category",
    "api_class",
    "dtype",
    "kw",
    "feature",
    "changed_in",
    "api",
    "deps_of",
    "kind",
    "param",
    "enum",
    "gap",
)


class UnsupportedArchive(ValueError):
    """The official archive exists but cannot support the requested component."""


class RegistryError(ValueError):
    """The component search registry is missing or malformed."""


class IntegrityError(ValueError):
    """Archive, extraction or index evidence failed integrity checks."""


class ProtocolError(ValueError):
    """Machine output violates the registered JSON contract."""


class ComponentUnavailable(RegistryError):
    """A component is not registered; the optional enhancement is unavailable."""


class TargetNotReady(ValueError):
    """A published target is absent or no longer passes the read-only gate."""


class InvalidCatalog(IntegrityError):
    """The publication list cannot be decoded. Resource failures stay distinct."""


class EvidenceRequestError(ValueError):
    """The requested evidence path or batch is invalid."""


class EvidenceLimitExceeded(EvidenceRequestError):
    """The caller must narrow the evidence batch or increase its byte budget."""


def error_payload(exc, kind=None):
    """Classify at the source; unknown errors fail closed instead of degrading."""
    if kind is None:
        if isinstance(exc, urllib.error.HTTPError):
            kind = ("permission" if exc.code in {401, 403} else
                    "transient" if exc.code in {408, 429} or exc.code >= 500 else "execution")
        elif isinstance(exc, ssl.SSLError):
            kind = "integrity"
        elif isinstance(exc, PermissionError):
            kind = "permission"
        elif isinstance(exc, (subprocess.TimeoutExpired, TimeoutError, ConnectionError)):
            kind = "transient"
        elif isinstance(exc, urllib.error.URLError):
            # urllib also wraps TLS, local file and unclassified failures;
            # only identified transient causes receive that classification.
            if isinstance(exc.reason, BaseException):
                return error_payload(exc.reason)
            kind = "execution"
        elif isinstance(exc, socket.gaierror):
            kind = "transient" if exc.errno == socket.EAI_AGAIN else "execution"
        elif isinstance(exc, OSError) and exc.errno in {
            errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH,
            errno.ECONNRESET, errno.ECONNREFUSED, errno.ETIMEDOUT,
        }:
            kind = "transient"
        elif isinstance(exc, RegistryError):
            if isinstance(exc.__cause__, PermissionError):
                return error_payload(exc.__cause__)
            kind = "configuration"
        elif isinstance(exc, (IntegrityError, tarfile.TarError, EOFError)):
            kind = "integrity"
        elif isinstance(exc, ProtocolError):
            kind = "protocol"
        elif isinstance(exc, ValueError):
            kind = "invalid_request"
        else:
            kind = "execution"
    detail = getattr(exc, "stderr", None) or str(exc)
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", errors="replace")
    result = {"status": "error", "error_kind": kind, "error": detail[-4000:]}
    return result


# All expected failures have structured output; callers decide how to proceed.
PREPARE_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    subprocess.SubprocessError,
    tarfile.TarError,
    EOFError,
    http.client.HTTPException,
)


def run(command, cwd=None, timeout=120):
    return subprocess.run(
        command,
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
        timeout=timeout,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"},
    )


def config(key, default="", root=None):
    if os.environ.get(key):
        return os.environ[key]
    base = Path(root).resolve() if root else ROOT
    # Match project knowledge-root configuration without evaluating shell text.
    for parent in (Path.cwd(), *Path.cwd().parents, base):
        path = parent / ".cannbot/knowledge.env"
        if path.is_file():
            for raw in path.read_text(encoding="utf-8").splitlines():
                tokens = shlex.split(raw, comments=True)
                for token in tokens:
                    if token.startswith(key + "="):
                        return token.split("=", 1)[1]
    return default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        temporary = Path(stream.name)
    temporary.replace(path)


def process_session():
    """Use a caller-provided Agent ID, or a persistent non-shell process ancestor."""
    explicit = os.environ.get("CANNBOT_AGENT_SESSION_ID")
    if explicit:
        return explicit
    pid = os.getppid()
    while pid > 1:
        try:
            raw = Path(f"/proc/{pid}/stat").read_text()
            tail = raw[raw.rfind(")") + 2 :].split()
            name = raw.split("(", 1)[1].rsplit(")", 1)[0]
            parent = int(tail[1])
            if name not in {"bash", "sh", "dash", "zsh", "timeout"}:
                return f"{pid}:{tail[19]}"
            pid = parent
        except (OSError, ValueError, IndexError):
            break
    # Unknown launchers do not share a permanent global session.
    return f"invocation:{os.getpid()}"


def archive_base(value):
    """Validate an archive directory URL (or a direct tarball URL)."""
    raw = (value or "").strip()
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("archive URL must be an http(s) URL")
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("archive URL must not contain credentials, query or fragment")
    if raw.endswith(".tar.gz"):
        base = raw[: raw.rfind("/") + 1]
        name = raw[raw.rfind("/") + 1 :]
        return base, name
    if not raw.endswith("/"):
        raw += "/"
    return raw, ""


def open_url(url, timeout):
    # Build the opener per request so proxy configuration is read from the
    # current environment (tests and agents may change it in-process).
    opener = urllib.request.build_opener(urllib.request.ProxyHandler())
    request = urllib.request.Request(url, headers={"User-Agent": "cannbot-knowledge-devtools/1"})
    return opener.open(request, timeout=timeout)


class DateDirectoryParser(HTMLParser):
    """Only accept direct YYYYMMDD/ child links with valid calendar dates."""

    def __init__(self):
        super().__init__()
        self.dates = set()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        if not re.fullmatch(r"[0-9]{8}/", href):
            return
        try:
            datetime.strptime(href[:8], "%Y%m%d")
        except ValueError:
            return
        self.dates.add(href[:8])


def newest_date_base(base_url):
    # The parent listing can also be cached by the CDN. Request a fresh listing,
    # then use ordinary dated URLs for both the manifest and archive.
    listing_url = base_url + "?_cannbot_dates=" + str(time.time_ns())
    with open_url(listing_url, timeout=60) as response:
        payload = response.read(MAX_DIRECTORY_BYTES + 1)
    if len(payload) > MAX_DIRECTORY_BYTES:
        raise IntegrityError(f"archive date directory listing is unexpectedly large: {base_url}")
    parser = DateDirectoryParser()
    parser.feed(payload.decode("utf-8", errors="replace"))
    parser.close()
    if not parser.dates:
        raise IntegrityError(f"archive directory has no valid YYYYMMDD date directories: {base_url}")
    return urllib.parse.urljoin(base_url, max(parser.dates) + "/")


def fetch_checksums(base_url, explicit_name=""):
    checksum_url = urllib.parse.urljoin(base_url, "checksums.txt")
    with open_url(checksum_url, timeout=60) as response:
        payload = response.read(MAX_CHECKSUMS_BYTES + 1)
    if len(payload) > MAX_CHECKSUMS_BYTES:
        raise IntegrityError(f"checksums.txt is unexpectedly large: {checksum_url}")
    entries = []
    for line in payload.decode("utf-8", errors="replace").splitlines():
        match = CHECKSUM_LINE.search(line.strip())
        if match:
            entries.append((match.group(1).lower(), match.group(2)))
    if explicit_name:
        entries = [item for item in entries if item[1] == explicit_name]
    if len(entries) != 1:
        raise IntegrityError(f"checksums.txt must list exactly one docs archive: {checksum_url}")
    sha256, name = entries[0]
    if not TARBALL_LINK.fullmatch(name):
        raise IntegrityError(f"refusing unexpected archive name: {name}")
    return sha256, name, urllib.parse.urljoin(base_url, name)


def download_archive(url, sha256, destination):
    if destination.is_file():
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb", prefix=destination.name + ".part-", dir=destination.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        digest = hashlib.sha256()
        size = 0
        try:
            with open_url(url, timeout=300) as response:
                while True:
                    block = response.read(DOWNLOAD_CHUNK)
                    if not block:
                        break
                    size += len(block)
                    if size > MAX_ARCHIVE_BYTES:
                        raise IntegrityError("archive exceeds the size limit")
                    digest.update(block)
                    stream.write(block)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    if digest.hexdigest() != sha256:
        temporary.unlink(missing_ok=True)
        raise IntegrityError("archive SHA-256 does not match checksums.txt")
    temporary.replace(destination)
    return destination


def registry_path(root, registry=None):
    if registry:
        return Path(registry).expanduser().resolve()
    return (Path(root).resolve() / REGISTRY_RELPATH)


def validate_component_entry(name, entry):
    prefix = f"components.{name}"

    def require(value, valid, field, expected):
        if not valid(value):
            raise RegistryError(f"{prefix}.{field} must be {expected}")
        return value

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def strings(value):
        return isinstance(value, list) and bool(value) and all(text(item) for item in value)

    if "mcp" in entry:
        mcp = require(entry["mcp"], lambda value: isinstance(value, dict), "mcp", "a mapping")
        for field in ("tool", "entrypoint"):
            if field not in mcp:
                continue
            value = require(mcp[field], text, f"mcp.{field}", "a safe relative file path")
            path = PurePosixPath(value)
            if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in value or ":" in value:
                raise RegistryError(f"{prefix}.mcp.{field} must be a safe relative file path")
            if field == "tool" and (path.parts[0] != "component_mcp_tools" or path.suffix not in {".yaml", ".yml"}):
                raise RegistryError(f"{prefix}.mcp.tool must reference component_mcp_tools YAML")
            if field == "entrypoint" and path.suffix != ".py":
                raise RegistryError(f"{prefix}.mcp.entrypoint must reference a Python entrypoint")

    for field in ("cache_dir", "archive_prefix"):
        require(entry.get(field), text, field, "a non-empty string")
    require(entry.get("status"), lambda value: value in ("active", "pending"), "status", "active or pending")
    if "supported_platforms" in entry:
        require(entry["supported_platforms"], strings, "supported_platforms", "a non-empty string list")
    for field in ("extraction", "machine", "index", "search", "coverage"):
        require(entry.get(field), lambda value: isinstance(value, dict), field, "a mapping")
    extraction = entry["extraction"]
    paths = require(extraction.get("paths"), lambda value: isinstance(value, list) and bool(value),
                    "extraction.paths", "a non-empty list of mappings")
    for position, item in enumerate(paths):
        location = f"extraction.paths[{position}]"
        require(item, lambda value: isinstance(value, dict), location, "a mapping with archive and kind")
        for field in ("archive", "kind"):
            require(item.get(field), text, f"{location}.{field}", "a non-empty string")
    if "data_dir" in extraction:
        require(extraction["data_dir"], text, "extraction.data_dir", "a non-empty string")
    if "required_kinds" in extraction:
        require(extraction["required_kinds"], strings, "extraction.required_kinds", "a non-empty string list")
    machine = entry["machine"]
    for field in ("dir", "detect", "build", "search"):
        require(machine.get(field), text, f"machine.{field}", "a non-empty string")
    require(machine.get("required"), strings, "machine.required", "a non-empty string list")
    require(entry["index"].get("build_command"), strings, "index.build_command", "a non-empty string list")
    if "required_files" in entry["index"]:
        def safe_json_paths(value):
            return strings(value) and all(
                not PurePosixPath(item).is_absolute() and ".." not in PurePosixPath(item).parts
                and "\\" not in item and ":" not in item and item.endswith(".json")
                for item in value
            )
        require(entry["index"]["required_files"], safe_json_paths,
                "index.required_files", "a non-empty list of safe relative JSON paths")
    if "validation_command" in entry["index"]:
        require(entry["index"]["validation_command"], strings,
                "index.validation_command", "a non-empty string list")
    if "meta" in entry["index"]:
        require(entry["index"]["meta"], lambda value: isinstance(value, dict)
                and all(text(key) and isinstance(item, str) for key, item in value.items()),
                "index.meta", "a string mapping")
    search = entry["search"]
    require(search.get("schema"), text, "search.schema", "a non-empty string")
    require(search.get("command"), strings, "search.command", "a non-empty string list")
    if "gap_command" in search:
        require(search["gap_command"], strings, "search.gap_command", "a non-empty string list")
    if "filters" in search:
        raise RegistryError(f"{prefix}.search.filters is unsupported; filters are defined by the CLI")
    if "env" in search:
        require(search["env"], lambda value: isinstance(value, dict)
                and all(text(key) and isinstance(item, str) for key, item in value.items()),
                "search.env", "a string mapping")
    coverage = entry["coverage"]
    if "validation_command" in coverage:
        require(coverage["validation_command"], strings,
                "coverage.validation_command", "a non-empty string list")
    for alias in ("pending", "products"):
        if alias in coverage:
            raise RegistryError(f"{prefix}.coverage.{alias} is unsupported; use pending_no_okf/product_markers")
    if "require_products" in coverage:
        require(coverage["require_products"], lambda value: type(value) is bool,
                "coverage.require_products", "a boolean")
    required_coverage = ["doc_count", "pending_no_okf"]
    if coverage.get("require_products", True):
        required_coverage.append("product_markers")
    for field in required_coverage:
        require(coverage.get(field), strings, f"coverage.{field}", "a non-empty string path list")
    if "product_markers" in coverage:
        require(coverage["product_markers"], strings, "coverage.product_markers", "a non-empty string path list")


def load_registry(root, registry=None, *, component=None):
    """Validate all entries for governance, or just the selected entry at runtime."""
    path = registry_path(root, registry)
    if not path.is_file():
        raise RegistryError(f"component search registry is missing: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"component search registry is unreadable: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != "component-search/1":
        raise RegistryError(f"component search registry must use schema component-search/1: {path}")
    archive = data.get("archive")
    if not isinstance(archive, dict) or not isinstance(archive.get("url"), str):
        raise RegistryError("component search registry requires archive.url")
    if archive.get("selection", "direct") not in ("direct", "newest_date"):
        raise RegistryError("archive.selection must be direct or newest_date")
    if archive.get("selection") == "newest_date":
        try:
            _, explicit_name = archive_base(archive["url"])
        except ValueError as exc:
            raise RegistryError(f"archive.url is invalid for newest_date selection: {exc}") from exc
        if explicit_name:
            raise RegistryError("archive.url must be a parent directory for newest_date selection")
    if archive.get("checksums", "checksums.txt") != "checksums.txt":
        raise RegistryError("archive.checksums must be checksums.txt; custom checksum names are unsupported")
    if "env" in archive:
        raise RegistryError("archive.env is unsupported; configure components.<name>.archive_env instead")
    components = data.get("components")
    if not isinstance(components, dict) or not components:
        raise RegistryError("component search registry requires at least one component")
    for name, entry in components.items():
        if component is None or name == component:
            _validate_entry(name, entry)
    return data


def _validate_entry(name, entry):
    if not isinstance(entry, dict):
        raise RegistryError(f"component registry entry must be a mapping: {name}")
    required = ("status", "cache_dir", "archive_prefix", "extraction", "machine", "index", "search")
    absent = [field for field in required if field not in entry]
    if absent:
        raise RegistryError(f"component registry entry {name} lacks fields: {', '.join(absent)}")
    validate_component_entry(name, entry)


def _selected_entry(data, component, require_active=False):
    entry = data["components"].get(component)
    if entry is None:
        raise ComponentUnavailable(f"component is not registered for machine search: {component}")
    if require_active and entry["status"] != "active":
        raise ComponentUnavailable(f"component machine search is not active: {component}")
    return dict(entry)


def component_entry(root, component=DEFAULT_COMPONENT, registry=None, *, require_active=False):
    data = load_registry(root, registry, component=component)
    return _selected_entry(data, component, require_active)


def _active_names(data):
    active = []
    for name, entry in data["components"].items():
        if isinstance(entry, dict) and entry.get("status") == "active":
            try:
                _validate_entry(name, entry)
            except PREPARE_ERRORS:
                continue
            active.append(name)
    return active


def active_components(root, registry=None):
    return _active_names(load_registry(root, registry))


def machine_name(entry):
    return str(entry.get("machine_name") or entry["machine"].get("dir", "").rsplit("/", 1)[-1])


def resource_kind(entry, relative):
    extraction = entry["extraction"]
    for item in extraction.get("paths", []):
        prefix = str(item.get("archive", ""))
        if not prefix:
            continue
        if relative == prefix or relative.startswith(prefix + "/"):
            return prefix, str(item.get("kind") or "docs")
    return None, None


def cache_contract_digest(entry):
    contract = {name: entry[name] for name in ("archive_prefix", "extraction", "machine", "index")}
    contract["supported_platforms"] = entry.get("supported_platforms")
    contract["coverage"] = {
        key: value for key, value in entry.get("coverage", {}).items() if key != "messages"
    }
    encoded = json.dumps(contract, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def extract_snapshot(archive, staging, sha256, archive_url, entry):
    extraction = entry["extraction"]
    data_dir = str(extraction.get("data_dir") or "component")
    kinds = [str(item.get("kind") or "docs") for item in extraction.get("paths", [])]
    counts = {kind: 0 for kind in kinds}
    sizes = {kind: 0 for kind in kinds}
    prefix_root = entry["archive_prefix"]
    extraction_root = (staging / data_dir).resolve()
    if not extraction_root.is_relative_to(staging.resolve()):
        raise IntegrityError(f"unsafe extraction directory: {data_dir}")
    with tarfile.open(archive, mode="r:gz") as tar:
        for member in tar:
            name = member.name
            if not name.startswith(prefix_root):
                continue
            relative = name[len(prefix_root) :].rstrip("/")
            if not relative:
                continue
            path = PurePosixPath(relative)
            if (
                path.is_absolute() or ".." in path.parts or "" in path.parts
                or "\\" in relative or ":" in relative
            ):
                raise IntegrityError(f"unsafe archive path: {name}")
            prefix, kind = resource_kind(entry, relative)
            if prefix is None:
                continue
            if not (member.isfile() or member.isdir()):
                raise IntegrityError(f"archive resource contains a non-regular entry: {name}")
            if member.isdir():
                continue
            if member.size < 0 or sizes[kind] + member.size > MAX_ARCHIVE_BYTES:
                raise IntegrityError(f"archive resource exceeds the size limit: {name}")
            target = (extraction_root / relative).resolve()
            if not target.is_relative_to(extraction_root):
                raise IntegrityError(f"unsafe archive path: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                raise IntegrityError(f"cannot read archive entry: {name}")
            with source, target.open("wb") as stream:
                shutil.copyfileobj(source, stream, DOWNLOAD_CHUNK)
            target.chmod(member.mode & 0o755)
            counts[kind] += 1
            sizes[kind] += member.size
    required = extraction.get("required_kinds") or kinds
    missing = [kind for kind in required if not counts.get(kind)]
    messages = entry.get("messages") or {}
    if missing:
        template = messages.get(
            "missing_resources", "archive lacks required component resources: {missing}"
        )
        raise UnsupportedArchive(template.format(missing=", ".join(missing)))
    machine_dir = staging / data_dir / str(entry["machine"]["dir"])
    absent = [
        name for name in entry["machine"].get("required", []) if not (machine_dir / name).is_file()
    ]
    if absent:
        template = messages.get(
            "missing_machine", "official archive lacks the component machine core: {missing}"
        )
        raise UnsupportedArchive(template.format(missing=", ".join(absent)))
    manifest = {
        "archive_url": archive_url,
        "archive_sha256": sha256,
        "cache_contract_sha256": cache_contract_digest(entry),
        "resources": counts,
        "bytes": sizes,
    }
    write_json(staging / ".complete.json", manifest)
    return manifest


def ensure_snapshot(archive, sha256, archive_url, cache, entry, refresh=False):
    data_dir = str(entry["extraction"].get("data_dir") or "component")
    snapshot = cache / "snapshots" / sha256
    marker = snapshot / ".complete.json"
    if marker.is_file() and (snapshot / data_dir).is_dir() and not refresh:
        try:
            manifest = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
        if (isinstance(manifest, dict) and manifest.get("archive_sha256") == sha256
            and manifest.get("cache_contract_sha256") == cache_contract_digest(entry)):
            return snapshot / data_dir, manifest
    cache.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix="snapshot-", dir=cache))
    try:
        staging = temporary / data_dir
        staging.mkdir()
        manifest = extract_snapshot(archive, temporary, sha256, archive_url, entry)
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        if snapshot.exists():
            stale = snapshot.with_name(f"{snapshot.name}.stale-{os.getpid()}")
            with preparation_lock(cache):
                snapshot.rename(stale)
                try:
                    temporary.replace(snapshot)
                except BaseException:
                    stale.rename(snapshot)
                    raise
            shutil.rmtree(stale, ignore_errors=True)
        else:
            temporary.replace(snapshot)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return snapshot / data_dir, manifest


def _link_or_copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        return destination
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)
    return destination


def resolve_archive(archive_url, cache, shared_downloads=None, selection="direct"):
    base, explicit_name = archive_base(archive_url)
    if selection == "newest_date":
        base = newest_date_base(base)
    sha256, _, file_url = fetch_checksums(base, explicit_name)
    destination = cache / "downloads" / f"{sha256}.tar.gz"
    if destination.is_file():
        if shared_downloads is not None:
            shared = shared_downloads / f"{sha256}.tar.gz"
            if not shared.is_file():
                _link_or_copy(destination, shared)
        return base, file_url, sha256, destination
    if shared_downloads is not None:
        shared = shared_downloads / f"{sha256}.tar.gz"
        if not shared.is_file():
            download_archive(file_url, sha256, shared)
        _link_or_copy(shared, destination)
    else:
        download_archive(file_url, sha256, destination)
    return base, file_url, sha256, destination


def detect_context(data_root, entry, platform, version):
    machine_dir = data_root / str(entry["machine"]["dir"])
    command = [sys.executable, str(machine_dir / str(entry["machine"]["detect"]))]
    if platform:
        command += ["--platform", platform]
    if version:
        command += ["--cann-version", version]
    process = run(command, timeout=60)
    payload = json.loads(process.stdout)
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("machine core context detection failed")
    return payload


def normalize_version(value):
    """Keep the machine-validated target intact as a safe cache identifier."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if VERSION_ID.fullmatch(value) else ""


def read_index(index_dir, entry):
    marker = str(entry["index"].get("marker") or "index.json")
    path = index_dir / marker
    return json.loads(path.read_text(encoding="utf-8"))


def _values(entry, prepared):
    data_root = Path(prepared["data_root"])
    machine_dir = data_root / str(entry["machine"]["dir"])

    def text(name, default=""):
        value = prepared.get(name)
        return default if value is None else str(value)

    return {
        "python": sys.executable,
        "skill_dir": str(Path(__file__).resolve().parents[1]),
        "component": str(entry.get("id") or DEFAULT_COMPONENT),
        "knowledge_root": text("knowledge_root"),
        "data_root": str(data_root),
        "machine_dir": str(machine_dir),
        "machine_skill_dir": str(machine_dir),
        "build_script": str(machine_dir / str(entry["machine"]["build"])),
        "detect_script": str(machine_dir / str(entry["machine"]["detect"])),
        "search_script": str(machine_dir / str(entry["machine"]["search"])),
        "index_dir": text("index_dir"),
        "cache": text("cache"),
        "sha256": text("archive_sha256"),
        "platform": text("platform"),
        "cann_version": text("cann_version"),
        "arch": text("arch"),
        "repository": text("archive_url"),
    }


def expand_command(template, values):
    return [str(item).format(**values) for item in template]


def validate_index(entry, prepared, require_contract=True):
    try:
        return _validate_index(entry, prepared, require_contract)
    except (ValueError, KeyError, TypeError, AttributeError, FileNotFoundError) as exc:
        raise IntegrityError(str(exc)) from exc


def _validate_index(entry, prepared, require_contract=True):
    """Check actual outputs and component freshness before any ready/reuse decision."""
    index_dir = Path(prepared["index_dir"])
    values = _values(entry, prepared)
    if require_contract:
        recorded = json.loads((index_dir / ".component-contract.json").read_text(encoding="utf-8"))
        if recorded != {"cache_contract_sha256": cache_contract_digest(entry)}:
            raise IntegrityError("index cache contract changed")
    marker = str(entry["index"].get("marker") or "index.json")
    for name in set([marker, *entry["index"].get("required_files", [])]):
        path = index_dir / name
        path.resolve().relative_to(index_dir.resolve())
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise IntegrityError(f"index artifact must be a JSON object: {name}")
    index = read_index(index_dir, entry)
    meta = index.get("meta")
    if not isinstance(meta, dict):
        raise IntegrityError("machine index meta must be an object")
    for key, value in (entry["index"].get("meta") or {}).items():
        expected = str(value).format(**values)
        if meta.get(key) != expected:
            raise IntegrityError(f"machine index meta.{key} does not match requested target: {expected}")
    command = entry["index"].get("validation_command")
    if command:
        run(expand_command(command, values), cwd=prepared["data_root"], timeout=120)
    coverage = coverage_report(entry, index, prepared)
    for name in ("doc_count", "pending_no_okf"):
        if type(coverage.get(name)) is not int or coverage[name] < 0:
            raise IntegrityError(f"invalid coverage.{name}")
    return index, coverage


def build_index(data_root, index_dir, entry, sha256, cann_version, arch, context=None):
    prepared = {
        "data_root": str(data_root),
        "index_dir": str(index_dir),
        "archive_sha256": sha256,
        "cann_version": cann_version,
        "arch": arch,
        **(context or {}),
    }
    try:
        validate_index(entry, prepared)
        return []
    except PREPARE_ERRORS:
        pass
    # A failed build must neither remove a published directory nor hold up
    # readers of other targets. Stage on the same filesystem for rename.
    index_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=index_dir.parent) as temporary:
        staged = Path(temporary) / "index"
        staged.mkdir()
        candidate = {**prepared, "index_dir": str(staged)}
        command = expand_command(entry["index"]["build_command"], _values(entry, candidate))
        run(command, cwd=data_root, timeout=600)
        validate_index(entry, candidate, require_contract=False)
        write_json(staged / ".component-contract.json", {"cache_contract_sha256": cache_contract_digest(entry)})
        if index_dir.exists():
            previous = Path(temporary) / "previous"
            with preparation_lock(Path(context["cache"])) if context else nullcontext():
                index_dir.rename(previous)
                try:
                    staged.replace(index_dir)
                except BaseException:
                    previous.rename(index_dir)
                    raise
        else:
            staged.replace(index_dir)
    return ["built"]


def resolve_field(payload, path):
    value = payload
    for part in path:
        value = value[part]
    return value


def coverage_report(entry, index, prepared=None):
    coverage = {}
    spec = entry.get("coverage") or {}
    for name, path in spec.items():
        if name in {"require_products", "messages", "validation_command"}:
            continue
        if not isinstance(path, list):
            continue
        value = resolve_field(index, path)
        if name == "product_markers":
            coverage[name] = len(value) if isinstance(value, (dict, list)) else 0
        else:
            coverage[name] = value
    command = spec.get("validation_command")
    if command:
        if prepared is None:
            raise IntegrityError("target coverage requires prepared resource paths")
        try:
            process = run(expand_command(command, _values(entry, prepared)),
                          cwd=prepared["data_root"], timeout=120)
            scoped = json.loads(process.stdout)
            if not isinstance(scoped, dict) or any(
                type(scoped.get(name)) is not int or scoped[name] < 0
                for name in ("pending_no_okf", "product_markers")
            ):
                raise ValueError("invalid target coverage result")
            coverage.update(scoped)
        except (ValueError, subprocess.SubprocessError) as exc:
            raise IntegrityError(f"target coverage validation failed: {exc}") from exc
    return coverage


def reuse_guard(prepared):
    """Detect local changes without re-reading every file's contents.

    A guard is recorded only after the normal machine validation succeeds.
    ctime catches same-size edits even when a caller restores mtime. Platforms
    without POSIX change timestamps retain full validation on every reuse.
    The machine search still performs its own freshness checks.
    """
    if os.name != "posix":
        return None
    digest = hashlib.sha256(b"component-reuse-guard/1\n")
    digest.update(json.dumps(prepared, sort_keys=True, separators=(",", ":")).encode())

    def include(path, label):
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            raise IntegrityError("cache reuse guard does not follow symbolic links")
        record = [label, info.st_dev, info.st_ino, info.st_mode,
                  info.st_size, info.st_mtime_ns, info.st_ctime_ns]
        digest.update(json.dumps(record, separators=(",", ":")).encode())
        digest.update(b"\n")

    for key in ("data_root", "index_dir"):
        root = str(Path(prepared[key]))
        include(root, root)
        prefix = root + os.sep
        for directory, children, files in os.walk(root, followlinks=False):
            children[:] = sorted(name for name in children if name != "__pycache__")
            relative = directory[len(prefix):] if directory != root else ""
            label = key + "/" + (relative + "/" if relative else "")
            for name in children + sorted(files):
                if name.endswith((".pyc", ".pyo")):
                    continue
                include(os.path.join(directory, name), label + name)
    # Consumer changes must not reuse a validation from older local code.
    for path in sorted(Path(__file__).resolve().parent.glob("*.py")):
        include(path, "consumer/" + path.name)
    include(Path(prepared["data_root"]).parent / ".complete.json", "snapshot-completion")
    return digest.hexdigest()


def save_ready_session(path, result):
    record = dict(result)
    record["_reuse_guard"] = reuse_guard(result)
    write_json(path, record)


def mark_snapshot_used(data_root):
    """Record usage outside the extracted data and its integrity guard."""
    os.utime(Path(data_root).parent, None)


def checked_cache_path(cache, path):
    """Resolve an existing cache resource without accepting symbolic links."""
    cache = Path(cache).resolve()
    path = Path(path)
    path.relative_to(cache)
    path.resolve().relative_to(cache)
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise IntegrityError("published cache resources must not contain symbolic links")
        if parent == cache:
            break
    return path


def published_records(cache):
    path = checked_cache_path(cache, Path(cache) / READY_TARGETS_FILE)
    if not path.exists():
        return []
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise InvalidCatalog("published target catalog exceeds 4 MiB")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise InvalidCatalog("invalid published target catalog; publish each target again") from exc
    if (not isinstance(payload, dict) or payload.get("schema") != "component-ready-targets/1"
            or not isinstance(payload.get("targets"), list)
            or any(not isinstance(record, dict) for record in payload["targets"])):
        raise InvalidCatalog("invalid published target catalog; publish each target again")
    return payload["targets"]


def publication_guard(prepared, contract, coverage):
    # Session-only fields (context, build actions, etc.) are absent on a fresh
    # reader. Bind exactly the same inputs on both sides of publication.
    identity = {key: prepared[key] for key in (
        "platform", "cann_version", "arch", "archive_sha256", "data_root", "index_dir")}
    return reuse_guard({**identity, "cache_contract_sha256": contract, "coverage": coverage})


def publish_ready_target(cache, entry, prepared):
    """Publish a successful single-target prepare while holding the write lock."""
    key = (prepared["platform"], prepared["cann_version"], prepared["arch"])
    try:
        previous = published_records(cache)
    except InvalidCatalog:
        # Only a successfully verified explicit prepare may replace a broken
        # catalog. Never infer the other published versions from disk.
        previous = []
    records = [record for record in previous
               if (record.get("platform"), record.get("cann_version"), record.get("arch")) != key]
    contract = cache_contract_digest(entry)
    record = {name: prepared[name] for name in (
        "platform", "cann_version", "arch", "archive_sha256", "archive_url", "coverage")}
    record["cache_contract_sha256"] = contract
    record["_reuse_guard"] = publication_guard(prepared, contract, record["coverage"])
    records.append(record)
    write_json(Path(cache) / READY_TARGETS_FILE, {"schema": "component-ready-targets/1", "targets": records})


def readonly_context(platform, version, arch=None):
    """Read-only serving never detects the server's SDK or device."""
    if not isinstance(platform, str) or not platform.strip() or not normalize_version(version):
        raise ValueError("read-only requests require an explicit platform and complete CANN version")
    platform = platform.strip().lower()
    arch = str(arch or ("3510" if platform == "950" else ""))
    if not re.fullmatch(r"[0-9]+", arch) or (platform == "950" and arch != "3510"):
        raise ValueError("architecture is missing or conflicts with the target platform")
    return platform, normalize_version(version), arch


def prepared_publication(cache, entry, record, *, validated_guards=None):
    """Reconstruct and validate a target using only local published resources."""
    platform, version, arch = readonly_context(record.get("platform"), record.get("cann_version"), record.get("arch"))
    if entry.get("supported_platforms") and platform not in entry["supported_platforms"]:
        raise IntegrityError("published target platform is not supported by this component")
    sha = record.get("archive_sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise IntegrityError("invalid published archive identity")
    contract = cache_contract_digest(entry)
    if record.get("cache_contract_sha256", contract) != contract:
        raise IntegrityError("published target contract changed; run preparation")
    snapshot = checked_cache_path(cache, Path(cache) / "snapshots" / sha)
    marker = checked_cache_path(cache, snapshot / ".complete.json")
    manifest = json.loads(marker.read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or manifest.get("archive_sha256") != sha
            or manifest.get("cache_contract_sha256") != contract):
        raise IntegrityError("published snapshot completion identity does not match the target")
    data_root = checked_cache_path(cache, snapshot / str(entry["extraction"].get("data_dir") or "component"))
    machine_dir = checked_cache_path(cache, data_root / str(entry["machine"]["dir"]))
    for relative in entry["machine"]["required"]:
        path = checked_cache_path(cache, machine_dir / relative)
        if not path.is_file():
            raise IntegrityError(f"published machine resource is missing: {relative}")
    index_dir = checked_cache_path(cache, Path(cache) / "indices" / sha / version / arch / str(entry["index"].get("surface") or "default"))
    for relative in {".component-contract.json", str(entry["index"].get("marker") or "index.json"),
                     *entry["index"].get("required_files", [])}:
        checked_cache_path(cache, index_dir / relative)
    prepared = {
        "status": "ready", "data_root": str(data_root), "index_dir": str(index_dir),
        "machine_skill_dir": str(machine_dir),
        "search_script": str(checked_cache_path(cache, machine_dir / str(entry["machine"]["search"]))),
        "archive_sha256": sha, "archive_url": record.get("archive_url") or manifest.get("archive_url", ""),
        "platform": platform, "cann_version": version, "arch": arch,
    }
    coverage = record.get("coverage")
    guard = record.get("_reuse_guard")
    # A managed server can carry forward a successful local capabilities
    # check without ever modifying a mounted publication. Bind it to the same
    # inputs as the on-disk guard and recompute the filesystem state on use.
    observed = None
    if isinstance(coverage, dict) and record.get("cache_contract_sha256") == contract:
        observed = publication_guard(prepared, contract, coverage)
    trusted = observed and (observed == guard or (
        validated_guards is None and observed in os.getenv(GUARDS_ENV, "").split(",")))
    if not trusted:
        _, coverage = validate_index(entry, prepared)
    if (coverage["doc_count"] <= 0 or coverage["pending_no_okf"] != 0
            or (entry["coverage"].get("require_products", True) and coverage.get("product_markers", 0) <= 0)):
        raise IntegrityError("published target does not have usable component coverage")
    if not trusted and validated_guards is not None and observed and coverage == record.get("coverage"):
        if observed == publication_guard(prepared, contract, coverage):
            validated_guards.append(observed)
    prepared["coverage"] = coverage
    return prepared


def readonly_target(cache, entry, platform, version, arch=None):
    platform, version, arch = readonly_context(platform, version, arch)
    matches = [record for record in published_records(cache)
               if (record.get("platform"), record.get("cann_version"), record.get("arch")) == (platform, version, arch)]
    if len(matches) != 1:
        raise TargetNotReady("target has no unique published index; run prepare for this platform/version/architecture")
    try:
        return prepared_publication(cache, entry, matches[0])
    except PREPARE_ERRORS as exc:
        raise TargetNotReady(f"published target is unavailable or invalid: {exc}") from exc


def prune_stale_cache(cache, sha256, now=None):
    """Reclaim inactive snapshots after the session retention period.

    Call under the cache lock shared by preparation, search and evidence reads.
    Ready sessions pin their archives; recent use also protects results created
    without persistent session metadata.
    """
    cutoff = (time.time() if now is None else now) - SESSION_MAX_AGE
    keep = {sha256}
    # Explicitly published targets remain usable after server restarts and are
    # not reclaimed merely because read-only queries cannot update timestamps.
    try:
        records = published_records(cache)
    except InvalidCatalog:
        # References are unknown. Preserve snapshots until publication recovers.
        return
    keep.update(record["archive_sha256"] for record in records
                if isinstance(record.get("archive_sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", record["archive_sha256"]))
    snapshot_times = {}
    snapshots = cache / "snapshots"
    if snapshots.is_dir():
        snapshot_times = {path.name: path.stat().st_mtime for path in snapshots.iterdir()}
        keep.update(name for name, modified in snapshot_times.items() if modified >= cutoff)
    for session in (cache / "sessions").glob("*.json"):
        try:
            if session.stat().st_mtime < cutoff:
                continue
            prepared = json.loads(session.read_text(encoding="utf-8"))
            digest = prepared.get("archive_sha256", "")
            if prepared.get("status") == "ready" and re.fullmatch(r"[0-9a-f]{64}", str(digest)):
                keep.add(digest)
        except (OSError, ValueError, AttributeError):
            continue
    for name in ("downloads", "snapshots", "indices"):
        directory = cache / name
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            digest = path.name.removesuffix(".tar.gz") if name == "downloads" else path.name
            if digest in keep or snapshot_times.get(digest, path.stat().st_mtime) >= cutoff:
                continue
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)


def prune_session_cache(cache, now=None):
    """Bound session metadata without touching resource caches; called under the preparation lock."""
    sessions = cache / "sessions"
    if not sessions.is_dir():
        return
    current = time.time() if now is None else now
    retained = []
    for path in sessions.glob("*.json"):
        if not path.is_file():
            continue
        modified = path.stat().st_mtime
        if current - modified > SESSION_MAX_AGE:
            path.unlink(missing_ok=True)
        else:
            retained.append((modified, path.name, path))
    retained.sort()
    for _, _, path in retained[:-SESSION_MAX_FILES]:
        path.unlink(missing_ok=True)


def status_payload(status, reason, **details):
    payload = {"status": status, "reason": reason}
    payload.update(details)
    return payload


def prepare(
    root,
    component=DEFAULT_COMPONENT,
    registry=None,
    archive_url=None,
    platform=None,
    arch=None,
    version=None,
    cache=None,
    session_id=None,
    refresh=False,
    publish=False,
):
    try:
        return _prepare_session(
            root,
            component,
            registry,
            archive_url,
            platform,
            arch,
            version,
            cache,
            session_id,
            refresh,
            publish,
        )
    except ComponentUnavailable as exc:
        return status_payload("unavailable", str(exc))
    except PREPARE_ERRORS as exc:
        return error_payload(exc)


def _prepare_session(
    root,
    component,
    registry,
    archive_url,
    platform,
    arch,
    version,
    cache,
    session_id,
    refresh,
    publish,
):
    data = load_registry(root, registry, component=component)
    entry = _selected_entry(data, component, require_active=True)
    platform = platform or config("CANNBOT_KNOWLEDGE_PLATFORM", "", root)
    platform = platform.strip().lower() if platform else None
    supported_platforms = entry.get("supported_platforms", [])
    if platform and supported_platforms and platform not in supported_platforms:
        return status_payload("unsupported", f"component supports target platforms: {', '.join(supported_platforms)}",
                        platform=platform, supported_platforms=supported_platforms)
    root = root.resolve()
    artifacts = (root / "artifacts").resolve()
    artifacts.relative_to(root)
    cache_env = str(entry.get("cache_env") or "")
    configured_cache = (
        Path(cache).expanduser()
        if cache
        else Path(
            config(cache_env, str(root / entry["cache_dir"]), root)
            if cache_env
            else str(root / entry["cache_dir"])
        )
    )
    if not configured_cache.is_absolute():
        configured_cache = root / configured_cache
    cache_path = configured_cache.resolve()
    cache_path.relative_to(artifacts)
    archive_env = str(entry.get("archive_env") or "")
    default_archive = str((data.get("archive") or {}).get("url") or DEFAULT_ARCHIVE_URL)
    archive_url = archive_url or (
        config(archive_env, default_archive, root) if archive_env else default_archive
    )
    if not archive_url or archive_url.startswith("-"):
        raise ValueError("invalid archive URL")
    archive_selection = (data.get("archive") or {}).get("selection", "direct")
    if archive_url.strip().rstrip("/") != default_archive.strip().rstrip("/"):
        # A caller-specified snapshot or tarball remains a direct source.
        archive_selection = "direct"
    session_id = session_id or process_session()
    persistent_session = not str(session_id).startswith("invocation:")
    session_key = hashlib.sha256(
        json.dumps([component, archive_url, archive_selection, session_id, platform, arch, version,
                cache_contract_digest(entry)]).encode()
    ).hexdigest()[:32]
    session_path = cache_path / "sessions" / (session_key + ".json")

    def ready_result(result):
        if publish and result.get("status") == "ready":
            with preparation_lock(cache_path):
                publish_ready_target(cache_path, entry, result)
        return result

    # Serialize writers separately. Downloads and builds of new targets must
    # not take the reader lock for the entire lifetime of a preparation.
    with preparation_lock(cache_path, writer=True):
        prune_session_cache(cache_path)
        if persistent_session and not refresh and session_path.is_file():
            try:
                cached = json.loads(session_path.read_text(encoding="utf-8"))
                guard = cached.pop("_reuse_guard", None)
                snapshot_manifest = json.loads(
                    (Path(cached["data_root"]).parent / ".complete.json").read_text(encoding="utf-8")
                )
                index_contract = json.loads(
                    (Path(cached["index_dir"]) / ".component-contract.json").read_text(encoding="utf-8")
                )
            except (OSError, ValueError, KeyError, TypeError):
                cached = None
            if isinstance(cached, dict):
                if cached.get("status") == "ready" and Path(cached.get("index_dir", "")).is_dir() and Path(
                    cached.get("data_root", "")
                ).is_dir() and (not version or cached.get("cann_version") == normalize_version(version)) and isinstance(snapshot_manifest, dict) and (
                    snapshot_manifest.get("archive_sha256") == cached.get("archive_sha256")
                    and snapshot_manifest.get("cache_contract_sha256") == cache_contract_digest(entry)
                    and index_contract == {"cache_contract_sha256": cache_contract_digest(entry)}
                ):
                    try:
                        current_guard = reuse_guard(cached)
                        if not platform or not version:
                            # Reconfirm only inferred target dimensions; an explicit
                            # version must not disable platform detection or vice versa.
                            detected = detect_context(Path(cached["data_root"]), entry, platform, version)
                            if (normalize_version(detected.get("cann_version")) != cached["cann_version"]
                                    or (platform or detected.get("platform")) != cached["platform"]
                                    or str(arch or detected.get("arch") or "") != cached["arch"]):
                                raise ValueError("inferred target context changed; prepare the current target")
                            if detected != cached.get("context"):
                                cached["context"] = detected
                                current_guard = None
                        if guard is not None and guard == current_guard:
                            mark_snapshot_used(cached["data_root"])
                            os.utime(session_path, None)
                            return ready_result(cached)
                        _, coverage = validate_index(entry, cached)
                        supported = (coverage["doc_count"] > 0 and coverage["pending_no_okf"] == 0
                                     and (not entry["coverage"].get("require_products", True)
                                          or coverage.get("product_markers", 0) > 0))
                        if supported and coverage == cached.get("coverage"):
                            save_ready_session(session_path, cached)
                            mark_snapshot_used(cached["data_root"])
                            return ready_result(cached)
                    except PREPARE_ERRORS:
                        pass
            session_path.unlink(missing_ok=True)
        shared_downloads = None
        download_cache = (data.get("archive") or {}).get("download_cache")
        if download_cache:
            shared_downloads = (root / str(download_cache)).resolve()
            shared_downloads.relative_to(artifacts)
        try:
            result = _prepare(
                cache_path,
                entry,
                archive_url,
                platform,
                arch,
                version,
                refresh,
                shared_downloads=shared_downloads,
                archive_selection=archive_selection,
            )
        except PREPARE_ERRORS as exc:
            result = error_payload(exc)
        if result.get("status") == "ready":
            mark_snapshot_used(result["data_root"])
        if persistent_session and result.get("status") == "ready":
            save_ready_session(session_path, result)
            prune_session_cache(cache_path)
        else:
            session_path.unlink(missing_ok=True)
        return ready_result(result)


def _prepare(cache, entry, archive_url, platform, arch, version, refresh, shared_downloads=None,
             archive_selection="direct"):
    base, file_url, sha256, archive = resolve_archive(
        archive_url, cache, shared_downloads, selection=archive_selection,
    )
    try:
        data_root, manifest = ensure_snapshot(archive, sha256, file_url, cache, entry, refresh)
    except UnsupportedArchive as exc:
        return status_payload(
            "unsupported",
            str(exc),
            archive_url=base,
            archive_file=file_url,
            archive_sha256=sha256,
        )
    context = detect_context(data_root, entry, platform, version)
    resolved_platform = platform or context.get("platform")
    supported_platforms = entry.get("supported_platforms", [])
    if resolved_platform and supported_platforms and resolved_platform not in supported_platforms:
        return status_payload("unsupported", f"component supports target platforms: {', '.join(supported_platforms)}",
                        platform=resolved_platform, supported_platforms=supported_platforms)
    resolved_version = normalize_version(version or context.get("cann_version") or "")
    resolved_arch = arch or context.get("arch")
    if arch and context.get("arch") and arch != context.get("arch"):
        raise ValueError("explicit architecture conflicts with the target platform")
    details = {
        "archive_url": base,
        "archive_file": file_url,
        "archive_sha256": sha256,
        "data_root": str(data_root),
        "resources": manifest.get("resources", {}),
    }
    if not resolved_platform or not resolved_version or not resolved_arch:
        return status_payload(
            "needs_context",
            "platform or CANN version is not confirmed",
            context=context,
            **details,
        )
    with preparation_lock(cache):
        prune_stale_cache(cache, sha256)
    surface = str(entry["index"].get("surface") or "default")
    index_dir = cache / "indices" / sha256 / resolved_version / str(resolved_arch) / surface
    actions = build_index(
        data_root,
        index_dir,
        entry,
        sha256,
        resolved_version,
        str(resolved_arch),
        context={"knowledge_root": str(cache.parent.parent), "cache": str(cache),
                 "platform": resolved_platform},
    )
    index = read_index(index_dir, entry)
    coverage = coverage_report(entry, index, {
        "data_root": str(data_root), "index_dir": str(index_dir),
        "archive_sha256": sha256, "cann_version": resolved_version,
        "arch": str(resolved_arch), "platform": resolved_platform,
    })
    messages = (entry.get("coverage") or {}).get("messages") or {}
    if not coverage.get("doc_count"):
        return status_payload(
            "unsupported",
            str(messages.get("empty") or "official archive has no usable knowledge heads"),
            coverage=coverage,
            **details,
        )
    if coverage.get("pending_no_okf"):
        template = str(
            messages.get("pending")
            or "official archive documents lack usable knowledge heads ({pending_no_okf} pending)"
        )
        return status_payload(
            "unsupported",
            template.format(**coverage),
            coverage=coverage,
            **details,
        )
    require_products = bool((entry.get("coverage") or {}).get("require_products", True))
    if require_products and not coverage.get("product_markers"):
        return status_payload(
            "unsupported",
            str(
                messages.get("products")
                or "official archive documents lack product support markers"
            ),
            coverage=coverage,
            **details,
        )
    return {
        "status": "ready",
        **details,
        "index_dir": str(index_dir),
        "machine_skill_dir": str(data_root / str(entry["machine"]["dir"])),
        "search_script": str(
            data_root / str(entry["machine"]["dir"]) / str(entry["machine"]["search"])
        ),
        "machine_name": machine_name(entry),
        "platform": resolved_platform,
        "cann_version": resolved_version,
        "arch": str(resolved_arch),
        "coverage": coverage,
        "index_actions": actions,
        "context": context,
    }


@contextmanager
def preparation_lock(cache, shared=False, read_only=False, *, writer=False):
    """Exclude cache mutation while in use; POSIX readers may run together."""
    if not read_only:
        cache.mkdir(parents=True, exist_ok=True)
    lock_path = cache / ("writer.lock" if writer else "prepare.lock")
    if read_only:
        checked_cache_path(cache, lock_path)
    with lock_path.open("rb" if read_only else "a+b", buffering=0) as lock:
        if os.name == "nt":
            # Every process locks the same byte, including on an empty new file.
            while True:
                try:
                    if os.fstat(lock.fileno()).st_size == 0:
                        if read_only:
                            raise TargetNotReady("published cache lock is not initialized; run prepare")
                        lock.write(b"\0")
                    lock.seek(0)
                    mode = msvcrt.LK_NBRLCK if read_only else msvcrt.LK_NBLCK
                    msvcrt.locking(lock.fileno(), mode, 1)
                    break
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    time.sleep(0.1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def build_search_command(entry, prepared, filters):
    values = {
        "python": sys.executable,
        "component": str(entry.get("id") or DEFAULT_COMPONENT),
        "data_root": str(prepared["data_root"]),
        "index_dir": str(prepared["index_dir"]),
        "machine_dir": str(prepared["machine_skill_dir"]),
        "machine_skill_dir": str(prepared["machine_skill_dir"]),
        "search_script": str(prepared["search_script"]),
        "platform": str(prepared["platform"]),
        "cann_version": str(prepared["cann_version"]),
        "arch": str(prepared["arch"]),
        "repository": str(prepared["archive_url"]),
        "sha256": str(prepared["archive_sha256"]),
    }
    query = filters or {}
    command_name = "gap_command" if query.get("gap") is not None and "gap_command" in entry["search"] else "command"
    command = expand_command(entry["search"][command_name], values)
    for name in STRING_FILTERS:
        value = (filters or {}).get(name)
        if value is not None and value != "":
            command += ["--" + name.replace("_", "-"), str(value)]
    convert = (filters or {}).get("convert")
    if convert:
        command += ["--convert", str(convert[0]), str(convert[1])]
    if (filters or {}).get("reverse"):
        command.append("--reverse")
    keywords = (filters or {}).get("keywords")
    if keywords:
        command += ["--keywords", *[str(value) for value in keywords]]
    limit = (filters or {}).get("limit")
    if limit is not None:
        command += ["--limit", str(limit)]
    return command


def validate_filters(filters):
    """Validate shared CLI dimensions before resource preparation or execution."""
    if not isinstance(filters, dict) or set(filters) - set(STRING_FILTERS) - {"convert", "keywords", "reverse", "limit"}:
        raise ValueError("unsupported devkit query dimensions")
    for name, value in filters.items():
        if name in {"convert", "keywords"}:
            valid = isinstance(value, list) and all(isinstance(item, str) for item in value)
            valid = valid and (len(value) == 2 if name == "convert" else bool(value))
        elif name == "reverse":
            valid = isinstance(value, bool)
        elif name == "limit":
            valid = type(value) is int and value > 0
        else:
            valid = isinstance(value, str)
        if not valid:
            raise ValueError(f"invalid devkit query dimension: {name}")
    if filters.get("kind") not in (None, "", "requires", "configures", "constrained_by", "related", "replaced_by"):
        raise ValueError("invalid devkit query dimension: kind")
    if filters.get("gap") is not None:
        if not filters["gap"].strip():
            raise ValueError("--gap requires a non-empty keyword")
        incompatible = sorted(name for name, value in filters.items() if name not in {"gap", "limit"} and value)
        if incompatible:
            flags = ", ".join("--" + name.replace("_", "-") for name in incompatible)
            raise ValueError(f"--gap cannot be combined with {flags}; use only gap keywords and --limit")


def validate_result(entry, result):
    schema = str(entry["search"].get("schema") or "")
    if not isinstance(result, dict) or result.get("schema") != schema:
        raise ProtocolError(f"component search must return {schema} JSON")
    rows = result.get("results")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not (
            isinstance(row.get("path"), str)
            and row["path"]
            or isinstance(row.get("gap_id"), str)
            and row["gap_id"]
        )
        for row in rows
    ):
        raise ProtocolError("component search must return a valid results list")
    if type(result.get("count")) is not int or result["count"] != len(rows):
        raise ProtocolError("component search count must match its results list")


def result_view(payload, view="full"):
    """Project native results for reading; never rerank or invent candidates."""
    if view == "full" or not payload.get("schema"):
        return payload
    if view != "summary":
        raise ValueError("invalid result view")
    fields = {"path", "local_path", "gap_id", "title", "description", "why", "version",
              "deprecated", "version_context", "header_locations", "condition", "out_of_scope",
              "enum", "version_changes"}
    rows = []
    for source in payload["results"]:
        if source.get("gap_id"):
            rows.append(dict(source))
            continue
        row = {key: value for key, value in source.items() if key in fields}
        if "signatures" in source:
            row["signature_count"] = len(source["signatures"])
        if "example_locations" in source:
            row["example_locations"] = [item.get("local_path", item) if isinstance(item, dict) else item
                                        for item in source["example_locations"]]
        rows.append(row)
    return {**payload, "view": "summary", "results": rows}


def consumer_cache(root, entry):
    value = config(str(entry.get("cache_env") or ""), str(root / entry["cache_dir"]), root)
    path = Path(value).expanduser()
    cache = (path if path.is_absolute() else root / path).resolve()
    artifacts = (root / "artifacts").resolve()
    artifacts.relative_to(root.resolve())
    cache.relative_to(artifacts)
    return cache


def query_output_path(path, root, component, registry):
    """Only create a new caller artifact; never overwrite source or caches."""
    destination = path.expanduser().resolve()
    if path.is_symlink() or destination.exists():
        raise FileExistsError(f"query output already exists: {path}")
    for repository in (ROOT.resolve(), root.resolve()):
        if destination.is_relative_to(repository) and not destination.is_relative_to(repository / "artifacts"):
            raise ValueError("query output inside the repository must be in artifacts")
    entry = component_entry(root, component, registry)
    if destination.is_relative_to(consumer_cache(root.resolve(), entry)):
        raise ValueError("query output must not be written into the component cache")
    return destination


def read_evidence(root, result_file, paths, *, follow_links=(), max_bytes=128 * 1024,
                  component=DEFAULT_COMPONENT, registry=None, read_only=False,
                  source_commit=None, platform=None, version=None, arch=None):
    """Read explicit snapshot pages and optionally named, one-hop local links.

    This consumer does not search, rank, prepare, or infer which links are needed.
    Each returned page must match the prepared build metadata's content hash.
    """
    if not paths or len(paths) > 8 or not 0 < max_bytes <= 1024 * 1024:
        raise ValueError("select 1-8 pages and a byte budget between 1 and 1048576")
    entry = component_entry(root, component, registry, require_active=read_only)
    cache = consumer_cache(root.resolve(), entry)
    identity_args = (source_commit, platform, version, arch)
    if read_only:
        if result_file and any(value is not None for value in identity_args):
            raise ValueError("choose either --result or an explicit snapshot identity")
        if any(PurePosixPath(value).is_absolute() or ".." in PurePosixPath(value).parts
               or "\\" in value or ":" in value for value in paths):
            raise ValueError("read-only evidence requires safe document-relative paths")
        payload = load_evidence_result(result_file) if result_file else None
        if payload is not None:
            source_commit = payload.get("source_commit")
            platform, version, arch = payload.get("platform", "950"), payload.get("cann_version"), payload.get("arch")
        platform, version, arch = readonly_context(platform, version, arch)
        identity = re.fullmatch(r"artifact:([0-9a-f]{64})", str(source_commit or ""))
        if not identity:
            raise ValueError("read-only evidence requires --source-commit artifact:<archive SHA-256>")
        try:
            with preparation_lock(cache, shared=True, read_only=True):
                original = {
                    "platform": platform, "cann_version": version, "arch": arch, "archive_sha256": identity[1],
                }
                # Never substitute the current archive for a previous hit.
                record = next((item for item in published_records(cache)
                               if all(item.get(k) == v for k, v in original.items())), original)
                prepared = prepared_publication(cache, entry, record)
                if payload is None:
                    payload = {"schema": entry["search"]["schema"], "source_commit": source_commit,
                               "root": prepared["data_root"], "platform": platform,
                               "cann_version": version, "arch": arch, "count": 0, "results": []}
                return _read_evidence(entry, cache, result_file, paths, follow_links, max_bytes, payload=payload)
        except EvidenceRequestError:
            raise
        except PREPARE_ERRORS as exc:
            raise TargetNotReady(f"original snapshot evidence is unavailable or invalid; search again: {exc}") from exc
    if not result_file or any(value is not None for value in identity_args):
        raise ValueError("local evidence reading requires --result; snapshot identity requires --read-only")
    with preparation_lock(cache, shared=True):
        bundle = _read_evidence(entry, cache, result_file, paths, follow_links, max_bytes)
        mark_snapshot_used(bundle["root"])
        return bundle


def load_evidence_result(result_file):
    with Path(result_file).open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("result JSON exceeds 4 MiB")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("result JSON must be an object")
    return payload


def _read_evidence(entry, cache, result_file, paths, follow_links, max_bytes, payload=None):
    if payload is None:
        payload = load_evidence_result(result_file)
    validate_result(entry, payload)
    identity = re.fullmatch(r"artifact:([0-9a-f]{64})", str(payload.get("source_commit", "")))
    if not identity or payload.get("arch") != "3510" or payload.get("platform", "950") != "950":
        raise IntegrityError("evidence requires a prepared 950/3510 archive identity")
    version = str(payload.get("cann_version", ""))
    if not VERSION_ID.fullmatch(version):
        raise ValueError("invalid result CANN version")
    sha = identity[1]
    data_root = cache / "snapshots" / sha / entry["extraction"]["data_dir"]
    if data_root.is_symlink() or Path(payload["root"]).resolve() != data_root.resolve():
        raise IntegrityError("result root conflicts with the configured snapshot")
    manifest = json.loads((data_root.parent / ".complete.json").read_text(encoding="utf-8"))
    if (manifest.get("archive_sha256") != sha
            or manifest.get("cache_contract_sha256") != cache_contract_digest(entry)):
        raise IntegrityError("snapshot completion identity does not match the query")
    meta_path = cache / "indices" / sha / version / "3510" / entry["index"]["surface"] / "build-meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("source_commit") != payload["source_commit"]:
        raise IntegrityError("evidence build metadata conflicts with the query")
    fingerprints = meta.get("document_sha256") or {}
    files, seen, size = [], set(), 0

    def include(value, origin):
        nonlocal size
        path = Path(value)
        if not path.is_absolute():
            path = data_root / path
        resolved = path.resolve()
        try:
            relative = resolved.relative_to(data_root).as_posix()
        except ValueError as exc:
            raise EvidenceRequestError("evidence path escapes the snapshot") from exc
        for parent in (path, *path.parents):
            if parent.is_symlink():
                raise IntegrityError("evidence paths must not contain symbolic links")
            if parent == data_root:
                break
        if relative in seen:
            return
        if resolved.suffix != ".md" or resource_kind(entry, relative)[1] != "docs" or relative not in fingerprints:
            raise EvidenceRequestError(f"evidence must be a fingerprinted public document: {value}")
        if len(files) >= 8:
            raise EvidenceLimitExceeded("evidence batch exceeds 8 pages; select fewer pages or links")
        with resolved.open("rb") as stream:
            content = stream.read(max_bytes - size + 1)
        size += len(content)
        if size > max_bytes:
            raise EvidenceLimitExceeded("evidence byte budget exceeded; select fewer pages or increase --max-bytes")
        digest = hashlib.sha256(content).hexdigest()
        if digest != fingerprints[relative]:
            raise IntegrityError(f"document changed since preparation: {relative}; query again")
        text = content.decode("utf-8")
        seen.add(relative)
        files.append({"path": relative, "local_path": str(resolved), "sha256": digest,
                      "line_count": len(text.splitlines()), "complete": True, "text": text, "origin": origin})

    for path in paths:
        include(path, "selected")
    followed = set()
    labels = set(follow_links)
    for page in list(files):
        for label, target in re.findall(r"(?<!!)\[([^\]\n]+)\]\(([^\s)]+)\)", page["text"]):
            if label not in labels:
                continue
            url = urllib.parse.urlsplit(target)
            if url.scheme or url.netloc or url.query:
                continue
            relative = urllib.parse.unquote(url.path)
            if not relative:
                continue
            include(Path(page["local_path"]).parent / relative, "link:" + label)
            followed.add(label)
    return {"schema": "asc-devkit-evidence/1", "root": str(data_root),
            "source_commit": payload["source_commit"], "cann_version": version, "arch": "3510",
            "platform": "950",
            "files": files, "missing_links": sorted(labels - followed)}


def render_evidence(bundle):
    parts = [f"Evidence source={bundle['source_commit']} CANN={bundle['cann_version']} arch={bundle['arch']}"]
    for page in bundle["files"]:
        parts += [f"\n=== {page['path']} ===\nlocal_path: {page['local_path']}\n"
                  f"sha256: {page['sha256']}\nlines: 1-{page['line_count']} complete=true origin={page['origin']}",
                  page["text"]]
    parts.append(f"END evidence complete=true files={len(bundle['files'])} missing_links="
                 + json.dumps(bundle["missing_links"], ensure_ascii=False))
    return "\n".join(parts)


def preparation_failure_payload(entry, prepared):
    reason = (
        prepared.get("reason")
        or prepared.get("error")
        or f"{entry.get('label') or entry.get('id') or 'component'} search is unavailable"
    )
    result = {**prepared, "reason": reason}
    return result


def search(
    root,
    component=DEFAULT_COMPONENT,
    registry=None,
    filters=None,
    platform=None,
    version=None,
    archive_url=None,
    session_id=None,
    refresh=False,
    arch=None,
    no_prepare=False,
):
    try:
        validate_filters(filters if filters is not None else {})
        platform = platform.lower() if platform else None
        entry = component_entry(root, component, registry, require_active=no_prepare)
        if no_prepare:
            if archive_url or refresh:
                raise ValueError("--no-prepare cannot be combined with --archive-url or --refresh")
            platform, version, arch = readonly_context(platform, version, arch)
    except ComponentUnavailable as exc:
        return status_payload("unavailable", str(exc))
    except PREPARE_ERRORS as exc:
        return error_payload(exc)
    if no_prepare:
        try:
            cache = consumer_cache(root.resolve(), entry)
            with preparation_lock(cache, shared=True, read_only=True):
                prepared = readonly_target(cache, entry, platform, version, arch)
                return search_prepared(entry, prepared, filters or {})
        except PREPARE_ERRORS as exc:
            return status_payload("not_ready", str(exc), platform=platform, cann_version=version, arch=arch)
    prepared = prepare(
        root,
        component=component,
        registry=registry,
        archive_url=archive_url,
        platform=platform,
        arch=arch,
        version=version,
        cache=None,
        session_id=session_id,
        refresh=refresh,
        publish=False,
    )
    if prepared.get("status") != "ready":
        return preparation_failure_payload(entry, prepared)
    try:
        with preparation_lock(consumer_cache(root.resolve(), entry), shared=True):
            mark_snapshot_used(prepared["data_root"])
            return search_prepared(entry, prepared, filters or {})
    except (OSError, subprocess.SubprocessError) as exc:
        return error_payload(exc)


def search_prepared(entry, prepared, filters):
    """Both preparation modes execute the same machine command and result gate."""
    command = build_search_command(entry, prepared, filters)
    try:
        process = subprocess.run(
            command, check=False, text=True, capture_output=True, timeout=300,
            env={**os.environ, **(entry["search"].get("env") or {}),
                 "ASC_SEARCH_NO_LLM": "0", "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return error_payload(exc)
    try:
        payload = json.loads(process.stdout)
    except ValueError:
        payload = None
    if process.returncode != 0 or payload is None:
        detail = (process.stderr or process.stdout or "machine search failed")[-3000:]
        return error_payload(ProtocolError(detail) if process.returncode == 0 else RuntimeError(detail))
    try:
        validate_result(entry, payload)
        if "source_commit" in payload and payload["source_commit"] != "artifact:" + prepared["archive_sha256"]:
            raise ProtocolError("component search returned a different archive")
    except ValueError as exc:
        return error_payload(exc)
    return payload


def _readiness_error(exc, record=None):
    cause = exc.__cause__ if isinstance(exc, TargetNotReady) and exc.__cause__ else exc
    problem = {"error_kind": error_payload(cause)["error_kind"]}
    if record:
        for name in ("platform", "cann_version", "arch"):
            value = record.get(name)
            if isinstance(value, str) and (VERSION_ID if name == "cann_version" else TARGET_TOKEN).fullmatch(value):
                problem[name] = value
    return problem


def capabilities(root, component=DEFAULT_COMPONENT, registry=None):
    try:
        data = load_registry(root, registry, component=component)
        entry = _selected_entry(data, component)
    except PREPARE_ERRORS as exc:
        path = registry_path(root, registry)
        failure = error_payload(exc)
        if failure["error_kind"] == "permission":
            return {"available": False, "missing": [], **failure}
        missing = [] if Path(path).is_file() else [str(path)]
        return {
            "available": False,
            "missing": missing,
            **({"status": "unavailable", "reason": str(exc)}
               if missing or isinstance(exc, ComponentUnavailable) else error_payload(exc)),
        }
    status = str(entry.get("status") or "pending")
    ready, problems = [], []
    validated_guards = []
    if status == "active":
        try:
            cache = consumer_cache(root.resolve(), entry)
            if (cache / READY_TARGETS_FILE).exists():
                with preparation_lock(cache, shared=True, read_only=True):
                    records = published_records(cache)
                    fields = ("platform", "cann_version", "arch")
                    identities = [tuple(record.get(name) for name in fields) for record in records]
                    counts = Counter(key for key in identities if all(isinstance(v, str) for v in key))
                    for record, identity in zip(records, identities):
                        try:
                            if identity != readonly_context(*identity) or counts[identity] != 1:
                                raise IntegrityError("invalid or duplicate published target")
                            prepared = prepared_publication(cache, entry, record, validated_guards=validated_guards)
                            ready.append({name: prepared[name] for name in fields})
                        except PREPARE_ERRORS as exc:
                            problems.append(_readiness_error(exc, record))
        except PREPARE_ERRORS as exc:
            problems.append(_readiness_error(exc))
    return {
        "available": status == "active",
        "missing": [],
        "status": status,
        "machine_skill": machine_name(entry),
        "supported_platforms": entry.get("supported_platforms", []),
        "components": _active_names(data),
        "archive": str((data.get("archive") or {}).get("url") or ""),
        "ready_targets": sorted(ready, key=lambda item: (item["platform"], item["arch"], item["cann_version"])),
        **({"validated_guards": validated_guards} if validated_guards else {}),
        **({"readiness_errors": problems} if problems else {}),
    }


class ComponentArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def build_parser():
    parser = ComponentArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "search", "capabilities", "read"):
        sub = subparsers.add_parser(name)
        sub.add_argument("--knowledge-root", type=Path, default=ROOT)
        sub.add_argument("--registry", type=Path)
        sub.add_argument("--component", default=DEFAULT_COMPONENT)
        if name == "read":
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument("--result", type=Path)
            source.add_argument("--source-commit")
            sub.add_argument("--platform")
            sub.add_argument("--arch")
            sub.add_argument("--cann-version")
            sub.add_argument("--read-only", action="store_true")
            sub.add_argument("--json", action="store_true", dest="json_output")
            sub.add_argument("--paths", nargs="+", required=True)
            sub.add_argument("--follow-links", nargs="+", default=[])
            sub.add_argument("--max-bytes", type=int, default=128 * 1024)
        if name == "prepare":
            sub.add_argument("--archive-url")
            sub.add_argument("--platform")
            sub.add_argument("--arch")
            sub.add_argument("--cann-version")
            sub.add_argument("--cache", type=Path)
            sub.add_argument("--session-id")
            sub.add_argument("--refresh", action="store_true")
        if name == "search":
            sub.add_argument("--no-prepare", action="store_true")
            sub.add_argument("--archive-url")
            sub.add_argument("--platform")
            sub.add_argument("--arch")
            sub.add_argument("--cann-version")
            sub.add_argument("--session-id")
            sub.add_argument("--refresh", action="store_true")
            sub.add_argument("--stage")
            sub.add_argument("--operation")
            sub.add_argument("--category")
            sub.add_argument("--api-class", dest="api_class")
            sub.add_argument("--dtype")
            sub.add_argument("--kw")
            sub.add_argument("--convert", nargs=2, metavar=("SRC", "DST"))
            sub.add_argument("--feature")
            sub.add_argument("--changed-in", dest="changed_in")
            sub.add_argument("--api")
            sub.add_argument("--deps-of", dest="deps_of")
            sub.add_argument("--kind")
            sub.add_argument("--reverse", action="store_true")
            sub.add_argument("--param")
            sub.add_argument("--enum")
            sub.add_argument("--gap")
            sub.add_argument("--keywords", nargs="+")
            sub.add_argument("--limit", type=int)
            sub.add_argument("--view", choices=("full", "summary"), default="full")
            sub.add_argument("--output", type=Path)
    return parser


def _filters_from_args(args):
    filters = {}
    for name in STRING_FILTERS:
        value = getattr(args, name, None)
        if value is not None:
            filters[name] = value
    if getattr(args, "convert", None):
        filters["convert"] = list(args.convert)
    if getattr(args, "reverse", None):
        filters["reverse"] = True
    if getattr(args, "keywords", None):
        filters["keywords"] = list(args.keywords)
    if getattr(args, "limit", None) is not None:
        filters["limit"] = args.limit
    return filters


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
        if args.command == "search" and args.no_prepare and args.output:
            raise ValueError("--no-prepare returns stdout only; --output would write a result file")
        output = (query_output_path(args.output, args.knowledge_root, args.component, args.registry)
                  if args.command == "search" and args.output else None)
        if args.command == "capabilities":
            result = capabilities(args.knowledge_root, args.component, args.registry)
            code = 0
        elif args.command == "prepare":
            result = prepare(
                args.knowledge_root,
                component=args.component,
                registry=args.registry,
                archive_url=args.archive_url,
                platform=args.platform,
                arch=args.arch,
                version=args.cann_version,
                cache=args.cache,
                session_id=args.session_id,
                refresh=args.refresh,
                publish=True,
            )
            code = 0 if result.get("status") == "ready" else 2 if result.get("status") == "error" else 1
        elif args.command == "read":
            bundle = read_evidence(args.knowledge_root, args.result, args.paths,
                                   follow_links=args.follow_links, max_bytes=args.max_bytes,
                                   component=args.component, registry=args.registry, read_only=args.read_only,
                                   source_commit=args.source_commit, platform=args.platform,
                                   version=args.cann_version, arch=args.arch)
            if not args.json_output:
                print(render_evidence(bundle))
                return 0
            result, code = bundle, 0
        else:
            result = search(
                args.knowledge_root,
                component=args.component,
                registry=args.registry,
                filters=_filters_from_args(args),
                platform=args.platform,
                arch=args.arch,
                version=args.cann_version,
                archive_url=args.archive_url,
                session_id=args.session_id,
                refresh=args.refresh,
                no_prepare=args.no_prepare,
            )
            code = 0 if result.get("schema") else 1 if result.get("status") == "not_ready" else 2
            result = result_view(result, args.view)
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n"
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as stream:
                stream.write(encoded)
        print(encoded, end="")
        return code
    except ComponentUnavailable as exc:
        print(json.dumps(status_payload("unavailable", str(exc))))
        return 2
    except TargetNotReady as exc:
        print(json.dumps(status_payload("not_ready", str(exc))))
        return 1
    except PREPARE_ERRORS as exc:
        print(json.dumps(error_payload(exc)))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
