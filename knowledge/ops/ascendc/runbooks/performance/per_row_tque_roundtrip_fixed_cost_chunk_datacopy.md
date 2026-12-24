---
type: Runbook
title: 逐行 TQue 往返 → 整 chunk 连续 DataCopy
description: 逐行 DataCopy+EnQue/DeQue 的 MTE2/V/MTE3 事件链在 310B 上每行成本近似恒定；GM 行连续时改为每
  chunk 一次连续 DataCopy/写出即可消除该固定成本。
tags:
- task.optimization
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 逐行 TQue 往返 → 整 chunk 连续 DataCopy

## 现象
15_AttentionSoftmaxWithSoftcappingAndDropout 早期的 AscendC kernel 在 phase1/phase2 里对每一行单独 `AllocTensor + DataCopy + EnQue + DeQue + FreeTensor`（GM↔UB 都是 1D 行拷贝）。在 310B 上 wall-clock timing probe（`evidence/timing_probe.py`，同进程 5 次 warmup、多次取平均）显示：元素数从约 26 万到约 3350 万的四个 shape，耗时都与行数近似线性，折算每行成本近似恒定；每行内元素数（128～1024）几乎不改变单位行成本。这说明时间由“每行一次的事件链”而非数据量决定，行数越大越差。

## 适用场景
- 算子形态：逐行处理、但行在 GM 中连续（行 stride = cols、无跨行空洞）的张量。
- 工程形态：AscendC MemBase，用 `TQue<QuePosition::VECIN/VECOUT>` 做 GM↔UB。
- 已验证平台：310B / dav-m300 / DAV_3002 + CANN 8.5.1。
- 粒度：chunk = n 行 × cols 连续元素。
- 路线优先级：`recommended_fastpath`——只要行连续就按 chunk 搬运；不适用于行间有 padding/stride 或需按行独立寻址的场景（后者用 `DataCopyPad` 或逐行）。
- 不适用：行不连续（例如 2D strided 视图）或每行长度不同。

## 根因
逐行的 `TQue` 往返会为每一行产生一次完整的 MTE2→V 与 V→MTE3 同步事件链（Alloc/EnQue/DeQue/Free + 事件 set/wait）。这条链的成本与行内元素数无关，在 310B 上每行成本近似恒定；行数 ≥1k 后它主导整个 kernel 时间。由于行在 GM 中连续，n 行其实是长度为 `n*cols` 的一段连续内存，可以直接用一次 `DataCopy` 载入/写出，把“每行一次事件链”降为“每 chunk 一次”。

## 解决配方
before（修改前的 batched-reduction 内核，逐行 I/O）：

```cpp
// phase1：每行一次 DataCopy + 队列往返
for (uint32_t j = 0; j < n; ++j) {
    ComputeExpRow(base + j, j, ebuf, mask);   // 内部 Alloc/DataCopy(cols_)/EnQue/DeQue
}
// phase2：每行一次写回
for (uint32_t j = 0; j < n; ++j) {
    StoreRow(base + j, j, ebuf);              // 内部 Alloc/.../DataCopy(cols_)
}
```

after（修改后的 v3 内核，整 chunk 连续 I/O）：

```cpp
for (uint32_t base = 0; base < my_rows_; base += chunk_) {
    uint32_t n = std::min(chunk_, my_rows_ - base);
    uint64_t gm_base = static_cast<uint64_t>(my_start_ + base) * cols_;

    // 一次连续载入 n*cols 个元素
    LocalTensor<T> in = in_q_.AllocTensor<T>();
    DataCopy(in, x_global_[gm_base], n * cols_);
    in_q_.EnQue(in);
    LocalTensor<T> inr = in_q_.DeQue<T>();
    ...
    in_q_.FreeTensor(inr);

    // 一次连续写出 n*cols 个元素
    LocalTensor<T> out = out_q_.AllocTensor<T>();
    ...
    out_q_.EnQue(out);
    LocalTensor<T> outr = out_q_.DeQue<T>();
    DataCopy(y_global_[gm_base], outr, n * cols_);
    out_q_.FreeTensor(outr);
}
```

## 设计决策
- chunk 大小由 UB 预算反推（in/out 队列 depth2 + exp/work 等），保证 `n*cols` 连续段能完整放入 UB。
- 保持行 stride = cols，使逐元素链与归约都能在同一连续缓冲上做；只有 cols 非 512 倍数时才在 kernel 内另做 stride 填充（PATH_C）。
- 输出同样按 chunk 连续写回，避免“逐行 store 再把事件链加回来”。

## 系统信息
- 平台：Ascend310B1（dav-m300 / DAV_3002），有效并行度低（blockDim 主要切分行）。
- 工具链：CANN 8.5.1，torch_npu 2.9.0，aarch64。
- 计时：`evidence/timing_probe.py`（wall-clock，同进程 warmup + 多次平均），msprof --quick 交叉验证。
- 参考路线：同一 310B 平台上的纯 PyTorch 原生链。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 逐行 TQue 往返成本实测与行内元素数无关、随行数线性增长（4 个 shape 的行数-耗时线性关系，timing probe 输出与归因）。来源平台：310b；证据等级：tool_observed。
- 整 chunk 版本与逐行版本数值一致：prevalidate fp32 `max_abs=2.682e-07`、fp16/bf16 逐位一致、padded/all -100/Inf/NaN 正确，`PREVALIDATE_OK`。来源平台：310b；证据等级：tool_observed。
- 全量 pytest：`85 passed, 112 warnings`（单进程完成）。来源平台：310b；证据等级：tool_observed。

## 失效边界
- 只适用于行连续（row stride == cols）的张量；非连续视图需先 `contiguous()` 或逐行 `DataCopyPad`。
- `DataCopy` 的 32B 对齐约束仍在：非对齐 Sk 需要 host padding 或 kernel 内对齐处理（见 [相关卡片](../precision/bf16_norm_weight_binding_kernel_cast_contract.md)）。
- 整 chunk 化后若仍逐行做 elementwise，收益会被下一层固定开销吃掉（见 [相关卡片](../performance/per_row_vector_api_fixed_overhead_chunk_batch.md)），两者需配套。
- 未决项：量化“逐行事件链”与“逐行向量调用”各自在总耗时中的占比（本 trace 分两次先后优化）。

## 坏实践
- 在行连续的张量上坚持逐行 `DataCopy`，把事件链成本乘以行数。
- 只为“看起来直观”而保留逐行 `Alloc/Free`，不做 chunk 级队列复用。

## 误诊
- 早期把慢归因于“元素太多/带宽不足”，但 4.2M 元素与 33.5M 元素的每行成本几乎相同，说明瓶颈是每行固定事件链而非元素数。

