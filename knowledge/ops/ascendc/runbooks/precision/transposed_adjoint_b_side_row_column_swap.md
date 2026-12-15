---
type: "Runbook"
title: 转置伴随作 B 面时地址行列互换（Lh=1 不可见）
description: tBT = tAT@J6 里 J6 以转置伴随作 B 面，地址按 (行=kc, 列=nh2) 写错；Lh=1 时 64×64 方块对称而无感，Lp=128 才暴露。
tags: [task.debugging, topic.precision, topic.data_movement]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# 转置伴随作 B 面时地址行列互换（Lh=1 不可见）

## 现象

L=97 案在 NS 收敛、readSubF 修好后，最后一步 `tBT = tAT@J6` 仍错（tBT 误差 2.39）。用 `v=ones` 探针把上游 `tA` 强制成全 1（隔离 s3/tA），tBT 仍错；dump 后对比发现 B 面装载的 `J6` 子块是“转置错位”的版本：行方向对应的是 kc（landmark 列块），列方向对应的是 nh2（m 半），而代码按相反顺序取地址。

## 适用场景

- 工程形态：kernel 直调（raw-launch），NS 的自然序主本 + 转置伴随（J=invᵀ）以 GM 槽存放，乘积用 `D=A@Xᵀ` 规则发射。
- API 路径：`DataCopy(l1b, gmH[...], Nd2NzParams)` 的基址算式 `(slot*Lp + row*M64)*Lp + col*M64`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`same_operator`（Nystrom 的 NS 伴随乘积）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：Lh=1（Lp=64）路径不暴露；未验证其它槽布局。

## 根因

`gmH` 里每个 128×128 槽按 `[Lp, Lp]` 行主序存放。`J6` 是转置伴随，若把它当 X 面用（`D = A@Xᵀ`），则 X 的“行”应是 `nh2`（输出列方向的 m 半）、“列”应是 `kc`（收缩维块）。原实现写成了：

```cpp
                    ndA.srcDValue = static_cast<uint16_t>(Lp);
                    DataCopy(l1b, gmH[hBase + (SL_INV * Lp + kc * M64) * Lp +
                                      nh2 * M64],
                             ndA);
```

即行偏移用 `kc`、列偏移用 `nh2`——正好互换。`Lp=64` 时只有一个 64×64 块，行列互换落到同一个基址（`kc=nh2=0`），bug 完全没有表现；`Lp=128` 时四个子块被交叉取错。

## 解决配方

before：

```cpp
                    ndA.srcDValue = static_cast<uint16_t>(Lp);
                    DataCopy(l1b, gmH[hBase + (SL_INV * Lp + kc * M64) * Lp +
                                      nh2 * M64],
                             ndA);
```

after：

```cpp
                    ndA.srcDValue = static_cast<uint16_t>(Lp);
                    // X = inv6-nat [n=l 行 = nh2, k=l' 列 = kc]（勿 swap）
                    DataCopy(l1b, gmH[hBase + (SL_INV * Lp + nh2 * M64) * Lp +
                                      kc * KCH],
                             ndA);
```

## 设计决策

- 选择“修正 B 面基址”而不是“给 J 槽另存一份转置版”：后者要多一份 GM 与一次转置搬运，且在 NS 每轮都要维护两份。
- 在代码里保留 `X = …-nat [n=…, k=…]（勿 swap）` 注释，把“该槽的自然序与作为 A/X 面时的行/列含义”写在调用点，防止后续再被改回去。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（tBT 相，NS 槽 `SL_INV`）。
- 探针：`v=ones` 输入让上游全 1、单独 dump tBT；或 `dbgStop` 在 tBT 前停。

## 预防

- 每个“自然序/转置伴随”槽在代码里标注 `[行含义, 列含义]`，并在 `D=A@Xᵀ` 的调用点核对。
- Lp=128 的 2×2 子块矩阵是暴露行列互换的最小探针（四个子块取值不同即可）。

## 验证信号

来源：op75 迁移会话，`v=ones` 隔离上游后改基址，重建冒烟。

- 修复后 tBT 探针误差回落到数值级，L=97 冒烟通过，7 个冒烟用例全通过（来源平台：310p；证据等级：tool_observed）。
- 随后全量精度门 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只影响 `Lh>1`；Lp=64 时行列互换不可见。
- 未验证场景：若未来把 NS 槽改成 f16 主本（NZ 布局），行列含义需重新推导。
- 未决项：无。

## 坏实践

- 用 `Lp=64` 的绿色结果推断“转置伴随地址没问题”。
- 在 B 面基址里同时出现两个块索引时不写注释，后续维护极易 swap 回去。

## 误诊

- 曾怀疑 tBT 的上游 `tAT`（s3）有错，先做 `v=ones` 隔离才把范围缩到 B 面地址（agent_reported）。
