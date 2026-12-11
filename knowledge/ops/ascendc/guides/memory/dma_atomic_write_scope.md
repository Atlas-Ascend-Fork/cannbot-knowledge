---
type: Guide
title: DMA 原子写回的状态范围与输出初始化
description: 说明随路原子累加影响后续 GM 搬运、需要正确初始化目标与关闭状态，并区分 DMA 原子和跨卡通信原子。
tags:
- task.implementation
- topic.implementation.atomic
- topic.data_movement
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-api-best-practices/references/api-atomic.md
  role: primary
- resource: https://gitcode.com/qq_41667743/cannbot-knowledge/blob/a70025d581ae45da8a93b4938b5ba19da6fa6f92/knowledge/ops/ascendc/apis/simd_api/basic_api/atomic_operations/set_atomic_add.md
  role: constraint
- resource: https://gitcode.com/qq_41667743/cannbot-knowledge/blob/a70025d581ae45da8a93b4938b5ba19da6fa6f92/knowledge/ops/ascendc/apis/simd_api/basic_api/atomic_operations/disable_dma_atomic.md
  role: constraint
created_at: '2026-09-10T12:27:52Z'
updated_at: "2026-12-03T03:50:22Z"
platforms:
- '950'
- a2
- a3
---

# DMA 原子写回的状态范围与输出初始化

`SetAtomicAdd<T>` 配置后续目的地址为 GM 的受支持搬运执行旧值加新值；它不只改变紧随其后的一次函数调用。完成需要累加的搬运阶段后应配对 `DisableDmaAtomic`，使后续输出恢复普通写入。

原子加需要一个已定义的基值。目标 GM 不会因开启原子加自动清零；若采用清零后累加或某个写者先覆盖再累加，初始化必须在所有累加写者开始前完成。仅让某个核先执行一条普通写指令，并不构成跨核的先后保证。

多写者冲突并不总是加法归约。应先确认业务语义需要加、max/min，还是本应由一个写者独占的覆盖操作，再选择目标平台和 dtype 支持的机制。T 必须与真实输出数据格式匹配。

浮点原子累加的结果可能因写入顺序而变化。要求确定顺序时，需要明确规定并实现全局合并顺序；单核的流水屏障不能独立保证其他核或 rank 的累加次序。

DMA 随路原子、L0C 内部累加与 Hcomm 通信原子位于不同层次，不能互相替代。某种 DMA 原子支持，也不能证明任意跨卡路径都继承该行为。

验证应覆盖非零初始输出、重复调用、后续普通写入和多写者并发，检查数值误差与状态是否泄漏。具体搬运方向、dtype 与版本范围以 [SetAtomicAdd](../../apis/simd_api/basic_api/atomic_operations/set_atomic_add.md)和 [DisableDmaAtomic](../../apis/simd_api/basic_api/atomic_operations/disable_dma_atomic.md)为准。

对 routing scatter-add，按实际目标行 rowIndex + offset 建 CPU 参考。至少覆盖三组输入：两项使用同一合法行；两个写者经各自 offset 后命中同一实际行；最终行超界且算子合同要求跳过。给输出设置已知非零基值，按合同累加有效项。用非对齐尾 N 检查末行有效字节和相邻哨兵，再发一次普通覆盖写，验证已退出 DMA 原子模式。两次独立调用各从约定的初始状态开始；只有合同要求跨调用累积时才沿用上次输出。

### 两个写者经过偏移后命中同一行

在 Ascend950DT、CANN 9.1.0 上，用 FP32 DMA 原子加向带非零初值的输出散加。每个写者先判定逻辑行是否有效，超出三行的范围即跳过。实际存储前有一行保护数据，因此测试代码中的物理行号从 1 开始。两个写者分别持有 `(rowIndex, offset)=(2,0)` 和 `(1,1)`，应同时累加到逻辑行 2。省略 offset 时，其中一个写者落到了另一条合法行。

```diff
-const uint32_t physicalRow = 1 + raw;
+const uint32_t physicalRow = 1 + raw + offset;
```

验证使用 UB→GM 的 `DataCopyPad`。一次调用写一行，`DataCopyExtParams` 置零后设 `blockCount=1`、`blockLen=N*sizeof(float)`，源与目的的额外 stride 均为 0。GM 有 6 个物理行，每行 24 个 FP32。逻辑输出行只取 0、1、2，对应物理行 1、2、3。下表按源码参数计算每个写者的有效字节数，以及相对 GM 分配起点的右开写入区间。行 0 和每行有效区之后的字节应保持初值。

| 用例 | 两个写者的 (rowIndex, offset) | 最终逻辑行 | N / blockLen | 正确目标字节区间 |
| --- | --- | --- | --- | --- |
| 重复目标行 | (0,0)、(0,0) | 0、0 | 16 / 64 B | 两者均写 [96,160) |
| 加 offset 后碰撞 | (2,0)、(1,1) | 2、2 | 16 / 64 B | 两者均写 [288,352) |
| 非对齐尾行与跳写 | (2,0)、(2,1) | 2、3，后者越界跳过 | 13 / 52 B | 仅第一位写者写 [288,340) |

尾行的 52 B 由 13 × 4 B 得出。每个执行累加的写者在搬运完成后调用 `DisableDmaAtomic`，再以普通搬运覆盖自己的检查行。设备分别在第一次累加、第二次累加和最后一次普通覆盖写后，回读整个 GM 分配，与相同非零初值的 CPU 参考逐项比较。省略 offset 的版本在碰撞例三次分别错 32、32、16 个 FP32 值，修复后三次均为 0。重复行和尾行例在正常、误配、修复三版均为 0，包含行尾和邻接区域。每版每例从相同初值独立运行两次，两次的三份快照逐位一致。
