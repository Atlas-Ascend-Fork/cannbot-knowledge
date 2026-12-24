---
type: Guide
title: Engram MXFP8：FP32 权威表与量化查表副本的更新闭环
description: 区分权威参数、MXFP8 查询数据和 scale，说明 CPU 按行量化、优化器 step 后刷新、地址稳定性以及检查点重建。
tags:
- task.implementation
- topic.precision
- topic.memory
- topic.optimizer
status: stable
sources:
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/mxfp8.py
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/ascendc.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/extensions/torchtitan/components/optimizer/optimizer.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/override/deepseek_v4_1/test_engram_ascendc.py
created_at: '2026-10-16T16:33:11Z'
updated_at: '2026-12-24T08:31:06Z'
platforms:
- '950'
---

# Engram MXFP8：FP32 权威表与量化查表副本的更新闭环

## 三类状态各司其职

本卡适用于 Ascend 950 的 `torchtitan-npu` Engram MXFP8 override，基线为提交 `8a71d8940e877cc9f2e5f4b977b4f18d48539592`。

| 数据 | 位置与格式 | 生命周期 |
| --- | --- | --- |
| 权威表和 SparseAdam 状态 | Host FP32 | 承载训练更新与恢复 |
| 查询副本 | Host E4M3 数据、E8M0 scale | 从权威表派生，注册给查询算子 |
| 本次返回的记忆向量 | NPU 反量化到 BF16 | 进入门控与后续前向 |

反向继续使用 FP32 行梯度更新权威表。量化副本不是另一套独立优化参数；公开权重采用 MXFP8 也不能单独证明训练期间采用了什么优化器或参数驻留方案。

## 量化发生在哪里

`_quantize_mxfp8_rows` 在 CPU 对选中的 FP32 行计算 block scale。当前实现每行沿列以 32 个元素分块，E4M3 最大幅度取 448。概念上，对于一个 block (x)：

\[
e=\operatorname{clamp}\left(\left\lceil\log_2\frac{\max|x|}{448}\right\rceil,-127,127\right),\quad s=2^e
\]

\[
q=\operatorname{E4M3}\left(\operatorname{clamp}(x/s,-448,448)\right),\qquad \hat{x}=q\,s
\]

实际代码还处理全零 block，并先保存 E8M0 scale，再用其还原值量化数据，使数据与实际存储的 scale 一致。E8M0 的极值/特殊编码应按实现解码，不能一概套用普通整数指数转换。

初始化时分块构建完整查询副本；每次优化器更新后，只量化本次出现于稀疏梯度中的行。CPU 量化有实际计算与内存访问开销，是否被其他计算掩盖需要测量，不能由 FP8 字节数下降推断训练吞吐必然提升。

## 刷新放在优化器生命周期中

正确的顺序是：

1. 汇总梯度并完成联合裁剪。
2. SparseAdam 更新 FP32 权威表及状态。
3. `refresh_lookup_storage(row_ids)` 读取更新后的行，原位写入量化数据和 scale。
4. 下一轮 Fetch 使用最新副本。

刷新属于优化器 step 的收尾，避免散落到模型 forward 或训练脚本。初始化、检查点载入后则需要重建相应完整副本；只处理最近命中行会让其他行保留旧值。

## 注册地址必须稳定

FP32 与 MXFP8 AscendC 路径都将 Host 存储注册到 ElasticBuffer。MXFP8 的数据和 scale 均为持久 pinned CPU tensor；更新通过原位写入完成。新建一个同形状 tensor 并重新赋给成员，不等于算子已重新注册该地址。

实现保留注册存储的强引用。Fetch 前，Python 层的 `_require_elastic_buffer` 检查实际请求数是否超出容量，并核对主数据的前两维、dtype、配置容量和数据指针。对 scale，它只检查有无和指针是否与注册时一致，未校验 shape、dtype 或 stride。

复用时应保持 scale 初始化时的 E8M0 类型和连续的 `[本地行数, embedding_dim // 32]` 布局。例如把 `[16, 8]` 的 scale 转置为 `[8, 16]` 可保留起始地址，但形状和步长已经改变。仅凭这层指针检查通过，无法确认布局正确。模型重建、重新分片或更改 dtype 时，应按初始化流程重新建立注册资源。

## 内存与检查点边界

每个表元素约需要 `4 + 4 + 4 + 1 + 1/32 = 13.03125` bytes 的常驻主表、moment、量化数据和 scale，尚未计入临时空间。MXFP8 的主要收益对象是查询副本与查询数据，不是省去 FP32 权威状态。

训练检查点保存主表和优化器状态；量化查询副本在恢复后重建。HF 导入的 MXFP8 权重先按格式反量化为主表，不能把查询副本直接当作完整训练状态，详见[并行与检查点](parallelism_and_checkpoint.md)。

## 验证方式

`test_mxfp8_override_refreshes_derived_storage` 覆盖查询副本刷新语义。额外检查应包括：更新前后注册地址不变；未命中行数据不变；命中行与重新量化后的参考一致；保存恢复后首次查询反映已恢复参数。

量化查询与 FP32 查询本身存在差异。因此编译一致性应比较“MXFP8 eager 对 MXFP8 compiled”，后端量化精度再单独比较“FP32 对 MXFP8”，见[对照方法](../../runbooks/precision/engram_backend_comparison.md)。
