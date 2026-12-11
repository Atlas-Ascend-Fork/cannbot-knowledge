---
type: "Runbook"
title: 未 Init 的 MatmulImpl 成员导致 kernel 挂死
description: 310P 上 MatmulImpl 成员若在 Init 中提前 return、从未执行 Init，kernel 退出时会挂死；同步等待超时但 plog 无 aicore 错误。
tags: [task.debugging, topic.implementation.resource_lifecycle, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 未 Init 的 MatmulImpl 成员导致 kernel 挂死

## 现象

在 `50_HaloAttention/probes/mm_probe` 里给 MatmulImpl 探针加“分阶段开关”，用 `dbg` 参数隔离挂死点：`dbg=4` 只做 buffer 分配、不做 tiling 拷贝也不做 matmul Init；`dbg=5` 额外做 tiling 拷贝和 `GetValue` 回读、但仍不做 matmul Init；`dbg=3` 做完整 Init（含 `mm_.Init`）并写回 C。`Init` 的实现是：

```cpp
if (dbg_ == 4) {
    return;   // buffers only, no tiling copy / no matmul init
}
...
if (dbg_ == 5) {
    return;   // tiling read back, but no matmul init
}
mm_.SetSubBlockIdx(0);
mm_.Init(&cubeTiling_, pipe_);
mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
```

运行结果：

```text
== dbg=4 ==
loading
rand
synced inputs
launched in 0.0s
== dbg=5 ==
loading
rand
synced inputs
launched in 0.0s
== dbg=3 ==
loading
rand
synced inputs
launched in 0.0s
synced op
out torch.Size([64, 64]) tensor([0., 0., 0., 0.])
```

`dbg=4` 和 `dbg=5` 都卡在 `torch.npu.synchronize()`，进程被 `timeout` 杀掉（退出码 124）；`dbg=3` 正常完成。更迷惑的是：两种挂死都没有在 `~/ascend/log/debug/plog/` 留下新的 aicore timeout/exception 记录，设备本身仍然健康（`npu-smi` OK，trivial `a+b` 正常）。

## 适用场景

- 工程形态：kernel 直调；kernel 内有 `MatmulImpl<...>` 成员，在 `Init`/条件分支里可能提前 return。
- API 路径：`MatmulImpl` 的 `Init(&cubeTiling, pipe)` / `SetLocalWorkspace` / `End`；`TPipe` + `TBuf` 的 buffer 生命周期。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：operator_family（所有含 MatmulImpl 成员的 AscendC kernel）。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：不使用 MatmulImpl、或 MatmulImpl 是局部对象且所有分支都 Init 的 kernel 不适用；非 310P 平台未验证。

## 根因

`MatmulImpl` 不是“构造即完好”的普通成员：它需要在 kernel 内调用 `Init(&tiling, pipe)`，并绑定 `SetLocalWorkspace`。当 `Init` 因 `dbg==4/5` 提前 return 时，`mm_` 既没有初始化 tiling，也没有绑定 workspace。kernel 主体随后只做 `StoreC()` 并返回；在 kernel 退出/`TPipe` 析构阶段，未初始化的 MatmulImpl 仍持有未完成的状态，导致设备侧挂起。

观察到的事实：
- 挂死发生在“Init 提前 return”的两个分支；完整 Init 的分支正常；
- 挂死时没有 aicore timeout/exception 的 plog，说明不是 kernel 内的非法指令，而更像退出路径上的等待；
- 把第二块 MatmulImpl 对象（转置 B 版）也保留、但两个都 Init 后，kernel 正常（探针最终注释明确写了“two MatmulImpl objects are fine IF both are Init'ed”）。

机制的最终确认（具体在 `End()`/析构的哪个等待点）未在本 trace 中追到指令级；但这不影响规避规则：**所有 MatmulImpl 成员都必须在其生命周期内执行一次 Init**。

## 解决配方

before（提前 return，成员未 Init）：

```cpp
if (dbg_ == 4) {
    return;   // buffers only, no tiling copy / no matmul init
}
...
if (dbg_ == 5) {
    return;   // tiling read back, but no matmul init
}
mm_.SetSubBlockIdx(0);
mm_.Init(&cubeTiling_, pipe_);
mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
```

after（无论哪个分支都先完成 Init，再决定是否跳过计算）：

```cpp
// 先完成所有 MatmulImpl 成员的 Init + SetLocalWorkspace
mm_.SetSubBlockIdx(0);
mm_.Init(&cubeTiling_, pipe_);
mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
if (hasTransposedB_) {
    mmT_.SetSubBlockIdx(0);
    mmT_.Init(&cubeTilingT_, pipe_);
    mmT_.SetLocalWorkspace(bWs_.Get<uint8_t>());
}
// 然后再按 dbg 跳过 IterateAll；跳过时仍要保证对象的生命周期完整
```

规则：
1. 条件分支只能跳过 `IterateAll`，不能跳过 `MatmulImpl::Init`；
2. 一个 kernel 里有多个 MatmulImpl 成员时，每个都要 Init，即使本次 shape 用不到；
3. 如果确实要在某些分支不构造 MatmulImpl，应把对象放到 `if` 作用域内的局部变量，避免成员在析构时处于半初始化状态。

## 设计决策

- 选择“先全部 Init，再按 dbg 跳过 IterateAll”而不是“按 dbg 决定是否构造 MatmulImpl”：`MatmulImpl` 的模板类型和成员布局是编译期固定的，运行期无法真正“不构造”；把跳过点放在 IterateAll 最安全。
- 探针最终保留两个 MatmulImpl（NN/NT）并都 Init，而不是在运行期切换模板；这样既验证了双对象共存，也避免了“某个对象未 Init”的退出路径。

## 预防

- kernel 里每个 `MatmulImpl` 成员都配一个显式的 `Init` 调用，且 `Init` 内部不要有在它之前的 `return`；如果必须有，先把 Init 提到分支之前。
- code review 检查：`grep -n "MatmulImpl"` 与 `grep -n "\\.Init("` 的数量应一致（每个成员至少一次）。
- 遇到“kernel 挂死但 plog 无 aicore 错误、设备健康”的现象，先检查是否有对象在退出路径处于未初始化状态，而不是继续调 tiling。

## 验证信号

来源：在 310P 上运行 `mm_probe` 的分阶段开关（同一进程、同一设备、同一 shape `64×64×64`）。

- `dbg=4`（只分配 buffer，不 Init MatmulImpl）：`torch.npu.synchronize()` 挂死，`timeout` 杀掉，`REAL_EXIT=124`（来源平台：310p；证据等级：tool_observed）。
- `dbg=5`（tiling 拷贝 + GetValue，不 Init MatmulImpl）：同样挂死；`dbg=3`（完整 Init + StoreC）正常输出 `out torch.Size([64, 64])`（来源平台：310p；证据等级：tool_observed）。
- 初版探针还观察到：设备在挂死后仍可执行 trivial 算子（`torch.randn(8,8).npu(); (a+a).cpu()` 返回 `OK`），排除“设备已坏”（来源平台：310p；证据等级：tool_observed）。
- 最终探针注释记录：“two MatmulImpl objects are fine IF both are Init'ed (an un-Init'ed object hangs the kernel at teardown)”，并据此让 NN/NT 两个对象都 Init 后，探针稳定运行（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖“MatmulImpl 成员在 kernel 退出时未 Init”的挂死；其他对象（如 `TPipe`、`TBuf`）是否有类似生命周期约束未验证。
- 是否所有 CANN 版本/所有 MatmulImpl 模板实例都有此行为未验证；本卡只证明 310P + CANN 9.0.0 的 VECCALC/ND MatmulImpl。
- 如果 kernel 在未 Init 的 MatmulImpl 被析构前显式 `End()`，是否能避免挂死未验证。

### 未决项

1. **优先项**：复现并用最小 kernel 追到机制层——确认挂死发生在 `MatmulImpl` 析构、`TPipe` 析构还是 kernel 退出屏障的哪一步，给出可观测的 flag/事件。
2. 验证“多个 MatmulImpl 中只 Init 一个”的行为是否与“完全不 Init”相同。
3. 验证 GM-fed MatmulImpl 是否同样要求所有实例 Init。

## 坏实践

- 在 `Init` 里用 `dbg`/shape 分支提前 `return`，把 `MatmulImpl::Init` 放在 return 之后。
- 只 Init 当前 shape 用到的 MatmulImpl，另一个成员放着不管。
- 把“挂死”误判为设备坏了或 tiling 错，反复重启设备。

## 误诊

- 误诊为“tiling 参数不对”或“workspace 太小”：`dbg=5` 已经完成 tiling 拷贝和回读，仍然挂死；`dbg=3` 用同一份 tiling 却正常。
- 误诊为“设备被之前的 aicore exception 弄坏”：trivial 算子仍可执行，设备健康。
- 误诊为“kernel 内死循环”：挂死时没有 aicore timeout 的 plog，且挂死点与是否完整 Init 强相关。
