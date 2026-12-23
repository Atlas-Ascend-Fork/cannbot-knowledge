---
type: Concept
title: 可跨的边界由最窄的那一层决定：标准侧一个 UB 域到 8192 卡，本仓算子侧多数止于超节点内（推理卡）
description: 把模型的某一部分放到别的板、别的机、别的超节点上能不能成立，判据不是互联织构的覆盖范围，而是这条路径上最窄的那一层。标准侧口径是一个 UB 域可线性扩到 8192 卡、DP/PP 经 UBoE 跨超节点；而本仓算子卡的自述口径里，17 张明确写「不支持跨超节点」或「仅超节点内」（两种措辞，不是同一句），8 张 950 通算融合卡写「CCU 仅单机 UB 域、跨机须 AI_CPU」，且固定仓明确没有 CCU 失败后自动切 AICPU 的 Device fallback。本卡给出两侧口径的交集、放置判定顺序与三个会判错的读法；它不提供逐层代价表，不能用于计算 MFU 上限；公开可引语料里不存在逐层代价表。
tags:
- task.design
- topic.parallelism
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-knowledge/blob/1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84/knowledge/ops/ascendc/operators/aclnn/transformer/mc2/matmul_allto_all_950.md
  role: evidence
- resource: https://gitcode.com/cann/cannbot-knowledge/blob/1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84/knowledge/ops/ascendc/operators/aclnn/transformer/mc2/allto_allv_grouped_mat_mul_950.md
  role: evidence
- resource: https://gitcode.com/cann/cannbot-knowledge/tree/1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84/knowledge
  role: evidence
- resource: https://www.unifiedbus.com/api-server/web/v1/white-paper/zh/file/UB-SuperPoD-Architecture-White-Paper-zh.pdf/6.0.0
  role: supporting
created_at: '2026-11-15T12:25:00Z'
updated_at: '2026-12-19T07:23:26Z'
platforms: [a2, a3, "950"]
aliases:
- 能不能跨超节点
- 跨超节点能不能跑
- 跨机能不能跑
- 跨机会不会失败
- CCU 还是 AI_CPU
- commMode 怎么选
- CCU 跨机
- 单机 UB 域 够不够
- 放在一个 host 还是一个超节点
- 哪些该留在一个超节点里
- 一个超节点装不下怎么办
- mega MoE 放哪
- MoE 能不能跨超节点
- DP PP 能不能跨超节点
- 通算融合算子 跨节点限制
- 8192 卡 能不能都用上
- 算子支持范围 和 组网范围 不一致
---

# 可跨的边界由最窄的那一层决定：标准侧一个 UB 域到 8192 卡，本仓算子侧多数止于超节点内（推理卡）

> **[证据层级]** 本卡是**推理卡**，不是事实卡。它的两类输入都是别处承载的事实：
> 标准侧口径见 [UB Domain 与 UBoE](unified_bus_domain_and_uboe_scope.md) 与
> [超节点内外的并行放置分层](superpod_parallel_placement_tiers.md)（厂商主张）；
> 算子侧口径是本仓既有算子卡的**卡内自述**，按固定上游提交
> `1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84` 引用，下文每条都给文件与行号。
> **「最窄的那一层决定」这个判据本身是我方归纳，任何单份文档没有这样写，也未经独立复核，故 `status: draft`。**
> 本卡不提供逐层代价表，不能用于计算 MFU 上限；文中引用的散点数字（通信量、粒度、时延、速率等）不构成逐层代价模型。

## 结论

问「这部分能不能放到别的机、别的超节点上」，不要先去查互联能到多远。**先查这条路径上最窄的那一层。**
在本仓当前语料里，最窄的那一层通常不是织构，而是**你真正会调用的那个通算融合算子**：

- 标准侧说一个 UB 域能以大于 90% 的线性度扩到 **8192 卡**，DP/PP 可以经 UBoE **跨超节点**；
- 本仓算子卡里，**17 张**明确写「不支持跨超节点」或「仅超节点内」；
- **8 张** 950 通算融合卡明确写 **CCU 仅单机 UB 域**，跨机要改 `AI_CPU`；
- 而且**没有自动兜底**：选错引擎是硬失败，不是降级。

所以「织构能到 8192 卡」与「这个算子能跨到哪」是两个不同的量，**不可互相代入**。

## 一、标准侧画的边界（事实层，见两张事实卡）

