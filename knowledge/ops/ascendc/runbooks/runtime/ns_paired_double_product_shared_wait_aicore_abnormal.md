---
type: "Runbook"
title: NS 配对双积（四 LoadData + 背靠背双 Mmad、共享 MTE1/M_S/S_MTE3）触发 AICore 异常
description: 把两个无依赖 NS 子块积配对发射（四个 LoadData、背靠背双 Mmad、共享 MTE1/M_S/S_MTE3 等待）后，快道在 Lp=64 触发 AICore 异常，两台设备复现，旧路径也受影响；整条配对路线回退。候选根因（L0C 第二槽、共享 M_S、S_MTE3 与两次读出的先后、背靠背双 Mmad）未隔离。
tags: [task.debugging, topic.memory, topic.attention]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T11:49:00Z'
platforms: ["310p"]
---

# NS 配对双积共享等待触发 AICore 异常，且旧路径同崩

## 现象

NS UB/L1 常驻快道（v3）已把 NS 链里的事件对显著压缩并通过 4 例定向精度。为进一步摊薄事件，把两个**无数据依赖**的 NS 子块积（`P/PT`、`u1/u1T`、`u2/u2T`、`inv/J`）配对发射：四个 `LoadData`（两组子块积的 A/B 各一次）先都发出，再一个 `MTE1_M` 等待、两次 `Mmad`、一个 `M_S`、一个 `S_MTE3`，然后两次读出。结果在 Lp=64 快道上触发 AICore 异常：

```
[Error]: The aicore execution is abnormal.
EE9999: Inner Error!
```

两台设备均复现，且**旧（非快道）路径在同一构建里也受影响**；回退配对改动后复验恢复。

## 适用场景

- 工程形态：kernel 直调（raw-launch），NS 迭代在 UB/L1 常驻快道中做子块乘积（`D=A@Xᵀ`），多 L0C 槽。
- API 路径：`LoadData`（L0A/L0B 多槽）+ `Mmad`（多 L0C 槽）+ `HardEvent::MTE1_M`/`M_S`/`S_MTE3`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（NS 快道的子块积调度）。
- 路线优先级：`banned`（配对双积共享等待）。
- 不适用/未验证：Lp=128 未尝试；单积调度（既有形）安全。

## 尝试与回退（negative_result）

尝试（逐字，`nsProductPair` 的发射段）：

```cpp
    // P134 风格任务内交错：两个无依赖 NS 积共享 MTE1/M_S/S_MTE3 等待。
    // 仅 Lp=64 使用；两积各自收缩顺序、f32 读出及 f16 舍入点完全不变。
    auto nsProductPair = [&](int32_t slotA0, int32_t slotX0, int32_t slotD0,
                             float scale0, int32_t slotA1, int32_t slotX1,
                             int32_t slotD1, float scale1) __aicore__ {
        LoadData(l0a[0], l1Ns[slotA0 * M64 * KCH], pA16);
        LoadData(l0b[0], l1Ns[slotX0 * M64 * KCH], pB64);
        LoadData(l0a[M64 * KCH], l1Ns[slotA1 * M64 * KCH], pA16);
        LoadData(l0b[128 * KCH], l1Ns[slotX1 * M64 * KCH], pB64);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        mp64.cmatrixInitVal = true;
        Mmad(l0c[0], l0a[0], l0b[0], mp64);
        Mmad(l0c[M64 * M64], l0a[M64 * KCH], l0b[128 * KCH], mp64);
        SetFlag<HardEvent::M_S>(evMS);
        WaitFlag<HardEvent::M_S>(evMS);
        SetFlag<HardEvent::S_MTE3>(evS3);
        WaitFlag<HardEvent::S_MTE3>(evS3);

        readout64(l0c[0], nsMem[slotD0 * M64 * M64]);
        ...
```

观察：崩溃在两台设备复现，且同构建的**旧路径也异常**——说明不是“快道专属的数值问题”，而是该发射/等待组合破坏了核内流水。回退后只保留“删除目标已在 UB 后的自拷贝 `Adds`”这一更小改动（v5），4/4 与全量均恢复。

## 设计决策

- 判负整条配对路线而不是继续调事件：两台设备复现 + 旧路径受累，说明不是一个可以靠“再加一个等待”修好的局部问题。
- 后续改为最小化改动（删自拷贝 `Adds`），并以“同设备交替测量”确认收益；v6/v7 的 MTE1 等待合并没有可辨识增益也一并撤回（简单性优先）。
- `banned`：配对双积共享等待不作为 NS 优化手段。
- 与 [NS 双积配对：310P 实测的两种失败排程需统一延后读出](310p_two_mmad_slots_must_resolve_before_readout.md) 互链：共享单一等待/背靠背=banned；串行化后统一延后读出=recommended_fastpath。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3；`nsProductPair` 仅 Lp=64 分支。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（NS 快道 `nsProduct`/`nsProductPair`）。
- 探针：4 例定向（9/14/15/29 类）；同设备交替测量排除噪声。

## 预防

- 多积交错前先确认“每个积的 L0A/L0B/L0C 槽在两次发射之间不重叠”，并保留至少一个“单项可回退”的检查点。
- 出现 AICore 异常且旧路径也崩时，优先回退到上一个检查点，不要在坏底稿上继续加改动。

## 验证信号

来源：op75 第 1 轮 B 变体（NS 常驻），配对双积候选在两台设备触发 AICore 异常后回退。

- 崩溃：`The aicore execution is abnormal. EE9999: Inner Error!`（配对版，两台设备复现，旧路径同构建亦异常）（来源平台：310p；证据等级：tool_observed）。
- 回退后 v3/v5 定向 `==== 4/4 PASS ====`（来源平台：310p；证据等级：tool_observed）。
- 最终 v5 全量主精度 50/50 PASS、mixed 43/50（失败集与基线一致）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖 Lp=64 快道；Lp=128 未尝试配对。
- 未验证场景：把两次 `Mmad` 放到不同 L0C/不同事件域、或加更多间隔是否能稳定（本 trace 未做）。
- 未决项（优先）：**复现并追根因到机制层**——崩溃是 L0C 第二槽、共享 `M_S`、`S_MTE3` 与两次读出之间的先后，还是背靠背双 Mmad 本身，trace 内只到“整条判负”，均未隔离。同目录 [310p_two_mmad_slots_must_resolve_before_readout](310p_two_mmad_slots_must_resolve_before_readout.md) 从另一条 trace 给出“未决 Mmad 上再发第二颗”的候选根因；本卡未独立隔离该位，两者不是互斥定案。

## 坏实践

- 用“数学无依赖”推断“可以共享等待”；硬件流水的事件还承担资源生命周期。
- 在已知不稳定的底稿上继续叠加事件合并，导致无法判断哪一项引入崩溃。

## 误诊

- 曾按“P134 风格双积交错”把它当作已验证策略复用（agent_reported），但本算子 NS 的槽/事件布局与策略卡场景不同。
