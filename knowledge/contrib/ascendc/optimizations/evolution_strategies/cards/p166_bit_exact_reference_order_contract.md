---
type: Optimization
title: 'P166: 位级精确参考序契约（在严格逐元素 gate 下，按参考的算子顺序与精度复现）'
description: 当正确性门槛是逐元素 MARE 而不是全局 MERE 时，“数值更优”的改写会被近零元素放大成失败；本策略把参考实现的 DAG 顺序、归约树和分段精度当成硬约束逐条复现——fp32 全 K、scale 后置、面板 fp32、dterm 交给 torch 自身归约。
tags:
- task.optimization
- topic.attention
- topic.compute.composite
- topic.optimizer
status: draft
sources:
- resource: https://gitcode.com/sijiaali/cannbot-knowledge/merge_requests/2
  role: evidence
created_at: '2026-11-25T00:00:00Z'
updated_at: '2026-11-26T01:48:34Z'
platforms:
- a2
---

# P166: 位级精确参考序契约（在严格逐元素 gate 下，按参考的算子顺序与精度复现）

## 核心思想

同一个数学式在浮点下有无数种等价实现，但**逐元素 MARE gate 对近零元素极其敏感**：`|cand-ref| / |ref|` 在 `ref≈0` 处会把 1–2 ulp 的差异放大成任意大。因此“用更好的归约树/更低精度的面板/分块 K”这类常规优化，在 MARE gate 下会直接失败。

以 attention backward 为例，参考 DAG 是：

```python
Scores = q_f @ k_f^T * scale                    # fp32 全 K
P      = exp(Scores - lse)                      # fp32
dV     = P^T @ dO_f
dP     = dO_f @ v_f^T
Dterm  = (dO_f * O_f).sum(dim=-1)               # torch 的行归约序
G      = P * (dP - Dterm)
dQ     = (G @ k_f) * scale                      # scale 在归约之后
dK     = (G^T @ q_f) * scale
```

本契约要求 kernel 逐条复现：

1. **S/dP 用 fp32 A/B 的 NT GEMM**。910B 的 native io-dtype cube 路径对 K 的累加次序不同，~3e-5 的噪声会被 MARE 放大。
2. **scale 后置**：`dK = (G^T q) * scale`，绝不把 `scale` 折进 `G` 或 `P` 再 GEMM —— 乘法发生在归约前/后，舍入不同，近零输出会出现 MARE 尾巴。
3. **P/G 面板保持 fp32**，量化到 io dtype 的面板必失败。
4. **dterm 交给 torch 自身的归约**：pack kernel 顺带产出 `prod = dO.float() * O.float()` 的 padded 镜像（与参考的两次 Cast + Mul 完全同序），host 用一次 `at::sum(prod, -1)`；fp32 unpadded 路径直接用 `at::linalg_vecdot`。不要在 kernel 里自建归约树 —— D=128 时无法复现 torch 的求和序。
5. **fp32 必须全 K 单段**：chunked-K 的 FA2 式重写在 fp32 上失败；fp16/bf16 的 40 个 case 则全 PASS（MERE ~3e-7）。
6. **exp/mask 全 fp32**：`P = exp(S*scale - lse - mask)`，mask 用有限大负数（`-1e30`），避免 `-inf` 参与后续运算。

适用前提：正确性 gate 是逐元素 MARE（或官方 MARE+MARE 双 gate），参考实现本身是 fp32 多段 DAG，且评测输入含 cancellation-heavy 的 case。不适用于只要求全局 MERE 的场景——那种场景允许更深的精度路由。

## 适用场景

- 正确性 gate 是逐元素 MARE（或官方 MARE+MARE 双 gate），参考实现是 fp32 多段 DAG，输入含 cancellation-heavy case。
- 需要“S/dP 用 fp32 A/B、P/G 面板 fp32、scale 后置、dterm 交给 torch 归约”这类位级契约。
- 不适用于只要求全局 MERE 的场景——那里允许更深的精度路由（混合精度/分块 K）。
- 如果放宽到全局 MERE，P166 的多数约束可以解除，改用 P128 等吞吐优先路径。

## 验证证据（实测）

全量 case、同设备背对背、task-time 口径：

| 算子 | 场景 | 全量 case | 设备时长（asc / ref） | geomean（vs PyTorch） |
|---|---|---|---|---|
| 70_ScaledDotProductAttentionBackward | 位级精确参考序契约；无单独子集 | 50/50 | 461.87 / 607.24 us | 1.3147× |

- 本卡为 `draft`：归档包没有逐 trick 隔离 A/B，上表是算子级读数，不能当作本卡策略的隔离收益。
- 同一算子的其他反向策略改动（本批纳入 P165/P166）共享该算子级读数；子集差异与 dtype/shape 混杂，只说明方向。
- 证据来自原分析环境的优化归档实现；当前工作副本未包含该归档集，复现前需补齐。

## 代码骨架

```cpp
// 统一精度链的注释就是契约本身
// S/dP from fp32 A/B NT GEMMs (bit-exact vs torch — the native io-dtype cube
// path uses a different K accumulation order whose ~3e-5 noise the MARE gate amplifies),
// P/G as SINGLE fp32 panels, gradient GEMMs fp32 A/B with the C-store
// quantizing straight to the io dtype.
```

```cpp
// scale 必须在归约之后
// The reference computes grad_key/grad_query as matmul(...)*scale — the
// scale is applied AFTER the reduction. Folding it into the G panel before
// the GEMM rounds differently and leaves MARE outliers on near-zero outputs,
// so the gradient GEMMs run on unscaled panels into fp32 C and this pass
// applies dst = rint_io(src * scale).
```

