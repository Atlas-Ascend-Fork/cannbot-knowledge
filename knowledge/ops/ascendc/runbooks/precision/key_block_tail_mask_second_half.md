---
type: "Runbook"
title: 128-key 块化后第二半列尾掩码必须单独生成
description: 把 s3 的 QK 外层块从 64 提到 128 后，末键块仍用 128 位掩码按偏移消费第二半，S=127 时第二半掩码错；改为两个 64 列掩码分别生成。
tags: [task.debugging, topic.precision, topic.attention]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/Compare.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/Select.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T11:46:00Z'
platforms: ["310p"]
---

# 128-key 块化后第二半列尾掩码必须单独生成

## 现象

为把 s3（landmark 聚合）的 QK 外层块从 64 提到 128，重写了“末键块掩码”。跨 128/64 混合块的用例（case14）通过，但 S=127（第二个 64 列半块只剩 63 个有效键）的 case9 失败：`max_abs_ours_vs_gold = 0.0987`，门限 `1.171e-03`，`pass=False`，重跑 4 次一致（确定性错，不是竞态）。同一批 6 例里 4 过 2 败，失败的正是末块第二半涉及尾掩码的两个。

## 适用场景

- 工程形态：kernel 直调（raw-launch），分块 attention 的末块 key 掩码（`Compare` 生成掩码 + `Select` 填 `NEG_BIG`）。
- API 路径：`Duplicate`/`Compare`/`Select`，掩码为 `int8_t` 平面；`skVec` 复用为阈值。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`operator_family`（任何“外层块加宽后尾块掩码”的分块 kernel）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：整块（无尾）路径不受影响。

## 根因

外层块宽 `S3K=128`，末键块 `rem = S % 128`（case9 为 127）。原实现把 `rem` 一次性 `Compare` 成 128 位掩码，再在第二半 `Select` 时**按 64 偏移消费同一个掩码**：

```cpp
    Duplicate(skVec, static_cast<float>(rem), S3K);
    Compare(keyMask, colIdx, skVec, CMPMODE::LT, S3K);
```

`Compare` 的输出按 bit 打包：128 个元素的比较结果占 128 bit = 16 字节，第二半（列 64..127）逻辑上从 bit 64 = byte 8 开始。原实现把 `rem` 一次性 `Compare` 成这 16 字节掩码，再在第二半 `Select` 时用 `keyMask[64]`（byte 64）消费——byte 64 已越过 16 字节结果，读到相邻 UB，第二半掩码整体错位。

列号换算本身不是错误来源：用全局列号 64..127 与阈值 `rem` 比较，和用局部列号 0..63 与 `rem-64` 比较，生成的 64 个判断完全一致。真正的问题是掩码地址：第二半若直接消费 byte 8，又不满足 `Select` 对掩码起址的 32B 对齐要求。after 在 32B 对齐的 `keyMask[M64]`（byte 64）处单独生成第二份 64 列掩码，并让 `Select` 从同一地址消费，写读同址且对齐。

边界差异：S=127 时末块两个半块的有效键数分别为 64、63。S=129 时末块两个半块分别为 1、0，第二半应全遮。

## 解决配方

before：

```cpp
    // 末键块掩码（key < rem）: skVec 复用为 rem 阈值
    Duplicate(skVec, static_cast<float>(rem), S3K);
    LocalTensor<int8_t> keyMask = mrowBuf.Get<int8_t>()[128];
    Compare(keyMask, colIdx, skVec, CMPMODE::LT, S3K);
    Duplicate(negRow, NEG_BIG, Lp);   // negRow 复原（skVec 改动不影响）
```

after：

```cpp
    // 末键块两个 64 列掩码分别生成，避免 Select 偏移消费 128 位掩码。
    Duplicate(skVec, static_cast<float>(rem), M64);
    LocalTensor<int8_t> keyMask = mrowBuf.Get<int8_t>()[128];
    Compare(keyMask, colIdx, skVec, CMPMODE::LT, M64);
    Duplicate(skVec, static_cast<float>(rem - M64), M64);
    Compare(keyMask[M64], colIdx, skVec, CMPMODE::LT, M64);
    Duplicate(negRow, NEG_BIG, Lp);   // negRow 复原（skVec 改动不影响）
```

## 设计决策

- 选择“两个 64 列掩码分别生成”而不是“给 128 位掩码加偏移参数”：`Compare` 的阈值是标量，第二半必须用 `rem-64` 而不是 `rem`，分开生成最直接；也避免对 128 位掩码做偏移消费时的对齐假设。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（s3 末键块掩码段）。
- 探针：S=127（`q=[3,12,127,60]`）这一例是最小暴露点；S=128 整块不暴露。

## 预防

- 外层块加宽后，尾块掩码要按“每个半块各自的剩余长度”生成；把 `rem` 与 `rem-64` 写进注释，并为第二半单独使用 32B 对齐的掩码地址。
- 精度集必须分别覆盖 S=127 的第二半部分有效、S=129 的第二半全遮，不要只测整块和混合块。

## 验证信号

来源：op75 第 1 轮 A 变体（s3 128-key 块化），末块掩码失败后用精度 JSON 逐例定位，改两个掩码后重跑定向。

- 修复前 case9 `max_abs_ours_vs_gold=0.098735`（门限 1.171e-03，`pass=False`，4 次一致）（来源平台：310p；证据等级：tool_observed）。
- 修复后定向 2 例：case9 True 0.000551（门限 1.171e-03）、case29 True 0.001304（门限 2.615e-03）（来源平台：310p；证据等级：tool_observed）。
- 该变体最终全量主精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只影响“外层块 128、末块需按半块处理尾掩码”的形状（含 S=129 的第二半全遮）；整 128 块与 64 块路径不受影响。
- 未验证场景：外层块 256 时需按 4 个 64 列半块分别生成。
- 未决项：无。

## 坏实践

- 用“整块用例通过”接纳块宽改动。
- 对 128 位列掩码做 `[64]` 偏移消费，并假设其对齐/语义与 64 列掩码一致。

## 误诊

- 修复前先怀疑“n=128 的 Mmad/读出改变了数值轨迹，NS 混沌放大”（因为 case29 也失败），但 case29 的失败是同一掩码问题的连带（agent_reported）。
