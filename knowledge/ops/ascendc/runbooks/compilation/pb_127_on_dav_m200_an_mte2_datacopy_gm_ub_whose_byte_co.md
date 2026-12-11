---
type: Runbook
title: "dav-m200 DataCopy 非 32B 整倍丢尾：前缀+尾块"
description: "非 32B 对齐字节数的行加载跑得动但精度坏，误差阶梯随超出末个量子的字节数放大，fp16 可出 NaN；32B 对齐前缀 + 标量尾（路线 A）或末尾 8 元素重叠尾块（路线 B）按消费端选择。"
tags: [task.debugging, topic.data_movement.data_copy, topic.compute.elementwise.type_conversion, topic.compilation, topic.programming_model.execution_unit.scalar]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: "2026-12-07T02:23:26Z"
platforms: ["310p"]
aliases: ["PB-127", "DataCopy"]
---

# dav-m200 DataCopy 非 32B 整倍丢尾：前缀+尾块

`applies_to: soc=Ascend310P3 (dav-m200, __CCE_AICORE__=200); cann=9.0.0; bisheng=n/a; op_class=all (any GM→UB row/window copy with arbitrary row length)`
`verified_on: soc=Ascend310P3; cann=9.0.0 (23_HyenaFftSizePaddingRfft, 2026-09-05 — binary discrimination over 9 S-values × 3 dtypes, DEVICE-RUN)`
`unverified_on: soc=Ascend950PR, Ascend910_V220 (PB-22 documents the 220x per-TBuf 32B LIMIT — a different symptom; V351 DataCopyPad evidence inside PB-22 suggests unaligned handling differs there; exact unaligned-count behavior unmeasured)`

- **Severity**: CRITICAL (silent wrong data — the consumer reads stale window bytes; no error, no assert).
- **Symptom**: row loads with unaligned byte counts run clean but fail precision in a magnitude ladder that tracks how far past the last 32B quantum the row ends: fp32 S=100 (400B) max|dR|=1.75e+02; S=98 (392B) 4.5e-1; fp16 S=200 (400B) NaN; EVERY 32B-aligned S passed at 1e-8. The bf16 scalar-load path was immune at all S (it never uses bulk MTE2).
- **Mechanism**: the device-level manifestation of OL-561's clause-3 header contract — unaligned counts are silently rounded DOWN, so the sub-32B tail of the destination window is never written and keeps stale bytes. Distinct from PB-22 (220x: counts >32B truncate to the first 32B regardless of alignment): here an aligned count of ANY size is fine; only the count's 32B alignment matters.
- **Fix**: bulk-copy only the 32B-aligned prefix — `fullElems = S/8*8` (fp32) / `S/16*16` (fp16) — and scalar-widen the tail elements from `__gm__` (`23_HyenaFftSizePaddingRfft/kernel/hyenarfft_kernel.h:583-596 [snippet-unavailable: source workspace not on this box]`). This also avoids the GM overread a padded full-row copy would do at row ends. PB-105: no `DataCopyPad` on dav-m200 to absorb the tail natively.
- **Evidence**: 23_HyenaFftSizePaddingRfft 310p (2026-09-05, failures_ledger precision iter 2 — the two `v220_prebuild_check` warnings at LoadRow flagged exactly these sites): binary discrimination matrix 9 S-values × 3 dtypes as above; post-fix 49/49 PASS_T1 strict + 78/78 edge vs recomputed fp64 (`23_HyenaFftSizePaddingRfft/verification.json`; `23_HyenaFftSizePaddingRfft/failures_ledger.md:8`).
- **Other instances (predicted)**: any variable-row-length GM→UB staging on dav-m200 (varlen packing, ragged tails, attention row windows); same construction discipline as CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL's 256B-quantum rule, here derived from the violating side.
- **Cross-ref**: [`OL-561`](ol_561_the_per_soc_datacopy_impl_header_is_the_alignmen.md) (the impl-header contract this confirms on device), [`PB-22`](pb_22_mte2_datacopy_on_v220_cann_9_0_0_has_32_byte_8_fp3.md) (220x 32B limit — the sibling rule), [`PB-105`](pb_105_datacopypad_datacopyextparams_are_not_supported.md) (no DataCopyPad on dav-m200), CAND-DAV-M200-RAGGED-TAIL-IN-KERNEL. backend=ascendc.

