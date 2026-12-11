---
type: Runbook
title: "A scalar-pipe write to GM is not coherent for a subsequent cube/MTE2 read — stage in UB then DataCopy (MTE3) to flush"
description: "applies_to: soc=Ascend950PR; cann=9.1.T500; bisheng=n/a; op_class=all (cube + scalar-staging) Ascend950PR、CANN 9.1.T500 上对照标量 SetValue 与 UB 经 DataCopy 写 GM。950DT 量化流水复用同一工作缓冲时，若结果沿用了上一组的 scale，给前后两组加不同标签，依次核对写入的 scale、Cube 部分和及最终消费值，找出第一处差异。"
tags: [task.debugging, topic.implementation.synchronization, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector, topic.data_movement.data_copy, topic.data_movement]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/build/ol-225-a-scalar-pipe-write-to-gm-is-not-coherent-for-a-su.md
    role: primary
created_at: "2026-08-30T16:00:00Z"
updated_at: "2026-12-03T04:29:54Z"
platforms: [a3, "950"]
aliases: ["OL-225", "标量写 GM 后 Cube 仍读旧值的交接诊断"]
---

# A scalar-pipe write to GM is not coherent for a subsequent cube/MTE2 read — stage in UB then DataCopy (MTE3) to flush

> 原 OKF v1 卡号：**OL-225**。
> 现象分类：build_failure；观测置信度：single_run（单次观测）。
> 触发信号：
> - applies_to: soc=Ascend950PR; cann=9.1.T500; bisheng=n/a; op_class=all (cube + scalar-staging)

## 适用场景

- 适用技术与问题域：AscendC 编译/构建问题（现象分类：build_failure）。
- 适用平台：Atlas A3 系列、Ascend 950 系列；本卡为单次观测沉淀（single_run），按卡内声明范围消费。

`applies_to: soc=Ascend950PR; cann=9.1.T500; bisheng=n/a; op_class=all (cube + scalar-staging)`
`verified_on: soc=Ascend950PR; cann=9.1.T500 (GDN chunk_gated_delta_rule catlass, 2026-06-16)`

### Principle

When the **scalar pipe** writes a value directly to a GM address (`GlobalTensor::SetValue` / scalar store into a `__gm__` pointer), that write is **not guaranteed visible** to a subsequent **cube (MTE2/L1 load) or other-core read** of the same GM — even after the local block has "finished" producing it. The scalar store goes through a path that is not fenced against the cube's GM read by ordinary pipe barriers. The cube then loads stale/garbage for that operand.

The coherent path is: build the data in **UB** (on-chip; scalar `SetValue` into a `LocalTensor` is fine on-chip), then **`DataCopy` UB→GM (MTE3)** with an explicit `V_MTE3` / `S_MTE3` → `MTE3_MTE2` fence. The MTE3 store is the GM-visible flush the cube's MTE2 load will see.

### Decision rule

- Producing a GM tensor that a cube GEMM (or another core) will read, where the producer is scalar-pipe element-by-element (e.g. a small scalar transpose, a hand-built index/coefficient table): **never `SetValue` straight to GM**. Stage in a UB `LocalTensor`, then `DataCopy` to GM.
- Pure scalar→GM→scalar (same core, scalar read) is a different, narrower question; this rule is specifically about a downstream **cube/MTE2** or **cross-core** consumer.

### Concrete anchor

```cpp
// S0 transpose: build in UB (on-chip scalar SetValue), then DataCopy to GM (MTE3 flush).
// Scalar SetValue directly to GM is NOT flushed for the cube to read -> must go via UB+DataCopy.
for (uint32_t r = 0; r < Dk; ++r)
  for (uint32_t col = 0; col < Dv; ++col)
    s0ub.SetValue((uint64_t)r*Dv + col, isub.GetValue((uint64_t)col*Dk + r)); // build in UB
AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(0); AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(0);
CopyUbBf2Gm(gS0, s0ub, Dk * Dv);                       // MTE3 flush -> now cube-visible
```

