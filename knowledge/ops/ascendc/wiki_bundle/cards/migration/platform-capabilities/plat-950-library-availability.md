---
title: A5 同档库可用性实测：只有 matmul 有库路径，conv 与融合 attention 没有整算子库
summary: A5（950）上同档库路径实测只有 matmul 一类：MatmulImpl（reserved==0）对 fp32、fp16、bf16 位级正确；conv 没有可退的 MatmulImpl，AIV 直接卷积值正确但大 K 慢 30 到 60 倍；融合 attention 无内嵌融合库，矩阵乘部分仍可用 MatmulImpl 或 MatmulBase。reserved==2/3 的裸 mmad 在 blockM 不小于 2 时静默算错。
use_when:
  - 把上一代架构的算子迁到 A5，评估能不能走同档库替换而不是重写 kernel
  - conv 类算子在 A5 上找不到可退的 MatmulImpl，想知道 AIV 直接卷积的真实代价
  - reserved==2/3 的裸 mmad 路线在块宽大于 1 的 shape 上输出与 golden 对不上
  - attention 融合算子在 GE 内嵌融合库里找不到对应条目
platforms: [950]
exec_model: [cube, simd]
scope: [kernel, host]
tags: [domain/compute-cube, domain/migration, symptom/wrong-result, mechanism/platform-capability, mechanism/api-difference, technique/guard-check, api/MatmulImpl, api/MatmulBase, api/Mmad]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/a5_lib_availability_001.md
---

# A5 同档库可用性实测：只有 matmul 有库路径，conv 与融合 attention 没有整算子库

## 适用条件

- 适用于评估算子迁到 A5（950，CANN 9.2.0）时能否走同档库替换。表中可用性是实测结论：头文件里静态声明了接口不代表库可用，要以实测定。
- matmul 行来自 fp32、fp16、bf16 的位级正确性验证与 MatmulBothTrans 复验；conv 行来自 conv2d 的根因复核。其他算子类、其他 CANN 版本要先实测再下结论。

## 要点

可用性对照：

| 算子类 | A5 同档库路径 | 实证 | 退路与代价 |
| --- | --- | --- | --- |
| matmul | MatmulImpl（reserved==0，MDL scheduler） | fp32、fp16、bf16 全部位级正确（diff=0.0），15/15 加 24 组大/小 shape 加 15 组 tiny 全过；MatmulBothTrans 复验 55/55 | 手写 Mmad（reserved==2/3）在 blockM 不小于 2 时静默算错，路由守卫禁用 |
| conv | 无库路径，没有 MatmulImpl 可退 | AIC 裸 cube 变体全部静默 NaN；AIV 前置后置 kernel 逐值正确 | AIV 向量直接卷积是真降级：59/59 通过（误差 1.2e-7 到 5.5e-6），大 K 慢 30 到 60 倍 |
| 融合 attention | GE 内嵌融合库无条目；QK^T 与 PV 可用 MatmulImpl 或 regbase 的 MatmulBase 实现，FA 可走 MIX_AIC_1_2 模板 | MatmulImpl 位级正确性同 matmul 行；此前的纯 VEC 实现是当时的实现选择，不构成库不可用的证据 | 优先 regbase MIX：MatmulBase 做 QK^T 与 PV 加 UB online softmax；纯 VEC 是真降级，实测 187.9ms（B2、S2048、N128、D128），与 cube 预期差 10 到 100 倍 |

**同档库替换的判定规则。** 只在表里确认有库路径时才走同档库替换，目前只有 matmul 类；conv 的 AIV 是降级，不构成同档替换。"无"指 GE 内嵌融合类库；attention、conv 的矩阵乘部分仍可用 MatmulImpl、MatmulBase 这类独立基元，只有整算子找不到任何可用基元才视为无库。

**裸 Mmad 是陷阱，不是退路。** reserved==2/3 的手写路线在 blockM 不小于 2 的 shape 上静默算错，路由上要用守卫禁用，不能当成 matmul 库不可用时的兜底。

**降级要写清三样东西。** 最小基元上的复现证据、降级的性能代价量级（conv AIV 兜底为大 K 慢 30 到 60 倍）、恢复路径（A5 上重写 cube）。

## 验证与边界

- matmul 行：fp32、fp16、bf16 各 15/15，另有 24 组大/小 shape 与 15 组 tiny；MatmulBothTrans 复验 55/55；比较口径为位级（diff=0.0）。
- conv 行：AIC 裸 cube 变体全部静默 NaN；AIV 直接卷积 59/59 通过，误差 1.2e-7 到 5.5e-6，大 K 慢 30 到 60 倍。
- attention 行的 187.9ms 是纯 VEC 实现在 B2、S2048、N128、D128 下的实测；10 到 100 倍是与 cube 预期的量级对比，不是同条件实测。
- 表格数据来自 CANN 9.2.0 上的单轮实测；reserved 编号与 MDL scheduler 行为可能随版本变化，换版本先复测。

## 来源与关联

- 来源：a5_lib_availability_001.md（`ops/ascendc/optimizations/`），支持三行可用性表、同档库替换判定规则、裸 Mmad 陷阱与降级代价。
- 受限链接集下 matmul 库接不上 tiling 库的问题见 [受限链接集下 matmul 库无法算 TCubeTiling](../../implementation/compute/cube-restricted-tiling-link.md)。
- 310P 上 MatmulImpl 的三条使用约束见 [310P MatmulImpl 三条使用约束](../../debugging/runtime-faults/matmulimpl-usage-constraints.md)。
