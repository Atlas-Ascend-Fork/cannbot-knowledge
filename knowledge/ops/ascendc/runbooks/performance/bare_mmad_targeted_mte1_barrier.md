---
type: "Runbook"
title: "bare-Mmad 定向 M_MTE1 收缩真收益，盲删事件中性"
description: "裸 Mmad 链同步优化：只删无消费者自等待或合并读出等待是噪声级中性；把逐面 PIPE_ALL 换成只保护真实 L0 复用的 M_MTE1 + MTE1 队列共享等待才有 4-7% 实测收益。"
tags: [task.optimization, topic.attention, topic.implementation.synchronization]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/PipeBarrier_ISASI.md
    role: constraint
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# bare-Mmad 定向 M_MTE1 收缩真收益，盲删事件中性

## 现象

310P 纯 kernel 注意力（每单元 QKᵀ 多组 Mmad + softmax + PV Mmad，裸 `Mmad`/`LoadData`/`LoadData2D` 形态）整轮代表例几何平均低于参考实现（未达验收线），每单元同步点 78~93 个。把同步优化拆成四个可独立回退的实验逐个 A/B（同构建、同代表例、独立 build_bX 目录 + `OP73_LIB` 锚定）：

- B1 合并同一 `readout64` 的两个 L0C 半平面读出等待 → **中性**（c33 约 -0.8%；c41 约 +0.4%，同构建 A/B）。
- B2 删除无消费者的暖读 `MTE2_V` 自等待 → **中性**（c33 约 +0.1%，同构建 A/B）。
- B3 `M_MTE1` 只保护真实 L0 复用 + MTE1 队列共享一次等待 → **真收益**：c33 约 -6.3%、c41 约 -4.6%（同构建 A/B）。
- B5 PV 段屏障清理 → **多 V 块例收益**：c20 约 +6.9%（同构建 A/B）。
- 整包（B1+B2+B3+B5）：精度 50/50（误差与基线逐位一致）+ 整轮代表例几何平均相对基线约 +6.55%。

## 适用场景

- 工程形态：kernel 直调（单核裸 cube 链：Mmad + LoadData/LoadData2D + Vector softmax 的混合管线）。
- API 路径：`PipeBarrier<PIPE_ALL>`、`SetFlag/WaitFlag<HardEvent::M_MTE1/MTE1_M/M_S/MTE2_MTE1>`、`Mmad`、`LoadData`。
- 验证过的平台与 CANN 版本：Ascend 310P3（dav-m200），CANN 9.1.0。
- 适用粒度（transfer_scope）：`operator_family`（裸 cube 多组循环内核的同步结构）。
- 路线优先级：`recommended_fastpath`（B3/B5 形态）；"盲删事件"路线 `banned`（实证无效）。
- 明确不适用/未验证：跨核同步、AICore+AIV 混合（P121 完整 SplitFuse）形态。

## 根因（为什么只有 B3 有效）

- B1/B2 删的是**无消费者或同管序内**的等待——它们的延迟本来就没暴露在关键路径上，删掉只减同步指令数不减关键路径（分相数据佐证：c33 主核 Task 耗时分相 scalar 约 31% / mte2 约 30% / vec 约 29% / **mac 仅约 2.4%**——瓶颈是搬运与串行等待，不是 MAC 吞吐）。
- B3 改变的是**依赖结构**：原形态每装一张 A 面就 `PIPE_ALL` 全管排空一次（面循环内 2 次/组）+ 每条 Mmad 后 `M_S` 自等；新形态只在"上一组最后一次 Mmad 的 L0A 复用点"用 `M_MTE1` 收口一次，两张 A 面与后续 K 同在 MTE1 管内由 K 的 `MTE1_M` 一次等待共同保证——Q 的 GM→L1 装载得以与上一组 Mmad 真重叠。
- 收益判据：同步点静态计数 c33 93→46、c41 78→38，但计数下降本身不是收益证明（B1/B2 也降计数却中性）；收益来自"消除全管屏障形成有效重叠"。

## 解决配方

B3 核心（A 面装载段，before = 逐面全管屏障 + 自等）：

```cpp
            for (int32_t kcg = 0; kcg < kFaces; ++kcg) {   // A 预进 l0a 双槽
                PipeBarrier<PIPE_ALL>();   // [bisect] 恢复一轮实证形
                LoadData(l0a[kcg * M64 * KCH], l1aQ[kcg * M64 * KCH], pA16);
                SetFlag<HardEvent::MTE1_M>(ev1M);
                WaitFlag<HardEvent::MTE1_M>(ev1M);
            }
```

