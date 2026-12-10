---
type: Guide
title: causal_conv1d_update 算子 NPU 优化手册
description: SSM decode 阶段 causal conv1d state 更新算子的 NPU 亲和改写：batch 维分核 + 通道维核内循环、大块连续 load 消除 mask、align_val=16 分块转置、insert_slice/extract_slice 替代 where+masked store、width==cat_len 快速路径、DIM_BLOCK 动态选取与 UB 估算。
tags: [task.optimization, topic.tiling, topic.data_movement]
status: stable
sources:
- resource: https://gitcode.com/Ascend/triton-ascend-kernels/blob/3365d7053f6743fa4399e0ea3819c5342812b559/docs/sources/best-practices/causal_conv1d_update.md
  role: primary
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/README_zh.md
  role: constraint
created_at: '2026-11-07T02:54:58Z'
updated_at: '2026-12-09T01:52:49Z'
platforms: [a2, a3, '950']
---


# causal_conv1d_update 算子 NPU 优化手册
`causal_conv1d_update` 来自 SSM/卷积混合架构（Mamba、Jamba 等）decode 阶段的 causal conv1d state
更新与卷积计算；当前适配无循环缓冲、无投机解码（`num_accepted_tokens=None`）的常规 decode/多 token
预测场景，支持连续批处理（`conv_state_indices`）与 padding 槽位跳过。参考实现位于
triton-ascend-kernels 仓 `src/triton_ascend_kernels/conv/causal_conv1d_update.py`。
核心瓶颈：conv_state 的逐列离散 load 与逐 token 展开的标量乘累加链。GPU 写法按
`(batch, dim/BLOCK_N)` 二维分核、逐列读 conv_state、手写滑窗累加——在 Ascend NPU 上会把连续通道维
打散成低效标量搬运，且大量谓词 mask 增加控制流开销。
> 类别约束见 [linear_recurrent_constraints](../constraints/linear_recurrent_constraints.md)。
> 本卡不含算子 I/O 契约，需要配合 benchmark 定义使用；性能结论来自上游作者单环境实践，采用前按本卡平台的 benchmark 复测。


**与类别约束的关系**：本卡的「batch 维分核 + 通道维核内循环」是类别约束中「单融合 persistent kernel」哲学的子形态：同样靠核内串行循环换取连续搬运与零 mask，区别是状态在 conv_state 上滚动更新而非驻留 UB 的 [K,V] fp32 状态。

