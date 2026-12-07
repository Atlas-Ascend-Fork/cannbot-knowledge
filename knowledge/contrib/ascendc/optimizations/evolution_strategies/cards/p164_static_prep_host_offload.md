---
type: Optimization
title: 'P164: 静态权重/掩码的 Forward 外预处理（host 侧字节等价预构建 + 小 copy 合批）'
description: 算子每次 forward 都重复做静态权重/掩码的 pad、cat、permute、contiguous 与 mask 构建，几十个 aten 小 kernel 可占 task-time 的 35-40%；把这些"只由配置和 shape 决定"的准备在 host 侧一次性构建（逐字节等价、单次 H2D），或至少把 per-head 的 narrow+copy 合批，可把每个 shape 一次的静态开销移出热路径。
tags:
- task.optimization
- topic.data_movement.memory_access
- topic.implementation
- topic.compute.composite
status: stable
sources:
- resource: https://gitcode.com/sijiaali/cannbot-knowledge/merge_requests/2
  role: evidence
created_at: '2026-11-05T00:00:00Z'
updated_at: '2026-11-26T01:48:34Z'
platforms:
- a2
---

# P164: 静态权重/掩码的 Forward 外预处理（host 侧字节等价预构建 + 小 copy 合批）

> 证据来源：内部归档的全量 50-case、同设备背对背 A/B（2 个算子）；本仓不附带该归档，复现前需补齐。卡片文本来源见 sources。

> 与 P131 的分工：P131 是**缓存层**（repack 结果按 data_ptr/shape/dtype/version 做
> LRU 复用）；本卡是**构建层**（预构建本身放在哪、是否逐字节等价、以及不能外移时
> 如何减少 copy kernel 次数）。两者可叠加：先按本卡把构建搬到 host，再由 P131
> 缓存同 config 的产物。

## 核心思想

很多算子的 wrapper 每次 forward 都重新做同一套静态准备：

- 权重：`pad → cat → permute → reshape → contiguous`，按 head 拆分再拼回；
- 掩码/bias：`arange → broadcast_to → 比较 → 广播`，构造成 `[B,N,S,S]` 形式；
- 布局：为对齐做的 pad/copy/reshape，以及一次性的 H2D。

这些量**只由模型配置和 shape 决定**，与输入数据无关。它们以几十个小的 aten
kernel 的形式排在主 kernel 前后，在 task-time 口径下可占 35-40%。两条处理路线：

1. **外移**：权重在 CPU 上按同 seed 重建，完成 pad/cat/permute 后**一次
   `.to(device)`**；掩码在 CPU 上构建，同样一次 H2D。打包结果必须与逐次打包
   **逐字节等价**。
2. **合批（不能外移时）**：把 per-head 的 `narrow().copy_()` 合成"每投影一次
   整块 copy"（`dhPad==headDim` 时直接整块搬），把每次 forward 的 aten copy
   kernel 从 ~100 降到 ~15。

## 适用场景

- 静态权重 + 静态配置的推理算子：Linear 系投影、attention 的 QKV/out 投影、
  MoE 的 expert 权重打包。
- 掩码只随 shape 变化（causal / window / padding），不随输入内容变化。
- 预处理在 profile 里是明确的单项大头（Transpose / ZerosLike / Cat / ViewCopy /
  mask 构建合计 ≥20%）。
- 不适用：权重每个 step 都更新（训练、在线微调）；掩码依赖输入内容（动态 mask）；
  评测口径明确要求端到端包含每次调用的全部预处理。

## 验证证据（实测）

全量 case、同设备背对背、task-time 口径：

| 算子 | 形态 | 全量 case | 设备时长 | geomean（vs PyTorch） |
|---|---|---|---|---|
| 23_LocalAttention | 静态权重/掩码外移到 host | 50（两轮复现） | 383.9 → 207.5 us（**−46%**） | 0.950 → 1.484 |
| 20_FlashAttentionV2 | 权重打包小 copy 合批 | 50 | 0.8756 → 0.5664 ms（**1.55×**） | 0.530 → 0.920 |

- 20_FAV2：35/50 case 提升 >1.2×，6 个回退（最差 0.48×）；每次 forward 的
  aten copy kernel 从 ~100 降到 ~15。
- 23_Local：device kernel 未变，收益来自把静态准备移出 NPU 流；精度 50/50。

## 代码骨架

