---
name: asc-harness-query-find-hardware-facts
description: 查询昇腾 NPU 各架构的硬件事实与核内指令吞吐/发射参数并给出出处：芯片规格分档与核数/内存/存储容量/对齐/端口、数据通路、指令队列、数据类型与矩阵乘并行度、硬件约束、架构迁移变更及核内指令每周期吞吐。规划 Buffer/Tiling、性能建模或核对硬件边界时使用。
---

# 昇腾 NPU 硬件事实与核内指令吞吐查询

本 Skill 与硬件事实真源（47 张规范化窄表 + 24 个只读视图，已将核内指令吞吐与端口参数统一入库）同目录维护于 `cannbot-knowledge/knowledge/common/hardware_bundle/`，通过单一只读脚本查询本地 SQLite 缓存，不凭记忆报数字。

## 统一只读查询入口

直接从工作区根目录调用（无需 `cd` 进入 Skill 目录；在包目录内则可用 `scripts/hardware_query.py`）：

`python3 .agents/skills/asc-harness-query-find-hardware-facts/scripts/hardware_query.py <subcommand>`

- 本地缓存路径：`$ASC_HARNESS_CACHE_DIR/hardware/hardware-<指纹>.sqlite3`（未预建且缓存可写时自动按需构建；只读沙盒中由 `init` / `provider_bridge.py` 预建并只读打开）。
- **结构与规格子命令**：`discover`、`identity`、`binning`、`specs --arch/--product/--sku/--component`、`compare`、`constraints`、`paths`、`queue`、`features`、`changes`、`conflicts`、`evidence`、`search`、`dictionary`、`sql "SELECT ..."`。
- **数据类型支持查询（底层按 5 张规范化窄表存储，`dtype` 查统一视图 `v_dtype_support`）**：
  - `dtype --arch 3510 [--unit CUBE|VECTOR|FIXPIPE] [--role compute|quantize|relative_perf|language] [--data-type half]`
  - 精准 SQL 可直查 `v_arch_dtype`、`v_unit_dtype`、`v_unit_dtype_conversion`、`v_cube_mmad_spec`、`v_dtype_relative_perf`。
- **3510 核内指令吞吐与单核发射微基准查询**：
  - `throughput --arch 3510 [--exec-model simd|simt|cube] [--api-layer c_api|reg_api|simt_api|cube_mmad|cube_load|cube_fixpipe] [--op exp] [--dtype fp32] [--value-kind declared|measured]`
  - 严格限定为核内每周期吞吐与单核发射验证，**不包含**随场景波动的 GM/HBM/DDR/L2 片外实测带宽；3510 核内端口/双发/subbank 参数已归入 `specs --arch 3510 --component UB|VECTOR|SIMD_REGISTER_FILE`。
- 详尽用法见 [快速上手](references/quickstart.md)、[命令与 SQL 速查](references/command-cookbook.md)、[数据库结构参考](references/database-reference.md)、[模型概览](references/model-overview.md)。

## 回答硬约束

1. **带口径与采信等级**：同时给出 `conditions` 与 `evidence`（`verified` / `partial`；`unverified` 不作结论），区分“查不到”与“明确不支持（`removed`/`unsupported`）”。
2. **整芯片参数落到规格分档（Binning）**：950PR 与 950DT 分开说，A3（`per_die`）与 950（整封装）明确口径。
3. **数值沿用原文 `display` / `throughput_display` 列并附出处**：重要参数附 `evidence KEY` 溯源。

## 交接契约

- 输入字段 平台（架构号或芯片型号）、查询主题（资源规格或通路约束或核内指令吞吐）
- 输出字段 硬件事实（数值与单位及口径）、适用范围（型号与架构）、采信与出处（证据等级与来源文档）
- 公共契约来源 cannbot-knowledge `hardware_bundle` 统一硬件事实与核内指令吞吐库
- 契约版本 随来源（bundle.json 声明的 facts.v1 与数据库指纹）

## 独立验收

- 输入 目标平台、查询条件及可读的本地硬件事实缓存（或可写缓存目录）。
- 交付 返回匹配的规格/吞吐数值、单位、适用口径与可核对出处。
- 缺项 缓存不可用或本地事实库未命中时报告缺项条件，并调用已接入的 `cannbot-knowledge` MCP（`search`/`read_card`）兜底检索全量知识库。
- 边界 只读查询，不修改源 CSV 或推测未记载型号参数。
