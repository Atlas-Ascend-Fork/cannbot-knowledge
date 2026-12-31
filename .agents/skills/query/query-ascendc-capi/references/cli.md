# 独立组件检索 CLI

`<skill>` 为完整 checkout 中的 `.agents/skills/query/query-ascendc-capi`，安装器用链接保留规范源和
相邻注册表。Python 环境依赖根目录 `requirements.txt`。当前 DevKit 仅支持 `950` / `3510`。

## 最终消费者与输出

分支按最终消费者判断：人类通过 Agent 提问仍为 Human；下游 Agent 或自动流程继续消费结构化
结果时为 Agent。请求发起者、当前执行者及脚本调用方式均不能代替这个判断。消费者的选择由
Skill 工作流处理，CLI 始终输出机器 JSON，不新增消费者参数或自动判别逻辑。

- Agent：默认 full，直接交付本次原生 JSON；不附解释、Markdown 围栏或自造包装，默认不批读正文。
  下游明确接受摘要时可选 summary。零命中和结构化失败同样直接交付，由下游继续处理。
- Human：先用 summary 和 output 保留检索依据，再按需批读并核验正文，组织人类可读回答及来源；
  上下文不足时向人类澄清，错误如实说明。多个 Agent 代人类完成问答仍走此分支。

full/summary 只控制机器结果的详略。Human 的最终回答由执行 Skill 的 Agent 根据 JSON 和实际
证据组织；机器脚本不调用语言模型生成答案。只命中候选不能冒充全文核验完成。

## 入口与目标

```bash
python3 <skill>/scripts/component_search.py capabilities
python3 <skill>/scripts/component_search.py prepare \
  --platform 950 --cann-version 9.2.0 --session-id <稳定会话标识>
python3 <skill>/scripts/component_search.py search \
  --platform 950 --cann-version 9.2.0 --session-id <稳定会话标识> --api asc_abs --limit 5 --view summary
```

四个子命令均支持 `--knowledge-root <repo>`、`--registry <yaml>`、`--component <id>`。
默认根为脚本所属 checkout，默认注册表 `governance/schemas/component_search.yaml`，
默认组件 `ascendc-devkit`。这里的根仅定位注册表和产物，不要求存在知识卡或 Query 索引。

prepare/search 的公共参数：`--archive-url`、`--platform`、`--arch`、`--cann-version`、
`--session-id`、`--refresh`；prepare 还可用 `--cache`，必须位于根内 `artifacts/`。
显式平台优先，其次环境/项目 `.cannbot/knowledge.env` 的 `CANNBOT_KNOWLEDGE_PLATFORM`，
最后由官方核心探测。A2/A3 不受本入口支持；显式/项目缺省 A2/A3 在准备前拒绝。
不默认950。未给版本时读本机包元数据，同会话复用前也由官方探测器重新确认；SDK 改变后选择当前版本的索引，
无法再次确认时返回 needs_context，不能复用旧版本。平台和版本分别确认；显式给出版本时，仍须重新确认
依赖探测的平台，不能因固定版本而沿用失效的平台判断。显式架构与平台冲突是参数错误。

同一任务中用户确认过的目标由调用方沿用，每次调用继续传入对应平台和版本，直到用户明确切换。
例如先指定9.2.0，SDK随后变为9.3.0时仍传9.2.0；用户改查9.3.0时再切换。脚本不解析聊天记录，
session-id只绑定缓存复用，省略版本参数仍表示本次允许本机探测，不表示自动继承先前CLI的显式版本。

CANN 版本是查询目标，不是归档发布版本。默认读取官方 `master/` 父目录，按目录名选择日期最新的
有效 `YYYYMMDD/` 快照，raw 包与校验清单来自同一日期，不请求 `latest/`。目录清单请求带唯一参数
以避开旧 CDN 缓存；归档下载地址保持固定日期。传入9.2.0不表示自动下载9.2.0专属归档。
记录返回的实际日期 URL、归档 SHA、版本和架构，不能把某个快照的覆盖泛化为全部版本。
目标版本由归档机器核心校验，完整保留预发布后缀和额外数字段，例如 `9.3.0-beta.1`、`9.2.0.1`。
准备、查询、证据读取及缓存身份使用同一完整版本，不以正式版索引代替预发布目标；旧会话若记录了
被截断的目标版本会失效并重新准备。能否回答某版本仍取决于该快照的实际证据覆盖。

## 查询维度

