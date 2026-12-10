---
type: Guide
title: CATLASS 配套 metadata 的消费协议与验收
description: 从目标主算子推导 metadata 表布局及分核语义，验证变长任务、重生成条件和跨核归约。
aliases:
- AICPU metadata
- 配套 metadata 算子
- metadata 调度表
tags:
- task.design
- task.implementation
- task.testing
- topic.implementation.tiling
- topic.implementation.synchronization
status: stable
sources:
- resource: https://github.com/hicann/ops-transformer/blob/a1e54cce2614dc531ca2334c43be396fa3907d8f/attention/sparse_flash_mla_metadata/docs/aclnnSparseFlashMlaMetadata.md
  role: primary
- resource: https://github.com/hicann/ops-transformer/blob/a1e54cce2614dc531ca2334c43be396fa3907d8f/attention/quant_lightning_indexer_v2/docs/aclnnQuantLightningIndexerV2.md
  role: primary
- resource: https://gitcode.com/cann/ops-transformer/blob/be33d95bb755cedec3108f70805c1874d1792540/attention/sparse_flash_mla/op_kernel/arch22/sparse_flash_mla_metadata.h
  role: implementation
- resource: https://github.com/hicann/ops-transformer/blob/91de0d9959ab57be7fcbef8b0592d16c242c5955/attention/generic_block_sparse_attention/docs/aclnnGenericBlockSparseAttention.md
  role: supporting
- resource: https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/others/acldevg/runtime_doc_dev_0042.html
  role: supporting
- resource: https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/920beta2/others/tbeaicpudevg/atlasopdev_10_0104.html
  role: supporting
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/170
  role: evidence
created_at: '2026-12-09T02:22:19Z'
updated_at: '2026-12-10T03:12:51Z'
platforms:
- agnostic
---

# CATLASS 配套 metadata 的消费协议与验收

本指南给出设备端外部分核调度表的协议推导与验证方法。各平台可沿用核对方法，实际算子支持、布局、容量和分核策略取决于目标 SDK 的消费实现。文末设备观测限于所列的 Atlas A2 环境和用例。

## 先定位主算子的消费分支

沿目标 SDK 的公开入口、Host 校验及 tiling 到 Kernel 读表处，确认当前版本、SoC、layout 和模式下，metadata 是否必传，以及何时由主算子自行分核。主算子没有外部读表入口时，先定义生产端和消费端之间的接口。单独产表无法改变原有调度。

| 核对项 | 应从消费端确认的内容 |
|---|---|
| 表的表示 | 元素类型、容量单位、记录宽度、字段偏移、启用位、版本标志、对齐、哨兵及保留字段。 |
| 坐标和资源 | 任务的 batch、head、分块边界、区间开闭、合法核数和空任务处理。分开记录表容量、可用核数和实际启用核数。 |
| 分片和归约 | 每个 partial 的写入者与槽位、归约读取范围、workspace 容量、同步和输出责任。只有消费分支具备相应归约能力时才安排跨核分片。 |

