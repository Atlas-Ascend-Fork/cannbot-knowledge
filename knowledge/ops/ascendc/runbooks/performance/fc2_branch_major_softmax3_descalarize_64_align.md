---
type: "Runbook"
title: "fc2 64 对齐 branch-major，softmax3 去标量"
description: "fc2 的交错输出迫使 softmax3 用两轮 SetValue/GetValue 解交错；把每分支按 64 对齐重排后可三平面连续装载，热路径标量归零且同芯片配对小幅提升。"
tags: [task.optimization, topic.data_movement.layout_transform, topic.implementation.synchronization, topic.programming_model.execution_unit.vector]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---

# fc2 64 对齐 branch-major，softmax3 去标量

## 现象

在 Ascend310P3 上优化 WeightedPermuteMLP 的 Stage-6。算子最后的分类头是三个分支 logits 做 3-way softmax。fc2 GEMM 的输出按 `[c*3 + i]` 交错存放（N=ceil(3C,64)），`wpmm_softmax3` 为了把三个分支拆开，先连续载入一整段交错数据，再用两轮标量循环做 de-interleave：

```cpp
        for (int32_t i = 0; i < nCols; ++i) {
            v2.SetValue(i, v0.GetValue(i * 3) + v1.GetValue(i * 3));
            e0.SetValue(i, v0.GetValue(i * 3 + 1) + v1.GetValue(i * 3 + 1));
            e1.SetValue(i, v0.GetValue(i * 3 + 2) + v1.GetValue(i * 3 + 2));
        }
        ...
        for (int32_t i = 0; i < nCols; ++i) {
            v0.SetValue(i, v2.GetValue(i));
            v1.SetValue(i, e0.GetValue(i));
            v2.SetValue(i, e1.GetValue(i));
        }
```

这是热路径上逐元素的标量访问，违反该路线的性能形态约束（热路径标量逐元素零容忍），在 512 通道的小用例上 softmax3 占约 8.7%。此前 B1 试过把布局改成 `[3,C]` 的非对齐 branch-major，数值通过但大 C 回退（相对 0.9821×），被否。

本次改为"每分支 64 对齐"的 branch-major：`CB = ceil64(C)`，`NSP = 3·CB`，fc2 权重/bias 在 host 侧一次性重排，使分支 i 占列 `[i·CB, i·CB + C)`。这样每个分支在 GEMM 的 N 维上仍 64 对齐（保住 GEMM tiling），softmax3 可以按三个连续平面装载，彻底删除标量 de-interleave。

## 适用场景

- 工程形态：kernel 直调；host 侧一次性权重重排 + 自定义 softmax3。
- API 路径：`gemm3v2` 的 N 维（NSP）、`wpmm_softmax3`（`scStr` 语义变为 `3*CB`）、`DataCopy` 连续平面装载。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：`same_operator`。
- 路线优先级：`recommended_fastpath`（当输出是"每 C 一个 3 分支"的交错布局，且 GEMM N 需要对齐时）。
- 明确不适用/未验证场景：`C` 不是 8 的倍数、或 `scStr` 不能被 3 整除时，新 softmax3 直接 fail-safe 返回（无标量回退）；NSP 在 C 非 64 倍数时会变大（例如 936 → 3·960），是否值得需按形状评估；未在 950/A2 验证。

## 根因

交错布局 `[c*3+i]` 让 softmax3 的三路输入在内存里以 3 为步长交织，无法用连续 `DataCopy` 一次取出一个分支；只能先整段载入，再用标量循环重排。标量循环是每元素一次 `GetValue/SetValue`，在 512 通道的小用例上成为可观测成本，且是性能形态约束的违规点。

改成 `[3, CB]` 且每分支 64 对齐后：

- 分支 i 的 logits 位于 `f1[bb·3CB + i·CB + c0 .. +nCols)`，三路都是连续平面；
- bias 同样按分支连续；
- softmax3 每个 `(bb,c0)` 只需三次连续 `LoadRun` + `Add`，然后是一条纯 V 链（Max/Sub/Exp/Add/Div），无任何标量元素访问。

为什么不用 B1 的 `[3,C]`：`C` 不一定是 64 的倍数，非对齐的 N 会让 GEMM 的 N 维 tile 出现非对齐尾块/重排成本，B1 在大 C 上回退 1.79%。每分支补到 `CB=ceil64(C)` 用零行填充（pad 行不参与 softmax），既保住 N 对齐，又让三平面连续。