search 支持字符串参数 `--stage`、`--operation`、`--category`、`--api-class`、`--dtype`、
`--kw`、`--feature`、`--changed-in`、`--api`、`--deps-of`、`--kind`、`--param`、`--enum`、`--gap`，
以及 `--convert SRC DST`、`--reverse`、`--keywords <词...>`、`--limit <正整数>`。
`--kind` 只接受 requires、configures、constrained_by、related、replaced_by。
keywords 为 AND；具体分类词和语义由同一归档的机器 Skill 定义，不能猜测枚举。
已知 API 初查只用名称，不叠加未经核实的筛选项。未知名称可用 kw/keywords 或已知 operation。

### MCP 参数声明

组件注册表通过 `mcp.tool` 引用
`governance/schemas/component_mcp_tools/ascendc-devkit.yaml`，工具名为 `query_ascendc_capi`。
服务端开启 `CANNBOT_MCP_COMPONENT_SEARCH=on` 后加载通过启动校验的组件声明，实际工具以 `tools/list` 为准。
它要求传入已确认的platform和cann_version，可选arch；api和其他查询维度均可选，支持未知名称选型。
查询维度与本节CLI一致，额外开放view；api_class、changed_in和deps_of对应同名连字符CLI参数。
数组keywords、convert及布尔reverse、整数limit保留原类型；view默认full，limit未传时沿用机器核心。
不另设至少一个查询条件或普通查询字符串长度上限；gap与其他筛选的组合限制仍由现有脚本校验。
客户端不能指定component、knowledge_root、registry、archive_url、缓存路径、refresh或服务器输出路径。
session_id等资源复用上下文由服务端管理；output是本地交付方式，远程结果由调用方按需保存。
平台和版本由调用方沿用用户目标，不能探测服务器环境来替代用户工程。
参数声明、CLI映射和同目标本地结果的对照由 `evals/test_component_mcp_declaration.py` 验证；
MCP 的工具注册与调用由 `mcp-server/tests/test_component_tools.py` 验证。

### 只读服务接口

注册表的 `mcp.entrypoint` 指向本仓消费脚本，相对于完整 checkout 根目录解析；
`mcp.tool` 仍相对于注册表目录解析。服务端只执行受信注册表中的仓内普通 Python 文件，
校验实际路径不越界且不经过符号链接；客户端不能提供脚本路径或命令。

部署方逐个准备需要提供服务的目标。每次显式 prepare 成功后，在组件缓存的 ready-targets.json 中
原子记录目标平台、完整版本、架构、归档及契约身份。不同版本可分别准备并同时保留；
当前不提供批量准备命令或固定的版本支持清单。9.2.0 只是示例，不是强制版本。
普通 search 内部的按需准备不会改写已发布目标的选择。部署时若使用自定义缓存，应为准备和
运行进程设置相同的 `CANNBOT_ASC_DEVKIT_CACHE`，指向同一 checkout 的 artifacts 子目录。
单次 prepare 的 `--cache` 不会改变后续 capabilities、search 和 read 的默认位置。

准备任务通过 `writer.lock` 串行运行。下载、新建及修复索引时，其他有效目标可继续读取。
索引在同一文件系统的临时目录构建并校验，失败时保留原目录。替换已有索引或快照、清理旧资源和发布清单时通过 `prepare.lock` 与读请求互斥。

发布清单损坏时，只读检索返回 not_ready，普通检索仍可准备资源并暂停清理无法确认引用的快照。
显式 prepare 成功后用本次已验证目标重建损坏的清单。其余版本需逐个重新发布，
用 capabilities 确认就绪列表。权限或路径错误需先修复部署配置，不能视作清单损坏。

只读检索和正文读取先检查组件状态。组件为 pending 时，即使已有可用索引或停用前的命中记录，
也返回 unavailable（退出2）。恢复 active 后可继续使用仍有效的已发布目标。

显式 prepare 同时保存覆盖校验结果和文件状态摘要。只读搜索、就绪发现和正文读取可跨进程
复用同一归档、目标、索引路径和组件契约下的校验结果。旧记录缺少摘要、平台不支持可靠检测、
文件或权限变化时执行完整校验。校验失败返回 not_ready，查询不写回摘要。复制缓存或修改权限后
如需恢复快速复用，可在最终部署位置重新执行 prepare。机器检索自身的新鲜度检查和逐页正文
哈希核验始终保留。旧快照不匹配当前发布记录时，按原归档执行完整校验。

