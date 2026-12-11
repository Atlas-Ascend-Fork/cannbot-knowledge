---
type: "Runbook"
title: "softmax 批式 Gather 广播收益不一致"
description: "把 2×R 次逐行 Gather 合并为每 tile 两次整块 Gather：case0/3/5 改善 4–6%，case7 回退 9%，整体 geomean <1% 回退。"
tags: [task.optimization, topic.compute.normalization, topic.data_movement.layout_transform]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# softmax 批式 Gather 广播收益不一致
## 现象

R3 后 `sla_softmax` 的 tiled 路径（S≤12288）已经是「R 行批 + 逐行 ReduceMax/Gather/ReduceSum/Gather」。R6 细化画像（从已有 detailed Level1 kernel_details 提取 pipe 分项）显示：

- 小例 tiled 路径 `scalar_time` 占 softmax 的 **75–81%**、vec 32–45%、MTE<1%；
- 说明瓶颈是逐行小算子的标量发射，不是数据搬运。

因此尝试「行广播去 Gather」：把每个 tile 里 2×R 次逐行 `Gather`（每行一次 max 广播、一次 denom 广播）合并为每 tile 两次整块 `Gather`，并用 host 生成的广播偏移表 `tabB[i]=(i/nLanes)*32`（按 (device,S) E34 缓存、kernel 每 launch 上传一次 UB）。预期是减少标量发射、提升 softmax 性能。

实测结果不一致：
- case0 `-4.72%`、case3 `-4.29%`、case5 `-5.94%`（改善）；
- case7 `+8.97%`（回退，且该例 ref 也是捕获伪值）；
- case17 msprof asc 显示 −41.85% 的异常收益，与同一二进制 smoke wall 的量级矛盾（msprof 约为 wall 的 58%），判为 msprof 捕获截断伪值；
- 真实可采信的三例增益折算 corrected 13 例 geomean `<1%`，低于 5% 阈值；按纪律回退，回退后二进制与 R3 逐位一致（`TREE_EQ_R3`）。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 softmax kernel + host 偏移表）。
- API 路径：`Gather`（Level-2 整块）、`DataCopy`（偏移表上传）、host E34 常量表缓存。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 的 softmax 广播）；「整块 Gather 广播不一定比逐行 Gather 快」可迁移到同类 vgather 场景。
- 路线优先级：banned（该改动路线）。
- 不适用/未验证：其它 S/nLanes 组合、其它算子的广播未验证。

## 根因

整块 `Gather` 虽然把 R 次调用合成 1 次，但每次 repeat 的 vgather 仍要读偏移表、按源槽位取值；在多源槽位（R 行 × 32B slot）与大 `nLanes` 下，单次整块 Gather 的 repeat 数很大（例如 case7：rowsPerTile=12288/512=24，nLanes=512 → R*nLanes=12288 → 192 repeats），每次 repeat 的 gather 成本并不低于逐行小 Gather 的总和；case7 因此回退 9%。另外，偏移表本身要每 launch 上传（case7 的 12288 个 uint32 = 48KB），也带来额外 MTE2。

换句话说：把「2×R 次小 Gather」换成「2 次大 Gather」只在部分形状（case0/3/5）有净收益，不是一致规律。

## 解决配方（尝试实现与回退）

### kernel 改动（完整片段）

