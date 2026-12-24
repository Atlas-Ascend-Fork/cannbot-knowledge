---
type: Runbook
title: Reciprocal(vrec) 近似致 softmax 3% 误差
description: 310B 上 AscendC 向量 Reciprocal 映射 vrec 近似倒数，在 softcap→exp 链中放大为约 3% 输出误差，精度路径必须改用精确
  Div。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# Reciprocal(vrec) 近似致 softmax 3% 误差

## 现象
算子 15_AttentionSoftmaxWithSoftcappingAndDropout 迁移到 310B（dav-m300 / DAV_3002，CANN 8.5.1）的 AscendC kernel。把 softcap 与 tanh 代数融合为 `z = -60/(e+1)`（`e = exp(2*clip(x/30))`）后，构建脚本的真实调用 verify 报：

```
AssertionError: verify-case max abs err 6.883219e-03
[ERROR] ... (PID:3375969, Device:0, RankID:-1) ERR99999 UNKNOWN applicaiton exception
```

同版本二进制的 prevalidate 逐元素打印显示系统性偏差：`npu[0]=0.0396784` 对 CPU golden `0.0409563`、`npu[1]=0.0672321` 对 `0.0633714`，行和约 1.0019，最大绝对误差约 0.019；fp16/bf16 同步偏离。误差并非均匀缩放：元素 0 偏小、元素 1 偏大，说明 exp 输入域本身变了，而不是分母整体错。

## 适用场景
- 工程形态：torch-extension raw-launch AscendC kernel（`ascendc_library` 静态库 + host `.so` + `TORCH_LIBRARY_FRAGMENT(npu, m)`）。
- API 路径：AscendC 向量一元 `Reciprocal`（以及自定义 softmax/tanh 归一化里的 1/x）。
- 已验证平台：310B / dav-m300 / DAV_3002 + CANN 8.5.1。
- 粒度：fp32 向量 op，count 形式（per-row 或整 chunk）。
- 路线优先级：`recommended_fastpath`——凡是进入精度判定的路径用 `Div`；不要把 `Reciprocal` 当作“精确倒数”。
- 不适用：对约 2^-11 相对误差不敏感、且不进入精度判定的中间缩放（仍应显式注明）。

## 根因
`Reciprocal` 在 dav_m300 上被实例化为硬件近似倒数 `vrec`，相对误差约 2^-11（≈4.9e-4），而 `z = -60/(e+1)` 的 z 域是 [-60,0]，4.9e-4 的相对误差被放大为 `Δz ≈ 60 × 4.9e-4 ≈ 0.029` 的绝对误差，`exp(z)` 的相对误差约 `exp(0.029)-1 ≈ 3%`，正好对应观测到的逐元素 3% 偏移；同一 `vrec` 也污染了 softmax 分母的 1/sum。`Reciprocal` 的 count 形式本身可用，问题在精度而不是调用形态。

## 解决配方
before（修改前的 v6 内核，`ComputeExpChunk` 与 `ReduceChunk`）：

```cpp
Adds(work, work, 1.0f, total);          // e + 1
Reciprocal(exp, work, total);           // 1/(e+1)  <-- vrec 近似
Muls(exp, exp, NEG_SIXTY, total);       // z = -60/(e+1)
Exp(exp, exp, total);                   // exp(z)
...
Reciprocal(invv, sumv, n);              // 1/sum 也是 vrec
```

after（修改后的修正，精确 `Div` 版）：

```cpp
// 预先 Duplicate 一个 -60 常量向量（neg60_buf_），用精确向量 Div
Adds(work, work, 1.0f, total);          // e + 1
Div(exp, neg60, work, total);           // z = -60/(e+1)  (precise vdiv)
Exp(exp, exp, total);                   // exp(z)
...
// 1/sum 也用精确 Div
Duplicate(ones, 1.0f, n);
Div(invv, ones, sumv, n);               // precise 1/sum
```

代价是每个 chunk 少一次 `Muls`、多一个 `neg60` 常量缓冲（只读、一次 Duplicate）。

## 设计决策
- 选择精确 `Div` 而不是“vrec + 一次 Newton 迭代”：本算子的 z 域跨度 60，任何 2^-11 级相对误差都会放大到 10^-2 级绝对误差；一次 Newton 仍残留 2^-22 级，且多两条向量 op，不如直接 `Div` 简单可控。
- 常量 `-60` 向量只建一次（`neg60_buf_`），避免每行 `Muls`。
- 精度路径不保留 `Reciprocal`；若未来某处确需近似倒数，应在调用点注释误差预算。

## 系统信息
- 平台：Ascend310B1（dav-m300 / DAV_3002），单机编译+设备（同机）。
- 工具链：CANN 8.5.1（pinned），torch 2.9.0+cpu / torch_npu 2.9.0，aarch64。
- 采集：msprof --quick（Task_Duration），`msprof_shim` 9.0.0 采集 + 8.5.1 analyzer。
- 构建：bisheng `--cce-aicore-lang --cce-aicore-arch=dav-m300 -std=c++17`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修正后同一 build_and_install 真实调用 verify：`LOAD_AND_REGISTER_PASS verify_max_abs_err=3.576e-07`。来源平台：310b；证据等级：tool_observed。
- 修正后 prevalidate：padded fp32 用例 `max_abs=3.28e-07`/`4.17e-07`，bf16/fp16 padded `max_abs=0.0`，`PREVALIDATE_OK`。来源平台：310b；证据等级：tool_observed。
- 修正后全量 pytest：`85 passed, 112 warnings`（单进程完成）。来源平台：310b；证据等级：tool_observed。
- 反向证据：修正前同一 verify `max abs err 6.883219e-03`、prevalidate `max_abs_err=0.019`。来源平台：310b；证据等级：tool_observed。

## 失效边界
- `vrec` 的 2^-11 误差界是从硬件行为与实测 3% 反推的，未在 310B 上做 ULP 级微基准；不同 CANN 版本实现可能不同。
- 只验证了 fp32 计算路径（fp16/bf16 入口升 fp32、出口单点 CAST_RINT）；未验证直接在半精度上调用 `Reciprocal`。
- 用 `Div` 替代 `Reciprocal` 的额外耗时代价未单独测量。
- 未决项：reproduce and trace vrec ULP to the mechanism layer（在同一 310B 上做 `1/x` 对拍与误差直方图）。

## 坏实践
- 把 `Reciprocal` 当作精确倒数直接放进 softmax 分母或大动态域变换（z∈[-60,0]）中，且不做误差预算。
- 用相对误差上限去推绝对误差时忽略放大因子（这里 60×）。

## 误诊
- 首轮怀疑 batched `WholeReduceSum` 的 mask/stride 布局或“少数了一个元素”，因为 row_sum≈1.002、误差约 3%。但逐元素比值非均匀（元素 0 偏小、元素 1 偏大）推翻了“分母整体错”的假设，指向 exp 输入域；随后核对 `Reciprocal` 实现映射到 `vrec` 才定位根因。