三层，从内到外：**单机 UB 域内 ⊂ 跨机 UB 域内（仍在超节点内）⊂ 跨超节点（经 UBoE）**。
放置顺序的定量判据是每卡逐轴通信量 **TP 336GB > EP 268GB > DP 86GB**（同一组并行配置下），
按通信量从大到小由内向外放，所以 TP 最内（≤8 卡）、EP/SP 留在超节点内、DP/PP 才跨超节点。
mega MoE 的硬指标是 58 层 58 轮 Dispatch/Combine、最小粒度 7KB、单次要小于 10us、通信占比压到 20% 以内。
原文与页码见 [超节点内外的并行放置分层](superpod_parallel_placement_tiers.md)。

## 二、本仓算子侧的实际口径（事实层，固定提交 1ccd9e60）

**计数口径（本节张数按此口径，可复现）**：在固定提交 `1ccd9e60` 上执行
`git grep -lE '跨超节点|超节点内' -- knowledge/` 得 17 个候选（中文检索不涉及大小写），
再逐张读命中句、剔除只做机制描述而不构成限制的命中——本次 17 张全部留下。构成是
`mc2/` 算子卡 9 张 + `sgl_deepep_mega_moe_*` 6 张 + `apis/deepep/deepep_mega_moe.md` 1 张
+ `general_fusion/feature_scenarios.md`（Guide，不是算子卡）1 张。换提交、换判据
（例如只数一棵算子树，或把「仅单超节点」也算进来）数字都会变，复述前先按本口径重数。

### 2.1 自述「不支持跨超节点」或「仅超节点内」的卡

| 卡 | 行 | 卡内自述原文（节选） |
|---|---|---|
| `mc2/matmul_allto_all_950.md` | 548 | 「不支持并发通算融合调用或跨超节点通信。CCU只支持单机UB域内互联，AI_CPU可覆盖跨机UB域内互联，但仍限超节点内。」 |
| `mc2/matmul_allto_all.md` | 548 | 「A2/A3 …… 不支持空 tensor、并发通算融合调用或跨超节点通信。」 |
| `mc2/allto_all_all_gather_batch_mat_mul.md` | 733 | 「只支持 A3、超节点内、非并发调用」 |
| `mc2/batch_mat_mul_reduce_scatter_allto_all.md` | 93 | 「仅 2、4、8、16、32；仅超节点内；通算融合算子不支持并发」 |
| `moe/sgl_deepep_mega_moe_a8w8_int_situ.md` | 1028 | 「公开组网仅一个超节点，不支持双机直连或跨超节点。」 |
| `general_fusion/feature_scenarios.md` | 56 | 「server间L1需配置为1,不支持跨超节点，L2配置为0。」 |

同类自述还出现在 `allto_all_matmul.md`、`allto_all_quant_matmul.md`、`allto_all_quant_matmul_950.md`、
`quant_matmul_allto_all.md`、`quant_matmul_allto_all_950.md`（5 张）、`apis/deepep/deepep_mega_moe.md`（1 张）
与 **六张** `sgl_deepep_mega_moe_*` A3 卡——`a16w16_situ`、`a16w16_swiglu`、`a8w4_int_situ`、
`a8w4_int_swiglu`、`a8w8_int_situ`、`a8w8_int_swiglu`；其中 `a8w8_int_situ` 已列在上表，故新增 5 张。
同词干在该提交上共 **14** 个文件，其余 8 个 `_950`/FP 变体在该提交上零命中，不计入。
上表 6 行 + 5 + 1 + 5 = 全仓**共 17 张卡**。

### 2.2 `commMode`：CCU 把你钉在单机 UB 域内

| 卡 | 行 | 卡内自述原文（节选） |
|---|---|---|
| `mc2/allto_allv_grouped_mat_mul_950.md` | 568 | 「CCU仅支持单机UB域内互联；跨机UB域按公开文档使用AICPU。**固定仓没有CCU失败后自动切换AICPU的Device fallback。**」 |
| `mc2/allto_allv_grouped_mat_mul_950.md` | 609 | 「不做跨engine Device fallback」 |
| `mc2/grouped_mat_mul_allto_allv_950.md` | 1195 | 「失效：A3或跨机CCU场景必须使用AI_CPU/失败。」 |
| `mc2/matmul_all_reduce_950.md` | 966 | 「950 文档仅支持 HCCS all-mesh；CCU 仅单机 UB 域，跨机应使用 AICPU。」 |
| `mc2/quant_matmul_all_reduce_950.md` | 475 | 「CCU只支持单机UB互联；跨机使用AICPU。FP8通信单次payload受256MiB限制。」 |

同类自述另见 `allto_all_quant_matmul_950.md`、`allto_allv_quant_grouped_mat_mul_950.md`、
`weight_quant_matmul_all_reduce_950.md`，**共 8 张 950 卡**。多张卡同时写明
**同一通信链路/通信域不能混用两种引擎**。

