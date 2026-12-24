---
type: Concept
title: Engram 训练：Host 记忆表、稀疏更新与联合分片
description: 说明 950 Engram 训练的按行访问、CPU SparseAdam、EP×EFSDP 分片及 MXFP8 查表副本，区分稀疏计算和完整优化器状态内存。
tags:
- task.design
- topic.memory
- topic.optimizer
- topic.model_architecture
status: stable
sources:
- resource: cann-recipes-raw/cann-recipes-train/532c60c5a3fd8ac84c207ab29be241a88b6eb6ba/docs/llm_pretrain/ascend950/engram.md
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/core.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/host.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/lookup.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/extensions/torchtitan/components/optimizer/optimizer.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/mxfp8.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/models/deepseek_v4_1/test_engram.py
created_at: '2026-10-29T04:09:05Z'
updated_at: '2026-12-24T07:12:59Z'
platforms:
- '950'
---

# Engram 训练：Host 记忆表、稀疏更新与联合分片

## 数据与职责

DeepSeek-V4.1 Flash 的 Engram 由局部 N-gram 和多头哈希生成行 ID，检索向量经投影、上下文门控后加入隐状态。packed sequence 的 N-gram 构造须遵守文档边界。

FP32 主表与 CPU SparseAdam 状态驻留 Host；前向只取命中行，反向按所属分片归并行梯度，计入全局范数和裁剪，再更新命中行。AscendC Fetch/FetchGrad 负责查表与梯度通信，哈希、门控、优化器和量化副本刷新由框架承担。训练态的稳定锁页表地址注册不表示后续查表无需搬运。

以 `torchtitan-npu` 的 `HostEngramTable` 为例，表和待更新的稀疏梯度由 Host 管理，门控参数仍由稠密优化器更新。反向按行 ID 合并重复项，跨 microbatch 累积到 CPU 的稀疏 COO 梯度，更新前再归并表副本。具体步骤见[稀疏优化器与联合裁剪](../../guides/engram/host_sparse_optimizer_integration.md)。

| 查表后端 | 数据路径 | 对照重点 |
| --- | --- | --- |
| Torch Host | 单分片本地取行，多分片按所有者分发请求并返回命中行 | 验证行 ID、请求顺序和重复行梯度求和 |
| AscendC FP32 | Fetch 和 FetchGrad 承担分布式查表与梯度回传 | 在同一组 FP32 权重下与 Torch 路径对照 |
| AscendC MXFP8 | 查量化副本，取回数据和 scale 后反量化，仍以 FP32 行梯度更新主表 | 分别核对数据、scale 及更新后[副本刷新](../../guides/engram/mxfp8_lookup_cache.md) |

## 分片与内存

默认沿 EP 切表、沿 EFSDP 保留副本；联合分片把持有比例从 1/EP 降为 1/(EP×EFSDP)。额外的数据并行维度仍可能复制表。超节点互联规模不等于单个算子的通信域上限。

设表元素数 P、分片数 S，每 rank 的 FP32 主表为 4P/S 字节，SparseAdam 两份 moment 为 8P/S。虽然只更新 K 个命中行，两份 moment 仍按完整本地表分配；初始化成本也保留。

## MXFP8 与版本边界

MXFP8 后端保留 FP32 主表，额外存储 E4M3 数据和每 32 元素共享的 E8M0 scale；格式平均约 1.03125 字节/元素。该比例是查表数据大小，不能当作训练总 Host 内存降幅。更新后仅刷新变化行，初始化及恢复时重建量化副本。

Torch、AscendC FP32、AscendC MXFP8 是不同访问后端，复用主表更新语义。950 文档中的 UB 表示 Unified Bus 系统互联，不是片上 Unified Buffer。

## Flash 双表容量估算

`test_released_v41_geometry_builds_published_logical_tables` 给出第 1、14 层（从 0 计数）的逻辑行数为 384006168 和 384016682，行宽均为 256。两张表合计 196613849600 个标量。按一份完整表、均匀分片、十进制 GB 估算如下。

| Host 常驻项 | 所有分片合计 | 8 个分片时每 rank | 64 个分片时每 rank |
| --- | ---: | ---: | ---: |
| FP32 主表 | 786.46 GB | 98.31 GB | 12.29 GB |
| 两份 FP32 moment | 1572.91 GB | 196.61 GB | 24.58 GB |
| 主表与 moment 合计 | 2359.37 GB | 294.92 GB | 36.87 GB |
| 额外 MXFP8 数据与 scale | 202.76 GB | 25.34 GB | 3.17 GB |
| 含 MXFP8 副本合计 | 2562.12 GB | 320.27 GB | 40.03 GB |

总量按未舍入值计算。单机 8 卡若共同持有一份完整表，Host 需要容纳该机全部分片。预算还应包括物理行补齐、稀疏梯度、通信缓冲、量化临时空间及主干内存。额外的表副本会增加常驻开销。分片数仅用于容量推算，不代表已经验证对应规模的训练或通信。

## 验证

核对重复行梯度合并、分片归属、主表/副本一致性、全局裁剪和同布局 checkpoint 恢复。来源将查表预取与计算重叠列为未来优化，本卡不把它作为已实现能力。本批未执行训练。

进一步核对[并行布局与检查点](../../guides/engram/parallelism_and_checkpoint.md)、[融合查表编译边界](../../guides/engram/ascendc_compile_boundary.md)和[后端精度对照](../../runbooks/precision/engram_backend_comparison.md)。
