---
title: 启动到首搬的头开销：先拆硬件段与软件段，再把首次搬运前移进初始化
summary: 头开销指算子启动到第一条 MTE2 搬运之间的耗时，软件段由 Scalar 流水执行参数拷贝与初始化，Cache miss 时 LD/ST 延迟可达数百周期。小规格、浅归约、多任务项场景这段占比可观。先用指令日志拆硬件段与软件段占比，软件段为主时把首搬所需参数提前算完、立即发射首条搬运，其余初始化排在其后。
use_when:
  - 指令日志里核启动完成到首条搬运指令之间隔着一大段标量代码
  - 小 shape 或任务项多的算子，耗时远高于理论搬运加计算
  - 入口有大量栈变量读写，Cache miss 时 LD/ST 延迟数百周期
platforms: [a2, 950]
exec_model: [simd, cube]
scope: [kernel]
tags: [domain/kernel-launch, domain/profiling, symptom/perf-regression, mechanism/launch-overhead, mechanism/scalar-bound, mechanism/double-buffer, technique/ab-compare]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p54_launch_overhead_optimization.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/first_transfer_launch_advance.md
---

# 启动到首搬的头开销：先拆硬件段与软件段，再把首次搬运前移进初始化

## 适用条件

- kernel 侧启动段与首笔搬入的重叠优化。头开销的定义与标量削减手法出自 A2 平台的策略卡；首搬前移的机制与实施步骤按 950（A5）归档，这是机制分析，没有实测，迁移到目标算子前按正文边界复核。
- 收益最大的场景：软件初始化在头开销中占主体、初始化内部可切出"首搬所需"与"其余"两段；小规格、浅归约、多任务项等头开销敏感场景。
- 不适用：初始化本身是合法性校验与参数推导的不可分割整体；首搬数据依赖前一任务项的结果；耗时完全由稳态搬运与计算决定、头开销可忽略。

## 要点

**先拆账，再动手。** 入核后的启动序列：核启动初始化（缓存失效、预加载、告警清零）→ 取首指令 → kernel 参数拷贝 → tiling 参数拷贝与计算 → 软件初始化（矩阵接口初始化、常数与索引准备）→ 首次搬运。从指令日志取"核启动结束、软件初始化开始、首次搬运"三点的 cycle，换算硬件段与软件段占比。软件段为主体才做前移；硬件段（核启动、缓存失效、取指 miss）为主体时先解决取指与缓存问题，前移没有收益。

**首搬前移。** 软件初始化的绝大部分只服务后续实验的地址与参数，与首搬无关。把初始化按依赖切成两组：首搬所需的偏移、地址、长度、缓冲基址先算，立即发射首条搬运；与接口初始化无关的固定搬运（全载类模板里常有）也可与初始化并行发射；其余初始化排在其后，搬运在途时与剩余初始化重叠。

```cpp
// 顺序调整示意：先算首搬参数，发射首条搬运，再做其余初始化
ComputeFirstTileParams(offset, len, bufBase);   // 首搬所需
DataCopy(bufBase, gmIn + offset, len);          // 立即在途
ComputeRestInitParams();                        // 其余初始化与搬运重叠
```

红线：前移的搬运必须只依赖已算出的参数，"先搬运后算参数"的倒置会让偏移或长度出错，且在小 shape 上未必立即暴露；合法性校验、tiling 分支选择保持在发射之前；缓冲基址、双缓冲槽位、与后续实验的复用关系必须已确定，提前发射不得与仍在使用的旧数据冲突；该等的同步一个不少，不因提前而漏配对。

**削减标量访存。** 启动段由 Scalar 流水执行，优化重点是减少 Cache miss 的 LD/ST 延迟（可达数百周期）：减少栈变量访问，改成员变量让编译器优化为寄存器访问；合并写操作；利用 STB 写缓冲加速。过度压缩可读性的改法不保留。

**混合核两侧一起前移。** 混合核算子只提前一侧矩阵的搬运通常不改变整体耗时，结束点常由另一侧决定；两侧搬运同时前移，按整体耗时而非单侧耗时评估。输出清零由写回通路完成时，首搬可再前移一步，前提是清零写与结果写的流量、顺序不冲突，缓冲复用关系仍成立。

## 验证与边界

- 标量削减手法（栈变量改成员、合并写、STB）出自 A2 平台策略卡，来源未附逐算子实测数字；首搬前移按 950 归档，只有机制分析，没有目标算子上的实测，收益与气泡行为须实测后再保留。
- 同口径 A/B：首次搬运 cycle、软件头开销 cycle、kernel 总时长，精度逐用例一致。首搬前移但总时长不变（搬运不在关键路径，或初始化本就与搬运重叠）时，不保留改动。
- 反向工况：切块放大时头尾开销加重、带宽爬坡变慢，首搬前移的收益随之缩水；小形状时延由首轮搬运决定，先核对切块粒度。双缓冲的发射时机并非越早越好，负向记录显示发射过早反而使流水出现气泡，按相位对齐与提前掩盖分流，用气泡计数复核。
- 消融办法：让非工作核提前返回、在取 tiling 数据前后提前返回、首轮结束后提前返回，逐段切开首搬与其余初始化，确认时延由首轮搬运决定后再前移。首搬单独计时并记录首次访问、稳定流水与整核耗时，避免把首次访问成本计作发射提前的净收益。
- 先逐算子拆账再归因的口径见[先逐算子拆账再归因](../profiling/per-operator-time-accounting.md)；双缓冲的生效条件与核对点见[队列深度与物理缓冲份数是两回事](../../implementation/sync-and-pipeline/tque-depth-double-buffering.md)。

## 来源与关联

- 来源：p54_launch_overhead_optimization.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持头开销定义、Scalar 流水归属与标量削减手法；first_transfer_launch_advance.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持启动序列拆解、首搬前移步骤、正确性红线与反向工况。
