---
title: 冗余同步删减：先证依赖再删最小集，同管依赖链可删、跨管一个不动
summary: 核内同步删错的代价是竞争、非确定错值或挂死。删减按规程做：先全量列出同步点，证明删除后所有冲突访问仍有可靠 happens-before 路径，再删最小集并跑全量精度加多次确定性复测。可删的典型是 TQue 完整交接后的同方向重复事件、同 V 管依赖链上的逐条 PipeBarrier、无地址复用的 chunk 尾 MTE3_MTE2；裸 TBuf 路径与跨管、跨核同步一律保留。
use_when:
  - 每条 V 指令之间都插了 PipeBarrier<PIPE_V>，长行 kernel 的热点是指令间屏障
  - TQue 的 DataCopy、EnQue、DeQue 完整交接后又跟一条同方向 SetFlag/WaitFlag
  - 删了屏障后偶现错行或 hang，重跑错误位置会变化
platforms: [a3, 310p]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, symptom/perf-regression, mechanism/sync-overhead, mechanism/pipe-dependency, mechanism/cross-iteration-race, technique/ab-compare, api/PipeBarrier, api/SetFlag, api/WaitFlag, api/FetchEventID, api/AllocEventID]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/redundant_sync_elimination_compact.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/same_v_pipe_redundant_pipebarrier_removal.md
---

# 冗余同步删减：先证依赖再删最小集，同管依赖链可删、跨管一个不动

## 适用条件

- 删减判据与语义基础（PipeBarrier、事件命名、queue 交接、auto-sync 验证）按 A3 的策略卡整理；同 V 管依赖链删屏障的实测与反例来自 310P（dav-m200，CANN 9.0.0）。
- 前提：基线可稳定构建、全量精度稳定通过；只删核内同步及因此失去用途的事件资源代码，不改数学公式、tiling、buffer 布局、queue 配置、跨核协议与输出格式。
- 不覆盖：跨核同步、AIC/AIV 协议、workspace 交接（一律保留）；需要新增或重构 TQue 才能成立的替换（先做 queue 重构，不属于只删同步的范畴）；基线有随机 hang 或未解释 mismatch 时先排查再谈删减。

## 要点

**可删的典型形态。**

- 同 V 管依赖链上的逐条 `PipeBarrier<PIPE_V>`。dav-m200 的 V 管按发射序执行，同管 RAW 与 WAW 由硬件按序保证，顺序链（如 Muls、Sub、Add 的 Kahan 补偿链）之间的逐指令屏障是防御性写法，把流水打断成长行 kernel 的固定开销主源（rowsum 类链占热点用例时长的 11.5% 到 15.2%）：

```cpp
// before：每条指令后一个屏障
Muls(tmp, x, 65537.0f, n);
PipeBarrier<PIPE_V>();
Sub(x, tmp, x, n);
PipeBarrier<PIPE_V>();
Sub(x, tmp, x, n);
PipeBarrier<PIPE_V>();
// after：同 V 管按发射序执行，屏障是纯开销
Muls(tmp, x, 65537.0f, n);
Sub(x, tmp, x, n);
Sub(x, tmp, x, n);
```

- TQue 完整交接后的同方向重复事件。AllocTensor、EnQue、DeQue、FreeTensor 生命周期完整，消费者读的就是 DeQue 后同一 tensor 且没有绕过 queue 访问同一 buffer 时，紧随的 SetFlag/WaitFlag(MTE2_V) 由 queue 交接覆盖，是删除候选。
- 无地址复用的 chunk 尾 MTE3_MTE2。前一条 MTE3 写的槽位与下一轮 MTE2 读的不同、UB queue 不同，且跨核发布由循环外的协议同步承担时，可删；保护同一槽位复用或承担跨核可见性的保留。
- 矩阵累加循环首屏障。barrier 位于本输出 tile 首次 Mmad 之前、且该 Mmad 用 cmatrixInitVal=true 完成初始化时是候选；kTiles 为 1 的路径整条循环不再需要 PIPE_M。多层 reduce 轴时 firstReduce 标志必须声明在完整 reduce 轴之外，错置在内层循环会漏掉跨 tile 累加的屏障。

