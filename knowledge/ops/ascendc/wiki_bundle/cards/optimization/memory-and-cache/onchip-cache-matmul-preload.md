---
title: Matmul 输入预加载到片上：TSCM 或 L1 Carry 路径省掉 Matmul 内部的 GM 到 L1 搬运
summary: Matmul 默认从 GM 读输入，MTE2 搬运在 Matmul 内部反复发生。中等规模矩阵走 TSCM 预加载（训练），小 M 大 N 矩阵走 L1 Carry（推理 decode）；SetAType/SetBType 改 TSCM 位置加 NZ 格式，GM 先行预加载。TSCM 与 L1 容量有限，大 headDim 放不下，且需要额外的 Nd2Nz 预处理。
use_when:
  - msprof 显示 Cube 算子的 mte2 占比高，同一份输入反复从 GM 搬进 L1
  - decode 场景小 M 大 N，每步推理都重新搬运相同的 K、V 矩阵
  - 想把 A 或 B 矩阵常驻 TSCM，不清楚容量边界与预处理怎么安排
platforms: [a2]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/memory-layout, symptom/perf-regression, mechanism/cache-reuse, technique/keep-resident, api/SetAType, api/SetBType, api/IterateAll, api/InitBuffer]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p78_onchip_cache_matmul_acceleration.md
---

# Matmul 输入预加载到片上：TSCM 或 L1 Carry 路径省掉 Matmul 内部的 GM 到 L1 搬运

## 适用条件

- Matmul 的输入矩阵在多次迭代或多个 kernel 中重复使用，且 msprof 显示 mte2 搬运占比高：输入反复走 GM 到 L1，或 L1 容量不足导致反复搬运。
- 基线写法是标准 GM 输入：`SetAType(TPosition::GM, CubeFormat::ND)`、`SetBType(TPosition::GM, CubeFormat::ND)` 加 `IterateAll`，MTE2 搬运全部在 Matmul 内部。
- 素材来自 a2 平台的策略卡，收益为预期结论，未见实测数字；两条路径的适用形态：TSCM 路径用于训练场景的中等规模矩阵，L1 Carry 路径用于推理 decode 场景的小 M 大 N 矩阵。
- 不覆盖输入只用一次的纯流式 Matmul，那种场景预加载不产生复用收益。

## 要点

**判别：先确认搬运是瓶颈且输入有复用。** 用 msprof 看 Cube 算子的 mte2 占比；同一份矩阵（如注意力里的 K、V）被反复搬运、或 L1 因容量不足反复重搬，才值得改预加载。输入只用一次的流式算子改了没有收益。

**TSCM 路径的写法。** 在 pipe 上开 TSCM 缓冲，把 Matmul 的输入位置改为 TSCM 加 NZ 格式，GM 数据先预加载进来：

```cpp
struct FaTscmArray {
    TBuf<TPosition::TSCM> tscmBuf[TSCM_BUF_NUM];  // 2 个 TSCM 槽
    void InitTscmBuffer(TPipe* pipe) {
        pipe->InitBuffer(tscmBuf[Q_VEC1_INDEX], tscmSize);
        pipe->InitBuffer(tscmBuf[K_V_INDEX], tscmSize);
    }
};

if (mmPolicyType == MmPolicyType::UNSPLITK) {
    mm1.SetAType(TPosition::TSCM, CubeFormat::NZ);
    mm1.SetBType(TPosition::TSCM, CubeFormat::NZ);
    mm1LoadData(tscmBuf[Q_VEC1_INDEX], qGm);  // GM 到 TSCM 预加载
}
```

**改造成本的三处落点。** 一是 TSCM 与 L1 容量有限，大 headDim 场景可能放不下，先按矩阵规模核算容量再动手；二是多一道 Nd2Nz 预处理，预加载前要把 ND 数据转成 NZ；三是改造后的 TSCM 版本与标准 GM 版 Matmul 共存，按 tiling 策略分支，代码复杂度上升。

**收益机制。** TSCM 的带宽高于 GM 到 L1 路径，输入常驻后省掉 Matmul 内部的重复 MTE2 搬运；L1 不足时的反复搬运也被消除。这条结论是机制推断，具体倍数依赖矩阵规模与复用次数，采纳前用同 shape 的 A/B 实测。

## 验证与边界

- 来源只给出策略卡与代码骨架，未附实测收益数字与测量条件；"TSCM 带宽远高于 GM 到 L1"是定性预期，不是实测结论。
- 平台按来源写 a2，其他平台 TSCM 的容量与可用性未核对，先查本平台的存储规格。
- 失效条件：矩阵超出 TSCM/L1 容量（大 headDim）、输入无跨迭代复用、UNSPLITK 之外的 tiling 策略（骨架只在 UNSPLITK 分支启用）。

## 来源与关联

- 来源：p78_onchip_cache_matmul_acceleration.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持两条路径的适用形态、TSCM 骨架与三处失效条件。
- ND 转 NZ 预处理的平台差异见 [ND 转 NZ 布局转换](nd-nz-layout-conversion.md)。
- 片上存储层次与常驻策略的全景见 [片上存储复用层次](onchip-memory-reuse-hierarchy.md)。
- Matmul 的固定开销与其他调优旋钮见 [MatmulImpl 的固定开销与调优旋钮](../compute-efficiency/matmulimpl-overhead-tuning-knobs.md)。