## 解决配方

### host：fc2 权重/bias 一次性重排

```python
        # column block CB0 = ceil64(C), so softmax3 reads three contiguous logit
        CB0 = _ceil(dim, 64)
        f2w = sd['mlp_fc2.weight']                  # [3*C, K]
        K2 = f2w.shape[1]
        w_bm = torch.zeros(3 * CB0, K2, dtype=f2w.dtype)
        for i in range(3):
            w_bm[i * CB0:i * CB0 + dim] = f2w[i::3, :]     # rows c*3+i -> i*CB0+c
        w['f2h'], w['f2l'] = pack(dev, w_bm, _ceil(3 * CB0, 64), _kp(NFG0))
        del w_bm, f2w
        b2_bm = torch.zeros(3 * CB0, dtype=torch.float32)
        for i in range(3):
            b2_bm[i * CB0:i * CB0 + dim] = sd['mlp_fc2.bias'][i::3].detach().cpu().float()
        w['b2'] = b2_bm.to(dev)
```

`NSP = 3 * CB0` 传给 fc2 GEMM；`scStr` 语义变为 `3*CB`，softmax3 签名不变。

### kernel：softmax3 改为三平面连续装载

改前（**重建片段，非逐字**：trace 中该因果单元在第二段循环后被截断，以下为按上下文重建的对照，仅用于说明交错布局与标量 de-interleave 的形态，**不作为机制证据**）：

```cpp
        const int32_t triple = nCols * 3;
        const int32_t t8 = wpmmg::Ceil8(triple);
        wpmmg::LoadRun(g1, (int64_t)bb * scStr + (int64_t)c0 * 3, v0, t8);
        wpmmg::LoadRun(gB, (int64_t)c0 * 3, v1, t8);
        PipeBarrier<PIPE_ALL>();
        for (int32_t i = 0; i < nCols; ++i) {
            v2.SetValue(i, v0.GetValue(i * 3) + v1.GetValue(i * 3));
            e0.SetValue(i, v0.GetValue(i * 3 + 1) + v1.GetValue(i * 3 + 1));
            e1.SetValue(i, v0.GetValue(i * 3 + 2) + v1.GetValue(i * 3 + 2));
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t i = 0; i < nCols; ++i) {
            v0.SetValue(i, v2.GetValue(i));
            v1.SetValue(i, e0.GetValue(i));
            v2.SetValue(i, e1.GetValue(i));
        }
        PipeBarrier<PIPE_ALL>();
```

改后（完整函数，verbatim；来自 opt29 构建后的文件读取）：

