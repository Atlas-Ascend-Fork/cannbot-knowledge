---
type: Optimization
title: Ascend 950DT MIX_AIC 量化 Matmul 延迟 CrossCoreWaitFlag 至首块 MMAD 后、首次 GetTensorC 前
description: 在 Ascend 950DT (dav-3510) MIX_AIC_1_2 per-channel 量化矩阵乘中，将等待 AIV 准备量化 scale 的 CrossCoreWaitFlag<2> 从 Tile 0 之前下沉到首次 mm.Iterate() 之后、首次 mm.GetTensorC() 之前，使 AIV scale 打包可与 Tile 0 的 MMAD.s8 流水重叠。
tags:
  - task.optimization
  - topic.implementation.synchronization
  - topic.implementation.pipeline
  - topic.programming_model.development_mode.hybrid_programming
  - topic.programming_model.execution_unit.cube
status: draft
sources: []
created_at: '2026-11-29T10:15:00Z'
updated_at: '2026-11-29T10:44:00Z'
platforms:
  - '950'
cann_versions:
  - '9.2.0'
---

# Ascend 950DT MIX_AIC 量化 Matmul 延迟 CrossCoreWaitFlag 至首块 MMAD 后、首次 GetTensorC 前

> **来源与复现边界（`draft`）**：实测均源自 `Ascend950DT_9582` / `CANN 9.2.0` 团队校准与评估记录（纯文本定位符，不含私有链接）：`ascend950-roofline-calibration`（`f43a5702` `Row 11 V3`）、`diag_v2_scale_dep/eval_diag_v2`（`5c90dc3c…`）与 `live_139_p5_r11_v3_20261129T0956Z`（`0c8ba02d…`）。

## 问题现象与根因

在 Ascend 950DT (`Ascend950DT_9582`, `dav-3510`) 的 `MIX_AIC_1_2` per-channel 量化矩阵乘（例如 `4096^3` INT8 x INT8 -> BF16，AIV 负责将输入 `scale` 预处理打包写入工作区 `qs`，AIC 执行 `Matmul` 并在 Fixpipe 写回阶段应用量化向量）中，常见实现会在 AIC 刚进入 Tile 0 循环之前立刻调用 `CrossCoreWaitFlag<2>(flagId)` 等待 AIV 完成 `qs` 打包。

然而从硬件数据依赖上看，`mm.Iterate()` 阶段仅执行 `MTE2 -> MTE1 -> MMAD.s8`，**完全不读取 `qs`**；真正首次消费 `qs` 的阶段是 Fixpipe 写回（`SetQuantVector` + `mm.GetTensorC()` 触发的 `MOV_OUT_TO_L1` 与 `MOV_L1_TO_FB`），该阶段距离 Tile 0 启动已有约 `19.86 µs` 的 `MMAD.s8` 计算窗口。把 `CrossCoreWaitFlag<2>` 放在 Tile 0 之前，会人为把 AIV 的启动与 scale 打包时间串行暴露到整个算子的关键路径前沿。

在 Row 11 `MM` 独立诊断实验（`diag_v2_scale_dep`，5/5 热调用）中，通过周期级夹逼实测确认：前置 `WAIT_FLAG_DEV.S #8` 导致最慢 AIC 在 Tile 0 启动前空等 `0.872–1.554 µs`（叠加上下游标量启动墙总计 `2.536–4.551 µs`，均值 `3.463 µs`）。

## 优化方案

将首次跨核等待从 Tile 0 初始化前下沉到首次 `mm.Iterate()` 之后、首次 `mm.GetTensorC()` 之前：

```cpp
bool scaleReady = false;
// 在 Tile 0 启动时不阻塞等待 AIV scale，直接发射 MTE2/MTE1/MMAD.s8
while (mm.Iterate()) {
    if (!scaleReady) {
        CrossCoreWaitFlag<2>(8);  // 紧邻首次 Fixpipe 消费 qs 之前等待
        scaleReady = true;
    }
    mm.GetTensorC(outTileGm);
}
```

