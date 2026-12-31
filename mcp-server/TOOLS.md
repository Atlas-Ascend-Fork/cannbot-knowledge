# MCP 工具参考

本文是三个只读知识卡工具的逐参数参考与典型调用流程；设置 `CANNBOT_MCP_COMPONENT_SEARCH=on` 后另有注册表声明的组件检索工具和共享的 `read_component_document`，见文末两节。服务器启动、传输、认证与部署见 [README.md](README.md)，各客户端配置样例见 [MCP_CONFIG.md](MCP_CONFIG.md)。参数语义以 `server.py` 为唯一事实源，本文与其逐字段对照维护。

三个工具共享以下纪律：

- **只读**：不写知识仓、不写 receipt 或 artifacts,调用日志只落仓外目录；
- **平台 fail-closed**:`platform` 可选,但省略且无环境变量缺省时 `search` 会报错并指导补参,而不是静默混合各平台结果——这是设计行为,不是故障;
- **返回定位符,不是答案**:`search` 返回候选卡定位符,任何结论必须建立在 `read_card` 读到的卡片全文上。

## discover

无参数。首次接入一个知识仓时先调用它,返回各维度真实覆盖计数与索引 provenance。

- 是最便宜的端到端健康检查:调用成功即证明知识根与检索索引有效且新鲜;
- 各维度计数证明注册覆盖,**不证明**某个具体组合(如某平台×某算子)已有卡片。

返回结构(节选,真实输出):

```json
{
  "schema_version": "knowledge-discovery.v1",
  "cards": 8982,
  "domains": { "common": 21, "contrib": 579, "model": 507, "ops": 7359, "runtime": 516 },
  "technologies": { "ascendc": 7300, "triton": 496, "training": 86, "...": "..." },
  "types": { "API": 3633, "Concept": 238, "Guide": 1247, "Runbook": 2210, "...": "..." },
  "profiles": { "apis": 3633, "guides": 1247, "runbooks": 2210, "...": "..." },
  "statuses": { "deprecated": 26, "draft": 2817, "stable": 6139 },
  "index": {
    "schema_version": "cannbot-knowledge-index.v1",
    "index_version": 3,
    "content_fingerprint": "0047983f...",
    "card_count": 8982,
    "built_repository_state": { "commit": "dc00ca6e...", "dirty": false }
  }
}
```

`index.built_repository_state.commit` 是构建索引时的仓库提交;索引相对当前提交过期时工具会拒绝服务(fail-closed),见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

## search

返回排序后的候选卡列表。每条结果含 `rank / score / match_basis / path / title / description / status / platforms / tags / sources(最多两条)`;**`path` 是后续 `read_card` 的句柄**。

### 参数

