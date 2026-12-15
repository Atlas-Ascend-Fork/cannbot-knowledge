---
type: "Runbook"
title: 两个 GM→L1 连发后再读先者，A 面 Nd2Nz 会失效
description: 310P 上 A 面 Nd2Nz（MTE2）与 LoadData3D（MTE1）必须在同一操作数内一载一读，A 的全部 k 面处理完再动 B；两个 L1 装载连发后再读第一个，会把 A 操作数读成陈旧/零。
tags: [task.debugging, topic.data_movement, topic.memory]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_3D.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-11T07:14:16Z'
platforms: ["310p"]
---

# 两个 GM→L1 连发后再读先者，A 面 Nd2Nz 会失效

## 现象

迁移中的 raw Mtmad kernel 用“A/B 都先 Nd2Nz 进 L1、再分别 LoadData 进 L0”的写法。结果 S 阶段的 Mmad 输出与输入无关（eye 输入也全零/垃圾），而把同一逻辑放进从已验证工程复制来的 probe（op73-clone）里却正常（err 1.9e-5）。逐步把 clone 改成“我的加载顺序”（先 A Nd2Nz、再 B Nd2Nz，然后对 A/B 各做一次 LoadData（k 面循环时每面各一次））后，clone 也复现失败；改回“每个 L1 装载后立刻做它的 L0 装载”即恢复。

## 适用场景

- 工程形态：kernel 直调（raw-launch 裸 Mmad），手工管理 L1→L0 装载与 `MTE2/MTE1` 事件。
- API 路径：`DataCopy(l1, gm, Nd2NzParams)`（MTE2）+ `LoadData`/`LoadData3D`（MTE1）+ `Mmad`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板 probe 实测）。
- 适用粒度：`operator_family`（310P 的 L1/L0 装载序；仅 310P 实测、机制未定位）。
- 路线优先级：`recommended_fastpath`（每个操作数内一载一读；A 全部 k 面完成后再动 B）；`banned`（两个 L1 装载连发后再读先者）。
- 不适用/未验证：A2/A3 的装载序约束未验证。

## 现成探针（可按此复现）

从已验证的 kernel 复制一份到 probe 工程（`probe_s/kernel/probe73_s.cpp`），加 `mode` 参数：

- mode 1（clone 原形，逐 face 一载一读）→ 正确（err 1.9e-5）；
- mode 3（两个 L1 装载连发，再对 A/B 各做一次 LoadData）→ 失败（输出与输入无关）；
- mode 2（A 走已验证的 UB-staging 路径、B 走 Nd2Nz）→ 正确（err 7.6e-6），说明问题只在“A 的 Nd2Nz 与后续 MTE1 的时序”，不是 B 侧或 Mmad。

观察要点：失败时 A-side L0A 里读到的是 stale/zeros，L1→UB readback 也拿不到预期布局；这说明 A 的 Nd2Nz 写 L1 与随后的 LoadData3D 读 L1 之间缺少“先写后读”的强制关系（不是数值问题）。

## 根因与解释

310P 上 A 面操作数的 `Nd2Nz`（MTE2）与 `LoadData3D`（MTE1）之间缺少“先写后读”的强制关系。当第二个 `Nd2Nz` 在第一个的 `LoadData3D` 之前发出时，A 面读到陈旧或零；机制未定位（是否同一/相邻 L1 区域、cache/端口/写合并均未确认）。op73 的实证形态是“每个 L1 load 必须紧跟其 L0 load，再发下一个 L1 load”。

## 解决配方（在三个 kernel 全部应用）

before（kernel B s1 相，A/B 的 L1 装载连发）：

```cpp
        for (int32_t kc = 0; kc < kFaces; ++kc) {
            DataCopy(l1aQ, gmQ[qBase + kc * KCH], ndQ);
            SetFlag<HardEvent::MTE2_MTE1>(ev21);
            WaitFlag<HardEvent::MTE2_MTE1>(ev21);
            DataCopy(l1bK, gmKL[klBase + kc * KCH], ndK);
            SetFlag<HardEvent::MTE2_MTE1>(ev21);
            WaitFlag<HardEvent::MTE2_MTE1>(ev21);
            PipeBarrier<PIPE_ALL>();
            LoadData(l0a[0], l1aQ, pA16);
            SetFlag<HardEvent::MTE1_M>(ev1M);
            WaitFlag<HardEvent::MTE1_M>(ev1M);
            LoadData(l0b[0], l1bK, pBK);
            SetFlag<HardEvent::MTE1_M>(ev1M);
            WaitFlag<HardEvent::MTE1_M>(ev1M);
            mpS.cmatrixInitVal = (kc == 0);
            Mmad(l0c[0], l0a[0], l0b[0], mpS);
            SetFlag<HardEvent::M_S>(evMS);
            WaitFlag<HardEvent::M_S>(evMS);
        }
```

after（A 面逐个“载→读”完，再动 B；所有 k 面先入 L0，最后统一 Mmad）：

