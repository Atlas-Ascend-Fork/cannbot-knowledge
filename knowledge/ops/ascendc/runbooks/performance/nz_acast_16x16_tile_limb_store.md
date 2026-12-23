---
type: "Runbook"
title: "NZ 布局 acast 16×16 瓦片：每元素一次读、指令数降 11×"
description: "NZ 的 16 行本来连续，按 16×16 瓦片载入/拆分/存出可把 acast 的 32B 小块 store 变成整块搬运；同窗口配对小 shape 相对提升 35.3%/15.0%。"
tags: [task.optimization, topic.data_movement.data_copy, topic.data_movement.layout_transform, topic.alignment]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---

# NZ 布局 acast 16×16 瓦片：每元素一次读、指令数降 11×

## 现象

在 Ascend310P3 上优化 WeightedPermuteMLP 的 Stage-6。逐算子画像显示，小 shape 用例里 acast 是最大向量项（一个 256 通道的小例中 acast 占 43%）。原 acast 按行处理：每行做一次连续性载入，`SplitLimbs` 拆成 hi/lo 两个 fp16 limb，然后对每个 16 列 NZ 块发一条 32 B 的 `StoreRowNz`。一个行型（c/h/w 三平面）的每行要发 16 条 store；三平面 × 行数 × 16 块，每核的指令数约 1056。行内每个元素只读一次，但**写出粒度只有 32 B**，DMA 事务与指令发射开销远高于实际字节。

最初的想法是"要在 UB 里做元素级转置才能凑大块"，但重新推 NZ 布局后发现不需要：NZ 块是 `[K/16][M][16]`，固定一个 16 列块时，16 行 × 16 列在 GM 上本来就是连续的 512 B；而 UB 里行主序的 16×16 瓦片与它同序。因此可以直接按 16×16 瓦片搬。

## 适用场景

- 工程形态：kernel 直调，自定义向量核（`wpmm_acast`）向 NZ 布局的 GEMM A 操作数写 limb。
- API 路径：`DataCopy` + `DataCopyParams{blockCount, blockLen, srcStride, dstStride}`、`SplitLimbs`（fp32→hi/lo fp16）、`StoreRowNz`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：`operator_family`（任何"ND 源 → NZ 目标"的 cast/拆 limb 写入；本 trace 只在 WeightedPermuteMLP 的 acast 上验证）。
- 路线优先级：`recommended_fastpath`。
- 明确不适用/未验证场景：不足 16 行的行尾、或列数不是 16 的倍数时不能走瓦片路径（本实现回落逐行路径）；更宽的 32/64 列瓦片在本算子的集成上下文中会破坏确定性（见失效边界）；未在 950/A2 验证。

## 根因

原路径的瓶颈不是读，而是**写出的事务粒度**：每个 NZ 块一条 32 B store，一条 16×16 瓦片需要 16 条 store；每核 1056 条指令里有大量是小 DMA 的发射/完成开销。NZ 布局的 512 B 块内连续性允许把"16 行 × 16 列"一次 load 进 UB（16 块 × 64 B，源块间跨步），`SplitLimbs` 一次处理 256 个元素，再两条 512 B（或 256 B half）连续 store 写回 hi/lo 两个平面。每个元素仍只读一次，但指令数从约 1056 降到约 96（约 11×），且 store 事务从 32 B 变成 512 B。

h/w 平面的源行不是天然连续：h 平面沿 w 变化、步长 `c`；w 平面沿 h 变化、步长 `w·c`。但目标行在 NZ 内连续，且每行的 16 列块可以用 `srcRowStride` 跨步载入。因此同一瓦片思路可推广到 h/w，只要每个段的列都是真实列（`S8==S` 且 `S8%16==0`），不需要处理段内 padding。

## 解决配方

### c 平面：16 行 × 16 列瓦片

改前是逐行循环（`for m` + `for k0` + `StoreRowNz` 每块一条）。改后（verbatim）：