## 现象

本卡原本记录的是 23_HyenaFftSizePaddingRfft 的「非 32B 对齐字节数」失败：fp32 S=100（400B）max|dR|=1.75e+02、S=98（392B）4.5e-1、fp16 S=200（400B）NaN，32B 对齐的 S 全部 1e-8 通过。合并补充的两条 310P 轨迹把它扩展成行式 softmax/归一化的通用尾块问题：

- DAModule 的行式 softmax（`DmScaledSoftmax`）与 CrissCrossAttention 的 `cc_softmax`：行宽 `N=H*W ∈ {16..5041}`、`h,w ∈ {5..23}` 几乎都不是 8 的倍数；直接按 `rowLen` 发 `DataCopy` 会触发 507015 `burst num incorrect`，按 `padCR` 补齐读会在行尾越界 fault；且本平台没有可用的 `DataCopyPad`，标量 UB 写又不可靠。
- 因此同一 32B 量子约束下出现两条可用路线：①对齐前缀 + 标量尾（既有配方）；②对齐前缀 + 末尾 8 元素重叠尾块（合并补充的配方，供行式归约/softmax 使用）。两条是竞争路线，按消费端与 dtype/形状选用，不互相覆盖。

CrissCrossAttention 的 `gamma=1` 结构自检首轮只过 4/10：

```
[gamma=1 case 12] [1, 32, 13, 13] float32: matched=0.964497 maxabs=1.284e-01 pass=False
STRUCTURAL 4/10
```

用探针直接对拍 `cc_softmax` kernel 的中间输出与 numpy 参考：

```
b=1 h=13 w=13: aH maxerr 1.529e-01 aW maxerr 1.134e-07
  worst aH idx (12, 5, 5) ours 0.15289962 ref 0.0
b=1 h=9 w=11: aH maxerr 3.805e-01 aW maxerr 4.948e-08
  worst aH idx (6, 6, 6) ours 0.3805065 ref 0.0
b=2 h=8 w=8: aH maxerr 6.208e-01 aW maxerr 6.188e-08
  worst aH idx (8, 3, 3) ours 0.6208096 ref 0.0
```

特征非常明确：`aW` 正确到 1e-7；`aH` 只在 diag（j==hi）错，且 `h=13` 时错误索引从 5 开始——正好是尾块的起点 `h-8=5`。`hi=0` 的 diag 看似正确，进一步误导了定位。

## 适用场景

- 工程形态：kernel 直调（AscendC kernel），任意行宽的 GM→UB `DataCopy`；行式 softmax/归一化/归约。
- API 路径：`DataCopy`（MTE2/MTE3）、`ReduceMax`/`ReduceSum`、`Muls`/`Exp`/`Cast`；host 构造掩码行。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：operator_family（任意行宽 32B 对齐搬运）。
- 路线优先级：recommended_fastpath（前缀 + 尾块）；其中「标量尾」与「重叠尾块」是两条竞争路线，按下方条件选用。
- 明确不适用/未验证：`rowLen < 8`；`total < 32B 量子`；fp16 需把量子改为 16 个元素；310P 上无 `DataCopyPad`（PB-105）。

## 解决配方：两条路线并列（按消费端选择）

### 路线 A（既有）：32B 对齐前缀 + 标量尾

- 做法：`fullElems = S/8*8`（fp32）/ `S/16*16`（fp16），只 bulk-copy 对齐前缀；尾部不足一个量子的元素从 `__gm__` 标量读取并写入 UB/结果（`23_HyenaFftSizePaddingRfft/kernel/hyenarfft_kernel.h:583-596`，源码工作区不在本机，snippet-unavailable）。
- 优点：不需要重叠块，不改归约；写回/消费路径简单。
- 选用条件：尾部消费者能接受标量路径，或该 kernel 不依赖「标量 UB 写对向量管可见」；已验证于 HyenaFft（49/49 PASS_T1 strict + 78/78 edge vs recomputed fp64）。
- 风险边界：310P 的标量 UB 写与向量读之间存在可见性问题（见下）；若尾部要参与向量归约/softmax，优先选路线 B。
- 仍需遵守：不能按 `padCR` 无条件补齐读（行尾越界会 fault）。

### 路线 B（合并补充）：32B 对齐前缀 + 末尾 8 元素重叠尾块

