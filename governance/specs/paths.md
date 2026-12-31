# 知识路径

路径表达知识属于哪个领域、适用于哪种技术或作用域，以及采用哪种路径 Profile。它同时生成 OKF Concept ID；domain、technology/scope 和 Concept ID 不在 Frontmatter 重复保存。

## 基本形态

知识卡只采用两种路径：

```text
knowledge/<domain>/<technology-or-scope>/<profile>/[<section>/...]<slug>.md
knowledge/<domain>/<direct-profile>/[<section>/...]<slug>.md
```

第一种经过 technology 或 scope 路由；第二种只用于 Registry 明确允许由领域直接承载的 Profile。算子知识必须声明 DSL 或使用 `shared`，不能省略这一层。

- Concept ID 是路径相对 `knowledge/` 去掉 `.md` 后的值，例如 `ops/ascendc/apis/datacopypad_gm_to_ub`。
- Concept ID 不带开头 `/`、`knowledge/` 前缀或 `.md` 后缀。移动卡片会改变 ID，必须同步正文链接和 `replaced_by`。
- 文件名使用小写 `snake_case`；集合型目录使用复数。已注册技术 ID、scope 和行业缩写保持注册形式。
- 路径变化由 Git 历史审计，不另设旧路径映射。

## Domain 与 route

route 是 technology 或 scope 的统称。当前允许的组合如下：

| Domain | Technology/scope route | Direct profile |
|---|---|---|
| `common` | `platforms`, `toolchains`, `observability` | `glossaries` |
| `contrib` | `ascendc` | 无 |
| `tools` | 无 | `concepts` |
| `ops` | `ascendc`, `cannbotdsl`, `catlass`, `catlass-dsl`, `triton`, `tilelang`, `pypto`, `shared` | 无 |
| `graph` | `torch_compile`, `ge`, `shared` | 无 |
| `model` | `inference`, `training`, `spatial`, `embodied`, `fault-diagnosis` | 无 |
| `runtime` | 无 | `concepts`, `apis`, `runbooks` |
| `communication` | `hccl`, `hcomm` | 无 |

route 后必须出现路径 Profile，例如 `knowledge/common/platforms/concepts/`。`interoperability` 只能放在同一 domain 的 `shared/` 下。

CANNBot-DSL 的规范技术 ID 为 `cannbotdsl`，例如
`knowledge/ops/cannbotdsl/runbooks/performance/register_reuse.md`。
工作流后端标识 `cannbot_dsl` 不作为知识路径或 Query technology 的别名。

Registry 允许某种组合，只表示工具能够识别它，不表示仓库已有相应知识。注册的 domain 默认必须有根目录和索引；设置 `precreate_routes: true` 的 `ops` 和 `model` 还预建各自注册 route。

当新 domain 需要先注册、首批知识再另行合入时，可用 `defer_materialization: true` 暂缓创建域根。此时域根可以缺席；一旦创建，必须有真实知识、完整的各级索引，以及 Bundle 根索引中的入口。交付首批知识时移除该标记并更新结构回归，使域根此后始终必需。

除 `ops` 和 `model` 外的其余域不预建没有真实知识的下一层路径，由领域维护者随首张卡物化。所有 index-only 入口都不计入 Query 覆盖，route 下的具体 Profile 也不全量预建。

当前路径 Profile 是全局集合：经过 route 的路径默认可以选择任一已注册 Profile，但内容必须符合该 Profile 的职责。机器规则另行限制 `interoperability` 只能位于 `shared`，并限制 Operator 与 Runbook 的附加层级。若以后需要禁止某个 domain-route 与 Profile 的组合，应在 Registry、Contract 和接受/拒绝测试中明确增加规则，不能只写在文档里。

## 路径 Profile

| Profile | 保存内容 | 不保存 |
|---|---|---|
| `concepts/` | 稳定概念、职责边界、执行模型、编程模型 | 单个 API 参数表、故障处置步骤 |
| `apis/` | 接口签名、语义、约束和适用范围 | 完整算子实现 |
| `examples/` | 能说明输入、输出和验证方式的最小样例 | 缺少上下文的代码片段 |
| `guides/` | 围绕一个开发任务组织的原理、步骤、约束和验证入口 | 单个 API 参数表或按症状处置的 Runbook |
| `debugging/` | 按问题域组织的调试总纲：分诊流程、判定纪律与诊断方法 | 单个 API 参数表或未形成操作闭环的背景说明 |
| `operators/` | 完整算子的语义、设计、Tiling、Kernel 和工程职责 | 跨算子的通用原理 |
| `optimizations/` | 可复用的优化方法、触发条件、收益来源和失效边界 | 未归因的单次性能数据 |
| `rulebooks/` | 错误码字典、日志格式等结构化规则与判读约束 | 按症状处置的 Runbook 步骤 |
| `runbooks/` | 按症状或任务组织的诊断、验证和处置步骤 | 只有背景概念、没有操作闭环的说明 |
| `interoperability/` | 两种技术间可复用和必须重推导的映射 | 单一技术的实现细节 |
| `glossaries/` | 术语、稳定定义和检索别名 | 教程、API 手册或经验步骤 |