```cpp
        // A 面全进 L0 后再动 B（m200 序律, probe_s 定案）
        for (int32_t kc = 0; kc < kFaces; ++kc) {
            DataCopy(l1aQ, gmQ[qBase + kc * KCH], ndQ);
            SetFlag<HardEvent::MTE2_MTE1>(ev21);
            WaitFlag<HardEvent::MTE2_MTE1>(ev21);
            PipeBarrier<PIPE_ALL>();
            LoadData(l0a[kc * M64 * KCH], l1aQ, pA16);
            SetFlag<HardEvent::MTE1_M>(ev1M);
            WaitFlag<HardEvent::MTE1_M>(ev1M);
        }
        for (int32_t kc = 0; kc < kFaces; ++kc) {
            DataCopy(l1bK, gmKL[klBase + kc * KCH], ndK);
            SetFlag<HardEvent::MTE2_MTE1>(ev21);
            WaitFlag<HardEvent::MTE2_MTE1>(ev21);
            PipeBarrier<PIPE_ALL>();
            LoadData(l0b[kc * 128 * KCH], l1bK, pBK);
            SetFlag<HardEvent::MTE1_M>(ev1M);
            WaitFlag<HardEvent::MTE1_M>(ev1M);
        }
        for (int32_t kc = 0; kc < kFaces; ++kc) {
            mpS.cmatrixInitVal = (kc == 0);
            Mmad(l0c[0], l0a[kc * M64 * KCH], l0b[kc * 128 * KCH], mpS);
            SetFlag<HardEvent::M_S>(evMS);
            WaitFlag<HardEvent::M_S>(evMS);
        }
```

同型修改在 NYST-A 的 5 个装载点（nsProduct/s2/s3 三 pass/tAT/tBT）与 FULL 的 PV 相（P 的 LoadData3D 移到 V 的 Nd2Nz 之前）。

## 设计决策

- 用“先把 A 的所有 k 面各自载→读进 L0、再处理 B、最后统一 Mmad”的批量形态，而不是每个 k 面都 A/B 交替载入：既满足序律，又保留 k 面预进 L0 的预取收益（L0 槽足够时）。
- 没有选择“加更强同步（PIPE_ALL/更多 event）”：probe 只证明存在装载序律，未定位 L1 区域关系；序律问题仅靠 event 无法表达“先写者必须先被读”。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3；`Mmad` + `Nd2NzParams` + `LoadData3DParamsV2Pro`。
- 相关文件：`kernel/op75_full_310p.cpp`、`kernel/op75_nyst_a_310p.cpp`、`kernel/op75_nyst_b_310p.cpp`；probe：`probe_s/kernel/probe73_s.cpp`。
- 探针：`tests/probe_s`（mode 1/2/3 对照）、op73-clone。

## 预防

- 把“一载一读交替”写成 kernel 的装载模板；多个 L1 装载连发时，确认目标 L1 区域互不重叠（本处 A/B 是否复用同一段 L1 区域未定位）。
- 新 kernel 的装载序要与已验证参考工程逐点对照（clone → 逐步 morph 是最高效的定位法）。

## 验证信号

来源：op75 迁移会话，用 op73-clone 逐 mode morph 定位装载序，再在三个 kernel 应用。

- mode 2（A 走 UB-staging、B 走 Nd2Nz）正确：err 7.6e-6；A 面 Nd2Nz(dValue=64) 失败（来源平台：310p；证据等级：tool_observed，probe 输出）。
- op73-clone 原形正确：err 1.9e-5；改成“L1 双装载再 L0 双装载”后失败（来源平台：310p；证据等级：tool_observed）。
- 应用序律修复后，FULL/NYST 的 S 阶段不再出现“与输入无关”的输出；最终 FULL eye64 err 1.9e-6、rand64 4.9e-4（来源平台：310p；证据等级：tool_observed）。
- 全量精度门 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 该修复单独应用时 FULL 的总误差并未立刻下降（被同时存在的 softmax 原地折叠 bug 掩盖），因此“序律是唯一根因”只在 probe 层面被隔离证明。
- 未验证场景：A2/A3 上两个 L1 装载连发是否同样失效（未验证，推断 A2/A3 的 MTE2/MTE1 语义可能不同）。
- 未决项（优先）：**复现并追根因到机制层**——为什么第二条 MTE2 写会让第一条 LoadData3D 读到陈旧值（cache/端口/写合并），本 trace 只到“现象与序律”为止。

## 坏实践

- 先发 A/B 两个 GM→L1 拷贝、再统一 LoadData，认为“都有 MTE2_MTE1 等待就安全”。
- 在 L1 区域可能重叠时只靠 event/barrier 表达顺序，而不检查写者是否已被读者消费。

## 误诊

- 先怀疑“每次 launch 首个 Mmad 全零（E18 冷启动）”，用 2-task 对照证伪（agent_reported）。
- 先怀疑“L0 操作数槽错位/Scale/分块”，扩展 probe 到 6 个 mode 后才转到时序（agent_reported）。
