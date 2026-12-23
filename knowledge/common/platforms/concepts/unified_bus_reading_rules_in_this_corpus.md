---
type: Concept
title: 本仓 UB 检索判定规则与语料实测形态（推理卡）
description: 在本知识仓里判断一个裸 UB 指 Unified Bus（灵衢互联）还是 Unified Buffer（片上缓冲）的线索规则，以及固定提交 1ccd9e60 上的语料实测形态——该固定提交时点互联侧名词零命中、UB 字样绝大多数是片上缓冲的变量名、算子卡里的 urma 标识符是算子内部传输分支名；当前分支已由 ub_*/ubs_* 一族互联卡与术语表、实现地图覆盖互联侧定义与规格，检索时勿把历史零命中当作当前状态；含三个会把计数放大一到两个数量级的检索陷阱。
tags:
- task.lookup
- topic.terminology
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-knowledge/tree/1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84/knowledge
  role: evidence
- resource: https://gitcode.com/cann/cannbot-knowledge/blob/1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84/knowledge/model/inference/operators/aclnn/transformer/moe/sgl_deepep_mega_moe_a8w8_fp_e4m3_swiglu_950.md
  role: evidence
created_at: '2026-11-15T00:35:00Z'
updated_at: '2026-12-19T07:52:00Z'
platforms: ["950"]
aliases:
- UB 到底指哪个
- UB 是总线还是缓冲
- UB 检索零命中
- ubcore 搜不到
- UnifiedBus 搜不到
- 灵衢 搜不到
- UBSize 是不是总线
- hcomm_aiv_urma 是什么
- urma 算子
- UB 域 没有定义
- 本仓 UB 覆盖
---

# 本仓 UB 检索判定规则与语料实测形态（推理卡）

> **证据层级：本卡是推理卡，不是事实卡。** 判定规则是我方从语料线索归纳出的经验规则，
> 任何单条外部文档都没有这样写；实测形态是对本仓语料的一次测量，不是厂商主张。
> 本卡的前溯终点是两张事实卡：名词定义见
> [UB 双义术语表](../../glossaries/unified_bus_and_unified_buffer_terminology.md)，
> 互联侧规格数值见[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)，
> 开源实现位置见[UB 开源实现地图](unified_bus_open_source_implementation_map.md)。
> 规则本身未经独立复核，故 `status: draft`。

## 一、判定规则（推理）

| 线索 | 结论 |
|---|---|
| 材料是 AscendC kernel/API/tiling、谈容量、对齐、`TPosition`、`GetCoreMemSize`、`InitBuffer`、`__ubuf__` | **Unified Buffer**（片上） |
| 材料是 950 架构白皮书的互联章节、谈 Lane/端口/带宽/跨卡跨服务器/集合通信 | **Unified Bus**（互联） |
| 出现 `ubcore`/`uburma`/`liburma`/`libummu`/`/dev/uburma`、容器驱动库注入、`Init UB context failed` | **Unified Bus**（驱动态） |
| 出现 `ub_info/`、`asys` 的 `ub` 解析对象、黑匣子导出目录 | **Unified Bus**（维测域） |
| 出现 `UBSize`/`usedUBSize`/`GetUBSizeInBytes`/`ubX` 这类标识符 | **Unified Buffer**（这些不是术语，只是变量名） |

规则是**按句**适用，不按整卡适用：少数卡会在同一段里同时谈两侧（例如 950 容器部署卡）。

## 二、语料实测形态（测量，非厂商主张）

测量对象 `cann/cannbot-knowledge` 固定提交 `1ccd9e604eb82c45e8a6e69d0d99d487d5ba2f84`，
`knowledge/` 下 11,361 个 `.md`；工具为该提交上的 `git grep`（大小写敏感、必要处加词边界）。
以下计数全部是固定提交 `1ccd9e60` 上的历史测量；当前分支新增的 `ub_*`/`ubs_*` 互联卡不参与该次测量，勿把旧零命中当作当前仓库状态。

| 检索式 | 文件数 | 出现次数 | 判定 |
|---|---|---|---|
| `UnifiedBus` | 0 | 0 | 该提交上互联侧英文名零命中（当时未收录） |
| `灵衢` | 0 | 0 | 该提交上互联侧中文名零命中（当时未收录） |
| `\bubcore\b` | 0 | 0 | 该提交上内核模块名零命中（当时未收录） |
| `uburma` | 6 | 7 | 全部是容器设备节点与首错场景 |
| `liburma` | 3 | 19 | 全部是容器驱动库注入 |
| `libummu` | 3 | 8 | 同上 |
| `URMA` | 29 | 615 | **绝大多数是算子内部传输分支名**，不是 URMA 接口契约 |
| `hcomm_aiv_urma` | 8 | 60 | URMA 命中的主要来源，全在 MoE 算子卡 |
| `UBSize\|usedUBSize\|GetUBSizeInBytes` | 33 | 124 | 片上缓冲的变量名 |
| `UB域\|UB 域` | 17 | 26 | 作为**适用边界**在用；其标准定义由[UB Domain 与 UBoE](unified_bus_domain_and_uboe_scope.md)承载 |