## 三、放置判定顺序（本卡推理）

1. **按通信量排序，由内向外放**：TP 最内，EP/SP 次之，DP/PP 最外。判据见第一节。
2. **与算子支持矩阵求交**。确定这一轴实际会落到哪个算子上，读该卡的「限制与失败边界」。
   若该卡写了「不支持跨超节点」，那么**这一轴就不能跨超节点**，与织构能力无关。
3. **选 `commMode` 等于选边界**。950 通算融合算子选 `ccu` 即把该通信域限制在**单机 UB 域内**；
   需要跨机就必须选 `ai_cpu`，并且**仍然限在超节点内**。没有自动兜底，**选错是失败而不是变慢**。
4. **内存侧单独判一次**。同一个 UB 域内可以借用远端内存，但远端访问时延大于本地，
   需要规划远近比例；见 [UB 跨节点内存借用与远近端非对称](ub_cross_node_memory_borrowing_and_locality.md)。
   「在一个域内」不等于「代价等价」。
5. **不要按消息大小估 URPC 这一层**。URPC 的调用走控制面，数据按引用传参不走同一路径；
   见 [URPC 平等函数调用编程模型](urpc_equal_function_call_channel_queue.md)。

## 四、三个会判错的读法

1. **把「跨机」读成「跨超节点」。** 这两者之间还有一整层（跨机但仍在超节点内 / UB 域内）。
   读错会把一个**受支持**的组合判成不支持。
2. **把织构能力代入算子能力。** 「一个 UB 域 8192 卡」是标准侧对织构的主张；
   它不表示某个通算融合算子能在 8192 卡范围内工作。本仓 17 张卡的自述正好相反。
3. **把「卡里没写限制」读成「支持」。** 本仓并非每张算子卡都声明跨域边界；
   未声明是**未声明**，不是许可。没有自述时按不支持处理，并去读该算子的固定仓实现或官方文档。

## 五、失效边界与仍然未知

- **本卡是口径的交集，不是实测。** 第二节每条都是**卡内自述**（多数转述公开文档与固定仓代码），
  我方没有跑过任何跨机或跨超节点组网实验。卡里也普遍写明「本次知识提取未执行编译、真机、数值或性能测试」。
- **平台绑定。** 上表混有 A2 专属、A3 专属与 950 专属的卡，边界各自只对自己的平台成立，**不可互相外推**。
  A2 卡的「不支持跨超节点」不是 950 的结论。
- **版本绑定。** 全部按固定上游提交 `1ccd9e60` 引用；更新 SDK 或上游卡片后必须重读，
  这些限制随实现变化。
- **仍然未知：没有逐层代价表。** 公开可引语料（白皮书 29 页 + 三份 CC BY 4.0 参考设计共 111 页）里
  **不存在**按层给出带宽/时延/跳数的表格；因此本卡**不能**用来计算 MFU 上限或任何定量代价模型，
  只能给出放置的**排序与可行性**判据。白皮书现有的数字只有散文级（百 ns 同步、2~5us 异步、
  TB/s 级、较传统数据中心网络至少提升 10 倍、单 Lane 118Gbps），它们不构成逐层代价。
- **否定检索自陈。** 第二节的「没有任何一张卡声明支持跨超节点」来自对本仓 `knowledge/`
  以 `跨超节点` 为模式的全量检索（固定提交 `1ccd9e60`，命令 `git grep -n '跨超节点' 1ccd9e60 -- knowledge/`）：命中 **16 个文件 / 17 行**，逐行判读后**声明支持的为 0 行**，
  其余非否定命中全部是定义性文字（在上述 UB 事实卡与术语表内）。该结论只覆盖这一个中文写法；
  若存在只用英文或其他措辞表达同一许可的卡，本次检索看不到它。

## 相关

- [UB Domain 与 UBoE：超节点内外这条边界画在哪里](unified_bus_domain_and_uboe_scope.md)：
  本卡第一节三层边界的定义出处。不读它会把「跨机」当成「跨超节点」，从而把受支持的组合判成不支持。
- [超节点内外的并行放置分层](superpod_parallel_placement_tiers.md)：
  本卡第三步第 1 条的通信量判据出处。不读它就只有「由内向外」的方向而没有排序依据。
- [UB 跨节点内存借用与远近端非对称](ub_cross_node_memory_borrowing_and_locality.md)：
  本卡第三步第 4 条的内存侧判据。漏掉它会把「同一 UB 域内」误读成访问代价等价。
