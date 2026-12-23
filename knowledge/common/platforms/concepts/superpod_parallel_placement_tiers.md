---
type: Concept
title: 超节点内外的并行放置分层：TP 最内、EP/SP 在域内、DP/PP 跨域
description: 《基于灵衢的超节点参考架构白皮书》图 3-1 给出的大模型预训练并行放置分层（TP 并行限 8 卡以内最内层、超节点内经 UB 跑 EP/SP 并行、超节点间经参数面 Switch 与 UBoE 跑 DP/PP 并行），以及支撑该顺序的逐轴通信量原文（TP8/PP16/EP8/SP4/DP64@seq8k/bs8k 下每卡 TP 336GB、EP 268GB、DP 86GB）与 mega MoE 的 Dispatch/Combine 硬指标（58 层 58 轮、最小粒度 7KB、单次小于 10us、通信比例 20% 以内）；回答「什么该放出去、什么不该」要用的事实层。
tags:
- task.design
- topic.parallelism
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/white-paper/zh/file/UB-SuperPoD-Architecture-White-Paper-zh.pdf/6.0.0
  role: primary
created_at: '2026-11-15T02:35:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- 并行放置
- 放置规则
- 并行切分
- placement
- partitioning
- scaling out
- scale-out
- 横向扩展
- 什么该放出去
- 什么不该放出去
- TP PP 怎么设计
- 超节点内 EP SP 并行
- 超节点间 DP PP 并行
- TP 通信量 336GB
- EP 通信量 268GB
- DP 通信量 86GB
- Dispatch Combine 10us
- mega MoE 跨节点通信
- MoE 58 轮
- MFU 通信开销
---

# 超节点内外的并行放置分层：TP 最内、EP/SP 在域内、DP/PP 跨域

> **[证据层级]** 事实卡，内容为标准侧文档（厂商主张，非我方实测、非性能承诺）。来源同
> [UB Domain 与 UBoE](unified_bus_domain_and_uboe_scope.md) 卡：《基于灵衢®的超节点参考架构白皮书》，
> CC BY 4.0，29 页，sha256 `c0a04b5718f1eaa6e9fe7b9ea81c0d63162568b5d3544ad06c4117dda0a9cd17`，
> 页码按 PDF 文件页序、从 1 起。**图题与下面所有引号内文字可用 `pdftotext` 复现；
> 图内方框文字 `pdftotext` 抽不出，凡标【看图所得】的是渲染第 9 页后读图所得。**

## 一、放置分层（图 3-1「大模型预训练超节点参考架构」，第 9 页）【图内文字为看图所得】

图内自内向外三层，方框文字逐字为：

- **`TP并行(≤8卡)`** —— 最内层，若干 `NPU/HBM` 组成一组，上限写死 8 卡；一个超节点内有多组。
- **`UB（TB/s级带宽）：超节点内 EP/SP并行`** —— 域内一条 UB 横贯各 TP 组，`CPU/DDR` 挂在同一条 UB 上。
- **`超节点间 DP/PP并行`** —— 独立一层，经 4 个 `参数面Switch` 互联，图例连线标注 **`UBoE`**。

即：**TP 最内（≤8 卡）→ EP/SP 留在同一超节点内走 UB → DP/PP 才跨超节点走 UBoE**。

## 二、为什么是这个顺序：逐轴通信量（第 8 页，原文）

> 「当采用TP8/PP16/EP8/SP4/DP64@seq8k/bs8k的超参设置时，单次Global Batch Size迭代过程中，
> 每张卡的TP通信量高达336GB，EP通信量为268GB，DP通信量为86GB。如此大量的集合通信对网络
> 基础设施提出了极致低时延和大带宽要求，特别是在并行域内的通信需求更为迫切。」

**按每卡通信量从大到小由内向外放**：TP 336GB 最吵，钉在 8 卡以内；EP 268GB 次之，留在超节点内；
DP 86GB 最省，可以跨超节点。这就是「什么该放出去」的定量判据，也是 MFU 模型缺的通信侧输入——
同页原文把这件事直接连到 MFU：

> 「近8年间单节点算力增长约40倍，但节点间通信带宽仅增长4~8倍……高比例的通信开销无法被计算
> 有效掩盖，严重影响了模型的算力利用率（MFU），使得昂贵的计算资源无法得到充分利用。」

## 三、mega MoE 的硬指标（第 9 页 §3.2 中心推理，原文）