```cpp
extern "C" __global__ __aicore__ void wpmm_softmax3(GM_ADDR f1, GM_ADDR b2,
                                                    GM_ADDR wt,
                                                    GM_ADDR ws, GM_ADDR tiling,
                                                    int64_t B, int64_t C,
                                                    int64_t scStr)
{
    const int32_t b = (int32_t)B, c = (int32_t)C;
    /* Branch-major contract: f1 rows and b2 are [3*CB], branch i at
     * [i*CB, i*CB + C); scStr = 3*CB must be divisible by 3.  The frozen
     * population passes scStr = 3*ceil64(C); anything else is a host contract
     * violation, so fail safe by returning (no scalar fallback). */
    if (scStr <= 0 || (scStr % 3) != 0) {
        return;
    }
    const int32_t CB = (int32_t)(scStr / 3);
    GlobalTensor<float> g1, gB, gW;
    g1.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(f1), (int64_t)b * scStr);
    gB.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(b2), scStr);
    gW.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(wt), (int64_t)3 * b * c);

    TPipe pipe;
    TBuf<TPosition::VECCALC> ub;
    pipe.InitBuffer(ub, 8 * wpmmg::CHUNK * sizeof(float));
    LocalTensor<float> v0 = ub.Get<float>();
    LocalTensor<float> v1 = v0[wpmmg::CHUNK];
    LocalTensor<float> v2 = v1[wpmmg::CHUNK];
    LocalTensor<float> e0 = v2[wpmmg::CHUNK];
    LocalTensor<float> e1 = e0[wpmmg::CHUNK];
    LocalTensor<float> e2 = e1[wpmmg::CHUNK];
    LocalTensor<float> sm = e2[wpmmg::CHUNK];
    LocalTensor<float> bi = sm[wpmmg::CHUNK];

    const int32_t core = GetBlockIdx();
    const int32_t cores = GetBlockNum();
    /* cap per-iteration cols so 3*nCols <= CHUNK; keep nCols 8-aligned so
     * contiguous fp32 DataCopy counts and every chunk base stay 32B aligned. */
    const int32_t SMCH = (wpmmg::CHUNK / 3) & ~7;
    const int32_t nCC = wpmmg::CeilDiv(c, SMCH);
    for (int32_t item = core; item < b * nCC; item += cores) {
        const int32_t bb = item / nCC;
        const int32_t cc = item % nCC;
        const int32_t c0 = cc * SMCH;
        const int32_t nCols = (c0 + SMCH <= c) ? SMCH : (c - c0);
        /* Branch-major loads: no de-interleave.  Branch i logits live at
         * f1[bb*scStr + i*CB + c0 .. +nCols); bias mirrors at b2[i*CB + c0).
         * nCols and every chunk base are 8-aligned (C%8==0, SMCH%8==0), so the
         * contiguous fp32 DataCopy counts stay %8 and 32B aligned. */
        wpmmg::LoadRun(g1, (int64_t)bb * scStr + (int64_t)0 * CB + c0, v0, nCols);
        wpmmg::LoadRun(gB, (int64_t)0 * CB + c0, bi, nCols);
        Add(v0, v0, bi, nCols);
        PipeBarrier<PIPE_ALL>();
        wpmmg::LoadRun(g1, (int64_t)bb * scStr + (int64_t)1 * CB + c0, v1, nCols);
        wpmmg::LoadRun(gB, (int64_t)1 * CB + c0, bi, nCols);
        Add(v1, v1, bi, nCols);
        PipeBarrier<PIPE_ALL>();
        wpmmg::LoadRun(g1, (int64_t)bb * scStr + (int64_t)2 * CB + c0, v2, nCols);
        wpmmg::LoadRun(gB, (int64_t)2 * CB + c0, bi, nCols);
        Add(v2, v2, bi, nCols);
        /* 3-way softmax: m = max(v0,v1,v2); e = exp(v-m); w = e/sum.
         * Pure V chain: in-order, no intra-chain barrier. */
        Max(sm, v0, v1, nCols);
        Max(sm, sm, v2, nCols);
        Sub(e0, v0, sm, nCols);
        Sub(e1, v1, sm, nCols);
        Sub(e2, v2, sm, nCols);
        Exp(e0, e0, nCols);
        Exp(e1, e1, nCols);
        Exp(e2, e2, nCols);
        Add(sm, e0, e1, nCols);
        Add(sm, sm, e2, nCols);
        Div(e0, e0, sm, nCols);
        Div(e1, e1, sm, nCols);
        Div(e2, e2, sm, nCols);
        PipeBarrier<PIPE_ALL>();   /* publish e0..e2 to MTE3 */
        DataCopy(gW[(int64_t)0 * b * c + (int64_t)bb * c + c0], e0, nCols);
        DataCopy(gW[(int64_t)1 * b * c + (int64_t)bb * c + c0], e1, nCols);
        DataCopy(gW[(int64_t)2 * b * c + (int64_t)bb * c + c0], e2, nCols);
        PipeBarrier<PIPE_ALL>();
    }
}
```

## 设计决策

- 选择"每分支 64 对齐"而不是 B1 的 `[3,C]` 紧凑布局：紧凑布局在 C 非 64 倍数时让 GEMM 的 N 尾块非对齐，B1 在大 C 上回退 1.79%；对齐布局在冻结总体里 N 几乎不变（C 多已是 64 倍数），只对少数 C 增大 NSP。
- 保留 `scStr` 参数与函数签名，不改 schema；`scStr` 语义从"交错行宽"变为"3·CB"，由 host 一侧统一。
- 没有在 kernel 里保留标量回退：若 `scStr` 不能被 3 整除，直接返回（fail-safe），避免热路径标量；这是显式的 host 契约。
- 权重/bias 重排是一次性、输入无关的预处理，不在 forward 内做 per-input 重排。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200），8 核。
- 相关文件：`model_new_ascendc.py`（fc2 权重/bias 重排、NSP）、`kernel/op_kernel/wpmm_glue.cpp`（`wpmm_softmax3`）。
- 静态核验：`wpmm_softmax3` 函数内 `SetValue/GetValue` 计数为 0；`f1` 行宽与 `scStr` 语义一致；schema 未变。

