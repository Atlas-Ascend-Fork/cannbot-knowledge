---
type: Runbook
title: 空 block 未写部分和：第二 kernel 读到未初始化 GM
description: 按平面数整除分片时尾部 block 可能分到 0 个平面并提前 return，不写自己的部分和槽；第二个 reduce kernel 仍按固定
  blockDim 汇总，读 at::empty 垃圾导致 grad_weight/grad_bias 全错。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T02:04:30Z'
platforms:
- 310b
---

# 空 block 未写部分和：第二 kernel 读到未初始化 GM

## 现象

双 kernel 实现里，主 kernel 按 `planes_per_ = ceil(planes / blockDim)` 连续分片；每个 block 把 per-channel 部分和写到 GM 中自己的槽（`block_idx * 2 * cpad`），第二个 1-block kernel 再从 `nblocks` 个槽汇总。device pytest 出现一组「整条输出全错」的失败：

```
FAIL json_06:grad_bias  ratio=0.000000 max_abs=1.265 lim=0.01 nan_mm=0 inf_mm=0 n_unmatched=3
FAIL bnd_std1.0_float32:grad_weight ratio=0.000000 max_abs=0.8916 lim=0.01 n_unmatched=3
FAIL bnd_std1.0_float32:grad_bias   ratio=0.000000 max_abs=1.834 lim=0.01 n_unmatched=3
```

特征：C=3 的小通道用例，3 个元素全部失配（ratio=0.0），误差量级 ~1 而非 1e5，说明不是数值精度问题而是值本身错了。

## 适用场景

- 工程形态：AscendC 多 block 静态分片 + 第二个 kernel 做确定性 cross-block 归约（不用原子加、不用 SyncAll）。
- API 路径：host 端 `launch_red(1, ..., bd, ...)` 传入固定 blockDim；kernel 内 `if (my_planes_ == 0u) return;`。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1。
- 粒度：per-block 部分和数组 → per-channel 输出。
- 路线优先级：safety_fallback（host 计算 active block 数；也可让空 block 写 0，二选一）。
- 不适用：blockDim 整除 plane 数，或使用原子加/SyncAll 的写法。

## 根因

分片是连续区间：`start = block_idx * planes_per`，当 plane 数不是 blockDim 的整数倍时，尾部 block 的 `start >= planes`，`my_planes_ == 0`，`Init`/`Process` 提前返回，**既不写部分和也不把自己槽清零**；而 host 仍按 `bd` 启动第二个 kernel，它从 `at::empty`（未初始化）的 GM 里把尾部槽的垃圾加进总和。

机制推导（例：planes=P、bd=B、per=ceil(P/B)）：active = ceil(P/per) 个 block 有平面，`active <= B`；空 block 位于连续分片的尾部。只要 host 传 `nblocks=B` 而不用 `active`，总和 = 真实部分和 + (B-active) 份未初始化内存。C=3 时所有 3 个通道都会被污染，故 ratio=0.0。

## 解决配方

Before（kernel 提前返回；host 固定传 bd）：

```cpp
// kernel: 空 block 直接返回，不写 partial
__aicore__ inline void Init(... uint32_t planes, ...) {
    planes_per_ = (planes_ + block_num_ - 1u) / block_num_;
    uint32_t start = block_idx_ * planes_per_;
    my_start_ = (start < planes_) ? start : planes_;
    ...
    if (my_planes_ == 0u) return;      // 连 partial_global_ 都没 SetGlobalBuffer
    ...
}
__aicore__ inline void Process() {
    if (my_planes_ == 0u) return;
    ...
}
```

```cpp
// host binding: 总是按 bd 汇总
ret = launch_red(1, stream, gm(partial), gm(gw_full), gm(gb_full), bd, C, cpad);
```

After（host 只传活跃 block 数；连续分片保证活跃块就是前 active 个）：