### Stage-1 反汇编顺序验证

在 Row 11 `MM candidate_v3` 的链接后 `ET_EXEC` 设备镜像（`AIC.disassembly`）中必须确认如下指令次序：

1. 首块矩阵乘 `MMAD.s8` 先发射（例如 `0x1ee8`）；
2. `WAIT_FLAG_DEV.S #8` 位于首块 `MMAD.s8` 之后（例如 `0x226c`）；
3. 量化向量搬入与 Fixpipe 写回 `MOV_OUT_TO_L1.b32`（`0x2398`）及 `MOV_L1_TO_FB`（`0x25b8`）严格位于 `WAIT_FLAG_DEV.S #8` 之后。

按此指令次序，AIV 全流程耗时（`V3` 实测 `aiv_time` 约 `0.632 µs`）可与首块 `MMAD.s8`（约 `19.86 µs`）流水重叠；需要说明的是，留存证据未包含 `V3` 抵达 `WAIT_FLAG_DEV.S #8` 与信号可见的同次周期观测，因此下沉后的剩余等待时间保持未直接实测（不宣称零等待穿越）。

## 正确性前置条件（红线）

以下条件缺一不可，违反任意一条都会引发死锁或数值错误：

1. **标志号隔离**：AIC 侧编译定义 `#define ASCENDC_CUBE_ONLY`，且手动跨核信号 ID（例如 `#8`）必须避开 `Matmul` 模板内部使用的 `0..7` 同步标志范围。
2. **至少执行一次消费**：参与该跨核同步的每个 AIC 必须保证 `mm.Iterate()` 至少进入一次（即不能存在有效 tile 数为 0 的核心跳过 `CrossCoreWaitFlag<2>(8)`，否则会产生未配对的悬挂信号，进而影响后续同步或连续调用）。
3. **无前置 `qs` 消费**：`qs` 缓冲区只能在 `GetTensorC` / Fixpipe 阶段被读取；若算子在 `MMAD` 之前（如输入侧动态反量化）就需要读取 AIV 产出的缓冲区，则严禁应用本优化。

## 实测证据与归因边界

- **诊断隔离证据（`diag_v2_scale_dep`）**：在 `Ascend950DT_9582`（`CANN 9.2.0 B201`）上 5/5 热调用直接测出前置 `WAIT_FLAG_DEV.S #8` 阻塞 Tile 0 启动 `0.872–1.554 µs`（合并启动墙均值 `3.463 µs`）。
- **整版交付对比（`candidate_v3` vs 冻结 `V2`）**：双向配对 `W3R5` 实测：
  - `pair001 (V2 -> V3)`：`172.0086 -> 168.9100 µs`（`MFU 92.3727% -> 94.0672%`，`−3.0986 µs`，`V3` 范围 `168.829–168.984 µs`，极差 `0.155 µs`）；
  - `pair002_reverse (V3 -> V2)`：`171.8900 -> 167.3788 µs`（`MFU 92.4364% -> 94.9278%`，`−4.5112 µs`，`V3` 范围 `167.319–167.454 µs`，极差 `0.135 µs`）；
  - 精度 `16,777,216/16,777,216` 全通过，`repeat3_exact_stable = true`，BF16 输出与冻结 `V2` 逐位一致。
- **归因声明**：`candidate_v3` 为整版多改动打包验证（`controlled_single_variable=false`，同时包含 `64x64B` 分行 `PARA_BASE`、栈上解包 `TCubeTiling`、轻量化 AIV scale 打包与延迟 `CrossCoreWaitFlag<2>(8)`），单因素净收益未单独消融，且 `V3` 下沉后的剩余等待时间未做同次周期实测；但反汇编次序（`0x1ee8 -> 0x226c -> 0x2398 -> 0x25b8`）与 `diag_v2_scale_dep` 前置阻塞实测共同证实该同步已移至首次 `MMAD.s8` 之后、首次 Fixpipe 之前。
