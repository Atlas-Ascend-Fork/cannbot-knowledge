# Ascend C 垂域精品知识包（`wiki_bundle`）

本目录是 Ascend C 官方认证精品知识卡的完整自包含 Bundle，与跨组件公共的 [`hardware_bundle/`](../../../common/hardware_bundle/README.md) 保持完全对称结构：数据真源、校验/索引/查询引擎、单测与原子 Query Skill 同目录维护，确保数据与索引强一致且零派生索引提交。

## 目录结构

| 路径 | 职责 |
| --- | --- |
| [bundle.json](bundle.json) | Bundle 元信息与能力契约声明（`wikis.v1`、`build_cache`、远程 MCP 兜底、Skill 绑定） |
| [../../../common/skill-spec.json](../../../common/skill-spec.json) | 公共共享 Skill 准入规范（与 `knowledge/common/hardware_bundle/` 共用单一文件，并与 `asc-devkit/.asc_harness/contracts/skill-spec.json` 保持 SHA-256 一致） |
| [check_bundle.py](check_bundle.py) | 独立准入与完整性门禁（卡片校验 + Skill 规范 + 零派生产物 + 临时缓存只读冒烟） |
| [wiki.json](wiki.json) | 受控分类、平台别名、标签词表与正文质量门槛 |
| `cards/` | 官方认证精品知识卡真源（315 张原生卡，`<category>/<subcategory>/<slug>.md`，经 `scripts/validate.py` 与 N1–N7 全检） |
| [topics/families.json](topics/families.json) | 16 个算子族与诊断统一专题路由清单，聚合原子卡片与 `topics/{optimization,tiling,diagnosis}/` 深度分册 |
| [build_wiki_index.py](build_wiki_index.py) | 按内容指纹构建本地缓存 `catalog.json`、`index.md`、`topics/topics.json`（只写 `$ASC_HARNESS_CACHE_DIR/wikis/`） |
| [wiki_query.py](wiki_query.py) | 只读检索引擎（`discover` / `list` / `search` / `topics`，未命中时输出 MCP 兜底指引） |
| [skills/asc-harness-query-find-wikis/SKILL.md](skills/asc-harness-query-find-wikis/SKILL.md) | 原子 Query Skill 入口（供 `asc-devkit` / `asc-harness` 直接挂载） |
| [tests/test_wiki_bundle.py](tests/test_wiki_bundle.py) | 回归测试套件（含 N1–N7 文件名准入负向用例） |

## 知识卡片路径与文件名准入规范（N1–N7）

所有规则声明在 [wiki.json](wiki.json) 的 `card_naming` 节，由 `scripts/validate.py` 与 `check_bundle.py` 自动强门禁校验：

| 规则 | 强制约束 | 示例 |
| --- | --- | --- |
| **N1 两级目录** | 正式随包卡必须位于 `<category>/<subcategory>/<stem>.md`（已注册分类与子分类） | `debugging/runtime-faults/...` |
| **N2 词干语法** | 小写 ASCII kebab-case，**必须以小写字母开头**，**2–5 个词段**、**8–44 字符**（`^[a-z][a-z0-9]*(?:-[a-z0-9]+){1,4}$`） | `ftz-subnormal-mismatch.md` |
| **N3 禁虚词泛词** | 禁用句子连词/介词/冠词（`and`/`or`/`of`/`for`/`with`/`to` 等）及空泛词（`card`/`guide`/`strategy`/`pitfall`/`issue`/`summary` 等） | 禁 `...-and-...-strategy.md` |
| **N4 禁重复分类词** | 禁止在文件名中重复自身所属 `category` 或特定 `subcategory` 词干（如 `optimization/` 下禁写 `optimization`，`precision/` 下禁写 `precision`） | 禁 `precision-...` 放于 `precision/` |
| **N5 禁平台别名** | 全域禁止架构/芯片别名（`arch35`/`3510`/`2201`/`a5`/`dav`/`910b` 等）；非 `migration/` 分类也禁止写规范平台码，统一登记在 Frontmatter `platforms:` | 禁 `...-arch35-...` |
| **N6 受控语义前缀** | • 含结构化 `error/<CODE>` 标签的排查卡须以 `err-<code_lower>-` 开头（反向须有对应 `error/*` 标签）<br>• 注册于 `topics/families.json` 的算子族卡须以 `op-<family>-` 开头（反向须已注册）<br>• `migration/` 平台差异卡支持 `plat-<platform>-` / `diff-<from>-<to>-`（仅规范平台码） | `err-507035-recurrent-pointer.md`<br>`op-reduce-colsplit-routing.md`<br>`op-reduce-state-residency.md` |
| **N7 全局唯一** | 跨全部目录 `stem` 大小写不敏感全局唯一，且单文件名内禁止重复词段 | 跨子目录不得重名 |

## 常用命令

```bash
# 1. 预建或刷新本地 wikis 派生缓存（不修改任何 Git 仓文件）
python3 knowledge/ops/ascendc/wiki_bundle/build_wiki_index.py

# 2. 只读查询（缓存缺失且目录可写时自动按需构建）
python3 knowledge/ops/ascendc/wiki_bundle/wiki_query.py discover --format json
python3 knowledge/ops/ascendc/wiki_bundle/wiki_query.py search "subnormal exp 刷零" --platform 950
python3 knowledge/ops/ascendc/wiki_bundle/wiki_query.py search "507035" --match literal
python3 knowledge/ops/ascendc/wiki_bundle/wiki_query.py topics --family reduce

# 3. 运行卡片校验、准入门禁与单测
python3 knowledge/ops/ascendc/wiki_bundle/scripts/validate.py --root knowledge/ops/ascendc/wiki_bundle/cards --source shipped --skip-index
python3 knowledge/ops/ascendc/wiki_bundle/check_bundle.py --json
python3 -m unittest discover -s knowledge/ops/ascendc/wiki_bundle/tests
```
