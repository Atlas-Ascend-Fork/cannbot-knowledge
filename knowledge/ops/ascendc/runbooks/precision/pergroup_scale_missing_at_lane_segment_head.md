---
type: Runbook
title: "分组反量化出现 NaN 时检查段首 scale"
description: "分组反量化部分输出出现 NaN 时，记录各 AIV lane 的段首 K、组号和 scale、offset 装载次数，区分首次装载、跨组刷新和对齐用例的假阴性。"
tags: ["task.debugging", "topic.precision", "topic.compute.quantization"]
status: draft
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/639b2b5c1031188107d23d785d52b935f1b4f13b/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/basic_arithmetic/Mul.md
    role: supporting
created_at: "2026-12-02T11:59:26Z"
updated_at: "2026-12-10T08:07:38Z"
platforms: ["950"]
---

# 分组反量化出现 NaN 时检查段首 scale

## 现象

按 K 分组的反量化若只有部分 lane 首段失配，先记录首个 NaN 的输出坐标和所属工作段，再单独比较有限值区域。用段首恰在组界和段首落在组内的两种分法隔离首次装载条件。

## 适用场景

- Ascend C MemBase。各 AIV lane 独立处理连续递增的 K 行，各段的分组参数缓存从无有效组开始。
- 从 GM 装载 scale 向量和可选的 offset，再执行逐元素反量化。使用 offset 时，两种参数来自同一组。
- 设备对照使用 Ascend950DT、CANN 9.1.0 和 FP32 保存的有限整数及参数，采用 `(q+offset)×scale`。按目标算子核对实际公式、dtype 和缓存生命周期。

## 根因

若只在 `k % groupRows == 0` 时装载参数，组内起步的 lane 首行会跳过装载。直到遇见下一组边界，当前组的 scale 都没有完成装载。带 offset 时要同步检查另一份参数。组界起步的 lane 首行本来就满足组界条件，单用这种输入容易漏掉首载问题。

## 判别方法

### 单独验证首次装载

固定分组表、输入值、段内访问顺序和构建选项。记录每段首个 K 坐标及期望组号。等实际搬运结束后再记录已装载组号和次数，另外读回实际参与计算的 scale 和 offset。以是否完成装载判定缓存有效，区分“有一个期望组号”和“该组数据实际已到本地”。

输入缓冲区有 20×8 个有限值，按 4 个 K 行分组。列编号为 `n`，组号为 `g = k // 4`。输入为 `q(k,n) = k+1+2*n`，scale 为 `2+2*g+n%3`，offset 为 `1+g+n%2`。每个用例由四个 AIV 工作块各处理连续四行。组界用例从第 0、4、8、12 行开始，共读取第 0–15 行。两个组内用例从第 2、6、10、14 行开始，共读取第 2–17 行，其中一个用例启用 offset。每个用例都紧凑写出 16×8 项结果。

在每块首行之前用 1 填满本地 scale 向量，带 offset 时用 −3 填满 offset，否则使用 0。备用值的组号保持无效。只有实际的组参数搬运完成后才写入该组号及累加次数。对照版省略组内首次装载，恢复版从对照源码改回下面这一行并重建。

```diff
 __aicore__ inline bool NeedLoad(bool firstRow, bool atBoundary)
 {
-    return atBoundary;
+    return atBoundary || firstRow;
 }
```

判定还要看段内的下一次组界。若在组内首行无装载记录、到了下一组才正常，先检查首次装载。若首行有实际装载，但装载组与 `k / groupRows` 不符，检查组选择。若组号及装载次数均正确，继续核对向量元素与权重元素的对应关系。[分组 scale 广播错配](ascendc_muls_cyclic_repeat_scale.md) · [Mul 逐元素语义](../../apis/simd_api/basic_api/memory_vector_compute/basic_arithmetic/mul.md)

## 验证信号

Ascend950DT、CANN 9.1.0 的三份独立构建分别运行正常、只省略组内首载和恢复重建。表中每行记录一个用例的实际 GM→UB 装载次数，并逐元素精确比较该用例的 128 项输出。三个进程均正常退出，三个用例的恢复读回均与对应正常版逐字节相同。（来源平台：950；证据等级：tool_observed）

| 固定用例 | scale 次数，正常→省略→恢复 | offset 次数，正常→省略→恢复 | 错值数，正常→省略→恢复 |
| --- | --- | --- | --- |
| 组界起步、无 offset | 4→4→4 | 0→0→0 | 0→0→0 |
| 组内起步、无 offset | 8→4→8 | 0→0→0 | 0→64→0 |
| 组内起步、有 offset | 8→4→8 | 8→4→8 | 0→64→0 |

两个组内用例的省略版均在每个工作块的头两行使用备用值，下一组边界实际装载后与正常版逐位一致。首个工作块的第一个输出在无 offset 时为 6→3→6，有 offset 时为 8→0→8。实际读取的 scale、offset、组号和每行装载状态均通过独立 CPU 逐项复算。（来源平台：950；证据等级：tool_observed）

## 失效边界

此判据依赖按连续 K 行递增处理、分组规则固定且每个工作段有独立缓存。若缓存跨段沿用，或 K 行可跳跃、回退，应对比实际缓存组和当前逻辑组。上述设备实验全程使用有限、初始化的参数，只证明段首漏载可以造成有限数值偏差。NaN 的成因需使用对应故障版本的输入及首次失配记录确认。
