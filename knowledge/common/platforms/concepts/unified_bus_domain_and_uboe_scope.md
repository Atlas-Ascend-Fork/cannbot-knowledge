---
type: Concept
title: UB Domain 与 UBoE：超节点内外这条边界画在哪里
description: 《基于灵衢的超节点参考架构白皮书》对 UBPU、UB Link、UB Switch、UB Fabric、UB Domain 与 UBoE 的原文定义，以及该域的规模口径（大于 90% 线性度从单节点扩展到 8192 卡、未来 15488 卡、经 UBoE 兼容以太组网构建百万卡集群）；用于判断算子与并行策略里「超节点内 / 跨超节点 / 单机 UB 域 / 跨机 UB 域」这条适用边界到底以什么为界，它不以单台 host 为界。
tags:
- task.lookup
- topic.architecture
status: stable
sources:
- resource: https://www.unifiedbus.com/api-server/web/v1/white-paper/zh/file/UB-SuperPoD-Architecture-White-Paper-zh.pdf/6.0.0
  role: primary
- resource: https://public-download.obs.cn-east-2.myhuaweicloud.com/ascend/%E6%98%87%E8%85%BE950%20NPU%E6%9E%B6%E6%9E%84%E7%99%BD%E7%9A%AE%E4%B9%A6.pdf
  role: supporting
created_at: '2026-11-15T02:30:00Z'
updated_at: '2026-11-16T04:44:51Z'
platforms: [a3, "950"]
aliases:
- UB Domain
- UB 域
- UB域
- UB Fabric
- UB Link
- UBPU
- UBoE
- UB over Ethernet
- 超节点内
- 跨超节点
- 超节点边界
- 单机 UB 域
- 跨机 UB 域
- 什么是 UB 域
- UB 域 怎么定义
- 超节点内还是跨超节点
- 8192 卡
- 15488 卡
- 超节点规模
---

# UB Domain 与 UBoE：超节点内外这条边界画在哪里

> **[证据层级]** 本卡是**事实卡**，内容是**标准侧文档的原话**（厂商主张，非我方实测、非性能承诺）。
> 来源为《基于灵衢®的超节点参考架构白皮书》，站点 version 6.0.0 条目，匿名可下，
> 版权页声明 **CC BY 4.0**，sha256 `c0a04b5718f1eaa6e9fe7b9ea81c0d63162568b5d3544ad06c4117dda0a9cd17`，
> 3,472,528 B，29 页。**页码按 PDF 文件页序、从 1 起**（该文件页脚印刷页号与文件页序一致）。
> 本卡所有引号内文字都可用 `pdftotext` 在标注页复现；凡出自图示的结论另标「看图所得」。

## 一、组件与域的定义（第 7 页，原文）

> 「UB Link是UBPU间的点到点连接。」
> 「UB Domain是一个全部使用UB Link连接起来的UBPU集合。」
> 「UB Fabric是UB Domain内所有UB Switch和UB Link的集合。」
> 「UB over Ethernet（UBoE）通过以太/IP网络承载UB事务，实现跨UB Domain互通。」
> 「UB Switch是Switch中的必选组件，在其他UBPU中是可选组件，支持在UB端口间转发报文。」
> 「UB Memory Management Unit（UMMU）是UBPU中执行内存地址翻译和访问权限控制的组件。」

**定义里没有 host 这一层**：UB Domain 的构成要件是「全部使用 UB Link 连接起来的 UBPU 集合」，
边界由 UB Link/UB Switch 的连通性决定，不由机箱或操作系统实例决定。跨 UB Domain 才需要 UBoE
把 UB 事务搬到以太/IP 上。（这一句是从上面定义**直接读出的推论**，白皮书没有这样一句原文。）

## 二、这个域能有多大（第 6 页，原文）

> 「支持超节点以大于90%的线性度从单节点扩展到8192卡，未来还将持续提升至15488卡，甚至更大
> 规模；支持超节点通过UBoE构建百万卡规模的集群，兼容以太组网。」

即：**同一个域内**从单节点到 8192 卡仍保持 >90% 线性度；**跨域**靠 UBoE，规模可达百万卡级，
但承载换成了以太/IP。

## 三、本仓用法（语料观察，非来源事实）

