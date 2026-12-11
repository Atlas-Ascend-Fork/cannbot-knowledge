---
type: "Runbook"
title: "DataCopyPad 非对齐尾块经 Sigmoid 后行求和偏大"
description: "逐行读取 Sigmoid 后的填充列与 FP32 部分和，判断 ReduceSum 连续 mask 是否误用了对齐行距，再以有效宽度和对齐行对照。"
tags: ["task.debugging", "topic.precision", "topic.data_movement.data_copy", "topic.compute.reduction"]
status: stable
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceSum.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopyPad_GMToUB.md
    role: supporting
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/adv_api/activation_functions/Sigmoid_interface/Sigmoid.md
    role: supporting
created_at: "2026-12-02T09:16:00Z"
updated_at: "2026-12-03T03:57:22Z"
platforms: ["950"]
---

# DataCopyPad 非对齐尾块经 Sigmoid 后行求和偏大

## 现象

行求和使用了经过 Sigmoid 的填充列，末块不对齐时结果偏大。对齐行在同一程序中可以完全正确。要判断偏差来自归约，先读回激活后的有效区、填充区及最终行和。

## 适用场景

- 工程形态为 Ascend C Memory 向量程序，GM 数据通过 `DataCopyPad` 搬入 UB。本例在 Ascend950DT、CANN 9.1.0、dav-3510 上执行。
- 本例数据类型为 FP32。连续 mask 的六参数 `ReduceSum` 使用一次 repeat，源重复步长为 8。实例分配 64 个 FP32，行距为 56，宽度分别为 49、55、56。
- 适用粒度为 `exact_task`，优先路线为 `recommended_fastpath`。实际行距、数据类型、重载或重复次数变化时，须按该次归约的合同重算范围。

## 根因

行距确定下一行的地址。有效列数确定本行参加归约的元素。即使搬运时明确将填充列置零，Sigmoid(0) 仍等于 0.5。把行距传入归约后，这些列也会计入行和。真实融合算子可能在激活前增加偏置，应从实际激活值求尾部贡献。

## 判别方法

### 触发条件

选择两个不足 32 字节边界的行宽，再选一个对齐宽度作对照。固定输入和舍入顺序。先确认生产、消费两端的行起点一致，再改变单行归约的连续 mask。

### 探针

用零输入可独立检查填充和激活。下列代码中 `width` 为有效 FP32 数，`pitch = (width + 7) / 8 * 8`。本例在 UB 中将一整行、分子和输出分别初始化为 0、1 和 0。复制前后按所在流水保证写入完成。

```cpp
AscendC::DataCopyExtParams copy{1, static_cast<uint32_t>(width * sizeof(float)), 0, 0, 0};
AscendC::DataCopyPadExtParams<float> pad{true, 0, static_cast<uint8_t>(pitch - width), 0.0f};
AscendC::DataCopyPad(row, x, copy, pad);
AscendC::PipeBarrier<PIPE_ALL>();
AscendC::Muls(row, row, -1.0f, pitch);
AscendC::PipeBarrier<PIPE_V>();
AscendC::Exp(row, row, pitch);
AscendC::PipeBarrier<PIPE_V>();
AscendC::Adds(row, row, 1.0f, pitch);
AscendC::PipeBarrier<PIPE_V>();
AscendC::Div(row, numerator, row, pitch);
AscendC::PipeBarrier<PIPE_V>();
AscendC::ReduceSum(sum, row, tmp, static_cast<int32_t>(width), 1, 8);
AscendC::PipeBarrier<PIPE_ALL>();
AscendC::DataCopy(y, row, 64);
AscendC::DataCopy(y[64], sum, 64);
AscendC::PipeBarrier<PIPE_ALL>();
```

将输出的前 64 个 FP32 作为激活值，第 65 个作为行和。在 Host 分别求有效区和填充区之和；检查错误版多出的量是否等于填充区之和。三组实际读回均为前 56 个值等于 0.5，随后 8 个值为 0。

## 设计决策

保留对齐行距作为寻址步长。只修复给六参归约传入的有效宽度。

```diff
-AscendC::ReduceSum(sum, row, tmp, static_cast<int32_t>(pitch), 1, 8);
+AscendC::ReduceSum(sum, row, tmp, static_cast<int32_t>(width), 1, 8);
```

先检查接口的连续 mask 上限和重复步长；非连续位图及 count 重载有各自的合同。[DataCopyPad 搬运规则](../../apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_gm_to_ub.md) · [Sigmoid 定义](../../apis/simd_api/adv_api/activation_functions/sigmoid_interface/sigmoid.md) · [基础 ReduceSum 重载](../../apis/simd_api/basic_api/memory_vector_compute/reduction_compute/reduce_sum.md)

## 验证信号

同一张设备卡依次运行正常、注入和修复程序。所有行先以相同数据搬运，再计算相同的 Sigmoid。表中是设备读回的 FP32 行和。

| 有效列 / 行距 | 填充区合计 | 正常 → 用行距 → 修复 | 来源平台与证据等级 |
| --- | ---: | --- | --- |
| 49 / 56 | 3.5 | 24.5 → 28 → 24.5 | （来源平台：950；证据等级：tool_observed） |
| 55 / 56 | 0.5 | 27.5 → 28 → 27.5 | （来源平台：950；证据等级：tool_observed） |
| 56 / 56 | 0 | 28 → 28 → 28 | （来源平台：950；证据等级：tool_observed） |

三组修复版行和及激活行均与正常版逐位一致。修复版的 49 列进程完成读回后退出 137，另八次退出 0。（来源平台：950；证据等级：tool_observed）

### 非对齐行的尾项也可以没有贡献

在独立的 FP32 对照中，有效宽度为 49，分配 56 项。Sigmoid 后实际读回的 56 项均为 0.5。保留前 49 项，只把后七项乘以 0，再分别按 49 和 56 项归约，设备行和均为 24.5。保留这七项为 0.5 时，同一对 mask 分别得到 24.5 和 28。四次均已同步读回激活值、乘法结果和行和，每次 704 B。进程依次退出 0、137、137、137，后三次发生在完整读回后。判读依据是归约时的七个值；搬运刚结束时 UB 的内容仍需在该时点取样。（来源平台：950，Ascend950DT，CANN 9.1.0；证据等级：tool_observed）

## 失效边界

上述数据来自一行 FP32 的独立算例。换用 FP16、中间量化、多 repeat 或更宽行时，须重新记录归约前张量和原行数值。若对齐行也偏离，先检查搬运地址和激活链。

## 坏实践

直接从结果扣除“填充列数 × 0.5”会错改激活值不同的行。先读回实际贡献，然后按有效范围归约。[小维 RMSNorm 补零覆盖](datacopypad_tail_must_initialize_full_reduction_extent.md)
