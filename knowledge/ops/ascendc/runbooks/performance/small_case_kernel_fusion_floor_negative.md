---
type: "Runbook"
title: "小例融合优化收益证伪：地板仅 10–16%"
description: "detailed profile 显示小例发射地板仅 10–16%、65–75% 为核内计算；rowdot+div 融合实测 +0.68%，低于阈值回退。"
tags: [task.optimization, topic.programming_model, topic.implementation.kernel_launch]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T02:23:26Z'
platforms: [310p]
---
# 小例融合优化收益证伪：地板仅 10–16%
## 现象

SlaFwd 在 R3 后的 corrected 口径（13 例与 11 例稳定子集）仍低于 1.0；小例（case0/3/5/7）是最大拖累。直觉判断是「小例由 ~20+ 次 kernel 发射与 host gap 主导」，于是计划做「小例固定开销削减」：合并 linear 分支小 kernel（rowsum/blockmean/qpad/fmap/rowdot/div/fuse 之一）、减少每 chunk 发射。

但在动手前先做 detailed profiler（Level1，2 个 active step）分解，结论与直觉相反：
- case0：fmap 25.4% + softmax 15.8% + rowsum 15.2% + gemm 12.1% + rowdot 7.7% + blockmean 7.6%；
- case7：fmap 27.5%（2 次 launch）+ softmax 15.5% + gemm 13.0% + rowsum 11.5% + blockmean 7.3%；
- **发射地板类（每次 launch 平均耗时远小于主 kernel 的小核）仅占 10–16%，65–75% 是核内真实计算**。

按流程仍做了最小增量验证：选最安全的 rowdot+div 融合（相邻 kernel、数据流精确），实测后回退。

同一根因在另一条 310P 轨迹上以「launch-bound 管线的 pad 预处理缓存」形态出现（DoubleAttention，`op_host/double_attention.cpp`）：算子性能门长期低于 1.0×，既有报告记录每 forward 约 26 个 kernel（6 个 GEMM + 约 20 个布局/搬运）。host 每次 forward 重建 4 组权重与偏置的 padded 副本（`at::zeros` + `narrow().copy_()` + `.to(kHalf)`，合计十几次小 kernel）。按安全模式给 pad 加缓存（强引用源张量 + 首建 stream sync + 上限）后，12 例（9 例有效）仍低于门限、与既有记录相对变化 <1%；最小单例的候选侧相对耗时约 0.91×，属噪声级。这是同一「逐 kernel 固定开销主导」根因的另一个实例，不是一张通用聚合结论。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel + host 调度）。
- API 路径：`ReduceSum`/`Gather`/`Div`/`CopyIn2D`/`CopyOut2D`、host `EXEC_KERNEL_CMD`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 小例）。
- 路线优先级：banned（「小例融合削减发射地板」这一假设，在本算子/本平台）。
- 不适用/未验证：其它算子的小例成本结构未验证；发射地板占比高的算子仍可能从融合获益。
- 补充实例（同根因，不聚合）：310P DoubleAttention（op47）的 host 侧 pad 缓存负结果；工程形态为 launch-bound 小算子（host 侧权重 pad/dtype 预处理 + 自研 cube GEMM）。两个实例共享「逐 kernel 固定开销主导」根因，但各自独立验证、各自保留边界，不合并为通用收益结论。

## 判别方法（先做 compute-vs-floor 分解）

在做任何融合前，用 detailed profiler 把每个 case 的 kernel 时间按「核内计算 vs 发射/固定地板」分解：

1. 取一个 active step 的 `kernel_details.csv`；
2. 按 kernel 名聚合 `sum_us` 与 launch 次数；
3. 把每次 launch 平均耗时远小于主 kernel 的小核归为「地板类」，其余归为「核内计算」；
4. 若地板类占比 <20%，融合/减少发射的收益上限就很低，应优先做核内算法/API 优化。

本算子的实测：地板类 10–16%，核内 65–75%。

