# 组件搜索接入（Component Search Integration）

组件维护者请直接查看 [MCP 服务端接入](#mcp-服务端接入)，按步骤注册工具并验证原文读取。下文以 DevKit 为例说明组件资源和检索流程。

`query-ascendc-capi` 是独立可安装的组件检索 Skill，当前只支持 Ascend 950（3510）的
C API。它使用官方归档中的 `asc-search`，不依赖 `knowledge-query`、知识卡或卡片索引。
A2/A3（2201）的 C API 继续走现有 `ascendc-api-knowledge-query` / `knowledge-query`；
本次不迁移卡片、不补写上游2201 OKF。具体操作接口由 [DevKit Skill](../.agents/skills/query/query-ascendc-capi/SKILL.md) 维护。

```text
项目按任务选择 Skill
  ├─ 950 C API → query-ascendc-capi → 官方 asc-search + 独立组件索引
  └─ A2/A3 C API、其他知识卡 → 专用 API Skill / knowledge-query → 现有卡片索引
```

图中的“项目按任务选择 Skill”指调用方 Agent 根据任务选择已安装入口；仓库没有新增路由脚本，
两种检索不自动互调。950 的知识卡仍保留，可用于明确要求的知识卡任务。

独立 Skill 按最终消费者选择输出：Agent 消费时直接交付机器 JSON；Human 消费时根据 JSON
选择、阅读和核验证据，再组织可读回答。人类通过 Agent 提问仍属于 Human；由人类启动但最终交给
自动流程消费的 JSON 任务可属于 Agent。判断依据是最终消费目标，两条分支共用资源与检索实现。

```text
确认最终消费者、目标平台与版本
  → 共用资源准备、校验、索引检索 → 真实 JSON
      ├─ Agent → 直接交付 JSON，由下游继续消费
      └─ Human → 选择并阅读全文、核验 → 可读回答与来源
```

## 分层与职责

| 层 | 职责 | 边界 |
|---|---|---|
| 组件机器 skill | 索引构建、上下文探测、检索和原生 JSON 契约 | 随官方归档提供，不随知识仓提交 |
| 独立 Skill 的 provisioner | 注册表加载、归档下载与 SHA-256 校验、白名单解压、缓存、索引准备、调用及结果校验 | 不复制组件检索语义，不自动执行知识卡 Query |
| 调用方 | 选择组件、整理查询条件、按最终消费者直接交付 JSON 或阅读证据后回答 | 外部结果不伪装为 Concept，不写入原卡片审计链 |

完整 checkout 提供规范源与注册表。`devkit` 模式只安装独立入口，不恢复知识卡来源或构建卡片索引；
组件归档延后到查询时准备。consumer/contributor 保持既有知识卡 Skill 集合。
组件入口和知识卡入口分别安装和调用，不要求同项目同时安装。
切换安装模式会清理安装器托管的未选 Skill 链接，使用方式见[安装与使用](installation_and_usage.md)。
独立复制 Skill 目录不属于支持的安装方式。

查询结果可在同次调用中保存并返回，所选证据可按需批量读取。批读只跟随调用方明确指定标题的一跳本地链接，检查快照身份与内容指纹，保留完整原文并去重；超预算时报错，不把截断内容当全文。它不增加搜索、排序或依赖判断。

## 组件注册表

[component_search.yaml](../governance/schemas/component_search.yaml) 统一登记组件及其资源配置，MCP 工具声明由组件项中的 `mcp.tool` 引用。
注册表加载阶段先校验结构；格式错误在下载前停止，错误包含组件名及字段位置。

- 可选 `supported_platforms` 是非空字符串列表；当前 DevKit 只登记 `950`。显式或项目缺省 A2/A3 在下载前拒绝，探测结果同样必须满足平台限制。
- `status: pending` 的组件不下载；只有 `active` 可准备。注册状态不等于资源已下载、覆盖已确认或索引已就绪。
- `archive` 定义官方归档目录和共享下载缓存。校验清单固定为 `checksums.txt`；
  `archive.checksums` 只能省略或采用该值，不支持全局 `archive.env`。
  可选 `archive.selection` 为 `direct`（默认）或 `newest_date`；后者从父目录选择日历有效且
  日期最新的直接子目录。当前 DevKit 使用此策略，raw 包与清单来自同一日期，不使用 `latest/`。
- `archive_prefix` 与 `extraction.paths` 决定白名单。paths 是 `{archive, kind}` 映射列表；
  `required_kinds` 指定必须获得的资源类型。
- `machine` 声明必须存在的文件及探测、建索引、搜索入口。当前 DevKit 必需文件还包括
  `scripts/ensure_index.py`、`config/product-map.yaml` 和 `config/tag-taxonomy.json`，以注册表完整集合为准。
- `cache_dir`、组件级 `cache_env` 和 `archive_env` 定义缓存位置及覆盖来源；写入仍限于知识根的 `artifacts/`。
- `index.build_command` 和 `search.command` 是带占位符的非空字符串列表；`search.schema` 指定返回协议。
  筛选维度由通用 CLI 定义，不支持 `search.filters` 配置。
  可选 `search.gap_command` 以相同占位符声明缺口登记查询；未声明时使用普通搜索模板。DevKit单独登记该模板，
  继续使用对应目标索引，不将逐文档版本过滤套在缺口记录上，不修改机器核心或索引。
- 可选的 `index.required_files` 是索引目录内安全相对 JSON 文件路径的列表；
  `index.validation_command` 是带占位符的非空字符串列表，声明组件索引验证入口。
  DevKit 要求 `index.json`、`build-meta.json`、`gaps.json`，验证入口使用归档内的
  `ensure_index.py`。这两个字段均计入已有索引缓存契约摘要，不增加 CLI 参数。
- `coverage.doc_count`、`coverage.pending_no_okf` 是非空字符串路径列表，默认还要求产品标记路径。
  只有 `require_products=false` 时可省略产品标记；不接受 pending/products 别名。
- 可选 `coverage.validation_command` 返回目标范围的非负整数 pending/product 计数。DevKit 复用同一归档的解析器，排除明确不支持950且非目标依赖的缺头页；目标、共享、未知缺头页仍阻断。只有目标产品的实际文档才构成产品覆盖。

## 准备与搜索

```text
显式请求
  → 读取并校验注册表、确认组件 active
  → 按注册策略选择日期最新的快照目录，或使用显式固定来源
  → 解析 checksums.txt 与唯一 tar.gz，下载并校验 SHA-256
  → 按组件白名单解压，验证机器入口和必需资源
  → 探测上下文，保留显式目标优先级
  → 构建或复用目标版本、架构的索引，校验实际文件、JSON、元数据、新鲜度与覆盖
  → prepare 返回 ready；search 调用机器入口并校验原生 JSON
```

缺少目标平台、版本或架构时保留上下文缺口，不以默认架构代替。缺少机器 skill、可用知识头或
必要产品标记时报告不支持；网络、校验、解压、构建或机器 JSON 错误报告失败。
未注册或 pending 组件不会触发下载。
日期选择失败、最新日期缺文件或摘要不一致时报告失败，不自动改用旧日期或 `latest/`。

首次构建、普通缓存复用和同会话 ready 复用采用相同的索引有效性要求。首次及变化后检查读取实际文件，
解析 JSON，并核对注册表 `index.meta` 声明的目标元数据（包括架构和来源）。DevKit 的验证入口复用
归档内 `ensure_index.gate_reasons`、`light_fresh` 与 `query.load`，核对 `surface`、`cann_version`、
`arch_label`、`source_commit`，避免把文件缺失、JSON 损坏或索引过期当作 ready。
已有索引无效时重建一次；新构建仍无效则清理失败索引、返回 error 且不记录 ready。
覆盖不足保持 unsupported，不因完整性校验改成 ready。
同会话热查询可通过绑定准备结果与文件变更状态的摘要复用已完成的外层验证；摘要缺失或变化即重新
执行完整检查，机器搜索仍执行自身的新鲜度检查。具体适用平台与变更检测边界见 Skill 参考。

本地默认搜索先运行同一准备流程，因此可能联网和写缓存。服务部署可提前准备并发布目标，
请求阶段仅校验、查询已发布索引，并可按原快照身份读取正文；组件还提供当前就绪目标发现。
只读服务不访问归档源、不探测服务器SDK或设备、不更新缓存或隐式修复；缺少有效目标时明确返回尚未就绪。
服务端复用注册的消费入口，具体接口见独立Skill参考。
成功时返回组件原生 JSON 或保留同一候选与排序的
简洁消费视图，包括合法的零命中；视图不新增候选、不替代原文或完整机器契约。
失败时返回结构化状态与错误分类，保留上下文或证据缺口；新入口不附加固定回退目标。
仅旧 CLI 兼容转发保留历史失败提示，不执行 Query；兼容路径和退出码见独立 Skill 参考。
组件结果不进入原 SQLite 索引，也不参与 Concept 的 receipt/state/outcome 链。

## 缓存与隔离

- 共享下载按 SHA-256 存入 `artifacts/component-search/downloads`，组件缓存保留硬链接副本。
  组件按白名单解压到各自快照；索引按组件、归档 SHA、CANN 版本、架构和检索面隔离。
- 快照完成标记、索引旁的 `.component-contract.json` 与会话键绑定缓存契约摘要。
  摘要包含目标平台限制、归档前缀、extraction、machine、index 与 coverage 规则，契约变化会使旧快照和索引失效；
  缺少摘要的旧缓存同样失效。
- 同一组件缓存的准备、刷新、搜索和证据读取共用跨进程锁，读取期间不允许替换或回收快照。
  POSIX 支持并行读，Windows 保守串行。新归档不立即删除旧快照；有效会话引用或近期使用的资源继续保留，
  无引用且超过保留期的快照及关联组件下载、索引才在后续准备时回收，具体期限见 Skill 参考。
- 稳定会话仅复用有效 ready，命中时核对快照、索引和文件变更状态，通过后无需联网；
  失败或损坏的会话重新准备。同一任务的追问继续传入用户确认的平台与版本，明确切换时才更新。
  平台与版本中仍依赖本机探测的维度在复用前分别确认，无法确认时不沿用旧目标；本机变化不覆盖显式目标。
  来源选择策略计入会话键；新会话或显式刷新重新选择日期，同会话有效缓存保持当前快照。
  会话元数据最多保留 7 天、128 个文件，在准备锁内回收。临时进程会话不持久化 ready，资源缓存仍可复用。
- 显式刷新重新准备；不会把组件资源放入共享 raw 来源根，不修改 tracked 文件、知识卡或 SDK。

## 安全与验证

归档 URL 只接受 http(s)，拒绝凭据、查询串和片段；校验清单限制大小且只接受单个 tar.gz。
解压拒绝绝对路径、路径穿越、符号链接与其他非常规成员，并限制解压体积；目录成员跳过。
机器 skill 仅调用注册表声明的入口（包括索引验证入口），其文档、include、示例不进入本仓提交。
索引校验保证本地内容完整及其与当前归档、目标条件相符，不证明上游真实性；下载摘要来自同目录的
`checksums.txt`，并非仓内固定的可信摘要。这些检查不提供归档代码的执行沙箱或环境隔离。

定向回归应覆盖注册表接受/拒绝案例、归档及解压边界、缓存复用和失效、上下文与覆盖不足、
机器 JSON 校验及多组件隔离；普通 Query 与安装器应保持原行为。测试实现与统一门禁由仓库维护。

## MCP 服务端接入

每个接入 MCP 的组件注册一个检索工具。所有组件共用 `read_component_document` 读取原文。Agent 根据 `tools/list` 中的工具描述和用户目标选择工具，MCP 不会把通用 `search` 请求自动转发给组件。

| 你的组件目前有什么 | 需要提交什么 |
|---|---|
| 已在注册表中启用，且已有符合下文契约的 Python 入口 | 在原组件下增加 `mcp`，新增一份工具声明 YAML |
| 已有检索能力，但入口或返回格式不兼容 | 在组件侧补齐入口和返回格式，再完成上述两份 YAML 配置 |
| 首次接入知识库 | 先按[组件注册表](#组件注册表)填写 `status`、`cache_dir`、`archive_prefix`、`extraction`、`machine`、`index`、`search`、`coverage`，提供组件 CLI，再添加 MCP 配置 |

以下用虚构组件 `example-component` 和工具 `query_example` 演示。生产参考为 [DevKit 注册项](../governance/schemas/component_search.yaml)和 [工具声明](../governance/schemas/component_mcp_tools/ascendc-devkit.yaml)。接入时无需在 MCP 公共代码中增加组件分支。

### 1. 确认组件入口

入口脚本随知识库部署，在准备资源前就要存在。MCP 用服务端 Python 调用该脚本，固定传入 `--knowledge-root` 和 `--component`。组件向标准输出写入一个 JSON 对象，诊断信息写到标准错误。成功时退出码为 0。失败时返回非零退出码和[结构化错误](../.agents/skills/query/query-ascendc-capi/references/cli.md#返回与失败)，不要把失败包装成零命中。

| 子命令 | 组件负责的工作 | MCP 使用的结果 |
|---|---|---|
| `prepare` | 按 `--platform`、`--cann-version`、可选的 `--arch` 和部署传入的 `--session-id` 下载、校验、构建或复用索引 | 成功返回 `status: ready`，随后由 `capabilities` 确认 |
| `capabilities` | 离线检查已发布的目标 | `status: active`、`available: true`，`ready_targets` 中每项包含字符串 `platform`、`cann_version`、`arch` |
| `search --no-prepare` | 按组件自己的参数筛选和排序，查询期间不下载、不建索引 | 返回命中列表。目标未就绪时返回 `not_ready` |
| `read --read-only --json` | 接收 `--source-commit`、`--platform`、`--cann-version`、`--arch`、`--paths` 及可选的 `--max-bytes`，按指定快照读取一篇公开文档 | 返回同一快照的完整正文和摘要，原快照不可用时返回 `not_ready` |

可参考 DevKit 的 [CLI 只读服务接口](../.agents/skills/query/query-ascendc-capi/references/cli.md#只读服务接口)。`capabilities` 可选返回 `readiness_errors` 和 `validated_guards`。托管服务只在当前进程保留校验记录。

### 2. 在注册表中声明路径

修改 [`governance/schemas/component_search.yaml`](../governance/schemas/component_search.yaml)。找到 `components.example-component`，将 `mcp` 写在与 `status` 同级的位置。以下仅展示相关字段，保留原有配置，不要重复创建 `components` 或覆盖其他组件。

```yaml
components:
  example-component:
    status: active
    # 此处省略该组件已有的资源、索引、检索和覆盖配置
    mcp:
      tool: component_mcp_tools/example-component.yaml
      entrypoint: .agents/skills/query/query-example/scripts/component_search.py
```

- `mcp.tool` 相对注册表所在目录 `governance/schemas/`，指向 `component_mcp_tools/` 下的 YAML 文件。
- `mcp.entrypoint` 相对知识库根目录，指向现有的 `.py` 文件。两条路径都不能使用绝对路径、`..` 或软链接。
- MCP 启动时按注册表加载 `active` 且同时声明这两个字段的组件。仅放入工具文件不会注册，`pending` 组件不会加载。配置变更后重启服务。
- 归档来源、解压规则和缓存位置留在组件注册表。缓存和下载目录应位于 `artifacts/` 下，与 `artifacts/mcp-cache/` 分开。

### 3. 声明工具名称和查询参数

新建 `governance/schemas/component_mcp_tools/example-component.yaml`。按仓库要求保留 YAML 许可头，正文示例如下。

```yaml
name: query_example
description: |-
  适用场景：查询 Example 组件在指定平台和 CANN 版本下的接口。
  检索策略：已知接口名时传 api，未知时传 keywords，例如 ["copy", "buffer"]。零命中时可减少关键词。
  结果处理：回答参数或约束前，将候选行的 document_id 传给 read_component_document 核验原文。
  使用限制：缺少平台或完整版本时先询问用户。跨组件问题使用 search。
inputSchema:
  type: object
  additionalProperties: false
  required: [platform, cann_version]
  properties:
    platform:
      type: string
      minLength: 1
      description: 用户确认的目标平台
    cann_version:
      type: string
      minLength: 1
      description: 完整 CANN 版本，保留预发布后缀
    api:
      type: string
      description: 已知的接口名
    keywords:
      type: array
      minItems: 1
      items:
        type: string
      description: 用于查找候选接口的关键词列表
```

- `name` 是客户端调用的工具名，使用 1 至 64 个英文字母、数字、下划线或连字符。不得与其他组件或 `discover`、`search`、`read_card`、`read_component_document` 重名。
- `description` 写清覆盖范围、查询方法、原文核验和使用限制。明确区分相近组件，让 Agent 能根据用户问题选工具。
- `inputSchema` 是带 `properties` 的 JSON Schema 对象。按组件实际能力定义必填项、类型、枚举和描述。示例中的 `api` 和 `keywords` 可替换为本组件的参数。MCP 拒绝未声明的参数，不会自动填入 Schema 的 `default`。
- 参数名使用字母或下划线开头，后续可含数字。不要开放 `component`、`knowledge_root`、`archive_url`、`no_prepare`、`output` 等[服务端保留参数](../mcp-server/component_tools.py)。

| 客户端传入的值 | 组件 CLI 收到的参数 |
|---|---|
| `"cann_version": "9.2.0"` | `--cann-version=9.2.0`，字段名下划线转为连字符 |
| `"keywords": ["copy", "buffer"]` | `--keywords copy buffer`，数组展开为多个值 |
| 布尔参数为 `true` | 仅传对应开关，如 `--reverse` |
| 布尔参数为 `false`、允许的空值 `null` 或未提供 | 省略该参数，由组件 CLI 处理缺省行为 |

### 4. 返回检索结果和原文

- **检索成功**时返回非空 `schema` 和对象数组 `results`。零命中返回空数组。若提供 `count`，它必须是等于数组长度的非负整数。格式错误或目标与请求冲突时，MCP 返回 `protocol`。若声明的架构只有一个可选值，调用方省略架构时也会核对该值。
- **支持读取原文**时，检索响应顶层提供 `source_commit`（`artifact:<归档 SHA-256>`）、`platform`、`arch`、`cann_version`，每条可读命中提供公开文档的相对 `path`。组件先核对归档身份，冲突时报告 `protocol`。MCP 移除上游的 `document_id`，为符合条件的命中签发新标识。缺少身份或路径的候选、带 `gap_id` 的缺口记录只作为线索。
- **读取原文**时，客户端只需把命中的 `document_id` 原样传给共享工具。组件返回与绑定一致的身份，`files` 只含一个文件，其 `path` 与请求一致、`complete` 为 `true`、`sha256` 等于 `text` 的 UTF-8 字节摘要。遵守 `max_bytes` 预算，MCP 允许的上限为 1 MiB。不要返回截断正文或改读其他快照。

### 5. 验收注册和调用

在仓库根目录、已安装 MCP 依赖的环境中，替换下方的组件 ID 和工具名进行离线检查。该命令复用仓库现有的注册表校验器，检查整张表和 MCP 工具绑定，不下载归档。若要先验证仓内示例，请将 `example-component query_example` 换成 `ascendc-devkit query_ascendc_capi`。

```bash
mcp-server/.venv/bin/python -B - example-component query_example <<'PY'
import sys
from pathlib import Path

sys.path[:0] = ["mcp-server", ".agents/skills/query/query-ascendc-capi/scripts"]
from component_search import load_registry
from component_tools import load_tools

root = Path.cwd()
component, name = sys.argv[1:]
load_registry(root)
tool = load_tools(root).get(name)
if tool is None or tool.component != component:
    raise SystemExit(f"未加载 {component} 的 {name}，请核对注册表、文件路径和工具名")
print(tool.component, tool.name, tool.entrypoint)
PY
```

按 [MCP 部署说明](../mcp-server/README.md#组件检索可选)开启 `CANNBOT_MCP_COMPONENT_SEARCH=on` 并重启。托管部署需要自动准备时，在 `CANNBOT_MCP_COMPONENT_TARGETS` 中使用组件 ID（示例为 `example-component`）和目标平台、完整版本，可选架构。显式只读部署需提前准备资源。

| 验收动作 | 预期结果 |
|---|---|
| 在已连接的 MCP 客户端调用 `tools/list` | 出现 `query_example`，描述和参数与 YAML 一致。所有组件共用一个 `read_component_document` |
| 查看托管启动日志中的 `[component-deploy]` | 目标出现在 `ready targets`。工具已注册或 `/ready` 成功都不能单独证明组件目标已就绪 |
| 对已准备的目标调用检索工具，再用结果中的 `document_id` 调用原文工具 | 命中和排序与相同条件下的组件 CLI 一致，正文与对应快照一致 |
| 删除示例的 `cann_version` 或增加未声明字段 | 返回 `invalid_request`，不执行组件检索 |
| 查询受支持但尚未准备的目标 | 返回 `not_ready`，请求期间不下载或建索引 |
| 再调用已有组件检索工具和知识卡 `search` | 原工具仍可用，参数互不影响 |

以下两段是 `tools/call` 的 `params` 示例。替换为组件支持的目标和已知命中，再把第二段中的占位值替换为首次调用返回的真实标识。

```json
{"name":"query_example","arguments":{"platform":"950","cann_version":"9.2.0","api":"example_copy"}}
```

```json
{"name":"read_component_document","arguments":{"document_id":"<命中行的 document_id>"}}
```

若工具缺失，先确认开关、组件状态和两个路径，再查看启动日志中的跳过原因。单个工具声明错误会跳过该组件，注册表 YAML 语法错误或共享归档配置错误可能影响多个组件。排查方式见 [MCP 故障排查](../mcp-server/TROUBLESHOOTING.md)。
