# Knowledge Skills

本仓维护 `knowledge-query`、`knowledge-ingest`、`knowledge-lint` 三项基础 Skill，Ascend C API 专用消费流程 `ascendc-api-knowledge-query` 与 Runtime API 推荐流程 `runtime-api-knowledge-query`，独立组件检索 `query-ascendc-capi`，仓内专用的 `ops-knowledge-trace-ingest`、`model-knowledge-trace-ingest` 与 `knowledge-issue-handler`，以及 `ops-knowledge-vv-ingest`、`ops-knowledge-cv-ingest` 两项源码级 Operator producer。技术事实始终属于 `knowledge/`；Skill 保存生产、消费和治理这些事实的方法，不保存另一份领域知识。

具体执行接口只在各 Skill 自身的 `SKILL.md` 和 `references/` 中维护，本页只定义仓库级行为与协作边界。
组件查询 Skill 按 `.agents/skills/query/<Skill名>/` 分类，每个子 Skill 独立维护入口；
`query/` 不放聚合 `SKILL.md`。安装器将选中的 Skill 链接到项目 `.agents/skills/<Skill名>/`。

场景 Scope 是可选输入和卡片声明。Ingest 只接收来源支持的卡片条件；Query 仅使用调用方显式确认的条件排除冲突，保留未知并解释待确认前提；Lint 校验结构、注册值和路由。三者共用治理 Contract，Scope 不增加联网、回写或自动重建索引的权限，未传 Scope 的旧查询保持原行为。

## 分工

| Skill | 输入 | 输出 | 写入边界 |
|---|---|---|---|
| `knowledge-query` | 技术问题、decision、目标平台和可选范围条件 | 实际覆盖、候选 OKF Concept 或 search/ready/outcome receipt | 只读；只在调用方指定路径创建新审计产物 |
| `ascendc-api-knowledge-query` | Ascend C API 问题、硬件平台和按需提供的本地 CANN 包路径 | 经平台过滤和全文核验的 API 结论、相关卡片及头文件证据/缺口 | 只读；检索和审计委托 Query |
| `query-ascendc-capi` | 950（3510）C API 问题、目标平台及 CANN 版本 | 官方组件机器 JSON、经文档与声明核验的结论或缺口 | 只写 Git 忽略的组件缓存与索引，不写知识卡 |
| `runtime-api-knowledge-query` | Runtime API 需求、目标产品及已知版本条件，或 CUDA 替代问题 | 有证据边界的候选接口、差异、配套调用和缺口 | 只读；复用 Query，不自动迁移工程 |
| `knowledge-ingest` | 固定来源、变化类型、目标路径、待表达结论和当前知识语料 | 路由决策、候选 Concept、Git 来源账本；按需生成且由 Git 忽略的链接图谱和 API 引用建议 | 可以创建候选卡；图谱和引用建议只读正文，产物不提交、不发布 |
| `knowledge-lint` | 单卡、完整知识仓或问题材料 | 分级确定性 Finding 报告或可复现 Issue 草稿 | 只读 |
| `knowledge-issue-handler` | 本仓的单个或批量 GitCode Issue，以及 Handler 运行材料 | 按知识问题、知识需求、工具缺陷和治理建议分路由的分析与回复稿 | 仓内使用；默认只读，沿用 Handler 运行目录，不自动外发或修改知识 |
| `ops-knowledge-trace-ingest` | 本仓可读的算子开发 trace、日志或已归一化事件流 | 经证据门禁、独立审查、Lint 和检索验证的 Ascend C Runbook | 只在本知识仓使用；只写经审查卡、导航和日志 |
| `model-knowledge-trace-ingest` | 各类 Agent 的本地运行轨迹、消息导出或统一事件流 | 先归一化，再批量提取模型优化、框架适配及相关环境调试知识，经归并、策展和独立审查形成模型 Runbook | 只在本知识仓使用；本地解析与校验独立维护，远端筛选和客户端调度在外层，Skill 只写经审查卡、导航和日志 |
| `ops-knowledge-vv-ingest` | 固定版本源码、唯一逻辑算子、入口、平台和独占目标文件 | 不含可达 Cube/AIC 或 MIX_CV 节点的源码级 Operator 卡 | 只写任务指定的最终卡 |
| `ops-knowledge-cv-ingest` | 固定版本源码、唯一逻辑算子、入口、平台和独占目标文件 | 含可达 Cube/AIC 或 MIX_CV 节点的源码级 Operator 卡 | 只写任务指定的最终卡 |

