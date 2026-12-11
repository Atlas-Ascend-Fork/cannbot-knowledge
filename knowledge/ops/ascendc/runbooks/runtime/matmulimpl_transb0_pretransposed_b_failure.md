---
type: "Runbook"
title: "MatmulImpl transB=0 预转置 B 路径输出全错"
description: "把权重预转置成 [K,N] 并用 GmB(transB=false)+SetTensorB(false) 的 linear 在 310P 上 matched=0，修正参数标志后仍全错；transB=1 路径正常；补充 FIA 实例：同一 transB=0 配置族的 GM-fed NN（非预转置 B）在 N≤64 正确、N>64 错。"
tags: [task.debugging, topic.implementation.api_layer.high_level_api, topic.data_movement.layout_transform]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: ["310p"]
---

# MatmulImpl transB=0 预转置 B 路径输出全错

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）优化中，为了省掉每次 GEMM 调用内部的 B 转置/ND2NZ，agent 尝试把权重在 host 上预转置成 `[K,N]`，kernel 用 `MatmulType<GM, ND, half, false>`（GmB，transB=false），host tiling 也用 `SetBType(..., false)`。第一次 stress：

```
case 11 FAIL matched=0.0000 maxabs=5.134e+00 MERE=2.299e+02 viol=9208159
```

matched=0 表示整个输出都错。检查后发现 kernel 仍调用 `mm_.SetTensorB(wGM_[0], true)`（沿用了 transB=true 版本的写法），于是把它改成 `false` 并重新构建（`192d266e…`）。第二次 stress 依旧：

```
case 11 FAIL matched=0.0000 maxabs=4.972e+00 MERE=4.054e+02 viol=9207528
case 12 FAIL matched=0.0000 maxabs=9.425e+00 MERE=5.185e+02 viol=7678358
case 20 FAIL matched=0.0000 maxabs=3.850e+01 MERE=2.967e+03 viol=1773580
```

大 C 的 case 全错，且不是精度问题而是整表错误。为隔离，agent 用 A2c（scatter gather + 已验证的 transB=true 路径）跑 4 个 case：

```
case 11 PASS matched=0.9994 maxabs=1.953e-03 MERE=8.536e-06 viol=0
case 20 PASS matched=1.0000 maxabs=2.500e-01 MERE=6.239e-06 viol=0
case  5 PASS matched=0.9995 maxabs=1.953e-03 MERE=1.038e-05 viol=0
case  0 PASS matched=0.9999 maxabs=1.953e-03 MERE=9.150e-07 viol=0
SUMMARY 4/4 PASS
```

gather 与 host 侧预转置权重都相同，唯一差别是 linear 的 transB 路径；A2c 通过，说明问题在本 kernel 的 transB=0 路径，而不是 gather 或权重布局。后续所有交付都保持 transB=1（`GmBT` + `SetTensorB(..., true)`）。

同平台的另一条 FIA 轨迹给出第二个 transB=0/GmB(false) 实例：PV 从 UB-staged 改为 GM-fed 的非转置 B（NN）后，全量精度从 50/50 掉到 40/50，且所有无 mask 用例全错、带 mask 用例反而通过；改用 NT（B=Vᵀ）后恢复 50/50（见下文「第二实例」）。两个实例的共同点是 transB=0/GmB(false) 的 GM-fed 路径，但 B 的构造方式不同（Outlook 是 host 预转置 [K,N]；FIA 是原生 V [K,N]），不要混为同一份代码。

## 适用场景

