---
title: A3 迁 950 先定改写层级：L2 触发重写，L3 看 SIMT 条件，L1 是默认，L4 是前置信号
summary: 动手移植 A3 到 950 的算子前按自上而下互斥的顺序定层级：性能关键路径、复杂量化 Cast 链、溢出模式控制或 950 新 dtype 任一命中按 L2 用 RegBase 全量重写；散写、索引简单、无需 UB 中转、数据量大四条全满足按 L3 加 SIMT kernel；都不中走 L1 基础适配；tiling 要按 RegBase 平台分流或 UB 放不下 40KB SIMT DCache 时先按 L4 出方案。
use_when:
  - 评估一个 A3 算子迁到 950 要改多少东西，不确定是复制微调还是整体重写
  - 算子是 RMSNorm、RoPE、Softmax、Attention 这类性能关键路径，或含 FP32 到 FP8/HiFloat8/INT8 的量化 Cast 链
  - kernel 的主体是按索引的 GM 散写或 Gather，索引逻辑简单且数据量大
  - tiling 侧需要知道当前是不是 RegBase 平台才能算 UB 预算
platforms: [a3, 950]
exec_model: [regbase, simt]
scope: [host, kernel]
tags: [domain/migration, mechanism/api-difference, mechanism/ub-capacity, technique/guard-check, api/RegTensor, api/MaskReg, api/IsRegbaseSocVersion]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_143_migration_tier_decision_tree.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ol_149_arch22_arch35_220x_351x_hardware_delta_reference_s.md
---

# A3 迁 950 先定改写层级：L2 触发重写，L3 看 SIMT 条件，L1 是默认，L4 是前置信号

## 适用条件

- 评估一个 A3（arch22）算子移植到 Ascend 950（Ascend950PR，arch35）的改动范围。层级在 Ascend950PR、CANN 9.0.0 上使用并验证。
- 层级自上而下评估、互斥：先判 L2，再判 L3，都不命中落到 L1；L4 是动手前的方案升级信号。
- 判错了层级的代价是后期才暴露结构性不匹配：按 L1 做完发现核心计算必须重写，或 UB 预算根本放不下。
- 不覆盖同一源码要同时兼容多架构的工程（那属于按架构子目录隔离的问题）。

## 要点

**按顺序过一遍触发条件。** 判别依据全部可以在读代码阶段完成：

| 层级 | 触发条件（L2 任一命中；L3 全部满足；都不中为 L1） | 改动范围 |
| --- | --- | --- |
| L2：RegBase 重写 | 性能关键路径算子（RMSNorm、RoPE、Softmax、Attention）；同一 kernel 内有 FP32 到 FP8/HiFloat8/INT8 的复杂量化 Cast 链；需要溢出模式控制（RMSNorm、Softmax）；用到 950 新 dtype（FP8/HiFloat8 的 Cast 离不开 MicroAPI CastTrait） | `_def.cpp`、`_apt.cpp`、`arch35/`、`CMakeLists.txt`、`config/`，核心计算路径全部用 `__VEC_SCOPE__` + `RegTensor` + `MaskReg` 重写 |
| L3：SIMT 改写 | 不属 L2，且同时满足：有 Scatter/Gather 这类按索引的 GM 读写；索引逻辑简单（无嵌套计算）；不需要经 UB 中转；线程并行度高（数据量远大于 2048 元素） | L1 基线之上，在 `arch35/` 新增 SIMT kernel 文件，用 `__NPU_ARCH__ == 3510` 门控，`__simt_vf__` + `LAUNCH_BOUND(2048)` + Simt 线程接口 |
| L1：基础适配（默认） | 以上都不命中 | `_def.cpp` 独立配置、`_apt.cpp` 入口、`arch35/` 拷贝并去掉 BF16 条件编译、`config/ascend950/` 的 binary.json 与 simplified_key.ini |
| L4：先升级方案 | tiling 需要 `IsRegbaseSocVersion()` 分流决策；或现有 UB 预算放不下 SIMT 要求的 40KB DCache 预留 | 超出机械移植范围，先做方案设计再动手 |

**判别时注意两点。** L2 的量化触发看的是 Cast 链复杂度，单个 Cast 不算；L3 的四个条件缺一不可，索引复杂或需要 UB 中转的散写不适用 SIMT。判定基于对 kernel 源码的检索（`Cast<` 的目标类型、Gather/Scatter 调用、数据规模），可以在写代码之前完成。

**L4 的两个信号在动手前就会暴露。** tiling 里如果要按"当前是不是 RegBase 平台"扣减 UB（950 的 SIMT DCache 复用 UB，必须预留 40KB），或算子的 UB 驻留量本来就接近上限，先按 L4 处理：把 tiling 分流、UB 预算、可能的流式切分设计清楚，再回到对应层级实施。

**层级决定后续读什么。** 定为 L1/L2 的算子按迁移实施清单逐项改（host 配置、kernel 重写要点见关联卡片）；L3 按 SIMT 编写要点新写 kernel；L4 先出方案。层级定错最常见的形态是把该 L2 的算子按 L1 拷贝适配，跑通功能后发现性能差一个量级，再整体返工。

## 验证与边界

- 分级标准与触发条件表来自在 Ascend950PR、CANN 9.0.0 上验证过的迁移分级决策树；判别伪代码在 L4 分支处不完整，L4 的判别以两条触发信号的文字描述为准。
- 数据量远大于 2048 元素是 SIMT 并行的经验门槛，来源未给出边界附近的实测数据。
- L2 的核心计算全量重写成本高；性能要求不高的算子即使命中 L2 触发条件，也可以先用高阶 API 跨架构兼容的事实走 L1（vendor 原语跨架构正确，只是比 RegBase 重写慢，实测有算子只有 0.38 倍性能）。
- 本卡只定层级与改动范围，具体怎么改见关联卡片。

## 来源与关联

- 来源：ol_143_migration_tier_decision_tree.md（`ops/ascendc/optimizations/`），支持四级触发条件、互斥评估顺序与各级改动范围；ol_149_arch22_arch35_220x_351x_hardware_delta_reference_s.md（`ops/ascendc/runbooks/compilation/`），支持"L2 命中但性能要求不高时可用高阶 API 走 L1"的兼容性依据与 0.38 倍实测注。
- L1 与 L2 的具体实施（host 配置、UB 预留、RegBase 重写、FP32 转 INT8 链）见[迁 950 的 L1/L2 重写清单](regbase-port-rewrite-checklist.md)。
- RegTensor 驻留计算链的写法见[中间结果驻留 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
- SIMD 与 SIMT 的选型辨析见[SIMD 与 SIMT 选型](../../implementation/compute/simd-vs-simt-selection.md)。
- 先算 UB 驻留量再定移植方式的可行性问题见 [A3 到 A5 移植先判 UB 驻留量](diff-a3-950-ub-porting.md)。
