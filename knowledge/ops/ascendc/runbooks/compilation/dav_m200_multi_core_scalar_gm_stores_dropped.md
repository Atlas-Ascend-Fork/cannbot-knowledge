---
type: Runbook
title: "dav-m200 多核标量 GM 写并发丢失"
description: "on dav-m200, multi-core scalar GM stores are silently dropped under concurrency, even with per-core exclusive 32B datablocks"
tags:
- task.debugging
- topic.compilation
status: stable
sources: []
created_at: "2026-09-16T00:00:00Z"
updated_at: '2026-12-07T03:06:41Z'
platforms: ["310p"]
---

> **来源说明（2026-10-15）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；按社区评审要求降为 draft，待补可复核来源后回升。（2026-12-07 batch3 合并：以新增 310P trace 的 tool_observed 信号增量补充并重新发布为 stable，新证据见增量实例节与《验证信号》。）
# dav-m200 多核标量 GM 写并发丢失

> 关联：同一 PB-124 主题已由既有卡 [pb_124_on_dav_m200_multi_core_scalar_gm_stores_are_sile.md](pb_124_on_dav_m200_multi_core_scalar_gm_stores_are_sile.md) 收录；本卡不再声明该 alias，仅作补充证据。

## 适用场景

- 适用平台与范围：soc=Ascend310P3（dav-m200）；CANN 9.0.0；op_class=all（blockDim>1 且多于一个核发出 scalar-pipe GM 存储的 kernel，如按核暂存的 SetValue 尾）。
- 验证来源：soc=Ascend310P3；CANN 9.0.0（group_norm_silu 310p，2026-08-17 — DEVICE-RUN，benchmark-acceptance lane；常量输入探针 + 按核普查调试 kernel，3/3 复现）。
- 工程形态（batch3）：kernel 直调；per-row 标量结果（delta、scale、norm）需要写回 GM 的多核 kernel。
- API 路径（batch3）：`GlobalTensor::SetValue`、`DataCopy`（GM↔UB）、`ReduceSum`、`HardEvent::S_MTE3/MTE3_S`。
- 适用粒度（batch3）：`platform_wide`（dav-m200 多核标量 GM store 的通用约束）。
- 路线优先级（batch3）：GM 逐元素 `SetValue` 为 `banned`；UB 行缓冲 + 32B `DataCopy` 为 `recommended_fastpath`。
- 不适用/未验证场景（batch3）：单 block 且无并发的单标量写未验证；其他平台未验证。

**PB-124** — **on dav-m200, multi-core scalar GM stores are silently DROPPED under concurrency, even with per-core exclusive 32B datablocks** — 4 blocks scalar-storing to exclusive datablocks, one block's stores dropped 3/3 trials; not a flush delay; scalar GM LOADS unaffected. No fence fixes it (unlike the same-core, fenceable PB-123): the only safe rule is zero multi-core scalar GM stores — single-writer-per-32B-block ownership, aligned DataCopy-only stores. Device-proven justification for P-P201's block-0-only scalar tail. Unaligned DataCopy dst works standalone but not under concurrency — keep all GM addresses 32B-aligned, loads included. group_norm_silu 310p 2026-08-17 (DEVICE-RUN 68/68, det 68/68). Cross-ref [PB-123](dav_m200_scalar_store_mte3_sector_drops_32b_block.md), P-P201（A5Ops 绑定外部引用；本语料未收录目标）, CAND-M200-CROSS-PIPE-32B-BLOCK-RACE, [PB-105](dav_m200_datacopypad_unsupported_both_directions.md). [dav-m200/Ascend310P3, multi-core, silent-data-loss]

- Former A5Ops ID: `PB-124`
- Fusion disposition: `additive_new`

