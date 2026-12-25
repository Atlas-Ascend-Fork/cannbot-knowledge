---
title: SIMT 与 Reg 向量接口的理论吞吐是读表口径：档位与 P 只筛候选，收益须实测
summary: SIMT 表按 128/64/32/16 四档并行度归位，RegBase 表按每接口的 P（elements/cycle）读数，两类表都只覆盖单一硬件指令实现的接口。热路径上的低档接口是待测瓶颈候选；单双发分类筛出可折半的候选成本，折算值不能当耗时上下界。
use_when:
  - SIMT 热循环里出现 __hdiv、h2exp、warp shfl，想判断它们是否拖慢吞吐
  - 写 RegBase VF 循环，想比较 Add、Div、Exp 每拍能出多少元素
  - 想知道两条 RegTensor 指令能否同拍双发，或把 P 直接折半估收益
  - 看到 P 等于 16 elements/cycle 或 128/64/32/16 四档的理论性能表，不知道怎么用
platforms: [950]
exec_model: [simt, regbase]
scope: [kernel]
tags: [domain/profiling, domain/compute-vector, symptom/perf-regression, mechanism/instruction-throughput, technique/ab-compare, api/LoadAlign, api/GatherB, api/Div, api/Exp, api/Squeeze, api/Scatter, api/Reduce]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/instruction_model/simt_instruction_theoretical_perf.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/instruction_model/reg_vector_issue_and_theoretical_perf.md
---

# SIMT 与 Reg 向量接口的理论吞吐是读表口径：档位与 P 只筛候选，收益须实测

## 适用条件

- 适用 Ascend 950（950PR/950DT）：SIMT 理论性能表、Reg 矢量理论性能表与单双发表都只声明对该系列生效，数值不外推到其他型号。
- 只覆盖由单一硬件指令实现的接口。软仿实现和多条硬件指令拼接实现的接口没有理论值，拿不到上限，不参与瓶颈初判。
- 全部数字是文档给出的理论值，来源没有提供实测标定，也不给"理论达成率"的结论。

## 要点

**先认口径。** SIMT 表的理论并行度和 RegBase 表的 `P` 都是同一个单位：单个 Vector Core 一个 cycle 可处理的最大元素数（elements/cycle）。三条边界直接跟着定义走：它是元素数，同一接口不同 dtype 下元素数不同，跨 dtype 直接比接口快慢没有意义；它是单核值，不含核数、线程数和占用率；它是单指令值，访存、同步、分支发散、地址计算都不在口径内。所以它只回答两件事：同一算子内不同实现的单指令比较、待测瓶颈候选识别。端到端时延预测和"这就是瓶颈"的结论都给不了。

**SIMT 按 128/64/32/16 四档归位。** 表中带数值的 298 条记录全部落在四档，跨档最大 8 倍落差：

| 档位 | 典型接口族（举例，非全量） |
| --- | --- |
| 128 | half/bfloat16 的加、减、乘、取负、fma；多数精度转换；warp vote；整型 max/min |
| 64 | warp reduce、lane id；rint/floor/ceil；大部分 int↔float 转换 |
| 32 | `__hdiv`、`__fdividef` 等除法；exp/log/sqrt 数学库；`__cvta_*`；64 位整型转换 |
| 16 | warp shfl 全族；half2/bfloat16x2 的 exp/log/sqrt；half2 除法 |

判定顺序：先确认不是访存受限，访存受限时理论并行度不参与判定；关键段有 shfl（16）、除法与数学库（32）、`__cvta_*`（32）时列为候选，测执行频次和关键路径贡献；接口多为 128 档仍不达预期时，去测访存、同步、发散、占用率和指令依赖。

三个容易判错的点：

- 宽向量类型不自动翻倍吞吐。`__haddx2`/`__hmulx2` 与 `__hadd`/`__hmul` 同为 128；`__hdivx2` 只有 16，低于 `__hdiv` 的 32；`h2exp`/`h2log`/`h2sqrt` 为 16，低于 `hexp`/`hlog`/`hsqrt` 的 32。
- warp 集合操作档位差距大：warp vote 128，warp reduce 降到 64，shfl 全族降到 16。规约或洗牌在关键路径上时列为候选。
- `hexp`、`hlog`、`h2exp`、`h2log`、`expf`、`sqrtf` 的数值是非高精度模式下的；高精度实现的表值不能当作判据。

**RegBase 先按 P 读，需要时再折算每 VL 拍数。** RegTensor 接口给理论并行度 `P`；MaskReg 搬入/搬出/计算给的是理论耗时（cycle），两类分开记账，不混算。1 个 VL 为 256B。只对同位宽单 VL 的工作量，可折算每 VL 占用拍数 `c = (256 / sizeof(dtype)) / P`，下列是代表行（`P` 来自表，`c` 是折算值）：

| 每 VL 拍数 | 代表行（接口 / dtype → P） |
| --- | --- |
| 1 | 连续对齐 `LoadAlign`/`StoreAlign`（b8→256、b16→128、b32→64）；`Add`（half→128、float→64）；`Max`（int8_t→256、half→128、float→64）；`Move`（b64→32）；`Compare`（int8_t→MaskReg，P=256） |
| 2 | 非连续对齐 `LoadAlign`（b8→128、b16→64、b32→32）；`GatherB`（b8→128、b16→64、b32→32、b64→16）；`Add`（int8_t→128、int16_t→64、int32_t→32） |
| 4 | `Div`、`Exp`（float→16） |
| 8 | `Div`、`Exp`（half→16）；`StoreUnAlignPost` 与 `LoadUnAlignPre`（b8→32、b16→16、b32→8） |

