---
type: "Runbook"
title: 小 shape 融合 LN+ReLU 比 vendor 慢 — 默认回退
description: 小 shape 上自研 LN+ReLU 融合 kernel 比两条 vendor launch 慢约 15–18%（vendor 路径快 1.17–1.22×）；默认回退 vendor，融合仅保留为 opt-in；补充实例：小行宽 scaled-softmax 融合同 case 配对慢约 1.40×。
tags: [task.optimization, task.migration, topic.performance.analysis, topic.compute.normalization]
status: stable
sources: []
created_at: '2026-12-07T02:20:02Z'
updated_at: '2026-12-07T02:20:02Z'
platforms: [310p]
---

# 小 shape 融合 LN+ReLU 比 vendor 慢 — 默认回退
## 现象

GCModule 的 golden transform 段是 `conv → layer_norm → relu → conv`。自研 kernel 把 `LayerNorm + ReLU` 融合成一个 launch（golden 为两个 vendor launch），精度验证 50/50（fp32/fp16 逐位，bf16 ≤1 ulp）。随后用标准脚本跑性能：

```bash
bash /home/<user>/cannbot-skills_official/ops/ops-profiling/scripts/msprof_profile_run.sh \
  --quick --output-dir=<OP_DIR> --warm-up=3 --device=1
```

前两个 case 的加速比都低于参照（同 case 的 vendor 路径则高于参照），即融合 LN+ReLU 后反而比 golden 的两个 vendor launch 慢。而同一套代码里其他段与 golden 相同，说明变慢来自“把 LN+ReLU 合成一个自研 kernel”这一处。具体单跑分数只记录在内部 manifest，本卡只保留同一 case 的路线相对代价。

## 适用场景

- 工程形态：Kernel 直调（torch 扩展 + AscendC kernel），B 类“小算子拼接”迁移的性能路线选择。
- API 路径：自研 `LayerNorm + ReLU` 融合 kernel vs vendor `at::layer_norm` + `at::relu`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：same_operator（GCModule 的 transform 段；同类小 shape elementwise 融合可参考）。
- 路线优先级：**banned**（作为默认路线：不要默认把单个 elementwise 算子融合成自研 kernel）；保留为 opt-in（`GC_FUSED_LN=1`，仅当形状更大且实测有收益时再用）。
- 明确不适用 / 未验证场景：更大的 `cr`/更多行未测；大 shape 下融合是否反超未验证。

## 根因

融合 kernel 每个 task 的 LayerNorm 需要：

- 两次 `ReduceSum`（mean、var），每次都有 `V→S` 栅栏与标量读；
- 一次 `Adds`、两次 `Mul`、一次 `Add`、一次 `Relu` 的向量 pass；
- 每个 task 还要做行装载/掩码/写回。

在 GCModule 的 benchmark shape 下 `b×cr` 很小，这些**固定开销**（归约、标量同步、task 调度）超过了省下的“一次 launch”。相对代价（同 case 配对）：

- case 0 `[1,64,5,7]` fp32：同 case 配对，vendor 路径比融合路径快约 `1.22×`；
- case 1 `[1,32,7,11]` fp16：同 case 配对，vendor 路径比融合路径快约 `1.17×`。

这不是“融合一定慢”的普适结论，而是“在 310P 的小 shape 上，单个 elementwise 融合的固定开销大于 launch 节省”。

## 解决配方（回退）

before（host 默认走融合 kernel）：

```cpp
    if (cr % kAlign == 0) {
        auto y = ln_relu_kernel(y1.view({b, cr}), ln_w.view({cr}), ln_b.view({cr}));
        yn = y.view({b, cr, 1, 1});
    } else {
        yn = at::relu(at::layer_norm(y1, {cr, 1, 1}, ln_w, ln_b));
    }
```

after（默认 vendor，融合改为 opt-in）：

```cpp
    // The fused LN+ReLU kernel is opt-in (GC_FUSED_LN=1): on the benchmark
    // shapes it measured ~15-18% slower than the two vendor launches it replaces (1.17-1.22x)
    // (numerically identical), so the default keeps the vendor path.
    if (cr % kAlign == 0 && std::getenv("GC_FUSED_LN") != nullptr) {
        auto y = ln_relu_kernel(y1.view({b, cr}), ln_w.view({cr}), ln_b.view({cr}));
        yn = y.view({b, cr, 1, 1});
    } else {
        yn = at::relu(at::layer_norm(y1, {cr, 1, 1}, ln_w, ln_b));
    }
```

切换后同一两个 case 的 vendor 路径回到参照以上，精度仍逐位一致（3/3 抽样）。

## 设计决策

