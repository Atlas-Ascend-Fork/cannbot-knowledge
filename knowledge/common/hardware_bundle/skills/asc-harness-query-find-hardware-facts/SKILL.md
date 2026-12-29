---
name: asc-harness-query-find-hardware-facts
description: 查询昇腾 NPU 硬件事实与核内指令吞吐（分档、核数、容量、对齐、通路、约束、dtype、每周期吞吐）。
---

# 昇腾 NPU 硬件事实查询

只读本地 SQLite（47 表 + 24 视图，缓存 `$ASC_HARNESS_CACHE_DIR/hardware/hardware-<指纹>.sqlite3`），不凭记忆报数字；已有主控交接硬件简报时直接复用，仅查未覆盖细项。

`python3 .agents/skills/asc-harness-query-find-hardware-facts/scripts/hardware_query.py <cmd>`

- 子命令：`discover`、`identity`、`binning`、`specs --arch|--product|--sku|--component`、`compare`、`constraints --arch|--category`、`paths`、`queue`、`features`、`changes`、`conflicts`、`evidence`、`search`、`dictionary`、`sql`
- 筛选：`dtype [--unit|--role|--data-type]`；`throughput [--exec-model|--api-layer|--op|--dtype|--value-kind]`（仅核内每周期吞吐，不含片外带宽）
- 参考：[快速上手](references/quickstart.md) · [命令速查](references/command-cookbook.md) · [数据库结构](references/database-reference.md) · [模型概览](references/model-overview.md)
- 硬约束：附 `conditions`、`evidence`（`verified`/`partial`，`unverified` 不作结论），区分未记载与 `removed`/`unsupported`；保留原文 `display` 与 `evidence KEY`；整芯按分档区分型号与口径（950PR/950DT、A3 `per_die`）；3510 VF 栈/`uint16_t` 归纳变量/地址空间约束见 `constraints --arch 3510`。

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