读表规则：

- 跨 dtype 比较回到 `P`，不比 `c`。`Exp` 在 half 与 float 下 `P` 都是 16，元素吞吐相同，`c` 却是 8 与 4，差别只来自一个 VL 装了多少元素。
- `Cast` 先核对源/目的位宽和每次转换覆盖的元素数，未确认前只引用表列 elements/cycle，不换算成固定拍数。
- 跨位宽接口（`Pack`、`UnPack`、`Unsqueeze`、`Histograms`、`ExpSub` half→float、`Reduce` SUM int16→int32）不能套 `c`；已知处理 `n` 个元素才算 `n / P`。
- `Squeeze` 的 `P` 是 51.2/25.6/12.8，非整数不提前取整；同位宽单 VL 假设下折算恰好都是 5。
- `Gather` 分两张表：离散搬入 b8→b16、b16→b16、b32→b32 的 `P` 为 64、64、32；离散操作 b8→b8、b16→b16、b32→b32 的 `P` 为 64、32、16。两表未声明相同工作量，不能判矛盾。
- 表缺行按"来源未声明"处理：`asc_max_scalar` 有 bfloat16_t 行而 `asc_min_scalar` 没有，回源核对后再用。

**单双发表筛可折半的候选。** 单发指 1 cycle 执行一条指令，双发指 1 cycle 执行两条。端口约束：1 个 cycle 只能写两个 Reg 寄存器；UB 1 个 cycle 读两个 VL，或读一个 VL 加写一个 VL。来源没有给"写两个 VL"的容量，不能假定两条写 UB 的搬出同拍。

可双发（表 1 摘要）：`CreateMask`、`UpdateMask`；连续对齐 `LoadAlign` 的单搬入模式（`DIST_DS_B8`、`DIST_DS_B16` 分布模式除外）；`LoadUnAlignPre` 初始化与 `LoadUnAlign`；MaskReg 搬入；Reg 数据搬入 `Move`；MaskReg 计算的 `Move`/`Select`/`MoveMask`；表列基础算术、逻辑、复合计算、比较选择、类型转换、数据填充与 Arange。

只能单发（表 2 摘要）：非连续对齐 `LoadAlign`；连续对齐的双搬入模式及两种 `DIST_DS` 模式；MaskGenWithRegTensor；`GatherB`；全部 Reg 数据搬出与 MaskReg 搬出；`Scatter`；MaskReg 计算的 Interleave/DeInterleave/Pack/UnPack；全部归约（`Reduce` 的 SUM/MAX/MIN、ReduceDataBlock、PairReduceElem）；`Squeeze`；数据重排与压缩类；Histograms。`Gather` 的 `VGATHER2` 与离散操作 `VSELR` 都列在单发表，不能把 `VGATHER2` 误读成可双发。

分类只是候选，不等于当前循环真能同拍发射：还要核对实际工作量、数据依赖、端口资源和指令映射，不能由接口名推定。`Div`、`Exp`、`Sqrt`、`Ln`、`Log`、`ExpSub` 这批 P=16 的指令虽列在双发表，来源没有定义两条配对是否共享执行资源，不能按 2×P 估收益。

**成本参考值只用于同假设比较。** 每条指令的元素工作量 `n_i` 已核实且可按同一迭代归一化时，记 `c_i = n_i / P_i`：串行参考值为 `Σ c_i`；假设双发完美折半的参考值为 `(Σ_D c_i) / 2 + Σ_S c_i`。这两个式子是工作量加权的比较指标，不是实际耗时的上下界：折半式还假设指令可独立配对、吞吐可叠加、端口不冲突。同位宽不代表同吞吐，int32 的 `Add` P=32、`Max` P=64，语义不同，不能仅为 P 更高而互换。

## 验证与边界

- 全部数值为文档理论值，无实测标定；来源只说"实际性能还需考虑指令单双发情况"，没有给出合并两者的公式，上面的合成式是自建参考，不构成调度模型。
- 平台仅 950（950PR/950DT）。软仿实现的接口和数据类型没有理论值，单双发表也不含软仿类接口。
- 局部链的参考成本变化不等于整体 kernel 收益，比较候选写法后仍要在目标场景实测。
- 表的行按（接口, 源 dtype, 目的 dtype）组织，换 CANN 版本先回源核对行是否变动，缺行不当零或对称补齐。

## 来源与关联

- 来源：simt_instruction_theoretical_perf.md（`ops/ascendc/optimizations/instruction_model/`），支持 SIMT 四档口径、宽类型与精度模式边界；reg_vector_issue_and_theoretical_perf.md（同目录），支持 P 读表规则、单双发分类与端口约束。
- SIMD 基础 API 的实测吞吐分级见 [向量指令吞吐相差约 16 倍](../compute-efficiency/vec-instruction-throughput-tiers.md)。
- VF 双发的实际配对条件与寄存器上限见 [VF 双发条件与寄存器上限](../compute-efficiency/regbase-dual-dispatch-limits.md)。
- 理论值与实测差距的同条件验证纪律见 [A/B 测量纪律](ab-measurement-discipline.md)。