> 「以DeepSeek V3为例，每Token推理，58层MoE需要58轮Dispatch和Combine跨节点动态通信，最小
> 粒度仅为7KB，通信量随Batch Size线性增加，最大可达百MB……需在TPOT 10ms甚至更低情况下尽量
> 做大Batch Size，那么通信比例应控制在20%以内，这样单次Dispatch和Combine耗时均需小于10us，
> RoCE技术挑战很大。」

**小包、高频、10us 级**：每 Token 要走 58 轮、最小粒度 7KB 的 Dispatch/Combine，是最不该跨出
UB Domain 的一类通信——原文把 RoCE 明确点为「技术挑战很大」。

## 四、系统级收益口径（第 9 页，原文，厂商主张）

> 「DeepSeek V3为例：在PP8/DP64/EP64典型配置场景下，超节点集群相比传统服务器集群，未被掩盖
> 的通信比例降低80%，在单NPU 2倍裸算力增加的情况下，实现系统最高3倍以上的训练性能提升，
> 充分证明先进架构对大模型训练效率的重要价值。」

## 五、承载这套放置的组网规模（第 26 页，原文）

> 「Rack内采用2D-FullMesh组网，Rack间采用一层UB Switch互连，支持从64卡线性扩展到8192卡。」

## 失效边界

- **图 3-1 是「大模型预训练」场景的参考架构**，不是推理场景的放置图；§3.2 中心推理只给通信指标
  （上面第三节），白皮书**没有**给推理的同形式放置分层。把训练图当推理结论用是越界。
- **三个通信量绑定在 `TP8/PP16/EP8/SP4/DP64@seq8k/bs8k` 这一组超参**与该段的模型语境；换模型、
  换超参、换序列长度都会变，不能直接搬到别的配置上，更不能当作某型号产品的实测值。
- **白皮书没有逐层带宽/时延表**，因此本卡**不能**用来算具体 MFU 上限；MFU 上限模型属推理，需要
  逐层代价数值，本仓尚无该推理卡，这部分是 UNKNOWN。
- **「scaling out / scale-out / 横向扩展」不是本来源的词**：在本白皮书与同站三份 CC BY 4.0 参考
  设计中，`scale-out`/`scale-up`/「横向扩展」/「纵向扩展」命中 0（仅 OS 参考设计出现 1 次
  「横向扩展」）。本卡一律用白皮书自己的词（超节点内/超节点间、UB Domain、UBoE、并行放置），
  这些外部说法只放进 `aliases` 供检索，不进正文术语。
- **平台标注依据**：白皮书第 29 页只声明「灵衢已在Atlas 900 A3 SuperPoD等产品实践与验证」，
  全文未以 Atlas 950 命名放置规则；`950` 标注的依据是 950 侧 SPEC 已绑定 UB 2.0/UBoE
  （见互连卡）。本卡不断言任一型号产品的实际卡数、机柜构成或实测性能。
- 具体并行配置（TP/EP/DP 数值、YAML）不在本卡：本卡只给**分层与判据**，配置选型见推理部署卡。

相关：[UB Domain 与 UBoE](unified_bus_domain_and_uboe_scope.md)——本卡「超节点内/间」这条边界的标准定义；不读它会把边界误当成单台 host。
[推理并行配置选型](../../../model/inference/guides/deployment/parallel_reference_config_selection.md)——落到具体 TP/EP/DP 数值与参考 YAML；本卡只管放哪一层，不给配置值。
[本仓 UB 检索判定规则](unified_bus_reading_rules_in_this_corpus.md)——用互联侧词检索本仓为何常零命中，以及三个会放大计数的检索陷阱。

[UB 跨节点内存借用与远近端非对称](ub_cross_node_memory_borrowing_and_locality.md)——并行轴放对了，内存局部性仍可能放错：同一超节点内远端内存比本地慢，官方给的控制是 UBTurbo 的冷热迁移与远近比例；不读它会以为只要不跨超节点就没有代价差。

[可跨的边界由最窄的那一层决定](superpod_scaling_out_narrowest_layer_decides.md)——本卡给的是标准侧**该怎么放**；那张推理卡给的是**能不能放**：
同一条路径上最窄的一层（通常是你实际调用的通算融合算子）才决定可行性，且 `commMode` 选 `ccu`
会把通信域钉在单机 UB 域内且**没有自动兜底**。**漏读的后果**：按本卡把 DP/PP 规划到跨超节点，
却落在一张自述「不支持跨超节点」的算子上，到 Tiling 或建链才失败。