常规知识建设按[贡献指南](../../CONTRIBUTING.md)先用 Query 查重并提交知识 Issue，明确缺口、生产方法和预期效果；通用来源由 Ingest 形成候选卡，本仓内的开发 trace 由 Ingest 路由到 trace producer，源码级完整算子由 VV/CV 中唯一匹配执行族边界的 producer 直接写目标卡；随后执行全库 Lint，用目标条件验证召回和验收场景，再提交关联 PR，由 committer 检视后合入。知识错误修复可直接在 PR 中提供修正依据与场景验证，无需前置 Issue，仍须满足适用的知识检查。只读问答不需要执行完整流程；人工编辑已有卡也可以不用创建能力，但仍应查重、Lint 和验证召回。

Skill 等公共组件的新增、优化或主动行为调整按同一贡献指南提交 RFC、提供 A/B 实验报告，再提交关联 PR 供 committer 检视。新增能力扩展优先并保持兼容，优先复用现有接入点；内部重构可修改原实现，主动改变既有行为须说明影响、迁移与回退，并验证原有路径和新增能力。检索脚本 bug 等纠正错误或恢复既定行为的缺陷修复可直接提交 PR，无需前置 Issue/RFC 或完整 A/B，仍须提供复现方式、修复依据与相关回归结果；含新增能力或主动流程调整的改动应拆分贡献。具体材料与检视条件由贡献指南统一维护；这些外层评审要求不增加各 Skill 的执行和写入权限。

## Query

Query 是 CANNBot Profile 的专用、确定性 consumer，不修改知识正文。索引构建器先按统一 Contract 校验全部 Concept，再把卡片、词项、行数和指纹原子写入 Git 忽略的 `artifacts/indexes/`。日常 Query 只消费经过校验的持久化索引，并对卡片集合、时间戳和治理指纹执行 stale check；完整校验还会从知识卡重新推导 document/posting 行，并继续使用同一只读连接。索引缺失、损坏、查询表不一致或内容陈旧时失败关闭，不临时扫描全库或静默重建。

它提供两类能力：

- **覆盖发现**：统计实际存在的 domain、technology/scope、OKF `type`、路径 `profile` 和 `status`；domain 根、`ops`/`model` 的 index-only route 和 Registry 中没有 Concept 的分类不计入覆盖。
- **知识搜索**：先执行结构化过滤，再做确定性词法评分，返回需要继续打开和核验的候选卡。

主要过滤语义：

| 条件 | 行为 |
|---|---|
| domain、profile、status | 精确匹配；默认只返回 `stable` |
| task、`tags` | task 规范化为 `task.*`；多个条件使用 AND |
| technology/scope | 默认只匹配所选 route 的专属卡 |
| shared | 只有显式要求时附加所选技术同领域的 shared 卡，不放宽到其他 DSL |
| platform | 普通搜索必须有目标平台；可显式提供，也可由项目 `.cannbot/knowledge.env` 的 `CANNBOT_KNOWLEDGE_PLATFORM` 提供缺省值，显式参数优先；`agnostic` 卡可匹配任一已注册目标平台 |
| source/target technology | 精确匹配 `Interoperability` 端点 |

Profile 过滤使用目录 ID，例如 `apis`；结果同时返回 OKF `type: API` 和 `profile: apis`。`platforms: []` 不能满足平台过滤，只有显式请求未定位 `draft` 卡时才能返回。精确 API 名在目标平台 `stable` 查询零命中时，调用方先保持目标平台限定 `draft` 补搜已定位草稿卡，仍零命中再另发一次不带 platform、限定 `draft` 且显式包含未定位卡（`--include-unlocated`）的查询；未定位命中只能标为平台待核验候选，不能混入原平台结果或写进同一审计 receipt。Glossary 不携带平台字段，按平台中立术语处理。平台识别可在 `platforms` scope 中暂不传目标平台，其他搜索不能在没有显式参数或项目缺省值时猜测平台。缺省平台不用于 `--include-unlocated` 或平台识别查询；没有缺省值时仍返回参数错误。

Query 当前不按 CANN 版本执行结构化过滤。非 Runbook 卡片可记录 `cann_versions`，搜索结果仍可返回该字段；Runbook 卡不携带该字段，版本边界在正文失效边界。调用方读取正文后自行核对版本边界。