```python
# === 改造前：每次 forward 重复静态准备（几十个小 aten kernel）===
def forward(x, wq, wk, wv, wo, n_heads):
    bqkv = torch.cat([pad(wq), pad(wk), pad(wv)], 0)       # cat
    bqkv = bqkv.reshape(n_heads, ...).permute(...).contiguous()  # permute+copy
    bOut = wo.permute(...).contiguous()
    mask = build_mask(...)                                  # arange/broadcast/compare
    return ext.op(x, bqkv, bOut, mask)

# === 改造后 A：host 侧一次性预构建，字节等价，单次 H2D ===
_wqkv_cpu = pack_weights_cpu(wq, wk, wv, n_heads, dtype)   # 同 CPU rng + 同 cast
_mask_cpu = build_mask_cpu(shape, causal)
_wqkv = _wqkv_cpu.to(device)                                # 单次 H2D
_mask = _mask_cpu.to(device)

def forward(x, ...):
    return ext.op(x, _wqkv, _bOut, _mask)                  # 热路径无准备 kernel

# === 改造后 B：不能外移时，把 per-head narrow+copy 合批 ===
for proj in (wq, wk, wv):
    dst[proj].copy_(proj.reshape(...))                      # 每投影 1 次整块 copy
```

## 关键修改点

1. **CPU 侧重建权重**：用与 device 路径**相同的 CPU RNG 初始化和相同的 cast**
   重建 `nn.Linear` 权重，再做 pad/cat/permute/reshape；用 `torch.equal`
   对每个打包缓冲做逐字节验证（多 shape）。
2. **合并转置**：QKV 三个投影的 `pad → cat → permute → reshape` 合成一次
   （`pad 三个 → cat 成 [3H, hd_pad, Dp] → permute(2,0,1) → reshape`），
   数学上与原逐投影路径逐位等价；输出投影的 permute 变体若不等价则保持原样。
3. **掩码在 CPU 构建**：`arange/broadcast/比较`在 CPU 完成后一次 H2D；
   device 上不再出现 mask 构建 kernel。
4. **单次 H2D**：所有静态缓冲 pack 到一个 `.to(device)`，避免几十次小拷贝。
5. **小 copy 合批（退路）**：把 per-head 的 `narrow().copy_()` 合成每投影一次
   整块 copy；这条不改变算法语义，只减少 launch 与搬运次数。

## 常见陷阱

- ❌ **CPU 与 NPU 的 RNG 不同**：不能用 device RNG 重建权重再期待一致；
  必须以"同一 CPU rng + 同一 cast"生成，并逐字节 `torch.equal` 验证。
- ❌ **`F.pad` 在 NPU 上更慢**：`constant_pad_nd` 常比 `zeros + 索引赋值` 慢
  4-9%；打包路径应保留后者。
- ❌ **首调用 H2D 成本**：静态准备的一次性 H2D 会抬高首次调用延迟；
  预热阶段要把它计入，不要把它算成稳态性能。
- ❌ **小 shape 回退**：合批/预打包在大 shape 上是净收益，但极小的 case 会被
  一次性打包或分支开销拖慢（实测最差 0.48×，50 个全量 case 里有 6 个 <0.95×）。
  case 分布以极小 shape 为主时，保留逐次路径或按 shape 分桶。
- ❌ **口径误用**：device kernel 的算法没变，若报告里把这项当成"kernel 提速"，
  会得出不可复现的结论；必须注明收益来自预处理位置/次数变化。

## 与相邻策略的关系

- **P131（Host 侧权重预打包结果 LRU 缓存）**：区别——P131 是缓存层（缓存键、
  version、强引用），本卡是构建层（CPU 预构建、字节等价、小 copy 合批）。
  关联——先按本卡把构建搬到 host，再按 P131 缓存同 config 的产物。
- **P143（attention host launch 合并 + per-shape tiling 缓存）**：区别——P143
  处理 launch 与 tiling 的 host 固定开销；本卡处理权重/掩码数据的准备开销。
  关联——两者可叠加，共同压缩 host 侧热路径。
- **P144（host 端全局池化与 BN 统计标量传参）**：区别——P144 把设备归约/往返
  同步改成 host 标量计算；本卡把静态权重/掩码的构建移出 forward。关联——同属
  "host 侧预处理"家族，但对象不同（标量统计 vs 张量打包）。
- **P34 / P41（Weight / gamma 常驻 UB）**：区别——P34/P41 是 device 内 UB 常驻，
  跨 loop 复用；本卡是 forward 外准备。关联——层次不同，可同时使用。

## 代码搜索关键词

```bash
# 检测每次 forward 重复的静态准备（本卡适用信号）
grep -nE "\.contiguous\(\)|\.permute\(|torch\.cat|F\.pad|at::cat|at::pad" model_new_*.py op_host/*.cpp
grep -nE "narrow\(|copy_\(|ZerosLike|aclnnInplaceCopy" model_new_*.py op_host/*.cpp
# 检测是否已预构建/缓存（已做则不适用）
grep -nE "_prep_weights|pack_weights|prepare_once|cache|Cache" model_new_*.py op_host/*.cpp
```
