# 只读发布部署（CANNBOT_MCP_READONLY）

默认 Docker Compose 和源码脚本 `platform-start.sh` 已自动构建、校验并预热只读 FTS5 快照，见[部署步骤](DEPLOYMENT.md)。以下流程适合提前构建并显式指定版本的部署。使用同一服务镜像，日志与认证卷沿用原配置。

## 部署入口选择

| `CANNBOT_MCP_READONLY` | 行为 |
|---|---|
| 未设置或空 | 进程内引擎默认在 `artifacts/mcp-cache/` 准备独立快照，再以只读模式运行。无需填写任何 `EXPECTED_*` 参数 |
| `on` | 直接绑定预先准备的只读目录，需要提交、内容指纹，加速时还需要文件摘要 |
| `off` | 沿用普通索引与逐次校验。显式指定 `subprocess` 引擎且不设置该开关时也使用普通索引 |

直接运行 `server.py` 不自动准备快照，只有显式设置 `on` 时才使用下述固定版本模式。

## 发布目录准备

发布目录需要满足以下条件。

1. **处于目标提交且工作区干净**：索引记录的提交必须等于目录的 `HEAD`，且索引不能是在未提交改动上构建的。
2. **索引已在目录内就地构建**：`artifacts/indexes/knowledge.sqlite3` 与知识卡同一提交、同一份文件（记录了每张卡的 mtime）。拷贝发布目录时必须保留 mtime（`rsync -a`、`cp -a`），否则校验判定卡片已变更而拒绝启动。确保容器 UID 1000 能读取检出、Git 元数据及索引。
3. **整个目录只读**：以只读方式挂载（Docker `:ro`、K8s `readOnly: true`），或对目录去除写权限并由非 root 用户运行。服务器会逐项核实发布根目录、`knowledge/` 与 `governance/` 全部文件与子目录、`artifacts/`、`artifacts/indexes/` 以及索引文件。

将 RELEASE_DIR 设为独立检出目录的绝对路径，在知识库仓库根目录执行构建与完整校验。提交和内容指纹从校验返回的元数据中取值。

```bash
python3 .agents/skills/knowledge-query/scripts/knowledge_index.py \
  --knowledge-root "$RELEASE_DIR" build
python3 .agents/skills/knowledge-query/scripts/knowledge_index.py \
  --knowledge-root "$RELEASE_DIR" verify --level full --json
# .index.repository_state.commit  -> CANNBOT_MCP_EXPECTED_COMMIT
# .index.content_fingerprint      -> CANNBOT_MCP_EXPECTED_FINGERPRINT
```

### 可选的 MCP 专用 FTS5 索引

每个发布目录只保留一个 `artifacts/indexes/knowledge.sqlite3`。默认构建普通格式。要启用加速，请在新的独立目录中执行上面两条命令，并给 `build` 和 `verify` 都加上 `--fts5`。构建在临时文件中同时写入基础表和 trigram 倒排索引，成功后原子替换目标文件。请为完整校验的临时副本和上一版本的回退目录预留空间。不要在正在提供服务的目录中重建索引。

构建和运行环境均需支持 SQLite FTS5 trigram 及外部内容校验。完整校验在临时副本上执行 `integrity-check`（`rank=1`），比对倒排内容及文档映射。只有 `verify --fts5 --level full --json` 成功后才从 `.index.verified_sha256` 取受信任摘要。Compose 使用 `EXPECTED_FTS5_SHA256`，直接启动使用 `CANNBOT_MCP_EXPECTED_FTS5_SHA256`。不要从待启动文件重新计算期望值。请保存每个版本的校验结果，切换和回退时使用对应版本的摘要。

普通格式必须留空摘要。加速格式必须提供整个 SQLite 文件的摘要，缺失、错误或格式不匹配时拒绝启动。服务运行中核对文件身份。文件缺失、身份不符或未只读挂载时拒绝使用该版本。基础查询、短于三个字符和含 NUL 的字面量保留原匹配路径，符合条件的字面量与短语用 FTS5 缩小候选后仍执行原子串匹配与评分。

## 启动

### Docker Compose

在本目录（`mcp-server/docker/`）执行，`tokens.env` 的生成方式与默认部署相同。

```bash
export RELEASE_DIR=/path/to/release            # 同一个已预构建索引的发布目录
export EXPECTED_COMMIT="$(git -C "$RELEASE_DIR" rev-parse HEAD)"
export EXPECTED_FINGERPRINT="替换为完整校验返回的内容指纹"
docker compose -f compose.readonly.yaml up -d --build
```

`compose.readonly.yaml` 与默认部署使用同一镜像、同一容器名、同一端口与同一日志/认证卷，因此两者是二选一的部署形态，不会同时运行。发布目录整体以 `:ro` 挂载，不再挂载可写的索引卷。

### 平台脚本 / 直接启动

`platform-start.sh` 与 `docker-entrypoint.sh` 在 `CANNBOT_MCP_READONLY=on` 时跳过索引校验、采纳与重建，也不创建 `artifacts/`、不修改发布目录属主，直接启动服务器。HTTP 所需的其他变量（`CANNBOT_MCP_PUBLIC_URL`、认证配置等）与默认部署一致。

```bash
export CANNBOT_MCP_READONLY=on
export CANNBOT_MCP_EXPECTED_COMMIT="$(git rev-parse HEAD)"
export CANNBOT_MCP_EXPECTED_FINGERPRINT="替换为完整校验返回的内容指纹"
bash mcp-server/platform-start.sh
```

