---
title: UB bank 冲突按平台模型判读：2201 与 3510 结构不同，950 上连续访问优先、步幅微调收益有限
summary: 同一 bank group 的并发访问被串行化，表现为单条向量指令的 Repeat 周期变多。2201 的 UB 是 192KB、16 组每组 3 bank；3510 是 256KB、8 组每组 2 bank、单拍支持两读或一读一写。950 实测连续访问比任何非零步幅快约 22%，步幅之间的微调只有 6% 左右；VGather 大字节步幅慢到 10.74 倍而冲突计数接近零。
use_when:
  - 单条向量指令的 Repeat 周期数比预期高，源和目的起始地址相差 16KB 的整数倍
  - gather 相邻 lane 的字节步幅取 32、64、128B 后耗时翻倍地涨，找不到慢因
  - 想确认 2201 与 3510 的 UB bank 结构和每组单拍的读写容量
  - 跳读连续写与连续读跳写两种写法之间不知道选哪个
platforms: [a2, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/memory-layout, symptom/perf-regression, mechanism/bank-conflict, technique/probe, api/Adds, api/Mul, api/DataCopyGather, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p65_ub_bank_conflict_avoidance.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/concepts/ub_bank_conflict_behavior.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/memory_access/avoid_ub_bank_conflict/avoid_bank_conflict_npu_arch_3510.md
---

# UB bank 冲突按平台模型判读：2201 与 3510 结构不同，950 上连续访问优先、步幅微调收益有限

## 适用条件

- 向量指令在 UB 上的并发读写被 bank 串行化：单 Repeat 周期数异常偏多、把跳步访问改成连续访问明显变快时适用。结构判读覆盖 2201 与 3510 两代 bank 模型；两代之间的规格差异很大，不能套用。
- 实测数据：Mul 步幅扫描在 Ascend 950PR 与 CANN 9.0.0 上完成（1.8 GHz 折算）；VGather 字节步幅实验在 950PR 与 CANN 9.1.0 上完成；2201 的写法对照来自策略卡，收益为预期值。
- 3510 的 bank 结构来自官方文档（文档状态 draft），冲突类型判定以该文档为准。

## 要点

**先按平台认结构。** 两代模型的规格完全不同，冲突条件随结构变化：

| 模型 | UB 总量 | bank 结构 | 每 bank | 单拍容量 |
| --- | --- | --- | --- | --- |
| 2201 | 192KB | 16 个 bank group，每组 3 个 bank | 4KB | 同组并发读写冲突，单 Repeat 可从 1 拍退化到 8 拍 |
| 3510 | 256KB | 8 个 bank group，每组 2 个 bank | 16KB，512 行乘 32B，低位地址交织 | 同组单拍支持两读，或一读一写；不支持两写 |

3510 的地址编码为 `UB_ADDR[18:0] = {BANK_DEPTH[8:0], BANK[0], BG[2:0], BANK_WIDTH[4:0]}`；每个 bank 分 4 个 subbank（宽 8B），只有 gather/scatter 感知 subbank，连续读写只感知 bank。

**3510 的三类冲突按地址判。** 读写冲突：读和写同时访问同一 bank，或两读一写同组；写写冲突：两个写同时访问同一 bank group；读读冲突：两读同一 bank，或三个以上读同组。地址示例：src 0x0000 与 dst 0x4000 同 bank，读写冲突；src 0x0000 与 dst 0x4100 同组不同 bank，无冲突；dst0 0x0000 与 dst1 0x4100 同组，写写冲突；两条读指令起始地址完全相同时，硬件合并为一读，不算冲突。

gather/scatter 的 subbank 规则：数据分布在不同 subbank 无冲突；同一 subbank 同起始地址无冲突（相同索引不冲突）；同一 subbank 不同起始地址冲突；gather/scatter 还会与连续访存指令和 MTE 搬运指令冲突。

**写法上的两个直接修法。** 一是把跳读连续写换成连续读跳写，2201 策略卡上的对照：`Adds(dst, src, scalar, MASK_PLACEHOLDER, 1, {1, 16, 1, 16})` 的 blk_stride=16 让 8 个 DataBlock 落进同一 bank group，换成 `{16, 1, 16, 1}` 读连续不冲突，预期单 Repeat 从 8 拍降回 1-2 拍。二是改计算逻辑的遍历方向：float 的 (8, 64) 输入逐元素加 1，逐列计算让同一 Repeat 的 8 个 DataBlock 全落同一 bank group，逐行计算把它们分散开，同 Repeat 内冲突消失。地址分配类修法（256B padding）要多申请 UB 空间。

**950 实测：连续访问是一阶不变量，步幅微调是二阶。** Mul 步幅扫描（`Mul<float>`，mask=64、repeat=8）结果：步幅 1 为 12.26 cyc/repeat；任何非零步幅落在 14.7 到 15.5，慢 20-27%；非零步幅之间只差约 6%，步幅 4、8、16 比奇数步幅（3、5、7）再慢约 5%。扫描没有出现灾难性悬崖，排除了单端口乘 K 的模型，与每组多读端口的 forgiving 结构一致。结论：能让访问连续就连续（比如先转置再进 VEC）；已有跳步时选奇数步幅有小幅便宜，不值得为它重构 kernel；按 bank 结构精细调 offset 的预期收益量级（8 拍）在 950 上没有出现。

**VGather 大步幅慢但冲突计数接近零。** `Reg::DataCopyGather` 固定 32 次 gather、1024 轮、满 lane，改变相邻 lane 的字节步幅，耗时相对对照组倍率：

| 数据与 lane 数 | 16 乘奇数 B | 32 乘奇数 B | 64 乘奇数 B | 128B 的倍数 |
| --- | --- | --- | --- | --- |
| half，128 lane | 1.35 倍 | 2.69 倍 | 5.37 倍 | 10.74 倍 |
| float，64 lane | 1.14 倍 | 1.50 倍 | 2.99 倍 | 5.98 倍 |

各组的 msprof 计数 `aiv_vec_bank_cflt_ratio` 都不超过 0.00063。慢点归因时要分别查看字节步幅、有效 lane 数与冲突计数三个量，冲突计数接近零不能证明没有慢因。

## 验证与边界

- 实测：950PR 的 Mul 扫描为单次运行（CANN 9.0.0，各档 stdev 小于 1us）；VGather 在 CANN 9.1.0 上每点 5 次取中位，只覆盖满 lane 的 gather，具体硬件成因待验证。
- 2201 的"1 拍退化到 8 拍"与"降回 1-2 拍"是策略卡预期值，无实测记录；它的 48 bank 结构与 910B2 系列的配套实测数字（见复用层次卡的来源）规模一致但未逐项复核。
- 3510 结构来自 draft 状态的官方文档；950PR 扫描在 950PR 单卡完成，跨型号前先确认。
- 两条来源有张力：策略卡主张按 bank 结构调 offset 可得数倍收益，950PR 实测显示步幅微调收益不超过 6%。两边成立的条件：数倍退化预期来自 2201 的三 bank 组结构；950 的多端口结构吸收了两路冲突，只有三路以上才付出周期。在哪个平台上排障，就按哪个平台的实测边界执行。

## 来源与关联

- 来源：p65_ub_bank_conflict_avoidance.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持 2201 的 bank 结构与读写方向写法；ub_bank_conflict_behavior.md（`ops/ascendc/concepts/`），支持 950PR 的 Mul 步幅扫描与 VGather 字节步幅实测；avoid_bank_conflict_npu_arch_3510.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/memory_access/avoid_ub_bank_conflict/`），支持 3510 的 bank 模型、三类冲突判定与遍历方向修法。
- 复用层次与三级预算见 [片上存储复用层次](onchip-memory-reuse-hierarchy.md)。
- 跨步取数先读超集再用向量 Gather 压实的替代做法见 [跨步取数的超集窗口](strided-gather-read-superset-window.md)。
