---
title: 950 上 UB 直通 L1 替代 GM 中转：一处分配、A1 TPosition、编译选项与同步三件套
summary: CV 算子里 Vector 产出交给 Cube 消费的中间数据，传统两段式 UB 到 GM 再到 L1 要付一次 GM 写、一次 GM 读和 workspace 容量。950 新增 UB 到 L1 硬通路；落地靠三条硬约束：L1 一处统一分配、TPosition 用 A1、开 ENABLE_CV_COMM_VIA_SSBUF；同步上 Copy 后接 V_MTE3、单缓冲再接 MTE3_V，AIC 侧 wait pipe 改成 PIPE_MTE1。
use_when:
  - 旧算子里写着禁 UB 直通 L1、须两段式，正在移植到 950
  - 直通改造后精度全错、无 device error，最小 shape 也失败
  - AIV 与 AIC 各自 InitBuffer 同一 L1 buffer，报 507015 且小 shape 侥幸通过
  - 改造后精度全过但 mte3/mte2 时间一点没降
platforms: [950]
exec_model: [simd, cube]
scope: [kernel, cross-core]
tags: [domain/data-movement, domain/compute-cube, mechanism/pipe-dependency, mechanism/buffer-reuse, technique/explicit-sync, api/Copy, api/DataCopy, api/SetWaitFlag, api/InitBuffer, api/LoadData, api/ENABLE_CV_COMM_VIA_SSBUF, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/ub_to_l1_direct_cv_communication.md
---

# 950 上 UB 直通 L1 替代 GM 中转：一处分配、A1 TPosition、编译选项与同步三件套

## 适用条件

- Ascend 950PR/950DT（3510 架构）上 Cube-Vector 协同算子的中间数据通路改造：Vector 产出、Cube 矩阵乘消费，数据只用于核间传递、无需 GM 落地。官方架构变更文档明确 351x 新增 UB 到 L1 Buffer 的数据通路。
- 直通链路在 950 的参考实现上完整打通（37 个精度用例全部通过）。两侧各自 InitBuffer 会冲突、AIC wait pipe 必须改 MTE1 等结论来自对照实验。
- 220x 等不支持该通路的平台不适用；中间数据还需被其他核或后续 kernel 读取时必须在 GM，不适用；L1 容量放不下且无法分块时不适用。旧代码里"禁 UB 到 L1"的红线多为 220x 架构遗留，移植到 950 应主动复查是否过期。

## 要点

**先核算机会再动手。** 通路表上 950 支持 VECIN/VECCALC/VECOUT 到 L1 的直通与随路 ND2NZ 的 Local 版本，写法两种：UB 已按 NZ 排布用 DataCopy 加 DataCopyParams，UB 是 ND 连续用随路 ND2NZ 的 DataCopy。host 侧用平台接口查 L1 真实容量，不硬编码：

```cpp
uint64_t l1Size = 0;
platform_ascendc::PlatformAscendC p(platformInfo);
p.GetCoreMemSize(platform_ascendc::CoreMemType::L1, l1Size);
```

L1 余量按 ring slot 数算：原 workspace 有多少个轮转槽，L1 就要留同样多的槽，单槽会被流水中的后续 task 覆写。实测预算参考（512KB L1）：Cube 侧已占约 92KB 到 400KB 时，同一算子不同 shape 结论相反，务必逐 shape 核算；放不下时保留退化路径走原两段式。

**三条硬约束，缺一条换一种失败方式。**

| 约束 | 违反后果 | 处理 |
| --- | --- | --- |
| L1 由 kernel 层一处 InitBuffer，视图分发给两侧 | 507015，且小 shape 可能侥幸通过，易误判容量问题 | kernel 层统一 `pipe->InitBuffer` 一次，两侧 `Get<T>()` 拿视图 |
| L1 的 TPosition 用 A1 | LoadData 系列 L1 到 L0 断链（只接受 A1/B1/B2） | 不用 TSCM；TSCM 服务于 Matmul 高阶 API 的 SRC_POSITION 机制 |
| 编译选项 ENABLE_CV_COMM_VIA_SSBUF=true | 语法成立、功能正确、性能毫无变化，底层仍走 GM | cmake 注入宏；验收以 mte2/mte3 时间是否下降反查 |

**同步三件套，少一件对应一种故障。**

```cpp
// 步骤 1：UB 内 ND 转 NZ，用 Copy()（V pipe）
// 不能用 DataCopy(Nd2NzParams)：那是 GM 到 L1 的接口，UB 到 UB 会 errcode 81
Copy(ubNz, ubTensor, dkAlign, dealRows, {17, 1, 1, dkAlign/16});
// 步骤 2：RAW 同步，Copy 写完 ubNz 后 DataCopy 才能读
SetWaitFlag<HardEvent::V_MTE3>();
// 步骤 3：DataCopyParams 从 UB NZ 到 L1（MTE3 pipe）
DataCopy(l1View, ubNz, dcp);
// 步骤 4：单缓冲跨批必须的 WAR 同步
SetWaitFlag<HardEvent::MTE3_V>();
```

缺第 1 条报 errcode 81 或产出错误的 NZ 物理布局；缺第 2 条结果时好时坏；缺第 3 条多 task ring 流水下 mismatch 4 到 55%。`DataCopyParams` 的 blockLen/srcGap/dstGap 单位都是 DataBlock（32B）。Copy 的 dataCount 有上限，每维超过 128 元素时分段。

**跨核 flag 的 pipe 要跟着路径改。** 两段式里 AIC 用 MTE2 等（GM 到 L1 的 Nd2Nz），直通后 L1 到 L0 是 MTE1 的 LoadData，AIC 侧 wait 必须从 PIPE_MTE2 改成 PIPE_MTE1，否则 MTE1 不受 flag 约束，在数据落地前发射，读到上一槽残留。AIV 侧 set pipe 不变（都走 MTE3）。判别特征：精度全错、无 device error，且连所有切片偏移恒为零的最小 shape 也失败；偏移类问题只在需要切片的 shape 上出现，同步类问题最小 shape 也现形。

**NZ 布局契约是难度最高的一环。** 格式转换的责任从两段式的 Nd2Nz 转移到 Vector 侧，两侧必须用同一套组织方式（每 tile 一个小 NZ 矩阵，或整槽一个大 NZ 矩阵），混用表现为精度全错但编译运行正常。元素偏移按 `(c/C0)*C0*C0Stride + r*C0 + c%C0`，行偏移是 `r*C0` 不是 `r`；行距参数的单位是 C0 尺寸（DataBlock）而不是元素数。双 AIV 分工时各写一半行，偏移必须落在同一 NZ 矩阵的正确行位上。同一份数据被多个不同切法消费时直通可能不成立，先确认各消费点的行、列分块粒度一致，否则只让一个消费点吃 L1 先验证链路。

**验收用性能归因闭环。** 正确改法应看到 Vector 侧 mte3_time 下降（少一次 GM 写）、Cube 侧 mte2_time 下降（少一次 GM 读）、workspace 分区可回收；三项都没变，先怀疑编译选项没生效。判别卡故障与代码故障：同一张卡先跑基线，基线过而改动挂是代码问题；TsdOpen failed 或 507033 出现在设备打开阶段，是环境问题，停止改代码。

## 验证与边界

- UB 到 L1 搬运、跨核可见（AIV 写 AIC 读同一 L1）、kernel 层统一分配的最终形态为 950 参考实现实测（37/37 精度通过）；"两侧各自 InitBuffer 即冲突"经对照实验确证；AIC wait 改 PIPE_MTE1 必要性由探针阶梯的大幅收敛与数据改回 GM 装载的对照共同支撑。
- 每维超 128 元素须分段 Copy 的结论只验证到 128 上限附近（超限的 576 元素场景退化两段式待支持）；"AIV 侧多做一次 InitBuffer 即失败"的探针结论限定在探针基线形态，不能外推到最终合入形态。
- 容量预算数字（92KB/400KB 占用、GQA 够 MLA 不够）来自该参考实现的 shape，换算子逐 shape 重算。
- NZ 偏移公式在 fp16/bf16 下 C0 为 16；其他 dtype 时"行数恰好等于 DataBlock 数"的巧合不成立，单位须按 DataBlock 推。

## 来源与关联

- 来源：ub_to_l1_direct_cv_communication.md（`ops/ascendc/optimizations/ascendc_performance_strategy/fa_950/`），支持通路表、三条硬约束、同步三件套、NZ 布局契约与全部实测数字。
- MIX kernel 的 AIC/AIV 角色与核数配置见 [MIX kernel 角色与 block dim](../../debugging/runtime-faults/err-507046-mix-role-blockdim.md)。
- 纯 AIV kernel 里 UB 与 L1 之间直接 DataCopy 是非法指令、报 259，见 [纯 AIV 的 UB L1 DataCopy 非法](../../debugging/runtime-faults/err-507035-aiv-l1-datacopy.md)。
- Cube 与 Vector 交接流水的整体设计见 [Cube Vector 交接流水](../../optimization/pipeline/cube-vector-handoff-pipeline.md)。
