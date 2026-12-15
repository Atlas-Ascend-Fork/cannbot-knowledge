---
type: "Runbook"
title: 单次 WholeReduce 超 64 个 f32 覆盖不全，须分段
description: channel-major BN 里一次 WholeReduceSum 对整幅 f32 求和不覆盖全部元素，多 batch 案例错 0.70；按每 batch、每 64 个 f32 分段归约再累加即恢复。
tags: [task.debugging, topic.compute.reduction, topic.compute.normalization]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/SIMD_compute/mask.md
    role: constraint
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceRepeat.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/appendix/interface_change_description.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T06:25:55Z'
platforms: ["310p"]
---

# 单次 WholeReduce 超 64 个 f32 覆盖不全，须分段

## 现象

在 310P 上把门控算子改成"通道优先（channel-major）"布局：BN 统计量沿位置维求和，因此每个通道要对 `B*L` 个 f32 元素求和（`L` 是 H×W（spatial 位置数））。实现里写成一次整幅归约：

```cpp
WholeReduceSum(sum, dataF, N, 1, 1, 1, N / 8);
Muls(sum, sum, invRows, 8);
```

单 batch 的小 case 通过，多 batch 的 case 失败：`case 1`（`[2,128,11,11]` fp16，B=2）误差 `7.0477e-01`，深 K 的 `case 11`（`[2,4096,13,13]` f32）误差 `4.1837e-01`，而同一个候选的 `case 0`（B=1）仍是基线的 `7.4923e-04`。也就是说：B=1 正确、B>1 错，且误差是"统计量整体偏移"型。

被定位到 BN 之前，已经用 conv1 的中间量确认第一投影逐位正确，误差从 BN 开始出现。

## 适用场景

- 工程形态：kernel 直调；自写训练态 BN（通道优先布局）的三遍统计。
- API 路径：`WholeReduceSum` 单次调用求整幅和/平方和（`repeat=1`、`srcRepStride=N/8`），配合 `Add` 累加分段结果。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：310p 上 `WholeReduceSum` 单次整幅归约的覆盖上限；64 元素上限来自矢量 API 的 mask 契约（32 位操作数每 repeat `mask∈[0,64]`），不是 m200 独有的平台行为，其他平台未验证。
- 路线优先级：recommended_fastpath——分段归约并累加，是唯一可靠的写法。
- 明确不适用 / 未验证：本卡只覆盖 f32 归约且长度为 64 的整数倍的场景（本例 Lp 已按 64 向上取整）；未验证非 64 倍数尾段、未验证 fp16 归约是否有同样上限。

## 根因

f32 的 `mask` 在 Normal 模式下按 **repeat** 计：32 位操作数每个 repeat 最多覆盖 64 个元素（`mask.md`：`mask∈[0, 64]`）；`mask` 超过该值时仍按一次 repeat、只按最大元素个数执行，文档明确「不支持超过最大元素个数的 mask 控制」。本案例把整幅 `B*L` 直接作为一次调用的 `mask`（`repeat=1`），因此只有前 64 个元素进入归约，尾部元素不参与计算，返回值只是前 64 个的部分和。

依据性质：
- **契约部分**：64 = 32 位操作数单 repeat 的 mask 上限，以及「超出按最大值执行、不支持超出部分」，见 `mask.md:165-167`（本卡 `sources` 的 constraint）。这是文档明确表述，不是实测反推。
- **应用层推断**：把整幅和当作单次 `mask` 会丢掉尾部且不报错，是由上述契约结合 `WholeReduceSum` 的 `mask`/`repeat` 形参推出；本例 B=1 通过、B>1 失败的探针与之一致（`tool_observed`），但未对 fp16、非 64 倍数尾段单独验证。

这类错误的后果是统计结果可能失真，方向取决于漏掉的值：漏掉正值时均值偏小，漏掉负值时均值反而偏大；方差同样可能偏大或偏小，归一化后的整幅输出会整体放大/偏移，误差落在 0.4~0.7 量级。漏掉的量随 `B` 增大而增大，所以"B=1 恰好通过、B>1 失败"。

判别要点：
- 观察"正确性随 batch/长度阈值翻转"（B=1 对、B=2 错），而不是随 dtype 翻转——这不是数值精度问题，是覆盖范围问题。
- 与本卡配套的另一条平台律（多 repeat 归约输出为紧凑 4B/项）区分：那条的后果是"索引错位"，本条是"元素没被加进去"；前者改索引表即好，后者必须改归约粒度。

## 解决配方

before（一次整幅归约；原实现的 `Muls` 按 8 通道写，实际只有 lane0 是有效统计量）：