```cpp
    /* opt_iter_37: 16x16 tile path for the c-plane.  In NZ layout the 16 rows of
     * one 16-column block are contiguous (512B), and a row-major 16x16 UB tile
     * has exactly that order, so a tile costs ONE strided load (16 blocks of
     * 16 floats) + one SplitLimbs + TWO 512B stores, versus one 32B store per
     * block per row in the row-at-a-time path.  Every element is still read
     * exactly once.  Full 16-row groups only; the row tail keeps the old path. */
    if (c % 16 == 0 && mc >= 16) {
        const int32_t nb = c / 16;
        const int32_t groups = mc / 16;
        for (int32_t g = core; g < groups; g += cores) {
            const int32_t m0 = g * 16;
            for (int32_t cb = 0; cb < nb; ++cb) {
                DataCopy(x32, gx[(int64_t)m0 * c + (int64_t)cb * 16],
                         DataCopyParams{16, 2, (uint16_t)((c - 16) / 8), 0});
                PipeBarrier<PIPE_ALL>();
                wpmmg::SplitLimbs(x32, t32, hi16, lo16, 256);
                DataCopy(gCh[(int64_t)cb * mc16 * 16 + (int64_t)m0 * 16], hi16, 256);
                DataCopy(gCl[(int64_t)cb * mc16 * 16 + (int64_t)m0 * 16], lo16, 256);
                PipeBarrier<PIPE_ALL>();
            }
        }
        /* rows [groups*16, mc) keep the row path below */
        for (int32_t m = groups * 16 + core; m < mc; m += cores) {
            for (int32_t k0 = 0; k0 < c; k0 += wpmmg::CHUNK) {
                const int32_t kn = (c - k0 < wpmmg::CHUNK) ? (c - k0) : wpmmg::CHUNK;
                wpmmg::LoadRun(gx, (int64_t)m * c + k0, x32, kn);
                wpmmg::ZeroTail(x32, kn, wpmmg::Ceil16(kn) < wpmmg::CHUNK
                    ? wpmmg::Ceil16(kn) : wpmmg::CHUNK);
                wpmmg::SplitLimbs(x32, t32, hi16, lo16, wpmmg::Ceil8(kn));
                const int32_t nbk = wpmmg::Ceil16(kn) / 16;
                wpmmg::StoreRowNz(gCh, mc16, m, hi16, k0, nbk);
                wpmmg::StoreRowNz(gCl, mc16, m, lo16, k0, nbk);
                PipeBarrier<PIPE_ALL>();
            }
        }
    }

    for (int32_t v = (c % 16 == 0 && mc >= 16) ? 1 : 0; v < 3; ++v) {
```

### h/w 平面：同瓦片，源行跨步

在 c 平面瓦片之后追加（verbatim，含地址修正后的终版）：

