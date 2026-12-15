---
type: "Runbook"
title: 直接 UB→L1 staging 少了 MTE3→V 排空，源平面被提前覆写
description: 去掉 UB→UB 中间拷贝后 a16 由 MTE3 读取，下一条 V Cast 可抢跑覆盖源缓冲；case17/34 误差随重跑变化，补 MTE3→V（及 MTE3→MTE1）后恢复。
tags: [task.debugging, topic.data_movement, topic.memory]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_UBToL1_highdim_split.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-12T03:28:04Z'
platforms: ["310p"]
---

# 直接 UB→L1 staging 少了 MTE3→V 排空，源平面被提前覆写

## 现象

NS 常驻快道里，把每张 f16 矩阵“UB→UB 重排到 anz，再 UB→L1”改成“直接带行隙 UB→L1”，去掉中间 `anz` 拷贝。改动后定向 smoke 7/7 通过，但把同一批候选放到混合容差门时 case17/34 失败，且**误差随重跑变化**（不是固定的数值轨迹偏移）；同一轮里旧 `anz` 路径的候选在这些例上通过。

## 适用场景

- 工程形态：kernel 直调（raw-launch），f16 操作数从 UB 直接写 L1（NZ 布局）供 `LoadData` 使用。
- API 路径：`DataCopy(l1, ub, DataCopyParams(..., srcGap, dstGap))`（MTE3）+ `Cast`（V）+ `HardEvent::MTE3_V`/`MTE3_MTE1`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`platform_wide`（UB/L1 跨 pipe 复用）。
- 路线优先级：`recommended_fastpath`。
- 本卡结论范围：**A16 源缓冲生命周期（MTE3→V）竞态**——误差随重跑变化，属时序相关；不是布局错，回退布局不必然消除。本卡是 direct_nz 的后续修复：direct_nz 记录未补 `MTE3→V` 的 A 核直写构建；补事件后的 A 侧直接路径以本卡为准。
- 不适用/未验证：保留中间 `anz` 拷贝的路径由 V 管顺序天然保护，不受影响。

## 根因

旧路径：`Cast` 把 f32 写进 `a16`（V 管），再由 V 管把它读到 `anz`，最后由 MTE3 从 `anz` 写 L1——源（`anz`）在 MTE3 之后没人再写，天然安全。新路径：`a16` 直接作为 MTE3 的源；MTE3 是异步的，下一轮/下一张矩阵的 `Cast` 会再次写 `a16`，在 MTE3 还没读完时就把它覆盖 → 写进 L1 的是“半新半旧”的平面，误差随重跑时序变化。`MTE3→MTE1` 只保证 L0 消费者的顺序，不保证源平面生命周期。

## 解决配方

before（直接路径末尾只有 L0 消费顺序）：

```cpp
            SetFlag<HardEvent::MTE3_MTE1>(evZa2);
            WaitFlag<HardEvent::MTE3_MTE1>(evZa2);
            return;
```

after（追加 MTE3→V 源排空）：

```cpp
            SetFlag<HardEvent::MTE3_MTE1>(evZa2);
            WaitFlag<HardEvent::MTE3_MTE1>(evZa2);
            // a16 is a V-owned staging buffer.  Unlike the old UB->UB anz
            // path, direct MTE3 reads are not ordered behind the next Cast;
            // drain them before any caller reuses the source plane.
            SetFlag<HardEvent::MTE3_V>(ev3V);
            WaitFlag<HardEvent::MTE3_V>(ev3V);
            return;
```

## 设计决策

- 用“双事件”而不是删掉直接路径：`MTE3→MTE1` 保 L0 消费顺序，`MTE3→V` 保源平面复用安全；两者语义不同，缺一不可。
- 保留直接路径（相对旧 `anz` 路径有明确收益），用最小事件补齐正确性。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（NS staging 的直接 UB→L1 路径）。
- 探针：定向 `--cases 9,14,17,23,34`；同一二进制重跑比较误差。

## 预防

- 把“UB 缓冲由哪个 pipe 写、由哪个 pipe 读、谁复用”列成表；只要源被异步 consumer（MTE3）读，复用前就要 `MTE3→V`。
- 旧路径的 `V→V` 顺序不能当成新路径的保证；去掉中间拷贝时必须重新推导时序。

## 验证信号

来源：op75 第 2 轮 B 变体（case7/14 双键块与中小形状固定成本），直接 staging 候选在精度 smoke 上抓到竞态，补事件后复验。

- 修复前：候选在 case17/34 失败且误差随重跑变化；同形状的 `anz` 旧路径候选通过（来源平台：310p；证据等级：tool_observed）。
- 修复后：定向 5/5 通过（含此前失败的 case17/34），误差回到候选基线值（来源平台：310p；证据等级：tool_observed）。
- 最终候选全量主精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在“源平面被下一轮 V 写复用”时触发；若每轮换独立缓冲则不需要该事件（代价是 UB）。
- 未验证场景：A2/A3 的 MTE3 与 V 是否默认有序（未验证）。
- 未决项：无。

## 坏实践

- 用“7/7 smoke 通过”接纳去掉中间拷贝的候选；竞态只在混合门/特定形状暴露。
- 只补 `MTE3→MTE1`（L0 消费顺序）就认为源平面安全。

## 误诊

- 候选的定向 smoke 先过了一次，随后同案例失败；如果只看一次结果会误判“竞态已消除”（trace 中明确用“两次结果并存”证明是竞态而非可接受数值差异）（agent_reported）。

## 相关

- [共享 UB 跨流水线复用须按方向显式同步](shared_ub_cross_pipeline_per_direction_sync.md)：总纲卡。本卡补的是 **MTE3→V** 方向（MTE3 异步读源平面，下一轮 V 写复用前必须先排空）；总纲的方向矩阵目前覆盖 V→MTE3 / V→MTE2 / MTE2→V / MTE2→MTE3 / MTE3→MTE2，未覆盖该反向依赖。
- [310P UB 数据交接缺同步：V→MTE3 消融与历史重排观察](../compilation/ub_handoff_missing_sync_v_mte3_ablation.md)：相反方向的配套案例（V 写 → MTE3 读缺 `V_MTE3` 握手），与本卡合起来覆盖 V↔MTE3 两个方向。
- [kernel A 直写 NZ 与 NS 常驻冲突 — Lp=64 且 32<L<64 出错](direct_nz_write_kernel_a_vs_b_lp64.md)：**构建/阶段区分**——direct_nz 记录未补 `MTE3→V` 的 A 核直写构建（固定复现、回退即过）；本卡记录补 `MTE3→V` 后的直接路径候选（重跑变化=竞态，补事件后 5/5、最终 50/50）。补事件后 A 核直接路径为 `recommended_fastpath`，最终构建（`nsUbResident`/Lp=64）采用直接路径 + `MTE3→V`。
