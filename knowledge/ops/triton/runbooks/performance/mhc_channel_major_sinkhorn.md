---
type: Runbook
title: mHC coefficients 的通道主序 Sinkhorn 归约
description: mHC 投影按通道写出数据时，比较固定 4×4 Sinkhorn 后处理的两种归约布局。
tags: [task.optimization, topic.data_movement.layout_transform]
status: stable
sources:
- resource: https://github.com/XPU-Forces/mojo_opset/blob/7b980dde211210c89682278536ba977cfd3c6c55/mojo_opset/kernels/npu_a2_triton/mhc_coefficients.py
  role: primary
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/171
  role: evidence
created_at: '2026-12-08T13:06:21Z'
updated_at: '2026-12-09T07:51:18Z'
platforms: ['a2']
---

# mHC coefficients 的通道主序 Sinkhorn 归约

## 任务特征

A2 mHC coefficients 的投影生产者按通道写出 24 个投影值，其中通道 0–7 供 pre/post 使用，通道 8–23 组成 Sinkhorn 矩阵，同一通道的 token 连续。后处理为每个 token 执行固定 4×4 的 Sinkhorn，最后返回 token 在前的矩阵。先核对生产者写出的 stride 和后处理的热指令。若投影已按 token 连续，构造 16 份独立向量并在输出时多级 interleave 会引入额外布局操作。

## 固定生产者，改写后处理

保持权重打包、投影和宿主调用一致。按原顺序加载投影高位及补偿平面，在 UB 中以 `[4,4,BM]` 组织矩阵，BM 沿连续 token 轴。沿两个长度为 4 的轴完成归一化，最终写回时才变换到 `[BM,4,4]`。下段给出轴顺序；初始 softmax、首次归一化和 epsilon 的具体表达需与算子参考一致。

```python
@triton.jit
def _normalize(matrix, axis: tl.constexpr, eps):
    total = tl.sum(matrix, axis=axis, keep_dims=True)
    return matrix * (1.0 / (total + eps))


@triton.jit
def _sinkhorn(matrix, eps):
    weights = tl.exp(matrix - tl.max(matrix, axis=1, keep_dims=True))
    matrix = weights * (1.0 / tl.sum(weights, axis=1, keep_dims=True)) + eps
    matrix = _normalize(matrix, 0, eps)
    for _ in range(19):
        matrix = _normalize(matrix, 1, eps)
        matrix = _normalize(matrix, 0, eps)
    return matrix
```

比较 pre、post、comb 三路 FP32 输出。做单独的系数段微基准，再用同一生产者测完整前向。一次显式转置的代价是否合算，取决于上游布局与下游的真实读取顺序。

## 实测观测与反例

| 窗口 | 完整前向 | 需要保留的边界 |
| --- | --- | --- |
| 首次 103 例 | 总时延降低 14.79%，102 例加快 | T=65、H=4096 的 BF16 例整算子变慢，系数段仍加快 |
| 独立复测 103 例 | 总和 13.135→10.802 ms，降 17.76%，103 例加快 | 两个窗口分别计算，未将样本拼接 |
| 另一种单 launch 布局，六例 | 12.965→29.910 ms | 临时抽取分散的 token 向量增大代价，生产者布局不同 |

103 例覆盖 57 个 BF16、46 个 FP16，token 数 1–16384。张量版同时改变了补偿平面的读取表达；这组整算子收益包含整个后处理改写。若已有布局要求先搬大量数据才能组织连续通道，应把转换包含在前向计时中。

## 验证信号

- （来源平台：Ascend 910B3；证据等级：artifact_verified）M63 父版与通道主序候选分别通过 107/107 个正式精度用例，均以 NPU 上的 Torch 输出为参考。第二个完整窗口中，最长 BF16 例的系数段由 101.362 降至 54.041 µs。[条目 18：两组逐例时延与精度记录](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324183)
- （来源平台：Ascend 910B3；证据等级：tool_observed）本次用两组带尾 token 的形状比较三个输出，最大绝对差低于 9e−8。对新的矩阵阶数、迭代数或生产者 stride，需重新检查精度及时间。