对 launch-bound 管线，改用「kernel 数 × 单 kernel 固定成本」画像判断：统计每 forward 的 launch 数（含 GEMM 与布局/搬运小核）与各 kernel 占比；若 GEMM/主核之外的框架布局小核占大头，pad 预处理缓存这类「减少十几个小 kernel 中的一两个」的优化上限同样很低。DoubleAttention 实例：既有报告记录约 26 kernel/forward（6 GEMM + ~20 布局/搬运），同会话 CrissCrossAttention 逐 kernel 画像显示同类管线约 64% 时间在框架布局 kernel；pad 缓存实测 geomean 变化 <1%。

## 解决配方（实际尝试：rowdot+div 融合）

### 融合 kernel（完整实现）

```cpp
/* Fused rowdot + divide: denom[g][r] = eps + sum_d cq[g][r][d]*ksum[g][d], then
 * ol[g][r][:] /= denom[g][r].  One launch replaces sla_rowdot + sla_div and removes the
 * denom round trip (the only fusion among the approved R5 candidates whose operands are
 * adjacent and whose data flow is exact). */
extern "C" __global__ __aicore__ void sla_rowdot_div(
    GM_ADDR cqGm, GM_ADDR ksumGm, GM_ADDR olGm, GM_ADDR outGm, int64_t groups, int64_t rows,
    int64_t dd, float eps)
{
    GlobalTensor<float> gC;
    GlobalTensor<float> gK;
    GlobalTensor<float> gA;
    GlobalTensor<float> gO;
    gC.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(cqGm));
    gK.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(ksumGm));
    gA.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(olGm));
    gO.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(outGm));

    TPipe pipe;
    TBuf<TPosition::VECCALC> bRow;
    TBuf<TPosition::VECCALC> bK;
    TBuf<TPosition::VECCALC> bDenTile;
    TBuf<TPosition::VECCALC> bOL;
    TBuf<TPosition::VECCALC> bScal;
    TBuf<TPosition::VECCALC> bScratch;
    TBuf<TPosition::VECCALC> bTabId;
    TBuf<TPosition::VECCALC> bTabZ;
    const int32_t D = static_cast<int32_t>(dd);
    const int32_t DP = RoundUp64(D);
    const int32_t R = (DP >= 128) ? 64 : 128;   // four R*DP fp32 tiles stay under the UB budget
    pipe.InitBuffer(bRow, R * DP * sizeof(float));
    pipe.InitBuffer(bK, R * DP * sizeof(float));
    pipe.InitBuffer(bDenTile, R * DP * sizeof(float));
    pipe.InitBuffer(bOL, R * DP * sizeof(float));
    pipe.InitBuffer(bScal, R * 8 * sizeof(float));
    pipe.InitBuffer(bScratch, 1024);
    pipe.InitBuffer(bTabId, DP * sizeof(int32_t));
    pipe.InitBuffer(bTabZ, DP * sizeof(uint32_t));
    LocalTensor<float> row = bRow.Get<float>();
    LocalTensor<float> kTile = bK.Get<float>();
    LocalTensor<float> denTile = bDenTile.Get<float>();
    LocalTensor<float> olTile = bOL.Get<float>();
    LocalTensor<float> dVals = bScal.Get<float>();
    LocalTensor<float> scratch = bScratch.Get<float>();
    LocalTensor<int32_t> tabIdI = bTabId.Get<int32_t>();
    LocalTensor<uint32_t> tabZ = bTabZ.Get<uint32_t>();
    CreateVecIndex(tabIdI, static_cast<int32_t>(0), static_cast<uint32_t>(DP));
    Muls(tabIdI, tabIdI, static_cast<int32_t>(sizeof(float)), DP);
    Duplicate(tabZ, static_cast<uint32_t>(0), DP);
    PipeBarrier<PIPE_V>();
    LocalTensor<uint32_t> tabId = tabIdI.ReinterpretCast<uint32_t>();

    const int64_t step = static_cast<int64_t>(GetBlockNum());
    const int64_t blk = static_cast<int64_t>(GetBlockIdx());
    for (int64_t g = blk; g < groups; g += step) {
        CopyIn(row, gK, g * D, D);
        if (DP > D) {
            Duplicate(row[D], 0.0f, DP - D);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t t = 0; t < R; ++t) {
            Gather(kTile[t * DP], row, tabId, 0u, static_cast<uint32_t>(DP));
        }
        PipeBarrier<PIPE_ALL>();
        for (int64_t r0 = 0; r0 < rows; r0 += R) {
            const int32_t rt = static_cast<int32_t>((rows - r0 > R) ? R : (rows - r0));
            CopyIn2D(row, gC, (g * rows + r0) * D, rt, D,
                     (DP - D) * static_cast<int32_t>(sizeof(float)) / 32);
            if (DP > D) {
                for (int32_t t = 0; t < rt; ++t) {
                    Duplicate(row[t * DP + D], 0.0f, DP - D);
                }
            }
            PipeBarrier<PIPE_ALL>();
            Mul(row, row, kTile, rt * DP);
            for (int32_t t = 0; t < rt; ++t) {
                ReduceSum(dVals[t * 8], row[t * DP], scratch, DP);
            }
            PipeBarrier<PIPE_V>();
            Adds(dVals, dVals, eps, rt * 8);
            for (int32_t t = 0; t < rt; ++t) {
                Gather(denTile[t * DP], dVals, tabZ, static_cast<uint32_t>(t * 8 * sizeof(float)),
                       static_cast<uint32_t>(DP));
            }
            PipeBarrier<PIPE_V>();
            CopyIn2D(olTile, gA, (g * rows + r0) * D, rt, D,
                     (DP - D) * static_cast<int32_t>(sizeof(float)) / 32);
            if (DP > D) {
                for (int32_t t = 0; t < rt; ++t) {
                    Duplicate(olTile[t * DP + D], 0.0f, DP - D);
                }
            }
            PipeBarrier<PIPE_ALL>();
            Div(olTile, olTile, denTile, rt * DP);
            PipeBarrier<PIPE_ALL>();
            CopyOut2D(gO, olTile, (g * rows + r0) * D, rt, D,
                      (DP - D) * static_cast<int32_t>(sizeof(float)) / 32, 0);
            PipeBarrier<PIPE_ALL>();
        }
    }
}
```

