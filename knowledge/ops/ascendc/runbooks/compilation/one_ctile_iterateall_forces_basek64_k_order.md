---
type: "Runbook"
title: "一 C tile 一 IterateAll 压 baseK 到 64"
description: "用 128×256 C tile 强制每 tile 一次 IterateAll 时 tiling 接受 baseK=64，系统性改变 K 累加顺序，4 例 sanity 0/4。"
tags: [task.debugging, topic.implementation.tiling, topic.precision, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# 一 C tile 一次 IterateAll 会把 baseK 压到 64 改变 K 序

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，MatmulImpl GM-C 路径会偶发丢失单个 64×64 C tile。为了消除跨 C tile 的 L0C 复用，agent 做了一个“每 C tile 一次同步 IterateAll”的候选（A4）：kernel 内按 tiling 的 `baseM/baseN` 对 N 方向再切一层，每个 (m-tile, n-tile) 调一次 `IterateAll` 并 `PipeBarrier<PIPE_ALL>()`；host 侧把 linear tiling 的 tile 请求改成 128×256。

构建成功后，tiling 打印为：

```
[ol55] tiling dbL0C=1 baseM=128 baseN=256 baseK=64 transLen=397312
```

即这次 `SetFixSplit(128,256,64)` 的 baseK=64 被 tiling 接受了（与 64×64 tile 被改成 256 相反）。4 个 case 的 sanity 结果：

```
case 11 FAIL matched=0.0260 maxabs=6.836e-02 MERE=2.413e-01 viol=0
case 20 FAIL matched=0.4899 maxabs=5.000e-01 MERE=8.754e-02 viol=212388
case  5 FAIL matched=0.0369 maxabs=7.910e-02 MERE=2.058e-01 viol=0
case  0 FAIL matched=0.0209 maxabs=9.961e-02 MERE=2.563e-01 viol=896
SUMMARY 0/4 PASS
```

误差量级只有 0.07–0.5（不是 layout 错位的量级），但几乎所有元素都偏离，符合“K 累加顺序变了”的系统性数值差异；同时 100 次固定权重自一致跑仍出现 1 次整片损坏事件。结论：这个方案既没有消除残余损坏，又把结果从“与 vendor 同序”变成“不同 K 序”，不能用于精度敏感交付。

## 适用场景

- 工程形态：kernel 直调 + host `MatmulApiTiling`，310P 上对 MatmulImpl 做 C tile 级调度微调。
- API 路径：`MatmulImpl::SetOrgShape/SetSingleShape/SetTensorA/SetTensorB/IterateAll`；host `SetFixSplit(baseM,baseN,baseK)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本算子 3 个 Linear 的精度敏感链路；机制可迁移到同平台同 API 的算子，但需重新测数值）。
- 路线优先级：`banned`（把它当“消除 C tile 竞态”的精度安全方案）。
- 明确不适用/未验证：只关心 bit-exact 相对 vendor 的 fp32 路径；纯 fp16 且容差宽松的算子可能可接受。

## 根因

`SetFixSplit` 的 baseK 是 tiling 算法的输入提示，实际值由资源/形状决定。把 tile 改成 128×256 后 tiling 选择 baseK=64（而 64×64 tile 时是 256），K 方向的 Mmad 分块数从 `K/256` 变成 `K/64`，fp32 累加的结合顺序随之改变。由于 fp32 加法不结合，同一组 fp16 操作数在不同 K 分块下会得到相差 ~1e-6–1e-2 的结果；对本 trace 这种要与 vendor fp32-internal 逐 ULP 对齐的场景，这直接把原本 viol=0 的 stage 变成大面积越界。

另有残余损坏（1/100）说明：即使每个 C tile 一次 IterateAll，MatmulImpl 内部仍有未被该调度覆盖的偶发竞争（后续由 C-in-GM NZ 路径解决，见 [C-in-GM NZ 卡](c_in_gm_nz_gemm_c_tile_corruption.md)）。

## 尝试实现

```cpp
// 文件：op_kernel/outlook_attention.cpp（A4，未采用）
// ONE C tile (baseM x baseN) per IterateAll.  With the default
// schedule one IterateAll walks many C tiles internally and reuses
// L0C; diag_race measured a single 64x64 C tile corrupted run-to-run
// (cube<->fixpipe ordering early-fire on this platform).  A
// synchronous IterateAll per C tile (sync=true default) forces a full
// KFC drain between tiles, so no cross-tile L0C reuse can race.
const int32_t bm = cubeTiling_.baseM > 0 ? cubeTiling_.baseM : static_cast<int32_t>(mt_);
const int32_t bn = cubeTiling_.baseN > 0 ? cubeTiling_.baseN : static_cast<int32_t>(N_);
const int64_t tilesM = (M_ + mt_ - 1) / mt_;
for (int64_t task = GetBlockIdx(); task < tilesM; task += GetBlockNum()) {
    const int64_t m0 = task * mt_;
    const int32_t mcur = static_cast<int32_t>(M_ - m0 < mt_ ? M_ - m0 : mt_);
    for (int64_t n0 = 0; n0 < N_; n0 += bn) {
        const int32_t ncur = static_cast<int32_t>(N_ - n0 < bn ? N_ - n0 : bn);
        mm_.SetOrgShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
        mm_.SetSingleShape(mcur, ncur, static_cast<int32_t>(K_));
        mm_.SetTensorA(xGM_[m0 * K_], false);
        mm_.SetTensorB(wGM_[n0 * K_], true);
        mm_.IterateAll(yGM_[m0 * N_ + n0]);
        PipeBarrier<PIPE_ALL>();
    }
}
mm_.End();
```

```cpp
// 文件：op_host/outlook_attention.cpp（A4，未采用）
mm.SetFixSplit(bm, bn, bk);
AscendC::tiling::TCubeTiling t;
...
// 128x256 C tiles: ol_linear issues ONE IterateAll per C tile (see
// kernel) to remove the cross-tile L0C reuse race; baseN=256 keeps the
// per-tile KFC call count low (N/256 calls per 128-row tile).
const auto &til = get_tiling(x, kSlice, N, K, 1, true, 128, 256);
```

## 预防

- 在精度敏感（需与 vendor 逐 ULP 对齐）的 fp32 链路上，不要用改变 tile 形状来换同步/性能；先确认新 tiling 的 baseK 与原 tiling 一致。
- 做任何 tiling 变更，先在 4 个代表 case 上跑 sanity；matched≈0.02 且误差小量级 = K 序变了，不是 layout 错。
- 固定权重 diag_race 与全量精度是两把不同的尺子：前者证明“是否整片坏”，后者能发现“系统性数值偏移”。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上的 A4 构建：kernel 改为每 C tile 一次 IterateAll，host 把 linear tile 改为 128×256，随后跑 4-case sanity 与 100 次固定权重自一致检查。

- tiling 打印 `dbL0C=1 baseM=128 baseN=256 baseK=64 transLen=397312`，证明 baseK 实际为 64（来源平台：310p；证据等级：tool_observed）。
- 4-case sanity `SUMMARY 0/4 PASS`，matched 0.0209–0.4899、maxabs 6.8e-2–5.0e-1、MERE 0.2–0.26（来源平台：310p；证据等级：tool_observed）。
- diag_race case11 100 次跑出 `corruption events: 1 / 100 runs`，残余整片损坏仍在（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、该 MatmulImpl GM-C 路径上实测。
- 对不要求与 vendor 逐 ULP 对齐的算子，“每 C tile 一次 IterateAll + baseK 改变”可能只是普通精度噪声，不一定不可用。
- 未决项（优先）：查明 tiling 在 128×256 时接受 baseK=64、在 64×64 时改成 256 的决策条件；以及为何残余损坏在“每 tile 一次 IterateAll”下仍存在（后续 A6 用 C-in-GM 绕过）。

## 坏实践

- 把“每 C tile 一次 IterateAll”当成纯同步优化，忽略它会改变 tiling 的 baseK，从而改变 K 累加顺序。
- 看到 maxabs 只有 0.07–0.5 就以为“只是精度差一点”；在逐 ULP 对齐的评测里，matched 0.02 意味着大面积不可接受。