本仓的 MC² 通算融合算子卡与 MoE 算子卡普遍用这条边界写适用范围，例如
`ops/ascendc/operators/aclnn/transformer/mc2/matmul_allto_all_950.md` 写
「CCU只支持单机UB域内互联，AI_CPU可覆盖跨机UB域内互联，但仍限超节点内」。
读这类限定语时要分三层：**单机 UB 域内 ⊂ 跨机 UB 域内（仍在超节点内）⊂ 跨超节点**，
三层的承载分别是片内/机内 UB、跨机 UB Link/UB Switch、UBoE 或以太。
把「跨机」直接读成「跨超节点」会把一个可用组合判成不支持。

## 失效边界

- **本卡是标准侧参考架构的口径，不是某型号产品规格。** 白皮书第 29 页只声明
  「灵衢已在Atlas 900 A3 SuperPoD等产品实践与验证」，全文没有以 Atlas 950 命名任何定义或规模。
  平台标注依据：`a3` 来自该实践声明；`950` 来自[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)
  绑定的 950 侧 SPEC（UB 2.0、UBoE 条目）。**本卡不因此断言某型号产品的 UB Domain 规模等于 8192 卡。**
- **没有逐层带宽/时延表。** 白皮书只有散文口径（第 5 页）：「提供百ns同步内存语义访问时延和
  2~5us异步内存语义访问时延……提供组件间TB/s级带宽，相比传统数据中心网络带宽至少提升10倍」。
  节点内 / 柜内跨节点 / 超节点内 / 集群内的**逐层数值是 UNKNOWN**，不能从本卡推代价模型。
- **第 24 页图 4-6 不是代价表**【看图所得】：它的标题是「平等互联访问」，4×7 矩阵
  （行＝节点内/柜内跨节点/超节点内/集群内，列＝H2H/H2D/H2N/H2S/D2D/D2N/D2S，H=CPU、D=NPU、
  N=DPU、S=SSU），28 格全为 √，声明的是**访问类型在各范围均支持**，不含跳数、带宽或时延。
  该图文字在图片里，`pdftotext` 抽不出（全文文本搜「柜内」「集群内」命中 0），必须渲染页面看图。
- **单 Lane 速率不要跨对象引用**：白皮书第 22 页写标准侧「实现单Lane速率增强至118Gbps」；
  950 芯片侧 SPEC 写的是每 Lane 最高 112 Gbps。两者是不同对象（标准能力 vs 该型号 SerDes 实现）。
- **UB 基础规范不是本卡来源**：站点上的《灵衢规范》系列需签署《灵衢规范许可协议 V2.0》，
  其 §4.2 禁止摘录或引用规范内容用于开发其他标准，故**永不可作为本仓来源**。本卡只用免签且
  标注 CC BY 4.0 的白皮书与参考设计。
- 本卡只承载定义与规模口径；并行策略该放哪一层见放置卡，片上缓冲的同名缩写见术语表。

相关：[超节点内外的并行放置分层](superpod_parallel_placement_tiers.md)——本卡的边界之上，TP/EP/SP/DP/PP 各该落在哪一层；不读它会知道边界却不知道放什么。
[UB 双义术语表](../../glossaries/unified_bus_and_unified_buffer_terminology.md)——先判 `UB` 是互联还是片上缓冲；混读会把互联边界读成容量结论。
[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)——950 侧 UB 2.0 的端口、Lane 与 UBoE SPEC 数值；本卡不复制任何型号数值。

[UB 跨节点内存借用与远近端非对称](ub_cross_node_memory_borrowing_and_locality.md)——本卡说「域内连通」，这张说**域内也不等价**：远端内存可上线为 NUMA node，但原文写明其时延大于本地；不读它会把本卡的边界直接读成访问代价相同，把时延敏感的热数据放到远端。

[可跨的边界由最窄的那一层决定](superpod_scaling_out_narrowest_layer_decides.md)——本卡只给**标准侧**的域边界；那张推理卡把它与本仓算子卡的
自述口径求交（17 张写「不支持跨超节点」、8 张写「CCU 仅单机 UB 域」）。**漏读的后果**：拿本卡的
「一个域 8192 卡」直接当成某个通算融合算子的可用范围，而那两件事在本仓语料里并不相等。
