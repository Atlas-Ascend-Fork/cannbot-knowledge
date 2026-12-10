---
type: Guide
title: chunk_scaled_dot_kkt 算子 NPU 优化手册
description: FLA chunk 算法中 beta·K·Kᵀ 算子的 NPU 改写：chunk 维单维分核收敛 B*H 串行、beta 行缩放提出 K 循环（代数等价 + float32 累加后缩放更精确）、删冗余边界 mask 依赖 make_block_ptr boundary_check + 显式 padding_option="zero" 补零、safe_exp 防门控指数上溢、beta/g 预 permute 成 [H,B,T] 连续布局。
tags: [task.optimization, topic.attention, topic.tiling]
status: stable
sources:
- resource: https://gitcode.com/Ascend/triton-ascend-kernels/blob/3365d7053f6743fa4399e0ea3819c5342812b559/docs/sources/best-practices/chunk_scaled_dot_kkt.md
  role: primary
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/README_zh.md
  role: constraint
created_at: '2026-11-07T02:54:59Z'
updated_at: '2026-12-09T01:52:49Z'
platforms: [a2, a3, '950']
---


# chunk_scaled_dot_kkt 算子 NPU 优化手册
`chunk_scaled_dot_kkt` 来自 flash-linear-attention（FLA）chunk 算法族，用于 gated delta-rule 线性
注意力（GLA/RetNet 类模型）前向中计算 `beta * K * K^T` 的逐 chunk 块；输出 `A`（`[B, T, H, BT]`）
会被 `wy_fast`/`solve_tril` 等下游 kernel 立即消费。参考实现位于 triton-ascend-kernels 仓
`src/triton_ascend_kernels/attention/fla/chunk_scaled_dot_kkt.py`。
核心瓶颈：`K @ K^T` 的逐 chunk 矩阵乘与门控衰减的逐元素指数。vLLM 基线的写法（二维分核 +
27 组 autotune + 循环内带缩放 matmul）在 NPU 上不够亲和。
> 类别约束见 [linear_recurrent_constraints](../constraints/linear_recurrent_constraints.md)。
> 本卡不含算子 I/O 契约，需要配合 benchmark 定义使用；性能结论来自上游作者单环境实践，采用前按本卡平台的 benchmark 复测。


**与类别约束的关系**：本卡的「chunk 维单维分核 + B*H 核内串行」与类别约束的「单融合 persistent kernel + 串行 t 循环」同向：都是把并行维收敛到核内。注意本卡 chunk 间无状态依赖，不需要 persistent 状态驻留。