| 参数 | 类型 | 必填 | 默认 | 语义 |
|---|---|---|---|---|
| `query` | string | 是 | — | 检索词。`match=literal` 时**整串原样匹配**(不是多词 AND);默认 `text` 按词法相关性排序并带短语加成 |
| `platform` | string[] | 否* | — | 目标平台。合法值:`a2 / a3 / 950 / 310p / 910 / kirin_x90 / kirin_9030 / agnostic`;多值 AND(要求卡片同时支持全部);未知值直接拒绝。*省略且无缺省平台时报错指导补参(fail-closed) |
| `match` | string | 否 | `text` | `literal`(整串原样匹配,适合确切 API 名/类名)或 `text`(词法相关排序,适合概念性问题) |
| `limit` | int | 否 | — | 返回条数上限。从 5 起步,目标没找到再逐步调大;`count` 是本次返回条数,不是全库匹配总数 |
| `alt_query` | string | 否 | — | 双语双搜的第二条查询腿:`query` 的替代语言版本(如中文 query 配英文 alt_query)。约束与 CLI `--alt-query` 逐字一致:要求 `match=text`、不得为空、不得与 `query` 相同(大小写与首尾空白归一后比较);与 `query` 共享全部过滤参数与 Scope;两腿命中按名次交错(`rank-interleave`)融合排序。传入后返回 `knowledge-search.v6` 双语 payload:含 `alt_query` 回显与 `fusion` 块(`method`/`order`/`original_hits`/`alt_hits`),每条结果的 `bilingual` 块带双名次字段(`original_rank`/`alt_rank`)与各腿分数(`score_leg`/`original_score`/`alt_score`)。省略则保持单腿 `knowledge-search.v5`,结果不含 `bilingual` 字段 |
| `decision` | string | 否 | — | 本次检索支持的决策的一句话说明;只进审计日志,不影响排序 |
| `domain` | string | 否 | — | 知识域过滤:`ops / model / common / contrib / runtime` |
| `technology` | string | 否 | — | 技术过滤:`ascendc / triton / tilelang / catlass / platforms / ...` |
| `type` | string | 否 | — | 知识类型(路径 Profile):`apis / operators / guides / examples / optimizations / runbooks / glossaries` |
| `task` | string | 否 | — | 任务维度:`design / implementation / debugging / optimization / testing / migration / lookup` |
| `tag` | string[] | 否 | — | 已注册主题标签过滤;多标签 AND |
| `status` | string | 否 | `stable` | 生命周期:`stable / draft / deprecated / all` |
| `include_unlocated` | bool | 否 | `false` | 包含未声明平台的 draft 卡(要求 status 为 draft 或 all;不能与 platform 同用) |
| `include_shared` | bool | 否 | `false` | 包含跨技术 shared 卡(要求显式 technology) |
| `source_technology` | string | 否 | — | 互操作卡按来源技术过滤 |
| `target_technology` | string | 否 | — | 互操作卡按目标技术过滤 |

所有过滤参数与知识仓 CLI 一一映射,零默认值注入、零参数改写(除 `platform` 在 CLI 侧的 `.cannbot/knowledge.env` 缺省回退)。

### 返回示例(节选)

```json
{
  "schema_version": "knowledge-search.v5",
  "request_sha256": "82fa529b...",
  "query": "DataCopy 对齐要求",
  "match": "text",
  "count": 2,
  "results": [
    {
      "rank": 1,
      "score": 21.2,
      "path": "ops/triton/apis/ir/memory_management/memory_alignment",
      "title": "内存对齐 Memory Alignment(...)",
      "description": "NPU 硬件对齐约束的编译期保障:...",
      "domain": "ops", "technology": "triton", "type": "API",
      "status": "stable", "trust_tier": "unverified",
      "platforms": ["950"],
      "sources": [ { "resource": "https://gitcode.com/...", "role": "implementation" } ]
    }
  ],
  "index": { "...": "同 discover 的 index 块" }
}
```

零命中是合法结果:换关键词、放宽过滤或提高 limit 重试;仍零命中则如实报告,不要编造结果,也不要用其他平台或 DSL 的卡片替代。

## read_card

读取一张知识卡的全文证据。`path` 用 `search` 返回的 `path` 字段(带不带 `.md` 均可;前导 `/` 按 Bundle 根解析)。

### 参数

| 参数 | 类型 | 必填 | 默认 | 语义 |
|---|---|---|---|---|
| `path` | string | 是 | — | Bundle 相对卡路径,即 search 结果的 `path` |
| `offset` | int | 否 | `0` | 0 起行号分页;frontmatter 行计入。**续读永远传上次返回的 `next_offset`**——它是游标,不是行号 |
| `limit` | int | 否 | `200` | 本次最大返回行数;超过 500 截断为 500 |

### 返回(节选)

```json
{
  "path": "ops/triton/apis/ir/memory_management/memory_alignment",
  "title": "...", "type": "API", "status": "stable",
  "card_sha256": "b7573516...",
  "total_lines": 74, "offset": 0, "returned_lines": 74,
  "truncated": false, "next_offset": null,
  "content": "整卡原文(含 frontmatter,按行分页)",
  "frontmatter": { "type": "API", "title": "...", "platforms": ["950"], "...": "..." },
  "sources": [ "frontmatter 中的完整 sources 列表" ],
  "source_headers": [ "Ascend C 头文件证据(存在时)" ],
  "links": [ { "text": "...", "path": "已解析为 read_card-ready 路径" } ],
  "images": [ "正文图片引用" ],
  "index": { "...": "同 discover 的 index 块" }
}
```