## 改写点 1：分核策略——batch 维分核 + 通道维核内循环
GPU 实现用二维 grid（`batch × dim/BLOCK_N`），program 数量多、单 program 工作量小；NPU 的 AI Core
数量少于 GPU SM，过多小程序让 launch 与调度开销占比上升。改为只在 batch 维分核：
```python
pid = tl.program_id(0)
for doffs in range(0, dim, DIM_BLOCK):
    ...
```
收益：单 program 工作量更大，贴合 NPU“少量大 program”执行模型。代价：通道维不再提供并行度，
要靠 `DIM_BLOCK` 内向量化吃满 vector core，且要求 `dim % DIM_BLOCK == 0`。
## 改写点 2：大块连续 load 消除 mask
把逐列离散读取改为一次性连续 load。`dim`、`state_len`、`seq_len`、`width` 均为 `tl.constexpr`
且约定 `dim % DIM_BLOCK == 0`，可完全去掉边界 mask：
```python
conv_state = tl.load(
    conv_state_ptr
    + conv_batch_offs * conv_batch_stride
    + doffs * state_len
    + tl.arange(0, DIM_BLOCK * state_len)
)
x = tl.load(
    x_ptr + pid * x_batch_stride + doffs * seq_len + tl.arange(0, DIM_BLOCK * seq_len)
)
weight = tl.load(weight_ptr + doffs * width + tl.arange(0, DIM_BLOCK * width))
```
关键：整块通道×时间连续读取，让 GM→UB 搬运走连续尾轴路径，同时省掉逐元素谓词计算。
## 改写点 3：按 align_val=16 分块转置
conv_state 在显存中是 `[dim, state_len]`（channel-major），卷积 reduce 需要 `[time, dim]`。
直接整矩阵转置会让数据脱离 16 元素对齐。按 `align_val=16` 分块转置：
```python
sub_align_dim: tl.constexpr = DIM_BLOCK // align_val

conv_state_T = (
    conv_state.reshape(sub_align_dim, align_val * state_len)
    .trans()
    .reshape(align_val, state_len * sub_align_dim)
    .trans()
    .reshape(state_len * DIM_BLOCK,)
)
```
本质是把 `[DIM_BLOCK, state_len]` 拆成 `[DIM_BLOCK/16, 16, state_len]`，对每个 `[16, state_len]`
小块独立转置再拼接；`align_val=16` 匹配昇腾 vector unit 单指令 16 元素的对齐宽度，转置前后数据
始终 16 对齐。约束：`DIM_BLOCK % align_val == 0`，且转置链中的 `state_len`/`seq_len`/`width`
均为编译期常量。
## 改写点 4：insert_slice/extract_slice 替代 where + masked store
先构造全零 `x_new_T`，再按连续区段拼接/切片：
```python
x_new_T = tl.full([cat_len * DIM_BLOCK], 0, x_ptr.dtype.element_ty)
# 把转置后的conv_state放到前state_len段
x_new_T = tl.insert_slice(
    x_new_T, conv_state_T,
    offsets=(0,), sizes=(state_len * DIM_BLOCK,), strides=(1,),
)
# 把转置后的x放到后seq_len段
x_new_T = tl.insert_slice(
    x_new_T, x_T,
    offsets=(state_len * DIM_BLOCK,), sizes=(seq_len * DIM_BLOCK,), strides=(1,),
)
# 从x_new_T尾部切出新的state_len段作为回写值
new_conv_state_T = tl.extract_slice(
    x_new_T, (seq_len * DIM_BLOCK,), (state_len * DIM_BLOCK,), (1,)
)
```
`insert_slice/extract_slice` 按连续区间搬运，避免 `tl.where` 的逐元素谓词选择。
## 改写点 5：width == cat_len 快速路径
当卷积窗口正好覆盖整段拼接数据（如 `state_len=3, seq_len=1, width=4` 的常见 decode 场景），
无需逐 token 循环，单次 fused multiply + reshape + reduce 出结果：
```python
cat_len: tl.constexpr = state_len + seq_len
if width == cat_len:
    result = (
        tl.sum((x_new_T.to(tl.float32) * weight_T).reshape(width, DIM_BLOCK), 0) + bias
    )
```
GPU 实现无论窗口是否铺满都走 `tl.static_range(seqlen)` 展开循环并手写滑窗；快速路径把常见情形
压缩成一次 reduce。
## 参数选取：DIM_BLOCK 动态选择
取 `dim` 的最大 2 的幂因子，再按阈值收敛：
```python
DIM_BLOCK = dim & -dim                       # dim的最大2的幂因子
DIM_BLOCK_THD = 2048 if DIM_BLOCK <= 2048 else 1024
while DIM_BLOCK > DIM_BLOCK_THD:
    DIM_BLOCK = DIM_BLOCK // 2
```
```text
dim=2048        → DIM_BLOCK=2048   (2的幂因子=2048, 阈值2048, 不折半)
dim=4096        → DIM_BLOCK=1024   (2的幂因子=4096, 阈值1024, 折半到1024)
dim=8192        → DIM_BLOCK=1024   (2的幂因子=8192, 阈值1024, 折半到1024)
dim=2048+16=2064→ DIM_BLOCK=16     (2的幂因子=16,   阈值2048, 不折半)
```
意图：`dim & -dim` 保证 `dim % DIM_BLOCK == 0` 恒成立（无尾块、零 mask）；大 `dim` 时上限收到
1024 是为控制单分块 UB 占用与转置中间态。注意 `dim` 的 2 的幂因子很小时（如 2064→16），通道维
循环次数显著增多（129 次），性能下降，需结合 benchmark 确认非 2 的幂 `dim` 的表现。
## UB 估算与溢出处置
以 `bf16`、`state_len=3`、`seq_len=1`、`width=4` 为例，单个 `doffs` 分块在 UB 中大致驻留：
```text
conv_state:       DIM_BLOCK * state_len * 2B  (load + 转置中间态)
x:                DIM_BLOCK * seq_len   * 2B
x_new_T:          cat_len   * DIM_BLOCK * 2B
weight:           DIM_BLOCK * width     * 2B
new_conv_state:   state_len * DIM_BLOCK * 2B  (回写前)
result(acc):      DIM_BLOCK * 4B              (float32累加)
```