- 做法（fp32，行宽 `rowLen`）：`rowAligned_ = rowLen & ~7`；`overlap_ = 8 - (rowLen - rowAligned_)`（`rowLen % 8 == 0` 时为 8）。前缀 `[0, rowAligned_)` 的 count=`rowAligned_`（8 的倍数）；尾块 `[rowLen-8, rowLen)` 的 count=8；两段并集覆盖整行，重叠区 `[rowLen-8, rowAligned_)` 有 `overlap_` 个元素。
- 归约用集合恒等式：`max = max(max(prefix), max(tail))`；`sum = sp + st - sOver`，其中 `sp` 是前缀的 exp 和，`st` 是尾块 8 个元素的 exp 和，`sOver` 是尾块中属于重叠区的前 `overlap_` 个元素的 exp 和；`overlap_ == 8` 时 `sOver = st`。
- 写回先写前缀、再写尾块；尾块用同一分母重算，幂等覆盖重叠区。
- 选用条件：行式 softmax/归一化/归约；`rowLen >= 8`；需要避免标量 UB 写（310P 标量写不可靠）；310P 无 `DataCopyPad`。
- 代价：归约要扣重叠区；任何逐列属性（掩码/scale/位置编码）必须在重叠区的两份表示上同时施加（见路线 C）。
- 已验证：DAModule 全量 50/50；CrissCrossAttention `cc_softmax` 与 numpy 对拍 4e-8 量级；DAModule smoke 5/5。

### 路线 C（路线 B 的必要配套）：重叠列的逐列掩码两处同写

CrissCrossAttention 的 `cc_softmax` 把每个逻辑行拆成「对齐前缀 `[0,hA)`」+「末尾 8 元素重叠块 `[h-8,h)`」。落在 `[h-8,hA)` 的列在行缓冲里出现两份：前缀一份（列号=原列号）、尾块一份（列号=`hA + (hi-(h-8))`）。host 的 `build_diag_mask` 最初只按「列在前缀还是尾块」二选一写掩码。

before（单份写入）：

```cpp
    for (int64_t hi = 0; hi < h; ++hi) {
        const int64_t idx = (hi < hA) ? hi : (hA + (hi - (h - 8)));
        acc[hi][idx] = -1.0e10f;
    }
```

after（前缀与尾块两处都写）：

```cpp
    // A column that lives in the [h-8, h) window appears TWICE in the kernel's
    // row buffer (aligned prefix + overlapping 8-element tail block), so the
    // diagonal must be masked at BOTH representations.
    for (int64_t hi = 0; hi < h; ++hi) {
        if (hi < hA) {
            acc[hi][hi] = -1.0e10f;
        }
        if (hi >= h - 8) {
            acc[hi][hA + (hi - (h - 8))] = -1.0e10f;
        }
    }
```

host 端 `build_diag_mask` 的完整上下文：

```cpp
// Host-built diagonal mask rows (one row per hi, length hAligned+8).  Building
// this on the host keeps the kernel on a pure vector path: scalar UB writes are
// not reliably visible to the vector pipe on dav-m200 (see SESSION_TRACE E6).
at::Tensor build_diag_mask(int64_t h, const at::TensorOptions &opts)
{
    const int64_t hA = h & ~static_cast<int64_t>(7);
    const int64_t hLen = hA + 8;
    auto mcpu = at::zeros({h, hLen}, opts.device(at::kCPU).dtype(at::kFloat));
    auto acc = mcpu.accessor<float, 2>();
    for (int64_t hi = 0; hi < h; ++hi) {
        if (hi < hA) {
            acc[hi][hi] = -1.0e10f;
        }
        if (hi >= h - 8) {
            acc[hi][hA + (hi - (h - 8))] = -1.0e10f;
        }
    }
    return mcpu.to(opts.device());
}
```

判别式：错误只出现在 `aH` 的 diag、且起始索引为 `h-8`；`aW` 无重叠窗口（或窗口为空）时完全正确。

## 完整代码（路线 B：DmScaledSoftmax，fp32 终版）

