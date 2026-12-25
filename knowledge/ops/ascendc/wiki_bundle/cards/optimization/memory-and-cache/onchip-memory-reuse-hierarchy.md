---
title: 片上存储复用层次：L2 二分、L1 驻留小侧、L0C 累加、UB 常驻分时，寄存器留短命中间量
summary: 从 GM 往里每一层都有对应的复用机制和启用证据：L2 按有无复用二分 CacheMode，L1 常驻小侧矩阵，L0C 承接多 matmul 累加，UB 用 TBuf 做常驻与分时复用，短生命周期中间量留寄存器。改造前后按 L1、L0、UB 三级预算核对，防溢出。
use_when:
  - 不确定 weight、gamma、scale 这类小参数该每 tile 重搬还是常驻 UB
  - msprof 里 L2 hit 率低于 50%，或流式数据把缓存打脏
  - 多 matmul 链的 Fixpipe 占比高，中间结果反复回写 GM
  - 驻留类改造完成后不知道怎么核对 L1、L0、UB 三级预算
platforms: [a2, a3, 950]
exec_model: []
scope: [kernel]
tags: [domain/memory-layout, symptom/perf-regression, mechanism/cache-reuse, mechanism/buffer-reuse, technique/keep-resident, technique/reuse-buffer, api/SetL2CacheHint, api/TBuf, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/mechanisms/memory_hierarchy.md
---

# 片上存储复用层次：L2 二分、L1 驻留小侧、L0C 累加、UB 常驻分时，寄存器留短命中间量

## 适用条件

- 已经确认数据搬运或缓存命中是耗时大头，要决定数据落在哪一层片上存储、用哪种复用机制。机制清单覆盖 L2、L1、L0、UB、寄存器五层。
- 平台按来源覆盖 a2、a3、950；L2 容量参数与 bank 结构随 SoC 变化，跨平台先重算。
- 不覆盖流水与同步开销的优化，也不覆盖切核与负载均衡。

## 要点

**按层选机制，先看启用证据再动手。**

| 层次 | 机制 | 启用信号 | 关键约束 |
| --- | --- | --- | --- |
| L2 | `SetL2CacheHint(CacheMode::CACHE_MODE_NORMAL)` | L2 hit 低于 50% 且数据有复用 | 与下一行二分 |
| L2 | 只读一次的数据标 `CACHE_MODE_DISABLE` | 流式数据污染 L2 | 有复用开 NORMAL，无复用 DISABLE |
| L2 | 工作集切分（访问序改造） | 大工作集整体 miss | L2 参数随 SoC 变化，须重算容量 |
| L1 | B 矩阵等小侧矩阵常驻（fullload） | 小侧不超过 L1 一半，对侧复用次数不低于 2，且确实是 MTE2 饱和 | L1 预算 = 分形 A 加分形 B 加 ping-pong 缓冲 |
| L0 | L0C 累加，多 matmul 累加不回写 | CUBE 饱和且 Fixpipe 占比高 | 累加顺序改变属语义变更，精度用例必附 |
| UB | tile 或循环间常驻复用（`TBuf` 替代重复 MTE2） | 多 tile 重复搬同一数据 | UB 容量以内，注意 bank 冲突规避（padding 按 32B 整数倍） |
| 寄存器 | 短生命周期中间量留寄存器或 areg | 中间量经 UB 往返 | 寄存器压力过大时看 spill 反证 |

**UB 复用分常驻与分时两类。** 常驻复用针对跨整个 Process 或多层循环的数据：weight、gamma、scale 等小参数，循环外搬入、循环内只读；分时复用针对单次 Process 内串行的多阶段：前一阶段结束、下一阶段覆盖同一块缓冲。收益形态：参数搬运次数从每 tile 一次降为 Process 生命周期一次；临时缓冲总量从各阶段之和降为并发阶段的最大值。

**bank 冲突是常驻复用的伴生问题。** 缓冲起始地址与步幅不当会让 Vector 单元一个 Repeat 周期内的多个读写请求落到同一 bank，单 Repeat 从 1-2 拍退化到多拍；判定字段与修法见 [UB 步幅与 bank 冲突](ub-bank-conflict.md)。

**改造后核三级预算。** L1：分形 A 加分形 B 加 ping-pong 缓冲，不超过 L1 总容量；L0：mL0、nL0、kL0 分域核对；UB：tile 输入乘 bufNum（双缓冲取 2）加输出，不超过 UB 容量。L2 用 msprof 的 L2Cache.csv 复采 hit rate 变化，配合整体耗时复跑确认。

**优先级判断。** 有两个以上机制同时可用时，先做访问分析确认"有无复用"，再从最靠近计算的层开始：寄存器与 UB 常驻改的是同一份重复搬运，通常先于 L2 策略；L0C 累加因涉及精度语义，最后动。

## 验证与边界

- 来源是机制汇总卡，机制条目本身未附逐条实测数字。910B2（CANN 9.1.0）的配套实测：bank group 计数从步幅 4 起升高，指令耗时到步幅 8 与 24 才涨到约 1.65 倍、16 与 32 约 2.62 倍；三缓冲布局给 x 多留 256B 即消除读读组冲突，再挪 z 才同时消除读写 bank 冲突，两种计数要分开看。
- L2 二分的前提是能判定有无复用，访问序不明时先做访问分析，不要凭感觉选 DISABLE。
- L0C 累加改变累加顺序，属语义变更类，每次改造都要附精度用例。
- UB bank 结构与冲突阈值随 SoC 变化：dav-2201 为 192KB、48 bank、16 组乘 3，dav-3510 为 256KB、16 bank、8 组乘 2，跨平台迁移须重查结构。

## 来源与关联

- 来源：memory_hierarchy.md（`ops/ascendc/optimizations/opstune/mechanisms/`），支持五层机制清单、UB 常驻与分时两类、三级预算核对。
- L2 hint 的场景化用法见 [SetL2CacheHint 按场景选方向](l2-cache-hints.md)；bank 冲突的判定与实测见 [UB 步幅与 bank 冲突](ub-bank-conflict.md)。
- UB 复用的工程化写法（池化、TQueBind、共享 scratch）见 [UB 复用：池化与共享](../../implementation/memory-layout/ub-tquebind-shared-scratch.md)。
- 计算链寄存器驻留见 [中间结果留在 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
