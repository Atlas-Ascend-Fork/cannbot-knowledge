---
name: asc-harness-query-find-wikis
description: 检索 Ascend C 官方认证精品知识卡与算子族统一专题（Tiling + 优化、精度模式、运行期故障、SIMT 机制），并在本地精品缓存未命中时引导调用 cannbot-knowledge 远程 MCP 兜底。
---

# Ascend C 垂域精品知识与专题检索

本 Skill 与精品知识真源（`wiki_bundle/cards/`）、算子族专题声明（`wiki_bundle/topics/families.json`）及检索引擎同目录维护于 `cannbot-knowledge/knowledge/ops/ascendc/wiki_bundle/`。派生索引 `catalog.json` 与 `topics.json` 按内容指纹构建于本机缓存目录（`$ASC_HARNESS_CACHE_DIR/wikis/`），不静态拷贝进 `asc-devkit` 或 `asc-harness`。

## 查询步骤

直接从工作区根目录调用（无需 `cd` 进入 Skill 目录；在包目录内则可用 `scripts/wiki_query.py`）：

1. **查看概览或算子族/诊断专题**：
   - `python3 .agents/skills/asc-harness-query-find-wikis/scripts/wiki_query.py discover --format json`
   - `python3 .agents/skills/asc-harness-query-find-wikis/scripts/wiki_query.py topics [--family <reduce|matmul|flash_attention|broadcast|conv|conversion|elementwise|gather|mc2|regbase|scan|scatter|simt|sort|common|diagnosis>]`（一次性获取同一算子族的原子卡片与 `topics/{optimization,tiling,diagnosis}/` 深度分册，直接读取返回的 `source_path`）
2. **检索精品卡片与深度分册**（所有子命令默认受 `--max-chars 8000` 预算保护，`0` 表示不限；需要更紧凑输出时加 `--summary`）：
   - 语义/关键词检索（同步返回命中卡片 `results` 与匹配专题分册 `matched_handbooks`）：`python3 .agents/skills/asc-harness-query-find-wikis/scripts/wiki_query.py search "<关键词或卡片slug>" --platform <950|a2|a3> [--category <分类>] [--exec-model <simd|simt|regbase|cube>] [--tag <标签>] [--limit <N>] [--summary]`
   - 精确错误码/符号检索：`python3 .agents/skills/asc-harness-query-find-wikis/scripts/wiki_query.py search "507035" --match literal`
   - 按卡片 ID/slug/标题直取：`python3 .agents/skills/asc-harness-query-find-wikis/scripts/wiki_query.py get <card_id_or_slug>`（等价别名：`lookup <card_id_or_slug>`）
   - 按分类浏览：`python3 .agents/skills/asc-harness-query-find-wikis/scripts/wiki_query.py list --category <design|debugging|precision|optimization|implementation> [--exec-model <simd|simt|regbase|cube>] [--limit <N>] [--summary]`
   - 可选叠加用户级个人卡片目录：`--user-wikis-dir <PATH>`（或环境变量 `ASC_HARNESS_USER_WIKI`，冲突时以随包卡为准）
3. **精读原文核验**：命中候选后，按返回的 `source_path`（直接指向 `wiki_bundle/cards/` 真源）通读卡片全文，核对 `适用条件` 与 `验证与边界` 后再采纳。
4. **远程 MCP 兜底**：若本地精品缓存未命中或需查阅长尾/全量 CANN 资料，明确记录“本地精品未命中”，并改用 `cannbot-knowledge` 远程 MCP 的 `search` + `read_card` 工具检索全量知识库。

## 交接契约

- 输入字段 检索词或算子族（查询关键词或错误码或算子族名）、目标平台（架构或芯片族）、过滤条件（分类或执行模型或标签）
- 输出字段 命中卡片（卡片 ID 与评分及标题）、全文路径（真源卡片路径）、算子族专题（关联 Tiling 与优化条目）、兜底提示（未命中时的 MCP 路由指引）
- 公共契约来源 cannbot-knowledge `wiki_bundle` 精品卡与本地派生检索缓存
- 契约版本 随来源（bundle.json 声明的 wikis.v1 与缓存指纹）

## 独立验收

- 输入 查询关键词或算子族、目标平台及可读的本地 wikis 缓存（或可写缓存目录）。
- 交付 返回按评分排序的候选摘要与可打开阅读的卡片路径；未命中时返回空列表并给出 MCP 兜底指引。
- 缺项 仅在只读沙盒缺失预建缓存时返回构建修复命令；不得伪造未命中卡片的结论。
- 边界 本 Skill 只读查询，不修改知识源卡，不向 Git 仓写入缓存文件。