- 工程形态：kernel 直调 + MatmulImpl GM ND 操作数。
- API 路径：`MatmulType<TPosition::GM, CubeFormat::ND, half, false>`（GmB）与 `SetTensorB(tensor, isTrans)`；host `MatmulApiTiling::SetBType(..., transB=false)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本 trace 的 kernel；机制可能迁移到同平台同 API 的算子，但需重测）。
- 路线优先级：`banned`（在本 kernel 中用 transB=0 预转置 B 路径）。
- 明确不适用/未验证：其它平台上 transB=0 可能可用（另一算子的 probe 显示过该路径被使用）；本卡不否定 API 本身，只否定本 trace 的这条实现。
- FIA 实例补充：适用粒度 `operator_family`（attention/GEMM 的 GM-fed 改造）；GM-fed NN/transB=false 同样 `banned`；NT（transB=true，B=Vᵀ）是 `recommended_fastpath`；原 UB-staged PV 是 `safety_fallback`（功能正确但慢）。
- FIA 实例不适用/未验证：非 fp16 操作数的 GM-fed NN 未验证；NT 要求 B 可表示为 [N,K] 行主序；NN 在其他 tile 形状下是否可行未验证；其他 SoC 未验证。

- 补充（batch3）：FIA 实例的适用粒度 `operator_family`（attention/GEMM 的 GM-fed 改造）；GM-fed NN/transB=false 在 N>64 同样 `banned`；NT（transB=true，B=Vᵀ）是 `recommended_fastpath`；原 UB-staged PV 是 `safety_fallback`（功能正确但慢）。NN 仅在 N≤64 的 probe 上可用，不应外推。

## 根因

未完全定位。已排除的假设：

- host 预转置布局错误：A2c 用同一份预转置权重、同一 gather，仅换回 transB=1 就 4/4 通过，因此布局构造本身可用。
- `SetTensorB` 的 isTrans 标志笔误：改成 `false` 后仍 matched=0，排除单一标志问题。
- 数据/形状：小 case 与大 case 一起全错，不是边界条件。

剩余可能是：该 kernel 的 `GmB`/transB=0 路径与 tiling 的 `SetBType(false)`、ND2NZ 软件模拟或 `SetTensorB` 的运行时语义在 310P 上不兼容（tiling 构造与 kernel 类型必须成对一致，且该路径在本算子的大 N/K 组合下没有被验证过）。这是 API 内部路径问题，未取得源码级证据。

第二实例（FIA PV）给出一个可检验的机制候选，用于解释 transB=0 / GmB(false) GM-fed 路径在 N>tile 时的整表错误：`LaunchGemmGm` 把真实 N 写进 tiling 的 orgN，而 kernel 的 `SetFixSplit(64,64,64)` 按 64 列 tile 切；库在 ND2NZ 时按 tiling 的 orgN 计算 B 的行 stride，per-tile 指针只加了 `n0` 列偏移，导致 N>64 的 tile 读到错误的行/列。该候选解释了 FIA 的无 mask 全错，但尚未追到库源码；Outlook 实例使用预转置 B 的路径是否同一机制未验证。

## 第二实例：FIA PV 的 GM-fed NN（transB=0）在固定 64×64 tiling 下输出全错

同一 310P 平台上另一条 FIA 轨迹（CANN 9.0.0）给出 transB=0/GmB(false) 路径的第二个失败实例，并补上一个可检验的机制候选。

### 现象

在一次 310P（Ascend310P3）的 FusedInferAttentionScore（FIA）迁移优化里（`op_host/fia.cpp`），逐 kernel 剖析显示 PV 是最大头：`fia_pv` 占该 case 单轮总 kernel 时间约 60%，而同样形状的 QK（`fia_gemm_nt`）只占约 22%。PV 当时是 UB-staged 的分块加法链：把 probs/V 逐 K-chunk 搬进 UB、用 VECCALC 操作数做 matmul、再把各 chunk 的 partial 相加。

为提速，先把 PV 改成 GM-fed 的非转置 B（NN）形式：A=probs（fp16），B=V（[K,N]），C=[rows,d]，调用现成的 `LaunchGemmGm(..., transB=false)`。编译通过、形状对、单看 GEMM 也能跑，但全量精度从 50/50 掉到 **40/50**，且失败集非常整齐：

```text
case  0 FAIL BSH  sm0 float16   mask=0 max=7.75 matched=0.0474
case  5 FAIL BSH  sm0 bfloat16  mask=0 max=2069 matched=0.0360
case 10 FAIL BSND sm0 float16   mask=0 max=9.516 matched=0.0396
case 15 FAIL BNSD sm0 bfloat16  mask=0 max=9.844 matched=0.0442
```

（原始输出含各用例 shape，按跨算子纪律隐去；case 编号为基准用例索引；保留失败模式与数值。）**所有 sparse_mode=0（无 mask）用例全错，所有带 mask 用例反而 matched=1.0 通过**。回退到原 UB-staged PV 后，先前失败的 5 个无 mask 用例立刻 5/5 通过（matched=1.0），确认回归来自 PV 改造。

### 根因（机制候选）

GM-fed 的 **非转置 B（NN）** 路径要求 B 是 [K, N] 行主序、行宽就是真实的 N；而本项目的 GEMM tiling 固定为 64×64×64（`SetFixSplit(64,64,64)`、`SetShape(64,64,64)`）。当 N（head_dim）大于 64 时，tiling 描述的 N 与 kernel 里 `SetSingleShape(mr, nr, kk)` 的 per-tile N 不一致：

- `LaunchGemmGm` 把真实 N 写进 tiling 的 orgN，kernel 又按 64 列的 tile 去切；库在 ND2NZ 时按 tiling 的 orgN 计算 B 的行 stride，而 per-tile 指针只加了 `n0` 列偏移——对 N>64 的用例，tile 实际读到了错误的行/列。
- 带 mask 的用例为什么不炸？它们的输出主要由 uniform mean(V) 路径（mask 全 1）给出，或 probs 的数值分布让错误 B 读取的贡献被掩盖；无 mask 的一般路径才暴露问题。因此“只有 sm0 失败”是症状，不是根因在 mask。

对比之下，QK 一直用 **NT**：A=[M,K]、B=[N,K]、C=A·Bᵀ。NT 下 B 的每一行是 K 个连续元素，tile 偏移用 `n0 * bPitch`（bPitch=K），与固定 64×64 tiling 完全兼容，所以 QK 一直正确。把 PV 也写成 NT 就能复用同一条已验证的转置 B 路径。

数学等价关系（不引入额外转置 probs）：

```text
C[m,n] = A[m,K] · B[n,K]^T
PV: out[mrows, d] = probs[mrows, s2] · V[s2, d]
令 A = probs（[mrows, s2]），B = V^T（[d, s2]），则
out[mrows, d] = probs · (V^T)^T = probs · V   ✓
```

只需把 V 转置成 `[d, s2]`（一次 host transpose+contiguous），probs 与输出都不需要转置。

### 探针：NT 全对，NN 只在 N≤64 对

写了一个独立的 GM GEMM probe（`fia_gemm_dbg`），直接与 `torch.bmm` 对拍：

```text
NT G2 M64 N64 K128: maxdiff 1.5259e-05
NN G2 M64 N64 K128: maxdiff 1.9073e-05
NT G4 M128 N64 K128: maxdiff 1.9073e-05
NN G4 M128 N64 K128: maxdiff 2.0981e-05
NT G2 M64 N200 K128: maxdiff 1.9073e-05
NN G2 M64 N200 K128: maxdiff 6.4944e+01   ← N>64 错
NT G3 M192 N96 K64: maxdiff 9.5367e-06
NN G3 M192 N96 K64: maxdiff 5.1513e+01    ← N>64 错
```

结论：**NT 全对；NN 只在 N≤64 时对，N>64 错**。排查并修正了两个明显 bug，但 NN 仍然错：

1. **NN 的 B 列偏移**：转置 B 是 `[N,K]`，tile 起点是 `n0*bPitch`；非转置 B 是 `[K,N]`，列偏移应该是 `n0`（行距就是 N）：

```cpp
// before
mmx.SetTensorB(gB[bBase + n0 * bPitch], true);
// after
mmx.SetTensorB(gB[bBase + (transB != 0 ? n0 * bPitch : n0)], transB != 0);
```

2. **`SetTensorB` 的第二个参数是“是否转置”**：NN 版必须传 `false`，不能照抄 NT 的 `true`。
3. **orgN**：尝试 `SetOrgShape(TILE, nn, kk)`（非转置 B 用真实 N 作行距），NN 仍然错：

```text
tB=0 G2 M64 N200 K128: maxdiff 7.0864e+01
tB=0 G3 M192 N96 K64:  maxdiff 5.6505e+01
tB=0 G2 M64 N128 K512: maxdiff 1.1816e+02
tB=0 G4 M128 N64 K128: maxdiff 2.6703e-05   ← N=64 仍对
tB=1 G2 M64 N64 K128:  maxdiff 1.5259e-05
```

说明 dav-m200 的 MatmulImpl 对“非转置 B 且 N 跨多个 tile”的寻址/切分有库级限制（不是偏移/orgN 能修的）；本轨迹未找到正确的 NN 用法。

### 最终处置与可选路线

- **QK 保留 GM 版（NT）**：精度 50/50，QK 的 GM 版经探针逐位验证；
- **PV 回退旧核（UB 中转）**：保证精度；
- 删除/不启用 NN 的 GM 路径；探针 `fia_gemm_dbg` 保留，便于以后复测。

如果必须用 GM 操作数做 PV，可考虑：

1. 把 V 预先转置成 `[N,K]`（即 PV 用 NT 形式），代价是一次转置；
2. 把 PV 的 N 限制在 ≤64（tile 内），大 N 分块/多次 launch；
3. 保留原来的 UB 中转 + 手动 K 分块路径。

不要：把 NN 的 B 偏移改成 `n0*bPitch`（那是转置 B 的公式）；在 NN 上传 `SetTensorB(..., true)`；仅凭“N=64 的 probe 通过”就认为 NN 可用。

**与 GM-fed 全 K 路线的互链**：[310P fp32 matmul 逐位复现卡](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md) 的 GM-fed 全 K 单次 `IterateAll` 在 Linear 形状上验证到逐位，但只在 **N≤64/对齐** 的 NN 形状成立；不能据此宣称 GM-fed NN 通用可用，也不能把该卡的 bit-exact 结论套到本卡 N>64 的 PV 形状。

### before（NN，错误路线）

```cpp
    // ---- out = P @ V : self-developed cube kernel ----
    // GM-fed library path (same as QK): the tiling carries the real N as B's org row
    // stride for the non-transposed form, so the library pipelines K internally
    // instead of the old UB staging + per-K-chunk Add chain.
    at::Tensor o3 = at::empty({bnt, mrows, dm.d}, query.options().dtype(at::kFloat));
    {
        at::Tensor probsH = probs.to(at::kHalf);
        at::Tensor v3h = v3f.to(at::kHalf);
        LaunchGemmGm(probsH, v3h, o3, bnt, mrows, dm.d, dm.s2,
                     dm.s2, mrows * dm.s2, dm.d, dm.s2 * dm.d, dm.d, mrows * dm.d,
                     /*transB=*/false);
    }