路径 Profile 和 OKF `type` 是两个层次：前者组织仓库并选择字段组合，后者保存在 Frontmatter 供 OKF consumer 使用。两者的唯一映射见 [Frontmatter](frontmatter.md)。

不单设 `patterns/`：原理进入 `concepts/`，完整算子进入 `operators/`，性能方法进入 `optimizations/`，处置步骤进入 `runbooks/`。版本差异由适用范围和生命周期表达，不建立 `migrations/` Profile。

`debugging/` 不重复 `guides/` 的职责：Guide 围绕“怎么做开发任务”组织步骤与原理，debugging 围绕“出了什么问题、按什么证据分诊”组织问题域总纲（分诊流程、判定纪律、首错固定等），两者都以 Runbook 承载单点症状的处置闭环、互链不复制。选择独立 Profile 而非 `guides/debugging/` 主题 section 的原因：调试总纲与存量 guides（官方参考集镜像，数百张）在检索意图、`--type` 过滤和索引浏览上都是不同入口；独立 Profile 让 Query 的 Profile 过滤可直达调试域，也避免官方 guides 镜像树与调试知识在导航上混层。注册后 `guides/debugging/` 因路径出现两个 Profile 分段被 Contract 拒绝，本仓当前无该路径存量卡，无迁移成本；Query 的 `--type guides` 不再覆盖（也不曾覆盖按症状分流意图的查询）调试总纲，不带 Profile 过滤的普通检索行为不变。

模型推理允许同一主题有多个知识视图，但同一条可复用规则只维护一份规范正文：Concept 负责定义与机制，Optimization 负责触发条件与决策，Guide 串联完整任务。Case 补充特定条件下的改动与证据，不能重新维护通用规则；反模式形成完整诊断、修复和验证闭环时由 Runbook 承载。新增和实质更新前先按 Query/Ingest 工作流查重，旧卡的归并与路径迁移先形成逐卡清单再处理。Prefill/Decode 等场景用 Scope 表达，不据此增加一套阶段目录。

`model/inference` 的 Guide 按任务组织为 `bringup`、`deployment`、`integration`、`models`、`optimization`；Optimization 按职责组织为 `rules`、`cases`、`anti_patterns`、`benchmark_observations`，这些仍共享原有 Profile。因此结构化规则 Profile 定名为 `rulebooks/` 而非 `rules/`：若两者同名，`optimizations/rules/` 等存量主题层路径会被判为双 Profile 组合并被 Contract 拒绝。Registry 的 `paths.forbidden_sections` 声明哪些 domain/route/Profile 已停用某个 section；Contract 对卡片和索引采用同一规则。目前模型推理的 Guide 与 Optimization 均不再接受 `experience` 层，其他领域不继承这一限制。

## Profile 附加层级

`concepts`、`apis`、`examples`、`guides`、`debugging` 和 `optimizations` 可以按真实主题增加任意深度的小写 `snake_case` section，用来保持大型官方参考集可浏览。section 只是导航，不是新的 domain、route 或 Profile，也不进入 Frontmatter；每一级都必须有完整的 `index.md`。禁止使用来源批次、日期或发布版本作为 section。

Operator 和 Runbook 的附加层级仍是受控值：

```text
knowledge/ops/<technology>/operators/<call-mode>/<family>/<category>/<operator>.md
knowledge/<domain>/<technology-or-scope>/runbooks/<area>/<runbook>.md
knowledge/runtime/runbooks/<area>/<runbook>.md
```

- Operator `call-mode`：`aclnn` 保存公开 ACLNN/API 到 Host、Tiling、Kernel 的完整链路；`direct` 保存独立 Direct Invoke 路线。
- Operator `family`：`cv`、`math`、`nn`、`transformer`，对应四个 CANN 官方算子仓。
- Operator `category`：按官方算子仓一级源码目录登记，且由 family 约束：

  | family | category |
  |---|---|
  | `cv` | `image`, `objdetect` |
  | `math` | `conversion`, `math`, `random` |
  | `nn` | `activation`, `conv`, `foreach`, `index`, `loss`, `matmul`, `norm`, `optim`, `pooling`, `quant`, `rnn`, `vfusion` |
  | `transformer` | `attention`, `ffn`, `gmm`, `mc2`, `mhc`, `moe`, `posembedding` |
- Runbook `area`：`compilation`、`runtime`、`precision`、`performance`、`validations`。

这些值来自 `registries.yaml` 的 `paths` 分区，不使用未注册的近义目录。

## Index 导航