### host 替换

```cpp
/* R5: fused rowdot + divide (one launch, no denom round trip). */
void LaunchRowdotDiv(const at::Tensor &cq, const at::Tensor &ksum, const at::Tensor &ol,
                     const at::Tensor &out, int64_t groups, int64_t rows, int64_t dd, float eps)
{
    const int64_t bd = block_dim(groups * rows);
    EXEC_KERNEL_CMD(sla_rowdot_div, bd, cq, ksum, ol, out, groups, rows, dd, eps);
}

// forward 内：
    // Round 5: rowdot + divide fused into one launch (denom no longer materialised).
    LaunchRowdotDiv(cq, ksum, ol, ol, groups, L, D, 1.0e-5f);
    keep(ol);              // o_l after the divide, before W_l
```

### 实测与回退

4 例快速实测（asc vs R3）：
- case0 `-3.54%`、case3 `-0.39%`、case7 `+0.08%`；
- case5 主轮 asc 仅约为隔离中位数的 5.7%，判为 msprof 捕获截断（隔离 3 次取中位）；
- 折算 13 例 corrected geomean 增益约 `+0.68%`，低于 5% 停止阈值。

按纪律回退：源码恢复 R3，`rm -rf build && bash build.sh`，二进制 `51d48a4b...` 与 R3 门禁二进制逐位一致（`TREE_EQ_R3`），R3 的精度 50/50、确定性 5/5 继续有效。

### 第二个实例：DoubleAttention 权重/偏置 pad 安全缓存（负结果，310P）

