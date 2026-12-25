---
title: 复用缓冲要补两个方向的冒险：跨迭代回绕覆写与同址别名 WAR
summary: 循环体里只写生产者到消费者方向的屏障时，回绕方向（消费完成到下轮覆写）无人保护，第二轮起静默竞争：向量累加循环输出 run 间非确定、幅度可达 0.8；Cube tile 循环返回形状正确的错数。同一缓冲内不同语义字段同址别名时，标量写会盖掉未搬出的数据。逐个复用缓冲核对正反两条边，别名字段分置。
use_when:
  - 同一进程同一输入跑两遍输出不同，max_abs 0.8 量级；逐级对比只有一级非 0、其余级 bit-exact
  - kernel 循环跑一遍结果正确、跑两遍就错，错误随段长或 tile 数变化而不随位置变化
  - 聚合中转里 val 与 idx 共用一个 32B TBuf，SetValue 之后才被 DataCopyPad 搬出，精度比对挂
  - 循环体内只有 MTE2 到 V 方向的事件对，迭代边界处没有反向同步
platforms: [950]
exec_model: [simd, cube]
scope: [kernel]
tags: [domain/synchronization, domain/memory-layout, symptom/nondeterministic, symptom/wrong-result, mechanism/cross-iteration-race, mechanism/buffer-reuse, technique/bisect, technique/explicit-sync, api/PipeBarrier, api/DataCopyPad]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/v351_loop_carried_v_mte2_accum_race_001.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/reused_buffer_needs_both_direction_hazards.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/double_buffer_slot_reuse_race.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/aggregate_buffer_alias_scalar_war.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p30_dense_pipebarrier_vector.md
---

# 复用缓冲要补两个方向的冒险：跨迭代回绕覆写与同址别名 WAR

## 适用条件

- 循环内"搬运进临时 UB 或片上缓冲、再计算累加"且缓冲跨迭代复用的 kernel；跨阶段（segment、tile、pass）复用同一缓冲的 Cube kernel；聚合中转缓冲里多字段共址的写路径；深度 ≥2 队列复用 freed 槽位的流水。
- 向量累加案例在 Ascend950DT、CANN 9.2.0 实测；Cube 双向冒险的两个实例在 Ascend950PR（957b）、CANN 9.1.0 实测；别名 WAR 案例在 950 上以 Cummin 归约实测。纯 Vector 链内的 WAR 处方另有一条 a2 平台的实践记录。
- 不覆盖编译器与硬件保证无重叠、或队列实现自身串行化的场景；单缓冲、无复用或访问完全串行化的路径不适用。

## 要点

**先证跨 run 确定性，再查别的。** 同一进程同一输入跑两遍逐元素对比：O(1) 级差异（如 0.8）是读到完全不同的数据（竞争或越界），1e-3 级约是 1 ulp 的累加顺序差。逐级二分：第一个非 0 的级就是竞争进入点，其余级 bit-exact 可同时洗清前后级；stage dump 来自不同 run 时必须先做这一步，否则会把非确定假象当内核缺陷。

**判别：循环参数签名。** 错误随循环参数（段长、tile 数、趟数）变化而不随位置变化，指向缓冲复用，只有复用让第 N 轮依赖第 N-1 轮的完成；循环只跑一遍正确、跑两遍就错，在排除反证前按缺反向冒险处理。查法是读源码：枚举每个跨迭代复用的缓冲，确认两条边都在：正向边（生产完成 → 消费可读）和反向边（消费完成 → 下轮可覆写）。正向边人人会写（缺了第一轮就崩），反向边从第二轮才咬人，漏了不崩溃、只返回形状与量级都对的可信错数。

**向量累加循环的处理。** 循环体内"DataCopyPad → 屏障 → 计算"只覆盖 MTE2→V 方向；回绕处补一条屏障即可：

```cpp
for (gg = 0; gg < 9; ++gg) {
    DataCopyPad(ubTmp[...], gmSrc[...], rcp, pp);   // MTE2 写
    PipeBarrier<PIPE_ALL>();                         // MTE2 到 V
    // Cast、Add(ubSum, ubSum, ubTmp, TILE)
    PipeBarrier<PIPE_ALL>();                         // 回绕：V 排空再放下轮 MTE2
}
```

