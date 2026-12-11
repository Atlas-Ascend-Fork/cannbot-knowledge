---
type: "Runbook"
title: "gather 逐行 Cast 拖慢，批量 cast 更优"
description: "把 im2col/gather 改成逐行 Cast 直写 fp16 后，mid-size、小 k 的用例候选侧相对耗时上升（同 case 约 1.2–1.6×），整体净负并随算子回退；批量 cast 优于在 gather 热循环内逐行 cast。"
tags: [task.optimization, topic.data_movement]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# gather 逐行 Cast 拖慢，批量 cast 更优
## 现象

在一次 310P（Ascend310P3）的 OutlookAttention 优化里（`op_kernel/outlook_attention.cpp` 的 `OlGather`），`ol_gather`（把 v 的 patch 行 gather 成 im2col 矩阵）原来是：逐行 `DataCopy` 读 fp32、写 fp32 到 `vBase`，然后在 host 端对整块 `vBase` 做一次 `zeros + pad + copy + to(kHalf)` 的批量转换。为了省掉这块“每次 forward 都对整块 vBase 做 padding/cast”的开销，我把 gather 改成：

- 输出直接分配成 fp16 的 `vPatchH`（k2p 行，padded 行由 host `at::zeros` 预置零）；
- gather 的每个 task 在拷贝后立刻 `Cast` 成 half，再写 fp16；
- task 数从 `b*heads*L*k2p` 降到 `b*heads*L*k2`（只处理真实 tap）。

想法是少一次全张量 cast/pad，但 12 例性能复测给出混合结果：

| 用例类型 | 候选侧相对耗时（新实现/旧实现） |
|---|---|
| mid-size、小 k | 约 1.61× |
| mid-size、小 k | 约 1.21× |
| 小 case | 约 1.00× |
| 某一 1280 通道小 case | 约 0.79×（变快） |

（相对耗时来自同一参照路线=golden 拼接、平台 310p 的单次 gate 采样；整体上 mid-size、小 k 的用例变慢，部分用例变快；该改动随 op55 整体回退。）

## 适用场景

- 工程形态：Ascend C kernel（gather/im2col 类数据搬运）+ host dtype/padding 准备。
- API 路径：`DataCopy`（stride/blockCount）、`Cast`、`Duplicate`、`PipeBarrier`、`TPipe`/`TBuf` 行缓冲。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-2002）+ CANN 9.0.0；`platforms: [310p]`。
- 适用粒度：`operator_family`（patch/im2col gather 的 dtype 策略）。
- 路线优先级：`banned`（在 gather 热循环内逐行 cast）；批量 cast 是 `recommended_fastpath`。
- 明确不适用/未验证：task 数很少、单行很宽的 gather（逐行 cast 的相对成本可能可忽略）；其他 SoC 未验证。

## 根因

gather 是 **task 数很大、每 task 只搬一行（hd 个元素）** 的结构。把 `Cast` 放进每 task 的循环后：

1. 每个 task 多了一次 `Mte2ToV` + `Cast` + `VToMte3` 的同步链（以及 `PipeBarrier<PIPE_ALL>`），固定开销 × task 数；
2. 原来批量 cast 是把整块 `vBase` 一次读、一次写、一次转换，向量单元能连续工作；逐行 cast 把向量流水切成很小的片段；
3. `Cast` 本身的计算量很小，真正的成本是同步与流水启动；task 越多、每行越短，这笔固定开销占比越高。

这解释了为什么 mid-size、小 k（task 数多）的用例明显变慢，而 task 数相对少/行更宽的用例可能因省掉 padding/cast 而略快。

## 尝试与失败（可重建）

### before：整行 fp32 拷贝 + host 批量转换

