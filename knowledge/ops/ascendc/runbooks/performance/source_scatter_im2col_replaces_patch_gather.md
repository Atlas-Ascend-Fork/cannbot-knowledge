---
type: "Runbook"
title: "源像素 scatter im2col 替代逐 patch 零填充 gather"
description: "per-patch gather 每个输出行都要读源行并零填充；改成每源像素读一次、把该行写到 k² 个 tap，配合 host zeros，310P 上同 case 路线约 1.8×。"
tags: [task.optimization, topic.data_movement.data_copy, topic.compute.indexing, topic.performance.optimization.optimization_overview]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# 源像素 scatter im2col 替代逐 patch 零填充 gather

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）优化中，unfold/im2col 由自研 `ol_gather` kernel 完成。最初的实现是“per-patch gather”：每个输出行 `(b, head, l, j)` 都要判断该 patch 像素是否越界，越界就 `Duplicate(row, 0)` 填充，否则从源图像搬一行；再额外由 host 做 zeros/copy/cast 把结果整理成 fp16 的 padded 布局。kernel 任务数是 `b * heads * L * k²`，每个任务都有一次 GM 读（或零填充）+ 一次 GM 写 + 同步。

msprof 的 kernel breakdown（variant A，单核 linear）显示，在小 C、gather 占比高的 case 上：

```
ol_gather 44%, ol_bmm 29%, ol_softmax 14%, ol_linear 6%, pool/fold 其余（同 case 的 kernel 占比）
```

12-case 中该 case 的路线 speedup 明显偏低（远低于 1.0；绝对分数只留 manifest），gather 是最大头。把 gather 改成“源像素 scatter”：每个源像素只读一次，把自己这一行写到所有引用它的 patch tap（k² 个目标位置），越界 tap 与 k²p 的行填充都由 host 的 `at::zeros` 预置零。任务数降到 `b * heads * h * w`（k² 倍更少），GM 读从 k² 次降到 1 次。

同一 case 上，scatter 路线（C1，含 chunked 多核 linear）相对 per-patch gather 路线（variant A）约 **1.82×**（同平台、同 case、路线级对比；两条路线还差 linear 调度，见失效边界；绝对分数只留 manifest）。随后 A2c（scatter gather + 已验证的单核线性）4/4 PASS，证明 scatter 的语义正确；C1/C2 的 13-case stress 与全量精度也保持通过（仅 fp32 边际）。

## 适用场景

- 工程形态：kernel 直调；CV attention 类算子的 unfold/im2col 预处理。
- API 路径：`DataCopy`/`DataCopyParams`（blockLen 以 32B 为单位）、`Cast`、`VToMte2`/`Mte2ToV`/`VToMte3`/`Mte3ToV` 显式事件、host `at::zeros` + `npuSynchronizeDevice`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（所有按 patch 展开邻域特征的 CV/attention 算子）。
- 路线优先级：`recommended_fastpath`（read-once/write-k²，任务数与 GM 读都降 k² 倍）。
- 明确不适用/未验证：kernel_size=1（k²=1）时 scatter 与 gather 等价，无收益；源像素远少于输出行（如大 stride）时 scatter 的写放大可能不利，未验证。

## 解决配方

Before（per-patch gather：每个输出行读一次源行或零填充，再写一行；host 侧还要 zeros/copy/cast）：

```cpp
// op_kernel/outlook_attention.cpp（原始 OlGather）
// vp[b, l, j, :] = v[b, py, px, :] for patch pixel j=(kh,kw), zero outside.
class OlGather {
public:
    __aicore__ inline void Init(GM_ADDR v, GM_ADDR out, int64_t b, int64_t h, int64_t w, int64_t c,
                                int64_t heads, int64_t k, int64_t p, int64_t s, int64_t oh, int64_t ow,
                                TPipe *pipe)
    {
        vGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(v));
        oGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(out));
        b_ = b; h_ = h; w_ = w; c_ = c; heads_ = heads; k_ = k; p_ = p; s_ = s; oh_ = oh; ow_ = ow;
        hd_ = c / heads;
        pipe_ = pipe;
        pipe->InitBuffer(bRow_, CMAX * sizeof(float));
        row_ = bRow_.Get<float>();
    }
    __aicore__ inline void Process()
    {
        const int64_t k2 = k_ * k_;
        const int64_t L = oh_ * ow_;
        const int64_t tasks = b_ * heads_ * L * k2;
        DataCopyParams dp;
        dp.blockCount = 1;
        dp.blockLen = static_cast<uint16_t>(hd_ * sizeof(float) / 32);
        dp.srcStride = 0;
        dp.dstStride = 0;
        for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
            const int64_t j = t % k2;
            int64_t r = t / k2;
            const int64_t l = r % L;
            r /= L;
            const int64_t hh = r % heads_;
            const int64_t bb = r / heads_;
            const int64_t kh = j / k_, kw = j % k_;
            const int64_t lh = l / ow_, lw = l % ow_;
            const int64_t py = lh * s_ + kh - p_;
            const int64_t px = lw * s_ + kw - p_;
            const int64_t doff = t * hd_;
            VToMte2();
            if (py < 0 || py >= h_ || px < 0 || px >= w_) {
                Duplicate(row_, 0.0f, static_cast<int32_t>(hd_));
                PipeBarrier<PIPE_ALL>();
            } else {
                DataCopy(row_, vGM_[((bb * h_ + py) * w_ + px) * c_ + hh * hd_], dp);
                Mte2ToV();
            }
            VToMte3();
            DataCopy(oGM_[doff], row_, dp);
            PipeBarrier<PIPE_ALL>();
        }
    }
private:
    GlobalTensor<float> vGM_, oGM_;
    TBuf<TPosition::VECCALC> bRow_;
    LocalTensor<float> row_;
    TPipe *pipe_{nullptr};
    int64_t b_{0}, h_{0}, w_{0}, c_{0}, heads_{1}, hd_{0}, k_{0}, p_{0}, s_{1}, oh_{0}, ow_{0};
};
```