```cpp
constexpr int32_t kMaxRow = 8192;    // per-row element budget (N <= 5041)

class DmScaledSoftmax {
public:
    __aicore__ inline void Init(GM_ADDR in, GM_ADDR out, int32_t rows, int32_t rowLen, float scale,
                                TPipe *pipe)
    {
        rows_ = rows;
        rowLen_ = rowLen;
        scale_ = scale;
        rowAligned_ = rowLen & ~7;
        overlap_ = 8 - (rowLen - rowAligned_);   // 8 when rowLen % 8 == 0
        inGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(in), static_cast<int64_t>(rows) * rowLen);
        outGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(out), static_cast<int64_t>(rows) * rowLen);
        pipe_ = pipe;
        pipe_->InitBuffer(qPre_, kMaxRow * sizeof(float));
        pipe_->InitBuffer(qTail_, 16 * sizeof(float));
        pipe_->InitBuffer(qWork_, 4096);
        pipe_->InitBuffer(qRed_, 256);
        pre_ = qPre_.Get<float>();
        tail_ = qTail_.Get<float>();
        work_ = qWork_.Get<float>();
        red_ = qRed_.Get<float>();
    }

    __aicore__ inline void Process()
    {
        const int32_t blk = static_cast<int32_t>(GetBlockIdx());
        const int32_t step = static_cast<int32_t>(GetBlockNum());
        for (int32_t r = blk; r < rows_; r += step) {
            DoRow(static_cast<int64_t>(r) * rowLen_);
        }
    }

private:
    __aicore__ inline void DoRow(int64_t rowOff)
    {
        const int32_t nA = rowAligned_;
        const int32_t nTail = 8;
        // ---- load aligned prefix + final overlapping 8-element block --------
        SetFlag<HardEvent::V_MTE2>(0);
        WaitFlag<HardEvent::V_MTE2>(0);
        if (nA > 0) {
            DataCopy(pre_, inGm_[rowOff], nA);
        }
        DataCopy(tail_, inGm_[rowOff + rowLen_ - nTail], nTail);
        SetFlag<HardEvent::MTE2_V>(0);
        WaitFlag<HardEvent::MTE2_V>(0);
        // ---- scale --------------------------------------------------------
        if (nA > 0) {
            Muls(pre_, pre_, scale_, nA);
        }
        Muls(tail_, tail_, scale_, nTail);
        PipeBarrier<PIPE_V>();
        // ---- max ----------------------------------------------------------
        float mx;
        ReduceMax(red_, tail_, work_, nTail);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        mx = red_.GetValue(0);
        if (nA > 0) {
            ReduceMax(red_, pre_, work_, nA);
            SetFlag<HardEvent::V_S>(0);
            WaitFlag<HardEvent::V_S>(0);
            const float m2 = red_.GetValue(0);
            if (m2 > mx) {
                mx = m2;
            }
        }
        // ---- exp + partial sums -------------------------------------------
        float sp = 0.0f;
        if (nA > 0) {
            Adds(pre_, pre_, -mx, nA);
            PipeBarrier<PIPE_V>();
            Exp(pre_, pre_, nA);
            PipeBarrier<PIPE_V>();
            ReduceSum(red_, pre_, work_, nA);
            SetFlag<HardEvent::V_S>(0);
            WaitFlag<HardEvent::V_S>(0);
            sp = red_.GetValue(0);
        }
        Adds(tail_, tail_, -mx, nTail);
        PipeBarrier<PIPE_V>();
        Exp(tail_, tail_, nTail);
        PipeBarrier<PIPE_V>();
        ReduceSum(red_, tail_, work_, nTail);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        const float st = red_.GetValue(0);
        float sOver = 0.0f;
        if (overlap_ > 0 && overlap_ < nTail) {
            ReduceSum(red_, tail_, work_, overlap_);
            SetFlag<HardEvent::V_S>(0);
            WaitFlag<HardEvent::V_S>(0);
            sOver = red_.GetValue(0);
        } else if (overlap_ >= nTail) {
            sOver = st;   // the whole tail block duplicates prefix columns
        }
        const float inv = 1.0f / (sp + st - sOver);
        // ---- normalize + store (prefix then idempotent overlapping tail) ---
        if (nA > 0) {
            Muls(pre_, pre_, inv, nA);
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(0);
            WaitFlag<HardEvent::V_MTE3>(0);
            DataCopy(outGm_[rowOff], pre_, nA);
        }
        Muls(tail_, tail_, inv, nTail);
        PipeBarrier<PIPE_V>();
        SetFlag<HardEvent::V_MTE3>(0);
        WaitFlag<HardEvent::V_MTE3>(0);
        DataCopy(outGm_[rowOff + rowLen_ - nTail], tail_, nTail);
        SetFlag<HardEvent::MTE3_V>(0);
        WaitFlag<HardEvent::MTE3_V>(0);
    }

    GlobalTensor<float> inGm_, outGm_;
    TBuf<TPosition::VECCALC> qPre_, qTail_, qWork_, qRed_;
    LocalTensor<float> pre_, tail_, work_, red_;
    TPipe *pipe_{nullptr};
    int32_t rows_{0}, rowLen_{0}, rowAligned_{0}, overlap_{0};
    float scale_{1.0f};
};
```