- 选择“默认 vendor + opt-in 融合”而不是删除 kernel：融合 kernel 数值正确，且在大 shape 上可能反超；保留为可切换路线，避免以后重写。
- 选择 `getenv` 开关而不是编译期宏：同一 `.so` 可在评测里做 A/B，不需要重新构建。
- 放弃的方案：为小 shape 做特殊路径（如更小的 chunk、更少 task）；固定开销主要来自 LayerNorm 的归约/标量同步，不是 chunk 大小。
- 当前路线：banned 作为默认；若要用，必须同 case 与 vendor 路径配对测量。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `48_GCModule/op_kernel/gc_transform.cpp`（`GcLnRelu<T>::DoTask`）
  - `48_GCModule/op_host/gc_module.cpp`（`gcm_pipeline` 的 cr/kAlign 分支）
  - `48_GCModule/perf/`（`performance.json`、`perf_report.md`）
- 性能口径：标准 `msprof_profile_run.sh --quick --warm-up=3 --device=1`，kernel 级 `Task_Duration` geomean；本卡只用同 case 的路线对比，不写绝对分数。

## 完整代码

融合 kernel 的核心任务函数（终版，含 V→MTE2 收尾栅栏；由完整写入 + 单点 edit 恢复）：

```cpp
    __aicore__ inline void DoTask(int32_t s, int32_t c0, int32_t clen)
    {
        LoadRow(y_, y1Gm_, static_cast<int64_t>(s) * cr_);
        LoadRow(lnwF_, lnwGm_, 0);
        LoadRow(lnbF_, lnbGm_, 0);
        // ---- LayerNorm over cr (biased variance, eps 1e-5) ----
        ReduceSum(red_, y_, work_, cr_);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        const float mean = red_.GetValue(0) / static_cast<float>(cr_);
        Adds(tmp_, y_, -mean, cr_);
        PipeBarrier<PIPE_V>();
        Mul(y_, tmp_, tmp_, cr_);
        PipeBarrier<PIPE_V>();
        ReduceSum(red_, y_, work_, cr_);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        const float var = red_.GetValue(0) / static_cast<float>(cr_);
        const float inv = 1.0f / sqrt(var + kLnEps);
        Muls(y_, tmp_, inv, cr_);
        PipeBarrier<PIPE_V>();
        Mul(y_, y_, lnwF_, cr_);
        PipeBarrier<PIPE_V>();
        Add(y_, y_, lnbF_, cr_);
        PipeBarrier<PIPE_V>();
        Relu(y_, y_, cr_);
        PipeBarrier<PIPE_V>();
        if (rnd_ != 0) {
            RoundFp16(y_, cr_);
        }
        // ---- store this chunk (aligned count) ----
        if constexpr (sizeof(T) == 2) {
            Cast(outT_, y_[c0], RoundMode::CAST_NONE, clen);
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(0);
            WaitFlag<HardEvent::V_MTE3>(0);
            DataCopy(outGm_[static_cast<int64_t>(s) * cr_ + c0], outT_, clen);
        } else {
            SetFlag<HardEvent::V_MTE3>(0);
            WaitFlag<HardEvent::V_MTE3>(0);
            DataCopy(outGm_[static_cast<int64_t>(s) * cr_ + c0], y_[c0], clen);
        }
        SetFlag<HardEvent::MTE3_V>(0);
        WaitFlag<HardEvent::MTE3_V>(0);
        // Multi-wave safety: when one core runs several tasks, the next task's
        // GM->UB load overwrites y_/lnwF_/lnbF_ which this task's LayerNorm
        // vector ops still read.  The V_MTE2 flag raised inside LoadRow covers
        // only the load-and-mask ops, so an explicit drain is required here.
        SetFlag<HardEvent::V_MTE2>(0);
        WaitFlag<HardEvent::V_MTE2>(0);
    }
```

## 性能影响

- 同 case 对比：vendor `layer_norm + relu` 路径比自研融合路径快约 **1.17–1.22×**（case0 fp32 / case1 fp16；参照同一冻结 benchmark；来源平台 310p）。
- 该相对代价只在 GCModule 的小 shape 上测得；大 `cr`/大 `b` 未测。

## 预防

- 不要因为“减少 kernel 数”就默认融合；先在同 case 上与 vendor 路径做 A/B。
- 小 shape 的 elementwise 融合，固定开销（归约、标量同步、task 调度）通常大于一次 launch 的节省；优先融合“整张量 pass”而不是“单个 elementwise”。
- 融合 kernel 保留 opt-in 开关，便于后续大 shape 重新评估。
- 性能口径用标准脚本；环境负载高时先停下，不要用被污染的计时判断路线优劣。

## 验证信号

本卡来自 GCModule 在 310P 上的标准 msprof 路线对比与默认路线切换。

