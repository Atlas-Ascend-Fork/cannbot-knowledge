---
type: "Runbook"
title: 翻转 GEMM 的 B 装载 extConfig 须 (TK<<16)|tn
description: 1×1 卷积写成 A=权重[out_ch,K]、B=输入[K,spatial] 的翻转 GEMM 后首投影错 0.47~0.9；扫描八组 LoadData3D 配置，只有 extConfig=(TK<<16)|tn 与参考逐位一致。
tags: [task.debugging, topic.precision, topic.programming_model.execution_unit.cube, topic.data_movement]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_3D.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-12T03:28:04Z'
platforms: ["310p"]
---

# 翻转 GEMM 的 B 装载 extConfig 须 (TK<<16)|tn

## 现象

310P 上为了省掉三次大 transpose，把门控的两个 1×1 投影改成"翻转 GEMM"布局：`A = 权重[out_ch, K]`、`B = 输入[K, spatial]`、输出 `[out_ch, spatial]`。为此新写了一个 kernel：A 用 `Nd2NzParams` 从 GM 搬到 L1，B 也用 `Nd2NzParams`（`nValue=TK`、`dValue=tn`），再用 `LoadData3DParamsV2Pro` 分别把 A/B 从 L1 搬到 L0A/L0B，最后 `Mmad`。

先跑 0/3 例探针：`case 0`（`[1,64,5,5]` fp16）误差 `4.7089e-01`，另外两例在 0.5~0.9 量级；把中间量 dump 出来确认**第一个翻转投影就已经错**（`conv1` 列方向最大残差在 0.5 量级），BN 和后续投影只是继承。

## 适用场景

- 工程形态：kernel 直调；raw Cube（`Nd2Nz` GM→L1、`LoadData3DParamsV2Pro` L1→L0、`Mmad`）。
- API 路径：`LoadData3DParamsV2Pro` 的 `channelSize` / `enTranspose` / `extConfig`，`Nd2NzParams`，`MmadParams`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：same_operator（同一 kernel 的操作数布局选择）。
- 路线优先级：recommended_fastpath——走翻转 GEMM 时用这组参数；若不允许做布局扫描，则退回逐位置（position-major）投影路径，代价是每前向多两次大 transpose。
- 明确不适用 / 未验证：本例观察到误差随 `enTranspose` 位变化，但官方定义 B（L0B）目标下该位无效（L1→L0B 自动转置），作用路径未隔离（未验证）。只在 tp16 的小 K 形状上验证；未验证 f32 操作数（本算子 f32 也先 cast 到 f16）。

## 根因

`LoadData3DParamsV2Pro::extConfig` 是一个 64 位打包字段，按官方公式 `extConfig = (mStartPt<<48) | (kStartPt<<32) | (mExtension<<16) | kExtension`，其中 `mExtension`/`kExtension` 分别描述目的操作数 height/width 维的传输长度（对应 L1 上 `[TK, tn]` 的 Nz 块如何切分）。翻转 GEMM 的 B 是 `[K, spatial]`：K 是收缩维、spatial 是输出维，L1 里按 `[TK, tn]` 组织。

初始形态按"`channelSize = tn`、`extConfig = (tn << 16) | TK`"写，等价于把输出维 tn 放到 `mExtension`、收缩维 TK 放到 `kExtension`；本布局的正确取法是 TK 放 `mExtension`、tn 放 `kExtension`（即 `extConfig = (TK<<16) | tn`）。放反后切块粒度与 Nz 布局不符，L0B 里每个分形取到的是错位的行，所以第一投影就整体错，误差 0.47~0.9。

实测扫描（同一二进制，`mode` 位控制三件事：bit0 `enTranspose`、bit1 `extConfig` 高低位互换、bit2 `channelSize=TK`）八组结果：

| mode | 含义 | `case 0` 结果 |
|---|---|---|
| 0 | 原配置（tn 在高 16 位、TK 在低 16 位，不转置） | 失败 |
| 1 | 加 `enTranspose=true` | 失败 |
| 2 | TK 在高 16 位、tn 在低 16 位 | **通过，误差回到基线的 `7.4923e-4`** |
| 3 | mode2 + `enTranspose=true` | 通过 |
| 4 | 仅 `channelSize=TK`（无高低位互换） | 失败（`0.389557`） |
| 5 | `channelSize=TK` + `enTranspose=true` | 失败（`0.389557`） |
| 6 | mode2 + `channelSize=TK` | 通过 |
| 7 | mode2 + `channelSize=TK` + `enTranspose=true` | 通过 |

