"""Knowledge-root resolution and audit-safe file helpers."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import tempfile
from html import escape
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote


ENV_KEY = "CANNBOT_KNOWLEDGE_ROOT"
PLATFORM_ENV_KEY = "CANNBOT_KNOWLEDGE_PLATFORM"


def local_markdown_link(title: str, path: str | Path) -> str:
    """Format a selected local file without turning path characters into URL syntax."""
    label = escape(" ".join(title.splitlines()), quote=False)
    label = label.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return f"[{label}](<{quote(str(path), safe='/ ')}>)"


class Audit:
    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []

    def error(self, code: str, location: str, message: str) -> None:
        self.errors.append({"code": code, "location": location, "message": message})


def read_json(path: Path, audit: Audit, location: str) -> dict[str, Any]:
    if not path.is_absolute():
        audit.error("path.absolute", location, "path must be absolute")
        return {}
    if not path.is_file():
        audit.error("path.exists", location, f"file does not exist: {path}")
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        audit.error("json.invalid", location, str(exc))
        return {}
    if not isinstance(value, dict):
        audit.error("json.object", location, "top-level JSON must be an object")
        return {}
    return value


def nonempty(value: Any, audit: Audit, location: str) -> str:
    if not isinstance(value, str) or not value.strip():
        audit.error("value.string", location, "must be a non-empty string")
        return ""
    return value.strip()


def canonical_json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def extract_knowledge_root(argv: Iterable[str]) -> tuple[list[str], str | None]:
    """Remove a global --knowledge-root option accepted anywhere in argv."""
    values = list(argv)
    cleaned: list[str] = []
    roots: list[str] = []
    index = 0
    while index < len(values):
        value = values[index]
        if value == "--knowledge-root":
            if index + 1 >= len(values):
                raise ValueError("--knowledge-root requires a path")
            roots.append(values[index + 1])
            index += 2
            continue
        if value.startswith("--knowledge-root="):
            roots.append(value.split("=", 1)[1])
            index += 1
            continue
        cleaned.append(value)
        index += 1
    if any(not value.strip() for value in roots):
        raise ValueError("--knowledge-root must not be empty")
    if len(set(roots)) > 1:
        raise ValueError("conflicting --knowledge-root values")
    return cleaned, roots[0] if roots else None


def _decode_ansi_c_chunk(text: str, start: int) -> tuple[bytes, int]:
    """Decode a Bash $'...' ANSI-C quoted segment starting after $'."""
    out = bytearray()
    i = start
    n = len(text)
    escapes = {
        "a": b"\a", "b": b"\b", "e": b"\x1b", "E": b"\x1b",
        "f": b"\f", "n": b"\n", "r": b"\r", "t": b"\t",
        "v": b"\v", "\\": b"\\", "'": b"'", '"': b'"', "?": b"?",
    }
    while i < n:
        ch = text[i]
        if ch == "'":
            return bytes(out), i + 1
        if ch != "\\":
            out.extend(ch.encode("utf-8", "surrogateescape"))
            i += 1
            continue
        i += 1
        if i >= n:
            raise ValueError("unterminated ANSI-C escape")
        esc = text[i]
        if esc in escapes:
            out.extend(escapes[esc])
            i += 1
        elif esc in "01234567":
            end = i
            while end < min(n, i + 3) and text[end] in "01234567":
                end += 1
            out.append(int(text[i:end], 8) & 0xFF)
            i = end
        elif esc == "x":
            end = i + 1
            while end < min(n, i + 3) and text[end] in "0123456789abcdefABCDEF":
                end += 1
            if end == i + 1:
                raise ValueError("invalid \\x escape in ANSI-C string")
            out.append(int(text[i + 1 : end], 16))
            i = end
        elif esc in ("u", "U"):
            width = 4 if esc == "u" else 8
            j = i + 1
            while j < min(n, i + 1 + width) and text[j] in "0123456789abcdefABCDEF":
                j += 1
            if j == i + 1:
                raise ValueError(f"invalid \\{esc} escape in ANSI-C string")
            out.extend(chr(int(text[i + 1 : j], 16)).encode("utf-8", "surrogateescape"))
            i = j
        else:
            out.extend(("\\" + esc).encode("utf-8", "surrogateescape"))
            i += 1
    raise ValueError("no closing quotation for ANSI-C string")