- 同 case 路线对比：vendor `layer_norm + relu` 路径比自研融合路径快约 1.22×（case0 `[1,64,5,7]` fp32）与 1.17×（case1 `[1,32,7,11]` fp16）（来源平台：310p；证据等级：tool_observed）。
- 精度：融合路径全量 50/50（fp32/fp16 逐位，bf16 ≤1 ulp）；切回 vendor 后 3/3 抽样逐位通过（来源平台：310p；证据等级：tool_observed）。
- 切换默认路线后，同两例的 vendor 路径回到参照以上（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖 GCModule 的小 shape（`[1,64,5,7]`、`[1,32,7,11]`）；更大 `cr`/更多行未测，融合是否反超未知。
- 本卡的“vendor 更快”是路线相对代价；不同实现（更少归约、更多 task 并行）可能改变结论。
- 未决项（优先项）：如果要在 GCModule 上复活融合路线，先用 profiler 分解 reduce/标量同步/launch 的耗时，确认固定开销的来源，再测大 shape 的 crossover。
- 未决项：GCModule 最终 vendor 路径的全量性能在会话结束时未跑完（仅前两例有数据）。

## 坏实践

- 认为“kernel 数少一定更快”；小 shape 上固定开销可能更大。
- 用共享机负载高时的计时判断路线优劣；应先确认 load 与 device 空闲，再跑标准脚本。
- 只报“精度通过”就默认融合路线可发布，不做同 case 性能 A/B。

## 误诊

- 最初把低于参照的计时归因于共享机负载（当时 loadavg 确实很高）；机器安静后切到 vendor 路径，同 case 立即回到参照以上，排除了纯环境因素，确认是融合 kernel 的开销。

## 补充实例：小行宽 scaled-softmax 融合慢于 vendor（约 1.40×）

### 现象

DAModule 的 golden 在 attention 前会先做 `scores * scale`（整张量乘 pass）再 `F.softmax`。自研 `dm_scaled_softmax_f32` 把 scale 融进 softmax，省掉整张量乘 pass，并且精度 50/50 通过。随后用标准脚本跑性能，第一次采样中出现多个低于参照的 case，且都是行宽较小的形状（N=77、N=35、N=153）。同一个 case 3 切回 vendor `at::softmax(scores * scale, 2)` 后回到参照以上。即“省掉整张量乘 pass”的收益被 kernel 的逐行固定开销吃掉了。具体单跑分数只记录在内部 manifest，本卡只保留同一 case 的路线相对代价。

### 适用场景

- 工程形态：Kernel 直调（torch 扩展 + AscendC kernel），行式 softmax 的融合路线选择。
- API 路径：自研 `dm_scaled_softmax_f32` vs vendor `at::softmax(scores * scale, 2)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：same_operator（DAModule 的 scaled-softmax；同类小行宽行式 kernel 可参考）。
- 路线优先级：**banned**（作为默认路线：小行宽不要默认用自研 scaled-softmax）；保留为 opt-in（`DM_SCALED_SOFTMAX=1`，仅大行宽时实测）。
- 明确不适用 / 未验证场景：大行宽（rowLen 接近 8192）的收益未完成测量；不同 scale/score 分布未验证。

### 根因

自研 kernel 每行需要：

- 一次 `ReduceMax` + 一次 `ReduceSum`（各自带 `V→S` 栅栏和标量读）；
- 前缀/尾块两段装载与两段归约（重叠块），以及幂等写回；
- task 调度与 2 段 `DataCopy`。

而它省掉的只是 golden 的一个整张量 `scores * scale`（对 `[b, c, N]` 的乘法 pass）。在小行宽下，逐行归约/标量同步的固定开销大于整张量乘 pass 的节省。相对代价（同 case 配对）：

- case3 `[2,32,11,7]` fp32：同 case 配对，vendor 路径比自研路径快约 `1.40×`。

这不是“scaled-softmax 融合一定慢”，而是“在 310P 的小行宽上，逐行归约的固定成本高于省掉的整张量 pass”。

### 解决配方（回退）

before（host 无条件走自研 kernel）：

```cpp
at::Tensor scaled_softmax(const at::Tensor &scores, double scale)
{
    TORCH_CHECK(scores.dim() == 3 && scores.scalar_type() == at::kFloat, "softmax expects 3D fp32");
    const int64_t rows = scores.size(0) * scores.size(1);
    const int64_t rowLen = scores.size(2);
    TORCH_CHECK(rowLen >= 8 && rowLen <= 8192, "row length out of kernel range");
    auto out = at::empty_like(scores);
    void *sP = scores.data_ptr();
    void *oP = out.data_ptr();
    float kScale = static_cast<float>(scale);
    const uint32_t cores = core_num();
    EXEC_KERNEL_CMD(dm_scaled_softmax_f32, cores, sP, oP, rows, rowLen, kScale);
    return out;
}
```

after（默认 vendor；自研改为 opt-in）：

```cpp
    // Vendored `scores*scale` + softmax is the default: on the benchmark shapes
    // the custom kernel's per-row reduce/scalar overhead costs more than the
    // whole-tensor multiply pass it saves.  The fused kernel remains available
    // via DM_SCALED_SOFTMAX=1 for large-row shapes.
    // (原注释中的单跑分数已按跨算子纪律移除；相对代价见本卡“性能影响”。)
    if (std::getenv("DM_SCALED_SOFTMAX") == nullptr) {
        return at::softmax(scores * scale, 2);
    }
    auto out = at::empty_like(scores);
    void *sP = scores.data_ptr();
    void *oP = out.data_ptr();
    float kScale = static_cast<float>(scale);
    const uint32_t cores = core_num();
    EXEC_KERNEL_CMD(dm_scaled_softmax_f32, cores, sP, oP, rows, rowLen, kScale);
    return out;