```

### after（NT，正确路线）

```cpp
    // ---- out = P @ V : self-developed cube kernel ----
    // NT form (C[m,n] = A[m,K] @ B[n,K]^T): A = probs [mrows, s2], B = V^T [d, s2].
    // This reuses the proven transposed-B GM path (same tiling/launch shape as QK).
    // The old UB-staged fia_pv staged probs/V through UB and added per-K-chunk
    // partials; on the profiled case it cost about 3x the equally-sized QK.
    at::Tensor o3 = at::empty({bnt, mrows, dm.d}, query.options().dtype(at::kFloat));
    {
        at::Tensor probsH = probs.to(at::kHalf);
        at::Tensor vT = v3f.to(at::kHalf).view({bnt, dm.s2, dm.d})
                            .transpose(1, 2).contiguous();   // [bnt, d, s2]
        LaunchGemmGm(probsH, vT, o3, bnt, mrows, dm.d, dm.s2,
                     dm.s2, mrows * dm.s2, dm.s2, dm.d * dm.s2, dm.d, mrows * dm.d,
                     /*transB=*/true);
    }
```

（原代码注释里带有该 case 的绝对耗时，已按跨算子纪律改写为同算子内 PV 相对 QK 的代价，约 3×。）注意：上面 after 里的 `v3f.to(at::kHalf)` 是**必须**的——bf16 路径的 `v3f/vb` 是 host widen 后的 fp32，直接传给 fp16 GEMM 会按位读成垃圾；该 dtype 问题单独成卡（本卡不展开）。

### 设计决策

- **为什么用 NT 而不是修 NN 的 tiling**：NN 需要让 tiling 的 orgN 与 per-tile N 同时正确表达“真实行宽 + 64 列 tile”，在固定 `SetFixSplit(64,64,64)` 下没有找到可行写法；QK 的 NT 路径已经在本项目里被证明可用，复用成本最低。
- **为什么只转置 V**：选用 `A=probs, B=Vᵀ` 后，probs 与输出都保持原布局；如果选 `A=Vᵀ, B=probsᵀ` 还要再转置 probs 和输出（每次多两次大张量搬运），本方案少两次。
- **代价**：一次 V 的 transpose+contiguous（host op）与一次 probs→fp16 cast；相对省下的 PV 分块加法链，净收益为正。
- **路线档位**：NT = `recommended_fastpath`；NN = `banned`（本算子门禁下）；原 UB-staged PV = `safety_fallback`（功能正确但慢）。

### 系统信息

- 平台：Ascend310P3（dav-2002），CANN 9.0.0。
- 文件：`310P/L4/12_FusedInferAttentionScore/op_host/fia.cpp`（PV 调度与 `LaunchGemmGm`）、`op_kernel/fia_gemm_mean.cpp`（GM-fed NT kernel）、`op_kernel/fia_pv.cpp`（旧 UB-staged 路径，回退时使用）。
- 调试入口：`fia_gemm_dbg(a,b,groups,mm,nn,kk,aPitch,aBatch,bPitch,bBatch,cPitch,cBatch,transB)`。

## 尝试实现

```cpp
// op_kernel/outlook_attention.cpp（B3，未采用）
using GmB = MatmulType<TPosition::GM, CubeFormat::ND, half, false>;   // B pre-transposed [K,N]
...
MatmulImpl<GmA, GmB, GmC, GmBias> mm_;
...
mm_.SetTensorA(xGM_[m0 * K_], false);
mm_.SetTensorB(wGM_[0], false);   // B pre-transposed [K,N] (type GmB)
```

```cpp
// op_host/outlook_attention.cpp（B3，未采用）
mm.SetBType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
            matmul_tiling::DataType::DT_FLOAT16, /*transB=*/false);