```cpp
// 签名加 bcastGm
extern "C" __global__ __aicore__ void sla_softmax(
    GM_ADDR scoresGm, GM_ADDR pGm, GM_ADDR nvalidGm, GM_ADDR bcastGm,
    int64_t rows, int64_t S, int64_t blkq, int64_t outHalf)
{
    // ...
    GlobalTensor<uint32_t> gBcast;
    gBcast.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t *>(bcastGm));
    // ...
    TBuf<TPosition::VECCALC> bufTabB;
    pipe.InitBuffer(bufTabB, static_cast<uint32_t>(kChunk * 4));    // batched broadcast table
    LocalTensor<uint32_t> tabB = bufTabB.Get<uint32_t>();
    // 去掉原 Duplicate(tabZ, 0, kChunk)

    int64_t curBlock = -1;
    int64_t limit = 0;
    // one batched broadcast table per kernel launch: entry i = row(i)*kSlot*4 bytes
    {
        const int64_t nTab = rowsPerTile * nLanes;
        for (int64_t done = 0; done < nTab; done += 512) {
            const int64_t n = (nTab - done > 512) ? 512 : (nTab - done);
            DataCopyParams tp;
            tp.blockCount = 1;
            tp.blockLen = static_cast<uint16_t>(n * 4 / 32);
            tp.srcStride = 0;
            tp.dstStride = 0;
            DataCopy(tabB[done], gBcast[done], tp);
        }
    }
    PipeBarrier<PIPE_ALL>();

    for (int64_t ts = r0; ts < r1; ts += rowsPerTile) {
        // ...
        // before（逐行）：
        // for (int32_t t = 0; t < R; ++t) {
        //     Gather(work[t * nLanes], mVals, tabZ,
        //            static_cast<uint32_t>(t * kSlot * sizeof(float)),
        //            static_cast<uint32_t>(nLanes));
        // }
        // after（整块）：
        Gather(work, mVals, tabB, 0u, static_cast<uint32_t>(R * nLanes));
        Sub(sBuf, sBuf, work, R * nLanes);   // x - max
        // ...
        // before（逐行）：
        // for (int32_t t = 0; t < R; ++t) {
        //     Gather(work[t * nLanes], dVals, tabZ,
        //            static_cast<uint32_t>(t * kSlot * sizeof(float)),
        //            static_cast<uint32_t>(nLanes));
        // }
        // after（整块）：
        Gather(work, dVals, tabB, 0u, static_cast<uint32_t>(R * nLanes));
        Div(sBuf, sBuf, work, R * nLanes);
    }
}
```

### host 偏移表（E34 缓存）

```cpp
/* Softmax tiled-path batched-broadcast table: entry i = (i/nLanes)*32 bytes, selecting
 * row i/nLanes' 32B scalar slot.  Pure index layout; cached per (device, S) with a
 * first-build device sync (E34).  Mirrors kChunk/kMaxTileRows in sla_softmax.cpp. */
const at::Tensor &softmax_bcast_table(const at::Tensor &ref, int64_t S)
{
    constexpr int64_t kChunk = 12288;
    constexpr int64_t kMaxTileRows = 128;
    const int64_t nLanes = round_up(S, 16);
    int64_t rowsPerTile = kChunk / nLanes;
    if (rowsPerTile < 1) { rowsPerTile = 1; }
    if (rowsPerTile > kMaxTileRows) { rowsPerTile = kMaxTileRows; }
    const int64_t n = rowsPerTile * nLanes;
    static std::mutex mtx;
    static std::map<std::pair<int, int64_t>, at::Tensor> cache;
    const std::pair<int, int64_t> key{ref.get_device(), S};
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache.find(key);
    if (it == cache.end()) {
        std::vector<int32_t> host(static_cast<size_t>(n));
        for (int64_t i = 0; i < n; ++i) {
            host[static_cast<size_t>(i)] = static_cast<int32_t>((i / nLanes) * 32);
        }
        auto cpu = at::from_blob(host.data(), {n}, at::TensorOptions().dtype(at::kInt)).clone();
        auto dev = at::empty({n}, ref.options().dtype(at::kInt));
        dev.copy_(cpu);
        dev.narrow(0, 0, 1).to(at::kCPU);   // E34: constant table visible before launch
        it = cache.emplace(key, std::move(dev)).first;
    }
    return it->second;
}
```

### 实测与回退