```cpp
        WholeReduceSum(sum, dataF, N, 1, 1, 1, N / 8);
        Muls(sum, sum, invRows, 8);
```

```cpp
        WholeReduceSum(var, diff, N, 1, 1, 1, N / 8);
        Muls(var, var, invRows, 8);
```

after（按 batch、按 64 元素分段归约后累加）：

```cpp
        Duplicate(sum, 0.0f, 1);
        Duplicate(var, 0.0f, 1);
        for (int32_t b = 0; b < B; ++b) {
            for (int32_t off = 0; off < Lp; off += 64) {
                WholeReduceSum(var, dataF[b * Lp + off], 64, 1, 1, 1, 8);
                Add(sum, sum, var, 1);
            }
        }
        Muls(sum, sum, invRows, 1);
```

```cpp
        Duplicate(var, 0.0f, 1);
        for (int32_t b = 0; b < B; ++b) {
            for (int32_t off = 0; off < Lp; off += 64) {
                WholeReduceSum(one, diff[b * Lp + off], 64, 1, 1, 1, 8);
                Add(var, var, one, 1);
            }
        }
        Muls(var, var, invRows, 1);
```

配方要点：
1. 每次归约处理 64 个 f32（`mask=64`）；`WholeReduceSum` 单次只产出 lane0 一个归约值，累加与缩放只消费该元素。
2. 外层按 batch 分段，保证每段的基址是该批次的通道行起点。
3. 分段结果用 `Add` 累加到同一个单元素（lane0）统计量上；方差仍用同批均值算出的 `diff` 求平方和的均值（有偏方差），与被对拍的参考一致。
4. 零填充位置必须在 `diff` 阶段清零：`diff[b,i] = i < L ? square(dataF[b,i] - mean) : 0`。只把 `dataF` 的 padding 置 0 不够——`(0-mean)^2` 仍会贡献 `mean^2`；两次缩放都按有效元素数 `B*L`，不是 `B*Lp`。

## 设计决策

- 选择"分段归约 + 累加"而不是"把整幅数据先 resize 到 ≤64 再归约"：后续还要用同一份 `dataF` 做归一化，不能为了统计去搬一份副本；分段只多几条指令。
- 保留通道优先（channel-major）布局：它把"每通道一次整幅归约"变成"每通道若干段"，换来的是省掉三次大 transpose（host 侧的 permute 才是这个算子原来最大的固定成本），分段只是必要的正确性代价。

## 验证信号

来源：把 pooling/output 优化与深 K GEMM 合并的那个变体里，新增 channel-major BN 的调试；用 0/1/11 三例探针 + 全量 50 例。

- 修复前：`case 1` 误差 `7.0477e-01`、`case 11` 误差 `4.1837e-01`（同候选 `case 0` 与基线同值 `7.4923e-04`）（来源平台：310p；证据等级：tool_observed）。
- 修复后：三例探针 3/3 通过，误差 `7.4923e-04`/`2.1583e-03`/`2.3645e-04`，与合并基座逐项相同（来源平台：310p；证据等级：tool_observed）。
- 修复后全量：主精度 50/50，辅助 mixed 48/50（失败仍为固定的两例，与基座一致）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖 f32 归约；64 的倍数这一前提由上层 `Lp` 向上取整保证，若上层不再取整，尾段需要单独的掩码处理（本卡未验证）。
- 未验证 fp16/bf16 归约是否有同样的 64 元素上限。
- 该上限的文档依据是 `mask.md:165-167`；[ol_416](../compilation/ol_416_on_dav_m200_wholereducesum_dst_src_mask_repeatti.md) 记录了同一 mask 单位契约在 310P 上的表现：`mask` 是每 repeat 的元素数，64 = FULL_MASK；`repeatTime=1` 时 `mask>64` 只归约前 64 个元素。若要用 repeat 做多段归约，repeat 累积的约束本卡未验证；在同一调用里用 repeat 做多段归约前，仍需先确认这一点，否则会重复本卡的错误。

## 坏实践

- 依赖"小 case 通过"就认为统计路径正确：B=1 时数据量刚好落在覆盖范围内，掩盖了上限问题；多 batch/大 spatial 的全量电池才会暴露。
- 把这类"统计量偏小"的误差当成数值精度问题去调配对顺序或加补偿项——它和累加顺序无关。

## 相关

- [dav-m200 WholeReduceSum 的 mask 单位契约](../compilation/ol_416_on_dav_m200_wholereducesum_dst_src_mask_repeatti.md)：该卡给出 `mask` 的单位契约——`mask` 是每 repeat 的元素数（64 = FULL_MASK）、`srcRepStride` 以 32B 块为单位；本卡是它在「mask 超过 64 时尾部不参与归约」场景下的分段累加配方与误差证据。