```cpp
    /* opt_iter_37b: same 16x16 tile idea for the h/w planes.  A tile is
     * (run rows of one (bb,sd) block) x 16 columns: destination rows are
     * contiguous in NZ (run*32B), source rows are contiguous with stride c
     * (v=1, varying w) or w*c (v=2, varying h).  Only used when every column
     * of the padded segment is real (S8==S, S8%16==0), so no pad handling is
     * needed here; otherwise the row path below runs unchanged. */
    const bool hwTiles = (S8 == S) && (S8 % 16 == 0) && (S8 >= 16);
    if (hwTiles) {
        const int32_t nbS = S8 / 16;
        for (int32_t vv = 1; vv <= 2; ++vv) {
            const int32_t run = (vv == 1) ? w : h;          // destination rows per block
            const int32_t nq = (vv == 1) ? h : w;           // outer source index count
            const int32_t srcRowStride = (vv == 1) ? c : w * c;
            const int64_t mp16 = (vv == 1) ? mh16 : mw16;
            GlobalTensor<half> &gh = (vv == 1) ? gHh : gWh;
            GlobalTensor<half> &gl = (vv == 1) ? gHl : gWl;
            const int32_t tiles = b * sg * nq * nbS;
            for (int32_t tile = core; tile < tiles; tile += cores) {
                const int32_t s0i = tile % nbS;
                const int32_t rest = tile / nbS;
                const int32_t q = rest % nq;
                const int32_t bsd = rest / nq;               // bb*sg+sd
                const int32_t bb = bsd / sg;
                const int32_t sd = bsd - bb * sg;
                const int32_t s0 = s0i * 16;
                /* v=1 row is x[bb,q,ww,..] -> ww advances by stride c; v=2 row is
                 * x[bb,hh,q,..] -> hh advances by stride w*c. */
                const int64_t src = (vv == 1)
                    ? (((int64_t)bb * h + q) * w) * c + (int64_t)sd * S + s0
                    : (((int64_t)bb * h) * w + q) * c + (int64_t)sd * S + s0;
                DataCopy(x32, gx[src],
                         DataCopyParams{(uint16_t)run, 2,
                                        (uint16_t)((srcRowStride - 16) / 8), 0});
                PipeBarrier<PIPE_ALL>();
                wpmmg::SplitLimbs(x32, t32, hi16, lo16, run * 16);
                /* destination column block = q*nbS + s0i (the h/w K axis is q*S8+s) */
                const int64_t dst = (int64_t)(q * nbS + s0i) * mp16 * 16
                    + (int64_t)bsd * run * 16;
                DataCopy(gh[dst], hi16, run * 16);
                DataCopy(gl[dst], lo16, run * 16);
                PipeBarrier<PIPE_ALL>();
            }
        }
    }

    for (int32_t v = hwTiles ? 3 : ((c % 16 == 0 && mc >= 16) ? 1 : 0); v < 3; ++v) {
```

可复用性说明：c 平面瓦片代码完整；h/w 瓦片的寻址在会话中经过一次修正（v=1 的源行必须用 `((bb*h+q)*w)*c`，目标列块必须带 `q*nbS + s0i`），卡内为修正后的终版。逐行回落路径是既有实现，未在 trace 中完整恢复（部分恢复）。

## 设计决策

- 选择"瓦片载入 + 一次 SplitLimbs + 两条连续 store"，而不是"逐行载入 + 多块 store"：后者在 opt33 已因多块 store 破坏确定性被回滚；瓦片方案把 store 变成单条连续，风险更低。
- c 平面先做、验证数值一致（`max_abs_error` 与 opt32 相同）后再推广到 h/w：c 平面结构最简单，用来确认瓦片路径没有引入超出容差的变化；该阶段未保存两版输出字节/摘要，不能据此断言逐位一致。
- 只对满 16 行组启用，行尾保留原路径：避免为不足 16 行的尾组引入 padding/覆盖逻辑。
- h/w 只在 `S8==S && S8%16==0` 时启用：段内没有 padding，瓦片列都是真实列；否则回落，避免处理段尾。
- 没有把瓦片加宽到 32/64 列：实测会破坏重复前向 bit-exact（确定性，见失效边界），且隔离探针通过，说明不是指令形态问题。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200），8 核。
- 相关文件：`kernel/op_kernel/wpmm_glue.cpp`（`wpmm_acast` 的 c/h/w 平面）。
- 采集：device 3 严格准入，`opt37_probe.sh` 6 例探针（含最大 C），同窗口配对 `pair_opt32_opt37.sh`（两臂各 10 例）。
- 数值对照：6 例探针的 `max_abs_error` 与 opt32 相同（同一个最大绝对误差值，不是"在容差内"判断）；未保存两版输出字节/摘要，不能据此证明输出逐位一致。

## 完整代码

见「解决配方」中的 c 平面与 h/w 平面瓦片路径；两段均为 verbatim。

## 性能影响

