---
type: "Runbook"
title: 删 MTE2_MTE1 后的冗余 PIPE_ALL 引发非确定误差
description: 三 kernel 复合形态（FULL/NYST-A/NYST-B）里，DataCopy 后的全管屏障并非可删冗余；删掉后 case9 出现 0.145–0.568 的非确定误差，恢复后二进制与 6/6 通过版本逐字节一致。
tags: [task.debugging, topic.memory, topic.data_movement]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/PipeBarrier_ISASI.md
    role: primary
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 删 MTE2_MTE1 后的冗余 PIPE_ALL 引发非确定误差

## 现象

s3/kernel B 的每个 `DataCopy(GM→L1)` 后面都有 `SetFlag/WaitFlag<MTE2_MTE1>` 紧跟一个 `PipeBarrier<PIPE_ALL>`。按“已有 MTE2_MTE1 等待，全管屏障是冗余”的思路删掉这三处 `PIPE_ALL` 后，代表例精度门失败：case9 `max_abs_ours_vs_gold = 0.1451`（门限 1.171e-3），换成另一轮跑又出现 0.568 量级的误差——**非确定**。恢复屏障后 release `.so` 与之前 6/6 通过的版本逐字节一致。

## 适用场景

- 工程形态：kernel 直调（raw-launch），一个算子内多个 kernel（FULL / NYST-A / NYST-B）复合，手工事件管理。
- API 路径：`DataCopy`（MTE2）+ `HardEvent::MTE2_MTE1` + `PipeBarrier<PIPE_ALL>` + `LoadData`（MTE1）。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（该三 kernel 复合形态（FULL/NYST-A/NYST-B））。
- 路线优先级：`banned`（删除这些 PIPE_ALL）。
- 不适用/未验证：单 kernel 简单流水、或用 TQue 自动同步的工程不一定需要该屏障（未验证）。

## 尝试与回退（negative_result）

尝试（逐字，三处删除中的两处）：

```cpp
                    DataCopy(l1b, gmK[qBase + kb * dp + kc * KCH], ndS3);
                    SetFlag<HardEvent::MTE2_MTE1>(ev21);
                    WaitFlag<HardEvent::MTE2_MTE1>(ev21);
                    if (keyN == S3K) {
```

```cpp
                        DataCopy(l1v, gmV[vBase + dface * M64 * Sp + kb + kh], ndA);
                        SetFlag<HardEvent::MTE2_MTE1>(ev21);
                        WaitFlag<HardEvent::MTE2_MTE1>(ev21);
                        LoadData(l0a[2 * M64 * KCH], l1v, pA16);   // vT 面槽 2
```

（原形态在这两者之间都有 `PipeBarrier<PIPE_ALL>();`，另有一处在 NYST-B 的 L0B 装载前。）

观察：删后 case9 出现 0.1451 与 0.568 两个量级、不同次重跑不同值的误差（非确定）；恢复全部 `PIPE_ALL` 后同一二进制重新构建，`.so` 的 SHA256 与 6/6 通过版本逐字节一致（`af03e39a…e62b`），误差回到基线。

## 设计决策

- 判负“删屏障”而不是“再加事件”：`MTE2_MTE1` 只覆盖 MTE2→MTE1 的依赖，不覆盖 MTE2 与其它 pipe（V/标量/MTE3）在复合形态里的交互；`PIPE_ALL` 在这里承担的是“全管对齐”，无法用单个 event 等价替换。
- 恢复后按 SHA256 核对二进制，确保“最终 quick/精度”对应同一版本。
- `banned`：不要以“有 MTE2_MTE1 等待”为由删 `PIPE_ALL`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（s3 相）、`kernel/op75_nyst_b_310p.cpp`（S1/out 相）。
- 探针：`--cases 9,14,15,29,34,49` 定向；`sha256sum build/libascendc_op75.so` 与历史候选对齐。

## 预防

- 复合 kernel 的屏障删减必须逐处做“单项删除 + 全量精度 + 同二进制重跑”，一次删多处会让归因失效。
- 出现“非确定误差”时先恢复屏障验证，再考虑数值问题。

## 验证信号

来源：op75 第 1 轮 A 变体（s3/出口流水），同步削减实验被精度门否决后恢复。

- 失败：case9 `max_abs_ours_vs_gold=0.145129`，另一轮 0.568 量级，门限 1.171e-3，`pass=False`（来源平台：310p；证据等级：tool_observed）。
- 恢复后重建 `.so` 与 6/6 通过版本 SHA256 逐字节一致（`af03e39a…e62b`）（来源平台：310p；证据等级：tool_observed）。
- 该变体最终全量主精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只说明“在这套三 kernel 复合形态（FULL/NYST-A/NYST-B）里这些屏障不可删”；单 kernel 简单流水是否可删未验证。
- 未验证场景：逐个 pipe 用更细粒度事件替代 `PIPE_ALL` 的等价性（本 trace 未做）。
- 未决项（优先）：**复现并追根因到机制层**——`PIPE_ALL` 具体保护了哪一对 pipe 的交互（MTE2 与 V？MTE2 与标量？），trace 内只到“删了就非确定错”。

## 坏实践

- 把 `PIPE_ALL` 一律当“冗余同步”批量删除；它在复合形态里可能是唯一正确的全管序。
- 一次删三处屏障再测精度，失败后无法判断是哪一处。

## 误诊

- 先按“op73 已验证的等价同步形”推断可删（agent_reported），实际本算子的核内流水与 op73 不同。
