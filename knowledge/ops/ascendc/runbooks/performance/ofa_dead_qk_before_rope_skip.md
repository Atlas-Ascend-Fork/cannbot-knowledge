---
type: "Runbook"
title: "54 use_rope 时 golden 先算死 QK，迁移可跳过"
description: "OptimizedFlashAttention 的 golden 在 use_rope 时先算 matmul(q,k^T)*scale 再被 RoPE 后的结果覆盖；跳过这组死工作可省一整次 [b,n,S,S] 计算/读写。"
tags: [task.optimization, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 54 use_rope 时 golden 先算死 QK，迁移可跳过

## 现象

OptimizedFlashAttention（#54）名字里有 FlashAttention，但 frozen golden 实际是显式 `matmul + softmax + matmul`，并带可选的 RoPE/ALiBi/pse/sink。读 golden 源码发现：

```python
# Compute attention scores
scores = torch.matmul(query, key.transpose(-2, -1))
scale = scale or (1.0 / (d_k ** 0.5))
scores = scores * scale

# RoPE (applied after projection, before softmax)
if use_rope:
    position_ids = torch.arange(sq, device=query.device).unsqueeze(0).expand(b, -1)
    query = self._apply_rope(query, position_ids, d_k)
    key = self._apply_rope(key, position_ids, d_k)
    scores = torch.matmul(query, key.transpose(-2, -1)) * scale
```

当 `use_rope=True`（50 个 case 中 25 个），第一次 `matmul(query,key^T)` 与 `scores*scale` 的结果会被 RoPE 后的第二次计算**完全覆盖**。在本 benchmark 的最大 case 上，score 张量是 `b·n·S²` 个 fp32 元素（最大约 8.6GB fp32），这一组死工作等于一次全量 QK + 一次全量乘法 pass。

候选实现直接跳过死工作：

```cpp
at::Tensor q = query, k = key;
if (use_rope != 0) {
    q = apply_rope(query, *cos2, *sin_signed);
    k = apply_rope(key, *cos2, *sin_signed);
}
if (fold_scale != 0) {
    q = q * scale;                      // exact when scale is a power of two
}
at::Tensor scores = at::matmul(q, k.transpose(-2, -1));
if (fold_scale == 0) {
    scores = scores * scale;
}
```

验证：全量精度 49/49 PASS（case45 因 golden 自身 OOM 不可执行；cases 48/49 maxabs 1.13e-5/5.2e-5，其余多数逐位一致）；9-case 性能 geomean 7.46×（median 8.80，min 1.20，max 26.30；参照路线=冻结 golden 的忠实拼接参考，含死 QK 与逐次重算表）。

## 适用场景

- 工程形态：B 类纯生成迁移 / 显式 attention 重组。
- API 路径：`torch.matmul(q, k^T)` / `softmax` / `matmul(attn, v)`，带 `use_rope` 分支。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：same_operator（OptimizedFlashAttention / 含 RoPE 覆盖语义的 attention）。
- 路线优先级：recommended_fastpath。
- 不适用 / 未验证场景：use_rope=False 的 case 没有这组死工作；golden 的第一次 QK 若有副作用（本 trace 没有）不能跳过。

## 根因

golden 的代码顺序是"先算 score，再按需 RoPE 并重算 score"，RoPE 分支里直接覆盖 `scores`，所以第一次 QK 与 scale 的结果从未被使用。这是 golden 源码级的死工作，不是数值近似。

跳过它不改变任何输出：当 use_rope=False 时 golden 只用第一次 score（候选保留一次 QK+scale）；当 use_rope=True 时 golden 只用第二次 score（候选只算 RoPE 后的一次）。因此这是"语义等价"的消除，不涉及容差。

性能机制：对最大 case，score 张量约 8.6GB fp32；一次 QK matmul + 一次全量 `scores * scale` 乘法 pass 的读写量是数十 GB 量级；绝对时延只保留在 `.build` manifest，正文只保留相对加速比。实测 rope case 的加速比明显高于无 rope 的结构下限（无 rope/alibi 的 case 为 1.203×）。

## 设计决策

- 先读 golden 源码、确认中间结果是否被覆盖，再决定是否复刻每个 op；"golden 是参考"不等于"golden 的每个 op 都必须执行"。
- 把 RoPE 的 sin/cos 表与 ALiBi bias 的构造移到 host（见 performance-06），只把算好的表作为可选输入传给 op；这样 use_rope 分支里只剩两次 `apply_rope` + 一次 QK。
- scale 折 q 是独立优化（当 scale 是 2 的幂），在 #54 的实测 case 上保持 maxabs=0.0；它与"跳过死 QK"不是同一件事，性能归因未逐项隔离。
- 没有采用"把 softmax 也融合进 online-softmax kernel"的方案：本 trace 选择了保持 vendor softmax + 显式 score 的最小改动路线。

## 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），device 5。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/54_OptimizedFlashAttention/op_host/optimized_flash_attention.cpp`
  - `/home/<user>/ported_ops/310P/L4/54_OptimizedFlashAttention/54_OptimizedFlashAttention.py`（golden 源码，frozen）
  - `/home/<user>/ported_ops/310P/L4/54_OptimizedFlashAttention/perf/performance.json`、`perf_report.md`
- benchmark：`54_OptimizedFlashAttention.py`（B 类；`use_rope` 与 `use_alibi` 各 25/50 组合）。

## 完整代码

golden 的死工作（verbatim，before）：

```python
# 54_OptimizedFlashAttention.py（frozen golden）
scores = torch.matmul(query, key.transpose(-2, -1))
scale = scale or (1.0 / (d_k ** 0.5))
scores = scores * scale

if use_rope:
    position_ids = torch.arange(sq, device=query.device).unsqueeze(0).expand(b, -1)
    query = self._apply_rope(query, position_ids, d_k)
    key = self._apply_rope(key, position_ids, d_k)
    scores = torch.matmul(query, key.transpose(-2, -1)) * scale
```

候选的跳过逻辑（verbatim，after）：

```cpp
// op_host/optimized_flash_attention.cpp
at::Tensor q = query, k = key;
if (use_rope != 0) {
    TORCH_CHECK(cos2.has_value() && sin_signed.has_value(), "rope tables missing");
    q = apply_rope(query, *cos2, *sin_signed);
    k = apply_rope(key, *cos2, *sin_signed);
}
if (fold_scale != 0) {
    q = q * scale;                      // exact when scale is a power of two
}
at::Tensor scores = at::matmul(q, k.transpose(-2, -1));
if (fold_scale == 0) {
    scores = scores * scale;
}
if (use_alibi != 0) {
    TORCH_CHECK(alibi.has_value(), "alibi bias missing");
    scores = scores + (*alibi).unsqueeze(0);
}
...
at::Tensor attn = at::softmax(scores, -1);
return at::matmul(attn, value);
```

## 性能影响

- 9-case 子集（参照路线=冻结 golden 的忠实拼接参考，含死 QK 与逐次重算表）：geomean **7.46×**、median 8.80、min 1.20、max 26.30（来源平台：310p；标准脚本 kernel 级 Task_Duration，warmup=3/repeats=1）。
- 无 rope/alibi 的 case 3（纯结构收益下界）1.203×；大 S 的 alibi/rope case 更高（如大 S case 3.335×、8.073×）。
- 该 7.46× 是"跳过死 QK + 缓存 RoPE/ALiBi 表 + scale 折 q"三项的合计；单项贡献未隔离。跳过死 QK 的物理节省是一次 `[b,n,S,S]` QK matmul + 一次全量乘法 pass。

## 预防

- 迁移前通读 golden 的 forward，标出"被覆盖/未使用"的中间结果；这是最安全、收益最大的优化类别（无语义风险）。
- 对 use_rope/use_alibi 这类开关，分别画出两条路径的实际依赖，避免把死分支也照搬。
- 跳过死工作后仍要跑全量精度（本 trace 49/49，case45 因 golden OOM 排除）。
- 不要为了"忠实"而复刻死工作；忠实的是输出语义，不是指令序列。

## 验证信号

本卡来自 310P L4 会话 3 的 OptimizedFlashAttention 迁移（device 5，CANN 9.0.0）：

- golden 源码存在先 QK 后覆盖的死工作（来源平台：310p；证据等级：artifact_verified——frozen 源码逐字读取）
- 全量 49/49 PASS（case45 golden OOM 排除）；cases 48/49 maxabs 1.13e-5/5.2e-5（来源平台：310p；证据等级：tool_observed）
- 9-case 性能 geomean 7.46×（median 8.80，min 1.20，max 26.30；参照路线=冻结 golden 的忠实拼接参考，含死 QK 与逐次重算表）；无 rope/alibi case 1.203×（来源平台：310p；证据等级：tool_observed）

## 失效边界

- 仅当 golden 的第一次 QK 结果确实被覆盖且无副作用时成立；如果第一次 QK 参与其他输出（例如 sink/pse 或统计量），不能跳过。
- use_rope=False 的 case 没有这组死工作，收益只来自其他结构优化。
- 性能收益随 S 增大而增大（score 张量 O(S²)）；小 S case 收益有限（min 1.20×）。
- 其他平台/其他 attention 实现未验证。
- 未决项（优先）：做逐项开关 A/B，量化"跳过死 QK"单独的贡献；并验证在 pse/sink 非空时死工作是否仍可跳过（本 trace 的 50 个 case 没有 pse/sink）。

## 坏实践

- 机械照搬 golden 的 op 序列，把被覆盖的 QK 也算一遍，浪费一整次 O(S²) 计算。
- 把"golden 是参考"理解为"golden 的每一行都必须执行"。
- 只报 7.46× 不报精度/排除项（case45 golden OOM）。

## 误诊

- 一开始 agent 按名字以为 #54 是 FlashAttention 融合算子，准备直接套 `F.scaled_dot_product_attention`；读 golden 后发现是显式 matmul+softmax+matmul，且 RoPE 前有死 QK，才转向"消除死工作"的路线。
- 7.46× 一度被误读为"所有 case 都至少 7×"；逐 case 数据显示 min 1.20×（无 rope 的小 case），高比值主要来自死工作 + ALiBi 重算的消除。