因此：**决定正确性的是 `extConfig` 的高低位互换**；`enTranspose` 与 `channelSize` 单独都不改变通过/失败判定（mode1/4/5 仍失败）。其中 `enTranspose` 在 B（L0B）目标下按官方定义无效，作用路径未隔离：本例观察到误差随该位变化，但该变化不能归因到 L0B 转置（未验证）。

## 解决配方

before（初始参数）：

```cpp
    LoadData3DParamsV2Pro pB;
    pB.channelSize = tn;
    pB.enTranspose = true;
    pB.extConfig = (static_cast<uint64_t>(tn) << 16) |
                   static_cast<uint64_t>(TK);
```

after（`extConfig` 高低位互换；交付版本固定为这一组，去掉 `enTranspose`）：

```cpp
    pB.channelSize = tn;
    pB.enTranspose = false;
    pB.extConfig = (static_cast<uint64_t>(TK) << 16) |
                   static_cast<uint64_t>(tn);
```

配套的 B 侧 GM→L1 描述不变（`nValue=TK`、`dValue=tn`、`srcDValue=xNStride`、`dstNzC0Stride=TK`、`dstNzNStride=1`）：

```cpp
    Nd2NzParams ndB;
    ndB.ndNum = 1;
    ndB.nValue = TK;
    ndB.dValue = tn;
    ndB.srcNdMatrixStride = 0;
    ndB.srcDValue = static_cast<uint16_t>(xNStride);
    ndB.dstNzC0Stride = TK;
    ndB.dstNzNStride = 1;
    ndB.dstNzMatrixStride = 0;
```

扫描方法（可复用）：把可疑参数做成运行时 `mode` 位（`OP80_FLIP_MODE` 环境变量 + 三个 `if ((mode & bit) != 0)`），一次构建跑 8 个 `--cases 0`，用 `flip_mode_<m>.json` 的 `max_abs_ours_vs_gold` 列表判定，而不是每改一次重新编译。

## 设计决策

- 选翻转 GEMM 而不是继续调 position-major：position-major 每前向要做两次整幅 transpose，翻转布局把 A 换成权重（小张量、一次搬运）后输出就是通道优先，天然省掉转置。
- 用"参数位扫描 + 单例判定"定位而不是读文档逐位推断：该字段的位域语义在本地头文件里没有直接说明，实测扫描 8 组只花一次编译；这也是把"布局未知"变成"可枚举"的通用做法。
- 扫描结束后把 `mode` 机制从交付源码里删掉，只留固定的一组参数（避免把实验开关带上线）。

## 验证信号

来源：把两个优化方向合并的那个变体里，新增翻转 GEMM 路径的调试；8 组配置扫描 + 三例探针 + 全量 50 例。

- 初始形态：三例探针全失败，`case 0` 误差 `4.7089e-01`（基线 `7.4923e-04`）（来源平台：310p；证据等级：tool_observed）。
- 只把 `enTranspose` 改 false：`case 0` 误差降到 `1.7523e-01`，仍失败（来源平台：310p；证据等级：tool_observed；该位在 B/L0B 下官方定义无效，作用路径未隔离，未验证）。
- `extConfig=(TK<<16)|tn`：`case 0` 误差回到 `7.4923e-04`，与基座逐位相同（来源平台：310p；证据等级：tool_observed）。
- 同一布局下的多 batch / 深 K / f32 三例：在补齐分段归约后 3/3 通过（`7.4923e-04`/`2.1583e-03`/`2.3645e-04`）（来源平台：310p；证据等级：tool_observed）。
- 全量：翻转路径主精度 50/50、辅助 mixed 48/50（与基座同两例）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 该组合是在 `[TK=64, tn∈{16,32,64,128}]` 与小 K 形状上验证的；`TK` 换成 128 时本算子已实测不可用，因此没有跨 TK 的结论。
- 未验证 f32 操作数直装（本算子 f32 走 f16 操作数 + f32 累加）。
- 未验证 A2/A3 上该字段的位域是否一致。
- 本地头文件未注释 `extConfig` 的位域语义；官方文档给出公式 `extConfig = (mStartPt<<48) | (kStartPt<<32) | (mExtension<<16) | kExtension`；本例 8 组扫描用于验证本布局取值（TK 放 `mExtension`、tn 放 `kExtension`）。若要迁移到别的 TK/tn 组合，应先用同样的 8 组扫描而不是照抄。

## 坏实践

- 直接照抄别的算子（位置优先布局）里的 `LoadData3DParamsV2Pro` 参数：`extConfig` 与操作数在 L1 的组织方式强相关，换布局后这两个 16 位必须重算。
- 初始形态失败后先去怀疑 BN 或后续投影：`conv1` 的中间量 dump 已经能证明第一投影就是错的，先做单阶段对账可以省掉一轮。