## 完整代码

见「解决配方」中的 host 重排与 softmax3 完整函数。**改前的标量 de-interleave 因果单元是重建片段、非逐字**：它在 trace 中的读取在第二段循环后被截断，未恢复完整函数尾；本卡只把 verbatim 的 after 函数作为机制证据，改前片段仅作形态对照。

## 性能影响

- 同芯片背靠背配对（opt29 vs opt28）：10 例 geomean 1.0146×，C≤512 1.0136×，ref-arm drift 0.9996。
- 逐例：一个 512 通道小例 +9.9%（softmax3 占 8.7%）、一个 256 通道小例 +3.8%；两个同路径用例 −3.6%～−3.8%（ref drift 0.982–0.993，按噪声处理）。
- 参照路线：opt28（交错布局 + 标量 de-interleave）；来源平台：310P。

## 预防

- 输出布局要为消费端设计：如果下一个 kernel 需要按分支连续，就让生产端写成分支连续，而不是让消费端标量重排。
- 改成 branch-major 时，每个分支补到 GEMM N 的对齐粒度（本平台 64），否则会把标量成本换成 GEMM 尾块成本。
- 一次性权重重排放在 host、按业务 key 缓存；不要每 forward 重排。
- kernel 侧对不满足契约的输入 fail-safe 返回，不做隐式标量回退。
- 恢复"改前"代码时必须标注是否逐字；截断重建的片段不能当机制证据。

## 验证信号

来源说明：以下为该会话在 Ascend310P3（device 3）上的静态核验、完整精度门与同芯片背靠背配对；参照路线为 opt28。

- 静态核验：softmax3 内 `SetValue/GetValue` 计数 0；fc2 权重/bias 按 `i*CB0 + c` 重排、pad 行补零；schema 未变（来源平台：310P；证据等级：tool_observed）。
- 精度/确定性：50/50 PASS、50/50 bit-exact（来源平台：310P；证据等级：tool_observed）。
- 同芯片配对：10 例 geomean 1.0146，C≤512 1.0136，ref drift 0.9996；一例 +9.9%、一例 +3.8%（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- `C` 不是 8 的倍数、或 `scStr` 不能被 3 整除时，softmax3 直接返回（fail-safe），没有标量回退；host 必须保证契约。
- NSP 在 C 非 64 倍数时会增大（例如 936 → 3·960），GEMM 的 N 维工作量略增；本 trace 的冻结总体里影响很小，但其他形状需评估。
- 只在 3 分支 softmax 上验证；分支数变化要改 softmax 与权重重排。
- 未验证，推断可迁移：其他"每列多分支"的 softmax/归一化消费端；若 GEMM N 对齐粒度不同（非 64），`CB` 要跟着改。
- 未决项：B1 的大 C 回退（1.79%）是否完全由非对齐 N 解释，未单独隔离；本实现通过 64 对齐规避。
- 证据边界：改前片段是重建、非逐字（trace 截断），因此"改前为什么慢/占多少"的因果只由改后结构与静态标量计数支撑，改前代码本身不作为逐字证据。

## 坏实践

- 让消费端用 `SetValue/GetValue` 做逐元素 de-interleave：热路径标量访问，既慢又违反性能形态约束。
- 为了去标量而改成 `[3,C]` 紧凑布局：C 非 64 倍数时 GEMM N 非对齐，大 C 回退（B1 的 0.9821×）。
- 在 forward 内做 per-input 的权重重排：应作为一次性 host 预处理。
- 把截断重建的"改前"代码当作逐字证据引用。

## 误诊

- 曾认为"只要 branch-major 就能去标量"，忽略了 GEMM N 对齐；B1 的紧凑布局证明对齐与去标量要同时满足。
- 曾把 softmax3 的标量循环当作"只在冷路径"：在 512 通道小例上它占 8.7%，属于热路径。
