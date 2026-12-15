---
type: "Runbook"
title: 非满行 Broadcast 归一化在 310P 上产生非确定大误差
description: 用 validRows 行做 Broadcast<float,2,1> 再全平面 Mul 的 softmax 归一化，在非满 64 行/大平面时出现非确定大误差（与 32KB 临时区形态相关；容量/越界已被探针排除），只有固定 64 行零填路径才稳定。
tags: [task.debugging, topic.precision, topic.data_movement]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/adv_api/tensor_transform/Broadcast.md
    role: constraint
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 非满行 Broadcast 归一化在 310P 上产生非确定大误差

## 现象

为消除 NYST-B 每任务 64 次 `GetValue + Muls` 的标量链，把归一化改成“标量倒数 → 一次 `Broadcast<float,2,1>` 成 `[validRows, Lp]` 平面 → 一次全平面 `Mul`”。改完 case29/34 通过，但 case14（小 L、尾块非满行）出现**非确定的大误差**：同一二进制重跑，误差在 5.5e-1、2.967e+03 两个量级间跳；换独立源/临时缓冲后仍复现同一组大误差。类似地，Lp=128 的 case23 用 32KB Broadcast 临时区时也失败（err 5.562e-01）。

## 适用场景

- 工程形态：kernel 直调（raw-launch），softmax 归一化（每行乘 1/行和）。
- API 路径：`Broadcast<float, 2, 1>(dst, src, dstShape[2], srcShape[2], tmp)`；临时区大小 = dstShape 覆盖元素数 × 元素字节。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（NYST-B/FULL 的归一化路径）。
- 路线优先级：`banned`（非满行 Broadcast）；`safety_fallback`（固定 64 行零填 + GatherMask/Div）。
- 不适用/未验证：其它平台未验证；满 64 行且小平面（Lp=64）的 Broadcast 在部分用例上可用但收益不稳定。

## 根因（未追到机制层）

失败形态与“Broadcast 的行数/平面宽度/临时区布局”相关，但 trace 内**未定位到具体硬件机制**。可确证的事实：

1. 把 `validRows`（非满行）直接作为 `dstShape[0]` 时，case14 出现非确定大误差（同二进制重跑误差不同，说明不是确定性的数值轨迹偏移）；
2. 把 Broadcast 临时区放在 `tD[64]`（可用尾部 < 整块 32KB）时，case14 仍失败，改到 `skVec`/完整 `tD` 基址后同一组大误差仍复现，排除“单纯尾部越界”；
3. 把范围收紧为“只有满 64 行走 Broadcast，其余走标量 `Muls`”后 case14 恢复；Lp=128 的 32KB Broadcast（case23）即使满块也不可用；
4. 最终可用形态是“固定 64 行（尾部零填）+ `GatherMask` 取行和 + 一次 `Div` + 逐行 `Muls`”，不引入任何非满行的二维 Broadcast。

## 尝试与回退（negative_result）

尝试 A（非满行 Broadcast，逐字）：

```cpp
        // P95/P99: keep the scalar reciprocal bit trajectory, but batch the
        // per-row vector multiplies into one broadcast plus one plane Mul.
        SetFlag<HardEvent::V_S>(evVs);
        WaitFlag<HardEvent::V_S>(evVs);
        for (int32_t r = 0; r < validRows; ++r) {
            const float lr = oRow.GetValue(static_cast<uint32_t>(r * Lp));
            colIdx.SetValue(r, (lr > 0.0f) ? 1.0f / lr : 0.0f);
        }
        const uint32_t normDstShape[2] = {static_cast<uint32_t>(validRows),
                                          static_cast<uint32_t>(Lp)};
        const uint32_t normSrcShape[2] = {static_cast<uint32_t>(validRows), 1};
        LocalTensor<uint8_t> normTmp = tD.ReinterpretCast<uint8_t>();
        Broadcast<float, 2, 1>(oRow, colIdx, normDstShape, normSrcShape, normTmp);
        PipeBarrier<PIPE_V>();
        Mul(pf, pf, oRow, validPlane);
        PipeBarrier<PIPE_V>();
```

回退后的安全形态（满 64 行才走向量路径，尾块保留标量；逐字）：