After（source-scatter；输出直接 fp16 且已按 k2p 行 padding，host 只需 zeros）：

```cpp
// op_kernel/outlook_attention.cpp（scatter 版）
// vp[b, l, j, :] = v[b, py, px, :] for patch pixel j=(kh,kw); zero for
// out-of-bounds taps and for the k2p-k2 row padding (both pre-zeroed by the
// host buffer).  Scatter formulation: one task per SOURCE pixel reads its row
// once (CAST to fp16) and writes it to every patch tap that references it --
// k^2 fewer GM reads and k^2 fewer task iterations than the per-patch gather.
class OlGather {
public:
    __aicore__ inline void Init(GM_ADDR v, GM_ADDR out, int64_t b, int64_t h, int64_t w, int64_t c,
                                int64_t heads, int64_t k, int64_t p, int64_t s, int64_t oh, int64_t ow,
                                TPipe *pipe)
    {
        vGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(v));
        oGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(out));
        b_ = b; h_ = h; w_ = w; c_ = c; heads_ = heads; k_ = k; p_ = p; s_ = s; oh_ = oh; ow_ = ow;
        hd_ = c / heads;
        k2_ = k * k;
        k2p_ = (k2_ + 15) / 16 * 16;
        pipe_ = pipe;
        pipe->InitBuffer(bRowF_, CMAX * sizeof(float));
        pipe->InitBuffer(bRowH_, (CMAX + 16) * sizeof(half));
        fU_ = bRowF_.Get<float>();
        hU_ = bRowH_.Get<half>();
    }
    __aicore__ inline void Process()
    {
        const int64_t L = oh_ * ow_;
        const int64_t tasks = b_ * heads_ * h_ * w_;
        DataCopyParams dpIn;
        dpIn.blockCount = 1;
        dpIn.blockLen = static_cast<uint16_t>(hd_ * sizeof(float) / 32);
        dpIn.srcStride = 0;
        dpIn.dstStride = 0;
        DataCopyParams dpOut;
        dpOut.blockCount = 1;
        dpOut.blockLen = static_cast<uint16_t>(hd_ * sizeof(half) / 32);
        dpOut.srcStride = 0;
        dpOut.dstStride = 0;
        for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
            int64_t r = t;
            const int64_t px = r % w_;
            r /= w_;
            const int64_t py = r % h_;
            r /= h_;
            const int64_t hh = r % heads_;
            const int64_t bb = r / heads_;
            VToMte2();   // previous Cast read of fU_ must finish before rewrite
            DataCopy(fU_, vGM_[((bb * h_ + py) * w_ + px) * c_ + hh * hd_], dpIn);
            Mte2ToV();
            Mte3ToV();   // previous MTE3 reads of hU_ must finish before rewrite
            Cast(hU_, fU_, RoundMode::CAST_NONE, static_cast<int32_t>(hd_));
            VToMte3();   // one V->MTE3 handshake covers all taps below
            for (int64_t kh = 0; kh < k_; ++kh) {
                const int64_t num = py + p_ - kh;
                if (num < 0 || num % s_ != 0) {
                    continue;
                }
                const int64_t lh = num / s_;
                if (lh >= oh_) {
                    continue;
                }
                for (int64_t kw = 0; kw < k_; ++kw) {
                    const int64_t numx = px + p_ - kw;
                    if (numx < 0 || numx % s_ != 0) {
                        continue;
                    }
                    const int64_t lw = numx / s_;
                    if (lw >= ow_) {
                        continue;
                    }
                    const int64_t l = lh * ow_ + lw;
                    const int64_t j = kh * k_ + kw;
                    const int64_t dst = (((bb * heads_ + hh) * L + l) * k2p_ + j) * hd_;
                    DataCopy(oGM_[dst], hU_, dpOut);
                }
            }
        }
    }
private:
    GlobalTensor<float> vGM_;
    GlobalTensor<half> oGM_;
    TBuf<TPosition::VECCALC> bRowF_, bRowH_;
    LocalTensor<float> fU_;
    LocalTensor<half> hU_;
    TPipe *pipe_{nullptr};
    int64_t b_{0}, h_{0}, w_{0}, c_{0}, heads_{1}, hd_{0}, k_{0}, p_{0}, s_{1}, oh_{0}, ow_{0};
    int64_t k2_{0}, k2p_{0};
};
```