- `truncated: true` 时用 `next_offset` 续读,读到 `truncated: false`;
- `sources` / `source_headers` **只报告不抓取**:需要声明原文或实现时另行获取;
- `links` 已解析为可直接作为 `path` 传入 `read_card` 的路径,可作下一跳;
- stdio 模式额外返回 `local_only`(本地卡片绝对路径、sources 根与头文件根;HTTP 模式不返回,保持 `response_sha256` 跨实例稳定)。

## 组件检索工具(可选)

`CANNBOT_MCP_COMPONENT_SEARCH=on` 时,`tools/list` 为注册表中每个启用的组件各增加一个工具。工具名、描述和 `inputSchema` 来自组件自己的声明文件(当前只有 `governance/schemas/component_mcp_tools/ascendc-devkit.yaml`,即 `query_ascendc_capi`),服务端不改写、不补默认值,也不知道任何组件专有的筛选或排序规则。

选择工具时先核对目标平台和接口族。专用工具覆盖的接口选型、用法和参数问题优先使用该工具，通用知识、跨组件问题和其他范围仍使用 `search`。
以 `query_ascendc_capi` 为例，已知接口名时先传 `api`。未知名称时可用 `view="summary"` 和 `limit=5` 先看候选，按操作或关键词选型，如 GM 到 UB 搬运可传 `operation="copy"` 和 `keywords=["GM","UB"]`。
零命中时保持目标不变，减少筛选条件或更换关键词。回答签名、用法、参数或约束前，使用相关命中行的 `document_id` 读取原文。

| 参数 | 类型 | 必填 | 语义 |
|---|---|---|---|
| `platform` | string | 是 | 已确认的目标产品型号,当前仅 `950`;服务端不以本机环境代替用户目标 |
| `cann_version` | string | 是 | 已确认的完整 CANN 版本,保留 beta/RC 等后缀;同一任务追问沿用 |
| `arch` | string | 否 | 目标架构号,当前仅 `3510` |
| `api` | string | 否 | 已知接口名(如 `asc_abs`);未知接口名时改用下面的筛选参数 |
| `operation` / `kw` / `keywords` / `stage` / `category` / `api_class` / `dtype` / `feature` / `param` | string / array | 否 | 按归档声明的操作、关键词、阶段、分类、接口类别、数据类型、特性或参数筛选;分类取值以归档内机器 Skill 为准 |
| `convert` | array[string] | 否 | `[源类型, 目标类型]` 数据类型转换条件 |
| `deps_of` / `kind` / `reverse` | string / boolean | 否 | 接口关系查询;`kind` 为关系类型,`reverse` 反向 |
| `changed_in` | string | 否 | 查询指定版本中的变更,不替代 `cann_version` |
| `enum` | string | 否 | 枚举查询 |
| `gap` | string | 否 | 按关键词查询已登记的资料或关系缺口,只可与 `limit`、`view` 组合 |
| `limit` | integer | 否 | 返回数量,正整数;省略时沿用组件默认值 |
| `view` | string | 否 | `full`(默认,完整机器 JSON)或 `summary`(摘要视图);候选顺序、数量、版本与证据身份不变 |

- 调用前服务端按声明校验原始参数:未知字段、类型不符和内部控制参数(如 `--knowledge-root`)一律返回 `invalid_request`,不会启动组件进程;参数组合规则由组件 CLI 自己判定。
- 返回组件原生结果 JSON(候选顺序、结果数、来源与截断标记原样保留),服务端只移除其中的服务器路径。`results` 中可读取的行附带 `document_id`,缺口行(`gap_id`)没有。
- 结果是机器 JSON:Agent 直接消费;人类问答仍需按下文读取原文并核验证据。
- 上游已知限制:枚举头文件反查和公共依赖页(`deps_of`)过滤不完整,零命中不能证明枚举或依赖不存在。

## read_component_document

读取一条组件检索命中在**原快照**中的正文。只要启用了至少一个组件工具,该工具就在列表中出现一次,所有组件共用。

### 参数

