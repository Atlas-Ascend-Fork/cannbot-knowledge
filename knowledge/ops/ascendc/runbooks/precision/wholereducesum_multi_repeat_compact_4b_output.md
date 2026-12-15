---
type: "Runbook"
title: WholeReduceSum 多 repeat 且 dstRepStride=1 时输出紧凑 4B/项（f32）
description: 把 32 次逐行归约换成一次 WholeReduceSum(repeat=32, dstRepStride=1) 后整体数值错 0.4~0.6；m200 在 f32 输出且 dstRepStride=1 时多 repeat 结果为每项 4B 紧凑排列，压缩索引表步长必须按 4 而不是 32 生成。
tags: [task.debugging, topic.compute.reduction, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceRepeat.md
    role: primary
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/appendix/interface_change_description.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T06:25:55Z'
platforms: ["310p"]
---

# WholeReduceSum 多 repeat 输出紧凑 4B/项，非 32B

## 现象

在 310P 上优化一个"逐行求均值"的池化 kernel：原来每行一次 `WholeReduceSum`，共有几十到上百行，指令派发成为固定开销。改法是把 32 行先 `Gather` 成 64 lane 的规整块，再一次 `WholeReduceSum(redOut, redIn, W, rem, 1, 1, RED_LANES/8)` 拿到 32 个行和，然后按归一化系数缩放并写回。

改完代表例直接崩：`case 0` 误差 `4.5962e-01`、`case 11` `5.5072e-01`、`case 21` `5.9441e-01`（同案参考误差是 `7.4923e-04`/`2.3198e-04`/`2.0677e-04`），三例全失败。为把变量分离，先把列累加的 repeat 批处理退回逐行 `Add`，只保留行归约批处理——仍然三例全错（`2.60e-01`/`4.35e-01`/`3.78e-01`），说明行归约批处理本身就是错的。

## 适用场景

- 工程形态：kernel 直调；逐行/逐块的 reduction 向量化。
- API 路径：`WholeReduceSum(dst, src, mask, repeat, dstRepStride, srcBlkStride, srcRepStride)`，配合 kernel 内生成的字节偏移 `Gather` 表把短行整理成规整 lane。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：310P 上 f32 输出、repeat>1 且 `dstRepStride=1` 的 `WholeReduceSum`；其他步长/dtype 未验证。
- 路线优先级：recommended_fastpath——批量归约的收益明确，前提是按紧凑排列生成后续索引。
- 明确不适用 / 未验证：repeat=1 的单次归约不涉及该打包差异；`dstRepStride≠1` 时结果按 `r*dstRepStride` 个元素间隔落位，不能套用 4B 项距；未验证 A2/A3 上是否同样是 4B/项紧凑排列。

## 根因

`WholeReduceSum` 在 repeat>1、f32 输出且 `dstRepStride=1` 时，每个 repeat 的结果写进目标缓冲的方式是**紧凑排列**：第 r 项紧接在第 r-1 项之后的 4 字节（一个 f32 元素），而不是按 `repeat` 维度各占一个 32B block。

原来的后处理用一个"压缩索引表"把 32 个行和从中间缓冲搬到目标布局。表的生成写成

```cpp
ArithProgression(compactTabI, 0, 32, RED_ROWS);   // 每项间隔 32 字节
```

即按"每项 32B"假设生成偏移。真实布局是每项 4B，于是第 1 项之后全部指到越界/错位的位置，32 个行和里只有第 0 项落在正确位置，其余项读到的是被缩放过或被后续写覆盖的值——误差表现为整幅 0.4~0.6 量级的随机偏差，而不是渐进数值误差。

判别：把行归约批处理与列累加批处理拆开单独验证（先退列累加），若只留行归约仍全错，则问题必在"多 repeat 归约的输出布局"而非累加；再把压缩表步长从 32 改成 4 若一次性转绿，即确认。

## 解决配方

before（压缩索引表按 32 字节步长）：

```cpp
    ArithProgression(compactTabI, 0, 32, RED_ROWS);
```

after（按 4 字节紧凑步长）：

```cpp
    ArithProgression(compactTabI, 0, 4, RED_ROWS);
```

后续消费端保持"逐项紧凑读"的形式：

```cpp
                WholeReduceSum(redOut, redIn, W, rem, 1, 1, RED_LANES / 8);
                Muls(redOut, redOut, invW, rem);
                Gather(stag[j * Hp + t], redOut, compactTab, 0, rem);
```

注意 `Muls` 的作用长度用 `rem`，即每个 repeat 一项 f32；第 r 项的字节偏移是 `r * dstRepStride * sizeof(float)`。本卡 `dstRepStride=1` 才是 4B 项距；若为 2，则项距 8B，Gather 表和连续 `Muls` 都要按实际位置重算。

## 设计决策

- 保留"单次归约 + 索引表重排"的结构而不是回到逐行归约：逐行版本在小行宽形状上是固定开销主导，实测把 32 次调用压成 1 次是收益的主要来源；布局差异用一个 32 项的索引表就能吸收，代价极小。
- 索引表在 kernel 内用 `ArithProgression` 生成（shape-only），不放 host、不落 GM 常量表，避免额外 GM 读与 host 数学。

## 验证信号

来源：310P 上池化/归约批处理变体的隔离验证（单独构建、单独跑代表例）。

- 批处理初始形态：`case 0/11/21` 误差 `4.5962e-01`/`5.5072e-01`/`5.9441e-01`，0/3 通过（来源平台：310p；证据等级：tool_observed）。
- 隔离后（只留行归约批处理、列累加退逐行）仍 0/3，误差 `2.60e-01`/`4.35e-01`/`3.78e-01`（来源平台：310p；证据等级：tool_observed）。
- 压缩表步长 32→4 后：同一组三例通过，随后主目录全量主精度 50/50、混合门 48/50、高风险确定性 7/7 逐位一致（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 仅适用于 repeat>1、f32 输出且 `dstRepStride=1` 的 `WholeReduceSum`；repeat=1 时无紧凑打包问题。
- 若后续消费端改成对 `redOut` 做"按 32B block 对齐"的批量算子（例如带 blockLen 的 `Add`），需要同时调整那一侧的 stride，本卡只覆盖索引表侧。
- 未验证 A2/A3 的打包语义是否一致；未验证 fp16 归约（本例归约在 f32 上做）是否同样是 4B/项。
- 未决项（优先）：m200 在 repeat>1 时对输出尾部（未满一个 32B block 的剩余项）是否另有写零/写保留值的行为未做探针，若后续出现"末几项为常数"类症状应从这里查。

## 坏实践

- 在批处理改动里同时改"行归约批处理"和"列累加批处理"两个假设，导致失败后无法归因，必须回退一个再测——一次只动一个假设才能把 0.5 量级的错误快速收敛到一个索引表步长。

## 相关

- [dav-m200 WholeReduceMax/WholeReduceSum 的 dstRepStride 单位契约](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)：该卡给出两个 Level-2 WholeReduce API 的 stride 单位（Max 以 pair 计、Sum 以元素计）与「头文件未文档化」的 API 契约；本卡是 Sum 侧多 repeat 紧凑 4B/项布局在下游索引表落地上的案例。
