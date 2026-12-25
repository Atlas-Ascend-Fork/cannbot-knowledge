---
title: 手写 Mmad 的静默错误：LoadData3D 只对 16x16 正确，k 传真实 K，realM 覆写须限非转置分支
summary: 手写 Cube Mmad 的三类错误都不报错：LoadData3D 做分形加载只对 16x16x16 identity 正确，910B2C 上甚至产出全零操作数；Mmad 的 k 必须传真实收缩维 K 而非 kAlign，否则把未初始化的 padding 行累加进结果；realM 覆写 mStep 若不门控在非转置加载分支会破坏转置加载的 K 分段数。对齐或方形 tile 上全部静默。
use_when:
  - 手写 Mmad 在 16x16x16 identity 上输出正确，真实 shape（32x128、32x48、13x29）静默出错
  - 910B2C 上 LoadData3D 或 LoadNzL1ToZzL0A 路径输出恒为全零，换 TBuf/TQue、dtype、K 切分都一样
  - K 不是 16 的倍数（如分块递进尾块 curChunkSize=4）时累加结果错，K 对齐时全对
  - 方形 tile（M==K）正常，矩形 tile（M!=K）出错；或 transA=true 的矩形用例错
platforms: [a2, 950]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, symptom/wrong-result, symptom/precision-mismatch, mechanism/uninitialized-memory, mechanism/platform-capability, technique/probe, technique/guard-check, api/Mmad, api/LoadData3D, api/MatmulImpl, api/SetSingleShape, api/TQue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/failure_patterns/f3_manual_mmad_loaddata3d_16x16_trap.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_224_manual_mmad_real_k_and_transpose_gating.md
---

# 手写 Mmad 的静默错误：LoadData3D 只对 16x16 正确，k 传真实 K，realM 覆写须限非转置分支

## 适用条件

- 手写 Cube Mmad 流水（自管 L0A/L0B/L0C 搬运、Mmad、Fixpipe），而不是 MatmulImpl 或高阶 API。库会替使用者避开下面三类错误，只有手写 Mmad 会踩。
- 错误一在 Ascend910B2C（CANN 8.5.1）实测；错误二与错误三在 Ascend950PR_957b（arch35，CANN 9.1.T500）经修复前后逐 case 数据验证。a3 未实测。
- 不覆盖 MatmulImpl 自身的使用约束（Init、transB 预转置、IterateAll 次数）与 TCubeTiling 的计算，那些见关联卡片。

## 要点

**错误一：LoadData3D 做分形加载只对 16x16x16 identity 正确。** LoadData3D 的参数模型只对单个 16x16 cube tile 成立，泛化不到多 16-tile、非 16 对齐的任意 M/N/K 分形布局（L0A 的 Nz、L0B 的 Zn）。表象是 16x16x16 identity 输出正确、真实 shape 输出错误，无编译错误、无运行报错。910B2C 上有更严重的变体：LoadData3D（LoadNzL1ToZzL0A / ZnL0B）的 L1→L0 路径产出全零操作数，实测 147456 个元素的矩阵非零计数为 0；换 L0 管理方式（TBuf/TQue）、换 dtype（bf16/fp16）、加 K 切分，输出恒为 0。该平台的手动 raw-Mmad Cube 路径不可行，可用 Cube 入口只剩 MatmulImpl 高阶 API（fp32 NORMAL 位级一致）。

**处理。** 弃用 LoadData3D 做分形加载：改用 `TQue<TPosition::A1/B1>` 加 CopyIn，或按官方 manual mmad/gemm 模板做 ND→Nz（L0A）、ND→Zn（L0B）转换，对任意 M/N/K 正确。transB 类算子在设备转置原语不可用的平台上，由 host 把 B 预转置成 Bt[K,N] 写入 workspace，kernel 走无转置的 L0B 加载。

