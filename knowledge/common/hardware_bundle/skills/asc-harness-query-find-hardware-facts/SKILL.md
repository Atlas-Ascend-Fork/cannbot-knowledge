---
name: asc-harness-query-find-hardware-facts
description: 查询昇腾 NPU 硬件事实与核内指令吞吐（分档、核数、容量、对齐、通路、约束、dtype、每周期吞吐）。
---

# 昇腾 NPU 硬件事实查询

只读 SQLite（47 表 + 24 视图，缓存 `$ASC_HARNESS_CACHE_DIR/hardware/hardware-<指纹>.sqlite3`），不凭记忆报数字；已有硬件简报直接复用。

`python3 .agents/skills/asc-harness-query-find-hardware-facts/scripts/hardware_query.py <cmd>`

- 命令：`discover`、`identity`、`binning`、`specs --arch|--product|--sku|--component`、`compare`、`constraints --arch|--category`、`paths`、`queue`、`features`、`changes`、`conflicts`、`evidence`、`search`、`dictionary`、`sql`
- 吞吐/预算：`dtype [--unit|--role|--data-type]`；`throughput [--exec-model|--api-layer|--op a,b|--dtype fp32|--value-kind]`；默认 `--max-chars 9600`、`--compact`（全量 `--full`/`--max-chars 0`）；JSON 行在 `data.tables[0].rows`，吞吐视图 `v_instruction_throughput`。
- 参考：[快速上手](references/quickstart.md) · [速查](references/command-cookbook.md) · [数据库](references/database-reference.md) · [概览](references/model-overview.md)
- 约束：附 `conditions`/`evidence`（`unverified` 不作结论），区分未记载与 `removed`/`unsupported`；留 `display`/`evidence KEY`；分档区分 950PR/950DT 与 A3 `per_die`；3510 VF 栈/`uint16_t` 见 `constraints --arch 3510`。

## 交接契约

- 输入字段 平台（架构或型号）、查询主题（规格或约束或吞吐）
- 输出字段 硬件事实（数值单位口径）、适用范围（架构型号）、出处（采信与来源）
- 公共契约来源 cannbot-knowledge `hardware_bundle`
- 契约版本 随来源（bundle.json 的 facts.v1 与指纹）

## 独立验收

- 输入 目标平台、查询条件与可读本地缓存。
- 交付 匹配数值、口径与出处。
- 缺项 未命中时报告缺项并用 `cannbot-knowledge` MCP 补查。
- 边界 只读查询，不改 CSV 或推测参数。