文本评分按标题、摘要、`tags`/`aliases` 和正文递减加权，并使用 `verified` 事件派生信任层级：

- 无事件：`unverified`；
- 只有非 `human:` actor：`machine-confirmed`；
- 至少一个 `human:` actor：`human-reviewed`。

较低信任层级会降权，但不构成访问控制。Agent 先依据脚本返回的路径、title 和 description 选择候选，再打开选中卡片的 `local_path` 阅读完整正文、范围和来源；读完后由 Agent 决定是否沿有效链接继续阅读相关知识或 include，不要求读取全部命中及链接。零命中只说明当前条件下未召回，不证明技术能力不存在。

搜索输出绑定 schema、完整请求、canonical 请求指纹、语料/治理指纹、仓库状态、行数和卡片 SHA-256。失败时结构化 error JSON 同时输出到 stdout 和 stderr，保证管道消费方可见。复杂任务按 decision 原子保存不可覆盖的 search receipt；随后冻结 retrieval state，要求每条 receipt 与 state 使用完全相同的目标平台集合，核对完整索引 provenance，并按原请求重放过滤、评分、排序和命中。

全部 decision covered 后生成绑定各 search receipt 文件 SHA-256 的 ready receipt，再由 outcome manifest 将未被修改的检索链、目标平台实验及产物 SHA-256 绑定到原 decision。

## 独立组件检索

`query-ascendc-capi` 独立承担 950（3510）C API 的资源准备、检索调用和证据消费。组件机器 skill 及文档、include、示例由官方归档提供，本仓复用 `asc-search` 而不另建搜索引擎。组件状态、目标平台、归档来源、白名单、机器入口、索引和覆盖条件统一登记在 `governance/schemas/component_search.yaml`。

输出分支按最终消费者选择：Agent 直接消费真实机器 JSON，Human 根据 JSON 阅读、核验证据后接收可读回答。人类通过 Agent 提问仍属于 Human，不能按请求发起者或执行者身份判断。两条分支共用资源与检索，机器入口保持 JSON 契约；消费摘要只控制结果详略。具体选择、交付和停止条件由本 Skill 维护。

服务部署可提前准备并发布目标索引，由组件只读查询当前已就绪版本，并按原快照身份获取正文。
只读服务不探测服务端环境、不联网、不隐式重建或更新缓存；目标不可用时明确说明尚未就绪。
本地默认调用继续按需准备。组件侧接口不表示MCP服务器已完成注册和部署。

默认归档按注册策略从官方父目录选择日期最新的快照，raw 包与校验清单绑定同一日期，不使用 `latest/`。有效同会话缓存继续复用；新会话或刷新时重新选择日期，失败不自动回退旧快照。固定来源覆盖及缓存接口见本 Skill 参考。

同一任务的追问沿用用户确认的平台和版本，由调用方在后续调用中继续显式传入；明确目标不随本机环境切换。仍依赖探测的平台与版本分别复核，任一无法确认时不得复用该维度的旧目标。缺口登记查询使用同一目标索引，但不施加逐文档版本过滤；缺口记录和普通文档筛选不能混用，合法零命中不证明覆盖完整。

组件查询不依赖 `knowledge/` 或卡片 SQLite，不要求 Query 的覆盖发现。资源与索引只写 ignored 的 `artifacts/`，首次查询和缓存失效时可联网准备；状态查询只读取注册表，active 不证明覆盖已确认。首次准备与变化后完整校验归档、目标与实际索引；同会话未变化时可复用已完成的外层验证，机器搜索仍检查自身新鲜度。目标、共享或归属未知的缺头页继续阻断950；仅明确不支持950且非目标依赖的页面可排除。完整结果与简洁消费视图共用同一候选和排序，消费视图不替代原文证据。调用方可在一次查询中保存并接收同一结果，并显式批读所选证据与指定标题的一跳本地链接；读取核对快照身份和内容指纹，不扩展候选、重排或自动裁决依赖。

项目按任务选择入口：950 C API 使用本 Skill，A2/A3（2201）继续使用既有 API 知识卡；其他知识卡查询保持原行为。两种入口不自动互调、合并排序或共享 receipt/state/outcome。新入口失败保留结构化状态，合法零命中仍是成功。原组件 CLI 暂保留一版单向兼容转发，具体迁移接口仅在独立 Skill 参考中维护。