`applies_to: soc=Ascend310P3 (dav-m200); cann=9.0.0; bisheng=n/a; op_class=all (blockDim>1 kernels where MORE THAN ONE core issues scalar-pipe GM stores, e.g. SetValue tails staged per core)`
`verified_on: soc=Ascend310P3; cann=9.0.0 (group_norm_silu 310p, 2026-08-17 — DEVICE-RUN, benchmark-acceptance lane; constant-input probes + block-census debug kernels, 3/3 repro)`
`unverified_on: soc=Ascend910 (220x), Ascend950PR (351x) — do not transfer without re-probe`

- **Severity**: HIGH — silent store loss + run-to-run non-determinism; launch and sync return clean, the dropped region keeps its pre-launch bytes.
- **Symptom**: with 4 blocks each scalar-storing (`GlobalTensor.SetValue`) to *exclusive* 32B datablocks (no sharing, no MTE3 involvement), one block's stores were dropped 3/3 trials; with shared datablocks, random subsets of stores were dropped per run. Stable after 0.5 s + full sync — NOT a flush delay. Scalar GM **loads** are unaffected (multi-core gamma/beta `GetValue` loads verified across all 68 cases).
- **Scope clarification (vs PB-123 — read both before choosing a fix)**: PB-123 is a SAME-core ordering hazard (scalar store sharing a 64B sector with an in-flight MTE3 copy) that a `SetFlag/WaitFlag<HardEvent::MTE3_S>` fence DOES fix. PB-124 is a CROSS-core concurrency hazard on the scalar store path itself — no fence fixes it; the only safe rule is **no scalar GM stores from multiple cores, period**. Single-writer scalar stores remain OK: this PB is the device-proven reason P-P201's "block-0-only scalar tail" convention exists (one core scalar-stores, the rest use aligned DataCopy), upgrading that convention to a necessity. It also explains the PB-106-adjacent "multi-core scalar" folklore (CAND-DAV-M200-SCALAR-READ-STALE-MULTICORE is the read-side sibling).
- **Fix (shipped recipe)**: zero scalar GM stores in multi-core kernels. Single-writer-per-32B-block ownership: every GM output block is written by exactly one aligned `DataCopy`; ragged row head/tail handled by aligned loads + UB lane-picking, never by element-wise `SetValue`. Corollary on alignment: an element-unaligned `DataCopy` dst works STANDALONE on dav-m200 (probe: dst elem-offset 4 fp32 = byte 16 landed 32/32 values) but must NOT be trusted under concurrency (v1's unaligned stores + concurrent scalar stores to the same 32B block lost data) — keep ALL DataCopy GM addresses 32B-aligned, loads included.
- **Detection rule for future ops**: multi-core m200 kernel with per-core scalar GM stores + flaky large-diff holes that move across reruns → this class. Bisect with constant-input probes (each core stores a distinct constant to its exclusive region, census what landed) before theorizing about fences.
- **Concrete anchor**: `workspace/group_norm_silu/kernel/group_norm_silu_kernel.h` (v2 shipped form — block-ownership partition, aligned DataCopy-only stores; workspace scratch, gitignored).
- **Evidence**: group_norm_silu 310p (2026-08-17, Ascend310P3/dav-m200, CANN 9.0.0, benchmark-acceptance lane, DEVICE-RUN): v1 (scalar GM store tails + element-unaligned DataCopy dst) failed det with large/garbage diffs on 41/68 cases; on-device bisect isolated the multi-core scalar-store drop (exclusive-datablock probe, 3/3). v2 rewrite (zero scalar GM stores, single-writer ownership) → 67/68; remaining case-63 nondeterminism was the separate staged-buffer fence class (CAND-DAV-M200-STAGED-BLOCK-FENCE-SET) → 68/68 PASS, det 68/68 bit-identical, max_abs_diff 3.9e-3 (fp16 ULP), 6/68 bit-exact (`workspace/group_norm_silu/failures_ledger.md` precision iters 1-2, `workspace/group_norm_silu/verification.json`).
- **Other instances (predicted)**: any multi-core dav-m200 kernel tempted to use `SetValue` for ragged tails, per-core variable-length outputs, scalar scatter/epilogues — scatter tails, string/categorical encoders, ragged-batch norm reductions, per-core count-prefix writes.
- **Cross-ref**: PB-123 (the same-core MTE3↔scalar-store ordering sibling — fenceable, different fix), P-P201 (block-0 scalar tail convention — this PB is its justification), CAND-M200-CROSS-PIPE-32B-BLOCK-RACE (cross-core S-vs-MTE3 tear on a SHARED 32B block — PB-124 drops stores even on EXCLUSIVE blocks), PB-105 (no DataCopyPad — why tails are tempting here), CAND-DAV-M200-SCALAR-READ-STALE-MULTICORE (read-side sibling). backend=ascendc.

- **Evidence (2nd op, independent probe)**: reduce_sum 310p (2026-08-17, CANN 9.1.0) — dedicated multi-core probe reproduced the drop at blockDim 4/8 (~50% of disjoint 32B-separated scalar stores lost, run-varying, silent rc==0) while blockDim ≤ 2 landed reliably in the same probe; multi-core scalar LOADS 100% reliable (store-direction-only, matching above). Additional data points: `SetFlag/WaitFlag<HardEvent::S_MTE3>` + trailing dummy MTE3 copy does NOT fix it, and `DataCacheCleanAndInvalid(ENTIRE_DATA_CACHE)` is an UNDEFINED SYMBOL on m200 (declared, not implemented — PB-105/PB-110 missing-API class). Shipped fix: all output via UB + vector DataCopy + host quantum-multiple over-alloc/narrow; 37/37 tier-1 PASS.

## 增量实例：BlockSparseAttnBwd 的 delta 多核标量 GM 写只有 t=0 生效

### 现象

整改 `100_BlockSparseAttnBwd` 时，`BsaDelta` kernel 负责对每个 query 行计算 `delta[t] = sum(dy[t,:] * o[t,:])`（fp32，每行一个标量）。第一版为“只写 4 字节”用了 GlobalTensor 标量写：

```cpp
// 最初还试过 DataCopy(dGM_[t], r_, d1) 且 d1.blockLen = 1（32B）
// 这会一次写 8 个 float，覆盖 delta[t+1..t+7]；改成标量写：
dGM_.SetValue(t, s);
```

调试打印显示 delta 只有第 0 个元素是正确值，`1..96` 全是 0（未写入）：

```text
Delta: only element 0 is written; elements 1..96 are 0 (never written).
```

循环本身覆盖了所有 t（`for (int64_t t = GetBlockIdx(); t < rows_; t += GetBlockNum())`，8 个 block 的 grid-stride），每行的 `dy/o` 读取和 `Mul+ReduceSum` 都正确；问题只在 GM 标量写。同一类问题在 `49_GlobalFilter` 的 `GfCmulMirror` 也出现过：用 GM 标量 SetValue 写 `mre/mim`，结果整段为 0。

### 根因

`GlobalTensor::SetValue(t, s)` 在 dav-m200 上的多 block、grid-stride 循环里不可靠：除第一个元素外的写没有落到 GM（或没有跨核可见）。这不是“循环没覆盖”（调试确认 t 全覆盖），也不是“值算错”（第 0 个元素正确）。

另一个尺寸陷阱：`DataCopy(dGM_[t], r_, d1)` 的最小传输单位是 32B（8 个 fp32），想“只写一个 float”做不到；`d1.blockLen = 1` 会覆盖 `delta[t..t+7]`，把后面的结果冲掉。

### 解决配方

before（逐元素 GM 标量写 / 32B 覆盖）：

```cpp
// 方案 A：DataCopy blockLen=1，一次写 8 个 float，覆盖邻居
DataCopyParams d1;
d1.blockCount = 1;
d1.blockLen = 1;
DataCopy(dGM_[t], r_, d1);

// 方案 B：GM 标量写，只有 t=0 生效
dGM_.SetValue(t, s);
```

after（8 行一组：标量结果先写 UB 的 `acc_`，再一次性 32B DataCopy）：

```cpp
class BsaDelta {
public:
    __aicore__ inline void Init(GM_ADDR dy, GM_ADDR o, GM_ADDR d, int64_t rows, int64_t H, int64_t D,
                                int64_t h, TPipe *pipe)
    {
        dyGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(dy));
        oGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(o));
        dGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(d));
        rows_ = rows; H_ = H; D_ = D; h_ = h;
        pipe_ = pipe;
        pipe->InitBuffer(bX_, 256 * sizeof(float));
        pipe->InitBuffer(bY_, 256 * sizeof(float));
        pipe->InitBuffer(bR_, 256 * sizeof(float));
        pipe->InitBuffer(bAcc_, 32);
        x_ = bX_.Get<float>();
        y_ = bY_.Get<float>();
        r_ = bR_.Get<float>();
        acc_ = bAcc_.Get<float>();
    }
    __aicore__ inline void Process()
    {
        DataCopyParams dp;
        dp.blockCount = 1;
        dp.blockLen = static_cast<uint16_t>(D_ * sizeof(float) / 32);
        dp.srcStride = 0;
        dp.dstStride = 0;
        DataCopyParams dp8;
        dp8.blockCount = 1;
        dp8.blockLen = 1;   // 8 floats = 32B
        dp8.srcStride = 0;
        dp8.dstStride = 0;
        const int32_t dv = static_cast<int32_t>(D_) <= 64 ? 64 : 128;
        const int64_t chunks = (rows_ + 7) / 8;
        for (int64_t c = GetBlockIdx(); c < chunks; c += GetBlockNum()) {
            for (int32_t k = 0; k < 8; ++k) {
                const int64_t t = c * 8 + k;
                float s = 0.0f;
                if (t < rows_) {
                    DataCopy(x_, dyGM_[(t * H_ + h_) * D_], dp);
                    DataCopy(y_, oGM_[(t * H_ + h_) * D_], dp);
                    Mte2ToV();
                    if (dv > static_cast<int32_t>(D_)) {
                        Duplicate(x_[static_cast<int32_t>(D_)], 0.0f, dv - static_cast<int32_t>(D_));
                        Duplicate(y_[static_cast<int32_t>(D_)], 0.0f, dv - static_cast<int32_t>(D_));
                        PipeBarrier<PIPE_ALL>;
                    }
                    Mul(x_, x_, y_, dv);
                    VSyncScalar();
                    ReduceSum(r_, x_, r_[64], dv);
                    VSyncScalar();
                    s = r_.GetValue(0);
                    VToMte2();   // next k's DataCopy reuses x_/y_
                }
                acc_.SetValue(k, s);
            }
            SToMte3();
            VToMte3();
            DataCopy(dGM_[c * 8], acc_, dp8);
            SetFlag<HardEvent::MTE3_S>(GetTPipePtr()->FetchEventID(HardEvent::MTE3_S));
            WaitFlag<HardEvent::MTE3_S>(GetTPipePtr()->FetchEventID(HardEvent::MTE3_S));
        }
    }
private:
    GlobalTensor<float> dyGM_, oGM_, dGM_;
    TBuf<TPosition::VECCALC> bX_, bY_, bR_, bAcc_;
    LocalTensor<float> x_, y_, r_, acc_;
    TPipe *pipe_{nullptr};
    int64_t rows_{0}, H_{1}, D_{1}, h_{0};
};
```

规则：

1. per-row 标量结果按 8 个一组累积到 UB（`acc_.SetValue(k, s)` 写 UB 是可靠的，因为紧接着由 DataCopy 读，且不跨 block）；
2. 每组一次 32B `DataCopy` 写 GM；
3. 写之前用 `S_MTE3` 保证标量写对 MTE3 可见，写之后用 `MTE3_S` 保证下一组覆盖 `acc_` 前本次写已完成；
4. 不要试图用 `DataCopy` 写小于 32B 的标量，也不要依赖 GM `SetValue` 做多 block 写；单 block 下 `SetValue` 偶然成功不构成可用证据。

### 设计决策

- 选择 8 行分块而不是逐行 DataCopy：32B 是 GM↔UB 的最小传输单位，8 个 fp32 正好一块；逐行写会覆盖邻居，逐元素 SetValue 又不可靠。
- 选择 UB `acc_` + DataCopy 而不是 `DataCopyPad`：后者在 m200 是 no-op（见 [DataCopyPad / DataCopyExtParams 不支持卡](pb_105_datacopypad_datacopyextparams_are_not_supported.md)）。
- 保留 `VSyncScalar()`（`V_S`）在 ReduceSum 之后：标量读向量结果需要 V→S 同步。

### 预防

- kernel 里出现 `GlobalTensor::SetValue` 写 per-row 结果，一律改成“积满 8 个/32B 后 DataCopy”。
- 写 delta/scale/norm 这类 per-row 标量时，先问“最小传输单位是多少”，不要假设能写 4 字节。
- 多 block grid-stride 循环里，避免任何依赖跨核可见性的标量 GM 写。

## 验证信号

来源：在 310P（Ascend310P3，dav-m200，CANN 9.0.0）上运行 `100_BlockSparseAttnBwd` 的 stage 对拍（case 0，b=0/h=0），比较 kernel 的 delta 与 PyTorch 参考。

- before：`Delta: only element 0 is written; elements 1..96 are 0 (never written)`（来源平台：310p；证据等级：tool_observed）。
- after：`delta mine[:6] [-24.50634002685547, -13.443614959716797, -19.120664596557617, -1.6137480735778809, -5.0951762199401855, -31.528318405151367]` 与 `delta ref` 逐元素相同；`delta mine mean -9.963522911071777 ref mean -9.963522911071777`（来源平台：310p；证据等级：tool_observed）。
- 同一轮 P（softmax 概率）也从“行和 16.4”恢复到“行和 1.000035”，`|P-Pref|` 最大约 1.1e-5（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡只覆盖 per-row 标量结果的**多 block** 写；单 block、单元素的 GM SetValue 是否可用未验证，且即使单 block 偶然成功也不应依赖。
- 8 行分块假设 `rows` 可以是任意值，最后一块不足 8 行时写出的 32B 会包含 `acc_` 中未更新的 lane（初值 0 或上一次的值）；如果 GM 目标区域后面有 live 数据，必须确保写范围不越界，或在 host 侧把 delta buffer 按 8 对齐分配。
- 未验证其他 CANN 版本是否修复了 GM SetValue 的可见性。

**未决项**：

1. 用最小 kernel 复现“GM SetValue 只有 t=0 生效”，确认是标量 cache 未刷还是跨核可见性问题；尝试 `DataCacheCleanAndInvalid` 是否能让 SetValue 可用。
2. 验证最后一块不足 8 行时的越界风险，并在 host 侧把 delta buffer 至少 pad 到 8 的倍数。
3. 检查 49 的 `GfCmulMirror` 是否也有同型的 GM SetValue 丢值。

## 坏实践

- `dGM_.SetValue(t, s)` 在多 block grid-stride 循环里写 per-row 结果。
- `DataCopy(dGM_[t], r_, blockLen=1)` 以为只写 1 个 float，实际写 8 个并覆盖邻居。
- 用“单 block `SetValue` 偶然成功”当证据；本卡的失败面正是多 block 并发。
- 用 `at::zeros` 初始化 delta 后看到“大部分是 0”，误以为“这些行的 delta 本来就是 0”。