```cpp
uint32_t ret = launch_main(bd, stream, gm(grad_output), gm(x), gm(mean), gm(std), gm(weight),
                           gm(gin), gm(partial), static_cast<uint32_t>(planes),
                           static_cast<uint32_t>(C), static_cast<uint32_t>(HW), inv_hw, cpad);
TORCH_CHECK(ret == 0, "adain2d_backward main kernel launch failed: ", ret);

// blocks with no planes return early and do not write their partial slot;
// the contiguous plane sharding means the active blocks are exactly the
// first ceil(planes / planes_per) ones.
const uint32_t planes_per = (static_cast<uint32_t>(planes) + bd - 1u) / bd;
const uint32_t active     = (static_cast<uint32_t>(planes) + planes_per - 1u) / planes_per;
ret = launch_red(1, stream, gm(partial), gm(gw_full), gm(gb_full), active,
                 static_cast<uint32_t>(C), cpad);
TORCH_CHECK(ret == 0, "adain2d_backward channel-reduce kernel launch failed: ", ret);
```

（等价替代：让空 block 也 `Duplicate` 0 并 `DataCopy` 自己的槽，host 继续传 bd；本 trace 采用 active 数方案。）

## 设计决策

- 选 active 数而不是「空 block 写 0」：连续分片让 active block 恰好是前缀，host 一行算出；避免在空 block 里再走一遍 GM 写路径（且 `Init` 早退时 `partial_global_` 尚未 SetGlobalBuffer，要写 0 还得改 Init 结构）。
- 部分和数组仍用 `at::empty`：只要所有被读的槽都保证写过，未初始化无关紧要；用 `at::zeros` 会引入额外 host/设备清零开销且掩盖同类错误。
- 第二 kernel 固定 1 block，以串行累加做确定性归约（无原子加、无 SyncAll），是本卡选择的安全/确定性设计，不依赖 310B 的 SyncAll 结论。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）。
- 工具链：CANN 8.5.1，bisheng，raw-launch。
- 形态：主 kernel（bd block 分片）+ channel-reduce kernel（1 block，按 GM 部分和串行累加）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修正前：C=3 的小用例 grad_weight/grad_bias ratio=0.000000、n_unmatched=3，误差 ~1-2。来源平台：310b；证据等级：tool_observed。
- 修正后：同一用例通过；最终精度 82/82，grad_weight/grad_bias matched_ratio 全部 1.0。来源平台：310b；证据等级：tool_observed。
- 最终 pytest 4 项全过（含 50 JSON 全量）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：只对「连续区间分片」成立；若改 round-robin 或动态领任务，active 集合不再连续，必须改为「空块写 0」或传活跃块列表。
- `at::empty` 的部分和数组若被其他路径读（诊断/复用）仍需保证全槽初始化。
- plane 数 < blockDim 时 `bd` 已被 host clamp 到 planes，`active=planes`，无空块；该修复对这类用例是 no-op。

## 坏实践

- 用 `at::zeros` 掩盖「空块没写」而不修 host 的 nblocks——增加了 memset 却保留错误的索引假设，换一个分片策略就复发。
- 在 kernel 内用 SyncAll/原子加来代替确定性归约——本路线选择无原子加/无 SyncAll 的确定性归约；310B 上 SyncAll 的死锁/性能风险未在本轨迹实测，不作平台事实引用（950 实测见 [`507035_syncall_multicore_reduce.md`](../runtime/507035_syncall_multicore_reduce.md)、[`mix_syncall_deadlock_pure_aiv_escape.md`](../compilation/mix_syncall_deadlock_pure_aiv_escape.md)；[`per_row_vs_mte3_deadlock_507014.md`](../runtime/per_row_vs_mte3_deadlock_507014.md) 的 3002 deadlock 根因是每行 `V_S` 标量交接 × MTE3 流水，与 SyncAll 无关）。

## 误诊

- 看到 C=3 全部元素错、误差 ~1，容易先怀疑 grad_weight/grad_bias 写反或 binding 的 `narrow` 错位；实际是尾部槽垃圾。判别方法：看是否只有「plane 数不能被 bd 整除」的用例全错、且误差量级与 golden 同阶而非 1e5 级。

