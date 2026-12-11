---
type: "Runbook"
title: "CrissCross 59 kernel/forward 布局融合优先"
description: "CrissCrossAttention 每 forward 59 个 kernel，7 个 cc_gemm 只占约 36% 时间，52 个框架布局/搬运 kernel 占约 64%；权重 pad 缓存只带来约 3–5% 相对收益，真正的杠杆是把 transpose+pad+cast 融合进 1–2 个自研 prep kernel；已实现 cc_softmax 把对角掩码+concat+softmax+拆分融为 1 launch（可融合 shape 约 2.0–2.3×，非同 shape 配对）。"
tags: [task.optimization, topic.architecture, topic.data_movement]
status: stable
sources: []
created_at: '2026-12-07T02:20:02Z'
updated_at: '2026-12-07T02:20:02Z'
platforms: [310p]
---

# CrissCross 59 kernel/forward 布局融合优先

## 现象

在一次 310P（Ascend310P3）的 CrissCrossAttention 迁移工程里（`op_host/cc_attention.cpp`），性能门长期低于 1.0×。按 `msprof --quick --keep-prof` 的逐 kernel 聚合，单个代表 case 的候选侧单轮**每 forward 有 59 个 kernel**：

- `cc_gemm` ×7：占约 36%；
- 其余 52 个是框架布局/搬运 kernel，合计占约 64%；
  - PadV3 ×4
  - Transpose ×2 ＋ 其他 Transpose 若干
  - AsStrided ×1 ＋ ×2 ＋ ×1
  - Fill ×6、ZerosLike ×4、atomic_memset ×4（合计约 12%）
  - TransData ×3、Cast ×2+2+1+1
  - 其余 N/A/memcpy

也就是说，7 个 GEMM 只占三分之一时间，**三分之二耗在 52 个只做 layout/dtype 的小 kernel 上**。这解释了为什么权重 pad 缓存（省掉 3 个 conv 权重各自 2–3 个小 kernel）只能带来约 3–5% 的相对改善：它动的是那 64% 里很小的一块。

## 适用场景

- 工程形态：Ascend C 算子（host 侧多段 layout/dtype 准备 + 自研 cube kernel），小 shape、多中间张量的 CV/attention 类算子。
- API 路径：`msprof_profile_run.sh --quick --keep-prof` 采集 `task_time`、按 `kernel_name` 聚合；host 侧 `permute/transpose/contiguous/constant_pad_nd/zeros/narrow.copy_/to(dtype)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-2002）+ CANN 9.0.0；`platforms: [310p]`。
- 适用粒度：`operator_family`（小 shape、launch-bound 的自研算子的性能归因方法）。
- 路线优先级：整体管线默认 `safety_fallback`（当前实现正确但慢）；已实现 `cc_softmax`（对角掩码+concat+softmax+拆分）在 `h,w∈[8,32]` 走 `recommended_fastpath`（见文末附录）；其余 transpose+pad+cast prep kernel 融合仍未实现。
- 明确不适用/未验证：大 shape（GEMM 占比高）的算子，未必是 launch 地板；其他 SoC 未验证。

## 判别方法（诊断规则）

### 触发

性能门不达标（该算子 10 例有效集仍低于 1.0×），且单看 GEMM kernel 时间与理论算力不符（GEMM 只占 36%），怀疑 host 侧布局/搬运的 launch 成本。

### 探针（完整可执行）

```bash
# 1) 单 case 采集，保留 prof 目录
cd /home/<user>/ported_ops/310P/L4/44_CrissCrossAttention/perf/gate_compose
unset ASCEND_RT_VISIBLE_DEVICES
CASES=0 timeout 400 bash /home/<user>/cannbot-skills_official/ops/ops-profiling/scripts/msprof_profile_run.sh \
  --quick --output-dir=$PWD --warm-up=3 --device=3 --keep-prof --prof-tag=prof0