5 例快速实测（asc vs R3）：
- case0 −4.72%、case3 −4.29%、case5 −5.94%、case7 +8.97%（相对 R3 路线，来源平台 310p）；
- case17 的 msprof 结果显示 −41.85% 异常收益，与同二进制 smoke wall 的量级矛盾 → 判为 msprof 截断伪值，不采用；
- 可采信三例折算 geomean `<1%`，且 case7 回退 → 低于 5% 阈值，回退。

回退后 `rm -rf build && bash build.sh`，二进制与 R3 逐位一致（`TREE_EQ_R3`），R3 的精度 50/50、确定性 5/5 继续有效。

## 设计决策

- 先做 pipe 分项画像（scalar/vec/MTE）再选改动：确认瓶颈是标量发射，而不是 MTE。
- 选「广播去 Gather」作为单一改动，不动 mask/归约/Exp/Div。
- 回退决策：收益不一致且 case7 回退，说明整块 vgather 的每 repeat 成本与形状强相关；不再继续试 Brcb/row-tile DataCopy 等形态（列入后续建议但本轮不做）。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV，`kChunk=12288`。
- 相关文件：`op_kernel/sla_softmax.cpp`、`op_host/sla_host.cpp`（`softmax_bcast_table`）、`perf/101_SlaFwd/opt_iter_06/`（CHANGE_SUMMARY、perf_probe、smoke、profile）。
- 画像：`perf/101_SlaFwd/opt_iter_05/profile_before_small/`、`opt_iter_03/profile_before/`。

## 预防

- 整块 `Gather` 前先估算 repeat 数：`count/64`（fp32）；repeat 数大时，每 repeat 的偏移表读取/源槽位访问成本可能吃掉合并收益。
- 偏移表每 launch 上传的成本要计入（48KB 表的 MTE2）。
- 形状敏感的改动必须覆盖小/中/大 S 的多个 case，不能只看 case0。

## 验证信号

- softmax pipe 分项（detailed Level1）：case0 scalar 81.1%、vec 31.5%；case3 scalar 79.7%、vec 32.1%；case5 scalar 75.3%、vec 45.4%；case7 scalar 80.7%、vec 32.4%；MTE 均 <1%（来源平台：310p；证据等级：tool_observed）。
- 5 例实测 asc（相对 R3 路线，来源平台 310p）：case0 −4.72%、case3 −4.29%、case5 −5.94%、case7 +8.97%；case17 的 msprof 收益与 smoke wall 量级矛盾（msprof 约为 wall 的 58%），判伪值（来源平台：310p；证据等级：tool_observed）。
- 回退后二进制 `51d48a4b...` 与 R3 逐位一致（`TREE_EQ_R3`）（来源平台：310p；证据等级：tool_observed）。

## 性能影响

- 同一算子内部、同一 corrected ref 表：该改动折算 13 例 geomean `<1%`（低于 5% 阈值）；回退后 R3 的 corrected 口径不变（参照路线：R3；来源平台：310p）。
- 改善集中在 case0/3/5（约 4–6%），case7 回退 9%；说明「整块 Gather 广播」不是一致收益。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0 的 SlaFwd softmax tiled 路径；其它 S/nLanes/行数组合未验证。
- 本卡否定的是「整块 Gather 广播」这一具体形态，不否定 Brcb/row-tile DataCopy/布局先行等其它广播形态（未实测）。
- 未决项（优先）：若未来重试广播优化，先做 Brcb / row-tile DataCopy / 布局先行三形态的探针实测，并给出逐形状的收益表；同时给 msprof 截断例预留隔离重测预算。

## 坏实践

- 只看 case0/3/5 的改善就推广到所有形状；case7 在同一改动下回退 9%。
- 把 case17 的 −41.85% 当作大收益；同一二进制 smoke wall 的量级直接矛盾。
- 偏移表每 launch 上传 48KB 而不计入成本。

## 误诊

- 曾把 case17 的 msprof asc 当作真实大幅改善；smoke wall 揭示是捕获截断伪值。
- 曾以为「减少 Gather 调用次数 = 减少标量发射」；实际上整块 vgather 的每 repeat 成本在多源槽位下更高。
