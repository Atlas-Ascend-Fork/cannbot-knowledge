---
title: 矩阵乘结果转低精度或量化走 Fixpipe 随路，精度敏感输入回退独立转换
summary: 结果回写流水自带类型转换能力，配置目标 dtype 转换模式即可边写边转，省掉浮点中间缓冲往返与向量核独立转换段；随路舍入有效尾数约 10bit，远窄于独立转换约 23bit，只有无偏置、行列全对齐、目标 fp16/bf16、输入规整的安全子集可直出。量化结果可把量化参数预搬 Fixpipe Buffer，一次 Fixpipe 完成搬出与量化。
use_when:
  - Matmul 输出要转 fp16 或 bf16，现在先写浮点 workspace 再由向量核读回转换
  - profiling 里向量核转换段占比可观，GM 流量含中间缓冲一写一读
  - 矩阵乘结果要量化，当前从 CO1 经 workspace 搬到 UB 再做向量量化
  - 随路转换全量开启后精度超差，输入含大动态范围、相消或极值
platforms: [a2, a3]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/precision, mechanism/rounding-mode, mechanism/platform-capability, api/SetFixpipeNz2ndFlag, api/QuantMode_t, api/C2PIPE2GM]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_a3/result_pipe_cast_direct.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p70_fp_buffer_inline_quant.md
---

# 矩阵乘结果转低精度或量化走 Fixpipe 随路，精度敏感输入回退独立转换

## 适用条件

- Cube 算子的输出回写段：矩阵计算单元浮点累加结果要转 fp16/bf16 或量化后写出全局内存。随路转换的精度边界在 A3 上实测归纳；Fixpipe Buffer 随路量化在 A2（Atlas A2 训练/推理系列）上验证。
- 不覆盖：目标 dtype 为 fp32 的输出（不配转换，仍走中转路径）；行列有尾块的行（须向量核掩码处理，回退中转）；MX-FP8 等专用 scale-tile 路径。

## 要点

**先判别输出能不能直出。** 四个条件同时成立才走随路直出：无加性偏置；行、列都按分形边长对齐、无尾块；目标 dtype 是 fp16 或 bf16；输入规整（无相消、极值、大动态范围）。命中不了的输出保留「浮点中间缓冲 + 向量核读回独立转换 + 写回」的中转路径作回退。带偏置时按三分支整体决策：偏置 dtype 组合支持就把 bias 作累加器初值、向量核只做类型转换；不支持则 bias 与转换都留在向量核收尾段（基线形态）。

**为什么不能全量开。** 随路舍入的有效尾数约 10bit，独立转换路径约 23bit；规整输入两者结果一致，精度敏感输入（大动态范围、相消后小值、极值）随路超差。实测决策链是先在候选范围全量开启、跑精度、对超差输入类别收窄边界，最终只留安全子集在直出路径。两次常见误判都来自只抄一半：只抄「开了更快」不带边界，或全量开崩了就整体放弃；安全子集内是净收益。

**写出配置的三处硬约束。**

- 转换模式按目标 dtype 选：目标 fp16 配浮点转 fp16，目标 bf16 配浮点转 bf16，目标浮点不配转换。给浮点输出配了转换会把结果错转成半精度，类型错且整体错误。
- 写大矩阵子块时，目的地址步进传完整输出列宽（元素单位），传分块列宽会写错行，数据错位且往往不报错。
- 转换模式取值来自全局模式枚举，与算子层命名空间下的类型别名不同；用错编译失败，按编译报错对齐取值作用域。

**量化的随路形态（A2）。** 反例是把 CO1 结果搬 workspace、再搬 UB 用向量指令量化，多付两次搬运与一段向量计算；正例把量化参数预搬到 Fixpipe Buffer（`C2PIPE2GM` 位置），一次 Fixpipe 同时完成结果搬出与量化：

```cpp
TQue<QuePosition::C1, 1> inQueueDeq1;        // 量化参数 GM→L1
TQue<QuePosition::C2PIPE2GM, 1> inQueueDeq;  // L1→Fixpipe Buffer
// SplitDeq: DataCopy(deqLocal, deq1Local, {...})   // L1→FB

void CopyOut() {
    SetFixpipeNz2ndFlag(1, 0, 0);
    dataCopyParams.quantPre = QuantMode_t::VQF322B8_PRE;
    dataCopyParams.nz2ndEn = true;
    DataCopy(cGM, c1Local, dataCopyParams);  // CO1→GM 含量化
}
```

限制：仅支持 Atlas A2 训练/推理系列；量化参数必须预搬进 Fixpipe Buffer；量化模式受 Fixpipe 硬件支持的格式限制。

## 验证与边界

- 精度边界（随路约 10bit 对独立约 23bit）在 A3 上按「全量开、精度崩、窄化到安全子集」的链路归纳，为方向性判据，来源未给逐 dtype 阈值。
- 直出收益的验收口径：安全子集内耗时下降（消一次中间缓冲往返与一段向量核工作）；直出后耗时未降说明瓶颈不在中转，重新归因。
- 抽检子块目的步进按完整列宽，防行错位；精度验证必须覆盖精度敏感输入并确认它们实际走的是回退路径，不能只测规整输入。
- Fixpipe 量化格式支持范围按目标硬件核对；换 CANN 版本先确认 SetFixpipeNz2ndFlag 与 QuantMode_t 的行为不变。

## 来源与关联

- 来源：result_pipe_cast_direct.md（`ops/ascendc/optimizations/ascendc_performance_strategy/cv_a3/`），支持随路转换精度边界、安全子集判定与三分支调度；p70_fp_buffer_inline_quant.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持量化参数预搬 Fixpipe Buffer 的随路量化写法与平台限制。
- 量化链的精度处理与 FP8/INT4 转换见 [量化的专用精度处理与 FP8/INT4 转换链](../../precision/conversion-and-rounding/quantization-cast-chains.md)。
- fp16 与 bf16 的舍入差异见 [CAST_RINT 与 CAST_ROUND 的舍入差异](../../precision/conversion-and-rounding/cast-rounding-rint-round.md)。
- A2 上 L0C 的出口限制见 [A2 上 L0C 只有 GM 与量化 L1 两个出口](../../migration/platform-capabilities/a2-l0c-output-paths.md)。
