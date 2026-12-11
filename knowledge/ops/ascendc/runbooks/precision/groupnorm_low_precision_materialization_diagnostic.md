---
type: Runbook
title: "融合 GroupNorm 的 FP16 小组超差时如何核对减法所用均值"
description: "950DT 上融合 GroupNorm 只有 FP16 组宽 2 超差时，固定输入和 CPU 参考，在方差、分母相同的情况下定位减法实际读取的均值，恢复 FP16 写出后的回读并用两组对照验证。"
tags: ["task.debugging", "topic.precision", "topic.compute.reduction"]
status: draft
sources: []
created_at: "2026-12-03T11:05:00Z"
updated_at: "2026-12-03T11:10:00Z"
platforms: ["950"]
---

# 融合 GroupNorm 的 FP16 小组超差时如何核对减法所用均值

## 现象

在融合 GEMM、偏置、Hardtanh、Mish 与 GroupNorm 的算子中，FP16 组宽为 2 的近常量输入产生 4096 个输出。删除均值回读后，各输出均偏离 CPU 参考。第一组的前两项从参考值 `[0.03857421875, 0]` 变为 `[0.019287109375, -0.019287109375]`。矩阵乘结果 C0 和归一化输入 H 在三版中逐位相同。

## 适用场景

- **工程形态**：融合 GEMM、偏置、激活和手写 GroupNorm。
- **API 路径**：arch35 MemBase 向量归一化，CPU 用同一组 H 分别计算均值和总体方差，再减均值、除以分母和做 affine。
- **平台与 CANN 版本**：Ascend950DT_9582，CANN 9.1.0。
- **适用粒度**：`exact_task`，固定同一融合实现、形状、输入与 CPU 参考的 dtype。
- **路线优先级**：`recommended_fastpath`，从中间张量定位第一个不同的消费值。
- **未验证场景**：其他芯片、CANN 版本、分组形状以及其他 GroupNorm API 的内部实现。

## 判别方法

1. 固定六个输入张量、组数和 `eps`。本例 `N=16, K=64, C=256, eps=1e-5`。CPU 按原输入 dtype 计算，保留每组的 H、均值、方差、分母和 y。
2. 在相同坐标核对 C0 和 H。对有偏差的组，在设备端分别记录均值写出前的值、减法真正读取的均值、方差和分母。采样版须与实际算子输出逐位一致，以排除采样影响。
3. 以 CPU 输出为基准，FP16 逐元素精确比较，FP32 用 `atol=4e-5, rtol=5e-4`。固定两组对照，在正常、删除单行、恢复单行三版都运行。

在 FP16 组宽 2 的分支只观测第一组（调用方传入 `probe = (groupId == 0U)`）。把下面的设备片段放在均值 FP16 写出及可选回读之后、下一次覆盖 `meanBroadcast` 之前。此处 `meanBroadcast[0]` 仍是回读前保存的内部均值，`meanStat[0]` 是后续减法所用的值。保持原有流水依赖，采样时按 uint32 位型读取 FP32 值，按无符号十进制输出。

```cpp
if (probe) {
    AscendC::PipeBarrier<PIPE_ALL>();
    AscendC::printf("AC050 mean internal=%u used=%u\n",
        meanBroadcast.ReinterpretCast<uint32_t>().GetValue(0),
        meanStat.ReinterpretCast<uint32_t>().GetValue(0));
}
```

再分别在方差回读后、`eps` 加入前，以及分母广播后，使用同一首组条件和屏障读取 `varStat.ReinterpretCast<uint32_t>().GetValue(0)`。该缓冲区在两个位置依次保存方差与分母。

## 原始观测

以下为正常版和删行版各自的前三行实际采样。

```text
[AIV Block 0/80] AC050 mean internal=3195990016 used=3195994112
[AIV Block 0/80] AC050 var public=0
[AIV Block 0/80] AC050 denominator=995057664
```

```text
[AIV Block 0/80] AC050 mean internal=3195990016 used=3195990016
[AIV Block 0/80] AC050 var public=0
[AIV Block 0/80] AC050 denominator=995057664
```

