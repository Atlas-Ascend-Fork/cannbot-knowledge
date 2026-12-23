---
type: "Runbook"
title: "310b 令牌拆分器依赖修复与独立向量 launch 负结果"
description: "310b 令牌化 fp32→fp16 拆分器补齐 V→MTE2 / MTE3_V / MTE3_MTE2 槽位依赖后逐字节一致且探针吞吐约 39 GB/s；把拆分拆成独立向量 kernel 多段 launch 的路线相对同核路线慢 1.85–2.55×，判 banned。"
tags: [task.debugging, task.optimization, topic.implementation.synchronization, topic.data_movement.data_copy, topic.implementation.pipeline, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# 310b 令牌拆分器依赖修复与独立向量 launch 负结果

## 现象

在 2_GroupedMatmul 的环形路线里，每个 k-chunk 都要把一段 fp32 拆成 fp16 高/低两个平面写进环形工作区。原来的 `SplitF32RunInto` 每 16K 元素块里有 3 次 `PipeBarrier<PIPE_ALL>()`，把「GM→UB 读 → 向量拆分 → UB→GM 写」全部串行，画像里标量线程大量时间在等屏障（mte2 52.3%、scalar 37.2%）。

第一次把它换成「令牌化 fire-and-forget 拆分器」`SplitF32RunIntoTok`（只加了 `MTE2_V` 与 `V_MTE3` 两个阶段令牌）后，最小复现形状 `off:88,2176,128,11` 直接失败且两次运行结果不同：

```
off:88,2176,128,11: FAIL mr=0.000266 bad=11261/11264 max_abs_err=6.262e+05
PROBE_SOME_FAIL
off:88,2176,128,11: FAIL mr=0.000178 bad=11262/11264 max_abs_err=3.335e+06
```

同一构建内两遍误差不同（6.3e5 / 3.3e6），是竞态而不是数值算法错。后来改回阻塞打包、把环路线修通后，第二轮重新复盘，按「V 读完 x 前下一次 MTE2 不能覆写 x」「MTE3 写完 h/l 前 V 不能覆写 h/l」补齐依赖，实现了单缓冲 `SplitF32RunIntoTok`（一条 MTE3_MTE2 链，照 3 号 `SplitHL` 的已验证形态）和双缓冲 `SplitF32Tok`（CH=8192，四组令牌），全部长度与参考逐字节相同，探针吞吐 39.1 GB/s。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

2_GroupedMatmul 的环形路线在单个 cube kernel 里做「pack（向量拆分写环槽）→ cube 读环」时，早期用 `PIPE_ALL` 串行拆分（scalar 自旋占 37%）；尝试把拆分事件化时多次失败（见本卡主文〈解决配方〉）。基于「在同时做 Mmad 的 kernel 里没有已验证的向量同步手段」的判断，Stage 6F 做了一个独立向量 kernel 路线（`gmm_kernel_v6.h`）：

- `gmm_v6_vec`（op0 拆 A + 清零 cacc / op1 拆 B 批 / op3 拆 B 批 + 加 cacc / op2 收尾加零尾行），`gmm_v6_cube`（`GmmSegCube` 消费环槽并按批把 partial fp32 写 cpart），host 按批交替 launch；
- 数据流一次上板即正确（ct20 mr=1.000000，B=1/2/4 三种批都过）。

但墙钟实测很差：逐 chunk launch（504 次）墙钟约为现路线 gmm_v5 的 2.55 倍；把 B 批成 2（379 次）、4（128 次）后分别约为 gmm_v5 的 1.95× 与 1.85×（参照：同核 `gmm_v5` 环形路线；来源平台：310b）。批处理砍到 1/4 只把墙钟降了约 30%，说明已不只是发射开销，而是设备侧串行拆分本身很贵。任务一按 15% 判定标准判死，代码保留但无路由，树回退到合并树并逐位重建。

## 适用场景

- 工程形态：kernel 直调 raw launch，单 AI 核；同一 kernel 里同时有向量拆分（MTE2→V→MTE3）和 cube（MTE2→MTE1→M→FIX）。
- API 路径：`DataCopyPad`（GM↔UB）、`Cast(CAST_RINT/CAST_NONE)`、`Sub`、`PipeBarrier<PIPE_V>`、`SetFlag/WaitFlag<HardEvent::{MTE2_V,V_MTE2,V_MTE3,MTE3_V,MTE3_MTE2}>`。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul fp32→fp16 hi/lo 拆分器；同族 GEMM 的拆分器可参考）。
- 路线优先级：`recommended_fastpath`（双缓冲令牌拆分器；单缓冲令牌链作为保守替代）。
- 明确不适用 / 未验证场景：没有同时做 Mmad 的纯向量 kernel 之外的其他事件拓扑；本次开发中某些把 V 族事件与延迟 `evPk` 混用、后跟 `PIPE_ALL` 的早期写法仍失败，具体边界见失效边界。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- 工程形态：kernel 直调 raw launch，单 AI 核；多个 kernel 在同一 stream 上交替（向量 kernel + cube kernel）。
- API 路径：host 侧 `aclrtlaunch_*` 逐批发射（一次 vec + 一次 cube 每批）；设备侧跨 launch 用 `cpart/cacc`（fp32 partial）累加。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 环形族 Case 20/23/31/34/45/46/22/39）。
- 路线优先级：`banned`（生产缺省仍走同核内 `gmm_v5` 环形路线；`GMM_ROUTE=v6` 才显式启用）。
- 明确不适用 / 未验证场景：本失败只针对「按 k-chunk 拆分成多次向量 launch」的形态；若内核只需 2–3 次 launch（整张拆一次）且形状极大，发射占比会不同（未验证）。

## 根因

`SplitF32RunIntoTok` 第一版去掉了每块末尾的 `PIPE_ALL`，只保留：

- `MTE2_V`：本块 GM→UB 读完成才让 V 消费 x；
- `V_MTE3`：本块 V 拆完才让 MTE3 写 h/l。

但循环里 x、h、l 是**同一组 UB 缓冲**跨块复用，标量线程只是把命令发到各管线，不会等完成，缺两条循环携带依赖：

1. **V→MTE2（x 复用）**：块 i 的 V 还在读 `x`，块 i+1 的 `DataCopyPad(x, ...)` 已经可以把 `x` 覆写。`V_MTE3` 只约束 MTE3，不约束 MTE2。
2. **MTE3→V（h/l 复用）**：块 i 的 MTE3 写 `h/l` 还在读 UB，块 i+1 的 V（Cast）已经覆写 `h/l`。旧版靠块末 `PIPE_ALL` 顺带挡住；去掉屏障后这条也消失。
3. 在双缓冲槽位方案里还需要按槽位成对的 **V_MTE2(x[q])** 与 **MTE3_V(h[q]/l[q])**，并把「上一块写完」用一条 `MTE3_MTE2` 链串起来，才能保证下一块的 MTE2 读不会抢在上一块 MTE3 写之前。

单缓冲修法：一条 `MTE3_MTE2` 令牌（`SetFlag<MTE3_MTE2>(ev32)` 在块末、下一块开头 `WaitFlag<MTE3_MTE2>(ev32)`），MTE3 写完在 V 完成之后，因此这条链也间接保证 V 已读完 x、写 h/l 已结束；外层在 launch 末尾再 Wait 一次排空，防止标志跨 launch 残留。
双缓冲修法：`MTE2_V(rd[q])`、`V_MTE2(xf[q])`、`V_MTE3(vw[q])`、`MTE3_V(wd[q])` 四组（q=piece&1），共享 `t` 由 V 管线顺序与每块 `PipeBarrier<PIPE_V>` 保证；`Drain()` 在 launch 末尾排空。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

两条独立硬证据：

1. **host 发射开销**：raw launch 的 host 侧开销是百微秒量级（代码注释与 p_null 空 launch 探针），Case 20 每个 k-chunk 都要两次 launch（vec+cube）→ 504 次 → 墙钟主要被 host 发射拉长（相对现同核路线约 2.55×）。批处理到 B=4 把 launch 数降到 128，墙钟仍约为现路线的 1.85×，远高于现路线（参照：同核 `gmm_v5` 路线；来源平台：310b）。
2. **设备侧串行拆分地板**：批处理后墙钟转由设备侧主导。独立向量 kernel 用板上唯一已证的独立拆分器（3 号 `SplitHL` 的串行结构）拆 Case 20 的 B（328 MB fp32）：探针/推算带宽观测量为输入约 13 GB/s、r+w 约 26 GB/s（8 B/el r+w 口径 ≈0.31 ns/元素），其耗时与现环形路线全程同量级（约 1×）。只有令牌流水化拆分（吞吐提升到约 3×、读受限）才可能带来 >15% 的路线收益，但当时该拆分在核内 6 轮数值错 + 1 轮段错误，没有可验证手段。

算式：Case 20 的 B fp32 约 328 MB；每元素读 fp32 4 B + 写 hi/lo 两平面 4 B = 8 B。串行拆分读 328 MB + 写 328 MB ≈ 656 MB r+w，按实测 r+w 吞吐约 26 GB/s（或输入 4 B/el ÷ 13 GB/s）折合 8 B/el ÷ 26 GB/s ≈ 0.31 ns/元素；82.1M 元素 × 0.31 ns/el 对应的设备时间与现环形路线全程同量级（约 1×），其中包含 SplitHL 每 8192 元素一块的串行搬运/同步结构。批处理救不了是因为拆分的设备时间由串行结构决定，而不是 launch 数决定；要超过 15% 的收益线，必须把拆分压到串行方案约 1/3 的耗时（令牌流水化），而该方案当时不可用。

## 解决配方

1. 单缓冲版本见完整代码（`SplitF32RunIntoTok` with `MTE3_MTE2` chain）：循环内只有 `MTE2_V`、`V_MTE3` 与 `MTE3_MTE2` 三种事件，无 `PIPE_ALL`，数学与 `SplitF32RunInto` 逐位一致。
2. 双缓冲 `SplitF32Tok`（CH=8192，每次 2 个 x/h/l 槽，UB 160 KB）：
   - `Init` 里为每个槽申请 `MTE2_V`/`V_MTE2`/`V_MTE3`/`MTE3_V`；
   - 每块：`if xUsed_[q] Wait(V_MTE2(xf[q]))` → `DataCopyPad(x[q])` → `Set/Wait MTE2_V(rd[q])` → `if hlUsed_[q] Wait(MTE3_V(wd[q]))` → Cast/Sub/Cast → `Set V_MTE3(vw[q])` / `Wait V_MTE3` → 写 h[q]/l[q] → `Set MTE3_V(wd[q])`；q 交替；
   - `Run` 支持 `waitSlotFree`（MTE2_MTE3：cube 已读完环槽）与 `setDone`（MTE3_MTE2：pack 写完环槽）；`Drain()` 在 launch 末尾排空所有挂起标志。
3. 消费端（cube）的首个 B Nd2Nz 等 `evPk`（MTE3_MTE2）；环槽被读完后以每槽令牌归还（MTE2_MTE3），避免环槽被下一段写覆盖。
4. 用 `p_split` 探针对照参考 `BMM::SplitF32Run` 做逐字节比较（覆盖 1/17/123 尾巴），再上真实形状。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- 本路线已判为 banned：不要为环形族重新实现「按 chunk 多次 launch」的拆分。
- 若以后要再试「拆分独立成 kernel」，先满足两个前提：
  1. 令牌流水化独立拆分器在独立向量入口上可跑且探针吞吐 ≥ 39 GB/s（逐字节对照参考）；
  2. 总 launch 数 ≤ ~10（整张或大段批处理），并在真实形状上用同一工具测墙钟。
- 现推荐的替代：同核内双缓冲令牌拆分器 `SplitF32Tok` + cube 快路径（见本卡主文〈解决配方〉与[环形引擎快路径卡](ring_engine_pack_first_tilekcfast_fast_path.md)），一个 launch 完成全部阶段。

## 设计决策

- **为什么不用 `PIPE_ALL` 解决**：`PIPE_ALL` 会挡住标量线程并串行读/拆/写/下一段 cube，scalar 自旋占 37%，吞吐只有约 27 GB/s。
- **为什么选单缓冲 MTE3_MTE2 链 + 双缓冲四令牌**：单缓冲链最简单、易证明，先证明数据流与数学正确；双缓冲把读/拆/写重叠，探针吞吐从约 27 GB/s 提到 39.1 GB/s（0.205 ns/el，微基准观测量，来源平台 310b）。
- **被放弃的早期写法**：在 cube kernel 里把 V 族事件与延迟 `evPk` 混用、块末再加一次 `PIPE_ALL`（在打包器末尾再加一次 `PIPE_ALL` 的对照构建）仍全错——坏数据在打包器内部，说明阶段令牌缺失而不是 `evPk` 延迟问题；后来按完整槽位依赖重写后才通过。
- **没有采用 `DataCopy` 满块替代 `DataCopyPad`**：`tok_dc` 与 `tok_double` 吞吐相同（38.2 vs 38.3 GB/s），保留为可选路径但不设专门分支收益。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- **为什么当时选独立 kernel**：同一时期在 cube kernel 内把向量事件与搬运重叠的 5 轮尝试都数值错，而 3 号纯向量 kernel 的 `SplitHL` 板上全量门 50/50 → 把拆分搬出去似乎是最安全的已验证形态。
- **为什么批处理仍失败**：批处理把发射数从 504 降到 128，墙钟从 2.55× 降到 1.85×，但设备侧串行拆分的固定地板（与现路线全程同量级）+ cube 部分无法被批处理消除。
- **为什么回退**：本路线不采纳，树逐字回退到合并树并重建（`.so` 逐位复现），保留 `gmm_kernel_v6.h` 作构件（无 include）。
- **后续转折**：后续环形引擎证明在同一 cube kernel 内补齐槽位依赖后向量事件可以正确工作（单 launch 环形引擎成立），进一步说明独立 kernel 路线本来就不必走；它的失败证据仍对「多 launch 拆分」有参考价值。

## 系统信息

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件：`2_GroupedMatmul/kernel/gmm_kernel_v5.h`（`SplitF32RunIntoTok`、`SplitF32Tok`、`SplitF32WholeTok`）、`kernel/gmm_entries.cpp`（`p_split` 探针入口）、`probe_split.py`。
- 参考实现：`2_GroupedMatmul/kernel/versions/bmm_kernel_v36.h` 的 `BMM::SplitF32Run`（与 `SplitF32RunInto` 同 CH、同指令序列）。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件：`2_GroupedMatmul/kernel/gmm_kernel_v6.h`（`SplitTok`/`GmmSegCube`/`AddF32Run`/`FillZeroRun`，无路由）、`kernel/gmm_entries.cpp`（`gmm_v6_vec`/`gmm_v6_cube`/`p_null`/`p_splitv`/`p_splito`）、`torch_binding.cpp`（`gmm_v6` host 循环）、`probe_v6time.py`。
- 关键 shape：Case 20（A=(80,64144)、B=(10,64144,128)，B fp32 约 328 MB）。

## 完整代码

修复前（第一次令牌化，逐字摘自上一步代码走查的最小复现版本，仅 `MTE2_V`/`V_MTE3`，缺循环携带依赖）：

```cpp
// Token-pipelined twin of SplitF32RunInto for the production path (6e perf round 1): the per-chunk
// PIPE_ALL sledgehammers are replaced by the two unavoidable stage tokens (MTE2_V after the GM->UB
// read, V_MTE3 before the UB->GM writes), so chunk i+1's MTE2 read overlaps chunk i's MTE3 write and
// the caller's next stage overlaps the whole pack. FIRE-AND-FORGET: returns with the last writes still
// in flight; the caller must Set its evPk (MTE3_MTE2) right after — it fires when those writes drain —
// and the cube's first B Nd2Nz Waits it. Identical math to SplitF32RunInto (bit-identical planes).
__aicore__ inline void SplitF32RunIntoTok(GM_ADDR src, GM_ADDR hi, GM_ADDR lo, int64_t n,
                                          TBuf<TPosition::VECCALC>& ubX, TBuf<TPosition::VECCALC>& ubT,
                                          TBuf<TPosition::VECCALC>& ubH, TBuf<TPosition::VECCALC>& ubL,
                                          TEventID evRd, TEventID evWr)
{
    constexpr int32_t CH = 16384;
    GlobalTensor<float> xGm;
    xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(src));
    GlobalTensor<half> hiGm, loGm;
    hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
    loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
    LocalTensor<float> x = ubX.Get<float>();
    LocalTensor<float> t = ubT.Get<float>();
    LocalTensor<half> h = ubH.Get<half>();
    LocalTensor<half> l = ubL.Get<half>();
    for (int64_t base = 0; base < n; base += CH) {
        const int64_t rem = n - base;
        const int32_t cnt = static_cast<int32_t>(rem < CH ? rem : CH);
        DataCopyPad(x, xGm[base], DataCopyExtParams{1, static_cast<uint32_t>(cnt * 4), 0, 0, 0},
                    DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
        SetFlag<HardEvent::MTE2_V>(evRd);
        WaitFlag<HardEvent::MTE2_V>(evRd);
        Cast(h, x, RoundMode::CAST_RINT, cnt);
        PipeBarrier<PIPE_V>();
        Cast(t, h, RoundMode::CAST_NONE, cnt);   // f32(hi), exact
        PipeBarrier<PIPE_V>();
        Sub(t, x, t, cnt);
        PipeBarrier<PIPE_V>();
        Cast(l, t, RoundMode::CAST_RINT, cnt);
        SetFlag<HardEvent::V_MTE3>(evWr);
        WaitFlag<HardEvent::V_MTE3>(evWr);
        DataCopyPad(hiGm[base], h, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
        DataCopyPad(loGm[base], l, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
    }
}
```

修复后单缓冲（verbatim，`gmm_kernel_v5.h`）：

```cpp
// Token-pipelined TWIN of SplitF32RunInto (stage 6g step 1). 6e's five failed rounds are now pinned on a
// missing loop-carried dependency: the old version ordered MTE2->V, V->MTE3 and MTE3->V, but NOT
// "V finished reading x before the next MTE2 read overwrites x" (the scalar thread just queues commands on
// each pipe; nothing stopped iteration i+1's DataCopyPad(x) from landing while V still read x of i — and
// s6e9's trailing PIPE_ALL sits outside the loop so it could not help).
// This first step is the 3 号 SplitHL chain (proven standalone, full gate 50/50): ONE MTE3_MTE2 flag carries
// "previous piece's ring writes drained" -> next piece's MTE2 read may start. Because the writes drain only
// after V finished both the x read and the h/l writes, that single loop-carried flag also orders the x and
// h/l buffer reuse. Still fully serial per piece (3 号's chain), and bit-identical math to SplitF32RunInto.
// Caller owns the event IDs and drains the final MTE3_MTE2 Set with WaitFlag<MTE3_MTE2>(ev32).
__aicore__ inline void SplitF32RunIntoTok(GM_ADDR src, GM_ADDR hi, GM_ADDR lo, int64_t n,
                                          TBuf<TPosition::VECCALC>& ubX, TBuf<TPosition::VECCALC>& ubT,
                                          TBuf<TPosition::VECCALC>& ubH, TBuf<TPosition::VECCALC>& ubL,
                                          TEventID ev2v, TEventID evv3, TEventID ev32)
{
    constexpr int32_t CH = 16384;
    GlobalTensor<float> xGm;
    xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(src));
    GlobalTensor<half> hiGm, loGm;
    hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
    loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
    LocalTensor<float> x = ubX.Get<float>();
    LocalTensor<float> t = ubT.Get<float>();
    LocalTensor<half> h = ubH.Get<half>();
    LocalTensor<half> l = ubL.Get<half>();
    bool first = true;
    for (int64_t base = 0; base < n; base += CH) {
        const int64_t rem = n - base;
        const int32_t cnt = static_cast<int32_t>(rem < CH ? rem : CH);
        if (!first) {
            WaitFlag<HardEvent::MTE3_MTE2>(ev32);   // previous writes (and its V) drained
        }
        first = false;
        DataCopyPad(x, xGm[base], DataCopyExtParams{1, static_cast<uint32_t>(cnt * 4), 0, 0, 0},
                    DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
        SetFlag<HardEvent::MTE2_V>(ev2v);
        WaitFlag<HardEvent::MTE2_V>(ev2v);
        Cast(h, x, RoundMode::CAST_RINT, cnt);
        PipeBarrier<PIPE_V>();
        Cast(t, h, RoundMode::CAST_NONE, cnt);
        PipeBarrier<PIPE_V>();
        Sub(t, x, t, cnt);
        PipeBarrier<PIPE_V>();
        Cast(l, t, RoundMode::CAST_RINT, cnt);
        SetFlag<HardEvent::V_MTE3>(evv3);
        WaitFlag<HardEvent::V_MTE3>(evv3);
        DataCopyPad(hiGm[base], h, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
        DataCopyPad(loGm[base], l, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
        SetFlag<HardEvent::MTE3_MTE2>(ev32);
    }
}
```

双缓冲 `SplitF32Tok` 的槽位依赖（verbatim，类头注释与 Init）：

```cpp
// Double-buffered token-pipelined splitter (stage 6g step 2). Two slots of x/h/l (CH = 8192 each) with a
// complete loop-carried dependency set:
//   MTE2_V(rd[q]) : this piece's x[q] read landed before V consumes it
//   V_MTE2(xf[q]) : V finished reading x[q] -> MTE2 may overwrite x[q] (two pieces later)
//   V_MTE3(vw[q]) : V finished writing h[q]/l[q] -> MTE3 may read them
//   MTE3_V(wd[q]) : MTE3 finished writing h[q]/l[q] from GM -> V may overwrite them (two pieces later)
// t is shared by both slots: it is only touched by the in-order V pipe, and every piece has a PIPE_V
// barrier before Cast(t, ...) that also orders the previous piece's last read of t.
// FIRE-AND-FORGET: on return the last UB->GM writes may still be in flight. If setDone, the MTE3 pipe sets
// evDone (MTE3_MTE2) after its last write (the cube's first B Nd2Nz Waits it). If waitSlotFree, the MTE3
// pipe first Waits evSlotFree (MTE2_MTE3: the cube finished reading this ring slot).
// State persists across Run() calls (the UB buffers are reused by later slabs); call Drain() once at the
// end of the launch so no flag leaks across the launch boundary.
class SplitF32Tok {
public:
    static constexpr int32_t CH = 8192;

    __aicore__ inline void Init(TPipe& pipe,
                                TBuf<TPosition::VECCALC>& bx0, TBuf<TPosition::VECCALC>& bx1,
                                TBuf<TPosition::VECCALC>& bt,
                                TBuf<TPosition::VECCALC>& bh0, TBuf<TPosition::VECCALC>& bh1,
                                TBuf<TPosition::VECCALC>& bl0, TBuf<TPosition::VECCALC>& bl1)
    {
        x_[0] = bx0.Get<float>();
        x_[1] = bx1.Get<float>();
        t_ = bt.Get<float>();
        h_[0] = bh0.Get<half>();
        h_[1] = bh1.Get<half>();
        l_[0] = bl0.Get<half>();
        l_[1] = bl1.Get<half>();
        rd_[0] = pipe.AllocEventID<HardEvent::MTE2_V>();
        rd_[1] = pipe.AllocEventID<HardEvent::MTE2_V>();
        xf_[0] = pipe.AllocEventID<HardEvent::V_MTE2>();
        xf_[1] = pipe.AllocEventID<HardEvent::V_MTE2>();
        vw_[0] = pipe.AllocEventID<HardEvent::V_MTE3>();
        vw_[1] = pipe.AllocEventID<HardEvent::V_MTE3>();
        wd_[0] = pipe.AllocEventID<HardEvent::MTE3_V>();
        wd_[1] = pipe.AllocEventID<HardEvent::MTE3_V>();
        xUsed_[0] = xUsed_[1] = false;
        hlUsed_[0] = hlUsed_[1] = false;
        seq_ = 0;
    }
```

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

独立向量 kernel 的设计（verbatim，`gmm_kernel_v6.h` 文件头）：

```cpp
/**
 * gmm_kernel_v6.h — Stage 6F ring round 2, task 1: the fp32 hi/lo split leaves the cube kernel.
 *
 * 6e/6f verdict: inside a kernel that also runs Mmad, NO verified sync exists between the vector split
 * stage and the MTE / cube stages (5 failed rounds, NOTE_stage6e.md). The proven working pattern for the
 * vector-side hard events (MTE2_V / V_MTE3 / V_MTE2 / MTE3_V) is a STANDALONE vector kernel (op 3
 * mmt_kernel.h, full gate 50/50). So the ring route becomes alternating launches on one stream:
 *   vec(op0)  : split the whole A into aHi/aLo + zero the C accumulator
 *   vec(op1)  : split B chunk kc of every group into ring slot kc%S  (+ cacc += cpart of the previous
 *               cube launch when it is the first vec of a new batch)
 *   cube      : consume the batch's slots (L2-resident, written moments ago), accumulate the batch's
 *               k-chunks in L0C per (group, tile), Fixpipe the partial (rows, N) fp32 to cpart
 *   vec(op2)  : C = cacc + cpart, rows after offsets[-1] zeroed
 * Cross-launch ordering on one stream replaces every pack<->cube token; inside the vec kernel the
 * split pipelines with per-q free tokens (the op-3 pattern). Accumulation across launches is bitwise
 * identical to the in-L0C chain: both compute fl(fl(...fl(p0+p1)+p2)...)+pc in the same order in fp32.
 */
```

host 批处理发射循环（verbatim，`torch_binding.cpp` 的 `gmm_v6`；仅注释中的绝对 host/设备墙钟数值按正文契约改成相对表述，函数体逐字未动）：

```cpp
// Stage 6F v6 (batched): the split in SEPARATE vector launches, ONE vec + ONE cube launch per batch of
// GMM_V6_B chunks (default 2; board: raw aclrtlaunch host-wall cost is large per launch, so per-chunk
// launching was wall-bound (~2.55x the ring route on Case 20); even ~100 launches leave ~1.85x — batch
// count must stay ~100).
// Same host guard as the ring; everything else falls through to the production dispatch gmm_v5.
// Ring = G slots, slot g = [hi B*KC*N][lo B*KC*N] halves (L2-resident: 2.5 MB at Case 20 with B=2).
at::Tensor gmm_v6(const at::Tensor& A, const at::Tensor& B, const c10::optional<at::Tensor>& offsets) {
    GmmShape s = gmm_shape(A, B, offsets);
    const bool skinny = use_skinny(s);
    const bool ringOK = (s.mode == 0 && !skinny && s.N % 16 == 0 && s.N <= 128 && s.K % 16 == 0 &&
                         s.K >= 2048 && static_cast<int64_t>(s.rows) * s.N > 1024);
    if (!ringOK) {
        return gmm_v5(A, B, offsets);
    }
    at::Tensor C = at::empty({s.rows, s.N}, s.A.options());
    constexpr int32_t KC = 256;
    const int32_t chunks = static_cast<int32_t>((s.K + KC - 1) / KC);
    int32_t Bt = 2;
    if (const char* e = getenv("GMM_V6_B")) {
        Bt = atoi(e);
    }
    if (Bt < 1) Bt = 1;
    if (Bt > chunks) Bt = chunks;
    const int64_t nA = static_cast<int64_t>(s.rows) * s.K;
    const int64_t wElems = 2 * nA + static_cast<int64_t>(s.G) * 2 * Bt * KC * s.N;
    at::Tensor W = at::empty({wElems}, s.A.options().dtype(at::kHalf));
    at::Tensor CP = at::empty({2, s.rows, s.N}, s.A.options());
    void* cacc = CP.data_ptr();
    void* cpart = static_cast<char*>(CP.data_ptr()) + static_cast<int64_t>(s.rows) * s.N * 4;
    void* stream = c10_npu::getCurrentNPUStream().stream(true);
    const int32_t rows = s.rows, N = s.N, K = s.K, G = s.G;
    uint32_t rc = aclrtlaunch_gmm_v6_vec(kBlockDim, stream, s.A.data_ptr(), s.B.data_ptr(), s.offs.data_ptr(),
                                         W.data_ptr(), cacc, cpart, C.data_ptr(), rows, N, K, G, Bt, 0, 0, 0);
    TORCH_CHECK(rc == 0, "gmm_v6_vec op0: aclrtlaunch failed code=", static_cast<int64_t>(rc));
    for (int32_t kc0 = 0; kc0 < chunks; kc0 += Bt) {
        const int32_t kcb = (kc0 + Bt <= chunks) ? Bt : (chunks - kc0);
        const int32_t op = (kc0 > 0) ? 3 : 1;
        rc = aclrtlaunch_gmm_v6_vec(kBlockDim, stream, s.A.data_ptr(), s.B.data_ptr(), s.offs.data_ptr(),
                                    W.data_ptr(), cacc, cpart, C.data_ptr(), rows, N, K, G, Bt, op, kc0, kcb);
        TORCH_CHECK(rc == 0, "gmm_v6_vec op1: aclrtlaunch failed code=", static_cast<int64_t>(rc));
        rc = aclrtlaunch_gmm_v6_cube(kBlockDim, stream, W.data_ptr(), s.offs.data_ptr(), cpart,
                                     rows, N, K, G, kc0, kcb, Bt);
        TORCH_CHECK(rc == 0, "gmm_v6_cube: aclrtlaunch failed code=", static_cast<int64_t>(rc));
    }
    rc = aclrtlaunch_gmm_v6_vec(kBlockDim, stream, s.A.data_ptr(), s.B.data_ptr(), s.offs.data_ptr(),
                                W.data_ptr(), cacc, cpart, C.data_ptr(), rows, N, K, G, Bt, 2, 0, 0);
    TORCH_CHECK(rc == 0, "gmm_v6_vec op2: aclrtlaunch failed code=", static_cast<int64_t>(rc));
    return C;
}
```

## 性能影响

- 拆分器独立吞吐探针观测量（n=8M fp32，r+w）：双缓冲令牌相对串行参考 `SplitF32Run` 约 1.45×（39.1/26.9 GB/s，0.205 vs 0.297 ns/el）；单缓冲令牌 27.1 GB/s 与串行持平（瓶颈在每块串行；来源平台：310b）。
- 环形引擎（Case 20，同进程墙钟）：首个全令牌 `GmmRingV2` 相对旧 `GmmRing` 约 0.61×、相对 v4 约 0.48×；后续跨块流水与快路径版本相对排序前第一版约 0.84–0.875×、相对旧 `GmmRing` 构建（跨构建）约 0.51×、相对 `gmm_v4` 约 0.40×（参照：旧 `GmmRing` / 排序前第一版 / `gmm_v4` 整平面路线；来源平台：310b；见[环形引擎快路径卡](ring_engine_pack_first_tilekcfast_fast_path.md)）。
- 小块（n=32768）墙钟受宿主/调度噪声主导，吞吐探针不能用小块下结论。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

同一算子里两条路线对比（Case 20，同一工具墙钟，板 90；参照：现同核 `gmm_v5` 环形路线）：

- `gmm_v6` 逐 chunk 504 launch：墙钟约为 gmm_v5 的 2.55×；
- 批处理 B=2（379 launch）：约 1.95–2.15×；B=4（128 launch）：约 1.85×（参照：同核 `gmm_v5` 环形路线；来源平台：310b）；
- 空 launch 探针观测量（p_null，含 torch 派发）：每 launch 墙钟为百微秒量级；代码注释同样记 raw aclrtlaunch host 侧为百微秒量级 → launch 数主导小批，但 B=4 后设备侧串行拆分主导；
- 独立串行拆分器（SplitHL 结构）拆 B≈328 MB 的探针/推算带宽观测量：约 13 GB/s 输入 / 26 GB/s r+w（8 B/el r+w 口径 ≈0.31 ns/元素），设备时间≈现环形路线全程的 1×。

## 验证信号

以下信号来自 310B 上 `p_split` 探针（与 `BMM::SplitF32Run` 逐字节对照）及环形引擎实测。

- 单缓冲令牌与双缓冲令牌在 n=8192/16384/17618/32768/28033/100000/123/1/17 上与 `p_split_ref` 各 20 次逐字节相同（`SPLIT_CHECK_ALL_PASS`）；参考与 CPU hi/lo 公式逐位相同。（来源平台：310b；证据等级：tool_observed）
- n=8M 探针吞吐观测量：参考 26.9 GB/s（0.297 ns/el）、单缓冲 27.1 GB/s、双缓冲 39.1 GB/s（0.205 ns/el）；后续 `tok_fused` 38.9 GB/s。（来源平台：310b；证据等级：tool_observed）
- 修复后环形引擎 `gmm_v7` 在 39 例网格两遍逐位一致（pass1 PASS 行与 `PROBE_ALL_PASS`），`ct20` PASS mr=1.000000；`off:88,2056,128,11` 等 K 尾形状 PASS。（来源平台：310b；证据等级：tool_observed）
- `probe_split check` 在加入 `tok_dc`（满块 DataCopy）后仍 `SPLIT_CHECK_ALL_PASS`（含 1/17/123 尾巴，×20）。（来源平台：310b；证据等级：tool_observed）

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

以下信号来自 310B 的 `probe_v6time.py` 墙钟（一次 synchronize 包一调用，n=20）与设备侧推算。

- 数据流正确性：`ct20/gmm_v6: PASS mr=1.000000 bad=0/10240`（B=1、B=2、B=4 三档均 PASS，含尾行清零）。（来源平台：310b；证据等级：tool_observed）
- 墙钟（同工具配对相对值）：`gmm_v6,1` 相对 `gmm_v5` 约 2.55×；`gmm_v6,2` 相对 `gmm_v5` 约 2.15×（另次约 1.95×）；`gmm_v6,4` 相对 `gmm_v5` 约 1.85×（参照：同核 `gmm_v5` 环形路线）。（来源平台：310b；证据等级：tool_observed）
- 空 launch 探针 `p_null`（n=200，含 torch 派发）的每 launch 墙钟为百微秒量级，504 次 launch 的累积发射墙钟足以解释相对现路线的 2.55×；独立 `p_splitv` 入口段错误（RC=139）未定位，拆分成本改用 ct20 B=4 的墙钟分解给出。（来源平台：310b；证据等级：tool_observed）

## 失效边界

- 本卡只验证「读→向量拆→写」与 cube 消费之间的完整槽位依赖；在本次开发中，把阶段令牌与很晚才 Set 的 `evPk` 混用、且把 `PIPE_ALL` 放在循环外（s6e9）仍会数值错误，说明阶段令牌没有在打包器内部成立——修复是去掉 `PIPE_ALL` 并补齐循环携带依赖，而不是靠末尾屏障。
- 早期还遇到「非 inline `__aicore__` 函数收 `bool&` 引用形参」导致 kernel 二进制注册失败（`RegisterAscendBinary mix ret 107000` → `aclrtlaunch code=507000`），与同步无关；该构建问题见工程轨，本卡改动用 `inline` + 指针/值传参规避。
- 超过单个 AI 核的事件/槽位限制时需控制槽数（本次开发中环槽上限 7 个/族，事件 id 池有限）。
- 未验证场景：多核（blockDim>1）、其他数据类型（本卡只针对 fp32→fp16 hi/lo）、其他芯片事件表语义。
- 未决项：早期有环预取与 `evPk` 延迟 Set 组合的具体失败机制没有完全钉到硬件队列语义层，只验证了补齐依赖后的实现正确。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- 判死对象是「按 k-chunk 拆成 ~500 次 launch」的形态；若总 launch 数只有个位数、且拆分已令牌流水化，收益模型会变（未验证）。
- 设备侧拆分地板数字基于该板上唯一的串行独立拆分器（SplitHL 结构）；若换成吞吐 ≥39 GB/s 的令牌拆分器，拆分时间可量级下降，但本次开发中该组合未在真实算子上跑通（仅独立探针通过）。
- 本次开发没有验证 p_splitv 单独入口段错误的根因（疑与 auto-gen stub 尾参有关），也未定位其与 gmm_v6_vec 内部同代码可跑的矛盾。
- 未验证场景：多核；其他 shape 的 launch 数分解（仅 Case 20）；其他 dtype。
- 未决项：`p_splitv` 单独 launch 段错误的是未决项（优先项：复现并追根因到机制层，若将来要复用独立拆分探针）。

## 坏实践

- 只保留 `MTE2_V` 与 `V_MTE3` 就去掉 `PIPE_ALL`：单缓冲下下一块 MTE2 会覆写仍在被 V 读的 x，下一块 V 会覆写仍在被 MTE3 写的 h/l，表现为跨运行误差不同的竞态错值（mr≈0、max_err 随运行变化）。
- 用块末 `PIPE_ALL` 兜底解决竞态：会串行化整条拆分链，探针吞吐退回约 27 GB/s。
- 用小块（32K）测拆分吞吐做性能结论：被宿主/调度噪声主导。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- 按每个 k-chunk 发两次 launch（vec+cube）：host 发射墙钟直接把性能拉到现路线 2.55 倍。
- 以为批处理能解决独立 kernel 的慢：批到 128 launch 仍 1.85 倍，因为设备侧串行拆分的地板≈现路线全程。
- 在独立向量 kernel 里用串行 `SplitHL`（探针口径约 0.31 ns/el，r+w 8 B/el）：比同核内双缓冲令牌拆分（r+w 口径 0.205–0.297 ns/el，对应约 39/27 GB/s）慢且没有可重叠对象。

## 误诊

- 第一版只加了 MTE3_V 后出现 `aclrtlaunch code=507000` + `RegisterAscendBinary mix ret 107000`，一度被归因为「dav-m300 AI 核没有 V 族事件」；后续定位根因是非 inline `__aicore__` 函数收 `bool&` 形参导致二进制注册失败，V 族事件在 3002 的单独向量 kernel 与正确配对的 cube kernel 里都可用。该误诊已被协调者更正，不应作为平台事实沿用。

### 补充案例：拆分独立成向量 kernel：launch 与串行拆分裂解

- 该路线立项时的前提是「在同时做 Mmad 的 kernel 里没有任何已验证的向量同步手段」；后续环形引擎之后这一前提被修正——向量事件与 cube 在同核内补齐完整槽位依赖后可以正确工作（见本卡主文〈解决配方〉），因此「拆分必须独立成 kernel」的动机本身也不成立。独立 kernel 路线仍作为「多 launch 拆分」的负结果保留。