同名算子可以随版本、配置或架构切换布局。历史 `INT32[1024]` 仅适用于该版本的外部兼容 ABI，见 [SparseFlashMLA 调度协议](../../operators/direct/transformer/attention/sparse_flash_mla_metadata.md#历史外部兼容格式)。固定提交的公开 `aclnnSparseFlashMlaMetadata` 定义输出为 `INT32[2048]`，适用于该版本的公开产表接口及配套主算子。文末 910B3 的 split-S2/FD 观测限于实验中私有消费端的 `0x464401` ABI。生成前须核对目标主算子实际读取的版本与布局。[公开产表接口文档](https://github.com/hicann/ops-transformer/blob/a1e54cce2614dc531ca2334c43be396fa3907d8f/attention/sparse_flash_mla_metadata/docs/aclnnSparseFlashMlaMetadata.md)

如果消费端校验表头标识、版本、已用长度、配置签名或 Host tiling 里的 FD 开关和 partial 容量，逐项记录字段来源和失败行为。对于校验失败直接退出的实现，提交成功也可能留下原输出。哨兵能帮助区分未写入与合法零输出。

## 分开存储位置、有效任务和工作量

- **存储位置**决定如何寻址。记录物理长度、前缀和、页映射和 stride 中哪些值被主算子读到。排除无存储的 batch 和处理有存储但无有效计算的 batch 时，分别核对输出责任。
- **有效任务**决定覆盖范围。按有效长度、可见窗口、掩码和稀疏约束枚举任务。可用独立参考检查半开区间的连续性、覆盖次数、尾块、空任务和未启用核。
- **工作量**决定如何分配。稀疏块数或可见 token 数变化会影响负载，即使输入 shape 一样。仅用容量或估算参与块数时，性能判断以实测为准。

GenericBlockSparseAttention 的 TND 接口按 mask 模式区分稀疏索引的定位规则。

- **非 Union（`maskType=0/1`）**。用 `cuSeqLengthsQOptional` 的相邻差值取得各 batch 的 Q 存储长度，据此计算稀疏槽位数。前一批的 Q padding 仍占槽。
- **Union（`maskType=3`）**。`cuSeqLengthsQOptional` 继续确定各 batch 的 Q 存储起点。稀疏 group 按有效 Q 长度分组，再按 batch 顺序紧密拼接。有效 Q 长度优先取 `sequsedQOptional`，缺省时取 `cuSeqLengthsQOptional` 的相邻差值。有效 Q 长度为 0 的 batch 不产生 group。例如，首批存储 4 个 Q 位置但其有效 Q 为 0，下一批有有效 Q 时，其存储起点为 4，首个稀疏 group 从 0 开始。[固定版本 GBSA 接口文档](https://github.com/hicann/ops-transformer/blob/91de0d9959ab57be7fcbef8b0592d16c242c5955/attention/generic_block_sparse_attention/docs/aclnnGenericBlockSparseAttention.md#L1069-L1070)

## 配对提交和重生成

列出同时影响产表与消费的输入和属性。batch 顺序、有效长度、模式或分核预算等字段变化后，按契约重新产表。涉及复用时，记录表依赖的字段和有效期，并确保主算子仍读取当前输入的数据及页映射。

生产与消费可以在同一 stream 按顺序提交，跨 stream 用 event 建立依赖。设备输入、metadata、partial 和 workspace 保留到各自最后一次使用完成。验收时区分提交返回码和 stream 完成状态。当 Host 准备阶段也会读取表内容时，按该接口要求先确认产表完成。

## AICPU 生产端的 ABI、资源与错误边界

- **参数 ABI**。Host 与 AICPU 共用按字节传递的参数结构时，约束为平凡可复制且标准布局。数值字段使用定宽类型，地址字段遵循 launcher 的设备地址类型和位宽。避免依赖 `long` 或普通 `char` 的表示、引用、STL 对象及 Host 地址。两端用各自工具链核对 `sizeof`、`alignof` 与关键字段的 `offsetof`，显式定义保留字段。调度输出表的元素宽度和对齐另按消费端 ABI 核对。
- **核资源**。按任务使用的 AIC 或 AIV 确认目标 SDK 的可用资源。适用的 Runtime 版本可用 [aclrtGetResInCurrentThread](/runtime/apis/runtime_configuration/aclrt_get_res_in_current_thread.md) 查询当前线程生效的限制，区分 stream 限额、进程限额和硬件默认值。分核使用消费端实际获配的预算。重复产表时沿用约定的有界临时空间，减少每次调用中的堆分配。
- **启动与执行错误**。分别记录提交和 stream 完成状态。若直调封装通过线程状态报告提交错误，可在提交前识别已有错误，保留首发码并按调用边界处理。[aclrtGetLastError](/runtime/apis/exception_handling/aclrt_get_last_error.md) 读取并清空线程错误，需保留原状态时用对应的 Peek 接口。异步失败在同步点检查返回码，结合 `aclGetRecentErrMsg()` 和 CANN 日志定位。
- **接入方式与架构**。独立 Kernel 直调适合验证产表与消费的 ABI。接入算子框架时，按目标 SDK 核对算子原型、算子信息库、Kernel 注册和部署。编译架构以实际产品及编译器选项为准，可先用 [GetCurNpuArch](/ops/ascendc/apis/utils_api/platform_info/platform_ascend_c/get_cur_npu_arch.md) 确认设备架构，再核对目标 SDK 的 `--npu-arch` 映射。

## 用真实消费端验证调度

1. 给表和预期写入的输出预填哨兵。先解码设备表并对照独立任务枚举，再将同一张表传给目标主算子。逐项核对主算子输出及填充区域，定位产表漏写、错误寻址和主核提前返回。按接口允许的范围纳入零长段、空 batch、全空输入和窗口边界，分别核对槽位占用与输出责任。
2. 同一算法至少覆盖两种合法分核方案。分片路径还要核对 partial 槽位归属。若消费契约允许，在受控测试中固定输入和 partial，只改变一条合法归约记录，检查变化范围和其余输出。对 Top‑K 合并应核对全局索引和有效位置，对注意力合并应同时核对 O 和 LSE。
3. 分别记录产表、主算子和端到端耗时。比较两种划分均合法的短任务、长任务，用同一计时口径覆盖同步和合并开销。

## 设备证据与边界

以下观测来自 Atlas A2 的 910B3、Arch22 和 CANN 9.3.0 weekly 20261021，各用例沿用自己的主算子和实验配置。

| 已验证场景 | 观测与边界 |
|---|---|
| SparseFlashMla 普通 BSND SWA（私有 split-S2/FD） | 在私有 `0x464401` ABI 下，仅改一条归约记录跳过首槽。头 0–7 的 O/LSE 与独立后缀参考一致，头 8–63 按位保持原输出。 |
| QuantLightningIndexerV2 | 原装主算子在五组用例中与独立 CPU Top‑16 参考对齐，共 1,296 个索引位置。非因果长 KV 用例的 5,607 个 token 分给三组，只将归约槽位数从三改为一后，三行结果均匹配首个 2,048 token 的 Top‑16。该证据覆盖指定的正有效长度、BSND Q、分页 KV 和 INT8 输入组合。 |

逐例结果、对照实验与消费端 SHA-256 见 [设备实验归档](https://gitcode.com/cann/cannbot-knowledge/issues/170)。

复现时记录目标 SDK 和消费读取路径、布局与模式、用例输入、代码或产物指纹，以及逐例参考差异。主算子接口或调度 ABI 改动后，重新核对上述消费分支和设备输出。
