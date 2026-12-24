---
type: Guide
title: Engram CPU SparseAdam：梯度归并、全局裁剪与容器兼容
description: 说明 Host 表如何积累稀疏梯度、同步副本并参与全局裁剪，以及 SparseAdam 与 CPU offload、virtual optimizer、Trainer
  扩展的组合边界。
tags:
- task.implementation
- topic.optimizer
- topic.parallelism
- topic.memory
status: stable
sources:
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/extensions/torchtitan/components/optimizer/optimizer.py
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/host.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/common/optimizer.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/extensions/components/gradient_clipping.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/models/deepseek_v4_1/test_engram_host.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/extensions/cpu_offload/runtime.py
created_at: '2026-10-16T16:33:11Z'
updated_at: '2026-12-24T07:12:59Z'
platforms:
- '950'
---

# Engram CPU SparseAdam：梯度归并、全局裁剪与容器兼容

## 适用条件

以 `torchtitan-npu` 提交 `8a71d8940e877cc9f2e5f4b977b4f18d48539592` 的 Ascend 950 Engram Host 路径为准。表参数和 SparseAdam 更新在 CPU，主干与门控走其原有稠密优化器。此卡不把 SparseAdam 描述成模型发布方的官方训练优化器。

## 稀疏梯度的生命周期

`HostEngramTable.accumulate_sparse_gradient` 接收本 rank 拥有的局部行 ID 与 FP32 行梯度，在 CPU 保存 coalesced COO。重复 ID 和多个 microbatch 的梯度都要合并；不能在每次反向结束就更新表，否则改变梯度累积语义。

`HostSparseOptimizersContainer` 在优化器 step 前调用 `prepare_sparse_optimizer_step`，把已经归并、裁剪的待更新梯度挂到表参数 `.grad`。随后调用父类 step，刷新派生查询存储，并结束本步累积。`zero_grad` 同时清理普通梯度和专用待更新梯度。

SparseAdam 使用稀疏梯度选择更新行，但 moment 状态仍按完整本地表分配。不要由“稀疏优化器”推断 Host 内存只随命中行数增长；容量估算见[整体设计](../../concepts/modules/engram_host_table.md)。

## 表副本先同步，再做全局裁剪

分片组中的 rank 持有不同的行，副本组中的 rank 持有相同的行，这两类通信不能混用。副本归并按确定顺序收集 ID 与梯度并合并；某个 rank 没有本地梯度时仍须参加该步集合通信，避免其他 rank 等待。

在 loss 已正确归一化的前提下，令 `N_d` 为裁剪前的稠密梯度范数，`N_s` 为归并副本后按行分片统计的稀疏梯度范数，`C` 为裁剪阈值。每个分片只统计一次。实现取 `ε = 1e-6`。

\[
N=\sqrt{N_d^2+N_s^2},\quad
c_d=\min\left(1,\frac{C}{N_d+\epsilon}\right),\quad
c=\min\left(1,\frac{C}{N+\epsilon}\right)
\]

`clip_grad_norm_with_host_sparse_tables` 先调用上游稠密裁剪，再归并表副本并计算联合范数。两侧最终都要缩放到原梯度的 `c` 倍，具体操作取决于各自已经应用的系数。

| 梯度 | 上游已应用或暂存的系数 | 计算联合范数后的操作 |
| --- | --- | --- |
| 稠密参数 | `c_d` | 仅补乘 `c / c_d`。启用 CPU offload 且已有待消费的裁剪状态时，`_clip_channel.rescale_pending(correction)` 记录这一修正。没有待处理状态时直接修正稠密梯度。 |
| Host 稀疏表 | `1` | 用 `table.scale_pending_sparse_grad(c)` 一次性乘 `c`。稀疏梯度不经过 `_clip_channel`。 |

以 `test_trainer_clip_owns_only_its_tables` 为例，稠密梯度为 3，稀疏梯度为 4，阈值为 1。忽略 ε，联合范数为 5，`c_d ≈ 1/3`，`c ≈ 0.2`。稠密侧先从 3 缩到 1，再补乘 0.6，稀疏侧直接计算 `4 × 0.2 = 0.8`。最终联合范数约为 1。

此适配只处理 2-norm，并在更新前检查非有限值。接入其他 norm 或改变 loss 缩放方式，应重新推导归并与裁剪，不能沿用一个未验证的 world-size 除数。

## 与 CPU offload 和 virtual optimizer 组合

| 组件 | 所负责的参数/数据 | Engram 接入点 |
| --- | --- | --- |
| 稠密 CPU offload / swap | 主干的参数、梯度和状态搬运，具体策略由该容器决定 | 保留父类的缓存和更新流程 |
| CPU SparseAdam | CPU 常驻 Engram 主表与 moment 状态 | 单独选择原生 SparseAdam factory，不套用稠密优化器的 NPU 更新策略 |
| virtual optimizer | 原有容器组合能力 | 用组合子类接入 Host sparse 生命周期，保留原能力 |
| 统一梯度裁剪 | 稠密梯度及 Host 待更新梯度 | 稠密侧补乘 `c / c_d`，Host 稀疏侧直接乘 `c` |

保留 virtual override 和稠密优化器原有的 offload 流程，单独接入稀疏组。上游若已将稠密梯度缓存在 NPU，仅修改 CPU 上的 `.grad` 可能无法影响优化器实际消费的数据。

## 保留 Trainer 的上游行为

复制一份 `train_step` 容易漏掉父类能力。当前 `GradientClippingTrainer` 位于 `TrainerEx` 之后，通过 `super().train_step` 保留父类流程，只为该入口替换裁剪调用所使用的局部适配对象。

这种做法仍依赖父类 train_step 的调用结构，因此实现会检查预期的符号；TorchTitan 升级后应复核该契约与 MRO。不能把“使用 super”理解成自动兼容所有未来重构，也不应采用进程级替换来影响无关模型。

## 最小验证集合

参照 `test_engram_host.py`：检查稀疏行累积、全局裁剪、非有限值拒绝、状态保存恢复，以及父类训练上下文仍被执行。CPU 测试覆盖容器语义；真实 NPU offload 的搬运与流依赖需要设备测试。

一次完整回归应看到：未命中行保持不变；命中行和 moment 状态按预期更新；连续训练与保存恢复后的下一步一致；启用稠密 offload 后相同联合裁剪系数仍作用于实际更新梯度。