- c 平面单独：同窗口配对（opt32 vs c-plane-only）10 例 geomean 0.9964×（整体尚不足以抵消噪声），但真正走瓦片路径的两例分别为 +5.4%、+3.6%；其余同路径用例在噪声内。
- c+h/w 全部瓦片化后：同窗口配对 geomean 1.0474×，C≤512 子集 1.0757×，ref-arm drift 1.0010；两例 +35.3%、+15.0%，其余同路径用例 −1.7%～+3.0%。
- 逐算子画像：acast 在两个小 shape 用例上分别相对本算子上一轮同用例降低约 59% 和 38%。
- 参照路线：opt32；来源平台：310P。

## 预防

- 先确认目标布局的真实内存序（NZ 块内 16 行连续），再决定是否需要 UB 转置；不要凭直觉先写转置。
- 瓦片路径必须在相同输入下直接比较旧路径与新路径同 dtype、同布局的输出字节或摘要（逐位对照），不能只看 eco 通过，也不能用两版相对 golden 的 `max_abs_error` 相同代替；若只记录了 `max_abs_error`，最多只能声明"最大绝对误差与旧路径相同"。
- 地址推算要分别检查源行跨步与目标列块索引：h/w 平面的 K 轴是 `q*S8 + s`，目标块必须带 `q` 偏移。
- 只对"满组 + 无段内 padding"启用；尾组与带 padding 的段回落原路径。
- 判定收益必须按"实际走新路径的用例"分组，不要用全 10 例 geomean 掩盖只对少数例生效的事实。

## 验证信号

来源说明：以下为该会话在 Ascend310P3（device 3）上的 6 例正确性探针与同窗口背靠背配对；参照路线为 opt32。

- 6 例探针（含最大 C）全 PASS，且 `max_abs_error` 与 opt32 相同（仅最大绝对误差相同；未保存两版输出字节/摘要，不能据此证明逐位一致）（来源平台：310P；证据等级：tool_observed）。
- c 平面单独配对：两例实际生效用例 +5.4%/+3.6%，全 10 例 geomean 0.9964（来源平台：310P；证据等级：tool_observed）。
- c+h/w 瓦片配对：geomean 1.0474，C≤512 1.0757；两例 +35.3%/+15.0%；ref drift 1.0010（来源平台：310P；证据等级：tool_observed）。
- 晋升前完整门禁：50/50 PASS（精度对 golden）+ 50/50 bit-exact（同一构建重复前向逐位一致，是确定性门，不是新旧实现跨版本对拍；未做跨版本字节比较）（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- 不足 16 行的行尾、`c%16!=0`、或 h/w 段内存在 padding（`S8!=S` 或 `S8%16!=0`）时不启用，回落逐行路径（正确但慢）。
- 更宽的 32/64 列瓦片在本算子的集成上下文中破坏重复前向 bit-exact，尽管隔离探针（模式 7/8）显示 strided store / 宽块 strided load 单独稳定；该路线被回滚。
- 未验证，推断可迁移：其他"ND→NZ"写 limb 的算子；若目标布局不是 `[K/16][M][16]`，瓦片行序假设不成立。
- 未决项（优先）：复现并追根因到机制层——为什么 32/64 列瓦片在 acast 集成中不稳定，而同样的 store/load 形态在隔离核中稳定。

## 坏实践

- 先假设"必须做 UB 元素级转置"再动手：NZ 块内 16 行本来连续，转置是多余工作。
- 只对 c 平面瓦片化就停下：c 只占 acast 的 1/3，h/w 才是大头；本会话先做 c 平面时整体 geomean 0.9964，扩展 h/w 后才到 1.0474。
- 把"同路径用例的 ±10% 波动"当成瓦片收益或回退：只有真正进入瓦片路径的用例（列/行满足门控）才能计入。

## 误诊

- 第一轮 c 平面配对整体 0.9964，一度可能被读成"瓦片无效"；逐例看真正生效的两例是 +5.4%/+3.6%，其余走的是旧路径。判定必须按"实际走新路径的用例"分组。