## 改写点 1：分核——(NT, B*H) 二维并行 → (NT, 1) + 串行 B*H 循环
```python
# NPU版
i_t_i, _ = tl.program_id(0), tl.program_id(1)   # 第1维恒为0，未使用
bt_stride = B * T
for i_bh in range(B * H):
    i_b, i_h = i_bh // H, i_bh % H
    ...
# 启动：chunk_scaled_dot_kkt_fwd_kernel[(NT, 1)](...)
```
收益：program 数量从 `NT * B * H` 降到 `NT`，贴合 NPU“少量大 program”模型，降低 grid 调度与
launch 开销。代价：损失 `B*H` 维并行度——`NT` 较小（短序列、单 chunk）且 `B*H` 较大时串行循环
成为瓶颈，此时反而不如二维 grid。
## 改写点 2：beta 从 K 循环内移到循环外
利用行缩放可分配律 `beta[:, None] * (k @ k^T) == (beta[:, None] * k) @ k^T`：
```python
# NPU版：beta在循环外
for i_k in range(tl.cdiv(K, BK)):
    b_k = tl.load(p_k, boundary_check=(0, 1), padding_option="zero")
    b_A += tl.dot(b_k, tl.trans(b_k))      # 纯 k @ k^T，无缩放、无cast
b_A *= b_beta[:, None]                      # 循环外一次性缩放
```
三层收益：运算量更少（vLLM 每个 K 块做 `BT*BK` 次 beta 乘法共 `BT*K` 次；NPU 只在循环外做
`BT*BT` 次，`K > BT` 时更少）；精度更高（vLLM 的缩放在 bf16 下、累加前完成，NPU 在 float32
累加完成后缩放）；硬件亲和（`tl.dot` 两个操作数是同一个 `b_k` 仅转置，无逐元素缩放、无 dtype
cast，利于 Cube 单元高效执行）。
## 改写点 3：删掉冗余边界 mask，依赖 make_block_ptr 的 boundary_check + 显式补零
`k`/`beta`/`g`/`A` 都通过 `make_block_ptr` + `boundary_check` + `padding_option="zero"` 读取，越界元素
被置零：末尾不足 `BT` 的 chunk 里越界行的 `b_k` 为 0，`b_A` 对应行与列自然为 0。因此显式
`m_t = o_t < T` 是冗余的，只保留相对索引的因果 mask：
```python
# NPU版
o_t = tl.arange(0, BT)                       # 相对索引即可
o_t_fp32 = o_t.to(tl.float32)
...
b_A = tl.where(o_t_fp32[:, None] > o_t_fp32[None, :], b_A, 0)
```
前提：**所有**相关 load/store 都走 `make_block_ptr` 的 `boundary_check` 且**显式
`padding_option="zero"`**。固定版本（`ae07d3d1`）的 API 文档声明空 `padding_option` 的填充值是
未定义值——`boundary_check` 只做边界检查、不保证补零；`K` 不整除 `BK` 时（如 `K=96, BK=128`）
尾部 32 列以未定义值参与 `tl.dot` 归约，作用在输出行列上的因果掩码消不掉 K 维的脏贡献。上游来源
kernel 未显式指定 `padding_option`，其正确性依赖编译器的实际补零行为；新生成代码必须显式写
`padding_option="zero"`，不要沿用该省略写法。
收益：少一次 `o_t < T` 比较、少一次二维按位与，控制流更干净。
## 改写点 4：exp → safe_exp 数值稳定
门控差值 `b_g[i] - b_g[j]` 可能为正，直接 `exp` 会向上溢出。改用 `safe_exp`，把正输入钳到
`-inf`（结果为 0）：
```python
# NPU版（utils.py）
@triton.jit
def safe_exp(x):
    return tl.exp(tl.where(x <= 0, x, float("-inf")))

# kernel内
b_A *= safe_exp(b_g_diff)
```
`tl.where` 是谓词选择，直接映射到 NPU vector 指令。
## 改写点 5：beta/g 内存布局——[B,T,H] stride 访问 → 预 permute 成 [H,B,T] 连续访问
vLLM 基线直接以 `[B, T, H]` 布局访问 `beta`/`g`，沿 `T` 维的 block ptr stride 为 `H`（跨 H 采集）；
NPU 版在 host 端预先把 `beta`/`g_cumsum` 转成 `[H, B, T]` 连续布局，沿 `T` 维 stride 为 1，
搬运连续。
## 启动配置参考
完整调用形态（grid 只按 chunk 维展开，第 1 维恒为 1；`BT`/`BK` 为 constexpr 切块）：

```python
# NPU版
i_t_i, _ = tl.program_id(0), tl.program_id(1)   # 第1维恒为0，未使用
bt_stride = B * T
for i_bh in range(B * H):
    i_b, i_h = i_bh // H, i_bh % H
    ...
# 启动：chunk_scaled_dot_kkt_fwd_kernel[(NT, 1)](...)
```

kernel 侧编译配置：

```python
    ...,
    BT=BT, BK=128,
    num_warps=8, num_stages=3, multibuffer=True,
)
```

注意 `num_warps=8, num_stages=3` 与该 kernel 的实现绑定；关于 `num_stages`/`num_warps` 在 NPU 上的版本差异见 [autotune_on_npu](../../optimizations/techniques/autotune_on_npu.md)。
## 开发者检查清单
- 分核只在 chunk 维展开；`B*H` 较大且 `NT` 较小时重新评估是否该回二维 grid；
- `beta` 缩放在循环外、float32 累加完成后执行，不放进 `tl.dot` 操作数；
- 删除边界 mask 前确认所有相关访存都走 `make_block_ptr` + `boundary_check` 且显式 `padding_option="zero"`（空 `padding_option` 的填充值未定义，见改写点 3）；
- 门控指数一律用 `safe_exp`，不直接 `tl.exp(b_g_diff)`；
- `beta`/`g` 在 host 侧预 permute 成 `[H, B, T]`，kernel 内不做跨 H 的 stride 采集。
## 失效边界
- 对应实现固定于来源 commit；“串行 B*H 更优”在短序列单 chunk 场景不成立（见改写点 1 的代价）。
- 固定配置（`BK=128, num_warps=8, num_stages=3`）替代 autotune 是该算子在作者环境下的选择，
  换 shape 族后应重新标定。
- 平台范围按 Triton-Ascend README（`ae07d3d1`）的支持范围表推定（README 列 Atlas A2/A3、950PR/950DT；对应芯片 910B/910C/950），非本卡实测；性能结论来自上游作者单环境实践，采用前按本平台 benchmark 复测。
