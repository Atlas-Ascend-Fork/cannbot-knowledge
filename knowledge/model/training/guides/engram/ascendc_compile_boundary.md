---
type: Guide
title: Engram 融合查表的 torch.compile 接入边界
description: 解释如何用 opaque handle、custom op、每次调用的上下文与有序反向副作用保留 Host 稀疏训练语义，以及激活重算和优化器的边界。
tags:
- task.implementation
- topic.compilation
- topic.optimizer
status: stable
sources:
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/compile.py
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/ascendc.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/host.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/override/deepseek_v4_1/test_engram_ascendc.py
- resource: https://gitcode.com/cann/torchtitan-npu/merge_requests/1038
created_at: '2026-10-16T16:33:12Z'
updated_at: '2026-12-24T07:12:59Z'
platforms:
- '950'
---

# Engram 融合查表的 torch.compile 接入边界

## 为什么不能只编译普通 forward

在 Ascend 950 Engram Host 路径中，表更新依赖反向期间累积到 CPU 的稀疏梯度。查表还持有 ElasticBuffer、通信组和 Host 注册存储，不能把这些 Python 对象及动态通信逻辑都按普通 tensor 运算展开。

`torchtitan-npu` 提交 `8a71d8940e877cc9f2e5f4b977b4f18d48539592` 将融合 lookup 包装为 custom op，通过 opaque handle 引用表对象；数值计算图保留可追踪的 tensor 输入、输出和 autograd 关系，算子内部继续负责实际查询。

## 一次 lookup 的图契约

| 元素 | 作用 |
| --- | --- |
| opaque table handle | 引用已初始化的表与后端，不把注册资源当作普通 tensor 参数展开 |
| row IDs | 本次实际查询地址 |
| keepalive 标量 | 建立必要 autograd 依赖，防止仅有侧效应的反向被裁掉 |
| 查询结果 | 供门控使用的记忆向量 |
| 本次调用的通信元数据 | 供对应 FetchGrad 还原请求路由，独立保存到 autograd context |
| fake 实现 | 描述图捕获时输出的 shape、dtype、device，不执行真实通信 |

### 如何核对 Fetch 的五个元数据张量

先区分每个 rank 的请求数和查表通信组的规模。设本次展开后的行 ID 数为 `R = row_ids.numel()`，每个来源 rank 的请求上限为 `K = num_max_tokens_per_rank`，应满足 `R ≤ K`。Flash 每个 token 在一张表上产生 24 个 ID，见[请求容量计算](../../runbooks/runtime/engram_fetch_failure_isolation.md)。

这里的 `group_size` 指该表查表通信组的 rank 数，源码中记为 `rank_size`（下表用 `G`）。`compiled_lookup` 传入 `_ep_size × _efsdp_size`。默认只沿 EP 分片，`G = EP`。启用联合分片时，`G = EP × EFSDP`。每个 token 的哈希头数已经计入 `R`，不参与计算 `G`。

升级 Torch Extension 时，逐项比对 `_lookup_fake` 与真实 `EngramFetchCtx`。该版本的五个张量均为一维 `int32`，与行 ID 在同一设备上。

| 字段 | 元素数 | 含义 |
| --- | ---: | --- |
| `perm` | `R` | 本次请求的排列 |
| `send_counts` | `8 × G` | 每个目标 rank 占 32 字节，即 8 个 int32 |
| `recv_counts` | `G` | 各来源 rank 的接收计数 |
| `recv_local_entry` | `K × G` | 接收端为每个来源 rank 预留 K 个本地行 ID 的位置 |
| `num_recv` | `1` | 本次实际接收的条目数 |

例如查表组含 8 个 rank、每 rank 容量为 12288 时，`recv_local_entry` 预留 98304 个位置。只有前 `num_recv` 个条目有效。这个预留量不能用来放宽单个 rank 的请求上限。

## 反向必须保留副作用

Host 表梯度不是一份返回给编译器的完整稠密 tensor，而是通过 `accumulate_sparse_gradient` 写入 CPU 待更新状态。如果 backward 的唯一可见输出与输入无关，编译器可能认为这段计算无用。

实现同时保留两种约束：keepalive 连上 autograd；反向 custom op 注册 `ORDERED` effect，明确其状态变更需要保序。anchor 的零梯度在反向 op 内产生，不能随意移到 op 外变成可常量折叠的替代品。

验证时应检查稀疏 ID/梯度、主表和 optimizer state 的更新；loss 正常或 forward 能捕获成图，都不足以证明表仍在学习。

## 激活重算不能复用上一次的查询上下文

Full activation checkpointing 会在反向期间重新执行部分前向。查询结果可重算，但请求排列、计数及接收行 ID 等元数据必须属于各自那次调用。如果把“最近一次 Fetch 的 context”放在表成员中供所有 backward 共用，后来的前向/重算可能覆盖先前调用的信息。

当前每次 lookup 返回独立元数据，由对应 autograd context 保存；每张表具有独立通信资源。测试应覆盖重算、多次调用和稀疏累积，不能只测试一次 forward/backward。

## 编译范围与版本约束

这里支持的是 Engram 模型计算的 `torch.compile` 接入。Host SparseAdam、CPU 量化刷新和注册存储初始化在图外；它不等同于整步设备图捕获，也不承诺整个 DeepSeek-V4.1 的所有动态图形都无重编译。

编译路径需要相应 PyTorch opaque custom-class API。缺少该 API 时应明确报告编译条件不满足；Torch eager 的可用性是另一项能力。CPU fake/custom-op 测试不能替代 AscendC 设备运行。

## 验证入口

`test_compiled_lookup_preserves_sparse_updates` 用可控后端验证 autograd 和稀疏更新契约；真实设备的 eager、aot_eager、Inductor 和重算对照记录见公开 [PR !1038](https://gitcode.com/cann/torchtitan-npu/merge_requests/1038)。该记录包含独立 Engram 的 20 步测试，不代表整网全配置或性能均已验证。

具体误差口径与证据边界见[后端与编译对照方法](../../runbooks/precision/engram_backend_comparison.md)。
