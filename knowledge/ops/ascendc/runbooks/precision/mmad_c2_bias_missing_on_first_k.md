---
type: Runbook
title: 手写 Mmad 首 K 段的 C2 Bias 核对
description: Ascend950DT 手写 Mmad 有 bias 时出现失配，先核对首 K 段的 C2 bias 重载。固定输入后分别读回首段和全段，检查 bias 是否恰好计入一次。
aliases: ["Mmad C2 bias 张量重载与起始地址对齐"]
tags: [task.debugging, topic.precision, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-02T12:03:04Z'
updated_at: '2026-12-10T08:07:38Z'
platforms: ["950"]
---

# 手写 Mmad 首 K 段的 C2 Bias 核对

## 现象

手写 Cube 矩阵乘加中，若同一输入只在带 bias 时失配，可比较有无 bias 两路的前缀输出。先核对选中的 Mmad 重载和首 K 段的初值来源，再用同输入前缀对照检查后续累加。

## 适用场景

- 工程形态：Ascend950DT、arch35、CANN 9.1.0 的 MemBase 手写 Mmad，bias 经 C1 装至 C2，输出在 L0C 累加。
- API 路径：`Mmad(dst, a, b, params)` 与 `Mmad(dst, a, b, bias, params)`。本卡链接的 Mmad 接口文档要求将 bias 放在 C2，起始地址按 64 字节对齐。使用其他版本时查对应 SDK 的位置与对齐表。本轮 9.1.0 试验验证了首段是否加上 bias；未测可接受的最小对齐值。
- 适用粒度：一个 16×16 输出 tile，A/B 为 FP16，C2 bias 和 Fixpipe 输出为 FP32。独立试验覆盖一段和两段 K，每段 K=16。
- 路线优先级：recommended_fastpath，先按 SDK 合同核对重载。
- 按 Vector 回加 bias、由高阶 Matmul 调度、跨核 K 归并或在 CO1 传显式初值时，需核对对应实现。

## 判别方法

在 SDK 的 `kernel_operator_mm_intf.h` 查两个 Mmad 签名。对带 bias 张量的重载，初值来源由 bias 张量的位置决定，`cmatrixSource` 配置不生效。旧参数 `isBias` 已废弃。记录首段是否确实调用带 bias 张量的重载，以及 `cmatrixInitVal` 如何设置。[Mmad](../../apis/simd_api/basic_api/cube_compute_isasi/mmad_compute/mmad.md) · [MmadParams](../../apis/simd_api/basic_api/aux_data_structures/mmad_params.md)

### 固定输入读回第一段和全段

用一个 16×16 输出块做两段矩阵乘加。用下列整数生成 FP16 的 `A[s,m,k]` 和物理布局为 `[N,K]` 的 FP16 `B[s,n,k]`，三轴坐标都从 0 计且在 0–15 内，段号 `s` 为 0 或 1。每个版本使用相同的输入字节，列偏置以 FP32 保存。

```python
def a(s, m, k):
    if s == 0:
        return (1 + m % 3) if k == m else int(k == (m + 3) % 16)
    return (2 + m % 4) if k == (m + 5) % 16 else -int(k == (m + 9) % 16)

def b(s, n, k):
    if s == 0:
        return (n + 2) * (1 + k % 4) + k % 3
    return (n % 5 + 1) * (1 + k % 6) - 2

def bias(n):
    return (-1) ** n * (n + 2)
```

1. 在 950DT/CANN 9.1.0 用 C1→C2 的 `DataCopy` 装入 16 个 float 列偏置，等搬运完成。A/B 逐段通过 L1 分形装入 A2/B2，保持所有搬运、Mmad 和 Fixpipe 的完成依赖。
2. 首段调用自写的 `UseC2Bias(firstK, hasBias)`。返回真时调用公开 C2 bias 重载。其余调用走无 bias 重载，`cmatrixInitVal = firstK && !useBias`。第一段省略 bias 时，L0C 明确从零开始；第二段使用同一 L0C 累加。
3. 分别发射只运行第一段和运行完整两段的有 bias、无 bias 两路。每次用 FP32 Fixpipe 将结果写回 GM。同一组输入再发射单段带 bias，用来复核首段结果。每个输出坐标与整数点积参考逐项比较。
4. 对每个前缀比较有 bias 减无 bias 的差值，应等于对应列的 bias。全段减首段应在两路都等于第二段点积。

独立对照中，只改 `UseC2Bias` 的返回行，保留 C2 装载及后段续加。下面是从漏加版恢复后重新编译的实际改动。

```diff
 __aicore__ inline bool UseC2Bias(bool firstK, bool hasBias)
 {
-    return firstK && hasBias && false;
+    return firstK && hasBias;
 }
```

### 区分多加 bias 与重置累加

选首段点积、列 bias 及两者之和均不为零的坐标。若第一段正确而第二段增量等于第二段点积加 bias，检查累加后再加 bias 的路径。若第二段结果等于第二段点积加 bias，检查第二段是否重新以 C2 初始化并丢掉首段。以本例 C[0,0] 为例，两段点积为 10、6，bias 为 2。正确首段是 12、全段是 18。两种错误的全段预测分别为 20 和 8。判别依据是分段累计公式，并与同坐标的无 bias 输出相互校验。

## 验证信号

Ascend950DT_9582 / CANN 9.1.0 上，从实际 FP32 Fixpipe→GM 读取整块。单段带 bias、两段带 bias 的首段快照及完整输出，三项的错值数均为 **0→256→0**，漏加版最大绝对误差为 17。漏加与正常恰差一份列 bias。两段无 bias 的首段及完整输出三版均为 0/256 错值。所有版本两段减首段的 256 个元素都等于第二段的整数点积。（来源平台：950；证据等级：tool_observed）

C[0,0] 的带 bias 首段是 12→10→12，完整两段是 18→16→18。无 bias 两个读回始终为 10、16。正常与恢复的五份读回逐字节相同。这组真机数据覆盖首段漏加。（来源平台：950；证据等级：tool_observed）

## 预防

按输出 tile 明确首段所有权。每次改写 K 循环，复核首段的初值来源、后续段的累加方式和最终写回长度。

首轮正常运行写出全部五份结果后进程退出 137，原因待查。同一正常制品复跑退出 0，其五份读回均与首轮相同。漏加版和修复版均退出 0。

## 失效边界

设备试验覆盖 Ascend950DT/CANN 9.1.0、FP16 A/B、FP32 C2 和单 tile 内两段续加。漏加版的首段有明确的零初值。历史故障的原始 L0C 状态待证。其他设备、CO1 bias、Vector 回加或跨核 partial 路径应分别检查初值来源和 bias 所有者。

## 坏实践

看到有 bias 的用例错值就直接改 Fixpipe 或 B 装载。先使有无 bias 的输入在同一布局下得到可比较的中间结果。
