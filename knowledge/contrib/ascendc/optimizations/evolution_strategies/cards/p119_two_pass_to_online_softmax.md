---
type: Optimization
title: 'P119: Two-Pass Softmax → Online Softmax 单遍 KV 流式改写'
description: 两遍 softmax——pass1 扫全部 KV 求行 max，pass2 再扫一遍算 `exp(s - max)` 并累加分子分母——把
  **K 从 GM 读两遍、V 读一遍**，MTE2 流量接近 2×，且两遍之间无任何流水重叠。
tags:
- task.optimization
- topic.attention
- topic.compute.normalization
- topic.data_movement.memory_access
- topic.implementation.pipeline
status: stable
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/120ae95ac453606fe8eb69a5d1662382d30fc315/community/ops/evolution-strategies/references/cards/P119_two_pass_to_online_softmax.md
  role: primary
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/softmax/example_online_softmax.py
  role: supporting
created_at: '2026-10-09T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
---

# P119: Two-Pass Softmax → Online Softmax 单遍 KV 流式改写

## 核心思想

两遍 softmax——pass1 扫全部 KV 求行 max，pass2 再扫一遍算 `exp(s - max)` 并累加分子分母——把 **K 从 GM 读两遍、V 读一遍**，MTE2 流量接近 2×，且两遍之间无任何流水重叠。online softmax（flash 范式）把 max/sum/acc 三个状态改为 running 更新，**K/V 各只读一遍**：

```
每块 S2 tile：
  s = QK^T * scale                      (cube)
  m_new = max(m_old, rowmax(s))
  p = exp(s - m_new)
  alpha = exp(m_old - m_new)            // rescale 因子
  l = l * alpha + rowsum(p)             // 分母 running sum
  acc = acc * alpha + p @ V             // 分子 running 累加（cube）
  m_old = m_new
收尾：out = acc / l
```

GM 流量减半只是账面收益；真正的质变是 **QK^T(cube) → softmax update(vector) → PV(cube) 在同一 S2 循环内首尾相接**，配合状态 buffer 常驻（P38）后 cube/vector 流水可以持续重叠。

精度说明：fp32 累加 + max-trick 下 online 更新本身数值稳定（A5）。改写后**不要**保留逐 token Kahan 补偿——它每 token 引入 5+ 次额外 vector 往返，会打碎流水。

## 代码骨架

```cpp
// === 改造前：两遍，K 读两次 ===
// pass1: for j in S_kv { load K_j; dot; rowmax }        // K 第 1 遍
// pass2: for j in S_kv { load K_j; dot; exp; load V_j; acc += p*V_j }  // K 第 2 遍 + V

// === 改造后：单遍 online 更新 ===
Duplicate(rowMax, -INF, s1); Duplicate(rowSum, 0, s1); Duplicate(acc, 0, s1 * d);
for (int64_t s2 = 0; s2 < skv; s2 += s2Base) {           // K/V 各读一次
    // 1) cube: sTile = Q @ K[s2:s2+s2Base]^T * scale
    // 2) vector: tileMax = RowMax(sTile); newMax = Max(rowMax, tileMax)
    // 3) vector: p = Exp(sTile - newMax); alpha = Exp(rowMax - newMax)
    // 4) vector: rowSum = rowSum * alpha + RowSum(p)
    // 5) vector: acc  *= alpha   （broadcast 到 d 维）
    // 6) cube:   acc += p_cast @ V[s2:s2+s2Base]
    // 7) rowMax = newMax
}
// 收尾：out = acc / rowSum（rowSum==0 的全 mask 行输出 0）
```

## 关键修改点

1. **删掉 pass1**：行 max 不再预扫描，改为 tile 级 running max；K 的 GM 读取次数 2→1。
2. **三状态常驻 UB**：rowMax/rowSum/acc 跨 S2 循环常驻（P38 的 buffer 组织方式），acc 用 fp32。
3. **rescale 顺序**：先算 `alpha = exp(m_old - m_new)`，**先 rescale rowSum/acc 再累加当前 tile**，顺序反了结果错。
4. **p 的 dtype**：PV matmul 前把 p cast 回输入 dtype（fp16/bf16），分子累加仍在 fp32 acc 中。
5. **全 mask 行兜底**：causal 下存在全屏蔽行（m 保持 -INF、l=0），归一化时 `l == 0 → out = 0`，不要除零。
6. **causal 逐 tile 裁剪**：visible 范围按 tile 边界判断，配合 P118 的预生成 dense mask 直接乘加，不要在 token 级 `continue`。
7. **与 cube 链接轨**：单遍结构是 P116/P117 的前置——逐 token 两遍结构无法有效利用 matmul tile。

## 常见陷阱

- ❌ rescale 与累加顺序颠倒：必须 `acc = acc * alpha + p @ V`，写成 `acc = (acc + p @ V) * alpha` 全错。
- ❌ `exp(m_old - m_new)` 中 m_old 初值：必须 -INF（`exp(-INF - m_new) = 0`），用 0 初始化第一块会把 acc 缩放错。
- ❌ 保留逐 token Kahan：online + fp32 已够，Kahan 的每 token 5 次 vector 往返会把流水打碎。
- ❌ 归一化不防零：全 mask 行 `l == 0` 产生 NaN。
- ❌ tile 内先减 tileMax 再合并：p 必须减全局 running max（m_new），只减 tile max 会溢出。

## 补充实例：TileLang DSL online softmax（tilelang-ascend example_online_softmax）

TileLang-Ascend 的 `examples/softmax/example_online_softmax.py` 是同一 online 思想的 DSL 表达，三点与 AscendC 侧对应：

- **fp32 升精度计算**：`use_float32_compute = dtype in ["bfloat16", "float16"]`，低精度输入在搬入 UB 后 `cast_or_copy` 到 fp32 再算 max/sum/exp，收尾再降回输入 dtype——与本卡"acc 用 fp32、p cast 回输入 dtype"的 dtype 纪律一致。
- **整行块分核 + VEC_NUM 劈半**：`sub_block_M = block_M // VEC_NUM`，每核处理一个完整行块（"One core process one block row"），两个 Vector 核按 vid 各取一半行；列方向按 `block_N` 流式扫，running max/sum 驻 UB（`prev_max/prev_sum` 初值 `-inf / 0`）。
- **DSL 原语映射**：`T.reduce_max(a_cal, tile_max, dim=-1)` + `T.tile.max(tile_max, prev_max, ...)` 实现 running max；`T.tile.sub(tmp_exp, prev_max, tile_max)` 算 `m_old - m_new` 的 rescale 因子；`T.tile.fill(prev_max, -T.infinity)` 对应 m_old=-INF 初始化（见「常见陷阱」第二条）。

取数要点：该示例是**纯向量算子**（无 Cube/PV 链接），展示的是 online softmax 状态机的最小 DSL 骨架；attention 场景下按本卡主体把 PV 的 Cube 链接上即可。

## 代码搜索关键词

```bash
# 检测两遍结构（P119 适用信号）
grep -nE "pass|PASS|for.*S_kv|for.*skv" op_kernel/*.cpp
grep -nE "Exp\\s*\\(|ReduceSum|WholeReduceSum|BlockReduceMax" op_kernel/*.cpp
# 检测是否已是 online（已改写则不适用）
grep -nE "SoftmaxFlash|online|rescale|rowMax|running" op_kernel/*.cpp
# TileLang DSL 侧信号（补充实例）
grep -nE "reduce_max|tile\.max|tile\.fill|use_float32_compute" *.py
```
