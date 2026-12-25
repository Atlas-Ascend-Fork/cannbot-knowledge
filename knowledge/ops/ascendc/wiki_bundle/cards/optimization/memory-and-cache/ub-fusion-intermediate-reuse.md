---
title: "单核流水 UB 内算子融合以消除中间结果 GM 往返搬运"
summary: "当多个连续 Vector 计算步骤之间反复写回并重读 GM 导致 MTE2/MTE3 占比偏高时，在 UB 预算内将链式操作合并为单次片上接力窗口，直接消除中间 GM 往返搬运。"
use_when:
  - "仿真或真机 trace 中相邻两段 VECTOR 计算之间穿插了 MTE3 写回与 MTE2 重读，说明中间结果落地了 GM"
  - "msprof 指标显示 aiv_mte2_ratio 或 aiv_mte3_ratio 偏高但纯计算量并不大，访存往返主导耗时"
  - "算子由多步逐元素、激活或缩放操作串联构成，且每步之间通过 GM workspace 中转"
platforms: [a2, a3, 950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/memory-layout, domain/compute-vector, mechanism/bandwidth-bound, technique/keep-resident]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-01-ub-fusion.md"
---

# 单核流水 UB 内算子融合以消除中间结果 GM 往返搬运

## 适用条件

适用于 Ascend A2、A3 及 Ascend 950 上处于访存或 VEC-MTE 交错瓶颈的链式向量算子。实施前须通过硬件事实库核对目标芯片单核 UB 容量，并在启用双缓冲时按半容量核算单块融合窗口上限。

## 要点

1. **核心收益机理**：GM 访问延迟和带宽成本远高于片上 UB。将 N 步串联向量链路从“每步搬入 UB、计算、写回 GM”压缩为“入口 MTE2 搬入一次、片上 UB 连续接力完成全部计算、出口 MTE3 写回一次”，直接消去中间 `N - 1` 轮 MTE3 与 MTE2 往返指令，显著压低有效 HBM 流量。
2. **链式融合的递进优化阶梯**：
   - 第一阶（UB 驻留接力）：先将 `asc_mul` 接 `asc_add`、多段激活等相邻向量步骤合入同一片上 UB 分块窗口内执行，必要时复用生命周期不重叠的临时 UB 缓冲以放大单块处理规模；
   - 第二阶（指令级融合与寄存器驻留）：当中间结果已全部留在 UB 接力、不再落 GM，但 `aiv_vec_ratio` 仍居高不下时，本手法收益已耗尽，应进一步转向融合指令（如乘加融合）或在 Ascend 950 上改写为 RegBase 向量函数（VF）寄存器驻留链路，消除每步向量指令自身的 UB 读写中转。
3. **三条不可触碰的停止红线**：
   - 中间结果总占用必须放得进可用 UB（开 Double Buffer 时单槽容量减半），超预算时必须按 tile 缩小融合窗口或退回分段策略；
   - 若某中间张量在算子外部或后续不可融合阶段仍被复用，不能直接删除其 GM 写回；
   - 融合会重塑临时 buffer 的读写生命周期，必须重新核对跨流水事件通知与等待配对，防止消费者提前读到未写完的脏数据。

## 验证与边界

优化前后须使用 msprof 在同卡同输入口径下对比 `aiv_time`、MTE2/MTE3 搬运字节数与流水占比，确认指令数和 GM 流量按消除的中转次数同步下降，并完成完整精度回归（含边界与非对齐 shape）。若算子本身受限于纯标量调度或核间负载严重不均，单纯做单核 UB 融合收益有限。

## 来源与关联

- 来源文档：`vec-01-ub-fusion.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-01-ub-fusion.md）。
- 跨循环状态常驻与双缓冲排布见 [融合算子 Online Softmax UB 状态跨循环常驻与双缓冲流水优化](../pipeline/op-reduce-state-residency.md)。
