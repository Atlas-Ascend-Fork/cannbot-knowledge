---
type: Optimization
title: Ascend 950DT 核参数热行争用优化：64x64B 分行 PARA_BASE POD 与关闭 DC_PRELOADI
description: 在 Ascend 950DT (dav-3510) MIX_AIC_1_2 96 核算子中，采用 64x64B=4096B 分行 PARA_BASE 参数结构、-mllvm -cce-aicore-dcpreload-args=false 与 aclrtLaunchKernelV2(schemMode=1)，缓解并降低已测配置下 96 核共读同一条 64B 参数缓存行引发的标量启动墙（整版观察）。
tags:
  - task.optimization
  - topic.implementation.kernel_launch
  - topic.programming_model.execution_unit.scalar
  - topic.programming_model.development_mode.hybrid_programming
  - topic.performance.analysis
status: draft
sources: []
created_at: '2026-11-29T10:15:00Z'
updated_at: '2026-11-29T10:44:00Z'
platforms:
  - '950'
cann_versions:
  - '9.2.0'
---

# Ascend 950DT 核参数热行争用优化：64x64B 分行 PARA_BASE POD 与关闭 DC_PRELOADI

> **来源与复现边界（`draft`）**：实测均源自 `Ascend950DT_9582` / `CANN 9.2.0` 团队校准与归档记录（纯文本定位符，不含私有链接）：`ascend950-roofline-calibration`（`93be3708` `I22 V21`、`b7982fe8` `I28 V31`、`f43a5702` `Row 11 V3`）与 `a5_operator_archive`（`88d7ba396e`）；所有性能对比均限于已测配置与整版打包观察。

## 问题现象与根因

在 Ascend 950DT (`Ascend950DT_9582`, `dav-3510`, 32 AIC + 64 AIV, 1650 MHz) 的 `MIX_AIC_1_2` 融合算子中，常规小尺寸 kernel 参数（数十至数百字节）全部落在同一条 64B `PARA_BASE` 缓存行上；同时编译器默认在核函数序言插入 `DC_PRELOADI` 预取指令，并且传统 tiling 方案往往让所有 96 核在启动阶段同时从同一块 GM tiling 缓冲区读元数据。当 32 个 AIC 与 64 个 AIV 在 launch 瞬间同时争抢同一条 64B `PARA_BASE` 行及共享 GM tiling 行时，会在已测配置下观测到 `1.8–4.5 µs` 级别的标量启动墙（`aiv_scalar_time` / `aic_scalar_time` 显著膨胀）。

在 Row 11 `MM`（`4096^3` INT8->BF16，独立诊断版 `diag_v2_scale_dep`，5/5 热调用）中，通过周期级 `GET_SYS_CNT` 与 `WAIT_FLAG_DEV.S` 夹逼实测，单核仅需 `0.288 µs` 实际向量与搬运工作的 AIV 却耗费了 `5.03–5.13 µs` 的标量时间，直接定位到 `1.874–3.986 µs` 的 AIV `PARA_BASE`/tiling 启动阻塞与 `2.536–4.551 µs`（均值 `3.463 µs`）的关键路径启动墙。

## 优化方案

1. **64x64B = 4,096 B 分行 `PARA_BASE` POD 布局**：
   - 将所有核共用的只读标量指针与紧凑 tiling 元数据复制展开为 `alignas(64) struct BankedArgs { Line lines[64]; }`（每行严格 `sizeof(Line) == 64`，总大小恰好 `4096 B`，落在 `dav-3510` 核参数区上限内）。
   - 行分配策略：
     - AIC 侧（32 核）：使用 `lines[GetBlockIdx() & 31]`，做到 **1 AIC / 64B 独立缓存行**，缓解核间共享行争用；
     - AIV 侧（64 核）：使用 `lines[32 + (GetBlockIdx() >> 1)]`（或按需映射到全部 64 行，做到 **1–2 AIV / 64B 缓存行**，而非 96 核挤在 1 条缓存行）。
   - 若算子包含 `TCubeTiling` 等小尺寸结构体，可将紧致字段直接装入每条 64B 行并在核内栈上就地解包，降低启动期共享 GM tiling 读取压力。
2. **关闭编译器默认 `DC_PRELOADI` 预取**：
   - 使用 `bisheng -xasc --npu-arch=dav-3510` 编译核函数时显式附加 `-mllvm -cce-aicore-dcpreload-args=false`，防止编译器在序言额外发射对 `PARA_BASE` 基址的集中预取指令。
3. **直调 `aclrtLaunchKernelV2(..., schemMode=1)` 下发 4,096 B 参数块**：
   - 宿主侧通过 `aclrtBinaryLoadFromData` + `aclrtBinaryGetFunction` + `aclrtLaunchKernelV2` 直接传递 4,096 B `BankedArgs` 缓冲，绕开封装层对大参数或额外 tiling H2D 拷贝的开销。