**一律保留的形态。** 裸 TBuf/LocalTensor 搬入后 V 直接读的 MTE2_V、V 结果被 MTE3 直接搬出的 V_MTE3；地址重叠或跨迭代复用同一区域的 MTE2 与 MTE3 屏障；跨管边界（循环末尾保证 V 结果对 MTE 可见的 PIPE_ALL）；跨核、AIC/AIV、workspace 协议同步；wrapper 无法展开或事件生命周期不明的点。禁止调用 `PipeBarrier<PIPE_S>`，Scalar 流水的顺序由硬件保证，该调用可能引发硬件错误。

**反例边界：同 V 管不等于可整段删。** 310P 上另一 kernel 把 Taylor sin/cos 序列内的全部 PIPE_ALL 删掉、行尾 PIPE_ALL 换成只覆盖 MTE3 的事件后，出现非确定错行：某用例 64/32768 个元素不同且恰好一整行，同一进程重跑错误行从第 1 行变第 7 行、误差幅度从 4.77e-07 变 0.049；恢复原屏障后 6 个用例各跑 3 次全部位级一致。发射序保证只覆盖同管指令之间的顺序，覆盖不到同一缓冲被后续 MTE3 复用、标量 GetValue 读回、CAST_RINT 这类特殊序列。该反例推翻整段删除，不推翻逐项验证过的删除。

**删减纪律。**

1. 先全量列出同步点再动代码：grep 命中 PipeBarrier、SetFlag、WaitFlag、TQueSync 的每个位置都进清单，清单与命中数对不上不进入修改。
2. 判据是删除后所有冲突访问仍有可靠 happens-before 路径，可接受的替代路径只有三类：编译器等价同步（用 `--cce-auto-sync-log` 核实删除后仍被插入）、与实际通路匹配的 TQue/TQueSync 生产消费边、另一组仍保留的显式同步。代码长期如此、小 shape 通过、删后更快、存在 TQue 对象，都不能作为证明。
3. 每轮只删同一职责的一组热路径候选，单变量实验；循环体内动态执行次数多的同步优先于函数入口的同步，只删低频入口同步不算完成。
4. 删后检查 Set/Wait 成对、AllocEventID 与 ReleaseEventID 成对清理、无孤立事件 id；SetWaitFlag 形式的 wrapper 按 `FetchEventID + SetFlag + WaitFlag` 展开分析，不当黑盒。
5. 验证含全量精度、大 batch 与多 chunk 复用压力 case、尾块与非对齐尾块，同一高风险 case 重复多次；此类失败是概率性的，单次通过不证明安全。性能上至少 10 个样本取中位数，收益超过 3 倍噪声才保留；编译器补回同一同步时只算源码清理。
6. 删除集合引发失败时按集合二分：单点失败该点恢复保留，单点均过而组合失败记录依赖并禁止同时删，失败不可重复按非确定竞争处理。

## 验证与边界

- 同 V 管删屏障在 310P3（dav-m200、CANN 9.0.0）实测精度 50/50、确定性 5/5 位级一致；44.2% 的吞吐改善是多项改动叠加的收益（含行批处理），未单变量拆分，不能归因给删屏障本身。
- 其他 SoC 的 V 管发射序保证未验证，推断可迁移但换平台要重测；反例中具体哪一道屏障在起作用未隔离出来，CAST_RINT 与竞争的因果关系只是假设。
- TQue 交接候选、PIPE_M 首屏障、chunk 尾 MTE3_MTE2 的判定来自 A3 策略卡的形式化规则，按各自条件逐点适用；auto-sync 行为依赖函数 inline、编程模型规范与编译选项，跨版本先开 log 核实再删。
- 官方 API 支持范围、事件 id 数量与硬件兼容性随 CANN 版本与核型变化，删前以目标版本与目标核型为准。

## 来源与关联

- 来源：redundant_sync_elimination_compact.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_a3/`），支持删减判据、保留清单、wrapper 展开与二分定位规程；same_v_pipe_redundant_pipebarrier_removal.md（`ops/ascendc/runbooks/performance/`），支持同 V 管配方、实测数字与反例边界。
- 双缓冲与同步降本的整体取舍见 [双缓冲、搬运与计算重叠、同步降本](pipeline-overlap-sync-cost.md)。
- 非确定结果背后的四类同步冒险见 [同一程序两次运行结果不同](../../debugging/runtime-faults/nondeterminism-four-hazards.md)。
- 确定性的度量与扰动对照见 [确定性用原始字节度量](../../precision/verification/determinism-bitwise-equivalence.md)。