- `index.md` 只存在于 `knowledge/`，不作为 Concept 参与检索。
- 只有 Bundle 根 `knowledge/index.md` 带 `okf_version: "0.2"` Frontmatter；其他索引不得带 Frontmatter。
- 每个目录都必须有索引，并完整、无重复地列出本层直接子目录和知识卡。
- 每个目录列表条目包含简短摘要，只导航直接子项。独立、无缩进的说明段落可用普通 Markdown 链接引用 Bundle 内其他已有知识卡或索引，用于主题迁移后的规范入口；说明段落前须空行，不替代直接子项列表，也不得导航 Bundle 外的本地源码。知识卡中 Registry 登记的固定提交源码文件链接是来源导航例外，不建立源码 index 或 Concept。
- 普通知识目录的同步保留人工摘要；标题或 description 变更后需核对对应条目。导航覆盖检查不判断摘要是否仍准确表达卡片，不能把无缺项视为摘要已更新。
- Domain 根和 `ops`/`model` 的预建 route 允许只有说明文字的 index；其他目录必须包含合法直接卡或带合法 index 的直接子目录，普通占位文件不算知识内容。
- Index-only 入口只保证结构可浏览，不表示存在 Concept、来源覆盖或摄入 watermark。

## 自包含垂域 Bundle 豁免

仓库中已登记的两个自包含垂域 Bundle 目录受独立门禁治理，不纳入通用 OKF 卡片与 `index.md` 导航树：

- `knowledge/common/hardware_bundle/`：跨组件共享的昇腾 NPU 硬件事实与核内指令吞吐统一库（47 张规范化窄表、24 个只读视图、SQLite 构建/查询引擎与原子 Query Skill），准入门禁为 `knowledge/common/hardware_bundle/check_bundle.py`；
- `knowledge/ops/ascendc/wiki_bundle/`：Ascend C 官方认证精品知识卡、算子族专题、本地缓存检索引擎与原子 Query Skill，准入门禁为 `knowledge/ops/ascendc/wiki_bundle/check_bundle.py`。

两个 Bundle 共用同一份声明式 Skill 准入规范 `knowledge/common/skill-spec.json`。唯一豁免真源为 `governance/contracts/bundle_paths.py` 的 `BUNDLE_RELATIVE_ROOTS` 与根绑定判定函数 `is_bundle_path(path, root)`；完整 Contract 从该轻量模块重导出，ContentCheck 选页阶段可直接复用而不依赖 YAML。仓库内全部消费者均通过 `is_bundle_path()` 保持豁免一致：

- `governance/contracts/checks/navigation.py`、`governance/contracts/indexes.py`：导航检查与 `index.md` 同步跳过已登记 Bundle；
- `knowledge-lint` 校验器与内容选页检查：OKF Frontmatter 全量/单卡校验及变更页内容选页跳过已登记 Bundle；
- `knowledge-ingest` 与 CI `GraphCheck` 构图：跳过已登记 Bundle；
- `knowledge-query` 检索建库（同时服务于 `mcp-server/` 检索引擎）：全量检索建库跳过已登记 Bundle，杜绝非 OKF 文档漏入全量检索索引；
- `check.sh` 与 `evals/test_documentation.py`：在 Bundle 落盘后执行各自的 `check_bundle.py` 与单测，并持续执行跨消费者豁免负向回归测试。

任何未登记在 `BUNDLE_RELATIVE_ROOTS` 中的路径（例如放置在其他域下的同名目录）均**不享受豁免**。

## 示例

合法路径：

```text
knowledge/common/platforms/concepts/ai_core_execution_architecture.md
knowledge/ops/ascendc/operators/aclnn/nn/activation/gelu.md
knowledge/ops/ascendc/apis/basic_api/data_copy/datacopy.md
knowledge/ops/ascendc/guides/programming_guide/kernel_call.md
knowledge/ops/triton/runbooks/compilation/missing_symbol.md
knowledge/model/fault-diagnosis/rulebooks/log.md
knowledge/model/fault-diagnosis/runbooks/runtime/oom.md
knowledge/ops/shared/interoperability/triton_to_ascendc_tiling.md
knowledge/runtime/runbooks/runtime/device_reset.md
knowledge/tools/concepts/npu_check_usage.md
knowledge/ops/ascendc/debugging/aicore/ez9999_routing.md
```

非法路径：

```text
knowledge/ops/apis/data_copy.md                     # 缺少 technology/scope
knowledge/common/platforms/chip.md                  # 缺少路径 Profile
knowledge/ops/ascendc/patterns/double_buffer.md     # 未注册 Profile
knowledge/tools/npu_check_usage.md                 # tools 域只允许 concepts 直辖
knowledge/ops/ascendc/runbooks/timeout.md           # 缺少 area
knowledge/model/fault-diagnosis/runbooks/oom.md     # 缺少 area
knowledge/ops/ascendc/glossaries/source/api.md       # Glossary 不允许附加 section
knowledge/graph/ascendc/concepts/kernel.md           # route 不属于 graph
knowledge/ops/ascendc/guides/debugging/aicore/x.md  # 路径出现两个 Profile 分段
```