```bash
python3 <skill>/scripts/component_search.py prepare --platform 950 --cann-version 9.2.0
python3 <skill>/scripts/component_search.py capabilities
python3 <skill>/scripts/component_search.py search --no-prepare \
  --platform 950 --cann-version 9.2.0 --api asc_abs --view full
```

capabilities 保留原有注册状态，增加 ready_targets；仅列出当前通过本地快照、索引、契约和覆盖校验的
平台/架构/完整版本。空缓存时返回空数组；缺失、损坏或失效的目标不列入，并在 readiness_errors 中
按项返回固定的 `error_kind` 及可确认的 `platform`、`cann_version`、`arch`。该命令不联网、不创建缓存，也不更新时间戳。
发布记录的校验标识失效时，若本地完整校验通过、覆盖统计一致且校验期间文件状态未变，`validated_guards` 会返回可复用的校验标识。
托管 MCP 在进程内保存这些标识。后续只读请求重新计算并比对文件状态，变化时恢复完整校验。

`search --no-prepare` 必须显式传 platform 和 cann_version；950 的 arch 缺省为3510，显式冲突时拒绝。
从已发布记录选择唯一目标，持只读打开的共享锁，按现有规则验证后调用同一个官方检索入口。
不探测服务器SDK/设备、不联网、不下载/解压/重建、不创建会话或更新缓存时间，也不回退其他版本。
不允许与 refresh、archive-url 或 output 组合；session-id 不参与只读定位，不创建会话文件。
服务端自动加入 no-prepare，不将它开放为工具 inputSchema 的查询参数。
若机器返回了 `source_commit`，必须与所选归档的 `artifact:<sha256>` 一致，冲突时返回 `protocol`。
同一快照和目标下，公开查询维度、full/summary、缺口查询及排序沿用原实现。
目标未发布或资源不再可用时返回 status=not_ready、退出1；参数错误退出2。

服务端从真实检索结果取得 source_commit、platform、arch、cann_version 和文档相对路径，
可以不创建结果文件，直接读取原快照正文：

```bash
python3 <skill>/scripts/component_search.py read --read-only --json \
  --source-commit artifact:<归档SHA256> --platform 950 --arch 3510 \
  --cann-version 9.2.0 --paths <所选文档相对路径> --follow-links 通用约束
```

read 的 result 与 source-commit 二选一；显式快照身份仅能用于 read-only 模式，仍要求目标平台与版本。
也可用 read-only 配合已有 result，但不能混入另一份显式身份。只读模式仅接受文档相对路径，
沿用公开文档白名单、内容指纹、链接、页数和字节预算检查。它使用原 source_commit 对应的快照，
不会用新归档替代旧正文；缺失、变化或校验失败返回 not_ready 并提示重新检索，选择未登记的文档、非公开路径或超出读取预算时返回 invalid_request。
整个读取不联网、不准备、不更新使用时间；json 输出 asc-devkit-evidence/1，包含来源、目标、正文、
指纹和完整性标记。未加json时仍按既有全文文本交付，旧 read --result 调用方式保持兼容。
服务端负责把正文读取能力开放给远程调用方，并在对外返回时移除 root、local_path 等服务器绝对路径。
Human 问答仍需选择页面、阅读核验后组织回答。

已发布目标引用的快照不受会话过期回收影响。
更换已发布目标后，旧结果仍可在快照保留期内按原身份读取；资源确已回收则明确拒绝。
首次使用这些接口须在部署阶段重新执行单版本 prepare；旧会话缓存不自动冒充已发布目标。

子进程固定 `ASC_SEARCH_NO_LLM=0` 以输出完整机器 JSON；覆盖调用方的紧凑输出设置，不修改其环境。
CLI 不接受整段自然语言或 JSON 过滤文件；调用方整理维度并负责读证据。

### 缺口查询

`--gap <关键词>` 检索当前已准备索引的 `gaps.json`，用于查询已登记的范围或关系缺口，不搜索API正文。
目标平台、架构、CANN版本与归档仍用于选择并验证索引。只有调用缺口查询时采用注册表中的
`search.gap_command`，不向官方脚本附加逐文档的版本过滤；普通API查询保留原平台和版本过滤。

```bash
python3 <skill>/scripts/component_search.py search \
  --platform 950 --cann-version 9.2.0 --session-id <稳定会话标识> --gap 同步 --limit 5
```

gap关键词可与limit及view/output、目标和准备参数组合，不能与api、deps-of、enum、param、keywords、
其他文档筛选、kind或reverse混用；不兼容组合和空关键词在准备前返回invalid_request，不静默忽略条件。
结果保留原生JSON、来源与目标索引身份；缺口条目没有逐条版本适用性保证。合法零命中只说明没有匹配到
登记项，不证明资料完整，也不证明对应能力存在或不存在。Agent/Human按最终消费者规则处理结果。

