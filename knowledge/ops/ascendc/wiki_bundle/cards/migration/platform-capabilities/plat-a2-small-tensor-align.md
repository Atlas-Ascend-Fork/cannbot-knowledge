---
title: 910B2C 小张量加固：blockLen 32B 对齐、单块读不可靠、标量通道禁 GetValue
summary: 910B2C 上小空间维（H×W 不超过 23×23）的纯 AIV 算子有六条硬约束：DataCopy 的 blockLen 与 srcStride 必须 32B 对齐否则静默丢数据；单行读不可靠要按两行读；列读用 strided 32B；热路径禁用 GetValue 改 1 元素向量 op；Broadcast 缓冲按 8 倍 dst 预留；UB 写 GM 后不要立刻读回。违反的表现是静默丢数据、UB 越界或 npuSynchronize 崩溃。
use_when:
  - 算子只在行宽为奇数或小 H×W 的用例上偶发错值，32B 对齐的 shape 全部正常
  - DataCopyPad 的 blockLen 按 srcCols*sizeof(T) 直接算出来是 88B 这类非 32B 倍数
  - scalar 流水占比 40% 以上，热路径里能数出大量 GetValue
  - UB 写完一个中间量立刻被同 launch 或异核读回，偶发拿到旧值或丢写
platforms: [a2]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, domain/memory-layout, symptom/crash, symptom/wrong-result, symptom/oob, mechanism/dma-alignment, mechanism/scalar-bound, technique/align-tile, api/DataCopyPad, api/GetValue, api/InitBuffer]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p146_910b2c_alignment_scalar_hardening.md
---

# 910B2C 小张量加固：blockLen 32B 对齐、单块读不可靠、标量通道禁 GetValue

## 适用条件

- 适用于 910B2C 上小空间维（H×W 不超过 23×23）、行宽或中间图不是 32B 整数倍的纯 AIV 算子（小 H×W、奇偶 C/W）。六条约束从 CV-attention 族算子的实测归纳，命中即套用，不必等性能证据。
- 对齐要求针对 910B2C 的向量侧 MTE2；A2 系列其他 910B 型号按一致对待，A3 需另行确认。不覆盖 Cube 侧的 GM 512B 对齐问题。

## 要点

**先补对齐，再谈性能。** 判别：DataCopy、DataCopyPad 的 blockLen 与 srcStride 必须是 32B 整数倍；按 `srcCols*sizeof(T)` 直接算出的行宽（如 W2p=22 时 88B）不满足时静默失败，无报错、读到垃圾。处理：行宽补到 `Wpad = RoundUp8(W)`，srcStride 同样对齐。一个 triplet-attention 类算子的 2-launch 方案曾每个 case 都崩，根因就是非 32B 对齐 stride 的 2D DataCopy 加非对齐 blockLen 的 DataCopyPad，补齐后立即可跑。

```cpp
constexpr int32_t Wpad = RoundUp8(W);   // blockLen 与行 stride 的 32B 对齐
constexpr int32_t Hpad8 = RoundUp8(H);  // 列读的 stage 布局
pipe.InitBuffer(ubXout, (cb * MaxI(hs, 2) * Wpad) * sizeof(T));
pipe.InitBuffer(ubBwork, (8 * MaxI(Wpad, RoundUp8(hs))) * sizeof(T));
```

**单 block 单行读不可靠。** 逐通道 slot 至少按 max(hsL, 2) 行读（hsL 为 1 时读 2 行）；1×Wpad 的单行读偶发丢数据。

**列读用 strided 32B。** 按列消费的图（如 a_ch 这类通道维图）先 stage 成 (B, C, Hpad8) 的行布局，列读用 blockLen=32B 的 strided 搬运；布局末尾加 +8 浮标，保证最后一个通道的 8-float 读不越界。

**标量通道异步于向量流水。** 热路径禁用 scalar GetValue；要进向量计算的标量用 1 元素向量 op 加 8 元素对齐槽承载，唯一允许的标量读是 Init 一次性载权重。scalar 流水占比高（观测过 40% 以上）时先查热路径的 GetValue 数量；改成向量承载可同时降低 scalar 占比与 icache miss。

**Broadcast 工作缓冲按 8 倍 dst 预留。** 2 倍启发式会低估 {1,Wpad} 到 {1,Wpad} 形状广播的临时需求，溢出相邻 UB 缓冲；症状是间歇性错误，不由 shape 决定。

**UB 写 GM 后不要立刻信任其值。** 写后要被同核或异核再读的中间量，改到 host 侧生成，或拆到后续 launch 再读，出路见关联卡。

## 验证与边界

- 对齐修复是一个 triplet-attention 类算子能否跑通的分水岭：修复前每个 case 崩溃，修复后 50/50 用例有效、50/50 精度、geomean 1.28x（910B2C）。
- 另一个注意力类算子（geomean 0.98x）受益于 32B 的 per-row DataCopyPad 模式；对齐是正确性前提，性能收益不稳定。
- 单行读丢数据与广播缓冲低估都是间歇性问题，复现依赖 UB 布局；换 shape 或换编译产物后要重新验证。
- 六条是判别清单，无优先级顺序；A3 上的 MTE2 对齐粒度未验证，不能外推。

## 来源与关联

- 来源：p146_910b2c_alignment_scalar_hardening.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持六条硬约束、InitBuffer 代码骨架与两处实测结果。
- UB 与 MTE 搬运的 32B 对齐通用规则见 [DataCopy 与 DataCopyPad 的 32B 对齐陷阱](../../implementation/data-movement/datacopy-32b-alignment-traps.md)。
- UB 到 GM 写后立刻读不可靠的同步出路见 [910B2C 同 launch 内 GM 写后读不可靠](../../debugging/runtime-faults/err-107000-same-launch-gm.md)。
- GM 侧 512B 对齐与多核串行冲突见 [GM 地址按 512B 对齐取带宽](../../optimization/memory-and-cache/gm-512b-alignment-conflict.md)。
