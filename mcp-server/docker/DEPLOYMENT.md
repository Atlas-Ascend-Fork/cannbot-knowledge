# Docker 一键部署

本目录提供 cannbot-knowledge MCP 服务器的 Docker 化部署：克隆本仓后生成令牌文件、`docker compose up -d --build`，两条命令即可对外提供团队共享的 HTTP 检索服务。服务器代码零修改——所有行为由环境变量驱动（完整清单见 [README.md](../README.md)），部署形态只增加容器层的初始化与持久化约定。

## 适用场景

- 给一个团队（建议 50 人以内）提供共享 MCP HTTP 端点，一人一令牌、按令牌限流与审计
- 被部署机不想安装 Python/uv 环境：检索索引在容器内自动构建与更新，宿主机只需要 Docker
- 本地单人 stdio 接入不经过容器，仍按 [README.md](../README.md) 启动；本文件只覆盖 HTTP 团队共享形态

服务器本体说明（工具列表、环境变量、日志格式、多实例边界）见 [README.md](../README.md)；客户端接入配置样例见 [MCP_CONFIG.md](../MCP_CONFIG.md)。

## 前置条件

- Docker Engine 与 Compose v2（`docker compose version` 可用）
- 本仓的一份检出（`git clone` 或已有副本），无需宿主 Python
- 宿主机 8090 端口空闲（被占用时见 FAQ）
- 运行 docker 的用户具备 daemon 访问权限（多数发行版需 `sudo usermod -aG docker <user>` 后重新登录）

## 三步部署

在本目录（`mcp-server/docker/`）内执行：

### 1. 生成令牌文件 tokens.env

先写入授权栈必配的 `CANNBOT_MCP_PUBLIC_URL`（客户端可达的对外地址，要求见下文「授权栈」节）：

```bash
echo 'CANNBOT_MCP_PUBLIC_URL=http://<对外地址>:8090' > tokens.env
```

静态令牌为可选引导通道（详见 [README.md](../README.md) 四轨认证一节），不需要时跳过——用户经 OAuth 接入、机器经自服务 API Key 接入。需要静态引导令牌时（首次部署引导/应急通道，`token:label` 逗号分隔）：

```bash
# 单人（无需宿主 Python）
printf 'CANNBOT_MCP_TOKENS=cbk_%s:user1\n' "$(openssl rand -hex 32)" >> tokens.env

# 或 50 人
for i in $(seq 1 50); do printf 'cbk_%s:user%02d\n' "$(openssl rand -hex 32)" "$i"; done \
  | paste -sd, | sed 's/^/CANNBOT_MCP_TOKENS=/' >> tokens.env
```

`tokens.env` 已被仓库 `.gitignore` 忽略，令牌绝不入库。文件里还可以追加其他 `CANNBOT_*` 变量（如 `CANNBOT_MCP_RATE_LIMIT`），`env_file` 会整体注入容器。

### 2. 启动

```bash
mkdir -p "${KNOWLEDGE_ROOT:-../..}/artifacts"   # 索引卷挂载点，须在宿主检出的仓库内预建
docker compose up -d --build
```

> 检索索引卷挂在 `:ro` 知识仓 bind 之下的 `artifacts/`；该目录被 gitignore，全新克隆不带它，而 Docker 29.x 在只读层上无法为嵌套卷创建挂载点，缺这一步 `up` 会报 `mkdirat ... artifacts: read-only file system`。已有 `artifacts/` 的旧部署无需关心。

首次部署或从旧镜像升级时，请执行上面的 `--build` 命令更新容器入口。入口在索引卷内准备只读快照，完整校验单库 FTS5 索引后预热。构建时间取决于语料和资源配额，请为启动探针预留时间。用 `docker compose logs -f cannbot-mcp` 观察进度，用 `GET /ready` 核对 `readonly=true` 和 `version.fts5=1`。

### 3. 验证

```bash
curl -s -X POST http://127.0.0.1:8090/mcp \
  -H "Authorization: Bearer cbk_<你的令牌>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"discover","arguments":{}}}'
```

返回各维度真实覆盖计数即部署成功；令牌错误返回 401。启用组件检索后，把请求中的 `name` 换成 `query_ascendc_capi`、`arguments` 换成 `{"platform":"950","cann_version":"9.2.0","api":"asc_abs"}` 可验证组件工具，返回组件原生结果即已就绪。随后按 [MCP_CONFIG.md](../MCP_CONFIG.md) 的通用 HTTP 远程接入一节，把团队客户端指向 `http://<host>:8090/mcp`，每人使用自己的令牌。

## 架构