### 已知查询限制

在已复测的 `20261215` 归档中，机器核心将独立查询结果与文档平台/版本过滤求交，而入口会注入
已确认的平台和目标版本。因此，`--enum asc_load_l2_cache_mode` 的头文件结果会被过滤掉；
`--deps-of asc_abs --kind constrained_by` 也会丢掉没有950产品标记的公共约束页。
这两条路径尚未完整可用，
不能把空结果当作没有枚举、没有依赖或不存在能力。

普通 API 查询返回的头文件位置及正文的显式公共约束链接仍可按证据流程读取。保留实际错误，
不移除目标过滤、改写归档机器核心或全树扫描来掩盖这些限制；需修正接口适配与官方核心的
非文档结果过滤契约后，再对真实归档复测。该观测只适用于上述快照，不推断其他日期也相同。

`--view full|summary` 只控制消费视图，不传给机器核心。默认 full 保持原生完整 JSON。
summary 保留原 schema、候选顺序、count/matched_count/truncated、来源身份、标题、描述、why、版本、
version_context、version_changes 和头文件位置；依赖 condition/out_of_scope、枚举 enum 原样保留，
完整 signatures 改为 signature_count，示例只保留本地证据路径，
gap 条目原样保留。它不新增候选、不改排序、不替代读文核验。普通问答优先 summary，完整机器契约
或重载细节需求再取 full。两种视图仍使用同一官方查询入口。

## 同步保存与批量读证据

search 的 `--output <新JSON文件>` 将当前 view 的真实 JSON 同时保存并打印，文件内容与 stdout 逐字节一致，
包括结构化失败。它不进入机器筛选维度，不新增检索。目标已存在时拒绝覆盖；仓内只写 artifacts，
不能写组件缓存或源码；仓外使用调用方指定的本次产物目录。未提供该参数时保持原有 stdout 行为。

```bash
python3 <skill>/scripts/component_search.py search --platform 950 --cann-version 9.2.0 \
  --api asc_abs --view summary --output <本次新结果文件>
python3 <skill>/scripts/component_search.py read --result <本次结果文件> \
  --paths <所选文档相对路径> [<其他所选文档路径>] --follow-links 通用约束
```

read 接收同一来源的完整或summary结果，`--paths` 必填，选择1至8个页面；绝对路径须位于该快照。
`--follow-links` 可选，按明确指定的 Markdown 链接标题跟随一跳本地页面，忽略外链并去重，不递归。
`--max-bytes` 为全部页面的总字节预算，默认131072、最大1048576；超预算或超过8页整体失败，
不静默截断。只读取配置缓存中来源身份一致、有准备指纹且仍匹配内容SHA-256的公开Markdown文档，
拒绝越界、符号链接、机器目录、未登记文档和变化的内容。不联网、准备、建索引或新增候选；
只在组件缓存维护锁和最近使用时间，防止准备过程同时替换或回收正在读取的快照。

成功时stdout为带来源、真实路径、内容SHA-256、原始行数和完整原文的文本，以
`END evidence complete=true` 结束，missing_links列出未匹配标题。读取成功不等于Agent已看完工具输出；
若工具界面截断，继续补读缺失内容。来源、路径、预算、内容不一致等错误仍为JSON，退出2。
批读只提供证据，平台/版本适用性、是否需要某条依赖与是否足以作答仍由调用方核验。

## 返回与失败

| 命令 | 输出 | 退出码 |
|---|---|---|
| capabilities | 注册状态及经本地校验的 ready_targets；不访问远端或改变本地准备状态 | 0，必须读取 JSON |
| prepare | ready，含 data_root、index_dir、machine_skill_dir、archive_sha256、coverage、platform、arch、cann_version | 0 |
| prepare | unsupported / unavailable / needs_context | 1 |
| prepare | error | 2 |
| read | 全文证据文本，含来源、路径、内容指纹、行数和结束标记 | 0 |
| read --json | asc-devkit-evidence/1 正文证据 JSON | 0 |
| search --no-prepare / read --read-only | not_ready，目标尚未发布或原快照/索引失效 | 1 |
| read | 结构化读取错误 | 2 |
| search | 原生 asc-search-results/1，含合法零命中或 gap 结果 | 0 |
| search | 结构化失败或不支持状态 | 2 |

