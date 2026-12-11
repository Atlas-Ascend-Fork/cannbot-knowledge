---
type: Runbook
title: "PageAttention block-table KV cache addressing — physical-block indirection for paged LLM inference"
description: "PageAttention block-table KV cache addressing — physical-block indirection for paged LLM inference"
tags:
- task.design
- topic.architecture
status: draft
sources: []
created_at: "2026-09-16T00:00:00Z"
updated_at: "2026-12-03T03:50:22Z"
platforms: ["950"]
aliases: ["CAND-FA-CV-14"]
---

> **来源说明（2026-10-15）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；按社区评审要求降为 draft，待补可复核来源后回升。
# CAND-FA-CV-14 — PageAttention block-table KV cache addressing — physical-block indirection for paged LLM inference

## 适用场景

- 适用平台与范围：卡内无 applies_to 行；适用条件见正文（vLLM 式 paged KV cache 的 LLM 推理；block_table 逻辑→物理块间接寻址）。
- 验证来源：cv-agent sparse_flash_attn_mask_pa kernel（block_table indirection + sparse top-k indices + GQA）。

## 候选（未验证 —— 默认检索不返回,需 --status all 才可见）

`verified_on: cv-agent sparse_flash_attn_mask_pa kernel (block_table indirection + sparse top-k indices + GQA)`

**Pattern**: For LLM inference with paged KV cache (vLLM-style PageAttention), use a block table for logical→physical address translation: `physical_block = block_table[batch, token_idx // block_size]`; `block_offset = token_idx % block_size`. The kernel reads KV from physically non-contiguous blocks, assembling logical KV sequences on-the-fly in L1.

**Addressing mechanism**:
1. Input: `block_table[batch, max_blocks]` — maps logical block index → physical block index
2. For token at position `s`, compute `block_idx = s // block_size`, `offset = s % block_size`
3. Read KV from `kv_cache[block_table[batch, block_idx], offset, :]` — physical address via indirection
4. Assemble contiguous logical KV sequence in L1 buffer from scattered physical reads

### 非零页内偏移的实际 GM→L1 搬运

950DT／CANN 9.1.0 的直调验证用 `DataCopy(Nd2NzParams)` 逐段写入 A1。每段从 `block_table[batch, s / block_size]` 指向的物理页起址加 `s % block_size` 取数据。段长取请求剩量、页内剩量和逻辑 KV 剩量中的最小值。搬完一段后增加 `s`，重新查表。

```diff
- const uint32_t physicalPage = logicalPage;
+ const uint32_t physicalPage = page_table_row[logicalPage];
```

在页长 16、每行 32 字节、页表 `[3,1,5]` 的显式起点 `s=15` 请求 25 行，逻辑长 35 实际只读 20 行。设备记录三段 GM 字节起点 `2016/512/2560`、A1 字节起点 `0/32/544`、长度 `32/512/96`，实际依次从页 3 的第 15 行、页 1 的第 0 行和页 5 的第 0 行开始。将查表换成同号物理页时，段长不变，首尾段读到别页。

同一输入的正常、注入、修复版经 `LoadData`、单位矩阵 Mmad 和 Fixpipe 消费 A1，K/V 各错 `0→64→0` 个 FP32 元素。读回的 K/V 交给设备 Torch attention 后，最终 BF16 错值 `0→32→0`，首值 `28.75→19.125→28.75`。页端 1 行和单页内请求 6 行的对照始终逐位一致，未使用 A1 行和 GM 守卫保持初值。独立直调与 Torch 消费链已验证，归档的稀疏 attention 整算子待原 DSO 实证。

**Why paging matters**: Without PageAttention, KV cache must be pre-allocated as max_seq_len × num_layers × 2 × d_model elements of contiguous memory — most of which is wasted for short sequences. Block-table paging allows physical KV cache blocks to be allocated on-demand, reducing memory by 3-20× for typical batch mixtures.

**Additional structural features (this specific variant)**:
- **Sparse top-k indices**: `indices[S, G, topk]` — attend only to top-k relevant tokens per query, not all KV
- **Split-dim**: Q/KV dim split into `dim + tail_dim` where tail_dim is handled differently
- **GQA**: `heads_per_group = heads // kv_group` — multiple Q heads share KV

**L1 challenge**: KV tokens are scattered across physical blocks → DataCopy must do N individual GM reads (one per logical token) rather than one contiguous transfer. Mitigation: if block_size is large enough, intra-block reads are contiguous; only cross-block transitions pay the scatter cost.

**Detection**: grep for `block_table\|page_table\|block_idx\|physical_block` in kernel .h/.cpp. Absence → contiguous KV cache (no paging). Presence → PageAttention pattern.

**Evidence**: cv-agent `sparse_flash_attn_mask_pa/model.py:6-11` — `_logical_pa_token()` function with `block_idx = token_idx // block_size` + `block_table[batch_idx, block_idx]` + `kv[physical_block, block_offset, 0]` — canonical PageAttention indirection.

**Cross-ref**: CAND-FA-CV-6 (MLA split-key architecture — same KV cache compression family, different mechanism: nope+rope decomposition vs block-table paging), CAND-FA-CV-1 (ring buffer with WorkspaceQueue — applies when KV iteration loop exists; PageAttention may use ring buffer for async block prefetch), CAND-NSA-1 (Matmul<>::IterateAll — matmul lib may accelerate the Q×K computation inside PageAttention)

## 验证信号

此处记录了逐段 GM→L1 搬运的设备读回。

- 将页表查出的物理页号误换为逻辑页号后，K 和 V 各错 64 个元素，最终 attention 错 32 个。恢复查表后这三项均归零。（来源平台：Ascend950DT，CANN 9.1.0；证据等级：tool_observed）

<!-- 迁移自 porter kb/target/ascendc/patterns/unverified/candidates.md（CAND-FA-CV-14，convert_cand_to_okf.py）。status=stub 未验证,待复现后 promote。 -->