**错误二：Mmad 的 k 必须是真实收缩维 K，不能传 kAlign。** 分形 NZ 块布局用 `kAlign = AlignUp(K, C0)`，但 Mmad 的 k 参数传 kAlign 会把 kAlign − K 行 padding（未初始化的 L1 内容）累加进结果。`K % C0 == 0` 时完全静默；K 小于 C0 或非 C0 倍数时发作，分块递进的尾块 curChunkSize=4 是典型场景。MatmulImpl::SetSingleShape 内部使用真实 sk，所以库路径不触发。

**错误三：realM 覆写 mStep 必须门控在非转置加载分支。** `if (realM != 0) mStep = CeilDiv(realM, 16)` 只有在 mStep 跟踪 M 维（非转置加载分支）时才一致；转置 A 加载分支的 mStep 基于 K，用 realM 这个 M 侧的量覆写会破坏转置加载的 K 分段数。方形 tile（M == K）上 M 基与 K 基相等而静默，矩形 tile（M != K）损坏。实测中首个重度 transA=true 用户才暴露它，此前主路径全部 isLeftTranspose=false。

```cpp
uint32_t kAlign = AlignUp(K, C0);   // 分形 NZ 块布局用 kAlign
Mmad(l0c, l0a, l0b, {.m = realM, .n = N, .k = K /* 真实 K，非 kAlign */, ...});
if (!ifTranspose && mmParam.realM != 0) {
    mStep = CeilDiv(mmParam.realM, 16);  // 只在非转置分支覆写
}
```

**先探针再铺开。** 手写分形加载先写“16x16 identity 到真实 shape”的最小探针验证正确性，再展开全部 shape；identity 通过是这类错误唯一能给出的表象，跳过真实 shape 探针等于没验证。

## 验证与边界

- 错误一：910B2C（CANN 8.5.1）两次独立实验倒在同一分形加载问题上；后续实验改用 TQue CopyIn 方案全 shape 跑通，证明可绕。“全零操作数”实测自 147456 元素矩阵的非零计数。同平台附带限制独立成立：910B 的设备转置原语（LoadData3D enTranspose、LoadData2D ifTranspose、LoadDataWithTranspose）不产生干净转置；AIV 侧 vtranspose 超过 16x16 会挂起。
- 错误二与错误三：chunk_gated_delta_rule regbase 实测（2026-06-16，950PR_957b）。只修 k：4 个 T=4 尾块 case 的 final_state 从 fs_ok 0.155 升到 1.000。只加 realM 门控：10 个矩形 case（Dk=64, Dv=32）out_ok 与 fs_ok 同时到 1.000，并顺带修掉曾被误判为独立缺陷的 no-gamma 失败。合计 108/122 升到 118/122。
- 修共享模板（如 regbase_matmul.h）里的 realM 门控对依赖转置 A 加载的既有 kernel 不是中性的：落地前先对 wholeport 加 useDn=true 这类路径做回归。
- “LoadData3D 参数模型只对单 16x16 tile 成立”来自失败现象的归纳，非官方文档表述；参数语义以头文件与文档为准。

## 来源与关联

- 来源：f3_manual_mmad_loaddata3d_16x16_trap.md（`contrib/ascendc/optimizations/evolution_strategies/failure_patterns/`），支持错误一的现象、全零变体与替代方案。
- 来源：ol_224_manual_mmad_real_k_and_transpose_gating.md（`ops/ascendc/optimizations/`），支持错误二与错误三的代码锚点、逐 case 数据与回归范围。
- 手写 Cube 读 L0C 的另一类静默错误见 [读 L0C 前未等 Mmad 排空](l0c-mmad-drain-fractal.md)。
- 910B2C 上 Cube 化的其他平台陷阱见 [910B2C Cube 平台陷阱](../../migration/platform-capabilities/plat-a2-cube-traps.md)。
- 为什么只能手写 Mmad 见 [受限链接集下无 matmul 库](../../implementation/compute/cube-restricted-tiling-link.md)。
- MatmulImpl 的固定开销与调优旋钮见 [MatmulImpl 开销与调优](../../optimization/compute-efficiency/matmulimpl-overhead-tuning-knobs.md)。
