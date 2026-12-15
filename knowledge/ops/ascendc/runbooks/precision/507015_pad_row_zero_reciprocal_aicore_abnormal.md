---
type: "Runbook"
title: 507015 — 垫行行和为 0，全行向量倒数触发 AICore 异常
description: 把 k2 行和归一化扩到固定 64 行后，未使用垫行行和为 0，全 64 行 Div 得 inf 触发 507015；Div 前把垫行倒数输入填 1 即可。
tags: [task.debugging, topic.precision, topic.memory]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/GatherMask.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/basic_arithmetic/Div.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 507015 — 垫行行和为 0，全行向量倒数触发 AICore 异常

## 现象

把 NYST-A 里 k2 的行和归一化从“只对有效行做标量倒数”扩成“固定 64 行一次 `GatherMask` + 一次 `Div`”后，case14（小 L，尾块非满）在精度脚本里直接崩：

```
POISONED: case14: ours aclnn raise: npuSynchronizeDevice ... error code is 507015
[Error]: The aicore execution is abnormal.
```

同一候选的 case3（f16 小例）仍 PASS，说明不是整体构建/设备问题。此前该候选在 case14 上用标量倒数是通过的。

## 适用场景

- 工程形态：kernel 直调（raw-launch），softmax/归一化的倒数用向量 `Div`。
- API 路径：`GatherMask` 取行和 → `Duplicate` 填分母 → `Div` → `Broadcast`/`Muls`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`operator_family`（任何“固定块宽 + 尾部零填”的归一化）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：只处理有效行的路径不触发。

## 根因

k2 中 L<64 时，第 L..63 行是零填。向量路径对**全部 64 行**求 `1/行和`：零填行的行和为 0 → `Div` 产生 `+inf`（或 NaN）。随后 `Broadcast`/`Muls` 把 inf 带进平面，触发 AICore 异常（507015）。标量路径只对 `validLRows` 循环，天然不碰垫行，所以旧实现不暴露。

## 解决配方

before（全 64 行 `GatherMask` + `Div`，垫行分母可能为 0）：

```cpp
            GatherMask(colIdx, shf, rowGatherPattern, false, 0,
                       GatherMaskParams(1, M64, Lp / 8, 0), rsvdRows);
            PipeBarrier<PIPE_V>();
            Duplicate(skVec, 1.0f, M64);
```

after（先把连续垫行的倒数输入填 1，再做全 64 行 `Div`；有效行不变）：

```cpp
            GatherMask(colIdx, shf, rowGatherPattern, false, 0,
                       GatherMaskParams(1, M64, Lp / 8, 0), rsvdRows);
            PipeBarrier<PIPE_V>();
            if (validLRows < M64) {
                Duplicate(colIdx[validLRows], 1.0f, M64 - validLRows);
            }
            PipeBarrier<PIPE_V>();
            Duplicate(skVec, 1.0f, M64);
```

## 设计决策

- 修“分母”而不是“把路径退回标量”：填 1 只改垫行的无效值，有效行逐位不变；退回标量会丢掉整轮向量化收益。
- 垫行结果随后仍按原逻辑清零，不进入输出；因此填 1 不会污染结果。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（k2 行和归一化段）。
- 复现命令：`python3 tests/test_op75.py --one 14`（或 `--cases 9,14,15,29,34,49`）。

## 预防

- 任何“固定块宽 + 尾部零填”的向量归一化，都要检查垫行的分母是否可能为 0；`Div` 前对垫行填 1（或非零）是最小修复。
- 归一化路径改形后，用“非满行”用例（L 不是 64 的倍数）做第一道精度门。

## 验证信号

来源：op75 第 3 轮 A 变体（标量消除），k2 全 64 行倒数候选在 case14 崩，填 1 后重测。

- 失败：case14 `AclrtSynchronizeDeviceWithTimeout, error code is 507015`，`The aicore execution is abnormal`（来源平台：310p；证据等级：tool_observed）。
- 修复后 case14 `err: 8.070e-04 / 5.289e-04 gate=1.058e-03 PASS`（来源平台：310p；证据等级：tool_observed）。
- 该修复后续在代表例 14/15/29/34/49 上通过（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在“垫行分母为 0”时触发；若零填值非 0（例如 pad 成 1）不会崩但会污染结果，仍需按“垫行不参与”设计。
- 未验证场景：bf16 分母路径、Lp=128 的双 m 半（本修复在 Lp=64 快道上验证）。
- 未决项：无。

## 坏实践

- 对“整块 64 行”做 `Div` 而不处理垫行分母；崩不崩取决于该形状是否真的存在零行，导致“同一候选有的例过有的例崩”。
- 把 507015 当环境/设备问题重试（trace 里最初把它与“设备/运行噪声”混在一起）。

## 误诊

- 崩因一度被归到“dp128 双 K 面 Mmad 连发”（伴随另一个改动），单独隔离 k2 全行倒数后才确认（agent_reported）。
