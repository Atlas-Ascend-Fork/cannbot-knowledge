---
type: Guide
title: decoder_mha_attention 算子 NPU 优化手册
description: decode 阶段 MHA（page size=1）算子的优化重点在 KV cache 读取：BLOCK_N 与 UB 容量估算及溢出处置顺序、index_select_simd 的“外层离散尾轴连续”使用约束、stage1/stage2 分核与 num_kv_splits 按 batch/head/seq 动态选择的经验公式。
tags: [task.optimization, topic.attention, topic.memory]
status: stable
sources:
- resource: https://gitcode.com/Ascend/triton-ascend-kernels/blob/3365d7053f6743fa4399e0ea3819c5342812b559/docs/sources/best-practices/decoder_mha_attention.md
  role: primary
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/README_zh.md
  role: constraint
created_at: '2026-11-07T02:55:00Z'
updated_at: '2026-11-07T02:55:00Z'
platforms: [a2, a3, '950']
---


# decoder_mha_attention 算子 NPU 优化手册
`decoder_mha_attention` 是 decode 阶段的 memory-efficient attention 实现，当前适配 page size = 1
的 MHA 场景，对外接口为 `decode_attention_fwd`。参考实现位于 triton-ascend-kernels 仓
`src/triton_ascend_kernels/attention/decoder_mha_attention.py`。
优化重点不是普通矩阵乘本身，而是**如何高效读取 KV cache**：KV 读取方式不合适时，很容易出现
并行度不足、搬运效率低、stage2 开销过大等问题。整体分两阶段：stage1 按 `(batch, head, split)`
并行处理各自的 KV 段，stage2 合并多个 split 的局部结果。
> 类别约束见 [attention_constraints](../constraints/attention_constraints.md)。
> 本卡不含算子 I/O 契约，需要配合 benchmark 定义使用；性能结论来自上游作者单环境实践，采用前按本卡平台的 benchmark 复测。


**与类别约束的关系**：本卡的 stage1/stage2 split 归约属于类别约束允许的 decode 形态；KV 读取保持「外层离散、尾轴连续」。

## 优化点 1：BLOCK_N 与 UB 容量
当前 `_decode_att_m_fwd` 中 `BLOCK_N = 64`。以 `bf16`、`Lk = Lv = 128` 为例，单次 KV tile 大致需要：
```text
K tile: BLOCK_N * BLOCK_DMODEL * 2B
V tile: BLOCK_N * BLOCK_DV * 2B
qk/p:   BLOCK_N * 4B
acc:    BLOCK_DV * 4B
```
`BLOCK_N = 64` 在 `D = 128` 场景下通常稳妥；扩展到 `D = 256`/`512` 时优先评估 UB 压力。
遇到 `ub overflow` 的处置顺序：
1. 将 `BLOCK_N` 从 64 降到 32；
2. 保持 `BLOCK_N` 不变，把 `BLOCK_DMODEL` 或 `BLOCK_DV` 拆成多段处理，避免同时驻留过大 K/V tile；
3. 检查是否新增了额外二维临时 tensor（尤其是 `[BLOCK_N, BLOCK_D]` 形状的中间结果）。
`BLOCK_N` 过小会增加循环次数和 `index_select` 调用次数，过大则降低 UB 可容纳度并影响多缓冲效果；
每次只改一个参数再观察变化。
## 优化点 2：`index_select_simd` 使用约束
`index_select_simd` 适合“外层离散、尾轴连续”的读取。要让它稳定生效，需保持：
- `K_Buffer` 和 `V_Buffer` 的最后一维是连续 head dim；
- `indices` 为一维 int 索引，表示展平后的 `token * head_num + head`；
- `src_shape` 使用展平二维形态 `(total_tokens * head_num, head_dim)`；
- `read_shape=(-1, BLOCK_DMODEL)` 或 `(-1, BLOCK_DV)`，第 0 维由 index 决定，第 1 维连续读取。
不建议回退到如下写法：
```python
tl.load(K_Buffer + kv_loc[:, None] * stride_token + cur_head * stride_head + offs_d[None, :])
```
这类写法在 NPU 上容易把连续尾轴的收益打散；除非目标后端已能自动把该模式识别成高效
index select，否则应保留“展平 + `index_select_simd`”的实现。
## 优化点 3：分核与 split 数量
```python
grid = (batch, head_num, max_kv_splits)
```
```python
grid = (batch, head_num)
```
（前者为 stage1，后者为 stage2。）调参经验：
- 小 batch、小 head、长 seq：适当增大 `num_kv_splits`，让 stage1 并行度覆盖更多 vector core；
- 大 batch 或多 head：降低 `num_kv_splits`，减少 stage2 开销和中间 buffer 写回；
- 短 seq：若 `num_kv_splits == 1` 已满足并行度，可加 fast path，stage1 直接写最终 `o`，跳过 stage2。
建议在 Python 封装层按 `batch`、`head_num`、`seq_len` 和设备 vector core 数动态选择
`num_kv_splits`，而不是所有 case 固定同一个 split 数。一个简单起点：
```python
base_tasks = batch * head_num
target_tasks = num_vectorcore
num_kv_splits = max(1, min(max_kv_splits, triton.cdiv(target_tasks, base_tasks)))
```
## 开发者检查清单
- `BLOCK_N` 调整后，是否同步评估了 UB 压力；
- 是否仍保持“第 0 维离散、最后一维连续”的 KV 读取模式；
- `num_kv_splits` 是否真的补足了并行度，而不是只增加了 stage2 开销。
## 失效边界
- 当前适配 page size = 1 的 MHA decode 场景；paged/大 page 场景需另行评估。
- UB 估算以 bf16、`Lk = Lv = 128` 为前提；head dim 变化时重新计算。
- 平台范围按 Triton-Ascend README（`ae07d3d1`）的支持范围表推定（README 列 Atlas A2/A3、950PR/950DT；对应芯片 910B/910C/950），非本卡实测；性能结论来自上游作者单环境实践，采用前按本平台 benchmark 复测。
