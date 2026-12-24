---
type: Runbook
title: Engram 后端与编译精度对照：从行 ID 到优化器更新
description: 给出 Torch、FP32/MXFP8 AscendC、eager/compiled 的分层对照方法，区分误差来源、训练闭环证据和性能证据。
tags:
- task.testing
- topic.precision
- topic.compilation
status: stable
sources:
- resource: https://gitcode.com/cann/torchtitan-npu/merge_requests/1038
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/models/deepseek_v4_1/test_engram.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/override/deepseek_v4_1/test_engram_ascendc.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/mxfp8.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/host.py
created_at: '2026-10-16T16:33:12Z'
updated_at: '2026-12-24T07:12:59Z'
platforms:
- '950'
---

# Engram 后端与编译精度对照：从行 ID 到优化器更新

## 何时使用

Ascend 950 上切换 Torch/AscendC 查表、FP32/MXFP8 或启用 `torch.compile` 后，需要判断差异来自哈希、量化、编译还是稀疏更新。当前实现以 `torchtitan-npu` 提交 `8a71d8940e877cc9f2e5f4b977b4f18d48539592` 为准。下文的设备实验来自 PR !1038，结果仅适用于当时的代码与配置。

## 一次只改变一个因素

| 对照 | 主要回答的问题 |
| --- | --- |
| eager 重复运行 | 输入、初始化及执行本身是否可重复 |
| Torch FP32 对 AscendC FP32 | 查询路由、重复行归并和融合后端语义是否一致 |
| FP32 对 MXFP8 eager | 查询量化引入了多少数值变化 |
| 同一后端 eager 对 aot_eager | 捕获与 autograd 接入是否保留训练语义 |
| 同一后端 eager 对 Inductor | 编译生成的执行是否处于可接受误差内 |

对照使用同一权重快照、输入、positions、token 映射、并行布局和优化器设置。只设相同 seed 还不够，尤其改变分片数时，各 rank 初始化过程可能生成不同的全局表。

## 逐层比较，定位第一个分歧

1. **行 ID 与边界。** ID、请求归属、packed/CP 边界应精确一致。这一层不存在浮点容差。
2. **查表结果。** FP32 后端检查顺序和重复 ID；MXFP8 同时对照数据、scale 与反量化后的值。
3. **门控输出与梯度。** 先固定输入表值，避免把量化与门控计算顺序混在一起。
4. **稀疏梯度。** 先按 ID 排序/合并，再比较行集合与梯度值；稀疏存储次序不同不代表数值错误。
5. **训练闭环。** 比较命中行、moment 状态、step 计数及 MXFP8 副本刷新，覆盖梯度累积与激活重算。

CPU fake 后端可验证 custom op 的形状和反向状态变化；真实多卡 Fetch/FetchGrad、资源生命周期和通信数值必须用设备测试。一个独立 Engram 测试通过，也不能替代 Attention 等整网模块的验证。

## 浮点误差与摘要的含义

报告至少包含误差计算所用 dtype、有限值检查、绝对误差、相对误差和相似度；对于近零参考值，相对误差需要明确分母下限。零向量的余弦相似度不宜直接作为有效判据。

容差应根据基线精度、算子计算路径和训练稳定性预先约定。FP32/MXFP8 切换含量化误差；同一后端的编译可能改变浮点运算顺序。哈希摘要不同只说明字节不完全相同，不直接证明精度不可接受；摘要相同则可作为该张量字节一致的证据。

## 公开案例：20 步与首步数值分别证明什么

[PR !1038](https://gitcode.com/cann/torchtitan-npu/merge_requests/1038) 记录了 Ascend 950 四卡、序列长度 4096、Full AC 下的独立 Engram 对照：

- MXFP8 + aot_eager 连续 20 步的输出、梯度和更新状态摘要与 eager 一致。
- FP32/MXFP8 + Inductor 各完成 20 步，重复 eager 基线一致，而 compiled 与 eager 出现字节差异。
- 对首步实际 tensor 进行数值比较：输出 mean absolute error 分别约为 `1.24e-10` 与 `7.61e-12`；梯度 mean absolute error 不超过 `1.304e-12`，稀疏行 ID 一致且结果有限。

这里的逐元素误差统计覆盖首步；其余步骤的完成状态和摘要不等于已计算全部 20 步误差。该材料支持独立模块的训练闭环和首步数值结论，不证明整网收敛或性能提升。本知识贡献引用已有公开实验，没有重新执行这批设备测试。

## 将精度检查与性能测量分开

保存 tensor、`.item()`、D2H 检查以及全卡同步会影响执行时序。先通过数值验证，再用尽量少的观测测稳态耗时，并记录 warmup、测量区间和运行波动。

预取/多流是否有效应看端到端 step 耗时与关键路径；时间线上 Fetch 和其他任务相交只能作为辅助证据。无需限定它必须与某一类 MatMul 相交，也不能把局部重叠直接换算成整网收益。

若结果尚有分歧，优先停在第一处不同的 ID、值或状态，按[Fetch 故障隔离](../runtime/engram_fetch_failure_isolation.md)确认实际后端和版本，再交给对应模块维护者处理。