## 设计决策

- 路线 A vs 路线 B：两者都满足 32B 量子契约并避免 GM 越界；路线 A 简单但依赖标量尾，路线 B 用 8 元素重叠块让所有 DataCopy 都是 32B 倍数，代价是归约要扣重叠区、逐列属性要双写。不是谁替代谁，而是按消费端与形状选用。
- 选择「前缀 + 重叠尾块」而不是 `DataCopyPad`：310P 的该版本不支持 `DataCopyPad`（PB-105）；重叠块用普通 `DataCopy` 即可满足 32B 契约。
- 选择重叠重算而不是标量尾（路线 B 的适用理由）：标量 UB 写在 dav-m200 上可见性不可靠，且会引入逐元素分支；重叠块只有 8 个元素，成本可控。
- 重叠区从分母中扣除，而不是把尾块单独归一化：softmax 的分母是整行，两段必须共享同一个 `max` 与 `sum`；`sp + st - sOver` 是集合恒等式。
- 写回顺序固定为「先前缀、后尾块」，尾块幂等覆盖重叠区；这样前缀的写 count 与尾块的写 count 都是 8 的倍数，且尾块落在张量内。
- 掩码在 host 构造：标量 UB 写在本平台不可靠，且多轮重建结果逐位不变，曾把问题误导向「构建缓存」。
- 当前方案属 recommended_fastpath。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `46_DAModule/op_kernel/dm_kernels.cpp`（`DmScaledSoftmax`、`DmAddCast2<T>`）
  - `46_DAModule/op_host/damodule.cpp`（`scaled_softmax`，host 侧 `rowLen >= 8 && rowLen <= 8192` 检查）
  - `44_CrissCrossAttention/op_kernel/cc_softmax.cpp`（同一配方用于 H/W 两段）
  - `44_CrissCrossAttention/op_host/cc_attention.cpp`（`build_diag_mask`、`cc_pipeline`）
  - `44_CrissCrossAttention/precision/structural_check.py`（gamma=1 结构自检）
- 构建：`cmake .. -DSOC_VERSION=Ascend310P3` + `make -j6`。

## 预防

- 用「对齐前缀 + 重叠尾块」的 kernel，任何逐列属性（掩码、scale、位置编码）都必须在前缀与尾块两份表示上同时施加；只写一份必然被后写覆盖。
- 判别指纹：只错对角线/某个固定窗口、且错误起始索引等于 `len-8`；对称的另一侧（没有重叠窗口）正确。
- 先用 numpy 对拍 kernel 的中间输出，再改 kernel；不要靠端到端 maxabs 猜。
- 先确认语义再怀疑构建：多轮修改结果逐位不变，可能是修改点本身没生效（标量路径），而不是 `.so` 未重建。
- host 必须拒绝 `rowLen < 8` 或走 vendor 路径；fp16 时把量子换成 16 个元素。

## 验证信号

来源：既有信号来自 23_HyenaFftSizePaddingRfft（2026-09-05，310P）；合并补充来自 DAModule 与 CrissCrossAttention 的 310P/CANN 9.0.0 轨迹。

