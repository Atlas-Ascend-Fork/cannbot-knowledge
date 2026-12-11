---
type: Runbook
title: RegBase VF 的 FP32 转 FP16 写回只更新前 64 项
description: 按 FP32 向量长度分段，核对 RegBase VF 的掩码、Cast 分布和 FP16 打包存储，定位从第 65 个元素起保持输出初值的漏写。
tags: ["task.debugging", "topic.precision", "topic.compute.elementwise.type_conversion"]
status: stable
sources: []
created_at: "2026-12-03T12:51:35Z"
updated_at: "2026-12-03T12:51:35Z"
platforms: ["950"]
---

# RegBase VF 的 FP32 转 FP16 写回只更新前 64 项

## 现象

一组数据前 64 个 FP16 结果正确，第 65 项及其后仍是输出缓冲区的初值。若同一位置转换前的 FP32 正确，先核对负责写回的向量函数一次处理了多少个输入元素。

## 适用场景

Ascend950DT、CANN 9.1.0、dav-3510 的 RegBase VF。本例每次只加载一个 FP32 寄存器，调用一次 Cast，再执行一次带掩码的打包存储。源、目的缓冲均足额分配，并为整寄存器加载预留尾部空间。适用粒度为 `exact_task`，修复路线为 `recommended_fastpath`。

## 根因

调用方传入整组元素数。函数内只执行一次 `LoadAlign`、`UpdateMask<float>`、`Cast` 和 `StoreAlign`。在这台设备上，一个这样的 FP32 寄存器容纳 64 项。传入 65 或 1024 都只执行一次加载和一次写回。

### 掩码、Cast 分布与向量长度

本例用 `RegTensor<float>` 保存 FP32 输入，以 `UpdateMask<float>(sreg)` 生成这一段的有效掩码。Cast 使用 `RegLayout::ZERO`、`NO_SAT` 和 `CAST_RINT`，随后用同一掩码执行 `StoreAlign<half, StoreDist::DIST_PACK_B32>`。每段最多推进一个 FP32 寄存器的元素数。目标 FP16 的元素更窄，打包只改变这一段的存储分布；下一段需要调用者推进地址并再次加载。

## 判别方法

固定可逐位复算的 FP32 输入，将 FP16 输出先清零。分别读回转换前的 FP32 和写回后的 FP16，检查第 64、65 项。组宽从 63 调到 64 再调到 65，观察首个差异是否始终出现在同一寄存器之后。本次第 65 个输入为 −1.53173828125，FP16 参考位型为 `be20`，整组只调用一次时实际读回 `0000`。

## 设计决策

修前调用把整组交给只处理一个寄存器的函数。

```cpp
AscendC::VF_CALL<CastOutGroupVF<half>>(outAddr, hAddr, width);
```

修复后每次推进两个有类型指针，最后一段只传有效项数。以下为设备测试使用的循环，kVL 为 64，输入宽度最多 1024。

```cpp
const uint32_t chunks = (width + kVL - 1) / kVL;
for (uint32_t c = 0; c < chunks; ++c) {
    const uint32_t start = c * kVL;
    const uint32_t remaining = width - start;
    const uint32_t cnt = remaining < kVL ? remaining : kVL;
    AscendC::VF_CALL<CastOutGroupVF<half>>(outAddr + start, hAddr + start, cnt);
}
```

## 验证信号

表中为对照 FP16 参考值逐位比较的错误元素数。同一张 950DT 上依次运行正常、单次调用和分段修复三个版本，输入、舍入模式和输出初值固定。（来源平台：950；证据等级：tool_observed）

| 有效元素数 | 正常 | 单次调用 | 分段修复 |
| ---: | ---: | ---: | ---: |
| 63 | 0 | 0 | 0 |
| 64 | 0 | 0 | 0 |
| 65 | 0 | 1 | 0 |
| 129 | 0 | 65 | 0 |
| 1024 | 0 | 960 | 0 |

修复版在五种组宽上读回的 FP32 输入与 FP16 输出均与正常版逐位相同，第 65 项恢复为 `be20`。（来源平台：950；证据等级：tool_observed）

## 失效边界

实测范围是一次单寄存器的 FP32 到 FP16 末步转换。其他 VF 可以在函数内自行循环。源类型、寄存器长度、存储分布或掩码重载变化时应重新核算每次跨度。融合算子的前序矩阵乘、归约和激活须各自验证。

## 预防

为单寄存器包装函数写清每次最多可处理的输入元素数，保留恰好一块和跨块一项的回归用例。调用点确认源加载具备合法的完整跨度。

## 坏实践

只核对前 64 项会漏掉尾部未写。放宽浮点容差也无法验证存储真正覆盖了尾项。
