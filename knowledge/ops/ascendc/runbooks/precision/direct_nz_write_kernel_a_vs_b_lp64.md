---
type: "Runbook"
title: "kernel A 直写 NZ 与 NS 常驻冲突 — 未补 MTE3→V 时 Lp=64 且 32<L<64 出错（L≥64 通过）"
description: "把 qL/kL/NS 的 UB→NZ 中转从'两条 DataCopy'改成一条 strided 直写，在 kernel B 正常；同样改动放进 kernel A 后，Lp=64 且 32<L<64 的 5 个 case 出错（该构建下定向重跑 17/24/34/47/48 均复现、回退后全过），在未补 `MTE3→V` 的构建里必须只在 B 使用；补该事件后的 A 侧直接路径见 direct_ub 卡，最终 A 核采用直接路径 + 事件。结论范围是 kernel A 在未补 `MTE3→V` 的构建下的 NZ 布局变更。"
tags: [task.debugging, topic.precision, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_UBToL1_highdim_split.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-12T03:28:04Z'
platforms: ["310p"]
---

# kernel A 直写 NZ 与 NS 常驻冲突 — Lp=64 且 32<L<64 出错（L≥64 通过）

## 现象

NystromAttention 一次 FULL staging 优化会话里，先在一个 PV 任务上删掉冗余的 UB→UB NZ 中转：原来先把自然行 a16 拷进 `anz` 条带缓冲，再从 `anz` 拷到 L1 的 NZ 面；改成一条带 srcGap 的 `DataCopy` 直接写 L1 面。kernel B 上 case3/7/9/14 精度通过，且每 64-key 块少 4 次 UB→UB 拷贝和一组 `V_MTE3` 等待。

随后把同一布局变换复用到 kernel A 的 qL/kL、NS 与 s3/tAT staging（三处 `nzStrip`），A 的代表例 case9/14/29/36 也通过。full 分片却报：

```
shard1 15 17 | 17 0.03990131616592407 None | 24 0.13654202222824097 None
shard2 13 16 | 34 0.014695823192596436 None | 47 0.037548959255218506 None
              | 48 0.22578763961791992 None
```

失败 case 为 17/24/34/47/48，全部是 `Lp=64` 且 `32<L<64` 的形状（例如 L=47、L=63）；`L=31`（case9）、L=7/11（case14/15）都通过。此前的连续任务调度实验也被怀疑过，但把调度回退后 case34 仍失败。

## 适用场景

- 工程形态：kernel 直调，UB → L1 的 NZ（分形）布局写入。
- API 路径：`DataCopy(l1face[c*M64*16], a16[c*16], DataCopyParams(M64,1,(pitch-16)*2/32,0))`，对比 `anz` 条带法（UB→UB→L1）。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0。
- 适用粒度：same_operator（NystromAttention 的 NS 常驻核）。
- 路线优先级：kernel B `recommended_fastpath`；kernel A 在未补 `MTE3→V` 的构建 `banned`；补事件后 A 侧直接路径 `recommended_fastpath`（见 direct_ub 卡，最终构建采用）。
- 本卡结论范围：仅 **kernel A 在未补 `MTE3→V` 的构建下的 NZ 布局变更**——该构建下 A 核回退 `anz` 条带法；同一布局变换在 kernel B 的 P 平面是推荐的；补事件后的 A 侧路线以 direct_ub 卡为准。
- 明确不适用 / 未验证场景：L≤32 的 A 核路径未单独验证（当前证据显示它通过）；Lp=128 的 A 核未验证；补 `MTE3→V` 后的 A 侧直接路径未在本卡验证（见 direct_ub）。

## 根因

已确认的事实：

- 直写 NZ 在 kernel B 上通过 case3/7/9/14；
- 同一改法在 kernel A 上，失败严格落在 `Lp=64` 且 `32<L<64` 的 5 个 case；
- 把 kernel A 的三处直写全部撤回后，这 5 个 case 全部 PASS；连续调度本身不是根因（回退调度后仍失败）。

机制未追到底。首要候选是 `direct_ub` 卡记录的 A16 源缓冲 `MTE3→V` 竞态：本构建未补该事件，MTE3 异步读源平面时下一轮 V 写可提前覆盖；补事件后直接路径通过（最终构建 50/50）。早先怀疑的 `nzStrip` srcGap（`(pitch - M16)*2/32`）越过有效行只是未隔离的次要候选，本卡不把它当已确认根因；kernel B 的 P 平面布局不同，未触发。

在这个未补 `MTE3→V` 的构建里，结论是可操作的：**这条直写只在 kernel B 的布局下被验证；A 核回退 `anz` 条带法。** 后续 direct_ub 卡补上 `MTE3→V` 后，A 侧直接路径通过（最终构建 50/50），因此本卡的 banned 不外推到补事件后的 A 核。

## 解决配方

kernel B（保留直写，已验证）：

```cpp
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(evZa);
            WaitFlag<HardEvent::V_MTE3>(evZa);
            for (int32_t c = 0; c < KCH / 16; ++c) {
                DataCopy(l1aP[c * M64 * 16], a16[c * 16],
                         DataCopyParams(M64, 1,
                                        static_cast<uint16_t>((KCH - 16) * 2 / 32),
                                        0));
            }
```

kernel A（banned 的直写形态，后被撤回）：

```cpp
    // ---- 辅助: qL/kL 行块 [64,64] 自然行直接 → NZ L1 面 ----
    auto nzStrip = [&](const LocalTensor<half>& src, int32_t rowOff,
                       int32_t colOff, int32_t pitch,
                       const LocalTensor<half>& dstL1) __aicore__ {
        SetFlag<HardEvent::V_MTE3>(evZa);
        WaitFlag<HardEvent::V_MTE3>(evZa);
        for (int32_t c = 0; c < KCH / 16; ++c) {
            DataCopy(dstL1[c * M64 * 16], src[rowOff * pitch + colOff + c * M16],
                     DataCopyParams(M64, 1,
                                    static_cast<uint16_t>((pitch - M16) * 2 / 32),
                                    0));
        }
        SetFlag<HardEvent::MTE3_MTE1>(evZa2);
        WaitFlag<HardEvent::MTE3_MTE1>(evZa2);
    };
```

kernel A（恢复后的 `anz` 条带法）：

```cpp
    // ---- 辅助: qL/kL 行块 [64,64] NZ → l1（anz 条带法, op73 实证形）----
    auto nzStrip = [&](const LocalTensor<half>& src, int32_t rowOff,
                       int32_t colOff, int32_t pitch,
                       const LocalTensor<half>& dstL1) __aicore__ {
        for (int32_t c = 0; c < KCH / 16; ++c) {
            DataCopy(anz[c * M64 * 16], src[rowOff * pitch + colOff + c * M16],
                     DataCopyParams(M64, 1,
                                    static_cast<uint16_t>((pitch - M16) * 2 / 32),
                                    0));
        }
        SetFlag<HardEvent::V_MTE3>(evZa);
        WaitFlag<HardEvent::V_MTE3>(evZa);
        for (int32_t c = 0; c < KCH / 16; ++c) {
            DataCopy(dstL1[c * M64 * 16], anz[c * M64 * 16],
                     DataCopyParams(M64, 1, 0, 0));
        }
        SetFlag<HardEvent::MTE3_MTE1>(evZa2);
        WaitFlag<HardEvent::MTE3_MTE1>(evZa2);
    };
```

## 设计决策

- 把直写保留在 kernel B：B 的 P 平面是单一块、pitch 固定 64，直写的 srcGap 明确；A 有多行块/常驻域，pitch 与有效行更复杂。
- 不为 A 核继续调 srcGap：失败在该构建下定向重跑稳定复现，且只在 5 个中长 L 形状出现，调试成本高、收益只是每块几次拷贝。
- 保留"先怀疑调度"的教训：连续任务调度确实被误判过一轮，回退后 case34 仍失败，才把注意力转回 A 核布局。
- 路线档位：B `recommended_fastpath`；A 在未补 `MTE3→V` 的构建 `banned`，补事件后按 direct_ub 卡保留直接路径。

## 系统信息

- 平台：Ascend 310P3 / DAV_2002，CANN 9.1.0。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（`nzStrip`、s2/s3/NS staging）、`kernel/op75_nyst_b_310p.cpp`（P/KL 直写）、`kernel/op75_full_310p.cpp`（qL 直写）。
- 验证入口：`python3 tests/test_op75.py --cases 17,24,34,47,48`（定向）与四片合并 50 例。

## 性能影响

kernel B 的直写相对 `anz` 条带法，每 64-key 块少 4 次 UB→UB 拷贝和一组 `V_MTE3` 等待；同设备分相 两条相邻变体 的 NS=0 wall 基本持平（差异约 0.6%）（来源平台：310p；证据等级：tool_observed）。本卡记录的未补事件构建中 A 直写被撤回，因此没有 A 侧收益；补 `MTE3→V` 后的路线与收益见 direct_ub 卡。

## 验证信号

来源：NystromAttention FULL staging 优化会话（310P3 实机）。先 B、后 A；A 的失败由四片 full 精度定位，随后定向重跑 5 个失败 case 确认恢复。

- kernel B 直写版：case3/7/9/14 精度通过（来源平台：310p；证据等级：tool_observed）。
- kernel A 直写版：full 分片失败 case 为 17/24/34/47/48，误差 0.0147–0.2258；全部 `Lp=64` 且 `32<L<64`（来源平台：310p；证据等级：tool_observed）。
- 撤回 A 的三处直写后，定向重跑 17/24/34/47/48 全部 PASS；随后该候选版本全量主精度 50/50（来源平台：310p；证据等级：tool_observed）。
- 该构建的 A 侧直写未补 `MTE3→V`；补事件后的 A 侧直接路径见 direct_ub 卡，最终构建全量 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 `Lp=64`、且 A 核有 NS 常驻/多行块的形态上验证；Lp=128、dp=128 的 A 核未验证。
- 失败边界是 `32<L<64` 的经验区间，不是严格证明的阈值；L≤32 与 L≥64 的样本都通过，但样本有限。
- 不适用于其他算子的 UB→L1 NZ 布局；"kernel B 可以"只对本算子的 P 平面成立。
- 未决项（优先）：复现并追根因到机制层——对 L=47 的 A 核直写版 dump L1 面与 `anz` 版逐字节对比，确认错位发生在哪个 c 分片/哪一行；在定案前不要把本卡外推到其他 pitch。

## 坏实践

- 把 kernel B 上验证过的布局变换直接复制到 kernel A：两者的行块/常驻布局不同，B 的证据不能迁移。
- 失败后先怀疑任务调度：连续调度被回退后仍失败，白花一轮；应先看失败集合是否与形状/L 区间强相关。
- 用"代表例通过"代替 full 分片：A 的代表例（case9/14/29/36）全部通过，但 full 的 5 个中长 L 全挂。

## 误诊

- 最初把 case34 的错误归因于连续任务调度（"Contiguous KL residency bug specific case34"），并限制了调度范围；回退调度后仍失败，才确认是 A 核直写 NZ（agent_reported 的调度假设被 tool_observed 的回退实验否定）。

## 相关

- [直接 UB→L1 staging 少了 MTE3→V 排空，源平面被提前覆写](direct_ub_l1_staging_needs_mte3_v_drain.md)：**构建/阶段区分**——本卡记录的是未补 `MTE3→V` 的 A 核直写构建（固定复现、回退即过）；direct_ub 记录的是补 `MTE3→V` 后的直接路径候选（重跑变化=竞态，补事件后 5/5、最终 50/50）。两卡不互斥：同一路径先踩竞态；补事件后 A 侧采用直接路径，本卡的 `anz` 回退只适用于未补事件的构建。