`devkit` 安装模式仅安装本 Skill，并延后组件资源准备；`consumer`、`contributor` 保持既有知识卡 Skill 集合。组件入口与知识卡入口独立安装、独立调用，不要求同时安装。外部组件证据不写成知识卡或重复事实库。工作流与接口见 [DevKit Skill](../../.agents/skills/query/query-ascendc-capi/SKILL.md)，架构见[组件搜索接入](../../docs/component_search_integration.md)。

## Ascend C API 专用消费

`ascendc-api-knowledge-query` 是显式可调用的专业流程，负责通用 Query 之外的全文阅读、按问题追踪多跳关系，以及将 API 卡的 `source_headers` 相对路径解析到已确认的 AscendC 包根。它依赖并复用 Query 的检索、平台识别、索引和审计，不引入第二份检索实现、SDK 索引或 API 事实库；与 Query 同装，避免独立安装缺少底层能力。通用 API 选择模式仍服务其他技术，Ascend C 场景无需重复执行两套流程。

硬件平台先于普通 API 查询确定；相关卡片仍需独立核对范围。已选卡片的本地来源、本地 Markdown 链接和 include 使用只读路径解析，复用 Query 的知识根与既有来源 Contract。知识链接按统一规则区分当前卡目录相对、Bundle 根相对和同页锚点；解析结果不是已读正文或已验证版本，不扫描源码树寻找替代证据。头文件只在正文不足以回答当前问题时按需读取，实际包版本与文档来源版本必须区分；头文件存在或调用导航不能单独证明平台支持。缺失、冲突或越界保持未确认，消费流程不修改或安装 SDK。

所选卡片的分页阅读保持原文、原始行号和内容指纹，不用摘要代替正文；遇到内容变化要求重新阅读。完成当前页的边界和续读位置在正文之后返回，避免截断前缀仍预告可跳过的范围。页码或文件末尾标志只描述本次返回范围，不是 Agent 已读完整卡片或证据足以支持结论的证明。分页不新增检索、平台豁免或审计状态，也不修改知识文件。

已选卡片之间的字段对照只提供原文上下文，排除 Frontmatter，保留普通正文链接，不搜索其他卡片。对照片段不替代完整阅读，不自动裁决技术冲突；范围和单位的采用判断仍由 Agent 负责。

交付前，消费 Agent 以已读证据复核拟采用的技术判断，区分原文支持的约束和额外推断，并处理跨来源冲突。复核不增加写入权限、自动委派或全库重读要求；最终答复与“已完成阅读”是分别需要核验的结果。

## Runtime API 专用消费

`runtime-api-knowledge-query` 与 Query 同装，复用检索、平台识别、索引和审计，
面向 Runtime API 选型、比较及已有映射支持的 CUDA 候选替代。
输出经全文核对的候选接口、适用范围、差异与证据缺口。明确或项目缺省平台仍按 Query 过滤；
平台缺失或无法解析且无项目缺省平台时，该专用流程直接使用仅限 Runtime 的全平台候选扩展，
不以前一次查询失败为前提；未解析的产品信息和适用性缺口须保留。通用 Query 保留缺平台拒绝。
准确接口名在目标平台查询成功、核验候选后仍未找到定义时，可独立跨平台复查；前缀接口或正文提及
不算准确定义，stable 与 draft 一致。输出区分未收录、支持待确认和来源明确不支持；
保留原目标，列出声明支持范围，并提供目标平台替代路径或说明证据缺口。诊断上下文不修改项目配置，
不改变其他领域的过滤；全平台复查与未定位草稿补搜独立，不能混为同一请求。
候选并集不证明用户芯片适用，其 receipt 不能生成要求明确目标平台的 ready；
确认目标后须按平台重查。草稿不构成生产或兼容保证。本流程只读，不自动联网、迁移工程或编译运行。
具体检索、来源核对和回答结构见 [Runtime API 查询 Skill](../../.agents/skills/runtime-api-knowledge-query/SKILL.md)。

同族选型的确定性检索回归位于 `evals/runtime_api_selection_cases.yaml`，由统一门禁运行：
它断言每道能力提问的正确接口进入候选窗口，并断言接口层标签过滤生效。同族兄弟接口
出现在候选中属于设计预期，不计为失败；该用例集只检验召回与过滤契约，不评价 Agent 的
排除推理、回答结构或技术正确性，也不并入通用检索质量阈值的分母。

## Ingest

