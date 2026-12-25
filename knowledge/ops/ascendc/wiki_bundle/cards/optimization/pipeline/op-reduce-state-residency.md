---
title: "融合算子 Online Softmax UB 状态跨循环常驻与双缓冲流水优化"
summary: "在融合 Attention 等多轮 S2 循环归约场景中，将 softmaxMax/softmaxSum/softmaxExp 三个状态缓冲一次性分配常驻 UB 并以双缓冲轮询复用，消除每轮重复分配与串行等待。"
use_when:
  - "FlashAttention 或 SparseFlashAttention 等融合归约算子在 S2 外层循环内反复申请释放状态缓冲"
  - "仿真时间线显示 Vector 计算与 MTE3 状态写出之间存在频繁 PipeBarrier 串行气泡"
  - "需要评估融合归约状态缓冲的双缓冲深度 preLoadNum 与单核 UB 容量预算平衡"
platforms: [950]
exec_model: []
scope: [kernel]
tags: [domain/memory-layout, domain/synchronization, mechanism/double-buffer, mechanism/buffer-reuse, technique/keep-resident]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/wikis/optimization/references/reduce/templates/state_resident_design.md"
---

# 融合算子 Online Softmax UB 状态跨循环常驻与双缓冲流水优化

## 适用条件

适用于 Ascend 950（DAV_3510）上内嵌 online softmax 的融合 Attention 或多轮流式归约算子。本设计为跨循环状态管理与流水重叠的架构级参考；设备侧落地须严格遵循目标 SDK 支持的 C API 地址与事件同步原语，不可与高阶整算子抽象混用。

## 要点

1. **一次性分配常驻 UB，消除循环内管理开销**：naive 实现在每轮 S2 循环内部反复初始化与释放 `softmaxMax`、`softmaxSum`、`softmaxExp` 三个状态缓冲区，既引入额外标量管理开销与碎片，又迫使每轮插入粗粒度屏障。优化后在初始化阶段按 `SOFTMAX_TMP_BUFFER_SIZE * preLoadNum` 一次性分配连续 UB 空间并在整个循环生命周期内常驻，循环内零分配开销。
2. **双缓冲槽位轮询实现 Vector 与 MTE3 重叠**：按 `outIdx = loop % preLoadNum` 索引 ping/pong 两套状态槽位（单槽字节数等于 `row_length * sizeof(COMPUTE_T)`，例如 512 个 FP32 元素为 2048 字节）。当 `preLoadNum = 2` 时，三个状态双缓冲总计仅占 `3 * 2KB * 2 = 12KB` UB，即可让 Vector 流水计算第 `N` 轮的同时，MTE3 流水并行写出或回收另一槽位数据。
3. **细粒度事件配对替代全局屏障**：以 `V_MTE3`（Vector 完成计算允许 MTE3 读出或覆写）和 `MTE3_V`（MTE3 搬运完成允许 Vector 复写该槽位）成对控制槽位所有权，重点核对首两轮首次建槽无需等待回收、以及尾轮完整排空，防止跨迭代读写踩踏或挂死。
4. **缓冲深度 `preLoadNum` 选取准则**：UB 极端紧张仅求常驻不求重叠时取 1（6KB）；默认推荐取 2（12KB）获得 ping-pong 读写并行；仅在 S2 循环极长且实测确认 MTE3 成为核心瓶颈、同时 UB 充裕时才评估 3（18KB）或 4（24KB）。

## 验证与边界

应用前须先核算目标芯片单核剩余 UB 容量，确保状态常驻槽位不会挤压主计算 tile 导致搬运次数成倍上升。验证阶段须覆盖单轮、两轮、奇偶尾轮和短尾 shape 的同步配对静态审计与真机多轮精度复测，并通过 msprof/npusim 确认 Vector 与 MTE3 实际重叠区间增长而非单纯依赖理论估算。

## 来源与关联

- 来源文档：`state_resident_design.md`（https://gitcode.com/ascendc-agent/workbench/blob/1957a528696c71f2c77d4815426626722b2024f2/modules/wikis/optimization/references/reduce/templates/state_resident_design.md）。
- 归约算子合轴与分块路由设计见 [Reduction 归约算子合轴判定、AR/ARA 场景路由与分块参数对齐规则](../../design/tiling-principles/op-reduce-colsplit-routing.md)。
- 单核链式 UB 融合基础手法见 [单核流水 UB 内算子融合以消除中间结果 GM 往返搬运](../memory-and-cache/ub-fusion-intermediate-reuse.md)。