实测：修复前该输出 run 间 max_abs 0.817，失配呈通道半区聚集（前半 27.7% 对后半 4.7%，是 tile 到 subblock 映射造成的假象，先做映射演算再谈数据语义）；修复后全链 11 级 run 间 bit-exact。

**Cube tile 循环的反向边。** 两个实例：segment 循环缺 FIX_MTE2（Fixpipe 排空 L0C 之前下一段回填 L1/L0），错误按段长分布；K-tile 循环缺 MTE1_MTE2（LoadData 读完 L1 之前下一 tile 覆写 L1），K 超过单 tile 时大面积错、单趟正确。定位对照：把新分块代码跑在已知好的尺寸上（零错），证明缺陷只属于多 tile 形态；缓冲容量假设（L0A、L0B 太小）在这类排查里已被证伪两次，别让容量故事吸收全部调试时间。

**同址别名 WAR。** 聚合中转的单个 32B TBuf 里 val 与 idx 共用基址：idx 的 SetValue 是标量（PIPE_S）写，会覆盖 val 字节，随后 MTE3 的 DataCopyPad 读到被覆盖的 val，只有精度 gate 能拦住。处理：值与索引分置两个独立 32B 对齐的 TBuf，DataCopyPad 的 UB 侧保持 32B 对齐（分址后不对齐会引入新的对齐错误）。纯 Vector 链内的 dst 与 src 同址（前一条指令写 y、后一条把 y 既当源又当目的）同属 WAR：可在真依赖边界插 `PipeBarrier<PIPE_V>`，或用交替缓冲消除，不再插屏障。

**深度 ≥2 队列的 freed 槽位。** 槽位在流水完成前被释放、又被新传输复用时，新写可能与在途读取重叠，偶发腐坏且难以复现。复用前必须证明没有在途的读写仍引用该槽位；证明不了就退 depth=1 串行化，或用计数、屏障做显式槽位生命周期，并核对批量场景的吞吐回归。

## 验证与边界

- 实测（950DT，CANN 9.2.0）：回绕补 `PipeBarrier<PIPE_ALL>` 前 stage 逐 run 0.817、修复后全 0；同 kernel 的独立缓冲路径全程确定，逐 run 对比把竞争钉到单 kernel 单路径。
- 实测（950PR，CANN 9.1.0）：两处反向边补上完成事件后恢复；对照含单槽/双槽、单趟/多趟与换代探针。别名 WAR 案例分置两个 32B 对齐 TBuf 后 20/20。
- 事件对齐全不等于方向齐全：另有记录表明 TBuf 上 `PipeBarrier<PIPE_ALL>` 本身不可靠、要显式事件对的形态，见关联卡片；两类问题可在同一 kernel 叠加，回绕边界要单独查。
- 竞态是时序概率事件，单次跑"看起来对"不构成反证；插桩、换卡、换负载都会改变触发窗口。

## 来源与关联

- 来源：v351_loop_carried_v_mte2_accum_race_001.md（`ops/ascendc/runbooks/precision/`），支持跨迭代 V→MTE2 竞争、确定性二分与回绕修复。
- 来源：reused_buffer_needs_both_direction_hazards.md（`ops/ascendc/runbooks/runtime/`），支持双向冒险原则、循环参数签名与两个反向边实例。
- 来源：double_buffer_slot_reuse_race.md、aggregate_buffer_alias_scalar_war.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 freed 槽位复用与同址别名 WAR。
- 来源：p30_dense_pipebarrier_vector.md（contrib 的 runbooks/performance/），支持纯 Vector WAR 的两种处方与 PIPE_V 的适用范围。
- 输出 run 间不一致的总分类见 [同一程序两次运行结果不同](nondeterminism-four-hazards.md)；TBuf 无隐式同步、PIPE_ALL 冒充屏障的静默崩溃见 [TBuf 流水缺同步](err-507015-tbuf-missing-sync.md)；哪些依赖由硬件与 TQue 自动覆盖见 [自动与手动同步的边界](../../implementation/sync-and-pipeline/auto-vs-manual-sync-decision.md)。