```

自研 kernel 的逐行实现（`DmScaledSoftmax::DoRow`，终版写入逐字）：

```cpp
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
```

### 设计决策

- 选择“默认 vendor + opt-in 自研”而不是删除 kernel：自研数值正确，且大行宽下整张量乘 pass 的占比更高；保留为可切换路线。
- 选择在 `scaled_softmax` 入口用 `getenv` 分支，而不是在调用点分支：两个 attention 分支（position/channel）共用该函数，入口分流只改一处。
- 放弃的方案：按行宽阈值自动选择。阈值没有测出来（本会话 只测了小行宽），写死阈值容易在别的 shape 上误判；先用显式 opt-in 把选择权交给测量。
- 当前路线：banned 作为默认；大行宽若要启用，必须同 case 与 vendor 路径配对测量。

### 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `46_DAModule/op_kernel/dm_kernels.cpp`（`DmScaledSoftmax`）
  - `46_DAModule/op_host/damodule.cpp`（`scaled_softmax`）
  - `46_DAModule/perf/`（`performance.json`、`perf_report.md`）
- 性能口径：标准 `msprof_profile_run.sh --quick --warm-up=3 --device=1`，kernel 级 `Task_Duration` geomean；本卡只用同 case 的路线对比，不写绝对分数。

### 性能影响

- 同 case 对比：vendor `softmax(scores*scale)` 路径比自研 scaled-softmax 路径快约 **1.40×**（case3 `[2,32,11,7]` fp32；参照同一冻结 benchmark；来源平台 310p）。
- 同批另外两个小行宽 case（case4 fp16、case6 fp32）也呈同方向；未逐一给出配对数值。
- 大行宽的收益未测量。

### 预防

- 融合“整张量 pass + 逐行归约”前，先确认行宽足够大，使省掉的 pass 占比超过逐行归约的固定开销。
- 小行宽优先走 vendor；把自研路径做成 opt-in，等有配对的性能证据再改默认。
- 归约类 kernel 的固定成本主要来自 `ReduceMax/ReduceSum` 的 `V→S` 栅栏与标量读，不是 chunk 大小；不要只调 chunk。
- 性能 A/B 要同 case、同脚本、同平台；不要在负载波动时下结论。

### 验证信号

本卡来自 DAModule 在 310P 上的标准 msprof 路线对比与默认路线切换。

- 同 case 路线对比：vendor `softmax(scores*scale)` 路径比自研 scaled-softmax 路径快约 1.40×（case3 `[2,32,11,7]` fp32）（来源平台：310p；证据等级：tool_observed）。
- 自研路径精度 50/50（在全量精度阶段，`dm_scaled_softmax_f32` 参与计算）（来源平台：310p；证据等级：tool_observed）。
- 切回 vendor 后抽样 4/4 通过（含 fp16 逐位），随后全量 50/50（来源平台：310p；证据等级：tool_observed）。
- 默认切换后 #46 全量性能在多数有效 case 上达到或超过参照；具体单跑分数只作内部 provenance（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 只在小行宽（N=35/77/153）上做了配对对比；大行宽（接近 8192）的收益/反超未测。
- 该结论依赖 `scores * scale` 是 golden 的一个独立整张量 pass；如果 golden 本身把 scale 融进 softmax，就不存在这个取舍。
- 未决项（优先项）：测量 rowLen 的 crossover 阈值，给出“大行宽才用自研”的明确条件；当前只有 opt-in，没有阈值。
- 未决项：自研路径在大行宽下的绝对收益未量化。

### 坏实践

- 认为“省掉一个整张量 pass 一定加速”；小行宽下逐行归约的固定开销更高。
- 用低于参照的单跑结果直接下“路线不可用”的结论，而不做同 case 的 vendor 对照；本卡是在同 case 切换后才确认。
- 在共享机负载高时做性能结论；应先确认 load 与 device 空闲。

### 误诊

- 最初把低于参照的计时归因于环境负载；切到 vendor 路径后同 case 回到参照以上，排除了纯环境因素。
