---
type: Runbook
title: 逐行向量 API 开销 → 整 chunk 批量化
description: 310B 上每个逐行 AscendC 向量/转换调用有固定开销与元素数基本无关；把 softcap/exp/Cast
  从逐行改为整 chunk 一次，fp16 大 shape 由落后转为领先；bf16 仍受逐行 Cast 拖累，需配合 phase2 Brcb 广播。
tags:
- task.optimization
- topic.implementation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 逐行向量 API 开销 → 整 chunk 批量化

## 现象
15_AttentionSoftmaxWithSoftcappingAndDropout 的第一版 AscendC kernel 已经做了 chunk 级连续 `DataCopy`，但 softcap/tanh/exp 仍是逐行调用（`ComputeExpRow`，每行约 9–10 条向量 API + 1 条 `ReduceSum` + 逐行 `Cast`）。在 310B 上 msprof/wall-clock 显示：

- fp32 中等规模（千行级、行宽 128）逐行路线相对同一参考链约落后一半；
- bf16 中等规模（千行级、行宽 64）逐行路线相对同一参考链约落后四成；
- 元素数本身很小（131k～75k），耗时却由行数线性主导。

即“每行多次向量 API 调用”的固定开销，而不是数据量，是中/小 shape 的瓶颈。

## 适用场景
- 算子形态：沿最后一维做逐元素变换（softcap、exp、Cast）+ 行归约的 softmax 类算子。
- 关键前提：逐元素段的算子与行无关（只有最后的 1/row_sum 缩放与行相关）。
- 工程形态：AscendC MemBase，GM↔UB 已经可以按 chunk 连续搬运。
- 已验证平台：310B / dav-m300 / DAV_3002 + CANN 8.5.1。
- 粒度：整 chunk（n 行 × cols 连续 UB）。
- 路线优先级：`recommended_fastpath`——行数 ≥ 数百时优先整 chunk；不适用于逐行依赖（如带行内前缀扫描）的算子。
- 不适用：逐元素段依赖上一行结果、或无法把多行连续装入 UB。

## 根因
每个 AscendC 向量/转换 API 调用都有与元素数基本无关的固定成本：地址与 mask 构造、标量 issue、指令排队；在 310B 上单次调用有固定开销（视路径与 blockDim 串行度而变，见验证信号）。逐行循环把“每个 op 一次”乘成了“每个 op × 行数”，于是 1024 行 × 约 10 次调用 = 约 1 万次调用，即使每次只有几十纳秒也变成数百微秒；再叠加逐行 `Cast`（bf16→fp32 的 vconv）后 bf16 开销更显著。整 chunk 化把调用次数从 `行数 × op 数` 降到 `op 数`，固定开销被摊薄到整个 chunk。

## 解决配方
before（修改前的 v3 内核，逐行）：

```cpp
for (uint32_t base = 0; base < my_rows_; base += chunk_) {
    uint32_t n = std::min(chunk_, my_rows_ - base);
    LocalTensor<T> in = in_q_.AllocTensor<T>();
    DataCopy(in, x_global_[gm_base], n * cols_);   // 已批量搬运
    in_q_.EnQue(in);
    LocalTensor<T> inr = in_q_.DeQue<T>();
    for (uint32_t j = 0; j < n; ++j) {
        ComputeExpRow(inr, j, ebuf, mask, neg60);  // 每行 9–10 条向量 API
    }
    ...
}
// ComputeExpRow 内部：Muls/Mins/Maxs/Muls/Exp/Adds/Div/Exp（+ 每行 Cast）
```

after（修改后的 v6 内核，整 chunk）：

```cpp
for (uint32_t base = 0; base < my_rows_; base += chunk_) {
    uint32_t n = std::min(chunk_, my_rows_ - base);
    uint32_t total = n * cols_;
    LocalTensor<T> in = in_q_.AllocTensor<T>();
    DataCopy(in, x_global_[gm_base], total);        // 整 chunk 连续
    in_q_.EnQue(in);
    LocalTensor<T> inr = in_q_.DeQue<T>();
    LocalTensor<float> work = work_buf_.Get<float>();
    ComputeExpChunk(inr, exp, work, total);         // 每个 op 只调用一次
    in_q_.FreeTensor(inr);
    ReduceChunk(n, exp);                            // 批量归约
    ...
}

__aicore__ inline void ComputeExpChunk(LocalTensor<T>& in, LocalTensor<float>& exp,
                                       LocalTensor<float>& work, uint32_t total) {
    if constexpr (sizeof(T) == 4) {
        Muls(exp, in.template ReinterpretCast<float>(), INV_CAP, total);
    } else {
        Cast(exp, in, RoundMode::CAST_NONE, total); // 整块 Cast，非逐行
        Muls(exp, exp, INV_CAP, total);
    }
    Mins(work, exp, TANH_CLIP_MAX, total);
    Maxs(work, work, TANH_CLIP_MIN, total);
    Muls(work, work, TANH_DOUBLE_X, total);
    Exp(work, work, total);                 // e = exp(2t)
    Adds(work, work, 1.0f, total);          // e + 1
    Div(exp, neg60, work, total);           // z = -60/(e+1)
    Exp(exp, exp, total);                   // exp(z)
}
```