参数语法错误也返回 JSON，退出2。错误分类 `error_kind` 包括 invalid_request、configuration、
permission、transient、integrity、protocol、execution。先保留实际错误；新入口没有固定 fallback，
不自动运行知识卡 Query。needs_context 由调用方澄清，unsupported 表示当前平台/归档覆盖不足，
unavailable 表示未注册或 pending。not_ready 表示只读目标不可用，须由部署方重新准备，查询不自动修复。
零命中不证明 API 不存在。

成功结果须有注册 schema、results 列表及与条数一致的整数 count，每条有非空 path 或 gap_id。
`matched_count`、`truncated` 等原生字段保留，不把 count 当成全部匹配数。

## 缓存与校验

默认缓存 `<repo>/artifacts/ascendc-devkit`，共享下载位于 `artifacts/component-search/downloads`。
环境/项目配置 `CANNBOT_ASC_DEVKIT_ARCHIVE_URL`、`CANNBOT_ASC_DEVKIT_CACHE` 可覆盖来源和缓存，
显式 CLI 优先。来源只接受无凭据、查询串或片段的 http(s) 目录或 tar.gz，其目录需有唯一 tar.gz
的 checksums.txt。下载与校验按 SHA-256，白名单解压，索引按 SHA/目标版本/架构/检索面隔离。

注册表 `archive.selection: newest_date` 将 `archive.url` 视为日期快照的父目录；只接受直接子链接
中日历有效的八位日期目录，忽略 `latest/`、父目录、外部链接和普通文件。未声明 selection 时为
`direct`，直接读取给定目录。CLI 或环境/项目配置将来源覆盖为其他固定日期目录或 tar.gz 时，
按直接来源处理。没有有效日期、最新日期缺文件或 SHA-256 不匹配时报告失败，不自动改用旧日期
或 `latest/`。日期目录清单大小限制为1 MiB。

快照、索引与会话绑定注册契约摘要。首次准备与缓存变化时验证实际文件、目标元数据、新鲜度与950范围覆盖；
旧索引无效时重建一次，新构建仍无效则清理并报错。缺头只排除明确不支持950且非目标依赖的页，
共享、目标和未知页继续阻断。校验复用归档内 ensure_index/query 和产品解析器，不改官方索引。

POSIX 同会话 ready 保存准备结果和文件变更摘要，覆盖快照、索引、目录项及入口实现，使用设备/节点、
类型、大小、mtime 与 ctime；不读取所有文件正文。摘要一致时复用已完成的外层验证，机器 search
仍执行自身的新鲜度检查。任一变化、旧记录没有摘要或非POSIX平台继续完整验证；同长度编辑并恢复
mtime 仍由 ctime 检出。私有摘要不进入 prepare 返回或搜索证据，刷新与新会话仍重新准备。

稳定 `--session-id` 或 `CANNBOT_AGENT_SESSION_ID` 可复用有效 ready；全部目标已显式确认且本地校验通过时不联网。
仍依赖探测的维度须重新确认，目标变化或无法确认时不能沿用旧ready；重新准备时可能联网。
新会话或 `--refresh` 重新读取父目录并选择最新日期；同 SHA 的下载缓存仍可复用。来源选择策略
变化使旧会话缓存失效。失败不持久化 ready，会话最多保留7天、128个文件，成功复用会刷新会话使用时间。
新快照不立即删除旧快照：当前归档、有效 ready 会话引用的归档和最近7天使用过的快照继续保留；
显式prepare发布目标引用的归档也持续保留，不依赖只读查询写入使用时间。
其余快照及关联的组件下载/索引在后续准备时回收。临时进程生成的结果也享有最近使用的保留期。
搜索和 read 使用期间持有缓存读锁，替换与回收时持有写锁。POSIX 多个读操作可并行，Windows 保守串行。
超过保留期且无有效会话引用的历史结果可能失去本地资源，届时重新检索并明确新的来源身份。
只写 Git 忽略的 artifacts，不修改知识卡、卡片索引、SDK 或全局环境；组件结果不进入卡片审计链。

## 旧 CLI 兼容

原 `.agents/skills/knowledge-query/scripts/component_search.py` 暂保留一版，仅通过子进程单向
转发到本入口，stderr 输出弃用提示，stdout 保留机器 JSON 和退出码。旧失败结果继续附加
`fallback=knowledge-query` 提示，旧 capabilities 保留空 human_extension；提示不执行检索。
新调用统一使用本 Skill，不依赖旧路径或旧 Python 模块内部函数。