Ingest 是通用摄入路由入口；目标已明确的源码级算子任务也可直接使用对应 VV/CV producer，仓内 trace 支持按其 Skill 直接触发。通常把可核验材料蒸馏成候选 Concept；Registry 文档归档中的官方 API/Guide 按声明执行导航页过滤、冗余章节省略和其余正文保留。各入口都遵守对应 producer 的证据和写入边界，由外层贡献流程完成导航、日志及验证。

1. 先区分 Git 与 Registry 登记的文档归档；Git 再按首次接入、同 ref 增量或版本升级路由，文档归档直接读取恢复后的来源；未迁移 producer 明确 defer。
2. Query 查重，决定 create、update、merge、split、deprecate 或 defer。
3. 选择 domain、technology/scope 和路径 Profile；Profile 自动决定 OKF `type` 和允许字段。
4. 固定并完整读取来源，区分来源事实、合理推导和待验证假设。
5. 通常将结论、适用范围、失败边界和验证方法写入正文，不复制大段上游内容；文档归档 API/Guide 不为纯导航页建卡，以逐层 `index.md` 作为唯一目录入口。保留页只省略 Registry 声明的冗余章节、增加 Frontmatter、改写失效链接目标；可在文末追加普通链接，或在这些链接之后增加「配套 API 与常见组合」小节。小节内每条链接可以在同一行用「——」附加一句不超过 110 个字符的机制说明；说明只描述两张卡如何配合、适用条件或失效边界，不新增来源正文没有的接口约束，不换行，也不再包含链接或标题。镜像同步只保留这种文末导航；“产品支持情况”只进入 `platforms`。
6. 新卡默认 `draft`；只有来源、范围和正文满足消费门槛后才使用 `stable`。
7. 写入前调用统一 Contract，并用排他原子创建拒绝覆盖已有卡。
8. 创建后由贡献者更新索引和当天日志。
9. 知识批次完成后执行全库 Lint，重建 Query 索引并运行目标 Query；链接按内容需要添加，图谱和 API 引用建议均按需单独执行。

Git Reference 批次使用 inventory、ledger 和不可覆盖 receipt；文档归档批次按 Registry 的官方 URL 获取，不校验归档或内容树 SHA-256，直接执行查重、受控转换或蒸馏建卡，不生成这三类批次产物。本地完成标记记录来源 URL 与准备时间；刷新来源不会自动修改知识卡，须审查新旧正文、结构与平台差异，完成卡片、导航、Lint 和 Query 后才记录批次完成。

`verified` 只在掌握真实 actor 和时间时填写。固定来源或创建成功不自动产生验证事件。Interoperability 必须位于同领域 `shared`，并声明两个不同的已注册技术端点。

API 引用建议仅在明确需要时扫描算子声明的固定提交源码，未恢复或被修改的 checkout 失败关闭。建议区分源码直接调用与仅有正文的示例，保留证据和歧义处理，但不回写卡片或直接生成边。图谱只消费最终正文链接，不扫描源码。

本地图谱按需从通过 Contract 的 Concept 之间的普通 Markdown 链接生成，节点只有知识卡，边只有有向 `links_to`。Index、外部 URL、固定本地源码、图片和代码示例不形成卡片间关系；孤立卡片可正常入库。图谱不依赖关系判定缓存或专用区块，JSON/HTML 只写入 Git 忽略的目录，不回写正文。

## Operator producer

两项 Operator producer 处理通用 Ingest 无法用固定模板闭合的源码级 API/Host/Tiling/Kernel 事实。任务必须先冻结唯一逻辑算子、固定 Git Commit、入口类型、平台和目标文件；Skill 不自行改变调用层。当前正式 Operator 卡分别以 `aclnn` 承载公开 ACLNN/API 完整链路、以 `direct` 承载独立 Direct Invoke。仅有官方内部 Host/Tiling 入口的请求缺少对应已注册 call-mode，应报告分类缺口并 defer 写入，不能用已有目录冒充另一调用层。

分流只看目标范围内全部 Route 的 Host/launcher 可达 Device 节点：全部节点都不含 Cube/AIC 或 MIX_CV 时使用 VV；至少一个节点含 Cube/AIC 或 MIX_CV 时使用 CV。CV 算子的纯非 Cube Route 仍由同一 producer 闭合，不按单条 Route 拆分 Skill。SIMT、NDDMA、通信、Hybrid 和多 Kernel 本身不触发 CV。