服务器在启动日志中打印绑定的版本。

```text
cannbot-mcp: bound read-only release (commit <提交>, content_fingerprint <指纹>, <卡片数> cards, fts5=False)
```

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `CANNBOT_MCP_READONLY` | 未设置 | 使用本页的手工绑定流程时设为 `on` |
| `CANNBOT_MCP_EXPECTED_COMMIT` | 空 | 期望的 40 位提交。设置后要求索引记录的提交与之相同、目录 `HEAD` 与之相同，且索引不是在未提交改动上构建 |
| `CANNBOT_MCP_EXPECTED_FINGERPRINT` | 空 | 期望的索引 `content_fingerprint`。设置后要求与索引 meta 一致 |
| `CANNBOT_MCP_EXPECTED_FTS5_SHA256` | 空 | 启用 FTS5 的 knowledge.sqlite3 完整验证后的文件摘要，64 位小写十六进制。仅适用于只读模式 |

**手工绑定的版本必须提供提交与内容指纹**。发布目录需要独立、可读的 Git 元数据。服务启动后，宿主机应保持已发布目录不变，更新时切换到新的独立目录。

## 就绪确认

| 端点 | 用途 | 说明 |
|---|---|---|
| `GET /health` | 存活探活 | 固定返回 `{"status":"ok"}`，行为与默认部署相同 |
| `GET /ready` | 版本就绪 | 无认证、不参与限流与调用日志。网关挂载前缀下同样可用（如 `/<前缀>/ready`） |

只读发布模式就绪时返回 200。

```json
{"status": "ready", "readonly": true, "version": {"commit": "<提交>", "content_fingerprint": "<指纹>", "governance_fingerprint": "<治理指纹>", "card_count": 1234, "fts5": null}}
```

核对 `version.commit`、`version.content_fingerprint` 和 `version.fts5`。普通索引的 `fts5` 为 null，加速索引为 1。服务器存活期间，若索引缺失、权限检查失败或索引身份发生变化，`/ready` 返回 503。

```json
{"status": "not_ready", "readonly": true, "reason": "index_unavailable", "field": "index"}
```

`reason` 为 `index_unavailable`（索引不可用或可写）或 `index_changed`（索引身份与绑定值不同），`field` 指出变化的字段。普通索引的可变模式下 `/ready` 始终返回 `{"status": "ready", "readonly": false}`。

## 启动校验与失败处理

启动校验失败时服务器打印原因并以退出码 2 退出，容器随之退出并由重启策略重试。服务不会就绪，也不会读取新旧混合的数据。

| 日志原因 | 处理 |
|---|---|
| `knowledge index is not usable as a read-only release` | 发布目录缺少可用索引，或卡片相对索引已变更。在独立目录重建并校验索引后重新发布。启动过程不会代为重建或采纳 |
| `read-only release commit mismatch` | `CANNBOT_MCP_EXPECTED_COMMIT` 与索引记录的提交或目录 `HEAD` 不一致。确认发布目录检出的是目标提交，且索引由该提交构建 |
| `read-only release index was built from a dirty working tree` | 在未提交改动上构建了索引。回到干净提交重新构建索引 |
| `read-only release fingerprint mismatch` | `CANNBOT_MCP_EXPECTED_FINGERPRINT` 与索引不一致。重新读取指纹并核对目标版本 |
| `read-only release is writable by this process` | 发布目录对服务器进程可写。改为只读挂载，或去除写权限并以非 root 用户运行（root 在可写文件系统上始终视为可写） |
| `invalid CANNBOT_MCP_READONLY=...` | 开关取值只能为空、`off` 或 `on` |

容器内服务器以 uid 1000 运行。发布目录属主不是该用户时，Git 默认拒绝读取其 `HEAD`，启动脚本已通过环境配置仅对发布目录放行，不写入发布目录。

## 行为边界

- 只读发布要求使用进程内引擎。预热后复用治理配置与发现结果，搜索和读卡分别在各自的只读事务内核对版本。读卡同时核对目标卡片的内容摘要。
- 认证状态与调用日志继续写入各自的可写位置（`/data/auth`、`/data/logs` 或对应环境变量指定的目录），不写入发布目录。
- 固定只读部署不运行 `deploy.py`，因此不准备组件目标。启用 `CANNBOT_MCP_COMPONENT_SEARCH=on` 时，组件入口、注册表和缓存仍从 `RELEASE_DIR` 这一原始知识根解析，服务只使用该目录 `artifacts/` 下已发布并通过组件只读校验的结果。Docker 固定只读部署挂载的是整个 `RELEASE_DIR`，不是默认 Docker 部署的索引卷，因此组件资源必须已经包含在该目录中；需要新目标时，先在 `RELEASE_DIR` 内经托管部署或组件 CLI 的 `prepare` 发布，再重启。组件缓存独立于知识卡快照，不受 `CANNBOT_MCP_EXPECTED_*` 校验约束。

## 手动更新与回退

1. 保留当前目录和启动参数，在新的独立检出中构建索引并完成校验。运行中的服务继续读取原目录。
2. 按上面的启动步骤更新目录、提交、内容指纹和 FTS5 摘要。普通格式需清空旧摘要。源码部署从新目录重启进程，Docker 部署用新的 `RELEASE_DIR` 重新创建容器。单实例重启期间服务会短暂中断。
3. 核对 `/ready` 返回的版本，并验证 `discover`、`search`、`read_card`。如未通过，手动恢复上一版本的目录和启动参数，重新启动并复核。