改造前（每次 forward 重建 pad 副本）：

```cpp
// weight matrix (outC rows of `w.view(outC,c)` + zero rows to a 64 multiple,
// columns padded to cap) in fp16 — built per call (a cached copy measured as
// corrupting the first GEMM on a cold cache; see 44's REMEDIATION_REPORT).
at::Tensor padWeight(const at::Tensor &w, int64_t cap)
{
    const int64_t c = w.size(1);
    const int64_t outC = w.size(0);
    auto buf = at::zeros({round_up(outC, kTile), cap}, w.options().dtype(at::kHalf));
    buf.narrow(0, 0, outC).narrow(1, 0, c).copy_(w.view({outC, c}).to(at::kHalf));
    return buf;
}

// bias vector padded to a 64 multiple in fp32 — built per call (a data_ptr-keyed
// cache collides when a freed weight's address is reused by a later case).
at::Tensor padBias(const at::Tensor &b)
{
    const int64_t n = b.numel();
    auto buf = at::zeros({round_up(n, kTile)}, b.options().dtype(at::kFloat));
    buf.narrow(0, 0, n).copy_(b.view({n}).to(at::kFloat));
    return buf;
}
```

按安全模式缓存 pad 副本：缓存键为 `data_ptr` + shape/dtype/device，缓存项强引用源张量（防止地址复用键碰撞），首建后 `stream.synchronize()`，并设 LRU 上限（权重 32、bias 64；全量 50 例前进一步收紧到 8）。下方内联代码块是收紧前版本（权重 32、bias 64），最终运行版本的上限已统一改为 8，代码块未回写。

```cpp
// Padded weight/bias copies are pure layout work but cost 2-3 device kernels
// each, and the op needs 8 of them per forward.  They are cached with the source
// tensor held strongly (so a freed pointer can never be reused by a later case —
// the E34 data_ptr collision) and the stream is synced once when an entry is
// built (the cold-cache "first GEMM reads unlanded zeros" failure, E34).
struct PaddedWeight {
    at::Tensor src;      // strong ref: pins the key's data_ptr
    at::Tensor padded;
};

at::Tensor cached_pad_weight(const at::Tensor &w, int64_t cap)
{
    using Key = std::tuple<int64_t, int64_t, int64_t, int, int>;
    using Cache = std::map<Key, PaddedWeight>;
    static std::mutex mtx;
    static Cache *cache = new Cache();   // leaked: no tensor dtors after runtime teardown
    const int64_t c = w.size(1);
    const int64_t outC = w.size(0);
    const Key key(reinterpret_cast<int64_t>(w.data_ptr()), outC, c,
                  static_cast<int>(w.scalar_type()), w.get_device());
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache->find(key);
    if (it != cache->end()) {
        return it->second.padded;
    }
    auto buf = at::zeros({round_up(outC, kTile), cap}, w.options().dtype(at::kHalf));
    buf.narrow(0, 0, outC).narrow(1, 0, c).copy_(w.view({outC, c}).to(at::kHalf));
    c10_npu::getCurrentNPUStream().synchronize();
    if (cache->size() >= 32) {
        cache->erase(cache->begin());
    }
    auto ins = cache->emplace(key, PaddedWeight{w, buf}).first;
    return ins->second.padded;
}

at::Tensor cached_pad_bias(const at::Tensor &b)
{
    using Key = std::tuple<int64_t, int64_t, int, int>;
    using Cache = std::map<Key, PaddedWeight>;
    static std::mutex mtx;
    static Cache *cache = new Cache();
    const int64_t n = b.numel();
    const Key key(reinterpret_cast<int64_t>(b.data_ptr()), n,
                  static_cast<int>(b.scalar_type()), b.get_device());
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache->find(key);
    if (it != cache->end()) {
        return it->second.padded;
    }
    auto buf = at::zeros({round_up(n, kTile)}, b.options().dtype(at::kFloat));
    buf.narrow(0, 0, n).copy_(b.view({n}).to(at::kFloat));
    c10_npu::getCurrentNPUStream().synchronize();
    if (cache->size() >= 64) {
        cache->erase(cache->begin());
    }
    auto ins = cache->emplace(key, PaddedWeight{b, buf}).first;
    return ins->second.padded;
}
```