两项 Skill 都必须闭合公开入口或 launcher、Host selector、Tiling/POD、逐 Route Kernel、内存、同步、构建接线和固定来源；闭包或公开平台证据不足时停止写正式卡。

producer 一次只处理一个逻辑算子并只写任务指定的最终卡，不写 index、Registry、日志、图谱或中间账本，不执行编译、真机、数值或性能测试。外层贡献流程负责查重、导航、日志、Lint、索引和目标 Query。两项 producer 的固定标题、Frontmatter 和正文结构由各自模板定义。

## Issue 处理

`knowledge-issue-handler` 是本仓专用的业务适配层，复用 `gitcode-issue-handler` 的队列、分诊、授权、评论和回查，以及 `gitcode-toolkit` 的接口能力；本仓不维护第二套 Issue 状态机、分类 JSON 或评论执行器。这两个依赖以 vendored 副本内置于 `.agents/skills/`（来源 `cann/cannbot-skills` 的裁剪版：仅保留 Issue 处理实际使用的脚本闭包与文档，裁剪清单见各自 `VENDORED.md`，只有 `scripts/fcntl.py` Windows 兼容 shim 为仓内新增），属于 vendored 依赖而**不是**本仓治理 Skill，不计入上面十一项，不由安装器链接到业务项目，也不受本仓 Skill 规范合同约束；更新须先合入上游再按保留集同步副本，不在本仓改写其内部实现。它按知识问题反馈、知识需求、工具与 Skill 缺陷、治理建议/RFC 四类诉求分别路由：知识问题与知识需求必须执行本仓 Query 并阅读全文核对来源、平台和版本，工具缺陷默认只给诊断，治理建议默认 `list-only`。

Handler 自带的规则卡和历史 Issue 案例只提供流程参考，不能替代 `knowledge/` 中的知识卡证据；本仓知识卡也不能替代当前 Issue、当前源码或当前版本的核验。该适配层另提供只读的 PR–Issue 关联扫描：按"Issue 声明修复 PR → Issue 仅提及 → PR 侧反向引用 → 标题相似"逐级下降判定，只有声明阶段且 PR 已合入才进入关单候选，`疑似匹配` 仅作线索；扫描本身不评论、不指派、不关单。默认 `auto-response`、`auto-assign` 关闭，只保存分析和回复稿；开启自动首响也只作用于当前已发起的 Agent 任务，不构成事件驱动触发、后续追问授权或自动关闭。该 Skill 不修改 `.gitcode/`、不自动修改知识卡与索引，也不提供 webhook 或定时运行器；需要无人值守时按独立部署任务另行评审权限、凭据和失败恢复。`knowledge-issue-handler` 本身按公共组件贡献流程评审与演进：现有 `knowledge-lint` 只覆盖 Issue 材料整理、不承载 GitCode 评论与回查，职责缺口由 PR 说明并交 committer 检视；后续主动调整默认行为或新增能力时，先补 RFC 与对照验证再合入。

## Lint

Lint 是离线、只读、确定性的作者门禁，比 OKF 最小 conformance 更严格。

| 范围 | 检查内容 |
|---|---|
| OKF/CANNBot Profile | 根版本、YAML mapping 唯一 key、非空 `type`、路径 Profile 映射、JSON Schema 和字段白名单 |
| 路径与受控值 | domain-route、附加层级、文件名、platform、Tag、技术端点 |
| 生命周期与来源 | `status`、有效日历时间、`verified` actor、`replaced_by`、来源形状、Git 文件 commit 固定格式与 GitCode/GitHub PR/Issue URL；本地来源获取脚本存在且可执行，已恢复来源的归档标记或 Git 提交/来源/工作区合法，在用文件存在 |
| 导航、正文与日志 | domain 根和 `ops`/`model` route 骨架完整；每层索引列出直接子项；行内/显式引用式 Markdown 知识导航目标是 Bundle 内的现有文件，知识卡另可引用登记的固定提交源码文件；图片使用固定 commit 的 Git raw 文件 URL；正文非空、围栏外恰有一个 H1（文档归档主来源 API/Guide 镜像可保留多个）、无 Git 冲突标记或压平表格；日志格式、必需 section 与倒序正确 |

单卡检查不覆盖父级索引和完整目录树；新增、删除或移动文件后必须执行全库检查。统一门禁启用严格来源导航，要求宽 Git tree 来源由同仓库、同 revision 的 blob 来源或正文链接定位。Lint 只确认链接目标和 Bundle 边界，不验证 Markdown 锚点。

