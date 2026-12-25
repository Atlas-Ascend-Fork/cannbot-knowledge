---
title: "RegBase VF 内编译期极小定长循环全展开消除分支开销"
summary: "针对 DAV_3510 上 VF 内层迭代次数极小且编译期确定的循环（如卷积核 K=3 或双位置步进），进行全展开以消除循环计数与跳转分支并暴露指令级并行，但展开后须核验无寄存器溢出退化。"
use_when:
  - "Ascend 950 上 VF 内层存在编译期已知的小定长循环，循环计数与分支跳转占比偏高"
  - "VECTOR 泳道存在可被指令级并行填满的空泡，且展开后的活跃寄存器仍在预算之内"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, mechanism/instruction-throughput, mechanism/register-residency]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-10-small-loop-unroll.md"
---

# RegBase VF 内编译期极小定长循环全展开消除分支开销

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC / 无 bound

- VF 内层是**次数很小且编译期已知**的循环（如卷积核 K=3、序列 2 个位置）。
- VECTOR 泳道有可被 ILP 填满的空泡，循环控制（计数/分支）占比不低。

## 要点

### 机理与适用逻辑

把小定长循环完全展开，消除循环控制开销（计数、分支判断），把各迭代的独立指令暴露给调度器，增大指令级并行。

### 实施改法

保留原来的小定长循环，在等价版本中对同一个循环请求全展开。比较原循环是否已被编译器消去、各次访问是否成为常量偏移、独立运算能否交错，以及完整调用是否变快。若循环有跨迭代依赖或多个 VF 共用展开参数，按各循环的独立展开因子拆开对照。

### 实施核对清单

1. 在目标芯片与 CANN 版本上通过接口查询确认所选 C API 的原型、对齐要求与同步约束，不跨代际套用 RegBase/VF 写法。
2. 保持 Host Tiling 侧的缓冲容量预算、对齐粒度、循环次数与 Device Kernel 侧消费逻辑严格一致，防止单侧改动引发越界或性能回退。
3. 每次只改变单一优化变量，保留基线对照输入与精度校验记录，便于在收益不达预期时快速回滚。

### 展开收益与寄存器监控

全展开前应确认循环迭代次数在编译期恒定且足够小（通常为 2 到 8 次），展开后须通过反汇编或仿真检查活跃向量寄存器与 predicate 寄存器峰值未触发 spill/reload，并结合真机成对计时验证净耗时确实下降而非因指令体积膨胀导致取指退化。

## 验证与边界

### 观测与验收

msprof `aiv_time`：消除循环控制 + ILP 提升。**待实测**（预期：仅对极小定长循环有正收益；循环越大展开收益越可能被指令膨胀抵消）。

### 停止规则与边界

- 仅对**编译期常量、次数很小**的循环做；大循环全展开会爆指令 cache。
- 展开后注意寄存器数量是否超限（超了反而 spill，得不偿失——可配合 vec-12 拆分 / 复用寄存器）。
- 运行期 trip count（随 shape 变化）**不属**该做法适用范围，那类归约链请用 vec-08 的「常量步长 + 运行期循环界」。

## 来源与关联

- 原始技术参考：[`vec-10-small-loop-unroll.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-10-small-loop-unroll.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](manual-unroll-can-regress.md)。