| 参数 | 类型 | 必填 | 默认 | 语义 |
|---|---|---|---|---|
| `document_id` | string | 是 | — | 组件检索结果行里的 `document_id`,原样传入 |
| `max_bytes` | integer | 否 | 组件默认(128 KiB) | 本次返回正文的上限(字节),不超过 1048576;超出时返回 `invalid_request`,可调大后重试 |

### 返回(节选)

```json
{
  "source_commit": "artifact:<归档 sha256>",
  "platform": "950", "cann_version": "9.2.0", "arch": "3510",
  "files": [{"path": "docs/...", "sha256": "<正文内容哈希>", "complete": true, "text": "正文"}]
}
```

- `document_id` 由服务端签名,绑定组件、快照、平台、架构、完整版本和公开文档路径;篡改、其他部署签发或非规范拼写的标识都返回 `invalid_request`,并且不会启动组件进程。
- 原快照已不可用时返回 `not_ready` 并提示重新检索;服务不切换到更新的归档,也不回退到知识卡。
- 返回内容只含这一份文档;正文哈希由组件按原文计算,可用于核对。

## 典型流程:查 950 平台 DataCopy 的对齐要求

一次完整的「确认平台 → 检索 → 读卡 → 续读/深读」:

```
1. discover                              # 健康检查 + 确认覆盖
2. search(query="DataCopy 对齐要求",
          platform=["950"],
          limit=5)                       # 定位候选卡
3. read_card(path=<第2步 rank=1 的 path>) # 读全文(默认 200 行)
4. truncated=true → read_card(path, offset=next_offset)
   或:沿 read_card 返回的 links 继续读相关卡
```

搜索技巧:

- 查**确切 API / 类名 / 宏**用 `match: literal`(整串原样匹配,不要把多个词当必然短语);
- 概念性、多约束问题用默认 `text`,把准确 API 名或首发错误信号放进 query;
- 中文查询召回不到英文知识卡时,把查询翻译成英文关键词传 `alt_query` 做双语双搜:两腿共享过滤条件、名次交错融合,英文卡也能进入结果(要求 `match=text`);
- `stable` 之外的生命周期卡(draft/deprecated)需要有明确理由再查;
- 结果排序不能代替声明核对:同名 API 不同家族时按返回的完整声明区分。

## 错误分类(error_kind)

工具失败按 `error_kind` 结构化返回,完整症状→处置对照见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md):

| error_kind | 含义 |
|---|---|
| `platform_missing` | search 缺平台参数且无缺省,报错指导补参(fail-closed) |
| `index_missing` / `index_stale` | 索引缺失/过期,拒绝服务,交由维护者重建 |
| `path_not_indexed` | read_card 的 path 不在索引中;用 search 获取有效路径 |
| `path_out_of_bundle` | 路径越界(Bundle 根之外) |
| `invalid_request` | search 的 `match` 或 `status` 不在支持的枚举中 |
| `invalid_argument` / `offset_out_of_range` | 分页参数非法 |
| `subprocess_timeout` | CLI 子进程超时被杀(仅 `CANNBOT_MCP_ENGINE=subprocess` 模式;默认 in-process 引擎无子进程,不产生该错误) |
| `cli_error` | 其他 CLI 失败 |
| `internal` | 服务器内部错误 |

组件检索工具与 `read_component_document` 的失败统一为 `{"status": "error", "error_kind": ..., "tool": ..., "error": "固定文案"}`,不含组件 CLI 的原始错误文本和服务器路径:

| error_kind | 含义 | 下一步 |
|---|---|---|
| `invalid_request` | 参数未通过声明校验或组件组合规则;或 `document_id` 不可用 | 按声明修正参数;重新检索取新的 `document_id` |
| `not_ready` | 检索:目标未准备;读取:原快照已不可用 | 由部署者准备该目标;读取则重新检索 |
| `unavailable` | 组件已停用或不可用 | 确认注册表 `status`,或改用知识卡工具 |
| `overloaded` | 组件队列已满或等待空位超时 | 稍后重试;持续出现时调大并发或排队配置 |
| `timeout` / `output_limit` | 组件进程超过时限或输出上限,已被终止 | 缩小查询范围后重试;持续出现交维护者排查组件 |
| `protocol` / `execution` | 组件结果无法识别,或进程无法运行 | 交维护者用组件 CLI 复现 |