```text
宿主机                                    容器 cannbot-mcp
──────────────────────────────────       ─────────────────────────────────────
cannbot-knowledge 检出 ──(bind, :ro)──►  /data/repo        知识卡+治理+脚本，只读
Docker 卷 cannbot-mcp-index ──────────►  /data/repo/artifacts   检索索引（容器内构建）
Docker 卷 cannbot-mcp-logs  ──────────►  /data/logs        JSONL 调用日志
Docker 卷 cannbot-mcp-auth  ──────────►  /data/auth        认证状态（会话/API key/签名密钥/StateStore）
宿主机 8090 ◄───────────────────────────  0.0.0.0:8090      MCP HTTP 端点
```

- **知识仓只读**：`/data/repo` 以 `:ro` 挂载，容器内任何进程写入（`artifacts` 卷除外）都会得到 `Read-only file system`。这把服务器"对知识仓严格只读"的代码约束在系统层面再锁一次。
- **认证状态持久化**：entrypoint 把 `CANNBOT_MCP_AUTH_DB` 固定到 `/data/auth` 卷（设备码/授权码会话、API key 库、StateStore、`auth.key` 签名密钥都在该目录），容器重建/重启后已签发令牌与已生成 API key 全部存活。未配置该卷时状态会落进容器层，重建即丢——不要删这个挂载。密钥轮换或在镜像重建间保持令牌有效：在 `tokens.env` 显式设置 `CANNBOT_MCP_AUTH_SECRET`（env 优先于 key 文件）。
- **启动流程**。入口准备日志、认证与索引卷后，切换到 UID 1000。首次部署将知识和治理文件复制到卷内 `mcp-cache/`，构建并完整验证一个 SQLite 索引。服务使用只读副本，主机上的源码和本地 Skill 索引不变。已验证缓存通过检查时会打印 `reusing verified FTS5 snapshot`。同一缓存仅供一个运行实例使用。
- **容量与恢复**。为新旧两份快照及完整校验时的临时数据库留足空间。若异常退出遗留 `build-*` 或出现 `unexpected deployment cache`，先停服务，隔离该索引卷中的 `mcp-cache/` 后重新启动。请保留认证卷和日志卷。
- **init: true**：容器内微型 init 进程收割僵尸进程；默认 in-process 检索引擎不逐调用 fork 子进程，但显式切回 `CANNBOT_MCP_ENGINE=subprocess` 或诊断性子进程仍可能留下孤儿，长期运行保留兜底。
- **restart: unless-stopped**：Docker daemon 重启、宿主机重启、进程崩溃都自动拉起；只有手动 `docker stop` 过才不拉。

## 配置

| 配置 | 默认 | 说明 |
|---|---|---|
| `KNOWLEDGE_ROOT` | `../..`（compose 所在目录的上两级，即仓库根） | 知识仓位置。默认值让"克隆即用"零配置；仓不在该相对位置时，在 `mcp-server/docker/.env` 写 `KNOWLEDGE_ROOT=/path/to/repo`（该文件被 gitignore） |
| `PIP_INDEX_URL` | `https://pypi.org/simple` | 构建镜像时的 pip 源。网络到官方源慢时，在 `mcp-server/docker/.env` 写 `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`（或所在网络可达的内网镜像）后重新 `up -d --build` |
| 端口映射 | `8090:8090` | 宿主机端口冲突时改 `compose.yaml` 的 `ports` 左值，客户端地址同步调整 |
| 令牌与服务器行为 | — | `CANNBOT_MCP_TOKENS`、限流、子进程闸等全部环境变量见 [README.md](../README.md)，可写进 `tokens.env` 一并注入 |
| `CANNBOT_MCP_READONLY` | 未设置 | 默认自动准备 FTS5 只读快照。需要兼容普通索引时在 `tokens.env` 设为 `off`。手工预构建使用[固定只读部署](READONLY_RELEASE.md) |
| `CANNBOT_MCP_SUBPROC_TIMEOUT` | 镜像内固化为 `60` | 仅 `CANNBOT_MCP_ENGINE=subprocess` 模式生效的子进程超时;服务器默认 30 秒在慢查询下可能被打满,镜像默认放宽到 60;默认 in-process 引擎无子进程。可在 `tokens.env` 覆盖 |
| `CANNBOT_MCP_COMPONENT_SEARCH` | 未设置（关闭） | 组件检索开关。需要时在 `tokens.env` 写 `CANNBOT_MCP_COMPONENT_SEARCH=on` 并重新创建容器；不写入即保持关闭，工具列表仍为三个知识卡工具 |
| `CANNBOT_MCP_COMPONENT_TARGETS` | 空 | 开关开启时逐个准备的组件目标，例如 `CANNBOT_MCP_COMPONENT_TARGETS=[{"component":"ascendc-devkit","platform":"950","cann_version":"9.2.0"}]`。为空时只使用已发布的结果 |

