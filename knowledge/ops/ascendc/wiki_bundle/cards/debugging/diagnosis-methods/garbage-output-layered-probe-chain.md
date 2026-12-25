---
title: 输出垃圾值的分层探针链：常量写入、参数回显、标量回读、向量拷贝
summary: 输出部分位置错值且错值像未初始化数据时，不改算法语义，按常量写入、tiling 参数回显、标量回读、向量整块拷贝的顺序逐层插探针，一轮一个探针把污染定位到一层。标量输出错值则用常数直写与中间值直写两步二分，隔离到被跳过的收尾段。
use_when:
  - 错值集中在输出尾部几个位置，读回 12752.0、14992.0 一类的大数，像没写过的内存
  - 候选归因太多（分支没执行、写通路坏了、高阶 API 有 bug、上游拷错）没法下手
  - 标量输出的数值错误，多轮修复后输出值一字不变
  - 打算用 DataCopyPad 写 UB 到 UB 的拷贝探针
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, symptom/wrong-result, symptom/precision-mismatch, mechanism/uninitialized-memory, mechanism/pipe-dependency, technique/probe, technique/bisect, api/Duplicate, api/SetValue, api/GetValue, api/Adds, api/DataCopyPad]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/kernel_output_garbage_layered_probe_chain.md
---

# 输出垃圾值的分层探针链：常量写入、参数回显、标量回读、向量拷贝

## 适用条件

- kernel 输出部分位置是垃圾值或错值、需要定位污染发生在哪一层时使用。方法不改算法语义，只在可疑位置插确定性探针。
- 在 Ascend950PR（arch35）与 CANN 9.1.0 上完整走通，四层探针与两步二分的信号均为实测。其他平台按机制推断可用。
- 不覆盖崩溃、挂死、错误码类故障，那类问题先走 plog 错误码路线；也要求输出张量能被测试程序数值化打印比对，测试只报 PASS 或 FAIL 时需临时加打印。

## 要点

**前置：单用例复现与生效确认。** 从用例 CSV 抽出一条失败用例写成独立 CSV 直接传给测试可执行文件，缩短每轮验证周期。每轮循环是改探针、重建、卸载旧 vendor 包、装 run 包、单用例复跑；用 md5sum 加探针输出双重确认 kernel 修改确实生效。一次只插一个探针，多探针叠加会让失配输出无法归层。

**第 1 层：常量写入，回答"分支执行了吗、写通路通吗"。** 在可疑分支开头写确定性常量到输出，前后配屏障防探针本身读到乱序旧值：

```cpp
if (isKEqE_ == 1) {
    PipeBarrier<PIPE_ALL>();
    Duplicate<COMPUTE_T>(yCompute, static_cast<COMPUTE_T>(1.0),
                         static_cast<uint32_t>(curBatch * kPad_));
    PipeBarrier<PIPE_V>();
}
```

输出如期变常量（实测全 1.0，MERE 从 5.53e+07 变为 1.37e+04 的"全错但错得整齐"形态），分支在执行、写通路完好；输出纹丝不动，先查构建安装与分支条件。

**第 2 层：tiling 参数回显，回答"传参对吗"。** 把 tiling 下发的关键字段当数据写到输出头部，`SetValue` 逐个写 isKEqE、k、E 等字段后回读。读到期望值则传参与分支条件都对；读到错值则查 TilingData 结构布局，新增字段会改变 opParaSize 与对齐。

**第 3 层：标量回读，回答"数据进我之前就脏了吗"。** 把上游 buffer 的元素搬进输出：

```cpp
for (int64_t i = 0; i < 8; i++) {
    yCompute.SetValue(static_cast<int32_t>(i), softmaxDst.GetValue(static_cast<int32_t>(i)));
}
```

实测位置 0 到 2 读到错但量级正常的值，位置 3 直接读到 12752.0（期望 0.123693）：垃圾值在进入本算子逻辑之前已经在 softmaxDst 里。

**第 4 层：向量整块拷贝，排除标量读的个体差异。** 用向量算术整块拷贝上游 buffer，绕开一切标量与后续 API：

```cpp
Adds<COMPUTE_T>(yCompute, softmaxDst, static_cast<COMPUTE_T>(0),
                static_cast<uint32_t>(curBatch * topkInner_));
```

垃圾仍在（实测 MERE=1.05e+06）则污染就在上游 buffer 本身。该实测把归因从"TopK API 在 k==E 时产生垃圾值"修正为"SoftMax 输出 buffer 被污染"。UB 到 UB 拷贝不能用 `DataCopyPad`，编译报 `no matching function for call to 'DataCopyPad'`；`DataCopy` 可用但要求 32B 对齐，`Adds` 加 0 对任意元素数最稳。跨 dtype 的源需要换 Cast 探针。

**标量输出错值的变体：两步直写二分。** 多轮"合理修复"后输出值一字不变，说明改动不在故障路径上，停止叠加盲修，改用旁路：

1. 常数旁路：完全跳过计算，在输出位置直写特征常数，走最短已知原语链（`SetValue` 写 42.0、`S_MTE3` 同步、`DataCopyPad` 搬出）。读回 42.000000 则寻址、同步、搬出、读回全链可用；读不到则故障在输出通路，先修输出。
2. 中间值直写：保留真实计算，跳过可疑收尾段，把中间量经同一条已验证通路直写。实测读回 1024.528320，而 golden=32.008255 且 32.008255 的平方约等于 1024.528，输入搬运、归约、跨核合并全部正确，故障隔离在 Sqrt/Cast 收尾段。
3. 结论规则：第 1 步通过且第 2 步中间值正确，故障在被跳过的收尾段；第 1 步通过且第 2 步错，故障在计算或合并段；第 1 步不通过，故障在输出通路。

旁路常数选 42.0 这类与任何可能计算结果（0、输入值、和、平方和）都无碰撞风险的特征值，不用输入数据本身。kernel 侧没有现成日志通道时，测试程序对输出张量的标量读回就是最便宜的观测。

## 验证与边界

- 四层探针的全部信号在 Ascend950PR、CANN 9.1.0 的 k==E 垃圾值排查中实测：常量探针输出形态改变、参数回显逐项符合、回读到 12752.0、`Adds` 整块拷贝后 MERE=1.05e+06、`DataCopyPad` 无 UB 到 UB 重载的编译报错原文。
- 两步直写二分来自另一个独立算子（ForeachNorm 标量输出错值），三步同样全部实测，修复收尾段后该用例 MERE=0.00e+00。
- 探针链定位到"哪一层被污染"为止，污染的写入指令仍需结合 plog 与最小复现继续追；SoftMax 输出 buffer 被谁写坏没有定位。
- 单核调试模式下验证；多核时序类故障可能被单核旁路掩盖。输出在 workspace 中间态、不落 GM 时需临时落 GM 才能观测。
- 每轮重建加安装有分钟级成本，两步旁路是该成本下界；无旁路观测的连续盲改没有信息增益。

## 来源与关联

- 来源：kernel_output_garbage_layered_probe_chain.md（`ops/ascendc/runbooks/runtime/`），支持四层探针链、两步直写二分与全部实测信号。
- 探针的输出通道与打印扰动纪律见 [kernel 打印与 dump 的纪律](kernel-printf-discipline.md)。
- 上板精度失败的完整二分流程见[上板精度失败的二分流程](device-precision-failure-bisection.md)。
- 错值形态随运行变化、怀疑竞态时见[同一 kernel 两次运行结果不同](../runtime-faults/nondeterminism-four-hazards.md)。
