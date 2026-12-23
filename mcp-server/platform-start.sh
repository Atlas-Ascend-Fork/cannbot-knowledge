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
# 默认由非 root 用户准备并绑定独立只读 FTS5 快照。显式 on 使用预构建目录，
# off 或诊断用 subprocess 沿用普通索引校验、采纳和重建流程。

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INDEX_CLI="${REPO_ROOT}/.agents/skills/knowledge-query/scripts/knowledge_index.py"
ADOPT_CLI="${REPO_ROOT}/mcp-server/index_adopt.py"

# Unset selects managed deployment. Explicit on/off retain the two original paths.
export CANNBOT_KNOWLEDGE_ROOT="${CANNBOT_KNOWLEDGE_ROOT:-$REPO_ROOT}"
engine="${CANNBOT_MCP_ENGINE:-}"
if [ -z "${CANNBOT_MCP_READONLY:-}" ] && [ "${engine,,}" != subprocess ]; then
    exec python3 -B "${REPO_ROOT}/mcp-server/deploy.py"
fi
mode="${CANNBOT_MCP_READONLY:-off}"
case "${mode,,}" in
    on|off) export CANNBOT_MCP_READONLY="${mode,,}" ;;
    *) echo "invalid CANNBOT_MCP_READONLY (expected on or off)" >&2; exit 2 ;;
esac
if [ "$CANNBOT_MCP_READONLY" = "on" ]; then
    export PYTHONDONTWRITEBYTECODE=1
    # 发布目录的属主可能不是运行用户，Git 会拒绝读取其 HEAD；经环境配置仅放行该目录，不写发布目录。
    export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="${REPO_ROOT}"
    echo "[platform-start] read-only release mode; skipping index verify/adopt/rebuild" >&2
    exec python3 "${REPO_ROOT}/mcp-server/server.py" --transport http
fi

cd "${REPO_ROOT}"
if ! python3 "${INDEX_CLI}" --knowledge-root "${REPO_ROOT}" verify; then
    echo "[platform-start] verify failed; attempting content-aware index adoption" >&2
    if python3 "${ADOPT_CLI}" --knowledge-root "${REPO_ROOT}"; then
        if python3 "${INDEX_CLI}" --knowledge-root "${REPO_ROOT}" verify; then
            echo "[platform-start] persisted index adopted; skipping rebuild" >&2
        else
            echo "[platform-start] verify still failing after adoption; rebuilding in container" >&2
            python3 "${INDEX_CLI}" --knowledge-root "${REPO_ROOT}" build
        fi
    else
        echo "[platform-start] index not adoptable; rebuilding in container" >&2
        python3 "${INDEX_CLI}" --knowledge-root "${REPO_ROOT}" build
    fi
fi

exec python3 "${REPO_ROOT}/mcp-server/server.py" --transport http
