---
type: "Runbook"
title: M tile 小于 64 时 L0C 读出错，扩核只留 N 轴
description: 自适应扩核让部分案例选到 TM=32 后精度 4/10 失败、误差 0.3~0.6；固定 L0C 1024-float 槽距的探针也无效，最终禁用所有 TM<64、只保留 N 维扩核，代表集回到 10/10。
tags: [task.debugging, topic.programming_model.execution_unit.cube, topic.precision]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_store/DataCopy_L0CToUB.md
    role: constraint
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# M tile 小于 64 时 L0C 读出错，扩核只留 N 轴

## 现象

310P 上的 raw Cube 线性层原来固定 `TM=64 / TN=128`，为打满 8 核引入自适应分块：在"合并后的任务数不超过 8"这一前提下，从 `{64,32,16}×{128,64,32,16}` 里挑任务数最多且面积最大的组合。

改完代表集精度失败：

```
case 0  [1,64,5,5]   fp16 err=3.5878e-01  FAIL
case 6  [1,32,17,13] fp16 err=5.8781e-01  FAIL
case 7  [1,256,5,7]  fp32 err=3.0921e-01  FAIL
case 19 [1,1024,4,4] fp16 err=3.6727e-01  FAIL
case 1/4/8/9/11/49                     PASS（误差与基线逐位相同）
```

4/10 失败、6/10 通过。把通过/失败与每个案例实际选中的 tile 对账后得到明确分界：**64×32、64×64 与合并（pair）都通过，只有 TM=32 的案例失败**。

## 适用场景

- 工程形态：kernel 直调；raw Cube 的 M/N 分块与 L0C 读出。
- API 路径：`MmadParams(m,n,k)`、L0C→UB 的 `DataCopy`（`BLOCK_MODE_MATRIX`）、分形级偏移 `tD[...]`、host 侧 tile 候选表。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：same_operator（该 kernel 的 M 轴分块）。
- 路线优先级：**banned**（M 轴）／recommended_fastpath（N 轴）——扩核只在 N 轴上做。
- 明确不适用 / 未验证：换 `Matmul` 高阶 API 时 M 分块约束不同，本卡不迁移。

## 尝试（attempt）

候选表同时启用 M 与 N 两轴的形态：

```cpp
    const int64_t candidates[][2] = {
        {64, 128}, {64, 64}, {32, 128}, {64, 32}, {32, 64},
        {32, 32}, {16, 128}, {16, 64}, {16, 32}, {16, 16},
    };
```

失败后按"L0C 第二个 N 分形的槽距不是随 tm 变、而是固定 1024 个 float"的假设改读出表达式：

```cpp
                             tD[tm * 16 * n16 + 256 * m16],
```

→

```cpp
                             tD[1024 * n16 + 256 * m16],
```

## 观测（observation）

- M/N 双轴形态：4/10 失败，误差 `3.0921e-01`~`5.8781e-01`；失败案例均选中 `TM=32`（来源平台：310p；证据等级：tool_observed）。
- 固定 1024-float 槽距探针：仍 4/5 失败（`case 0` `3.5878e-01`、`case 6` `5.8781e-01`、`case 7` `3.0921e-01`、`case 19` `6.1317e-01`），且深 K 案例误差从门内变为 `2.3645e-04` 仍通过但另一例变大——即该假设被证伪（来源平台：310p；证据等级：tool_observed）。
- 禁用 M 轴（只留 `{64,128},{64,64},{64,32},{64,16}`）：代表集 10/10 通过，每一例误差与基线逐位相同（含 N=16 与深 K）（来源平台：310p；证据等级：tool_observed）。
- 随后的全量：主精度 50/50、辅助 mixed 48/50、确定性 7/7（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 判负：该 kernel 的 M 分块必须为 64。`TM<64` 时 L0C 读出的分形排布与代码假设不符，且不是"槽距换一个常数"就能修（1024 假设被证伪）。
- 可用的扩核维度只有 N：`TN ∈ {128,64,32,16}` 能在不改变数值的前提下把任务数从 2 提到 4（深 K）或 8（小投影）。
- 处置方式：host 侧把候选表与合法性检查一起收紧，避免"默认可选、只是精度不过"的隐患留在交付里。

```cpp
        TORCH_CHECK(tm == 64 &&
                    (tn == 16 || tn == 32 || tn == 64 || tn == 128) &&
```

```cpp
    const int64_t candidates[][2] = {
        {64, 128}, {64, 64}, {64, 32}, {64, 16},
    };
```

- 未决项（优先）：`TM<64` 时 L0C 分形的真实排布未确定（`1024*n16` 与 `tm*16*n16` 两种假设都被证伪），需要写"单个 32×64 Mmad + 逐元素 dump L0C"的最小探针，从硬件读数反推槽距；在拿到该结论前不要重开 M 轴扩核。

## 预防

- 自适应分块的验证集必须覆盖每个候选 tile（本例失败只出现在 `TM=32` 的子集里，靠"通过/失败 × 选中 tile"对账才看出来）。
- 分块轴逐个放开：先只扩 N、验证全量，再考虑 M；两轴一起放开时失败无法归因到轴。

## 验证信号

来源：310P 上深 K 变体的自适应扩核实验（同源基线在同设备先复验 50/50 后再改）。

- 双轴扩核：4/10 失败，误差 `3.0921e-01`~`5.8781e-01`，失败者均为 `TM=32`（来源平台：310p；证据等级：tool_observed）。
- 固定槽距探针：4/5 失败（来源平台：310p；证据等级：tool_observed）。
- 只留 N 轴：10/10 通过、误差与基线逐位相同；全量 50/50（来源平台：310p；证据等级：tool_observed）。

## 坏实践

- 用"任务数更多 → 并行更好"直接接受 `TM=16/32` 的候选（host 的挑选规则本身会把小 tile 排到前面），而没有先验证最小 M 分块的数值正确性。
- 在 `TM<64` 上连做两次参数假设（槽距 1024）后仍继续猜：两次证伪就应按纪律禁用该轴，把预算留给 N 轴（N 轴一次就拿到 10/10）。
