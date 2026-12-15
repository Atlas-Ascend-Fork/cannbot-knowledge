---
type: "Runbook"
title: L0B 的 V 槽用 8KB 偏移装载，D 非 64 对齐的 padded 例出错
description: PV 的 B 侧 V 槽按 KCH*KCH（8KB）偏移，而 op73 实证槽是 128*KCH（16KB 对齐）；D 非 64 对齐的 padded 例把 V 读成 strided，NYST 误差从 1e3 量级降到 0.5 量级。
tags: [task.debugging, topic.memory, topic.data_movement]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_2D.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# L0B 的 V 槽用 8KB 偏移装载，D 非 64 对齐的 padded 例出错

## 现象

FULL/NYST 的大 shape 例（S=64,D=64）能过（err 0.0003 量级），而带 pad 的小例（S=16,D=8）整案错（err 0.596 量级）。用 `dbgS=3` 把 P 换成 identity 直接看“kernel 实际加载的 V B 面”：S=16 时 O 的第 0 列等于 V 第 0 列，但**第 1 列等于 V 的第 4 列**，其余列为 0——即 B 面被读成 strided 布局；同一代码在 S=64 时 B=V 逐位正确（err 0.0）。

## 适用场景

- 工程形态：kernel 直调（raw-launch），`O = P@V` 的 B 侧 `vT` 用 L0B 第二槽装载。
- API 路径：`LoadData(l0b[offset], l1bV, pBV)` + `Mmad(l0c[...], l0a[...], l0b[offset], mpPV)`；`KCH=64`，`M64=64`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`platform_wide`（L0B 槽寻址）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：单槽（offset=0）路径不受影响。

## 根因

L0B 的槽按 **128 行** 的 NZ 面分配（op73 的实证槽是 `128 * KCH` 个 half = 16KB），而代码里 V 槽的偏移写成了 `KCH * KCH`（64×64 = 8KB）。当 B 侧面的行数与 P 的 n 相同时，8KB 偏移会让 V 的装载起点落在“半行”位置，`LoadData2D` 按 64 列步长读，得到 `[V0, V4, 0, 0, …]` 这种 strided 结果；D=64/满行时列步长恰好与 8KB 对齐，所以“看起来对”。

## 解决配方

before：

```cpp
            LoadData(l0b[KCH * KCH], l1bV, pBV);
            ...
            Mmad(l0c[M64 * 128], l0a[M64 * KCH], l0b[KCH * KCH], mpPV);
```

after：

```cpp
            LoadData(l0b[128 * KCH], l1bV, pBV);
            ...
            Mmad(l0c[M64 * 128], l0a[M64 * KCH], l0b[128 * KCH], mpPV);
```

（同型修改在 FULL 与 NYST-B 的 PV 相；NYST-A 的 tBT 再用第三槽，见后续槽表。）

## 设计决策

- 用“128 行”作为 L0B 槽高，与 op73 已验证的 B 侧 NZ 面一致；不按 `n`（P 的列数）去省空间——省下来的空间换来的是跨形状的 strided 读。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3；`l0bBuf` 大小、`LoadData`/`Mmad` 的槽偏移。
- 相关文件：`kernel/op75_full_310p.cpp`、`kernel/op75_nyst_b_310p.cpp`。
- 探针：`dbgS=3`（PV 前把 P 换 identity，O 直接暴露 B 面内容）；对比 S=16 与 S=64。

## 预防

- L0B 槽偏移只按“槽号 × 槽高（128 行）× KCH”计算，禁止用 `KCH*KCH` 这种“看起来是 64×64”的表达式。
- 用 `P=I` 探针在小 D/padded 形状上检查 B 面布局，不要只用满尺寸例。

## 验证信号

来源：op75 迁移会话，`dbgS=3` 看到 strided-B 后改槽偏移，重建并逐个 shape 跑误差表。

- 修复前：S=16 D=8 的 FULL err 0.640625、0.5960（两个探针版本），S=64 D=64 正常（来源平台：310p；证据等级：tool_observed）。
- `dbgS=3` 在 S=64 时 B=V 逐位一致（err 0.0），S=16 时 B=[V0, V4, 0…]（来源平台：310p；证据等级：tool_observed）。
- 修复后 NYST f32 S=1016 L=2 的误差从 1e3 量级降到 5.3e-1 量级，f32 S=293 同样降到 5.4e-1 量级（来源平台：310p；证据等级：tool_observed）。
- 后续配合 softmax 折叠/ host pad 修复，全量精度门 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 单槽（offset=0）PV 不受影响；第二槽 + D 非 64 对齐时暴露。仅 D=64 实测通过；其他 64 倍数未验证。
- 未验证场景：A2/A3 的 L0B 槽高度约束（未验证）。
- 未决项：无。

## 坏实践

- 用 `KCH*KCH` 当“第二个 64×64 面”的偏移；在 64 列整数倍形状下永远正确。
- 只用 S=64/D=64 的满尺寸例验证 PV 槽布局。

## 误诊

- 修复前先怀疑“P 的 softmax 输出错”（因为 P 在小例上 rowsum≈0.49 而非 1.0），把 P 逐值对拍后发现 P 本身正确、问题在 V 的 B 面（agent_reported）。
- 中途 `dbgS=3` 的输出与正常路径证据“矛盾”，实际是 S=16 与 S=64 的 B 面布局不同所致（agent_reported）。
