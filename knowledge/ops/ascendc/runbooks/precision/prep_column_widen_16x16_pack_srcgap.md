---
type: "Runbook"
title: "prep 列块加宽后 16×16 pack 源行距写死 64 列"
description: "把 staging kernel 的列块宽从 64 参数化到 128 时，16×16 转置 pack 的 DataCopy 源行距仍写死 srcGap=3（按 64 列算），确定性大错；行距必须随 COLS 重算 (COLS-16)/16。"
tags: [task.debugging, topic.precision, topic.data_movement.layout_transform]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopy_UBToUB_highdim_split.md
    role: primary
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# prep 列块加宽后 16×16 pack 源行距写死 64 列

## 现象

310P 稀疏注意力的 P143 prep staging kernel（一核完成 gather+cast+pad+V 转置，把 5-7 个 eager 任务并成 1 个）里，V 转置用 16×16 块 pack→`Transpose`→scatter 实现。为压任务数把列块宽 `COLS` 从 64 加宽到 128（v2 实验）后，smoke 出确定性数值错：c12（f32）`e_o` 回到 9.78 量级 FAIL，而 64 列块路径的 c06 通过——错误精确绑定"列块加宽"这一变更。

## 适用场景

- 工程形态：kernel 直调（staging/prep kernel 内 16×16 分块转置）。
- API 路径：`DataCopy`（`DataCopyParams(BLOCK16, 1, srcGap, 0)` 16×16 pack 源搬运）+ `Transpose`（16×16）+ scatter `DataCopy`。
- 验证过的平台与 CANN 版本：Ascend 310P3，CANN 9.1.0。
- 适用粒度（transfer_scope）：`operator_family`（一切把搬运行距常量化的参数化 staging kernel）。
- 路线优先级：`recommended_fastpath`。
- 明确不适用/未验证：非 16×16 分块的转置实现。

## 根因

16×16 pack 的 `DataCopyParams` 第 3 参 srcGap（单位 DataBlock=32B；half 时 1 块=16 元素）写死为 3——即 `(64-16)/16`，按旧列宽 64 计算。列块加宽到 128 后源行距应为 `(128-16)/16=7`；写死 3 使每行 pack 从错误偏移取数，转置结果整块错位。单句归因：**参数化列宽时 16×16 pack 的 srcGap 未随 COLS 重算**。

## 解决配方

before（srcGap 写死）：

```cpp
                        DataCopy(pack,
                                 kHalf[a * BLOCK16 * COLS + b * BLOCK16],
                                 DataCopyParams(BLOCK16, 1, 3, 0));
```

after（随 COLS 重算）：

```cpp
                        DataCopy(pack,
                                 kHalf[a * BLOCK16 * COLS + b * BLOCK16],
                                 DataCopyParams(BLOCK16, 1,
                                                (COLS - BLOCK16) / BLOCK16, 0));
```

## 设计决策

- 用 `(COLS-16)/16` 表达式而不是引入新常量：与 dstGap 等其他随 COLS 推导的参数保持同一来源，杜绝再次脱钩。

## 预防

- 参数化 tile 宽的 review checklist：grep 全部 `DataCopyParams` 字面量行距/块距，任何等于旧宽推导值的字面量都要替换成表达式。
- 加宽 smoke 必须含"跨列块边界读源"的用例（本例 c12 即边界形）。

## 验证信号

- 修复后 c12/c33/c43 smoke 全过且误差回到基线值：`c12 0.020829 / c33 0.003030 / c43 0.003156`（来源平台：310p；证据等级：tool_observed）。
- 同一轮 prep 路径最终 50/50 精度且 50 个误差值与基线逐案完全一致（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 未决项：无。
- 本卡只管"行距写死"；列块加宽的性能取舍（f16 128 列最终因另一病态回退 64）不在本卡范围。

## 坏实践

- 复制旧 tile 宽的实现改宽时只改缓冲尺寸与循环上界，不动 DataCopyParams 里的隐式几何参数。
