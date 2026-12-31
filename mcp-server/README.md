# cannbot-knowledge MCP 服务

本目录提供 cannbot-knowledge 知识库的 MCP 服务，支持 Cursor、Claude Code、VS Code Copilot 等 MCP 客户端接入，供 AI 研发助手检索 Ascend C / CANN 知识。服务提供 `discover` / `search` / `read_card` 三个只读工具，分别用于浏览知识覆盖、检索候选卡片、阅读卡片全文。各客户端配置样例见 [MCP_CONFIG.md](MCP_CONFIG.md)。

**检索引擎**：`search`/`discover` 经 RetrievalEngine interface 执行既有 CLI 检索契约——默认为进程内常驻引擎（启动一次加载、按调用复用、每次调用校验索引状态），`CANNBOT_MCP_ENGINE=subprocess` 可切回子进程 CLI 适配器用于进程级隔离诊断；请求期间若索引缺失或过期则拒答，不触发重建，`read_card` 在 `knowledge/` Bundle 根内代读卡片。

**故障排查**：接入、认证、运行时与索引四层的症状对照见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

## 前置条件

- **Python 3.10+** 与 [uv](https://docs.astral.sh/uv/)（或自行用 pip 建虚拟环境，依赖见 `pyproject.toml`：MCP SDK `mcp>=2,<3` 及 HTTP 传输依赖，只进本目录不进根 requirements）；
- 本地知识仓 checkout（stdio 模式；HTTP/Docker 部署在服务端）；
- 检索索引已构建（项目安装器 `install.sh` 会自动准备；索引相对当前提交过期时服务器 fail-closed 拒答，见 TROUBLESHOOTING.md）。

## 工具列表

| 工具 | 职责 |
|---|---|
| `discover` | 无参数返回知识库各维度真实覆盖计数与索引 provenance；也是 MCP 协议层最便宜的业务健康检查（编排系统探活另见下方 `GET /health`） |
| `search` | 15 个参数与 CLI 一一映射（零参数改写、零默认值注入；含 `alt_query` 双语双搜，两条查询腿名次交错融合，见 TOOLS.md），返回排序候选卡定位器 |
| `read_card` | 按 search 结果的 path 读卡片：分页正文（默认 200 行/上限 500）、frontmatter 对象、sources/source_headers、已解析 links、images、stdio 模式附加 local_only |

三个工具均标注 `readOnlyHint`。平台纪律 fail-closed：`platform` 是可选参数，缺失且无环境变量缺省时调用报错并指导补参，而不是静默混合各平台结果。**逐参数参考与典型调用流程见 [TOOLS.md](TOOLS.md)。**

设置 `CANNBOT_MCP_COMPONENT_SEARCH=on` 后，工具列表另含注册表声明的组件检索工具（当前为 `query_ascendc_capi`）和一个共享的 `read_component_document`；默认关闭时仍只有上述三个工具，原有客户端无需迁移。详见下文「组件检索（可选）」。

## 版本与升级

- MCP SDK 约束 `mcp>=2,<3`，依赖隔离在本目录 `pyproject.toml`，不影响仓库根环境；
- 升级 = 在知识仓 `git pull` 后重启服务器进程（stdio 重启客户端即可；Docker 部署见 [docker/DEPLOYMENT.md](docker/DEPLOYMENT.md)，容器重启会自动重建索引）；
- **HTTP 单轨升级（必读）**：本版本起手写认证链已删除，SDK 授权栈是唯一实现。上线前：
  1. **配置 `CANNBOT_MCP_PUBLIC_URL`**（本服务对外 URL，如 `http://127.0.0.1:8090`；网关部署填网关完整转发地址）。未配置的 HTTP 启动**直接退出 2**，不降级；
  2. **请求头迁移**：旧手写链额外接受 `x-mcp-auth-token` 头；单轨入口只读 `Authorization: Bearer <token>`（与 SDK 中间件同一抽取口径）。仍有客户端用旧头的，改为 Bearer 后再升级；
  3. **存量授权分两类**（`CANNBOT_MCP_AUTH_SECRET` 不变时验签都延续，差异在**受众**）：
     - 静态令牌、API Key、设备码/授权码**获取凭证的流程**：与旧版兼容，不受影响；
     - **已签发的 JWT 分部署形态**：旧手写链（`CANNBOT_MCP_SDK_AUTH` 时代默认）签发的令牌受众是**服务基地址**，新链 `/mcp` 验证要求受众为 `CANNBOT_MCP_PUBLIC_URL + /mcp`——这类令牌升级后**被拒，需重新授权一次**；已有 SDK 模式部署（PR 321 起线上形态）签发的令牌受众本就是完整端点 URL，签名密钥、`PUBLIC_URL` 取值都未变且未过 `exp` 时**继续可用**。判别方法：解出 JWT payload 看 `aud`——是基地址（不含 `/mcp` 结尾）就要重新授权；
  4. **回退**：单轨版本出问题时回退到上一个发布 tag 重启即可（状态都在 `CANNBOT_MCP_AUTH_DB` 指向的目录/Redis 中，与旧版读写兼容）；回退后旧头 `x-mcp-auth-token` 恢复可用。**注意回退同样改变受众校验**：回退到手写链版本后，单轨期间签发的 `/mcp`-受众 JWT 会被旧链拒绝，升级期间新授权过的用户回退后需再授权一次；升级前就存在的旧受众令牌（未过 `exp`）恢复可用。
- 破坏性变更与行为历史见仓内 `logs/`。

## 启动

### stdio（本地，默认）

```bash
uv --directory mcp-server run server.py
```

知识根解析与 CLI 同链：`CANNBOT_KNOWLEDGE_ROOT` 环境变量 → 当前目录向上查找 `.cannbot/knowledge.env` → 服务器所在仓库。stdio 模式无认证、无限流、默认不记调用日志。

### Streamable HTTP（团队共享）

以 HTTP 服务启动，监听 `127.0.0.1:8090`（地址与端口可用 `CANNBOT_MCP_HOST` / `CANNBOT_MCP_PORT` 修改），服务端点为 `POST /mcp`：

```bash
export CANNBOT_MCP_PUBLIC_URL="http://127.0.0.1:8090"   # 必配：issuer/resource/JWT aud 由它单源推导
uv --directory mcp-server run server.py --transport http
```

启动时无需配置任何令牌：用户经 GitCode OAuth 授权接入，脚本等无人值守场景经自服务 API Key 接入（见下方[认证](#认证四轨)）。需要静态引导令牌时（如首次部署、GitCode 不可达的应急场景）先设置环境变量再启动：

```bash
export CANNBOT_MCP_PUBLIC_URL="http://127.0.0.1:8090"
export CANNBOT_MCP_TOKENS="cbk_<token>:zhangsan"   # token:label 逗号分隔，可省略
uv --directory mcp-server run server.py --transport http
```

启动与日志行为：

- 三种认证配置（静态令牌、GitCode 验证、自建授权）全部关闭时拒绝启动（退出码 2）；任意一种开启即可正常启动；
- HTTP 模式默认记调用日志（格式与留存见 [调用日志与离线分析](#调用日志与离线分析)）。

#### 健康检查

| 端点 | 用途 | 说明 |
|---|---|---|
| `GET /health` | 编排系统探活 | 固定返回 `{"status":"ok"}`，无认证、不参与限流与调用日志；供 K8s/APISIX 等使用 |
| `discover` 工具 | 业务级健康检查 | 一次调用即验证索引与检索链路，比探活更全面 |

#### 认证（四轨）

`POST /mcp` 接受四种凭证，任一通过即放行，都失败返回 401：

| 凭证 | 形态 | 适用 | 验证方式 |
|---|---|---|---|
| 静态令牌 | `cbk_` 前缀，环境变量预配置 | 引导/应急通道 | 本地清单比对 |
| GitCode OAuth/PAT 令牌 | GitCode 发放的访问令牌 | 个人用户 | 调 GitCode 用户接口换用户名（缓存 60 秒） |
| 自签 JWT | `eyJ` 开头的三段式（本服务自建授权服务器签发） | 已完成 OAuth 的用户 | 本地 HS256 验签 |
| 自服务 API Key | `cbk_live_` 前缀 | 无人值守场景（CI、脚本） | 本地 scrypt 哈希校验 |

凭证分流规则：`cbk_live_` 前缀只走本地 API Key 校验、本服务自签 JWT 只走本地验签，两者**永不外发** GitCode；其余令牌走 GitCode 验证轨，失败不回退到其他轨。

##### GitCode OAuth（个人用户）

在 GitCode 上用本人账号授权后获得访问令牌，直接作为 `Authorization: Bearer` 使用，无需向运营方领静态令牌；服务端通过 GitCode 用户接口换取用户名记入调用日志 principal（结果缓存 60 秒）。令牌由 GitCode 发放（有效期以 GitCode 侧为准，通常 15 天）并自动续期；GitCode 侧撤销授权即失去访问权。完整浏览器授权前需管理员先在 GitCode 注册 OAuth 应用（一次性操作，见 [MCP_CONFIG.md](MCP_CONFIG.md)）；应用注册完成前，GitCode 个人访问令牌（PAT）同样走这条验证轨，可作过渡接入方式。

##### 自服务 API Key（无人值守接入推荐方式）

用户先走一次 OAuth（设备码或授权码流程）拿到 access JWT，然后调 `POST /api/keys`（`Authorization: Bearer <JWT>`，body `label=用途说明`）为自己生成一把只能访问本服务的专用令牌；响应中的完整 key（`cbk_live_` 前缀）仅返回一次，服务端只存 scrypt 哈希。脚本或 CI 拿这把 key 直接访问 `/mcp`，principal 记为 `owner/label`（审计能同时回答谁生成、哪个用途在用）。`GET /api/keys` 列表、`DELETE /api/keys?key_id=...` 撤销均由本人自助完成，无需管理员。每用户最多 10 把有效 key，撤销立即生效。

相比直接把 GitCode PAT 塞给 CI 的优势：key 只能访问本服务（GitCode PAT 能操作你全部仓库）、可单独撤销、审计粒度到机器槽位。

##### 静态令牌（引导/应急通道）

首次部署尚未有人完成 OAuth 时、或 GitCode 不可达的应急场景，可用环境变量静态清单引导：

- **生成**：`python3 -c "import secrets; print('cbk_' + secrets.token_urlsafe(32))"`；
- **轮换**：新令牌加入清单（新旧并存）重启，使用者切换后移除旧令牌再重启；
- **撤销**：从清单移除并重启；
- **已知边界**：令牌明文存于环境变量，label 是记账不是身份认证——长期机器接入请迁移到自服务 API Key。

##### 验证轨开关

| 变量 | 效果 |
|---|---|
| `CANNBOT_MCP_GITCODE_VERIFY=off` | 关闭 GitCode 验证轨：`/mcp` 不再外呼 GitCode 验证令牌（内网/网关不可达时临时回退） |
| `CANNBOT_MCP_AUTH_SERVER=off` | 端到端关闭自建授权服务器：设备码/授权码/激活/`/api/keys` 签发端点全部 404，`/mcp` 不再接受自签 JWT 与自服务 API Key |
| 两者都 `off` | 只剩静态令牌一种认证方式，声明端点一并 404 |

两个开关互不影响。

#### OAuth 接入无需手工配置

MCP 客户端接入时不需要手工填任何授权地址：客户端第一次连接 `/mcp` 收到 401 后，会根据响应里的指引自动获取授权地址并发起浏览器授权，全程零配置。

服务端为此公开两个只读端点（均无需认证）：`/.well-known/oauth-protected-resource` 告诉客户端"本服务需要授权、授权服务器在哪"，`/.well-known/oauth-authorization-server` 告诉客户端"授权和换取令牌的地址、支持哪些授权方式"。

这两个端点在自建授权服务器开启时（默认）返回本服务的授权入口，在 `CANNBOT_MCP_AUTH_SERVER=off` 时返回 GitCode 的授权入口。若客户端无法通过它们取到正确内容，排查方向见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

#### 限流与封禁

| 机制 | 行为 | 配置 |
|---|---|---|
| 限流 | 按身份计数的滑动窗口，超限返回 429 + `Retry-After` | `CANNBOT_MCP_RATE_LIMIT`（每身份每分钟上限，`0` 关闭） |
| 限流计数键 | 默认按 principal（同一身份多把令牌合并窗口） | `CANNBOT_MCP_RATE_KEY`（`principal` 或 `token`） |
| 认证失败封禁 | 1 分钟内 10 次 401 → 封禁该来源 IP 5 分钟（不信任 `X-Forwarded-For`）；**默认关闭**，直连暴露的部署经 `CANNBOT_MCP_IP_COOLDOWN=on` 显式开启 | `CANNBOT_MCP_IP_COOLDOWN`（默认 `off`，仅 `on` 开启） |

### Docker（一键部署，团队共享）

Docker 部署使用 `docker compose up -d --build`。云平台直接部署源码时，安装依赖后运行 `bash mcp-server/platform-start.sh`。脚本沿用启动账号，支持 root 和普通用户直接运行。两种入口都沿用现有 HTTP 地址和鉴权配置，默认启用进程内引擎、单库 FTS5 和只读预热，无需手工构建或填写版本参数。详见 [Docker 部署](docker/DEPLOYMENT.md)。

部署入口只在启动时检查本地文件。首次启动将 `knowledge/` 与 `governance/` 复制到独立缓存，构建并完整校验索引，去除写权限后再上线。确认 `GET /ready` 返回 `readonly=true` 和 `version.fts5=1`。代码部署需要 Linux、支持 FTS5 trigram 的 SQLite 以及对 `artifacts/` 的写权限。每个进程独占自己的 `artifacts/mcp-cache/`，不要将缓存挂给多个副本。直接运行 `server.py`（包括 stdio）和本地 Skill 仍使用原有启动逻辑。

以 root 启动时，默认自动构建的快照必须归 root 所有，文件和目录均不得有写权限位。服务用只读连接查询 SQLite，root 仍能在操作系统层面修改文件。显式指定 `CANNBOT_MCP_READONLY=on` 时，root 仍需使用只读挂载。

**升级与切换账号**　先停止旧实例，再运行原启动命令。请将 `artifacts/mcp-cache/` 专用于可重建的检索缓存，认证数据和日志应保存在其他目录。默认认证状态跟随启动账号的主目录，切换账号时请保留原有认证数据和配置。

- 启动前检查 `CANNBOT_MCP_AUTH_DB` 所在目录及默认密钥目录。若任一目录等于缓存目录或在其内部，启动会停止。请先停服并迁移认证数据。即便更换了配置，清理时若发现旧的 `auth.db`、`state.db`、`apikeys.db` 或 `auth.key` 也会拒绝删除。
- root 遇到其他账号的缓存时，先锁住旧缓存，在同一卷的临时目录构建并校验新快照。构建、校验或绑定失败时旧缓存留在原位，原账号仍可启动。切换成功后删除旧缓存，不长期保留备份。若无法安全回滚，启动会停止并提示人工恢复路径。切换期间需为两份快照预留空间。若受限的 root 账号无权清理旧账号的目录，启动会在切换前停止。请管理员在停服后移走旧缓存再重试。普通用户无法接管其他账号的缓存。
- 同一账号重启时复用校验通过的快照。知识库版本变化或旧快照缺少 `verified.sha256` 时，先构建并校验新快照，再替换旧快照。
- 缓存被占用、待清理目录包含软链接或挂载点时会停止启动。请检查部署路径和运行实例，无需删除本地 Skill 的 `artifacts/indexes/`。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `CANNBOT_KNOWLEDGE_ROOT` | （复用 CLI 解析链） | 知识根，与 Skill/CLI 同一解析顺序 |
| `CANNBOT_KNOWLEDGE_PLATFORM` | 空 | 缺省平台，与安装器 `.cannbot/knowledge.env` 对齐 |
| `CANNBOT_MCP_TRANSPORT` | `stdio` | `stdio` / `http`（`--transport` 参数优先） |
| `CANNBOT_MCP_HOST` / `CANNBOT_MCP_PORT` | `127.0.0.1` / `8090` | HTTP 模式绑定地址与端口 |
| `CANNBOT_MCP_TOKENS` | 空 | 静态令牌清单（引导/应急通道），`token:label` 逗号分隔（裸令牌=匿名）；可为空（GitCode/自建授权默认开启时正常启动）；与 GitCode、自建授权同时关闭才拒绝启动 |
| `CANNBOT_MCP_RATE_LIMIT` | `0`（关闭） | 每 principal 每分钟请求上限（滑动窗口）；`0` 关闭；超限 429 |
| `CANNBOT_MCP_RATE_KEY` | `principal` | 限流计数键：`principal`（默认，按身份合并）或 `token`（按令牌计数） |
| `CANNBOT_MCP_IP_COOLDOWN` | 关 | 认证失败 IP 封禁开关：`on` 开启（默认关）。按来源 IP 计数只对客户端直连形态正确；网关共享出口形态下所有用户共用一个来源 IP 的失败预算，恶意客户端封禁会波及同出口正常用户——故默认关闭，直连暴露的部署显式开启；关闭期间滥用防护由按 principal 限流承担（需另行开启 `CANNBOT_MCP_RATE_LIMIT`） |
| `CANNBOT_MCP_GITCODE_VERIFY` | 开 | `off` 关闭 GitCode 验证轨（/mcp 不再外呼 GitCode 验证令牌）；自建授权服务器不受影响 |
| `CANNBOT_MCP_AUTH_SERVER` | 开 | `off` 端到端关闭自建授权服务器：设备码/授权码/激活/`/api/keys` 端点全部 404，`/mcp` 不再接受自签 JWT 与自服务 API Key（只剩 GitCode 验证轨 + 静态令牌）；两轨都关时发现端点一并 404 |
| `CANNBOT_MCP_GITCODE_API` | `https://api.gitcode.com` | GitCode 用户接口 base（内网代理部署可覆盖） |
| `CANNBOT_MCP_OAUTH_CLIENT_ID` / `CANNBOT_MCP_OAUTH_CLIENT_SECRET` | 空 | 预注册 GitCode OAuth 应用凭证。仅服务端使用：作为设备码/授权码流程中 GitCode 登录腿的身份源，**绝不发给任何客户端**（`/register` 返回的是本服务公共客户端注册，无 secret）；未配置时须显式开启 `CANNBOT_MCP_ALLOW_MANUAL_IDENTITY` 才能以手填用户名授权，否则授权页直接拒绝 |
| `CANNBOT_MCP_ALLOW_MANUAL_IDENTITY` | 关 | 未配置 GitCode 应用时的身份逃生口：`on` 才允许授权页/激活页以手填用户名作为 principal（仅可信网络引导部署）。默认关——公网部署下匿名表单字段绝不能成为身份。配置了 `CANNBOT_MCP_OAUTH_CLIENT_ID` 时该开关被忽略（GitCode 始终优先） |
| `CANNBOT_MCP_REDIRECT_ALLOWLIST` | 空 | 授权码可回跳的非 loopback 目标（逗号分隔的 URL 前缀，按路径边界匹配）。loopback（`localhost`/`127.0.0.1`/`::1`）始终放行，无需登记；托管型客户端或内部回调须显式登记，否则 `/authorize` 拒绝铸码 |
| `CANNBOT_MCP_PUBLIC_URL` | 必配（HTTP 部署） | 本服务对外 URL：授权栈的 issuer/resource 身份与 JWT `aud`（完整端点 URL）由它单源推导（见「授权栈」）；**多副本部署所有节点共享同一值**，否则跨节点验证必然失败。若其带路径段（如 `https://host/gateway`），该路径兼作网关挂载前缀（见下） |
| `CANNBOT_MCP_MOUNT_PREFIX` | 空 | 网关**原样透传**、不剥掉的路径前缀（如 `/gateway`）：入口把 `<prefix>/mcp` 规范化为 `path=/mcp` + `root_path=<prefix>`，路由表与 SDK 内部路由无需感知前缀。未配置时取 `CANNBOT_MCP_PUBLIC_URL` 的路径段。与 `CANNBOT_MCP_PUBLIC_PATH`（网关**会剥掉**的前缀，仅用于发现路径拼接）语义相反，两者可同时存在 |
| `CANNBOT_MCP_PUBLIC_PATH` | 空 | 网关**剥掉**的路径前缀（如 `/mcp/gateway/mcp-server`）：仅影响 RFC 8414/9728 发现文档的插入式路径与页面内链接前缀，不参与请求路由剥离（那一职责属于 `MOUNT_PREFIX`） |
| `CANNBOT_MCP_STATE_BACKEND` | `sqlite` | 状态后端：`sqlite`（默认，零依赖单机）或 `redis`（多副本共享全部认证状态：设备码/授权码/PKCE/refresh 台账/限流/冷却） |
| `CANNBOT_MCP_STATE_REDIS_URL` | 空 | `STATE_BACKEND=redis` 时的连接串（必填）；Redis 不可达时进程拒绝启动（fail-closed） |
| `CANNBOT_MCP_LOG` / `CANNBOT_MCP_LOG_DIR` | `auto` / `~/.local/state/cannbot-knowledge/mcp` | 调用日志开关（`on`/`off`/`auto`，auto=HTTP 开、stdio 关）与目录 |
| `CANNBOT_MCP_LOG_UPLOAD_REMOTE` | 空（不启用） | 日志自动上传远端仓；与 `LOG_UPLOAD_INTERVAL` 一起启用，须显式配置 |
| `CANNBOT_MCP_LOG_UPLOAD_INTERVAL` | `0`（关闭） | 自动上传间隔（秒）；仅 HTTP 且日志开启时生效，`0` 不启动上传线程 |
| `CANNBOT_MCP_LOG_UPLOAD_BRANCH` | `main` | 自动上传目标分支 |
| `CANNBOT_MCP_READ_CONCURRENCY` | `16` | 独立读卡线程池的并发上限，满载立即拒绝，底层读卡完成后才释放容量 |
| `CANNBOT_MCP_READ_TIMEOUT` | `30` | 单次读卡的等待上限（秒） |
| `CANNBOT_MCP_COMPONENT_SEARCH` | 关 | 组件检索开关：仅 `on` 开启，为空或 `off` 保持三个知识卡工具，其他值拒绝启动。开启后启动时读取注册表中 `active` 且声明 `mcp.tool`、`mcp.entrypoint` 的组件，见「组件检索（可选）」 |
| `CANNBOT_MCP_COMPONENT_TARGETS` | 空 | 部署入口逐个准备的组件目标，JSON 数组，每项含 `component`、`platform`、`cann_version` 和可选 `arch`。为空时只发现已发布的结果，不准备任何资源 |
| `CANNBOT_MCP_COMPONENT_ID_KEY` | 空（每个进程随机生成） | `document_id` 的签名密钥：服务用它签发并核验命中条目的正文标识，使其绑定组件、快照、平台、架构、完整版本和文档路径。未设置时标识只在当前进程有效；多副本部署必须设置同一值，否则另一副本签发的标识无法读取。与服务鉴权密钥无关 |
| `CANNBOT_MCP_READONLY` | 未设置 | 部署脚本默认自动准备只读 FTS5。设为 `off` 使用普通索引，设为 `on` 使用[手工准备的固定版本](docker/READONLY_RELEASE.md)。显式使用 `subprocess` 引擎时需使用普通索引 |
| `CANNBOT_MCP_EXPECTED_FTS5_SHA256` | 空 | 只读发布专用。填写启用 FTS5 后完整校验返回的 knowledge.sqlite3 文件摘要。仅普通格式可留空 |
| `CANNBOT_MCP_ENGINE` | `in_process` | 检索引擎适配器：`in_process`（默认，进程内常驻引擎，按调用校验索引状态）或 `subprocess`（子进程 CLI 透传，进程级隔离/对照诊断用） |
| `CANNBOT_MCP_ENGINE_QUEUE` | `64` | 进程内检索引擎允许 1 个执行任务和 N 个等待任务。设为 0 时仅空闲线程可接单，满载立即返回 `engine_overload` |
| `CANNBOT_MCP_ENGINE_TIMEOUT` | `30` | 排队和执行共用的时间上限（秒）。调用方超时或取消后，已开始的任务仍占用执行线程，直到任务实际结束。长时间阻塞时检查日志并受控重启服务 |
| `CANNBOT_MCP_MAX_SUBPROCS` | CPU 核数 | subprocess 模式下 search/discover 子进程并发信号量上限，超出排队；in-process 模式不适用 |
| `CANNBOT_MCP_SUBPROC_TIMEOUT` | `30` | subprocess 模式下子进程硬超时（秒），挂死的 CLI 被杀并返回结构化 tool error；in-process 模式不适用 |
| `CANNBOT_MCP_HEADERS_ROOT` | 空 | 仅 stdio 模式：read_card `local_only.headers_root` 报告的本地 CANN Ascend C 组件根 |

日志目录若配置在知识仓内，日志功能拒绝启用（绝不写仓内任何路径）。

组件检索与读正文共用一组进程保护：`CANNBOT_MCP_COMPONENT_CONCURRENCY`（同时执行的组件进程数，默认 `4`）、`CANNBOT_MCP_COMPONENT_QUEUE_DEPTH`（并发执行之外可以排队的请求数，默认 `32`，`0` 表示不允许等待）、`CANNBOT_MCP_COMPONENT_QUEUE_TIMEOUT`（等待空位的上限，默认 `5` 秒）与 `CANNBOT_MCP_COMPONENT_TIMEOUT`（一次组件调用的总时限，默认 `60` 秒，排队等待与进程执行共用）。排队或等待超限返回 `overloaded`，超时进程及其子进程被终止后返回 `timeout`。

## 组件检索（可选）

**组件维护者**请按[组件接入规范](../docs/component_search_integration.md#mcp-服务端接入)注册和验收。已注册的组件若已有兼容 CLI，只需补充注册表中的 MCP 配置和工具声明。全新组件还需提供资源配置和检索入口。

组件检索把注册表登记的组件官方资料检索暴露为 MCP 工具，并让远程客户端读取命中条目的原文。它沿用同一套鉴权、限流和调用日志，不新增端点。

- **启用**：设置 `CANNBOT_MCP_COMPONENT_SEARCH=on` 并重启。关闭或删除该变量后重启即回退，已准备的组件索引保留在 `artifacts/` 下，不需要删除。
- **切换启动账号**　组件 CLI 和归档内的检索脚本沿用服务账号权限。root 启动会检查注册表、工具声明、入口、组件缓存及下载路径。属主不可信、组或其他用户可写、存在软链接时，会跳过受影响的组件。共享下载目录不安全会影响所有共用它的组件。请先在受保护的位置以目标账号准备资源，避免直接沿用其他账号可改写的脚本。
- **缓存位置**　组件缓存和下载目录须位于知识根的 `artifacts/` 下。默认分别为 `ascendc-devkit/` 和 `component-search/downloads/`。与 `mcp-cache/` 重叠时，托管启动会在替换知识卡快照前停止。请迁移组件资源并修正环境变量或 `.cannbot/knowledge.env` 后重启。
- **准备目标**　使用 `platform-start.sh` 或 Docker 默认入口、未设置 `CANNBOT_MCP_READONLY` 且使用进程内引擎时，HTTP 服务启动后会在后台按 `CANNBOT_MCP_COMPONENT_TARGETS` 逐个执行一次 `prepare`，最后通过 `capabilities` 核实已发布的目标。查看 `[component-deploy]` 日志确认结果。单个目标失败不影响后续目标。停止服务会取消本次后台任务。
- **离线复用**　迁移缓存或更新组件脚本后，托管服务在后台校验已发布的索引。DevKit 返回的有效校验标识只保留在当前服务进程内，重启时重新核实。请求时检查文件状态，发生变化时执行完整校验。无需新增部署变量或写入只读挂载。校验失败时查看 `[component-deploy]` 日志中的目标和错误码。
- **就绪判断**　`/ready` 表示知识卡服务已就绪。组件新目标准备期间返回 `not_ready`，已发布且有效的目标仍可查询。显式设置 `CANNBOT_MCP_READONLY=on` 或 `off`、直接运行 `server.py` 时均跳过后台准备。只有 `prepare` 需要访问归档源，代理和证书变量仅传给该命令。

  在仓库根目录执行：

  ```bash
  export CANNBOT_MCP_PUBLIC_URL=http://127.0.0.1:8090
  export CANNBOT_MCP_COMPONENT_SEARCH=on
  export CANNBOT_MCP_COMPONENT_TARGETS='[{"component":"ascendc-devkit","platform":"950","cann_version":"9.2.0"}]'
  bash mcp-server/platform-start.sh
  ```

- **请求期间不准备资源**：服务固定以 `--no-prepare` 调用检索，只使用已发布且校验通过的目标。检索的目标尚未准备时返回 `not_ready`；组件已停用返回 `unavailable`。
- **读取原文**：检索结果的每一行在可读取时带 `document_id`；把它原样传给 `read_component_document` 即得到同一快照中的正文、内容哈希和完整性标记。标识由服务端签名并绑定组件、快照、平台、架构、完整版本和公开文档路径，不接受服务器路径。原快照不可用时返回 `not_ready` 并提示重新检索，服务不会改用其他版本或知识卡。

Docker 部署把上述两个变量写入 `tokens.env` 即可，默认不写入即保持关闭，见 [docker/DEPLOYMENT.md](docker/DEPLOYMENT.md)。

调用日志保持原有 `latency_ms` 总耗时语义。可选的 `timings` 对象按实际完成的阶段记录 `queue_ms`（排队）、`verify_ms`（版本校验）、`execute_ms`（检索执行）与 `read_ms`（读卡）。日志分析工具的 `latency_by_tool` 按工具统计 P50 和 P95，旧日志缺失的阶段不会按零计入。JSON 报告的 `latency_by_version` 按提交、内容指纹和工具列出延迟、成功率、超时数和观测区间内每秒成功数。缺少版本时归入 `unknown`。日志区间可能包含空闲时间，正式验收用[配对采样](../evals/PAIRED_ACCEPTANCE.md)的独立计时。

## 调用日志与离线分析

HTTP 模式默认开启调用日志（stdio 默认关闭，`CANNBOT_MCP_LOG=on` 可开），写在仓外目录（默认 `~/.local/state/cannbot-knowledge/mcp`，可用 `CANNBOT_MCP_LOG_DIR` 修改），按天分文件（`calls-YYYY-MM-DD.jsonl`）。每次工具调用记一行：时间、调用者身份（principal）、工具名、参数、成功与否、耗时、命中数；认证失败与限流另记事件行。

**隐私与留存**：日志含调用者身份与查询内容明文，属敏感数据——目录权限应设为仅维护者可读（如 `chmod 700`）。建议至少保留 90 天用于趋势分析，不配置自动删除。

离线分析（标准库实现，系统 Python 直接运行）：

```bash
python3 mcp-server/analyze_logs.py --days 30 [--log-dir /path/a,/path/b] [--top 20] [--output report.json]
```

产出 JSON 报告与人读 Markdown 摘要，覆盖：零命中查询、查询词热度、卡片阅读热度、平台需求分布、阅读深度、失败分类、周趋势，以及多实例间的结果漂移告警。完整字段定义见 `analyze_logs.py` 文档字符串。

### 日志自动上传（多实例汇聚）

多实例部署时各机器日志分散，可配置自动上传：设置远端仓地址与非 0 上传间隔后，服务器按周期把日志推送到该仓，全部实例汇入同一处，维护者分析前 `git pull` 即可拿到全局数据。默认关闭。

| 变量 | 默认 | 说明 |
|---|---|---|
| `CANNBOT_MCP_LOG_UPLOAD_REMOTE` | 空（不启用） | 上传目标仓，须显式配置 |
| `CANNBOT_MCP_LOG_UPLOAD_INTERVAL` | `0`（关闭） | 上传间隔（秒），非 0 启用 |
| `CANNBOT_MCP_LOG_UPLOAD_BRANCH` | `main` | 上传目标分支 |

注意事项：

- 推送凭证走部署机当前用户的 git credential helper，不进环境变量、不进服务器配置文件；
- 上传失败只记一行诊断并下轮重试，不影响正常请求；
- 上传仓应设为私有仓：日志含调用者身份与查询内容明文，读权限与日志目录同级对待。

## 多实例部署

```text
机器 A：git clone + knowledge_index.py build + mcp-server   ← 完全独立
机器 B：git clone + knowledge_index.py build + mcp-server   ← 完全独立
机器 C：git clone + knowledge_index.py build + mcp-server   ← 完全独立
```

- **零协调成立的理由**：服务 stateless（任意副本处理任意请求）；数据是纯 git 仓（clone + 建索引即完整分发）；SQLite 只读连接多进程/多机安全。实例间 commit 可短暂不一致——无害，每次响应自带索引 provenance。
- **日志分散**：各实例各写本地日志，用 `analyze_logs.py --log-dir a,b,c` 多目录合并分析；或开启"日志自动上传"让各实例自动汇聚到同一仓（见上节），维护者分析前先 `git pull`。
- **限流与封禁的粒度**：默认 sqlite 后端下，限流与 IP 冷却按每台实例独立计数；配置 `STATE_BACKEND=redis` 后跨实例全局共享——limit=N 在 N 台实例上是全局 N。子进程并发闸始终按每台独立；默认 in-process 引擎状态随各进程生灭，各 worker 各持独立引擎。
- **多副本共享认证状态**：`CANNBOT_MCP_STATE_BACKEND=redis` + `CANNBOT_MCP_STATE_REDIS_URL` 使多节点共享**全部认证状态**（设备码/授权码会话、令牌台账、限流、IP 冷却）。三个必备项：①所有节点同一 `CANNBOT_MCP_AUTH_SECRET`（JWT 验签一致）；②所有节点同一 `CANNBOT_MCP_PUBLIC_URL`（受众绑定一致）；③Redis 对所有节点可达且不可达时进程拒绝启动（fail-closed，不静默退化）。选 redis 后端需先 `pip install redis>=5`（默认部署无此依赖）。
- **更新知识**。默认部署由维护者更新本地文件、重启服务。入口检查代码提交、知识及治理内容和已校验的索引摘要，匹配时复用，否则重新准备。运行中不会拉取仓库或切换版本。为首次构建和内容变更后的重启预留时间，单实例重启期间会中断。需要提前构建时可使用[固定只读部署](docker/READONLY_RELEASE.md)。
- **负载均衡建议（可选）**：Streamable HTTP stateless 下无需会话粘滞；按真实客户端 IP 的封禁/限流需在反代层配置（服务端只看直连地址，默认不信任 `X-Forwarded-For`）。

## 依赖隔离

服务器依赖（官方 `mcp` SDK、uvicorn、PyYAML）只声明在本目录 `pyproject.toml`，由 `uv` 在本目录内解析安装；仓库根 `requirements.txt` 保持仅 PyYAML 不变。不使用 MCP 服务器的用户路径零变化。`analyze_logs.py` 仅用标准库，可直接用系统 Python 运行。

## 测试

```bash
# 端到端（进 check.sh 门禁；需要 mcp-server/.venv 或 uv）
python3 -m unittest discover -s evals -p 'test_mcp_server.py' -v

# 单元测试（需在本目录 venv 内运行）
uv --directory mcp-server run python -m unittest discover -s tests -v

# 组件检索定向回归（真实 MCP SDK 客户端的 tools/list 与 tools/call）
python -B -m unittest discover -s mcp-server/tests -p 'test_component_*.py'
```
