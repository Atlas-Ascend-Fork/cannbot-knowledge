---
type: "Runbook"
title: repeat 形式 Add 无法跨 repeat 读改写，改用 Axpy
description: Add-repeat 合入态代表例误差 0.46~0.59；退回逐行后仍残余误差 0.26~0.43（另见 WholeReduceSum 卡）。
tags: [task.debugging, topic.compute.reduction, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/composite_compute/Axpy.md
    role: primary
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/aux_data_structures/BinaryRepeatParams.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-12T03:28:04Z'
platforms: ["310p"]
---

# repeat 形式 Add 无法跨 repeat 读改写，改用 Axpy

## 现象

310P 的池化 kernel（`kernel/op80_group_310p.cpp` 的 `op80_pool_group_310p()` 列均值累加路径）把池化的列均值（沿 H 累加每一行到同一个列累加器）批量化：既然行归约已经改成 32 行一批，列累加也试着用一次带 repeat 的 `Add` 完成——目标固定为 `colAcc`、源按 block 前进：

```cpp
BinaryRepeatParams rpAcc(1, 1, 1, 0, 0, RED_LANES / 8);
...
Add(colAcc, colAcc, redIn, W, rem, rpAcc);
```

代表例全错：Add-repeat 合入态 `case 0/11/21` 误差 `4.5962e-01`/`5.5072e-01`/`5.9441e-01`（同案参考误差 `7.4923e-04`/`2.3198e-04`/`2.0677e-04`）。把这一句退回逐行 `Add` 后（仅保留行归约批处理）误差仍为 `2.6040e-01`/`4.3494e-01`/`3.7832e-01`，说明行归约侧还有一个独立问题（见 [WholeReduceSum 多 repeat 输出紧凑 4B/项](wholereducesum_multi_repeat_compact_4b_output.md)）；两个问题修完后才全绿。

## 适用场景

- 工程形态：kernel 直调；把多行数据累加到同一行累加器的 reduction。
- API 路径：`Add(dst, src0, src1, blockLen, repeat, BinaryRepeatParams)` 与 `Axpy(dst, src, scalar, blockLen, repeat, UnaryRepeatParams)`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：platform_wide（m200 的 repeat 级读改写语义）。
- 路线优先级：recommended_fastpath——要"跨 repeat 累加同一目标"，用 `Axpy`。
- 明确不适用 / 未验证：只做一次 repeat 读（不累加）的 `Add` 不受影响；未验证 A2/A3 上普通 `Add` 的跨 repeat 读改写是否可靠。

## 根因

`Add(dst, src0, src1, blockLen, repeat, rp)` 的语义是"每个 repeat 计算一个独立输出块"。当 `dst == src0` 且 `dstRepStride = 0`（所有 repeat 写同一块）时，需要硬件在 repeat 之间保持"上一次结果可见"的读改写依赖；m200 上这条依赖不被保证，各 repeat 的读可能都发生在写之前，于是只有最后一个 repeat 的结果留下来、或得到部分和——Add-repeat 合入态误差 0.46~0.59；0.26~0.43 属 WholeReduceSum 残余（列均值整体偏小/错位），且与归约顺序无关。

`Axpy(dst, src, scalar, blockLen, repeat, UnaryRepeatParams)` 是专门的"累加"原语（`dst += scalar * src`），其语义本身就要求跨 repeat 读改写，因此在这条路径上可靠；`scalar=1.0f` 时与"逐行 Add"的加法顺序一致，不改数值轨迹。

判别：
- 把这段批处理单独隔离（行归约退逐行、只留列累加批处理），若仍错则与行归约无关；
- 换成 `Axpy(..., 1.0f, ...)` 若一次性转绿，即确认是 `Add` 的跨 repeat 读改写问题。

## 解决配方

before（普通 `Add` 的 repeat 形式，目标固定）：

```cpp
    BinaryRepeatParams rpAcc(1, 1, 1, 0, 0, RED_LANES / 8);
...
                    Add(colAcc, colAcc, redIn, W, rem, rpAcc);
```

after（`Axpy` + `UnaryRepeatParams`，`dst` 固定、源按 block 前进）：

```cpp
    UnaryRepeatParams rpAxpy(1, 1, 0, RED_LANES / 8);
...
                    Axpy(colAcc, redIn, 1.0f, W, rem, rpAxpy);
```

配方要点：
1. `Axpy` 的 `UnaryRepeatParams` 第 3 个字段是 `dstRepStride`，这里取 0（所有 repeat 写同一块累加器），第 4 个是 `srcRepStride`，单位为 32B block（本例 `RED_LANES/8 = 8`）。
2. 累加前必须 `Duplicate(colAcc, 0.0f, Wp)` 清零；`Axpy` 只做累加，不清零。
3. 累加完成后统一 `Muls(colAcc, colAcc, invH, W)` 缩放（可进一步合并到整组一次）。

## 设计决策

- 保留"32 行一批"的结构：逐行 `Add` 的指令派发在小行宽形状上就是主要固定开销，批量化是收益来源；只是把"累加"换成语义正确的原语，加法顺序仍是逐行串行，因此数值与逐行版本一致（确定性 7/7 逐位一致可佐证）。
- 没有采用"先把 32 行在 UB 内两两相加成 1 行再累加"：那会改变加法结合顺序（树形 vs 串行），与本算子的位级确定性目标冲突。

## 验证信号

来源：310P 上池化批处理变体的隔离验证（独立候选目录，单独构建与代表例）。

- `Add` repeat 合入态：`case 0/11/21` 误差 `4.5962e-01`/`5.5072e-01`/`5.9441e-01`，0/3 通过（来源平台：310p；证据等级：tool_observed）。
- 退回逐行 `Add`、仅保留行归约批处理：误差仍为 `2.6040e-01`/`4.3494e-01`/`3.7832e-01`（来源平台：310p；证据等级：tool_observed）。
- `Axpy` 版代表例通过后合入主目录：全量主精度 50/50、辅助 mixed 48/50、高风险确定性 7/7 逐位一致（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在"dst 与所有 repeat 写同一块"这种累加形态下成立；如果每个 repeat 写不同的目标块，普通 `Add` 是正确的。
- `Axpy` 的 `scalar` 参与乘法，若 `scalar != 1.0f` 会改变舍入（本卡只用 1.0f，保持与逐行 Add 一致）。
- 未验证 fp16 累加器（本例累加器与源都是 f32）在 `Axpy` 下的精度。
- 未决项（优先）：复现并追到 m200 上普通 `Add` 跨 repeat 依赖缺失的机制层（写后读 pipeline 同步？指令编码的 repeat 目标约束？本卡只到“换成 Axpy 即对”反推层）。

## 坏实践

- 用"参数看起来合理（dst/source stride 都写了）"来判断 repeat 形式可用：`BinaryRepeatParams` 写全不代表语义成立。
- 把列累加与行归约两个批处理改动一次性合入：失败后必须回退一个再测，多花一轮构建与精度复跑。