## 日常运维

### 知识库更新（git pull → restart）

```bash
cd <仓库根> && git pull
docker restart cannbot-mcp
```

重启时入口按提交、知识与治理文件内容、索引摘要检查缓存。缓存过期或索引损坏时自动重建，完整校验失败则退出。运行期间不会定时拉取仓库，宿主机的改动在重启后生效。

### 令牌增删

编辑 `tokens.env` 后 `docker compose up -d`：compose 对比差异自动重建容器，索引与日志两个卷原样保留。

### 日志

```bash
docker exec cannbot-mcp ls /data/logs                  # calls-YYYY-MM-DD.jsonl 按天累积
docker volume inspect cannbot-mcp-logs                 # 卷在宿主机的真实路径
docker logs cannbot-mcp                                # 服务器自身 stderr
```

离线聚合分析（在仓库根执行；宿主机 Python 3 即可，仅标准库；卷目录为 root 属主，需要 sudo）：

```bash
sudo python3 mcp-server/analyze_logs.py --days 30 \
  --log-dir "$(sudo docker volume inspect -f '{{.Mountpoint}}' cannbot-mcp-logs)"
```

### 命令速查

| 命令 | 作用 |
|---|---|
| `docker compose up -d --build` | 构建镜像并启动 |
| `docker compose ps` | 查看状态 |
| `docker compose logs -f cannbot-mcp` | 跟踪启动/构建日志 |
| `docker compose up -d` | 改了 `tokens.env`/`.env` 后重新应用 |
| `docker restart cannbot-mcp` | 知识更新后的索引重建入口 |
| `docker compose down` | 停止并删容器（**卷保留**） |
| `docker compose down -v` | 连卷一起删（清空索引与日志，慎用） |

## 数据持久化语义

| 操作 | 知识仓（宿主机） | 索引卷 | 日志卷 |
|---|---|---|---|
| `docker restart` / daemon 重启 / 宿主机重启 | 不受影响 | 保留 | 保留 |
| `docker compose down` → `up` | 不受影响 | 保留 | 保留 |
| `docker rm -f` 后重建容器 | 不受影响 | 保留 | 保留 |
| `docker compose down -v` | 不受影响 | **删除** | **删除** |

索引可重建。请勿用 `down -v` 修复索引，它还会删除日志卷及认证卷。

## 迁移到另一台机器

默认 `KNOWLEDGE_ROOT=../..` 不含绝对路径，compose 文件在任意机器无需改动：

| 步骤 | 说明 |
|---|---|
| 1 | 新机安装 Docker 与 Compose v2 |
| 2 | `git clone` 本仓（推荐），或拷贝 `mcp-server/docker/` 目录（Dockerfile、compose.yaml、docker-entrypoint.sh、.dockerignore 全在其中） |
| 3 | 知识仓就位，预建 `artifacts/` 挂载点。首次启动由入口自动构建快照 |
| 4 | 生成 `tokens.env`（见三步部署） |
| 5 | `docker compose up -d --build` |
| 6 |（可选）搬旧日志：rsync 旧机 `docker volume inspect -f '{{.Mountpoint}}' cannbot-mcp-logs` 指向的目录到新机同位置 |
| 7 | curl 验证 discover，团队客户端改指新机地址（建议提前上内网域名，免逐个改配置） |

卷名显式固定为 `cannbot-mcp-index` 与 `cannbot-mcp-logs`，不受 compose 项目名（目录名）影响，换目录不会产生新空卷。

## 故障排查