### Evidence

GDN `chunk_gated_delta_rule` on catlass (A5/V351, CANN 9.1.T500, 2026-06-16): the initial-state transpose `S0[Dk,Dv] = init[Dv,Dk]ᵀ` was built by scalar `SetValue` directly into the S0 GM workspace. The cube `RunGemm` that consumes S0 (`qs@S0`, `k_cd@S0`) read stale data → wrong recurrence output. Routing the transpose through a UB `LocalTensor` + `DataCopy` (MTE3) made the cube read the correct S0 (`gdn.cpp:154-168`).

在 V→C→V 交接中，让同一 GM 槽前后两代使用可辨认的 scale。固定交接顺序和布局，先记录输入 A、B、S，再比较真正消费时的 partial 与最终 Host 回读。流同步后的 Host 数值只能说明最终状态。仅切换标量写 GM 与 UB 经 DataCopy 写回两种路径，移除探针后复跑；若同时更改了布局，证据只支持组合改动。

**两代 scale 的真机对照（950DT、CANN 9.1.0）。** 让前后两组使用各自已初始化的槽。生产者依次写入 A、B、S，Cube 生成 INT32 partial，Vector 读取当前组的 S2 并写 FP32 输出。给 S2 的两组数据分别打上 90、91 标记，在实际消费处留一份副本。

```diff
- const uint32_t s2Group = 0;
+ const uint32_t s2Group = group;
```

两组 scale 不同时，第二组实际读取的标签是 91→90→91，数值为 0.5→0.125→0.5。首个 partial 三次都是 38，最终 FP32 首值为 4.75→1.1875→4.75，1024 个输出全部恢复。两组 scale 相同，或第二组 partial 为零时，标签仍揭示读到了前一组，最终值均相同。相同输入上，按缓存线清理后的标量写和 UB 经 DataCopy 写回得到相同位流；关掉中间读回后最终结果也相同。该对照用两个独立槽验证消费阶段如何定位旧值。另在同一组 A、B、P、S 活动地址上顺序运行两组，第一组完成后将 S2 另存到独立的历史槽。第二组误选旧 S2 时同样产生 1024 个错值，修复选择后归零。两种写法与无中间读回对照均相符。同槽复用实验的正常与注入版各三例在完整读回后退出 137，修复版三例退出 0。早期版本的缓存行为需查相应设备记录。（来源平台：950；证据等级：tool_observed）

### Other instances (predicted)

Any hand-built small operand that the scalar pipe produces and a cube/MTE2 stage consumes: scalar transposes, per-head coefficient/scale tables, gathered index arrays staged for a fractal load, host-computed-then-scalar-stored tiling scratch. Distinct from OL-128 (V220 VEC-write→TBuf→MTE3 staleness, fixed via `TQue<VECOUT>`): that is the VEC pipe on V220; this is the scalar pipe → cube consumer on V351.

### Cross-references

- OL-128 (V220 TBuf→MTE3 stale data — VEC pipe, different SoC/consumer)
- OL-94 (TQue vs TBuf sync decision table)
- OL-224 (manual-cube tail/transpose correctness — same GDN cube)

## 验证信号

两代顺序复用同一活动工作区，按实际消费的 S2 标签和最终输出核对。

- 误选已保存的上一代 S2 时，第二组标签从 91 变为 90，Cube partial 正确，1024 个输出全部出错。恢复活动 S2 后标签回到 91，错值归零。正常与改错版各三例在完整读回后退出 137，修复版三例退出 0。（来源平台：Ascend950DT，CANN 9.1.0；证据等级：tool_observed）

<!-- 迁移自 porter OPERATIONAL_KNOWLEDGE.md OL-225（category=none，convert_ol_to_okf.py --faithful-fallback，B2 整档忠实搬运）。confidence/severity/reproduce_count 未升格。 -->