```cpp
// dterm 的 product mirror：与参考同序的 Cast+Mul
// prod = dO.float() * O.float(), chunked. The two CAST_NONE upcasts plus the
// elementwise fp32 Mul are the exact ops the reference's dterm row product
// uses, so at::sum(prod, -1) stays bit-identical to (dO_f * O_f).sum(-1).
```

```cpp
// host 侧只做一次 torch 归约
if (merged) { dtermT = at::sum(prodT, /*dim=*/{-1}); dtermStride = Sqp; }
else        { dtermT = at::linalg_vecdot(grad_output, attn_output, /*dim=*/-1); dtermStride = Sq; }
```

## 关键修改点

1. **先证明“哪些改写会破坏参考序”**：CPU 仿真是最便宜的手段（用真实 case 输入跑 chunked-K / 面板量化仿真，直接给出 FAIL 比例与 MARE 量级）。
2. **把破坏序的优化从设计空间里删掉**：fp32 全 K、面板 fp32、scale 后置、dterm 用 torch。剩下的优化只动“不改变每个输出元素归约序”的维度：launch 合并、pack 布局、C-store dtype（必须是 `rint` 到 io dtype 的同一舍入）、causal 死区裁剪（只裁可证明为 0 的项）。
3. **dterm 的 product mirror 与 pack 合并**：`prod` 必须用与参考相同的 `Cast(CAST_NONE)` + `Mul`，不能先在 io dtype 里乘再 cast；pad 行写 0，`sum` 的 pad 行结果为 0。
4. **归约顺序的“同流”约束**：dterm 的 aten 归约必须与 NT GEMM 在同一个 stream。quick-batch 的 task-time 归因按 stream id 分组，side-stream 的 aten kernel 会把 per-case 计时搅乱（“kernel smeared across cases / dropped”）。这不是正确性问题，是测量方法问题，但会直接毁掉性能结论。
5. **fp32 分支的 C-store 舍入**：梯度 GEMM 的 C 直接以 io dtype 存时，硬件用 RNE；`scalecast` 用 `CAST_RINT`。两者在 scale 为 2⁻³/2⁻⁴（2 的幂）时逐位等价；若 D 不是 64/128（scale 不是 2 的幂），必须先乘后量化，不能依赖“量化后乘”的交换性。
6. **causal 只裁可证明为零的项**：NT 的 N 维裁剪会改变 cube 的 K 累加顺序 → 明确不裁 NT；TA 从 `align16(m0-off)` 起 K、NN 从上方 clamp K 只跳过“整段为 0”的项。
7. **mask 用 `-1e30` 而不是 `-inf`**：避免 `-inf` 与 0 相乘产生 NaN；`exp(-1e30 - max)` 下溢为 0，与参考的 `masked_fill(-inf)` 在有限行上等价。
8. **fp32 的 10 个 case 被锁在全 K 单段**：即使 fp16/bf16 能达到 2.5×，fp32 也上不去；这是契约的性能上限，不是实现缺陷。

## 常见陷阱

- ❌ **把“数值更优”当成“更正确”**：更稳的归约树、Kahan、分块 K 都可能让 MARE 更差；gate 衡量的是与参考的接近程度，不是绝对精度。
- ❌ **scale 折进 G/P**：归约前乘 vs 归约后乘，舍入不同；近零输出会出现 MARE 尾巴。
- ❌ **面板量化到 fp16/bf16**：trace 的仿真结果是 fp16 21/21 FAIL、bf16 19/19 FAIL（MARE 2–14），量级级失败，不是门限边缘。
- ❌ **在 kernel 里自建 dterm 归约树**：D=128 时无法复现 torch 的求和序；即使 MERE 很小，MARE 也会爆。
- ❌ **fp32 走 chunked-K**：最差 MARE 4.5e-2 vs gate 1.2e-3（37 倍）。
- ❌ **side-stream 做 dterm**：会破坏 quick-batch 的 per-case 计时归因；必须同 stream。
- ⚠️ **`at::linalg_vecdot` 与 `(a*b).sum(-1)` 的等价性**依赖 contiguous 与 fp32；换 dtype/布局要重新验证。
- ⚠️ **`CAST_RINT` vs 硬件 C-store RNE**：只在 2 的幂 scale 下等价；不要把它推广到任意 scale。
- ⚠️ **`test_precision.py` 的全局 MERE 与官方逐元素 MARE 是两套 gate**：前者过了不代表后者过；本契约针对的是后者。

## 与相邻策略的关系

- **A1（fp32 中间计算）/ P9（确定性输出）**：区别——A1/P9 关注“算得准/算得稳”；P166 关注“与参考逐元素一致到能过 MARE”，包括归约前/后乘 scale、面板精度、K 是否可分块。关联——P166 是 A1/P9 在严格 MARE gate 下的强化契约。
- **P128（bf16 hi/lo 3-GEMM）**：区别——P128 用多 GEMM 模拟 fp32 精度；P166 要求 fp32 A/B 全 K 单段，不能用分块 K。关联——P128 在全局 MERE 下可替代 P166 的 fp32 GEMM；在 MARE 下不可用。
- **P119（online softmax）/ causal 死区裁剪（另行评审）**：区别——本卡是精度契约，P119 与 causal 死区裁剪是流量/死区优化。关联——本卡约束了它们能否使用（例如反向 causal 死区裁剪中的 NT 裁剪会改累加序，必须关闭）。

## 代码搜索关键词

```bash
grep -nE "bit-exact|MARE|matching the reference order|scale.*after|post-reduction|same stream" kernel/*.cpp kernel/*.h
grep -nE "linalg_vecdot|at::sum\(prod|prodT|dterm" kernel/pybind11.cpp kernel/sdpa_pack.cpp
grep -nE "CAST_RINT|CAST_NONE|RoundMode" kernel/*.cpp
```