| 现象 | 原因与处理 |
|---|---|
| `up` 报 `env file ... not found` | 先按三步部署生成 `tokens.env` |
| `up` 报 `mkdirat .../artifacts: read-only file system` | 宿主检出缺少索引卷挂载点目录，按三步部署第 2 步先 `mkdir -p <仓库>/artifacts` |
| 镜像构建阶段极慢或超时 | 官方 PyPI 不可达/过慢。在 `mcp-server/docker/.env` 配置 `PIP_INDEX_URL` 为可达镜像源（见配置表）后重新 `docker compose up -d --build` |
| 容器反复重启 | `docker compose logs`：多为索引构建失败（知识卡或治理文件损坏），修复仓库后重启自动恢复；fail-closed 是预期行为 |
| 启动日志 `knowledge/ is missing or empty` | `KNOWLEDGE_ROOT` 指到了错误目录，entrypoint 显式拒绝启动，避免静默服务空知识库 |
| 查询返回 stale/missing 索引类错误 | 正处于重启重建窗口，等待完成；持续出现则查 `docker compose logs` |
| 升级后 `/oauth/device/*`、`/activate`、`/api/keys` 返回 404 | `tokens.env` 里设置了 `CANNBOT_MCP_AUTH_SERVER=off`：该开关现在端到端关闭自建授权服务器（签发端点与 `/mcp` 对自签 JWT/API Key 的验收一并关闭），如需设备码/授权码登录请移除该开关；`CANNBOT_MCP_GITCODE_VERIFY` 只关 GitCode 验证轨，不受影响 |
| 端口占用 | 改 `compose.yaml` 的 `ports` 左值为其他宿主端口 |
| `up` 报容器名 `cannbot-mcp` 冲突 | 本机曾用其他目录/项目名部署过：`docker rm cannbot-mcp`（必要时 `docker network rm <旧项目名>_default`）后重试，卷与数据不受影响 |
| `permission denied ... docker.sock` | `sudo usermod -aG docker <user>` 后重新登录 |
| 误执行 `down -v` | 索引下次启动自动重建；日志若未提前备份则丢失 |
| 组件工具返回 not_ready，或日志出现 `[component-deploy] prepare ...` 失败 | 默认托管部署在 HTTP 启动后在后台按 `CANNBOT_MCP_COMPONENT_TARGETS` 逐个准备组件目标，此步需要访问官方归档。`/ready` 仅表示知识卡可用，组件就绪情况见 `[component-deploy]` 日志。容器无法出网时，在网络可达的环境预先准备后再启动，或只在已发布结果上使用。`CANNBOT_MCP_READONLY=on` 的固定只读部署不执行准备，见 [READONLY_RELEASE.md](READONLY_RELEASE.md) |

## 安全清单

默认面向内网，不建议直接对外开放。服务自身只听 HTTP（需 TLS 时由反向代理终止）、默认开启认证与限流，且不信任 `X-Forwarded-For`——走反代时必须在反代层做真实 IP 透传与限流，否则个别客户端的认证失败会按反代 IP 触发冷却封禁、波及全体。

### 授权栈

授权栈（官方 MCP SDK auth 栈）要求显式配置 `CANNBOT_MCP_PUBLIC_URL`。在 `tokens.env` 写入后 `docker compose up -d` 重新应用：

```
CANNBOT_MCP_PUBLIC_URL=https://<对外地址>[/<网关前缀>]
```

要点：
- `CANNBOT_MCP_PUBLIC_URL` 为必配——缺失时进程在日志中给出诊断并 fail-closed，不会静默错配令牌受众
- 从早期版本（令牌受众为基地址）升级后存量自签 JWT 全部失效（令牌受众变为完整端点 URL），所有用户需重新授权一次；静态令牌与 API Key 不受影响
- 认证状态（设备码/授权码/PKCE/refresh 台账）存于 `cannbot-mcp-auth` 卷，重启不丢失，无需任何数据迁移
- 子路径部署按网关行为二选一：
  - 网关**会剥掉**前缀（`proxy_pass http://backend/;`，末尾带斜杠）：配 `CANNBOT_MCP_PUBLIC_PATH=/<前缀>`，发现路径支持插入式前缀
  - 网关**原样透传**前缀（`proxy_pass http://backend;`，末尾不带斜杠）：无需额外配置——入口自动取 `CANNBOT_MCP_PUBLIC_URL` 的路径段作为挂载前缀剥离，也可用 `CANNBOT_MCP_MOUNT_PREFIX=/<前缀>` 显式覆盖

  例：`CANNBOT_MCP_PUBLIC_URL=https://mcp.example.com/gateway`，nginx 写
  `location /gateway/ { proxy_pass http://cannbot-mcp:8090; }`（注意**不带**末尾斜杠），
  客户端访问 `https://mcp.example.com/gateway/mcp` 即可。此时该前缀下需要放行
  `/mcp`、`/.well-known/oauth-protected-resource*`、`/.well-known/oauth-authorization-server*`、
  `/authorize`、`/oauth/authorize/confirm`、`/token`、`/register`、`/oauth/gitcode/login`、
  `/oauth/gitcode/callback`（`/health` 可选）。
- 公网部署必须配 GitCode 应用（`CANNBOT_MCP_OAUTH_CLIENT_ID`/`_SECRET`）。未配置时授权页默认拒绝批准；
  `CANNBOT_MCP_ALLOW_MANUAL_IDENTITY=on` 只在可信网络引导场景使用，会允许任何人以任意用户名取得身份
- 托管型（非 loopback）客户端回调须在 `CANNBOT_MCP_REDIRECT_ALLOWLIST` 登记，否则 `/authorize` 拒绝铸码
