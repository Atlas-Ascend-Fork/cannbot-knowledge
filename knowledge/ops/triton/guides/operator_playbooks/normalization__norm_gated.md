---
type: Guide
title: norm_gated 算子 NPU 优化手册
description: 带门控的 Group 归一化算子的四种写法：grp_block_id 核内循环替代 grid 展开、reshape 成规则 group 视图再做按轴 reduce、一次遍历同步产出输出与 Mean/Rstd、同一 kernel 用编译期分支覆盖 gate-before/after-norm 两种语义。
tags: [task.implementation, topic.compute.normalization, topic.tiling]
status: stable
sources:
- resource: https://gitcode.com/Ascend/triton-ascend-kernels/blob/3365d7053f6743fa4399e0ea3819c5342812b559/docs/sources/best-practices/norm_gated.md
  role: primary
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/README_zh.md
  role: constraint
created_at: '2026-11-07T02:55:01Z'
updated_at: '2026-12-08T06:48:00Z'
platforms: [a2, a3, '950']
---


# norm_gated 算子 NPU 优化手册
`norm_gated` 是带门控的 Group 归一化算子（输入可选带 `z` 门控，门控可发生在归一化前或后）。
参考实现位于 triton-ascend-kernels 仓 `src/triton_ascend_kernels/norm/norm_gated.py`。
本手册提炼其四种已被验证的 NPU 写法。
> 类别约束见 [normalization_constraints](../constraints/normalization_constraints.md)。
> 本卡不含算子 I/O 契约，需要配合 benchmark 定义使用；性能结论来自上游作者单环境实践，采用前按本卡平台的 benchmark 复测。


**与类别约束的关系**：本卡的 reshape 成规则 group 视图再按轴 reduce，正是类别约束要求的归一化写法。

> **版本边界**：[normalization_constraints](../constraints/normalization_constraints.md) 在 Ascend 9.0.0.beta1 上禁用 `tl.reshape`（该版本有正确性 bug，且 shape 参数不能是 `tl.constexpr`），要求走标量 load 路径（L1.3/N3）。本卡的 reshape 写法来自上游实现，只在 reshape 缺陷修复后的版本使用；仍在 9.0.0.beta1 上时按约束卡改写。

## 写法 1：`grp_block_id` 循环——用 kernel 内部分块替代更大的 grid 展开
不把每个 group block 展开成独立 program，而是在 program 内部保留一层循环：
```python
for grp_block_id in range(0, iter_per_row):
    col_off = grp_block_id * BLOCK_N * group_size + tl.arange(
        0, BLOCK_N * group_size
    )
```
要点：grid 只按 `num_progs` 展开（`grid = (num_progs,)`）；每个 program 内部循环分批处理一行上的
多个 group block；每轮只处理 `BLOCK_N * group_size` 列。这样同时解决两个问题：**控制 grid 规模**
（不把 `ngroups` 继续展开到 grid，避免 program 数量过多）与**控制单次 block 大小**（不一次处理
整行所有 group，避免单次列块过大的 UB 压力）。
## 写法 2：group reshape——把 group 归一化变成规则的按轴 reduce
读取一块输入后先重排：
```python
x = x.reshape(BLOCK_M * BLOCK_N, group_size)
```
随后沿 `group_size` 维直接做统计：
```python
mean = tl.sum(x, axis=1) / group_size
var = tl.sum(xbar * xbar, axis=1) / group_size
```
意义：把 group 边界通过 reshape 固定下来，每个 group 的统计计算统一成按轴 reduce，避免在复杂
二维索引形态下做 scattered reduce；LayerNorm 与 RMSNorm 路径可共用同一套主体流程。
## 写法 3：统计量同步落盘——一次遍历同时产出输出和 Mean/Rstd
在同一次遍历中不只计算输出 `Y`，还同步写出统计量：
```python
tl.store(
    Mean + rstd_offsets,
    mean.reshape(BLOCK_M, BLOCK_N),
    mask=rstd_mask,
)
```
入口函数提前为结果分配空间：
```python
mean = (
    torch.empty((num_norm_blk,), dtype=torch.float32, device=x.device)
    if not is_rms_norm
    else None
)
rstd = torch.empty((num_norm_blk,), dtype=torch.float32, device=x.device)
```
好处：输入只按当前 tile 读取一次；统计量和输出共享同一轮计算；LayerNorm 与 RMSNorm 通过是否
保留 `mean` 做差异化裁剪。不要“先算输出、之后再单独补统计量”——那会重复读取和重复计算。
## 写法 4：gated 融合位置——同一 kernel 覆盖 gate-before-norm 与 gate-after-norm
两个分支的差别不在“是否做 gate”，而在 gate 参与输入数据流还是输出数据流。前者影响统计量计算，
后者只影响最终输出。用编译期分支在同一 kernel 中保留两个插入点：
```python
if HAS_Z and not NORM_BEFORE_GATE:
    z = tl.load(Z_base, mask=tot_mask, other=0.0).to(tl.float32)
    x *= z * tl.sigmoid(z)
```
```python
if HAS_Z and NORM_BEFORE_GATE:
    z = tl.load(Z_base, mask=tot_mask, other=0.0).to(tl.float32)
    y *= z * tl.sigmoid(z)
```
要点：不为两种语义拆两套 kernel（主体逻辑会大量重复）；不需要的路径在编译期被裁掉
（`HAS_Z`/`NORM_BEFORE_GATE` 是编译期常量）。
## 开发者检查清单
- group block 不全部展开到 grid，kernel 内循环分块，grid 只按 `num_progs` 展开；
- group 统计前先 reshape 成 `[BLOCK_M * BLOCK_N, group_size]` 规则视图再做按轴 reduce；
- Mean/Rstd 与输出在同一次遍历中落盘，不二次读取输入；
- gate 的两种位置用编译期分支共存于同一 kernel，不拆两套主体流程。
## 失效边界
- 四种写法是该算子当前实现的总结，迁移到其他 group 归一化变体时先确认 group 语义一致。
- 平台范围按 Triton-Ascend README（`ae07d3d1`）的支持范围表推定（README 列 Atlas A2/A3、950PR/950DT；对应芯片 910B/910C/950），非本卡实测；性能结论来自上游作者单环境实践，采用前按本平台 benchmark 复测。
