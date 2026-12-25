---
title: 多核归约要逐位确定：每核私有 GM 槽加固定顺序归并，不用共享槽原子加
summary: 多核对同一输出做浮点累加时，SetAtomicAdd 的到达顺序不定，fp32 加法非结合导致多次运行结果在末位波动。把每核部分和写入自己的 GM 槽，SyncAll 后按固定顺序归并（host .sum 或片上定序 kernel）得到逐位一致结果；selective_scan 反传实测 8 个梯度 max_run_diff=0，代价约 +4% 到 +9% 设备时间。
use_when:
  - 同一输入连跑两遍，个别输出元素末几位不一致，且不一致的元素每次不同
  - kernel 里多核 SetAtomicAdd 写同一 GM 单元，或多核各算局部 top-K 再汇入同一缓冲
  - 训练或验收要求梯度逐位可复现，需要消除浮点累加顺序差异
  - 私有槽方案写完仍偶发微差，怀疑 SyncAll 位置或槽初始化
platforms: [950, a2]
exec_model: [simd]
scope: [kernel, cross-core]
tags: [domain/synchronization, domain/precision, symptom/nondeterministic, mechanism/accumulator-precision, mechanism/uninitialized-memory, technique/prefill-identity, api/SetAtomicAdd, api/SyncAll, api/DataCopy, api/Duplicate]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p61_determinism_preserving_patterns_positive_recomme.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_252_deterministic_reduction_per_core_gm_slots.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p9_deterministic_output.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p9_deterministic_output.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/reductions/deterministic_workspace_merge.md
---

# 多核归约要逐位确定：每核私有 GM 槽加固定顺序归并，不用共享槽原子加

## 适用条件

- 多核 kernel 需要把多个核的部分和累加到同一输出（归约、梯度汇总、scatter 累加），并且要求多次运行逐位一致。判别与检测方法对所有多核昇腾平台适用。
- 模式与成本数据在 Ascend 950（Ascend950PR，CANN 9.1.T500）实测闭环。私有槽归并配方另按 a2 平台的来源编写过，机制相同，未单独上板复核。
- 不覆盖参考实现本身非确定的场景：参考用原子加或 scatter_add、读取设备时钟或未初始化内存、使用带状态的随机数，这类场景无从要求确定性。

## 要点

**先判别哪类写法不确定。** 浮点加法不满足结合律，累加顺序不同，结果就可能在末位不同。常见来源按下面顺序排查：

| 写法 | 不确定的来源 |
| --- | --- |
| 多核 `SetAtomicAdd` 写同一 GM 单元 | 硬件原子加到达顺序变化 |
| 多核局部 top-K 汇入共享缓冲，无屏障或无固定顺序 | 核间竞争 |
| 上轮残留的 UB、GM scratch 被本轮读到 | 调度变化时读到不同残留 |
| 归并顺序由数据分支决定（if 决定先加谁） | 时序变化改变归并序 |
| 循环内 TBuf 标量读改写同一 lane（GetValue 后 SetValue） | 标量流水对同一 cache line 无顺序保证 |

最后一种最隐蔽：单核顺序累加的算法在源码上看似确定，实测同一二进制同一输入连跑多次仍不一致，观测到 46 次里只有 21 到 42 次逐位一致。在循环边界加屏障无效，实测加屏障后一致率反而从 28/46 降到 20/46。出路是把累加挪进标量寄存器、改用向量原语（排序加分段归约），或不在 TBuf 上做连续同 lane 读改写。

**检测办法。** 同一输入、同一二进制连跑两遍，逐元素按位比较（NaN 感知）。逐位一致才算确定；只比容差会把顺序差异放过去。

**处理：每核私有槽加定序归并。** kernel 侧把部分和写进自己的 GM 槽，全部写完后同步，再按固定顺序归并：