调用点：`auto wbuf = cached_pad_weight(wt, cap); auto bbuf = cached_pad_bias(bt);`（4 组 conv/GD 权重 + final 权重）。

客观观测（310P）：
- 精度子集 7/8 PASS；唯一失败例 matched≈0.9679，是既有 fp32 eager-parity 裁决例，与缓存前一致。
- 12 例性能（9 例有效）仍低于门限；与既有记录相比变化 <1%。
- 最小单例的候选侧相对耗时约为缓存前的 0.91×（参照路线=缓存前；同算子内单项指示，未改变整体结论）。
- 缓存上限从 32 收紧到 8 后精度不受影响，可预防全量 50 例的显存累积。

## 设计决策

- 选 rowdot+div 融合作为最小增量：它是最安全的候选（相邻 kernel、denom 数据流精确、数值语义不变：同 dot、同 eps、同除法），用于验证「融合能省多少」。
- 保留 R=128（D=128 时降为 64）以容纳四块 R×DP fp32 tile，避免 UB 超额。
- 回退决策：+0.68% << 5%，继续做其它小例融合的期望收益也被 profile 限制在 <16% 地板内，因此停止该假设并宣布上限收敛。
- DoubleAttention 补充：选择安全缓存而不是放弃缓存——强引用 + 首建同步可以消除地址复用与冷缓存风险，但实测收益不足；对 launch-bound 管线，正确杠杆是减少 kernel 数（整管线融合）或减少 GEMM 次数，而不是缓存 pad（本 trace 未实现整管线融合）。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV，UB 256KB。
- 相关文件：`op_kernel/sla_kernels.cpp`（新增 `sla_rowdot_div`）、`op_host/sla_host.cpp`（`LaunchRowdotDiv`）、`perf/101_SlaFwd/opt_iter_05/`（profile、CHANGE_SUMMARY、perf_small.log）。
- 画像工具：`perf/101_SlaFwd/tools/profile_cases.py`（torch_npu.profiler Level1）。
- 第二实例（DoubleAttention）：Ascend310P3（dav-m200），CANN 9.0.0；`op_host/double_attention.cpp`（`padWeight`/`padBias` → `cached_pad_weight`/`cached_pad_bias`）；12 例性能复测与精度子集。既有「约 26 kernel/forward」来自报告文件记录，本 trace 未对 op47 逐 kernel 复采。

## 预防

- 先做 compute-vs-floor 分解，再决定是否做融合；不要凭「kernel 数多」就认定发射地板。
- 用单例隔离重测处理 asc 截断；不要把「主轮 asc 约为隔离值 5.7%」这类伪值当成 −94% 收益。
- 融合候选必须满足：相邻、数据流精确、数值语义不变、无额外整张量往返。
- launch-bound 管线先数 kernel/forward 与 GEMM/框架布局占比；不要在 pad/小 kernel 上做边际优化。
- 单例相对提升不能代表 geomean；门禁口径是成对 geomean。

## 验证信号

- 小例 detailed profile（2 active steps 均值）：case0 fmap 25.4%/softmax 15.8%/rowsum 15.2%/gemm 12.1%/rowdot 7.7%/blockmean 7.6%；case7 fmap 27.5%/softmax 15.5%/gemm 13.0%/rowsum 11.5%；发射地板类合计 10–16%（来源平台：310p；证据等级：tool_observed）。
- rowdot+div 融合 4 例实测 asc（相对 R3 路线，来源平台 310p）：case0 −3.54%、case3 −0.39%、case7 +0.08%；case5 主轮 asc 约为隔离中位数的 5.7%，判为截断，隔离 3 次中位用于折算（来源平台：310p；证据等级：tool_observed）。
- 折算 corrected 13 例 geomean 增益 +0.68%；回退后二进制 `51d48a4b...` 与 R3 逐位一致（来源平台：310p；证据等级：tool_observed）。

