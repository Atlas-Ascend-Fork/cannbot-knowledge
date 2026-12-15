---
type: "Runbook"
title: "310P k=128 单 Mmad 宽 k 形态实证数值错（判负）"
description: "dav-m200 上每组单条 k=128 的 Mmad 配宽 Nd2Nz 装载形态实测输出错（e_o≈9），修复 A 面槽位后仍错；实证可用形态是 k=64 双片累加链。"
tags: [task.optimization, topic.precision, topic.programming_model.execution_unit.cube]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_2D.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# 310P k=128 单 Mmad 宽 k 形态实证数值错（判负）

## 现象

同上一场景（310P3 稀疏注意力裸 Mmad 主核，`OP73_KW` 环境变量切换 k 分片宽度）：为了把 kc 链长度减半，实现了 kw=128 形态——每组用一条 `m=64,n=128,k=128` 的 Mmad 跨 L0A 两面槽完成，配 `Nd2Nz` 宽装载（`ndK.dValue=128`）。在修完独立的面预装 bug（见"L0A 面预装数随 kw 缩放"卡）之后复测：kw=64 全过，**kw=128 四个代表用例全部确定性失败**，误差全部落在 V 值域量级：

```
c06 kw=128 dt=float32  e_o=9.655e+00 e_r=7.866e-03 FAIL
c32 kw=128 dt=float32  e_o=8.802e+00 e_r=7.754e-03 FAIL
c33 kw=128 dt=float16  e_o=9.777e+00 e_r=3.030e-03 FAIL
c12 kw=128 dt=float32  e_o=9.738e+00 e_r=2.083e-02 FAIL
```

错误值跨 dtype/形状稳定复现（同构建多次运行同值），属确定性形态错误而非竞态。

## 适用场景

- 工程形态：kernel 直调（raw-launch 裸 `Mmad` + `Nd2Nz` GM→L1 装载）。
- API 路径：`Mmad`（k=128 单条）、`DataCopy` Nd2NzParams（`dValue=128` 宽收缩维装载）、`LoadData2DParams`（`(NW/16)*(kw/16)` 行参数）。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/dav-m200），CANN 9.1.0。
- 适用粒度（transfer_scope）：`platform_wide`（dav-m200 裸 cube 路径上"单条 k=128 Mmad + 宽 Nd2Nz"这一形态类）。
- 路线优先级：`banned`（在 310P 裸 Mmad 路径上不要采用 k=128 单 Mmad 宽装载形态求链长减半；需要更长 k 时优先考虑外部形态如 Matmul 对象并独立验证）。
- 明确不适用/未验证：k=128 经 `LoadData3D`/其他装载路径、或经 Matmul 对象的等价形态未在本 trace 验证（Matmul 对象 raw-launch 批形态另有判负卡）。

## 根因

机制层未追到底：E4 邻域（k=128 宽 Nd2Nz + 单 Mmad 跨两 A 面槽的装载/消费组合）在本片实证产错，但错误发生在装载对齐、NZ 分块或 Mmad 参数的哪一环未定位。已排除项：A 面槽位预装数（独立修复后 kw=64 已净，kw=128 仍错）。

## 判别方法

- 同一构建内 A/B：`OP73_KW=64` 全过、`OP73_KW=128` 全错、错误值确定（不随运行变化）→ 形态错误而非竞态/同步。
- 误差量级 ≈ V 值域（≈9）→ S 半平面已污染，指向 QKᵀ 的 A/B 装载组合。

## 解决配方

无代码修复——判负处理：默认切回实证形。

```cpp
    const int32_t kWidth = env_int("OP73_KW", 64);   // 128 形 2026-11-28 实证数值错(E4 邻域), 判负
```

采用形态：每组 2 条 k=64 Mmad 沿 L0C 累加（`cmatrixInitVal=(g==0)`），配合 `kFaces=NW/KCH` 双 A 面槽。

## 设计决策

- 判负而不是继续修：可用的 64 双片链已 50/50 过精度门，k=128 的收益（链长减半）相对风险不成比例；按"未证形不默认启用"存档。
- 保留 `OP73_KW` 开关使形态可复测，判负结论可被后续推翻。

## 预防

- 在 dav-m200 裸 Mmad 路径上引入新的 k 宽形态前，先用最小代表集 A/B 实证数值，再谈性能。

## 验证信号

- 修复面预装数后的同构建 A/B：kw=64 四例全 PASS（e_o==e_r），kw=128 四例全 FAIL（e_o 8.802~9.777）（来源平台：310p；证据等级：tool_observed）。
- 后续进化轮均基于 kw=64 双片链完成 50/50 精度与性能门（未调容差、未跳用例；来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 未决项（优先）：复现并追根因到机制层——k=128 宽 Nd2Nz 的装载对齐/NZ 分块/Mmad 参数哪一环产错；若是可修的参数问题，判负可翻案。
- 推断可迁移（未验证）：同代 m200 类芯片上其他收缩维宽装载形态可能同病，需独立实证。

## 坏实践

- 以"链长减半=更快"的直觉直接把实证形 k=64 换成 k=128 单 Mmad 而不重跑数值门。