def _split_env_tokens(line: str) -> list[str]:
    if "$'" not in line:
        return shlex.split(line, comments=True, posix=True)
    tokens: list[str] = []
    buf: bytearray | None = None
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if buf is None:
            if ch.isspace():
                i += 1
                continue
            if ch == "#":
                break
            buf = bytearray()
        if ch.isspace():
            tokens.append(buf.decode("utf-8", "surrogateescape"))
            buf = None
            i += 1
        elif line[i : i + 2] == "$'":
            chunk, i = _decode_ansi_c_chunk(line, i + 2)
            buf.extend(chunk)
        elif ch == "'":
            end = line.find("'", i + 1)
            if end == -1:
                raise ValueError("no closing quotation")
            buf.extend(line[i + 1 : end].encode("utf-8", "surrogateescape"))
            i = end + 1
        elif ch == '"':
            i += 1
            while i < n and line[i] != '"':
                if line[i] == "\\" and i + 1 < n and line[i + 1] in ('"', "\\", "$", "`"):
                    buf.extend(line[i + 1].encode("utf-8", "surrogateescape"))
                    i += 2
                else:
                    buf.extend(line[i].encode("utf-8", "surrogateescape"))
                    i += 1
            if i >= n:
                raise ValueError("no closing quotation")
            i += 1
        elif ch == "\\" and i + 1 < n:
            buf.extend(line[i + 1].encode("utf-8", "surrogateescape"))
            i += 2
        else:
            buf.extend(ch.encode("utf-8", "surrogateescape"))
            i += 1
    if buf is not None:
        tokens.append(buf.decode("utf-8", "surrogateescape"))
    return tokens


def _project_env_value(path: Path, key: str = ENV_KEY) -> str | None:
    try:
        lines = path.read_bytes().decode("utf-8", "surrogateescape").split("\n")
    except OSError as exc:
        raise ValueError(f"cannot read knowledge-root config {path}: {exc}") from exc
    configured: str | None = None
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            tokens = _split_env_tokens(stripped)
        except ValueError as exc:
            raise ValueError(f"invalid shell syntax in {path}: {exc}") from exc
        if tokens and tokens[0] == "export":
            tokens = tokens[1:]
        for token in tokens:
            name, sep, value = token.partition("=")
            # Only leading assignments count. Arguments to commands are not settings.
            if not sep or not name.isascii() or not name.isidentifier():
                break
            if name == key:
                configured = value
    return configured


def project_env_value(key: str) -> str | None:
    """Return a project config value, preferring the process environment."""
    configured = (os.environ.get(key) or "").strip()
    if configured:
        return configured
    for parent in (Path.cwd(), *Path.cwd().parents):
        env_file = parent / ".cannbot" / "knowledge.env"
        if env_file.is_file():
            value = (_project_env_value(env_file, key) or "").strip()
            if value:
                return value
            break
    return None


def resolve_root(explicit: str | None, script_file: str | Path) -> Path:
    def validated(source: str, candidate: Path) -> Path:
        root = candidate.expanduser().resolve()
        if (root / "knowledge").is_dir() and (
            root / "governance/schemas/registries.yaml"
        ).is_file():
            return root
        raise ValueError(f"invalid cannbot-knowledge root from {source}: {root}")

    if explicit:
        return validated("--knowledge-root", Path(explicit))
    if os.environ.get(ENV_KEY):
        return validated(ENV_KEY, Path(os.environ[ENV_KEY]))
    for parent in (Path.cwd(), *Path.cwd().parents):
        env_file = parent / ".cannbot" / "knowledge.env"
        if env_file.is_file():
            value = _project_env_value(env_file)
            if value:
                candidate = Path(value)
                if not candidate.is_absolute():
                    candidate = env_file.parent / candidate
                return validated(str(env_file), candidate)
            break
    return validated("skill location", Path(script_file).resolve().parents[4])


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def repository_state(root: Path) -> dict[str, Any]:
    commit = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        check=False,
        capture_output=True,
        text=True,
    )
    return {
        "commit": commit.stdout.strip() if commit.returncode == 0 else None,
        "dirty": bool(status.stdout) if status.returncode == 0 else None,
    }


def atomic_create_bytes(target: Path, payload: bytes) -> None:
    """Atomically create target and refuse to replace any existing entry."""
    target = target.expanduser()
    # Resolve parents only: resolving the leaf would follow a dangling symlink
    # and create its referent instead of rejecting the existing directory entry.
    target = target.parent.resolve() / target.name
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        descriptor, name = tempfile.mkstemp(
            prefix=target.name + ".",
            suffix=".tmp",
            dir=target.parent,
        )
        temporary = Path(name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError as exc:
            raise ValueError(f"refusing to overwrite receipt: {target}") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def atomic_create_json(target: Path, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    atomic_create_bytes(target, encoded)