**由此得出的推论（仅对该固定提交成立）**：在 `1ccd9e60` 的语料里，本仓的 UB 覆盖是"边界词有、定义无"。`UB 域` 被 17 个文件当作适用范围的限定语
（例如集合通信引擎只支持单机 UB 域内互联），而该词的标准定义由 [UB Domain 与 UBoE](unified_bus_domain_and_uboe_scope.md) 单独承载；互联侧的实现名词
（`UnifiedBus`/`灵衢`/`ubcore`）零命中。所以**在该提交上**用互联侧词汇检索本仓会得到零命中，而零命中
**不能**读作"该能力不存在"，只能读作"该提交时点未收录该层知识"。
**当前分支已变化**：`knowledge/common/platforms/concepts/` 下已有一族 `ub_*`/`ubs_*` 互联卡与术语表、实现地图、UB Domain、URMA 编程模型等覆盖互联侧术语和规格；本表仅作固定提交的历史测量基线，不再代表当前仓库形态。

## 三、三个会放大计数的检索陷阱（测量）

1. **大小写不敏感的 `ubs` 子串**：`-i` 的 `ubs` 命中 **993 个文件 / 5,123 次**，而真正的
   `UBSize` 族只有 **33 个文件 / 124 次**。差了约 30 倍，因为它还匹配 `subset`、`Subs` 等
   任意含 `ubs` 的词。用它衡量"片上缓冲有多少"会得到一个无意义的大数。
2. **大小写不敏感的 `ubcore`**：在固定提交 `1ccd9e60` 上命中 **35 个文件 / 63 次**，逐条核对后**全部**是
   `SubCore`/`mSubCoreNum`/`ActiveSubCoreNum` 的子串；词边界加大小写敏感后是 **0**。
   **在该提交上** `ubcore` 真实覆盖为零，案卷式的 35 是假命中；当前分支已新增 `ubcore` 相关互联卡，检索当前仓库时不要沿用该零覆盖结论，也不要把这里的 35 与当前计数混用。
3. **算子树不止一棵**：算子形态的卡同时存在于 `knowledge/ops/ascendc/operators/` 与
   `knowledge/model/inference/operators/` 两棵树下，任何"N/47"这类比例都会失真。
   按本卡第二节声明的**大小写敏感**口径，两棵树里提到 ASCII `MC2` 的卡共 **59** 张
   （`ops/ascendc` 33 + `model/inference` 26），只枚举前者会丢掉 26 张（四成以上）。
   这里**必须**用敏感口径：`-i` 会给出 98 张，多出的 39 张逐一核对后一个 ASCII `MC2` 都没有，
   全部只含 `Mc2InitTiling`、`Mc2CcTiling`、`mc2InitTiling` 这类外部 SDK 结构名——
   与上面陷阱 1、2 是同一个毛病，两种口径不可混用，也不要把 98 复述成敏感口径的结果。

## 失效边界

- 本卡是**检索与判定的方法**，不承载任何容量、带宽、端口或接口契约数值；需要数值去事实卡。
- 测量绑定到上述固定提交。换提交、换分支，或在吸收了上游之外内容的 fork 分支上测，数字都会变；
  **不要在本仓之外的派生分支上复述本卡的计数**。
- 规则的输入是"材料里出现了什么词"，不是语法或 Frontmatter 的机器判据；本仓 Frontmatter 没有
  事实/推理字段，`sources[].role` 按治理规范只描述用途、不代表证据质量。
- 上表不覆盖 `UB 2.0` 以外的 UB 版本，也不覆盖英文语料；本仓 UB 相关材料以中文为主。
- URMA 的编程模型已有卡：[URMA 编程模型](urma_programming_model_jetty_segment_completion.md)（标准侧 Jetty/Segment/单双边原子/完成记录）。本卡
  仍只判定"算子卡里的 urma 标识符不是接口契约"，不解释 URMA 接口本身；而那张卡实测开放标准**不含
  `SQE`/`RTP`/`CTP`**，这三个缩写只在 950 SPEC 侧出现，按本卡的判定规则属"厂商主张层"。
- 其上一层的调用语义也已有卡：[URPC 平等函数调用编程模型](urpc_equal_function_call_channel_queue.md)
  （Channel/Queue→Jetty/函数注册与执行返回）。遇到 `urpc_*` 标识符时按同一条规则判定：它同样是参考设计
  口径的名字，不是接口契约；同一份文档内部 `urpc_fun_poll` 与 `urpc_func_poll` 两种拼写并存，更不能按
  卡面字样写代码。

相关：[UB 双义术语表](../../glossaries/unified_bus_and_unified_buffer_terminology.md)——本卡判定所依据的名词定义（事实卡）；
[UB 开源实现地图](unified_bus_open_source_implementation_map.md)——固定提交上互联侧零命中时该去哪读真实实现（事实卡）；
[Ascend950 调度器 / 互连 / DVPP](ascend950_scheduler_interconnect.md)——互联侧的 SPEC 数值（事实卡）。