同时把 fp16/bf16 的升精度 `Cast` 从“每行一次 vconv”改成“整 chunk 一次 vconv”。

## 设计决策
- 让 per-chunk 向量链只依赖 `total=n*cols`，不依赖行号；把行相关逻辑（1/sum 缩放）留到 phase2。
- 入口整块 Cast 到 fp32、出口整块 `Cast(CAST_RINT)`，既减调用次数又统一精度。
- 逐元素链的中间缓冲（exp/work）与输入同为 `chunk*cols` 连续布局，行 stride 即 cols，才能真正“一个 op 覆盖整 chunk”。
- 对 cols<64 的极小行宽仍保留逐行路径（Brcb 粒度为 64，见 [相关卡片](../performance/per_row_softmax_scale_brcb_broadcast.md)），避免为极窄行强行整块化带来的额外布局成本。

## 系统信息
- 平台：Ascend310B1（dav-m300 / DAV_3002）；有效向量核按观测近似单核（blockDim 只切分行）。
- 工具链：CANN 8.5.1，torch_npu 2.9.0，aarch64。
- 参考路线：同一 310B 平台上的纯 PyTorch 原生链（div→tanh→mul→softmax(fp32)→cast）。
- 采集：msprof --quick Task_Duration + wall-clock timing probe。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 逐元素固定开销实测：逐行形态 fp32 每行约 10 次向量 API；bf16 padded 形态单行开销显著更高。来源平台：310b；证据等级：tool_observed。
- 跨 blockDim 串行放大后，单次调用有效成本进一步上升（由数百行级工作负载在 4 个 block 上的 mask/phase2 调用合计**反推**，非直接计时；底层调用次数/耗时为实测，单次成本为派生值）。来源平台：310b；证据等级：tool_observed。
- 整 chunk 版本 prevalidate：fp32 `max_abs=2.682e-07`、fp16/bf16 逐位一致、padded/all -100/Inf/NaN 全部正确。来源平台：310b；证据等级：tool_observed。
- 全量 pytest：`85 passed`。来源平台：310b；证据等级：tool_observed。
- 相对收益（同一 310B 平台、同一纯 PyTorch 参考链、同一算子两条实现路线）：整 chunk 路线相对逐行路线，fp16 中等 shape Asc 耗时约降至 0.38 倍、大 shape 由落后转为领先；bf16 仍受逐行 Cast 拖累，需配合 Brcb 广播。来源平台：310b；证据等级：tool_observed。

## 失效边界
- 行相关部分（每行 1/sum 缩放）仍需单独处理；本卡只解决逐元素段的调用次数，phase2 的逐行标量读由 [相关卡片](../performance/per_row_softmax_scale_brcb_broadcast.md) 处理。
- 整 chunk 化受 UB 预算限制：chunk 大小 `chunk_` 由 `2*cols*sizeof(T)`（in/out 队列 depth2）+ `2*cols*sizeof(float)`（exp/work）等反推；cols 很大时 chunk 会退化为 1，收益消失。
- 若 blockDim>1 且有效核数仍为 1，多个 block 会串行放大每 block 的固定成本（见 相关卡片），整 chunk 不能消除该问题。
- 未决项：把整 chunk 化与 blockDim 自适应、Brcb 广播三者分别做消融，量化各自贡献（本 trace 是组合上线）。

## 坏实践
- 保留逐行 `Cast`（尤其 bf16→fp32 的 vconv），却以为“已经批量 DataCopy 就够快”。
- 用元素数估算 kernel 时间，而忽略逐行调用次数这一主导项。

## 误诊
- 最初把逐行慢归因于 `PipeBarrier<PIPE_V>`（每行约 10 个 barrier）；移除 barrier 后中等 case 反而略变慢，才把根因改判为“API 调用次数本身”，进而做整 chunk 化。

