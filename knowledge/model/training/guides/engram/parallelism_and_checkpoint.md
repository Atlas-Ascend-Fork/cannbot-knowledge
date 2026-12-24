---
type: Guide
title: Engram 并行与检查点：行所有权、副本和 CP 边界
description: 区分 EP 与 EFSDP 的表切分和复制，解释 FSDP 忽略表后的同步职责、CP 的 N-gram 历史，以及 HF 权重与 DCP
  续训的不同语义。
tags:
- task.implementation
- topic.parallelism
- topic.checkpointing
status: stable
sources:
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/host.py
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/ascendc.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/parallelize.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/model.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/state_dict_adapter.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/checkpoint.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/extensions/mx_storage_reader/engram.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/models/deepseek_v4_1/test_engram.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/core.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/override/deepseek_v4_1/test_asc_metadata_reuse.py
created_at: '2026-10-16T16:33:12Z'
updated_at: '2026-12-24T08:31:06Z'
platforms:
- '950'
---

# Engram 并行与检查点：行所有权、副本和 CP 边界

## 适用范围

本文以 Ascend 950 的 `torchtitan-npu` 提交 `8a71d8940e877cc9f2e5f4b977b4f18d48539592` 为实现基线。讨论 Engram 自身的分片与恢复，不据此保证任意整网并行组合或整个模型的任意 HF 量化格式均可运行。

## 先画清所有者组和副本组

`HostEngramTable.parallelize` 按实际 mesh 确定行所有权。下表的开关指 `shard_over_efsdp`，键名省略模块路径前缀。

| 生效条件 | 行分片数 | 原生检查点的表权重键 |
| --- | ---: | --- |
| Torch Host，EP = 1，开关关闭 | 1 | `weight` |
| EP > 1，开关关闭或 EFSDP = 1 | EP | `weight.ep_shard_<rank>_of_<size>` |
| EP > 1，EFSDP > 1，开关打开 | EP × EFSDP | `weight.efsdp_ep_shard_<rank>_of_<size>` |

EP = 1 时打开开关会触发 `Engram EFSDP sharding requires EP > 1`。AscendC 后端本身也要求 EP > 1。未配置 EFSDP mesh 时按 EFSDP = 1 处理。

只沿 EP 分片时，EFSDP 维和额外的数据副本维可能持有同一分片。联合分片时 EFSDP 维也参与行切分，只在联合分片组以外的数据副本间归并同一分片的梯度。

Host 表加入 FSDP 的 ignored 参数集合，由 `HostEngramTable.parallelize` 完成行切分。门控参数仍交给原有稠密并行逻辑。`wire_sparse_grad_replicas` 按命名 mesh 轴识别副本，不能把 EP 所有者也当成重复副本归并。

物理行数必须可被分片数整除；逻辑行数是哈希可达范围，尾部物理 padding 不应成为合法查询行。相同 seed 在不同分片布局下不保证逐行随机初始化相同；跨布局对照应从同一已保存权重开始。

## 文本 CP 的适用条件与 N-gram 左上下文

该版本 CP > 1 仅支持文本栈，要求同时启用 `sparse_attn.asc` 和 `lightning_indexer.asc`。多模态栈须使用 CP = 1，即使两项都启用，配置 CP > 1 仍会抛出 `NotImplementedError`。

构造 Engram 历史时必须提供文档内相对位置 `positions`。传入 `token_history` 时，`image_mask` 必须为 `None`，全为 False 的张量也会触发 `ValueError`。图像 token 重置 N-gram 历史的逻辑仅适用于未传入 `token_history` 的路径。

最大 N-gram 阶数为 `n_max` 时，每个位置最多需要左侧 `H = n_max - 1` 个 token。Flash 使用 2、3、4-gram，因此 H 为 3。切分后必须保持每个位置在原文档中的历史，否则分片边界的哈希行 ID 会改变。

连续切分可以用一个 `[B, H]` 的前缀窗口。按文档切块时，同一 rank 可能持有多篇文档各自的一段，单个前缀无法描述所有片段。`preprocess_inputs` 在切分前调用 `_engram_row_history`，按本 rank 的行顺序生成 `[B, S_local, H]` 的 `engram_token_history`。末维第 `d - 1` 项保存向前第 d 个 token，哈希时用文档内 `positions` 屏蔽越界历史。

`test_engram_builds_each_rows_own_history` 用长度为 8 和 16 的两篇文档模拟 CP=2。rank 1 持有全局位置 4–7 和 16–23，两段开头的前一个位置分别为 3 和 15。`test_per_row_history_and_one_window_state_the_same_rows` 检查两种输入在等价条件下产生相同的行 ID，并验证文档开头的掩码。这些测试只覆盖历史构造和哈希语义。

## HF 是权重交换，DCP 是训练恢复

Engram 的 HF adapter 将 `engram.embed.weight` 映射到原生 Host 表，并映射门控参数。分片通过 `CheckpointableTensor` 的全局 shape、offset 和本地有效行暴露给 I/O，避免为导出而先在某一 rank 聚齐整个大表。

| 路径 | Engram 处理 | 必须保留的边界 |
| --- | --- | --- |
| 普通 HF 浮点权重 | 读取逻辑表，按目标布局填入 FP32 主表 | shape 与模型配置匹配，物理 padding 不导出为有效权重 |
| 官方格式 MXFP8 HF 权重 | 调用 `adapter.get_hf_storage_reader(path, from_quantized=True)`，提供 E4M3 权重及配套 E8M0 `.scale` | 核对 scale 的 dtype 和 shape。表按每行 32 列分块，wkv 按 32×32 分块 |
| HF 导出 | 输出训练权重的逻辑视图 | 不携带 SparseAdam 状态，也不自动生成原始 MXFP8 发布格式 |
| 原生 DCP 续训 | 保存主表、优化器及训练状态 | 按上表的实际行分片方式核对键名，在相同布局下验证恢复 |

原生 DCP 的分片键中，`rank` 和 `size` 是实际分片组内的序号与组大小，均以五位十进制数表示。例如物理表有 65536 行、EP = 8、EFSDP = 1，即使打开联合分片开关，每个 rank 仍持有 8192 行，组内 rank 0 的键为 `weight.ep_shard_00000_of_00008`。未分片的 Torch Host 表保留 `weight`。改变布局时需单独验证优化器状态能否恢复。

上面的 `from_quantized` 只针对 HF storage reader 导入路径。默认值为 `False`，即使文件中存在 `.scale`，默认分支也不解析 Engram 量化元数据。读取未建立 scale 映射的 F8_E4M3 权重时会报 `requires from_quantized=True and its scale tensor`，应先核对开关与配套文件。

Engram MXFP8 reader 只扩展所声明的表和 wkv 量化格式。整网其他模块仍受上游 reader 限制；若 attention 权重格式不受支持，应单独定位对应模块，不能据此判定 Engram 导入失效。

## 可复用的验证顺序

1. 在固定全局权重下检查 EP 或联合 EFSDP×EP 分片覆盖全部逻辑行，且各行只有一个所有者。
2. 分别构造重复 ID、跨所有者请求及空梯度副本，验证归并与更新。
3. CP 对照检查分片起点、packed 文档切换点，先比行 ID 再比浮点结果。
4. 同布局保存完整训练状态，恢复后比较下一步权重、moment 和计步；MXFP8 同时检查派生副本已重建。
5. HF 单独验证权重导入导出和逻辑行范围，不将它作为完整训练状态恢复测试。

梯度同步和裁剪详见[稀疏优化器接入](host_sparse_optimizer_integration.md)。