同根因第二实例（DoubleAttention，310P/CANN 9.0.0）：

- 精度子集 7/8 PASS；唯一失败例 matched≈0.9679（既有 fp32 eager-parity 裁决例），与缓存前一致（来源平台：310p；证据等级：tool_observed）。
- 12 例性能（9 例有效）仍低于门限；与既有记录相比变化 <1%（参照路线=既有记录；来源平台：310p；证据等级：tool_observed）。
- 最小单例的候选侧相对耗时约为缓存前的 0.91×（参照路线=缓存前；来源平台：310p；证据等级：tool_observed；单项指示，未改变整体结论）。

## 性能影响

- 同一算子内部、同一 corrected ref 表：融合路线相对 R3 的 13 例 geomean 仅 +0.68%，低于 5% 阈值；回退后 R3 的 corrected 口径不变（参照路线：R3；来源平台：310p）。
- 根因不是融合本身无效，而是小例的 65–75% 时间在核内计算（fmap/softmax/rowsum 等），融合只能触及 10–16% 的地板。
- 第二实例（DoubleAttention）：同一算子内部、同一 12 例口径，pad 缓存相对缓存前的 geomean 变化 <1%（参照路线：缓存前；来源平台：310p）；最小单例候选侧相对耗时 0.91×（参照路线：缓存前；来源平台：310p）。结论：launch-bound 管线上，减少 pad 重建不是有效杠杆。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0 的 SlaFwd 小例；其它算子/形状的成本结构可能不同。
- 「发射地板 10–16%」是 2 active step 的 detailed profiler 统计，未覆盖所有 step；不同 case 的分布会有差异。
- 未决项：无（该假设已按 <5% 阈值停止；若未来要再试小例，应先重做 compute-vs-floor 分解并给出可量化上限）。
- 第二实例（DoubleAttention）的补充边界：既有「约 26 kernel/forward」来自报告文件记录，本 trace 未对 op47 逐 kernel 复采；本卡实测依据是 12 例 geomean 与逐例结果。不覆盖整管线融合的具体实现（未做），也不覆盖 bf16 参考侧无硬件路径的 case。
- 第二实例未决项（优先）：把 6 次 GEMM + ~20 个布局 kernel 融合到更少的 self-developed prep/GEMM kernel（目标 ≤10 kernel/forward），并实测能否把 geomean 推过 1.0 门限；这是该算子唯一可能的翻盘点。

## 坏实践

- 不画像就假设「小例 = 发射地板」，直接做 kernel 合并。
- 把主轮截断的 asc（约为隔离值的 5.7%）当成真实收益。
- 在 <5% 预期上限的假设上继续追加融合，而不是转向核内算法/API。
- 在 launch-bound 管线上优化「每次 forward 重建的 pad/小 kernel」：收益被 launch 固定成本淹没。
- 用单例 speedup 的小幅提升判断整体收益；geomean 才是门禁口径。
- 因为地址复用风险就完全放弃缓存，或相反用 data_ptr 缓存却不持有源张量。
- 缓存无上限，忽略全量 50 例的显存累积。

## 误诊

- 最初认为小例固定开销（~20+ 次发射与 host gap）是主因；detailed profile 显示发射地板只有 10–16%。
- 曾把 case0 的 −3.5% 当作融合有效证据；4 例合并后的 geomean 只有 +0.68%，case7 还回退。
- 第二实例最初认为「每 forward 十几次 pad kernel 是明显浪费，缓存一定能提升性能」；实测 geomean 几乎不变，才意识到该算子已经在 launch 地板区间。另一个误判是担心地址复用而完全不敢缓存；实际上强引用 + 同步的安全缓存可以做对，只是收益不足。