- （既有）23_HyenaFftSizePaddingRfft 二进制判别矩阵 9 S-values × 3 dtypes：fp32 S=100（400B）max|dR|=1.75e+02、S=98（392B）4.5e-1、fp16 S=200（400B）NaN，32B 对齐的 S 全部 1e-8 通过；修复后 49/49 PASS_T1 strict + 78/78 edge vs recomputed fp64（来源平台：310p；证据等级：tool_observed）。
- DAModule 全量精度 50/50，`pass=False` 计数为 0；其中 `dm_scaled_softmax_f32` 在行宽 8..8192 的形状上参与计算（来源平台：310p；证据等级：tool_observed）。
- CrissCrossAttention 的 `cc_softmax` 探针与 numpy 对拍：`b=1 h=13 w=13: aH maxerr 4.178e-08 aW maxerr 1.134e-07`，其余 h=9/8/23 形状同量级（来源平台：310p；证据等级：tool_observed）。
- DAModule smoke `--cases 0,1,2,12,44` 5/5 通过（含 fp16/bf16 与不同行宽）（来源平台：310p；证据等级：tool_observed）。
- CrissCrossAttention 结构自检：修复前 `STRUCTURAL 4/10`，case12 `[1,32,13,13]` `matched=0.964497 maxabs=1.284e-01 pass=False`；探针 `aH maxerr 1.529e-01 / aW maxerr 1.134e-07`、worst `(12,5,5) ours 0.15289962 ref 0.0`；掩码双写后 9/10（仅剩 fp16 指针问题），随后 10/10（来源平台：310p；证据等级：tool_observed）。

修复后 kernel 与 numpy 对拍（原始输出）：

```
b=1 h=13 w=13: aH maxerr 4.178e-08 aW maxerr 1.134e-07
b=1 h=9 w=11: aH maxerr 4.308e-08 aW maxerr 1.036e-07
b=2 h=8 w=8: aH maxerr 5.866e-08 aW maxerr 6.068e-08
b=1 h=23 w=17: aH maxerr 5.670e-08 aW maxerr 4.415e-08
```

- 修复后误差降到 fp32 舍入量级：`aH maxerr` 4.178e-08~5.866e-08、`aW maxerr` 1.036e-07~1.134e-07（h=13/9/8/23）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- `rowLen < 8` 时尾块起点 `rowLen-8 < 0`，会读到行首之前；host 必须拒绝或走 vendor 路径（本工程 host 有 `rowLen >= 8` 检查）。
- fp16 的 32B 量子是 16 个元素，不能沿用本卡的 8；否则会触发 507015。
- 若行内需要按列施加掩码/缩放，重叠区的列在缓冲中有两份表示；只在其中一份写入会被后写的尾块覆盖。
- `total < quantum` 的 flat kernel 需要单独处理。
- 路线 A 的标量尾在 310P 上的可见性边界：若尾部参与向量归约，改用路线 B；路线 A 的已验证实例是 HyenaFft。
- 重叠窗口大小由 32B 量子决定（fp32 8 个元素）；fp16 时窗口是 16 元素，需同步调整索引算术。
- 掩码常量 `-1.0e10f` 的选取依赖 fp32 的 exp 下溢；其他 dtype/常量需要重新验证。
- 未决项：无。

## 坏实践

- 直接按 `rowLen` 发 `DataCopy`：count 非 32B 倍数，507015。
- 按 `padCR` 无条件补齐读：行尾越过张量边界时直接 fault，不会静默。
- 用标量 `SetValue` 处理行尾/掩码：本平台的标量 UB 写与向量读之间存在可见性问题，多轮重建结果不变时尤其容易被误判为构建缓存。
- 认为重叠块的重复元素「反正会被覆盖」而忽略归约：不扣除 `sOver` 会把重叠区算两次，softmax 分母偏大。
- 用 `(hi < hA) ? hi : (hA + (hi - (h - 8)))` 的「二选一」掩码写法：它假设每个列只有一份表示，和重叠块布局矛盾。
- 只测 `hi=0` 或 `h` 为 8 的倍数的 shape（重叠窗口为空），漏掉 `[h-8,hA)` 非空的情况。

## 误诊

- 曾把标量尾块/标量掩码的失败归因于「.so 未重建」：多轮修改后结果逐位不变，实际是标量写路径没有生效，而不是构建缓存。
- 曾以为尾块重叠只影响写回，不影响归约；实际分母必须扣除重叠段。
- CrissCrossAttention 轨迹曾尝试缩小 `kNegInf`、加 `MTE2→S` 栅栏、换标量 `SetValue`，结果都「完全相同」；误以为 kernel 没有重建。实际是掩码只写了一份，另一个表示在尾块写回时覆盖。
- 曾把错误定位在 `aW`（因为端到端误差大），探针显示 `aW` 一直是对的，问题只在 `aH` 的 diag。