## Stage-1 静态反汇编检查项（上机前必过）

- 反汇编 AIC 与 AIV 序言，确认热路径 `DC_PRELOADI` 计数为 `0`。
- 确认每核地址计算呈现 `AND #31 -> SHLI #6 -> ADD PARA_BASE`（或对应 `>> 1 -> SHLI #6`）的直接偏移读取模式，**不存在**将整块 `4096 B` POD 拷贝到私有栈帧的逐字复制循环。
- 确认 `SAFE_ZERO_SPILL`（无标量/向量寄存器溢出）且 `AIV .text` 未越过指令缓存突变悬崖。

## 实测证据与归因边界

以下数据均在 `Ascend950DT_9582`（32 AIC / 64 AIV, 1650 MHz, `CANN 9.2.0 B201/B211`, `driver 25.1.rc5`）独享单卡上通过 `msprof --ai-core=on --task-time=l1` 实测获得。**注意：下列三个候选版本均为整版多改动打包交付（`controlled_single_variable=false`），未对单因素收益做独立消融，不可将全部端到端时间收益单独归因于 `PARA_BASE` 分行一项。** 特别说明：`I28 GBSA` 的对照 `V30b` 与候选 `V31` **均已开启 `4 KiB` banked args、`-mllvm -cce-aicore-dcpreload-args=false` 与 `schemMode=1`**，因此 `V30b -> V31` 反映的是**按核分行拷贝粒度调整（`64x64B` 每核分行）与打包改动（延迟读取 `sparseBlockCount`）在已测配置下的整版观察变化**，并非从“无分行/未关预取”到“开启该组合”的对比。

| 算子与形态 | 对照 -> 候选 | 端到端热均值变化 | 关键标量流水变化 | 打包包含的其他改动与对照说明（单因素未消融） |
|---|---|---|---|---|
| Row 11 `MM` (`4096^3` INT8->BF16, `W3R5` 双向配对) | Frozen `V2` -> `V3` | `pair001`: `172.0086 -> 168.9100 µs` (`−3.0986 µs`, `V3` 范围 `168.829–168.984 µs`, 极差 `0.155 µs`)；`pair002_reverse`: `171.8900 -> 167.3788 µs` (`−4.5112 µs`, `V3` 范围 `167.319–167.454 µs`, 极差 `0.135 µs`) | `aiv_scalar`: `5.275/5.157 -> 0.3856 µs`；`aiv_time`: `5.514/5.376 -> 0.632 µs`；`aic_scalar`: `86.574/86.505 -> 77.023/76.754 µs` | 栈上解包 `TCubeTiling`、轻量化 AIV scale 打包、延迟 `CrossCoreWaitFlag<2>(8)` 至首块 `MMAD.s8` 后 |
| `I22:K22 DSA` (`QS=1, KVS=8192, TopK=1024`, BF16, `W3R5`) | `V20` -> `V21` | `9.2906 -> 8.1324 µs` (`MBU 28.3980% -> 32.4423%`, 范围 `7.870–8.287 µs`, 极差 `0.417 µs`) | `aic_scalar`: `0.9380 -> 0.4478 µs`；`aiv_scalar`: `2.0856 -> 0.5960 µs` (`−71.4%`) | `HYBRID3KV 10/11/11` 展开与单次 Stage-4 栅栏 |
| `I28 GBSA` (稀疏注意力, `W1R2` / `W5R20`) | `V30b` -> `V31` | `W1R2`: `5.1390 -> 5.0140 µs` (`W5R20`: `4.9960 µs`) | `aic_scalar`: `1.1915 -> 0.8595 µs`；`aiv_scalar`: `0.3460 -> 0.2995 µs` | `V30b` 与 `V31` 均已启用 `4 KiB` banked args、`dcpreload-args=false` 与 `schemMode=1`；`V31` 反映 `64x64B` 每核分行粒度 + 延迟读取 `sparseBlockCount` 的整版观察变化 |

## 适用范围与反例边界

- **适用**：`Ascend 950DT (dav-3510)` 96 核 `MIX_AIC_1_2` 或高并发多核短时/微秒级/高 MFU 边界算子，实测 `aic_scalar_time` 或 `aiv_scalar_time` 存在明显启动尖峰，且核参数总尺寸可控制在 `4096 B` 以内；用于缓解并降低已测配置下的标量启动墙。
- **不适用 / 反例**：
  - 单核/极少核启动或毫秒级纯计算主导算子（`2–4 µs` 启动收益在总耗时中占比极小，且 4 KiB 宿主侧组装有一定固定开销）；
  - 必须经由不支持 4,096 B 自定义 POD 参数包的框架封装层下发、且无法改为 `aclrtLaunchKernelV2` 的路径；
  - 若编译器因未加 `const __gm__` / 按值传参导致将 `4096 B` POD 整块拷贝到核内私有栈，会反而引入严重栈拷贝回退，必须在 Stage-1 反汇编中拦截。
