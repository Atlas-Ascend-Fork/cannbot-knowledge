---
type: "Runbook"
title: "rowdot ksum 广播误用零偏移表"
description: "把 ksum 标量广播表误用为零偏移表，denom 平均偏差 ~1；改用恒等 byte 表 Gather 后 denom maxabs 3.8e-6。"
tags: [task.debugging, topic.compute.reduction, topic.precision]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# rowdot ksum 广播误用零偏移表
## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上把 `sla_rowdot` 改成 R×DP 批处理后，端到端 smoke 的 case0（fp16，`[1,6,1023,64]`）虽然过了初筛，但中间探针显示 `denom` 明显不对：对参考 `maxabs 2.304`、`mean 1.007`，而其他中间量都健康（`cq`/`ck` 1e-8、`ksum` 7.6e-6、`kvsum` 2.4e-4）。denom 是 `1e-5 + Σ_d c_q[d]*ksum[d]`，量级约几百到一千，平均偏 1 约等于 6% 相对误差；由于后面的 `ol = (cq @ kvsum) / denom`，这个偏差会放大到最终输出。

修复后同一探针：`denom maxabs 3.815e-06`、`ol_div 1.259e-04`；补上投影后最终 `out maxabs 1.953e-03`（与全量精度同档）。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel）。
- API 路径：`Gather(dst, src, srcOffset<uint32_t>, srcBaseAddr, count)`、`CreateVecIndex<int32_t>`、`Muls`、`ReduceSum`、`Adds`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 的 rowdot）；「恒等 byte 表 vs 零偏移表」的语义区别可迁移到所有 Gather 广播。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：非 Gather 广播场景不适用。

## 根因

`Gather(dst, src, srcOffset, srcBaseAddr, count)` 的语义是：对每个 lane i，取 `src[srcOffset[i] + srcBaseAddr]` 写到 `dst[i]`。

- **零偏移表**（所有 entry=0）→ 所有 lane 都读 `src[srcBaseAddr]`，即**标量广播**；
- **恒等 byte 表**（entry=4i）→ lane i 读 `src[i]`，即**向量复制**。

rowdot 的 ksum 是长度 DP 的向量，需要对 R 行复制成 [R,DP]（每行都持有完整的 ksum）。首版沿用了「零偏移表 + `srcBaseAddr=t*DP*4`」的写法，结果每个 lane 都读 `ksum[0]`（标量），得到了「每行都是 ksum[0] 的常数 tile」，于是 `Σ c_q[d]*ksum[d]` 退化成了 `ksum[0]*Σ c_q[d]`，denom 偏 ~6%。

## 解决配方（before → after）

```cpp
// before：零偏移表，所有 lane 读同一个标量
LocalTensor<uint32_t> tabZ = bTabZ.Get<uint32_t>();
Duplicate(tabZ, static_cast<uint32_t>(0), DP);
// ...
for (int32_t t = 0; t < R; ++t) {
    Gather(kTile[t * DP], row, tabZ, 0u, static_cast<uint32_t>(DP));
}
PipeBarrier<PIPE_ALL>();   // V reads of `row` finish before the tile loop overwrites it

// after：恒等 byte 表，lane l 复制 ksum[l]
LocalTensor<int32_t> tabIdI = bTabId.Get<int32_t>();
CreateVecIndex(tabIdI, static_cast<int32_t>(0), static_cast<uint32_t>(DP));
Muls(tabIdI, tabIdI, static_cast<int32_t>(sizeof(float)), DP);
PipeBarrier<PIPE_V>();
LocalTensor<uint32_t> tabId = tabIdI.ReinterpretCast<uint32_t>();
// ...
for (int32_t t = 0; t < R; ++t) {
    // identity byte-offset table: each lane copies ksum[l] (NOT a scalar broadcast)
    Gather(kTile[t * DP], row, tabId, 0u, static_cast<uint32_t>(DP));
}
PipeBarrier<PIPE_ALL>();   // V reads of `row` finish before the tile loop overwrites it
```

注意：这个修复同时要保留 staging 之后的 `PIPE_ALL`（`row` 被 tile 循环 `CopyIn2D` 覆盖前的同步，见 [UB 跨管线同步卡](shared_ub_cross_pipeline_per_direction_sync.md)），否则会引入新的竞争。

## 设计决策

- 用 `CreateVecIndex + Muls(4)` 生成恒等 byte 表，而不是 host 传表：表只依赖 DP，kernel 内一次生成，避免额外 H2D。
- 广播 tile 每 group 只构建一次（ksum 行不变），R 行复用，不按行重复 Gather 计算。
- 被放弃的做法：继续用零偏移表但配合 `Adds` 构造每行不同 base —— 仍无法把「向量复制」语义表达出来。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV。
- 相关文件：`op_kernel/sla_kernels.cpp`（`sla_rowdot`）、`perf/101_SlaFwd/tools/probe_intermediates.py`。
- 复现/验证：`probe_intermediates.py --case 0`（device 1，flock）。

## 预防

- 使用 `Gather` 前先问自己「要标量广播还是向量复制」：
  - 标量广播：零偏移表 + `srcBaseAddr=标量下标*4`；
  - 向量复制：恒等 byte 表（`4i`）+ `srcBaseAddr=0`。
- 对归约后的广播，先用中间探针对比 denom/广播 tile，而不是只看最终 maxabs。
- 恒等表用 int32 `CreateVecIndex` 生成后 `ReinterpretCast<uint32_t>`，不要手工填 host 表。

## 验证信号

- 修复前 case0 中间探针：`denom maxabs=2.304e+00 mean=1.007e+00`；`cq/ck` 1e-8、`ksum` 7.6e-6（对照正常）（来源平台：310p；证据等级：tool_observed）。
- 修复后同一探针：`denom maxabs=3.815e-06 mean=5.988e-07`、`ol_div maxabs=1.259e-04`（来源平台：310p；证据等级：tool_observed）。
- 补上投影后 `out maxabs=1.953e-03`；R1 全量精度 50/50、确定性 5/5（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；`Gather` 的 dstRepStride/重复粒度语义未在其它 SoC 验证。
- 恒等表要求 `DP` 是 64 的倍数（本例 `RoundUp64(D)`）；非 64 倍数的长度需要补零并保证 pad lane 中性。
- 未决项：无。

## 坏实践

- 把「零偏移表」当成通用广播表：它只广播 `src[base]` 一个标量。
- 只对最终输出做 maxabs 检查，不看中间 denom：6% 的 denom 偏差可能被后续归一化部分掩盖。
- 用 host 端填表代替 kernel 内 `CreateVecIndex`，增加 H2D 和缓存管理。

## 误诊

- 首轮曾怀疑 `ReduceSum` 的 32B slot 布局或 `ksum` Kahan 求和导致 denom 偏差；实际是广播表语义用错，ksum 本身只差 7.6e-6。