host 侧把输出改成 `at::zeros`（越界 tap 与 k2p 行 padding 保持零），并在 raw launch 前做一次设备同步：

```cpp
// op_host/outlook_attention.cpp（scatter 版）
// ---- im2col of v (scatter formulation) -----------------------------
// One kernel task per source pixel writes its row into every patch tap
// that references it; out-of-bounds taps and the k2p-k2 row padding stay
// zero from the buffer init.
at::Tensor vPatchH = at::zeros({b * heads * L * k2p, hdP}, x.options().dtype(at::kHalf));
// OL-66: torch zero-fill is not guaranteed stream-ordered with raw launches
c10_npu::getCurrentNPUStream().synchronize();
{
    const int64_t tasks = b * heads * h * w;
    uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, tasks)));
    void *vP = vProj.data_ptr();
    void *oP = vPatchH.data_ptr();
    int64_t bv = b, hv = h, wv2 = w, cv = innerF, nhv = heads, kv = k, pv = p, sv = s,
            ohv = oh, owv = ow;
    EXEC_KERNEL_CMD(ol_gather, bd, vP, oP, bv, hv, wv2, cv, nhv, kv, pv, sv, ohv, owv);
}
```

## 设计决策

1. **scatter 而不是 gather**：任务数从 `b*heads*L*k²` 降到 `b*heads*h*w`，每个源像素只读一次（k² 倍更少的 GM 读）；代价是要写 k² 个 tap，且依赖 host 预置零。
2. **输出直接 fp16**：黄金模型的 v 在 bmm 操作数处会被 RN 舍入到 fp16；scatter 在 Cast 后直接写 half，省掉 host 的 float zeros/copy/cast 与后续 gather→bmm 的转换。
3. **host `at::zeros` + 设备同步**：越界 tap 与 k²p−k² 行 padding 都靠预置零；raw kernel launch 与 torch zeros 的流序不保证，按 OL-66 在 launch 前做设备同步（本 trace 也用过 stream sync，A2c 4/4 通过）。
4. **保持 task 内 k² 个 DataCopy 的写顺序**：同一源像素的多个 tap 目标互不重叠；每行只有一次 `VToMte3`，覆盖该任务所有写。

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），device 5。
- 文件：`op_kernel/outlook_attention.cpp` 的 `OlGather`；`op_host/outlook_attention.cpp` 的 im2col 段与 `EXEC_KERNEL_CMD(ol_gather, ...)`。
- 验证脚本：`scripts/check55.py`、`perf/55_OutlookAttention/diag_race.py`、`ops/ops-profiling/scripts/msprof_profile_run.sh`。

## 性能影响

同一算子、同一小 C case、同一 310P：

- per-patch gather 路线（variant A）与 scatter 路线（C1）在该 case 上的路线 speedup 之比约 **1.82×**（同平台、同 case；C1 同时换了 chunked 多核 linear，不能全部归因于 gather）。
- msprof breakdown（per-patch 路线）显示该 case `ol_gather` 占 44%，是最大单项；scatter 把任务数降 k² 倍、GM 读降 k² 倍，方向明确但未单独重测 gather kernel 的耗时。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 scatter 实现与隔离实验：A2c（scatter + 已验证线性）4/4 通过；C1/C2 的 stress 与全量精度保持。

- A2c 4/4 PASS：case11 matched=0.9994、case20 1.0000、case5 0.9995、case0 0.9999，`SUMMARY 4/4 PASS`（来源平台：310p；证据等级：tool_observed）。
- C1 13-case stress `SUMMARY 11/13 PASS`（仅 fp32 边际两例），说明 scatter gather 未引入精度回归（来源平台：310p；证据等级：tool_observed）。
- C2 全量 run1 46/50、run2 45/50；除 fp32 边际与 ambient 外，scatter 路径无独立失败（来源平台：310p；证据等级：tool_observed）。
- 同 case 上 scatter 路线相对 per-patch gather 路线约 1.82×（路线级；来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 验证；`k=1` 时 scatter 与 gather 等价，无收益。
- scatter 的写放大是 k²；当 h*w 远小于 L*k²（大 stride/大 padding 场景）时，收益会缩小甚至反转，未验证。
- host 预置零使输出缓冲区多一次全量写；对很小的输出可能不划算。
- 未决项：单独测量 scatter kernel 的耗时与 per-patch gather 的对比（本 trace 的路线对比混入了 linear 调度）；验证在 stride>1 时 scatter 的 tap 命中率与写放大。

## 坏实践

- 在 per-patch gather 里对每个越界 patch 做一次 `Duplicate + PipeBarrier`；任务数本身是 k² 倍，越界分支还引入额外同步。
- 用 host 侧 zeros/copy/cast 做 im2col 的布局整理，再让 kernel 逐行搬；本 trace 把 Cast 融进 scatter kernel 并把 padding 交给 host 一次 zeros。
- 把 zeros buffer 直接交给 raw kernel 而不做任何流序同步；OL-66 风险。