Lint 不联网检查 URL，不判断来源是否充分、正文是否正确、实验能否复现、shared 泛化是否合理或跨 DSL 是否等价。Registry 本地来源根不存在时不要求联网恢复；存在时才核对文档归档 URL 完成标记，或 Git 固定提交、远程来源、干净工作区和被引用文件。Lint 固定执行自身版本的 Contract，目标根 Contract 不一致时失败，不导入目标根 Python。结构通过不等于结论正确。知识内容、检索、图谱、编译、治理或下游使用问题的材料整理也由 Lint 承载；它只生成本地 Issue 草稿和 `needs-info`，不会自行向外部系统提交。

## 共同约束

- 十一项 Skill 共同遵守 `governance/schemas/` 和 `governance/contracts/`，不复制或放宽字段、路径和注册值。
- 十一项 Skill 的规范合同由 `SKILL.md` 的 `name`、`description` 和正文，以及按需加载的 `references/`、`templates/`、`scripts/` 等资源组成。其中八项可由安装器链接到业务项目，两项 trace producer 与 Issue 处理适配层保持仓内运行。规范源不保存 `agents/openai.yaml` 或其他单一 Agent 平台元数据。
- Query 和 Lint 不修改知识正文或治理规则，只按调用方要求生成本地产物；Ingest 不自动 commit、push、合并或发布。
- CANN、DSL、API、算子、调试和优化事实进入 `knowledge/`，不埋在 Skill 指令中。
- 官方 reference 来源盘点与通用摄入路由属于 Ingest，仓内开发 trace 动态摄入属于 trace producer，源码级完整算子生产属于 VV/CV，Issue 材料整理属于 Lint，本仓 Issue 的分诊、知识取证与回复拟稿属于 `knowledge-issue-handler`。其他专用 producer 需要单独完成架构和发布评审。

## 安装模式

| 安装模式 | Skill | 场景 |
|---|---|---|
| `consumer` | `knowledge-query`、`ascendc-api-knowledge-query`、`runtime-api-knowledge-query` | 只读查阅和技术问答 |
| `devkit` | `query-ascendc-capi` | 独立查询950 C API，不准备知识卡来源和索引 |
| `contributor` | 七项知识建设 Skill（三项基础 + 两项 API 专用查询 + VV/CV） | 贡献知识、治理规则或 Skill；不包含仓内 trace producer |

`ops-knowledge-trace-ingest` 和 `knowledge-issue-handler` 不属于任何安装模式，只在知识仓 checkout 内使用；Issue 处理所需的 `gitcode-issue-handler` 与 `gitcode-toolkit` 由本仓 vendored 副本提供，无需另行安装。

统一入口 `install.sh` 在远程执行时自动克隆或仅快进更新托管知识仓，并在更新前确认当前分支与请求分支一致；从已有本地 checkout 执行时则直接复用，不自动切换或更新分支。显式离线安装可以跳过仓库更新和资源恢复，也不校验远端 origin。

安装器按仓内依赖清单补齐 Python 运行依赖；`consumer` / `contributor` 默认恢复登记的滚动文档归档和固定提交源码并准备卡片索引，`devkit` 跳过这些步骤。随后把平台中立的规范源链接到目标项目 `.agents/skills/`，在 Skill 目录之外创建客户端适配链接，写入项目级知识根配置，并维护 Agent 提示词入口。模式降级只移除安装器能够确认由自己创建的 Skill 链接，不覆盖用户路径。

规范源依赖同一 checkout 的 Contract 与相邻 Skill；完整安装通过符号链接保留这些依赖，单独复制 Skill 目录并设置知识根不构成受支持的安装方式。知识根配置只选择数据位置，不补齐脚本依赖，也不复制 `knowledge/` 正文。除通过所选 Python 的 `pip` 安装声明的运行依赖外，安装器不修改 shell 启动文件或其他用户全局配置。

项目提示词只维护领域任务的触发、入口路由和消费边界：用户已经提供唯一知识卡路径且问题只依赖该卡时可直接阅读全文；路径未知、需要多卡综合或出现新的证据缺口时进入 Query，Ascend C API 与 Runtime API 推荐则进入各自同装的专用查询 Skill。具体平台识别、补搜、阅读、来源核对及审计规则由对应 Skill 维护，不在安装器中复制第二套检索工作流。

知识正文、机器规则、Contract 和 Skill 规范源都以本仓 Git commit 标识。
