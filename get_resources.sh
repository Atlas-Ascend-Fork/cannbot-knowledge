#!/usr/bin/env bash
# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# This program is free software, you can redistribute it and/or modify it under the terms and conditions of
# CANN Open Software License Agreement Version 2.0 (the "License").
# Please refer to the License for details. You may not use this file except in compliance with the License.
# THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND, EITHER EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT, MERCHANTABILITY, OR FITNESS FOR A PARTICULAR PURPOSE.
# See LICENSE in the root of the software repository for the full text of the License.
# ----------------------------------------------------------------------------------------------------------

# Restore rolling documentation and registered commit-pinned source worktrees.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PYTHON_BIN="${CANNBOT_PYTHON:-python3}"
RESOURCE_SCOPE="--all"
REFRESH_DOCS=false

usage() {
  echo "usage: get_resources.sh [--all|--docs|--code] [--refresh]"
}

for option in "$@"; do
  case "$option" in
    --all|--docs|--code) RESOURCE_SCOPE="$option" ;;
    --refresh) REFRESH_DOCS=true ;;
    --help|-h) usage; exit 0 ;;
    *) echo "unknown resource option: $option" >&2; usage >&2; exit 2 ;;
  esac
done
if [[ "$RESOURCE_SCOPE" == "--code" && "$REFRESH_DOCS" == "true" ]]; then
  echo "--refresh applies only to documentation" >&2
  exit 2
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || {
  echo "Missing Python interpreter: $PYTHON_BIN" >&2
  exit 1
}

fetch_documents() (
for required_command in curl tar mktemp; do
  command -v "$required_command" >/dev/null 2>&1 || {
    echo "Missing required command: $required_command" >&2
    exit 1
  }
done

TARGET_DIR="$SCRIPT_DIR/cann-docs-raw"
REGISTRIES="$SCRIPT_DIR/governance/schemas/registries.yaml"
REPAIR_SCRIPT="$SCRIPT_DIR/.agents/skills/knowledge-ingest/scripts/repair_fixed_archive.py"

if [[ ! -f "$REGISTRIES" ]]; then
  echo "Missing governance registry: $REGISTRIES" >&2
  exit 1
fi

URL=$("$PYTHON_BIN" - "$REGISTRIES" <<'PYTHON'
import re
import sys
from pathlib import Path

import yaml

source = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))["local_sources"]["cann_docs_raw"]
url = source.get("archive_url")
if not isinstance(url, str) or not re.fullmatch(r"https://[^\s/?#@]+/[^\s#]+", url):
    raise SystemExit("local_sources.cann_docs_raw requires an HTTPS archive_url")
print(url)
PYTHON
)

repair_published_code_links() {
  local source_root="$1/asc-devkit/docs/zh"
  [[ -d "$source_root" ]] || return 0
  if [[ ! -f "$REPAIR_SCRIPT" ]]; then
    echo "Missing fixed archive repair script: $REPAIR_SCRIPT" >&2
    exit 1
  fi
  "$PYTHON_BIN" "$REPAIR_SCRIPT" sync --source-root "$source_root"
}

write_complete_marker() {
  printf 'archive_url=%s\nprepared_at=%s\n' \
    "$URL" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" > "$1/.complete"
}

if [[ -e "$TARGET_DIR" || -L "$TARGET_DIR" ]]; then
  if [[ -L "$TARGET_DIR" || ! -d "$TARGET_DIR" || \
        -L "$TARGET_DIR/.complete" || ! -f "$TARGET_DIR/.complete" ]]; then
    echo "Refusing to overwrite incomplete source directory: $TARGET_DIR" >&2
    exit 1
  fi
  # Older completed caches recorded hashes. They remain reusable without hash checks.
  if ! grep -Fqx "archive_url=$URL" "$TARGET_DIR/.complete" \
     && ! grep -q '^archive_sha256=' "$TARGET_DIR/.complete"; then
    echo "Documentation source URL does not match Registry: $TARGET_DIR" >&2
    exit 1
  fi
  if [[ "$REFRESH_DOCS" != "true" ]]; then
    repair_published_code_links "$TARGET_DIR"
    write_complete_marker "$TARGET_DIR"
    echo "Reusing completed cann-docs-raw/. Use --docs --refresh to download current documents."
    exit 0
  fi
fi

TEMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/cannbot-docs.XXXXXX")
trap 'rm -rf "$TEMP_DIR"' EXIT
TMP_TAR="$TEMP_DIR/Ascend-cann-docs-examples.tar.gz"
EXTRACT_DIR="$TEMP_DIR/extracted"
echo "Downloading current Ascend documentation ..."
# Behind a TLS-inspecting proxy the certificate chain is not in the system store;
# curl then exits with a TLS/network code. The documentation snapshot is
# supplementary (cards and the search index live in the repository), so a failed
# download warns and skips instead of aborting the whole installation. Users who
# need the snapshot can point curl at their proxy CA or opt into an insecure run.
CURL_OPTIONS=(-fSL)
if [[ -n "${CANNBOT_KNOWLEDGE_CURL_CAINFO:-}" ]]; then
  CURL_OPTIONS+=(--cacert "${CANNBOT_KNOWLEDGE_CURL_CAINFO}")
fi
if [[ "${CANNBOT_KNOWLEDGE_ALLOW_INSECURE:-0}" == "1" ]]; then
  CURL_OPTIONS+=(-k)
fi
CURL_STATUS=0
curl "${CURL_OPTIONS[@]}" -o "$TMP_TAR" "$URL" || CURL_STATUS=$?
if [[ "$CURL_STATUS" -ne 0 ]]; then
  case "$CURL_STATUS" in
    5|6|7|28|35|51|58|60)
      echo "WARNING: documentation download failed (curl exit $CURL_STATUS: TLS or network). Skipping cann-docs-raw; knowledge cards and the search index are still prepared." >&2
      echo "         Set CANNBOT_KNOWLEDGE_CURL_CAINFO to your proxy CA, or CANNBOT_KNOWLEDGE_ALLOW_INSECURE=1, then re-run: bash get_resources.sh --docs --refresh" >&2
      exit 0
      ;;
    *)
      echo "Documentation download failed (curl exit $CURL_STATUS)" >&2
      exit "$CURL_STATUS"
      ;;
  esac
fi
mkdir -p "$EXTRACT_DIR"
tar -xzf "$TMP_TAR" -C "$EXTRACT_DIR"
[[ -d "$EXTRACT_DIR/asc-devkit/docs/zh" ]] || {
  echo "Downloaded archive has no asc-devkit/docs/zh directory" >&2
  exit 1
}
repair_published_code_links "$EXTRACT_DIR"
write_complete_marker "$EXTRACT_DIR"
if [[ -d "$TARGET_DIR" ]]; then
  mv "$TARGET_DIR" "$TEMP_DIR/previous"
fi
if ! mv "$EXTRACT_DIR" "$TARGET_DIR"; then
  [[ ! -d "$TEMP_DIR/previous" ]] || mv "$TEMP_DIR/previous" "$TARGET_DIR"
  exit 1
fi
echo "Done. Documentation restored to $TARGET_DIR/"
)

if [[ "$RESOURCE_SCOPE" != "--code" ]]; then
  fetch_documents
fi
if [[ "$RESOURCE_SCOPE" != "--docs" ]]; then
  # Code snapshots are restored with git. A transient fetch/clone error used to
  # abort the whole consumer, leaving the plugin without knowledge cards or an
  # index even though the checkout in the repository is complete. Retry once,
  # then continue with whatever was restored: the cards and the search index do
  # not depend on these worktrees.
  SOURCE_RESOURCES="$SCRIPT_DIR/.agents/skills/knowledge-ingest/scripts/source_resources.py"
  RESOURCE_STATUS=0
  "$PYTHON_BIN" "$SOURCE_RESOURCES" --knowledge-root "$SCRIPT_DIR" fetch || RESOURCE_STATUS=$?
  if [[ "$RESOURCE_STATUS" -ne 0 ]]; then
    echo "WARNING: code resource fetch failed (exit $RESOURCE_STATUS); retrying once ..." >&2
    RESOURCE_STATUS=0
    "$PYTHON_BIN" "$SOURCE_RESOURCES" --knowledge-root "$SCRIPT_DIR" fetch || RESOURCE_STATUS=$?
  fi
  if [[ "$RESOURCE_STATUS" -ne 0 ]]; then
    echo "WARNING: code resource fetch still failing (exit $RESOURCE_STATUS); continuing without the source snapshots. Knowledge cards and the search index are unaffected." >&2
    echo "         Re-run later with: bash get_resources.sh --code" >&2
  fi
fi