```cpp
        // P95/P99: only full 64-row tiles use the batched broadcast path;
        // arbitrary tail-row counts retain the proven scalar/Muls sequence.
        SetFlag<HardEvent::V_S>(evVs);
        WaitFlag<HardEvent::V_S>(evVs);
        float mrow[M64];
        for (int32_t r = 0; r < validRows; ++r) {
            const float lr = oRow.GetValue(static_cast<uint32_t>(r * Lp));
            mrow[r] = (lr > 0.0f) ? 1.0f / lr : 0.0f;
        }
        if (validRows == M64) {
            for (int32_t r = 0; r < M64; ++r) {
                colIdx.SetValue(r, mrow[r]);
            }
            const uint32_t normDstShape[2] = {M64, static_cast<uint32_t>(Lp)};
            const uint32_t normSrcShape[2] = {M64, 1};
            LocalTensor<uint8_t> normTmp = tD.ReinterpretCast<uint8_t>();
            Broadcast<float, 2, 1>(oRow, colIdx, normDstShape, normSrcShape, normTmp);
            PipeBarrier<PIPE_V>();
            Mul(pf, pf, oRow, validPlane);
            PipeBarrier<PIPE_V>();
        } else {
            for (int32_t r = 0; r < validRows; ++r) {
                Muls(pf[r * Lp], pf[r * Lp], mrow[r], Lp);
            }
        }
```

最终判负点：连“满 64 行”的 Broadcast 在 Lp=128（32KB 临时区）下也不可用（case23 失败），FULL 分支 nKP=128 同样失败。因此 Broadcast 归一化整条路线被撤掉，改用“固定 64 行零填 + GatherMask 行和 + 一次 Div + 逐行 Muls”。

## 设计决策

- 选择“缩小适用面”而不是“继续调临时区大小”：同一二进制下误差非确定，说明不是简单的容量/越界，继续在 Broadcast 上投入无法保证复现。
- 最终路线仍保留标量倒数的舍入点（`1/lr` 在标量域算），只把“乘法/归一化”向量化，保证与基线逐位一致。
- `banned`：非满行 Broadcast 不作为归一化手段；`safety_fallback`：满 64 行零填 + GatherMask/Div（相对标量路径省 64 次读回，但与 Broadcast 相比多一次 Div 与逐行 Muls）。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_b_310p.cpp`、`kernel/op75_full_310p.cpp`（归一化段）。
- 探针：`tests/test_op75.py --cases 9,14,15,23,29,34`（含 Lp=128 补测）；同二进制重跑对比误差是否稳定。

## 预防

- 判断“非确定误差”必须同一二进制重跑 ≥2 次；一次通过不能证明竞态消除。
- 用 Lp=128/32KB 临时区的形状做边界用例，不要只用 Lp=64 代表例。

## 验证信号

来源：op75 第 3 轮 A 变体，在标量消除过程中逐候选跑代表例精度与同二进制重跑。

- 非满行 Broadcast 版在 case14 出现大误差：err 5.529e-01 与 2.967e+03 两次重跑不同（来源平台：310p；证据等级：tool_observed）。
- Lp=128 满块 Broadcast（32KB 临时区）在 case23 失败：err 5.562e-01，门限 1.000e-03（来源平台：310p；证据等级：tool_observed）。
- 改为“满 64 行才 Broadcast / 尾块标量”后 case14 通过，随后 14/15/29/34/49 代表例全通过（来源平台：310p；证据等级：tool_observed）。
- 最终固定 64 行零填 + GatherMask 路径下 case14 误差与基线完全一致（5.152e-4 量级）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡只否定“非满行 Broadcast 归一化”；满 64 行、Lp=64 的 Broadcast 在部分用例可用（但无稳定净收益，最终也未保留）；满 64 行但 Lp=128/32KB 临时区的 Broadcast 也不可用（case23）。
- 未验证场景：A2/A3 上同一 Broadcast 形态是否稳定（未验证，推断可能可用）。
- 未决项（优先）：**复现并追根因到机制层**——为什么同一二进制下非满行 Broadcast 会产生非确定误差（临时区布局/指令内部按块处理/与 V 管其它写的交互），本 trace 未定位。

## 坏实践

- 用一次通过的结果接纳“非确定误差”候选（trace 中确实先用 7/7 smoke 通过来“证明”竞态已消除，随后同案例失败并存）。
- 把 Broadcast 临时区放在只有部分尾部的缓冲（`tD[64]`）上，可用空间小于整块 32KB。

## 误诊

- 先归因“广播临时区尾部越界”，改成独立 `skVec/colIdx/tD` 后同一组误差仍复现，说明不是单纯越界（agent_reported）。
- 曾把 case14 的大误差归因于 NS（因为同时也在改 NS），实际失败集合与归一化路径绑定（agent_reported）。