# 2) 按 kernel_name 聚合 task_time（4 次运行合计后除以 4）
D=/tmp/msprof_quick_asc_gate_compose_c0_prof0
F=$(find $D -name "task_time*.csv" | head -1)
python3 - "$F" <<'EOF'
import csv, sys, collections
rows = list(csv.DictReader(open(sys.argv[1])))
agg = collections.Counter(); cnt = collections.Counter()
for r in rows:
    try: d = float(r.get('task_time(us)') or 0)
    except: continue
    k = r.get('kernel_name'); agg[k] += d; cnt[k] += 1
print("per-run", round(sum(agg.values())/4, 1), "kernels/run", len(rows)//4)
for k, v in agg.most_common(40):
    print(f"{v/4:8.1f} {cnt[k]//4:3d} {k}")
EOF
```

### 原始观测

- 单轮 59 个 kernel；`cc_gemm` 7 次占约 36%，其余 52 次框架 kernel 占约 64%。
- 具体分布见上面的现象清单；其中 `AsStrided`（3 次）、`PadV3`（4 次）、`ZerosLike/Fill/atomic_memset`（共 14 次）、`TransData/Transpose/Cast` 是主要项。

### 解释

- 每个小 kernel 的固定 launch/同步开销在微秒级，52 次乘起来占到总耗时约 64%；而 7 个 GEMM 只占约 36%。
- `AsStrided` 的出现说明 host 侧某些 `narrow().permute().contiguous()` 组合触发了 strided copy；`constant_pad_nd`/`zeros+copy_` 各自单独成 kernel。
- 在 launch-bound 区间，**减少 kernel 数量**的收益远大于优化单 kernel 内部（GEMM 已接近可用效率）。
- 权重 pad 缓存只省掉约 9 个小 kernel（3 个 conv 权重 × 3），相对 52 个是小数，所以收益只有约 3–5%。

## 设计决策（本轮的尝试与取舍）

- 已实现：`padWeightCached`（data_ptr + version_counter 键、强引用源张量、首次建缓存 stream sync、上限 8），只解决了权重 pad 的重复构建，未触及主因。
- 已实现：`cc_softmax` 把对角掩码+逻辑 concat+softmax+拆分布局融成 1 launch；在 `h,w∈[8,32]` 实测优于 vendor 回退路径（详见文末附录），是当前唯一进入 `recommended_fastpath` 的子路线。
- 已评估但未实现：把约 20 个 transpose+pad+cast 融合进 1–2 个自研 prep kernel；预期可省去约 20 个 launch（本 trace 未实现、未验证）。
- 为什么融合要分组：这些 layout 变换分布在 GEMM/softmax 之间（conv 前、softmax 前、PV 前、combine 前），单个 kernel 不能跨段执行；需要按段做 3–4 个 prep kernel。
- 路线档位：整体管线默认 `safety_fallback`；`cc_softmax` 段已实现并走 `recommended_fastpath`（shape 门控），其余 prep 融合仍属未来优化。

## 系统信息

- 平台：Ascend310P3（dav-2002），CANN 9.0.0。
- 文件：`310P/L4/44_CrissCrossAttention/op_host/cc_attention.cpp`（pipeline 与 `padWeightCached`）、`op_kernel/cc_gemm.cpp`（cc_gemm/cc_softmax/cc_combine）。
- 采集脚本：`ops-profiling/scripts/msprof_profile_run.sh --quick --keep-prof`；输出 `task_time_*.csv`。

## 验证信号

本卡来自一次 310P（Ascend310P3，CANN 9.0.0）的 CrissCrossAttention 优化会话：用 `--keep-prof` 逐 kernel 聚合定位 launch 地板，并验证权重 pad 缓存不是主杠杆。

- 逐 kernel 观测：单轮 59 个 kernel，`cc_gemm` 7 次占约 36%，52 个框架 kernel 占约 64%（来源平台：310p；证据等级：tool_observed）。
- `padWeightCached` 后精度 10/10 PASS；10 例性能仍低于门限，单例相对收益约 3–5%（来源平台：310p；证据等级：tool_observed）。
- 该算子最终仍低于 1.0（10/10 有效，参照路线=golden 拼接）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 上验证；大 shape 下 GEMM 可能重新成为主因，本卡的“先融合布局”策略需要重新画像。
- prep kernel 融合的收益是预估（约 20 个 launch 的节省），本 trace 未实现、未验证；实际收益取决于段间依赖与 UB 预算。
- 该算子的精度在既有 50/50 基础上本轮只做了 10/10 复验；未重跑全量 50。
- **未决项（优先）**：实现并验证 3–4 个 prep kernel（conv 前 NHWC+pad、softmax 前 transpose+pad、PV 前 transpose+pad、combine 前输出回排），把 52 个框架 kernel 压到约 20 个以内；预期把 geomean 从约 0.59 推到接近 1.0，但需实测。

## 坏实践

- 只盯着 GEMM kernel 优化，忽略 64% 的框架 layout/搬运 launch。
- 用 `permute().contiguous()` / `constant_pad_nd` / `zeros+copy_` 的链式组合做准备工作，不数 kernel 数。
- 把权重 pad 缓存当成性能杠杆；在 59 kernel 的管线里它只是零头。
- 在设备被其它会话 msprof 占用时采集，得到失真的 ref/asc 值。

## 误诊

最初把该算子的性能缺口归因于 `cc_gemm`（旧记录称其占 55%）；逐 kernel 聚合后发现 GEMM 只占 36%，真正的大头是 52 个框架布局 kernel。这个误诊会导致继续优化 GEMM 而收益有限。

## 已实现融合：cc_softmax（mask+concat+softmax+拆分，可融合 shape 路线约 2.0–2.3×，非同 shape 配对）

### 现象

CrissCrossAttention 的 golden 在每个 forward 里为“对角掩码 + concat + softmax + 拆分布局”付出大量小 kernel：

- `_INF` 构造：`tensor` + `repeat` + `diag` + `neg` + `unsqueeze`（约 5 个 launch）；
- `energy_H + _INF`、`cat([energy_H, energy_W], 3)`、`softmax`；
- `att_H = concate[..., :h]` 与 `att_W = concate[..., h:]` 各自还要 `slice/permute/contiguous`（2 次）；
- 合计约 11 个额外 launch。

本会话实现 `cc_softmax`：一次 launch 完成“对角掩码 + 逻辑 concat + softmax + 拆分布局”，直接写出 bmm 需要的 `att_H/(b*w,h,h)` 与 `att_W/(b*h,w,w)`。在可融合 shape（`h,w ≥ 8`）上，标准 msprof 跑出明显高于 vendor 回退路径的加速比；`h<8` 或 `w<8` 时走 golden 的 vendor 表达式（回退路径）。

### 适用场景

- 工程形态：Kernel 直调（torch 扩展 + AscendC kernel），attention 前处理的融合。
- API 路径：自研 `cc_softmax` vs vendor `at::diag`/`at::cat`/`at::softmax`/`slice+permute+contiguous`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：same_operator（CrissCrossAttention 的 H/W 两向 attention；同构的“对角掩码+双段 softmax”可参考）。
- 路线优先级：recommended_fastpath（`h,w ∈ [8,32]`）；fallback 为 vendor 表达式（`h<8` 或 `w<8`）。
- 明确不适用 / 未验证场景：`h<8` 或 `w<8`（走 vendor 回退）；`h,w > 32`（host 限制）；bf16 结构自检走 fp32 路径，未验证 bf16 kernel 变体。

### 根因 / 机制

golden 的逻辑行是 `(b, hi, wi)`，宽 `h+w`：H 段是 `energy_H` 的第 `hi` 行（带对角 -inf），W 段是 `energy_W` 的第 `wi` 行；softmax 在 `h+w` 上做，然后拆回两个 bmm 布局。

`cc_softmax` 的做法：

- 每个 task 处理一个 `(b, wi, hi)` 逻辑行；
- 用“对齐前缀 + 末尾 8 元素重叠块”把 H 段与 W 段各读进同一行缓冲 `row_`（长度 `hLen_ + wLen_`）；
- 从 host 读入该 `hi` 的掩码行 `maskRow_`，用向量 `Add` 施加对角 -inf；
- 对整行做一次 `ReduceMax`/`Exp`/`ReduceSum`，并从分母中扣除 H/W 两段各自的重叠区；
- 归一化后分别写回 `att_H` 与 `att_W` 的 bmm 布局（不再需要 slice/permute/contiguous）。

这样 golden 的约 11 个 launch 收敛为 1 个；代价是 host 需要构造掩码行 `(h, hLen)`（形状重复时缓存/复用，代价可忽略）。

### 解决配方

host 快速路径（终版；`h,w∈[8,32]` 走自研，否则 vendor 表达式）：

```cpp
// Host-built diagonal mask rows (one row per hi, length hAligned+8).  Building
// this on the host keeps the kernel on a pure vector path: scalar UB writes are
// not reliably visible to the vector pipe on dav-m200.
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

```cpp
    if (h >= 8 && w >= 8 && h <= 32 && w <= 32) {
        // cc_softmax is fp32-only: promote the bmm outputs for fp16/bf16 (the
        // device golden also runs this stage in fp32 after `_INF` promotion),
        // then round the probabilities back to the input dtype.
        const bool needCast = (x.scalar_type() != at::kFloat);
        auto eHf = needCast ? eH.to(at::kFloat) : eH;
        auto eWf = needCast ? eW.to(at::kFloat) : eW;
        aH = at::empty_like(eHf);
        aW = at::empty_like(eWf);
        eH = eHf; eW = eWf;
        void *eHP = eH.data_ptr();
        void *eWP = eW.data_ptr();
        void *aHP = aH.data_ptr();
        void *aWP = aW.data_ptr();
        auto mask = build_diag_mask(h, eH.options());
        void *mkP = mask.data_ptr();
        const uint32_t cores = core_num();
        EXEC_KERNEL_CMD(cc_softmax, cores, eHP, eWP, aHP, aWP, mkP, b, h, w);
        if (needCast) {
            aH = aH.to(x.scalar_type());
            aW = aW.to(x.scalar_type());
        }
    } else {
        // vendor fallback：与 golden 同式
        auto infmat = at::diag(at::full({h}, -std::numeric_limits<float>::infinity(),
                                        eH.options())).unsqueeze(0);
        auto energyH = (eH + infmat).view({b, w, h, h}).permute({0, 2, 1, 3});   // (b,h,w,h)
        auto energyW = eW.view({b, h, w, w});
        auto cc = at::softmax(at::cat({energyH, energyW}, 3), 3);
        aH = cc.slice(3, 0, h).permute({0, 2, 1, 3}).contiguous().view({b * w, h, h});
        aW = cc.slice(3, h, h + w).contiguous().view({b * h, w, w});
    }
```

完整的 kernel（由完整写入 + 无缺口 edit 链恢复：`kNegInf`、`qMask_`→`qMaskRow_`、host 掩码行、`MTE2→S` 历史 patch 依次应用后的终版）：

```cpp
constexpr int32_t kMaxHW = 32;          // h,w <= 23 in the benchmark
constexpr int32_t kMaxRow = 128;        // hAligned+8+wAligned+8 <= 64
constexpr int32_t kMaskStride = 32;     // floats per per-hi mask slot (128B aligned)
constexpr float kNegInf = -1.0e10f;     // large enough that exp() underflows to 0

class CcSoftmax {
public:
    __aicore__ inline void Init(GM_ADDR eH, GM_ADDR eW, GM_ADDR aH, GM_ADDR aW, GM_ADDR mask,
                                int32_t b, int32_t h, int32_t w, TPipe *pipe)
    {
        b_ = b;
        h_ = h;
        w_ = w;
        hA_ = h & ~7;
        wA_ = w & ~7;
        ovH_ = 8 - (h - hA_);   // duplicated prefix columns in the H tail block
        ovW_ = 8 - (w - wA_);
        hLen_ = hA_ + 8;
        wLen_ = wA_ + 8;
        total_ = hLen_ + wLen_;
        eHGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(eH), static_cast<int64_t>(b) * w * h * h);
        eWGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(eW), static_cast<int64_t>(b) * h * w * w);
        aHGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(aH), static_cast<int64_t>(b) * w * h * h);
        aWGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(aW), static_cast<int64_t>(b) * h * w * w);
        maskGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(mask), static_cast<int64_t>(h) * hLen_);
        pipe_ = pipe;
        pipe_->InitBuffer(qRow_, kMaxRow * sizeof(float));
        pipe_->InitBuffer(qWork_, 1024);
        pipe_->InitBuffer(qRed_, 128);
        pipe_->InitBuffer(qMaskRow_, kMaxRow * sizeof(float));
        row_ = qRow_.Get<float>();
        work_ = qWork_.Get<float>();
        red_ = qRed_.Get<float>();
        maskRow_ = qMaskRow_.Get<float>();

        SetFlag<HardEvent::V_MTE2>(0);
        WaitFlag<HardEvent::V_MTE2>(0);
    }

    __aicore__ inline void Process()
    {
        const int32_t blk = static_cast<int32_t>(GetBlockIdx());
        const int32_t step = static_cast<int32_t>(GetBlockNum());
        const int32_t rows = b_ * h_ * w_;
        for (int32_t t = blk; t < rows; t += step) {
            const int32_t bw = t / (h_ * w_);      // b*w+wi for H, b*h+hi for W
            const int32_t rem = t - bw * h_ * w_;
            const int32_t hi = rem / w_;
            const int32_t wi = rem - hi * w_;
            const int32_t b = bw / w_;
            const int32_t wIdx = bw - b * w_;
            DoRow(b, wIdx, hi, wi);
        }
    }

private:
    __aicore__ inline void DoRow(int32_t b, int32_t wi, int32_t hi, int32_t wIdxUnused)
    {
        (void)wIdxUnused;
        const int64_t eHOff = (static_cast<int64_t>(b) * w_ + wi) * h_ * h_ + static_cast<int64_t>(hi) * h_;
        const int64_t eWOff = (static_cast<int64_t>(b) * h_ + hi) * w_ * w_ + static_cast<int64_t>(wi) * w_;
        const int64_t aHOff = eHOff;
        const int64_t aWOff = eWOff;

        SetFlag<HardEvent::V_MTE2>(0);
        WaitFlag<HardEvent::V_MTE2>(0);
        if (hA_ > 0) {
            DataCopy(row_, eHGm_[eHOff], hA_);
        }
        DataCopy(row_[hA_], eHGm_[eHOff + h_ - 8], 8);
        if (wA_ > 0) {
            DataCopy(row_[hLen_], eWGm_[eWOff], wA_);
        }
        DataCopy(row_[hLen_ + wA_], eWGm_[eWOff + w_ - 8], 8);
        DataCopy(maskRow_, maskGm_[static_cast<int64_t>(hi) * hLen_], hLen_);
        SetFlag<HardEvent::MTE2_V>(0);
        WaitFlag<HardEvent::MTE2_V>(0);

        // diagonal -inf on the H segment: host-built per-hi mask row (pure
        // vector path; no scalar UB writes on this platform)
        Add(row_, row_, maskRow_, hLen_);
        PipeBarrier<PIPE_V>();

        // max over the whole logical row (duplicated tail columns are harmless)
        ReduceMax(red_, row_, work_, total_);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        const float mx = red_.GetValue(0);

        Adds(row_, row_, -mx, total_);
        PipeBarrier<PIPE_V>();
        Exp(row_, row_, total_);
        PipeBarrier<PIPE_V>();
        ReduceSum(red_, row_, work_, total_);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        float s = red_.GetValue(0);
        ReduceSum(red_, row_[hA_], work_, ovH_);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        s -= red_.GetValue(0);
        ReduceSum(red_, row_[hLen_ + wA_], work_, ovW_);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        s -= red_.GetValue(0);
        const float inv = 1.0f / s;
        Muls(row_, row_, inv, total_);
        PipeBarrier<PIPE_V>();

        // ---- store att_H (b*w, h, h): prefix + final 8-block ----------------
        SetFlag<HardEvent::V_MTE3>(0);
        WaitFlag<HardEvent::V_MTE3>(0);
        if (hA_ > 0) {
            DataCopy(aHGm_[aHOff], row_, hA_);
        }
        DataCopy(aHGm_[aHOff + h_ - 8], row_[hA_], 8);
        SetFlag<HardEvent::V_MTE3>(0);
        WaitFlag<HardEvent::V_MTE3>(0);
        if (wA_ > 0) {
            DataCopy(aWGm_[aWOff], row_[hLen_], wA_);
        }
        DataCopy(aWGm_[aWOff + w_ - 8], row_[hLen_ + wA_], 8);
        SetFlag<HardEvent::MTE3_V>(0);
        WaitFlag<HardEvent::MTE3_V>(0);
    }

    GlobalTensor<float> eHGm_, eWGm_, aHGm_, aWGm_, maskGm_;
    TBuf<TPosition::VECCALC> qRow_, qWork_, qRed_, qMaskRow_;
    LocalTensor<float> row_, work_, red_, maskRow_;
    TPipe *pipe_{nullptr};
    int32_t b_{0}, h_{0}, w_{0}, hA_{0}, wA_{0}, ovH_{0}, ovW_{0}, hLen_{0}, wLen_{0}, total_{0};
};

extern "C" __global__ __aicore__ void cc_softmax(GM_ADDR eH, GM_ADDR eW, GM_ADDR aH, GM_ADDR aW,
                                                 GM_ADDR mask, int64_t b, int64_t h, int64_t w)
{
    TPipe pipe;
    CcSoftmax kernel;
    kernel.Init(eH, eW, aH, aW, mask, static_cast<int32_t>(b), static_cast<int32_t>(h),
                static_cast<int32_t>(w), &pipe);
    kernel.Process();
}
```

### 设计决策

- 选择“一个 kernel 完成 mask+concat+softmax+拆分”而不是只融合其中一两个：golden 的 ~11 个 launch 里，`_INF` 构造与两次 `slice/permute/contiguous` 占大头；只融合 softmax 收益有限。
- 选择逻辑 concat 而不是物理 concat：把 H 段与 W 段读进同一行缓冲，softmax 在 `h+w` 上做，最后分别写回两个 bmm 布局；避免 `cat` 的物化。
- 选择 host 构造掩码行而不是 kernel 标量 `SetValue`：标量 UB 写在 dav-m200 上可见性不可靠（见同批掩码卡）；host 掩码以一次 H2D 换纯向量路径。
- 选择 `h,w ∈ [8,32]` 走自研、其余走 vendor：行尾重叠方案要求 `h,w ≥ 8`，host 的 `kMaxHW=32` 是 kernel 缓冲上限；benchmark 的 h/w 最大 23，实际都落在窗口内。
- 当前方案属 recommended_fastpath（可融合 shape）。

### 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `44_CrissCrossAttention/op_kernel/cc_softmax.cpp`（本卡完整代码）
  - `44_CrissCrossAttention/op_host/cc_attention.cpp`（`build_diag_mask`、`cc_pipeline`）
  - `44_CrissCrossAttention/precision/structural_check.py`
  - `44_CrissCrossAttention/perf/`（`performance.json`、`perf_report.md`）
- 性能口径：标准 `msprof_profile_run.sh --quick --warm-up=3 --device=1`，kernel 级 `Task_Duration` geomean；本卡只写路线相对代价，不写绝对分数。

### 性能影响

- 同算子路线对比：在可融合 shape（`h,w ≥ 8`）上，融合路径比 vendor 回退路径快约 **2.0–2.3×**（参照同一冻结 benchmark；来源平台 310p）。两条路线适用的 shape 不重叠（回退路径只在 `h<8` 或 `w<8` 生效），因此不是同 shape 配对，量级只作路线选择参考。
- golden 侧的 launch 数约 25，融合后约 15（本算子整体）；该数字是结构性计数，不是计时。
- 绝对单跑性能只作为内部 provenance（manifest），不写卡正文。

### 预防

- 融合前先数 golden 的 launch 构成：`_INF` 构造、`cat`、`slice/permute/contiguous` 这类“整张量小算子”是主要目标。
- 对角掩码/逐列属性必须在行缓冲的所有表示上施加（见同批掩码卡）；否则尾块会覆盖。
- kernel 只实现一种 dtype 时，host 必须做 cast（见同批 fp16 指针卡）；不要假设 fp32 case 通过就代表 fp16。
- 融合路线只在 `h,w ≥ 8` 启用；小边回退 vendor，保证数值与 golden 同式。
- 性能结论要同平台、同脚本；可融合与回退 shape 不同时，不要宣称“同 shape 加速”。

### 验证信号

本卡来自 CrissCrossAttention 在 310P 上的融合 kernel、结构自检与标准 msprof 路线对比。

- 同算子路线对比：可融合 shape 上融合路径比 vendor 回退路径快约 2.0–2.3×（非同 shape 配对；来源平台：310p；证据等级：tool_observed）。
- 精度：全量 50/50；gamma=1 结构自检 10/10（最差 fp16 4.883e-04）（来源平台：310p；证据等级：tool_observed）。
- 回退路径（h<8 或 w<8）smoke 5/5 通过，随后全量 50/50（来源平台：310p；证据等级：tool_observed）。
- 融合路径在全量性能的有效 case 中多数达到或超过参照；具体单跑分数只作内部 provenance（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 只在 `h,w ∈ [8,32]` 的 fp32/fp16 形状上验证；`h<8`/`w<8` 走 vendor 回退，`h,w>32` 未验证。
- bf16 在 310P 无硬件，host widen 后走 fp32；bf16 kernel 变体未实现/未验证。
- 行尾重叠方案要求 `h,w ≥ 8`；更小的边必须回退。
- 融合与回退的 shape 不重叠，无法做同 shape 配对性能；本卡的 2.0–2.3× 是路线量级，不是严格配对值。
- 未决项（优先项）：构造同 shape 的“融合 vs vendor”配对（例如在 host 强制走 vendor 路径的开关），给出严格配对的相对代价。
- 未决项：`h,w > 32` 的更大形状未测。

### 坏实践

- 只融合 softmax 而不融合 `_INF` 构造/拆分拷贝：收益有限，主要 launch 仍在。
- 用 kernel 内标量 `SetValue` 打对角掩码；本平台可见性不可靠。
- 把 fp32 bmm 输出直接传给 fp32-only kernel 而不检查 dtype；fp16 会得到乱码。
- 宣称“融合路径比 vendor 回退路径快 2.3×”而不说明两条路线适用的 shape 不同、不是同 shape 配对。

### 误诊

- 最初以为对角掩码只需要在一处表示上写入；结构自检显示 aH 的 diag 只在尾块窗口起始处错。
- 曾怀疑 `.so` 未重建（多轮修改结果逐位不变）；实际是标量掩码路径没有生效，真正的根因是重叠列的两种表示。