```cpp
// 替换原来的 SetAtomicAdd<float>() + DataCopy(gmOut[idx], partial) + SetAtomicNone()
DataCopy(gmWorkspace[blockIdx * outLen + idx], partial);  // 每核写自己的槽，无竞争
SyncAll();                                                // 所有核写完后再归并
```

归并两种做法：host 侧对 workspace 做 `sum(0)`（按核维求和），或片上定序 kernel，核 0 以槽 0 为初值按 0、1、2 顺序逐槽 `Add`。片上归并能收回 host 归并的大部分差距。输出超过 UB 容量时，生产与归并都要分 tile：按输出 tile 遍历各核槽、UB 内固定次序累加再写回；只把最终归并分块、生产侧仍整块分配会直接失败。

**稀疏索引重叠的替代。** 多核经 indices 更新同一输出行时，除私有槽外还有反向扫描加边界去重：每核从后向前处理自己的块，起始索引与前核末尾相同则跳过，重复项归编号更小的核。重复率低时省 workspace；重复率超过约 10% 时私有槽方案更优。

**约束。** workspace 大小为核数乘每槽字节（fp32 槽长乘 4），双输出中间态每核两槽，槽内偏移 0 和 D。没收到贡献的槽必须先清成归并中性值（`Duplicate` 清零），归并读到未写槽就出错。核 0 独扛归并可能成为瓶颈，可把互不相关的输出 tile 分给多核，每个输出内部保持固定归并顺序。workspace 与同步标记本身不构成证明：输入分区、局部累加顺序、编译数值选项都要固定。

## 验证与边界

- 实测（Ascend 950PR，CANN 9.1.T500）：selective_scan 反传里 5 个梯度原本非确定（grad_B、grad_C 沿 d 归约，grad_A、grad_D、grad_dbias 沿 b 归约），改私有槽加定序归并后 8 个梯度在 N 为 16、32、64 与 fp32、fp16、bf16 下全部 max_run_diff=0。成本为 msprof 设备时间约 +4%（梯度 kernel）到 +9%（整算子），每次启动多约 5 个 device 操作；早期 7.6% 是墙钟口径。
- 需要审计所有由多个核写出且沿分核轴归约的输出。selective_scan 实例里最初只怀疑 2 个输出，实际 5 个。
- 另一处实测：top-K 类算子用硬件 Sort 加单核单行分派加次序规范化，连跑两遍 50/50 逐位一致，分核数与队列深度调整后仍保持。
- `SyncAll` 只保证参与核到齐；局部 MTE 完成、跨核可见性与参与核一致要分别成立。归并仍偶发微差时先核 `SyncAll` 位置与槽初始化。
- 5-10% 的性能损失、GM 上限 256MB、低重复率可放弃确定性，都是经验数字，不是通用界限。
- 换平台或换 CANN 版本后，验证项至少包括：重复运行、不同输入分区、未收到贡献的输出、空核、超大输出、多输出槽与跨 tile 边界；逐位复现与容差正确分开记录。

## 来源与关联

- 来源：p_p61_determinism_preserving_patterns_positive_recomme.md、ol_252_deterministic_reduction_per_core_gm_slots.md（ops/ascendc/optimizations/），支持反模式清单、标量读改写隐患、私有槽实测与成本；p9_deterministic_output.md（contrib/ascendc/runbooks/performance/ 与 contrib/ascendc/optimizations/evolution_strategies/cards/ 两份同名），支持片上归并模板、反向扫描与约束清单；deterministic_workspace_merge.md（ops/ascendc/guides/reductions/），支持初始化、发布协议与验证清单。
- 同一 kernel 两次运行结果不同的竞争判别见[同一 kernel 两次运行结果不同：先判失败集合漂移，再查四类同步冒险](../../debugging/runtime-faults/nondeterminism-four-hazards.md)。
- 读到未初始化 pad 与槽位造成的污染见[读到未初始化的 pad 行或未清零的多槽 workspace](../../debugging/runtime-faults/uninitialized-padding-read-nan.md)。