...
// 权重预转置：wvT[k, n] = wv16[n, k]
at::Tensor wvT = at::zeros({c, innerF}, x.options().dtype(at::kHalf));
wvT.narrow(1, hh * hdP, hd).copy_(wv16.narrow(0, hh * hd, hd).t());
```

## 性能影响

FIA 实例（同算子、同一参照路线=golden 最快拼接、平台 310p）：

- PV 改为 NT 后，该 case 的候选侧总耗时约为改造前的 **0.66×**（本 trace 单次 gate 采样；改造前该 case 的 PV kernel 占总 kernel 时间约 60%）。
- 最终该算子 20 例有效集的 geomean 相对改造前提升约 16%（单次 gate 采样）。
- 精度未退化：最终全量 50/50。

Outlook 实例的 transB=0 路线被回退，未做单变量性能收益测量；本卡不对它给性能结论。

## 预防

- 权重预转置省 ND2NZ 的想法值得做，但必须在一个独立的、最小化的 GEMM 上先验证 transB=0 路径（单 case、identity 权重、bit-exact 对拍），再接入算子。
- host tiling 的 `SetBType`、kernel 的 `MatmulType` 与 `SetTensorB(isTrans)` 三者必须成对一致；改一个要同时改另外两个。
- 用“同一份权重、只换 transB 路径”的 A/B 隔离来判定是路径问题还是数据布局问题（本 trace 的 A2c 就是这样的对照）。
- GM-fed GEMM 改造前先确认 B 的布局与 tiling 的 orgN/transB 是否自洽；NN 形式在固定 tile tiling 下要特别小心 N>tile 的情况。
- 用小样本精度门覆盖“无 mask/一般路径”的用例；带 mask 的 uniform 路径会掩盖 GEMM 错误。
- 改造前先跑一次合成形状的 `*_gemm_dbg` 对照 torch，确认 GEMM 本身逐位正确，再排查上下游 dtype/布局。

- 在 310P 上用 GM-fed MatmulImpl 时，优先用 NT（转置 B）形式；NN 在 N>tile 的行为未验证前不要用于交付路径。
- 任何“从 UB 改 GM”的性能优化，先用独立 probe 对拍 NT/NN 的所有目标 shape，再改主路径。
- 精度回归出现“masked 例过、非 masked 例全错”时，先怀疑 GEMM 的 B 布局/转置标志，而不是 mask 逻辑。
- GM-fed 全 K 的逐位结论只在 N≤64/对齐的 Linear 形状成立；大 N 的 NN 不要引用该结论。

## 验证信号

### OutlookAttention / 预转置 B（既有轨迹）

以下信号来自 55_OutlookAttention 在 310P 上的 B2/B3 与 A2c 对照：同一份预转置权重与 gather，只切换 linear 的 transB 路径。

- B3（transB=0，SetTensorB=false）stress：case11/12/20 均 `matched=0.0000`，MERE 229–2967（来源平台：310p；证据等级：tool_observed）。
- A2c（transB=1，同一 gather 与权重预处理）4/4 PASS：case11 matched=0.9994、case20 1.0000、case5 0.9995、case0 0.9999（来源平台：310p；证据等级：tool_observed）。
- B2→B3 两次构建的 `.so` hash 不同（`192d266e…` vs 前一次），证明 `SetTensorB` 标志修改确实进入了二进制（来源平台：310p；证据等级：artifact_verified）。

### FIA / GM-fed NN（本 trace 增补）

- NN 版本：全量精度 40/50，全部 sparse_mode=0 无 mask 用例失败（matched 0.036–0.125，max 3.6–2.87e4）（来源平台：310p；证据等级：tool_observed）。
- 回退 UB-staged PV：先前失败的 5 个无 mask 用例 5/5 PASS（matched=1.0）（来源平台：310p；证据等级：tool_observed）。
- 合成 NT GM GEMM（M=128、N=384、K=64/128/192/256/384/512，以及多组 M/N/K）与 torch bmm 的 maxdiff=0（来源平台：310p；证据等级：tool_observed）。
- NT 版本：子集 7/7 PASS（在 bf16 dtype 修复后），最终全量 50/50（来源平台：310p；证据等级：tool_observed）。
- 性能：同一 case 候选侧总耗时约为改造前的 0.66×；最终 20 例有效集 geomean 相对改造前提升约 16%（参照路线=golden 最快拼接；来源平台：310p；证据等级：tool_observed）。

### 探针与逐项修补（batch3 合并）

- NT probe：`G2 M64 N64 K128 1.5259e-05`、`G4 M128 N64 K128 1.9073e-05`、`G2 M64 N200 K128 1.9073e-05`、`G3 M192 N96 K64 9.5367e-06`（来源平台：310p；证据等级：tool_observed）。
- NN probe：N=64 时 `1.9e-05 ~ 2.1e-05`；N=200 `6.4944e+01`、N=96 `5.1513e+01`；修正 B 偏移/SetTensorB/orgN 后 N>64 仍 `5.65e+01 ~ 1.18e+02`（来源平台：310p；证据等级：tool_observed）。
- 主路径：使用新 PV（NN）时精度 40/50，10 个失败全为 mask=0、max 到 6.55e+04/NaN；回退 PV（保留 QK NT GM）后精度回到 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、本 kernel 的形状族上验证；其它平台/小形状可能可用。
- 本卡不否定“预转置 B”这个优化方向本身；它只说明在本 trace 的实现里该路径不可用。
- 未决项（优先）：用最小 identity GEMM 复现 transB=0 全错，并确认是 ND2NZ 软件模拟、tiling 的 B trans 标志还是 `SetTensorB` 运行时语义导致；在追到机制前不要在生产 kernel 中启用该路径。
- **FIA 实例边界**：只在 Ascend310P3 + CANN 9.0.0 上验证；其他 SoC 的 GM-fed NN/NT 行为未验证。NT 形式要求 B 可以表示为 [N, K] 行主序（本例为 Vᵀ）；若 V 无法高效转置，收益会下降。本卡不覆盖 bf16 操作数的 dtype 问题（另卡）；也不覆盖 NN 路径在其他 tile 形状下是否可行。
- **FIA 未决项（优先）**：NN 路径在固定 64×64 tiling 下失败的确切机制（orgN 与 per-tile 指针/ND2NZ 行 stride 的具体冲突）未追到库内部；下一步用 `fia_gemm_dbg` + 不同 orgN/tile 组合做最小对照，确认 NN 在什么条件下可用。

- FIA NN probe 补充边界：本卡只证明“GM-fed NN 在 N>64 的动态 shape 上不可用”；N≤64 可用，但不应因此假设所有 shape 可用。NN 在其他 tile 形状下是否可行未验证；“V 预转置成 NT”的端到端性能/精度未验证。
- GM-fed 全 K 卡的 bit-exact 结论只在 N≤64/对齐的 Linear 形状成立（见 [310P fp32 matmul 逐位复现卡](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）；不要用它宣称 GM-fed NN 通用可用。
- 未验证其他 CANN 版本是否修复了 NN 的 tile 寻址；未决项（优先）：dump 库内部的 B tile 地址/寻址，确认是 orgN、tiling 还是库的 bTrans=false 路径 bug。
- 与 VECALC-C 契约卡的分工：GM-NN 的 N>64 失败边界与 [VECALC-C 的 N 16 对齐/orgN 行距契约](../compilation/vecalc_c_ub_acc_row_stride_runtime_orgn.md) 是两个独立限制；本卡的 NT/GM-fed 结论不外推到 VECALC，反之亦然。

## 坏实践

- 改 kernel 的 `MatmulType` 却忘记同步 `SetTensorB(..., isTrans)` 与 host `SetBType(..., transB)`；即使三者最终一致，也不能假定该路径一定可用。
- 在没有独立 GEMM 验证的情况下，把“预转置权重省 ND2NZ”直接合入大算子，然后用全量精度当第一道检查。
- 只看形状/不跑一般路径精度就把 UB-staged 换成 GM-fed NN。
- 把“带 mask 用例通过”当成 GEMM 正确的证据——这些用例走 uniform mean(V) 路径，不能验证 PV。
- 在 host 侧对 GEMM 操作数做隐式 dtype 假设（fp32 当 fp16 读），编译器不会报错。

- 把 UB 中转的 GEMM 直接换成 GM-fed NN，不做 NT/NN 的 shape 矩阵验证；用转置 B 的 `n0*bPitch` 偏移套到非转置 B；只测 N=64 的 probe 就认为 NN 可用。

## 误诊

- FIA 实例：最初怀疑“NN 路径对 N>64 不正确”，并尝试用 tiling 交换、SetOrgShape 修正来救；这些单点修补没有改变失败形态。随后用合成形状的 `fia_gemm_dbg` 证明 NT GEMM 本身逐位正确，才把问题收敛到“NN 布局与固定 tiling 不自洽”，最终选择整体改 NT 而不是继续修 NN。

- 误诊为“mask 逻辑错”：失败全是 mask=0，masked 例走 uniform mean(V) 捷径，根本没跑 GEMM。
- 误诊为“B 偏移/转置标志是唯一 bug”：修完这两个、再加上 orgN 修正，N>64 仍错。
- 误诊为“K 分块顺序导致精度差”：误差是 65/51 量级（信号级），不是 1 ulp。