在主机端按下面的代码对原始字解码。两次 `internal` 相同，只有 `used` 从正常版的 −0.2490234375 变成删行版的 −0.24896240234375。两版分母均为 0.0031642913818359375。

```python
import struct

for word in (3195990016, 3195994112, 0, 995057664):
    print(word, struct.unpack("<f", struct.pack("<I", word))[0])
```

CPU 归一化片段中，`h_g` 的形状为批次、组数、组宽。最后恢复通道形状，逐通道应用 gamma 和 beta。

```python
mean = h_g.mean(dim=2, keepdim=True)
var = h_g.var(dim=2, unbiased=False, keepdim=True)
denominator = torch.sqrt(var + eps)
y = ((h_g - mean) / denominator).reshape_as(h) * gamma + beta
```

## 根因

在组宽为 2 的 FP16 分支中，`FromFloat` 已将均值写入 FP16 缓冲区。若遗漏随后向 `meanStat` 的回读，减法继续使用计算时的 FP32 均值。第一组中，这两个值分别为 −0.2490234375 和 −0.24896240234375。两版的方差都是 0，分母都是 0.0031642913818359375。首个观测差异出现在减法所用的均值。

## 解决配方

在既有向量流水屏障之间，将已保存的 FP16 均值转回 FP32 供减法读取。下面是一行实际修复，恢复后头文件与正常版逐字节相同。

```diff
 FromFloat(roundT, meanStat, 1U);
 AscendC::PipeBarrier<PIPE_V>();
+ToFloat(meanStat, roundT, 1U);
 AscendC::PipeBarrier<PIPE_V>();
```

## 系统信息

设备为 Ascend950DT_9582，CANN 9.1.0。受测融合链分为 GEMM 输出 C0、激活 H、手写 GroupNorm 三段。探针位于最后一段的首组，带统计打印的版本与对应主试验的 C0、H、y 读回逐位一致。每个主试验还将观测入口的 y 与正常调用的输出逐位核对。

## 预防

为 FP16 宽 2 保留一组相邻低精度值和同形状 FP32 对照，宽 4 另保留常量组。改写归一化计算后同时比对三组结果，分别记录均值写出前和消费时的位型，防止只验证到写出操作。

## 验证信号

以下超差数来自 Ascend950DT、CANN 9.1.0 上三次构建后保存的设备输出。每个版本都运行相同的三组输入，并与同一份 CPU 参考逐项比较。

- **FP16 组宽 2，近常量组**。正常、删除回读、恢复回读的超差数分别为 0、4096、0，总数 4096。删除回读后的最大绝对误差为 0.019287109375。恢复后 y 与正常版逐位相同。（来源平台：Ascend950DT_9582，CANN 9.1.0；证据等级：tool_observed）
- **FP16 组宽 4，常量组**。三版各有 4096 个输出，超差数均为 0。（来源平台：Ascend950DT_9582，CANN 9.1.0；证据等级：tool_observed）
- **FP32 组宽 2**。三版各有 4096 个输出，超差数均为 0。（来源平台：Ascend950DT_9582，CANN 9.1.0；证据等级：tool_observed）

## 失效边界

这一行修复对应受测的手写归一化分支及其 CPU 舍入约定。若第一处差异已经出现在 C0、H、方差或分母，应先核对相应计算。迁移至其他实现时，须重新确定参考的 dtype 和减法实际取值。

## 坏实践

仅检查已向 FP16 缓冲区写出均值，就判定减法也用了舍入值，会错过这次缺陷。仅看方差和分母也会给出同样的错误判断，两次采样中的值完全一样。按设备支持的格式打印原始字，本次用 `%u` 成功读出数值。

## 误诊

本例中 C0、H 和分母都保持稳定；直接调整 eps、放宽 FP16 比较门或改动 GEMM 会掩盖问题所在。先固定这些条件，用同一对值检查减法读到的均值，再复核单行改动前后的结果。
