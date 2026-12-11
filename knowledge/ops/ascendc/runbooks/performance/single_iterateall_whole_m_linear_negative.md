---
type: "Runbook"
title: "单次 IterateAll 全覆盖大 M 的 linear 既慢又错"
description: "把整个 M 交给单核、一次 IterateAll 的 linear 只省 launch 不省计算，路线相对入口更慢，且大 M case 反复整片损坏。"
tags: [task.optimization, task.debugging, topic.implementation.api_layer.high_level_api, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# 单次 IterateAll 全覆盖大 M 的 linear 既慢又错

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）优化中，入口基线每个 128 行切片一次 launch（bd=1），linear 的 launch/tiling/Init 固定开销被认为是大头（小 case 上一个 forward 有 200 多次 launch）。于是做了 variant A：整个 M 一次性交给单核，一次 launch、一次 `IterateAll`：

```cpp
// op_host/outlook_attention.cpp（variant A，未采用）
auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                         at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
    // ONE IterateAll per launch, and one launch per linear: the whole M is
    // fed to a single kernel on ONE core.  Multi-block matmul launches were
    // measured to corrupt results sporadically (opt_iter_01); a single
    // IterateAll per launch is the only validated schedule on this platform,
    // and feeding all M removes the per-128-row launch floor.
    uint32_t bd = 1;
    int64_t hb = 1;
    const auto &til = get_tiling(x, M, N, K, 1, true);
    ...
    int64_t Mv = M, Nv = N, Kv = K, mtv = M;
    EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
};
```

13-case stress 两次都失败 4 例：

```
run1: case12 FAIL matched=0.9981 maxabs=2.135e+00 MERE=7.987e-04 viol=2693
      case38 FAIL matched=0.9994 maxabs=5.891e+00 MERE=8.577e-04 viol=18344
      case42 FAIL ... case43 FAIL ...
run2: case12 FAIL matched=0.9978 maxabs=2.585e+00 viol=7313
      case38 FAIL matched=0.9989 maxabs=9.672e+00 viol=41329
SUMMARY 9/13 PASS（两次）
```

两次的失败 case 与量级都相近（12/38 稳定命中，42/43 是既有 fp32 边际），不是“换 run 换 case”的形态。12-case perf 也回归：

```
12-case 路线相对入口约 0.93×（11/12 valid；同平台、同一 12-case）
同 case（case2 `[8,57,25,64]` fp32，小 C、gather 占比高）相对入口约 0.69×（参照路线：入口基线；来源平台：310p）
```

即“把整个 M 塞给单核”既没有省下计算（仍单核），又把 launch 合并的收益吃掉，并且未能消除整片损坏。

## 适用场景

- 工程形态：kernel 直调 + MatmulImpl GM ND；host 侧 M 方向调度。
- API 路径：`MatmulImpl::IterateAll` 单次覆盖大 M；`SetOrgShape(M, N, K)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本 kernel 的 GM-ND C 路径）。
- 路线优先级：`banned`（用“单核 + 全 M 一次 IterateAll”替代 per-slice launch）。
- 明确不适用/未验证：极小 M（一两个 tile）时该方案与常规无差别；其它平台未验证。

## 根因

1. **性能**：`bd=1` 意味着所有 M-tile 的计算仍在一个核上串行；把 launch 数从 ~200 降到 3 只省掉固定开销，不增加算力。入口基线本来就受单核线性限制，variant A 没有改变这一点；在同轮还用了 per-row gather 的情况下，12-case 路线反而比入口基线慢约 7%。
2. **精度**：大 M 且 C 较大的 case 上，单次 IterateAll 覆盖的 M-tile 数很多（API 内部循环），两次 stress 都命中同样的 case 与量级，说明该调度在这些形状下不稳定。后续固定权重 diag_race 表明损坏发生在 MatmulImpl 的 C 输出通路（单个 64×64 C tile 级别），而“单次 IterateAll”没有消除它。

## 尝试实现

```cpp
// op_host/outlook_attention.cpp（variant A）
auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                         at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
    uint32_t bd = 1;
    int64_t hb = 1;
    const auto &til = get_tiling(x, M, N, K, 1, true);
    void *tP = til.data_ptr();
    void *wP = wt.data_ptr();
    void *bP = bias.data_ptr();
    void *xP = src.data_ptr();
    void *yP = dst.data_ptr();
    int64_t Mv = M, Nv = N, Kv = K, mtv = M;
    EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
};
```

## 预防

- launch 开销不是大 M linear 的主要瓶颈时，优先增加核数（chunked 多核）而不是减少 launch。
- 单次 `IterateAll` 覆盖的 M-tile 数越多，越要在大 C/大 M 的 case 上验证稳定性；不要用 4 个 sanity case 验收。
- 用固定权重重复跑（同进程同 model）区分“换 run 换 case 的竞态”和“稳定命中的形状相关错误”。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 variant A：单核、每 linear 一次 launch、`mt=M`。

- 13-case stress 两次均为 `SUMMARY 9/13 PASS`；两次都命中 case12/38，maxabs 2.1–9.7、viol 2693–41329（来源平台：310p；证据等级：tool_observed）。
- 12-case 路线相对入口基线约 0.93×（11/12 valid；同平台、同一 12-case）（来源平台：310p；证据等级：tool_observed）。
- 同 case（case2 `[8,57,25,64]` fp32）相对入口约 0.69×（参照路线：入口基线；来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 验证；小 M 时该方案与常规调度差异不大。
- variant A 的路线还包含 per-row gather 与物化消除，该路线级回归不能全部归因于“mt=M”；但即使把 gather 的贡献剔除，也没有证据表明 mt=M 能带来净收益。
- 未决项（优先）：用固定权重 diag_race 复现 variant A 下 case12/38 的整片损坏，确认它是否与后续定位的 MatmulImpl C-tile 通路同一根因；并测“mt=M 但 bd=8”的调度（每核一段 M）是否可行。

## 坏实践

- 把“减少 launch 数”当成大 M linear 的优化目标；单核串行计算不变时，收益只来自固定开销，往往被其它 kernel 的占比淹没。
- 用 `mt=M` 的一次 IterateAll 覆盖整个 M 并认为“API 内部会自己处理 M-tile 循环，所以安全”；本 trace 在大 M/C 形状上反复失败。
- 两次 stress 失败后仍用同一路线跑 perf 并准备交付；精度硬门未过，性能数字没有意义。

## 误诊

- 曾把 case12/38 的重复失败解释为“确定性的形状 bug”，并据此认为“perf 集合不受影响、perf 数据仍有效”。后续固定权重 diag_race 显示损坏本质是 MatmulImpl C 通路的整片 C tile 问题（可随 run/case 漂移），因此“确定性形状 bug”这一归因不完整；本卡只保留“该路线未通过精度硬门且性能回归”的结论。