按上表合计（`state_len=3, seq_len=1, width=4, cat_len=4`）：`DIM_BLOCK=2048` 时约 `12288+4096+16384+16384+12288+8192 = 69632B ≈ 68.0KiB`，在 910B 的 192KiB UB 内；`state_len` 每 +1 会同时放大 conv_state、x_new_T、new_conv_state 三处，约多占 `3×DIM_BLOCK×2B = 12KiB`（`DIM_BLOCK=2048` 时），按此估算新 shape 的 UB 占用。950 系列的 UB 为 256KiB，上限更宽。
遇到 `ub overflow` 的处置顺序：①调低 `DIM_BLOCK_THD` 上限强制更小分块；②检查 `x_new_T` 与
`new_conv_state_T` 能否复用同一缓冲区；③确认转置中间态没有产生意外的大临时 tensor。通用排查流程见调试指南的 UB 溢出章节（来源文档 debug_guide/ub_overflow.md）。
## 开发者检查清单
- conv_state/x/weight 读取保持大块 bulk load，通道×时间维连续，不带边界 mask；
- 分块转置保持 `align_val=16` 对齐、`DIM_BLOCK % align_val == 0`；
- state 拼接/回写用 `tl.insert_slice/extract_slice`，不退化为 `tl.where` + masked store；
- `width == cat_len` 快速路径保持命中，仅在多 token 且窗口未铺满时走逐 token 循环；
- 修改 `DIM_BLOCK` 选取逻辑后，确认 `dim % DIM_BLOCK == 0` 恒成立并同步评估 UB；
- 保持 `out = x` 的 in-place 输出与 dtype 往返语义（`x.to(conv_state.dtype)` → 计算 →
  `out.to(original_x_dtype)`）。注意 in-place 只在 `x.dtype == conv_state.dtype` 时成立：
  `.to()` 在 dtype 相同时返回 self、不同则产生副本，此时 `out` 别名的是转换副本，kernel 覆写的
  不是调用方的原 `x`，忽略返回值会继续读到旧值（如 FP32 输入 + BF16 state）。修改输出路径时
  不要破坏同 dtype 下调用方对 `x` 被覆写的预期，dtype 不同的调用方必须使用返回值。
## 失效边界
- 本手册对应的实现版本固定于来源 commit；kernel 名 `_causal_conv1d_update_kernel_no_cache_len_no_mtp`
  表明不包含 cache_len 与 MTP 路径，投机解码场景当前抛 `NotImplementedError`。
- UB 估算以 bf16 + 小 state_len 为前提；`seq_len` 增大或 `state_len` 增大时须重新评估。
- 平台范围按 Triton-Ascend README（`ae07d3d1`）的支持范围表推定（README 列 Atlas A2/A3、950PR/950DT；对应芯片 910B/910C/950），非本卡实测；性能结论来自上游作者单环境实践，采用前按本平台 benchmark 复测。