```cpp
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

### after：逐行 Cast 直写 fp16

```cpp
class OlGather {
public:
    __aicore__ inline void Init(GM_ADDR v, GM_ADDR out, int64_t b, int64_t h, int64_t w, int64_t c,
                                int64_t heads, int64_t k, int64_t p, int64_t s, int64_t oh, int64_t ow,
                                int64_t k2p, TPipe *pipe)
    {
        vGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(v));
        oGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(out));
        b_ = b; h_ = h; w_ = w; c_ = c; heads_ = heads; k_ = k; p_ = p; s_ = s; oh_ = oh; ow_ = ow;
        k2p_ = k2p;
        hd_ = c / heads;
        pipe_ = pipe;
        pipe->InitBuffer(bRow_, CMAX * sizeof(float));
        pipe->InitBuffer(bRowH_, CMAX * sizeof(half));
        row_ = bRow_.Get<float>();
        rowh_ = bRowH_.Get<half>();
    }
    __aicore__ inline void Process()
    {
        const int64_t k2 = k_ * k_;
        const int64_t L = oh_ * ow_;
        // One task per real (patch, j) row; the k2p-padded rows are pre-zeroed by
        // the host (at::zeros), so we do not pay a 4x task-count blow-up for k2p>k2.
        const int64_t tasks = b_ * heads_ * L * k_;
        DataCopyParams dp;
        dp.blockCount = 1;
        dp.blockLen = static_cast<uint16_t>(hd_ * sizeof(float) / 32);
        dp.srcStride = 0;
        dp.dstStride = 0;
        DataCopyParams dph;
        dph.blockCount = 1;
        dph.blockLen = static_cast<uint16_t>(hd_ * sizeof(half) / 32);
        dph.srcStride = 0;
        dph.dstStride = 0;
        for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
            const int64_t j = t % k_;              // real tap index (k2 == k*k)
            const int64_t patch = t / k_;          // (b, head, l) flattened
            const int64_t l = patch % L;
            int64_t r = patch / L;
            const int64_t hh = r % heads_;
            const int64_t bb = r / heads_;
            const int64_t doff = (patch * k2p_ + j) * hd_;
            const int64_t kh = j / k_, kw = j % k_;
            const int64_t lh = l / ow_, lw = l % ow_;
            const int64_t py = lh * s_ + kh - p_;
            const int64_t px = lw * s_ + kw - p_;
            VToMte2();
            if (py < 0 || py >= h_ || px < 0 || px >= w_) {
                Duplicate(rowh_, static_cast<half>(0.0f), static_cast<int32_t>(hd_));
                PipeBarrier<PIPE_ALL>();
            } else {
                DataCopy(row_, vGM_[((bb * h_ + py) * w_ + px) * c_ + hh * hd_], dp);
                Mte2ToV();
                Cast(rowh_, row_, RoundMode::CAST_NONE, static_cast<int32_t>(hd_));
                PipeBarrier<PIPE_ALL>();
            }
            VToMte3();
            DataCopy(oGM_[doff], rowh_, dph);
            PipeBarrier<PIPE_ALL>();
        }
    }
private:
    GlobalTensor<float> vGM_;
    GlobalTensor<half> oGM_;
    TBuf<TPosition::VECCALC> bRow_, bRowH_;
    LocalTensor<float> row_;
    LocalTensor<half> rowh_;
    TPipe *pipe_{nullptr};
    int64_t b_{0}, h_{0}, w_{0}, c_{0}, heads_{1}, hd_{0}, k_{0}, p_{0}, s_{1}, oh_{0}, ow_{0}, k2p_{0};
};
```

（上面 after 的 task 数是 `b*heads*L*k_`，随后发现这是把 tap 数写错成 `k_` 而非 `k2` 的笔误，后来又改回 `k2`——本卡的重点是 dtype/同步策略，不是这个笔误。我们最终随 op55 整体回退，未保留该实现。）

### 客观失败

- 同一 12 例样本、同一参照路线、平台 310p：mid-size 小 k 用例的候选侧相对耗时约为旧实现的 1.2–1.6×；部分用例略快；整体 geomean 不如基线（该数字来自 k2 修正版；卡内 `### after` 代码块保留的是 `k_` 笔误版，不能由所示代码逐字复现该数字，性能信号按路线级指示使用）。
- 该改动与线性层单 launch 多核、权重缓存一起构成 op55 的“净负收益”实验，最终整体回退。

## 失效边界

- 这是负结果：不推荐在 task 数多的 gather 热循环里逐行 `Cast`。
- 未做单变量 A/B：同次还改了 k2p task 数、zeros 分配与线性层调度；相对耗时里混有其他改动的贡献。
- 不覆盖“把 Cast 融进后续 GEMM 的 A 操作数读取”这类更深的融合；未验证。

## 坏实践

- 把“少一次全张量 cast/pad”当成必然收益，不考虑逐行 cast 的同步/流水固定开销。
- 在 gather 热循环里加 `Cast` + `PipeBarrier<PIPE_ALL>`；每行一次屏障在 task 数大时是灾难。
- 用混合改动的整体结果去归因单个子改动。

## 验证信号

本卡来自一次 310P（Ascend310P3，CANN 9.0.0）的 OutlookAttention 优化会话：gather 改成逐行 Cast 直写 fp16 后，逐例性能出现混合/净负结果，最终随算子整体回退。

- 逐例性能（同一参照路线=golden 拼接、平台 310p）：mid-size 小 k 用例的候选侧相对耗时约为旧实现的 1.2–1.6×；个别用例约 0.79×（变快）；整体 geomean 不如基线（来源平台：310p；证据等级：tool_observed；该数字来自 k2 修正版，卡内 `### after` 代码块是 `k_` 笔误版，不能逐字复现该信号）。
- 该实验最终随 op55 整体回退（来源平台：310p；证据等级：tool_observed）。

## 误诊

最初认为“逐行 Cast 只是把一次大 cast 拆成多次，总计算量不变，应该不慢”；忽略了每次 Cast 前后的 MTE2→V→MTE3 同步与 `PIPE_ALL` 屏障，这些固定开销随 task 数线性累积。另一个误判是把 task 数从 k2p 降到 k 写成了 `k_`，少算了 tap 数；该笔误后来在回退前被发现。