after（只在真实复用点收口 + MTE1 管内自序）：

```cpp
            // 上一组最后一次 Mmad 仅需在复用 L0A 前收口；Q 的 GM→L1
            // 已与该 Mmad 重叠。两张 A 面与后续 K 同 MTE1 管有序，
            // 由 K 的 MTE1_M 一次等待共同保证，不再逐面全管屏障。
            if (g > 0) {
                WaitFlag<HardEvent::M_MTE1>(evMM);
            }
            for (int32_t kcg = 0; kcg < kFaces; ++kcg) {
                LoadData(l0a[kcg * M64 * KCH], l1aQ[kcg * M64 * KCH], pA16);
            }
```

B3 配套（Mmad 段：用事件对把"L0A 可复用"通知下一组，替代 M_S 自等）：

```cpp
                LoadData(l0b[0], l1bK, pBK);
                SetFlag<HardEvent::MTE1_M>(ev1M);
                WaitFlag<HardEvent::MTE1_M>(ev1M);
                mpS.cmatrixInitVal = (g == 0);
                Mmad(l0c[0], l0a[0], l0b[0], mpS);
                if (g + 1 < nGrp) {
                    SetFlag<HardEvent::M_MTE1>(evMM);
                }
```

B5（PV 段：上一块 LoadData 已由 MTE1_M 收口、上一 Mmad 已由 M_S 收口，删跨块全管屏障）：

```cpp
        for (int32_t vc = 0; vc < hvp; vc += NW) {
            // 上一 V LoadData 已由 MTE1_M 收口，上一 Mmad 已由 M_S 收口；
            // l1bV/l0b 复用无需再跨全管排空。
            const int32_t vci = vc / NW;
```

被判负的"盲删"形态（B2，无消费者的 MTE2_V 自等待删除——中性，不采用为"优化"叙事）：

```cpp
                    SetFlag<HardEvent::MTE2_V>(ev2V);
                    WaitFlag<HardEvent::MTE2_V>(ev2V);
→                  // 暖读无消费者；后续 Nd2Nz 同 MTE2 管有序，免 MTE2_V 自等待。
```

## 设计决策

- 五实验各自独立构建（build_b1…b5）+ 代表例 smoke（4-6 例）+ 误差逐位一致验证，然后整包晋级——单实验结论不被整包噪声污染。
- 保留 B1/B2 为"低风险同步清理"但明说其中性：报告里区分"删事件"与"改依赖结构"，避免把 B3 收益误归因于删事件。
- 放弃方向：机械继续删 flag（keep-prof 显示 MTE2/Vector 时间不变、收益来自关键路径缩短，再删无益）；转向 staging 合并与输出宽收窄。

## 性能影响

- 整包相对基线（同算子裸 Mmad 链）：整轮代表例几何平均约 +6.55%；同构建 A/B 逐例 c33 约 -6.3%、c41 约 -4.6%、c20 约 +6.9%；keep-prof 主核每单元耗时 c33 约 -7%、c41 约 -6.6%（来源平台：310p）。
- B1/B2 单独：±1% 内（中性）（来源平台：310p）。

## 预防

- 同步优化先画依赖链：每个屏障保护哪两个访问、在哪个存储、是否同管——同管序内的等待是删除候选但别指望收益；跨管真实依赖才值得换定向事件对。
- 用 op_summary 分相（scalar/mte2/vec/mac 时间）先确认瓶颈在搬运/等待而非 MAC。

## 验证信号

- B3 代表例 4/4 PASS 且 e_ours==e_ref；B5 6/6 PASS（含多 PV 块例）；整包 50/50 PASS、0 respawn、误差与基线逐位一致（来源平台：310p；证据等级：tool_observed）。
- 性能数字见"性能影响"（performance.json/msprof_run.log 实测；来源平台：310p；证据等级：tool_observed）。
- 分相证据：c33 主核 Task 耗时分相 scalar 约 31% / mte2 约 30% / vec 约 29% / mac 约 2.4%；四相合计约 92.4%，其余约 7.6% 未归入（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 未决项：B3 形态在"组数极少（nGrp=1）"的形状上退化为原形（`g>0` 条件不触发），该域收益未单测。
- 整包相对参考实现仍未达验收线（<1.0）——本卡只是必要非充分组件，过线靠与 staging 合并 + N64 收窄叠加。

## 坏实践

- 以"同步点计数下降"汇报优化成果——B1/B2 计数也降但中性；只有关键路径实测变化算数。
