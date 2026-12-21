---
type: Runbook
title: Ascend 950DT (dav-3510) 两类实测负收益/无差异陷阱与一类 L2 驱逐语义护栏：--cce-clone-function 离线无差异、64-AIV Stage-2 整版回退与小工作集 NOTALLOC_DROP 禁用守则
description: 总结 Ascend 950DT (dav-3510) 稀疏注意力调优时两类已记录的负收益或离线无差异案例（--cce-clone-function 产物逐位一致、I28 V35 64-AIV Stage-2 整版实测回退与 aiv_mte2 暴涨），以及一条基于硬件语义的 L2 护栏（名义 128MB L2 下 I28 小工作集禁用 NOTALLOC_DROP）。
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.memory
  - topic.programming_model.execution_unit.vector
status: draft
sources: []
created_at: '2026-11-29T10:15:00Z'
updated_at: '2026-12-01T06:50:00Z'
platforms:
  - '950'
---

# Ascend 950DT (dav-3510) 两类实测负收益/无差异陷阱与一类 L2 驱逐语义护栏：--cce-clone-function 离线无差异、64-AIV Stage-2 整版回退与小工作集 NOTALLOC_DROP 禁用守则

> **来源与复现边界（`draft`）**：记录均源自 `Ascend950DT_9582` / `CANN 9.2.0 B211` 团队校准与归档证据（纯文本定位符，不含私有链接）：`ascend950-roofline-calibration`（`b7982fe8` `I28 V31`、`41302ebd` `I28 V34`、`e04d2702` `I28 V35`）、`a5_operator_archive`（`88d7ba396e`）与 `I28 V32` 离线 Stage-1 ELF（`5ceb627b…`）。下文严格区分**离线编译无差异（陷阱 1）**、**实机整版回退（陷阱 2）**与**基于硬件缓存语义的离线设计护栏（护栏 3，未做实机 A/B 回归对照）**。

## 适用场景

- 在 `Ascend 950`（`DAV_3510`）上优化 `MIX_AIC_1_2` 暖 L2（工作集 `< 128 MiB`）注意力/归约内核时适用，具体包括三种决策：评估是否为核编译添加 `--cce-clone-function`（陷阱 1）、是否让多个 AIV 共享同一份小尺寸工作区读取（陷阱 2）、以及是否使用 `asc_load_l2_cache_mode::NOTALLOC_DROP` 缓存提示（护栏 3，本卡按**基于硬件缓存语义的离线设计护栏**记录，未做实机 A/B 回归对照）。
- **不适用**：超出 L2 容量的流式大张量单遍读取；该场景下的 L2 hint 取舍请改参考 `l2_cache_hint_dtype_conditional`，并以配对 ABBA 实测为准。

## 陷阱 1（离线编译无差异）：盲目添加 `--cce-clone-function` 期望改善 `dav-3510` 核序言代码生成

- **现象与实测证据**：在 `I28 GBSA` (`V32` vs `V31`, `CANN 9.2.0 B211`, `dav-3510`) 中为核编译开启 `--cce-clone-function` 后，Stage-1 离线编译产出的设备 ELF 与未开启版本 **SHA-256 逐位完全一致**（均为 `5ceb627bb552c15b0d003ed9886b70f7f3af0941ff95ae0b6d9957e06357e55b`），属于明确的离线编译无差异。
- **结论与动作**：在该工具链与目标架构下 `--cce-clone-function` 对内联后的核函数序言及 `.text` 无任何代码生成差异。凡涉及编译器选项尝试，必须在 Stage-1 零设备编译阶段先做 ELF SHA-256 与反汇编 diff 检查，ELF 一致时直接跳过上机测试。

## 陷阱 2（实机整版回退）：`I28 V35` 64-AIV Stage-2 共享小工作区（`wsMl`/`wsO`）整版实测回退与 `aiv_mte2` 暴涨

- **现象与实测证据**：在 `I28 GBSA` Stage-2 归约阶段，对比采用 64-AIV `D=96+96` 拆分与 `wsO`/`PrepW` 重叠的整版候选 `V35` 与已采纳基线 `V34`（`CANN 9.2.0 B211`, `Ascend950DT_9582`）：
  - `W1R2` 热 2 次均值从 `4.5725 µs` 回退至 `5.1090 µs`（**`+0.5365 µs`**）；
  - `W5R20` 热 20 次中位数从 `4.5660 µs` 回退至 `5.1165 µs`（**`+0.5505 µs`**）；
  - `W5R20` 各流水线中位数变化（`V34 -> V35`）：
    - `aiv_mte2_time`：`0.4160 -> 1.1465 µs`（**`2.76×`**，`+0.7305 µs`）；
    - `aic_fixpipe_time`：`3.0325 -> 3.3225 µs`（`+0.2900 µs`）；
    - `aic_mte2_time`：`2.4000 -> 2.6235 µs`（`+0.2235 µs`）；
    - `aiv_vec_time`：`0.6330 -> 0.7680 µs`（`+0.1350 µs`）。
- **归因与机制边界声明**：`V35` 相对 `V34` 为整版多改动打包对照（`controlled_single_variable=false`，同时包含 64-AIV `D=96+96` 拆分、`PIPE_MTE2 wsO`/`PIPE_V PrepW` 重叠与单写 LSE，单因素净贡献未独立消融），实机已作为 `NOT_ADOPTED` 负收益整版归档。其中将 `aiv_mte2` 暴涨 `2.76×` 与 `aic_fixpipe`/`aic_mte2` 同步劣化归因于“64-AIV 读取共享 `wsMl`/`wsO` 引发 L2 广播争用”属于**待验证机制解释（尚未经独立硬件 L2 计数器或单因素消融验证）**。
- **边界与反例**：本案例限定于 `I28` 这类多 AIV 读取同一份小尺寸共享工作区且向量计算占比较低的归约阶段。若各 AIV 读取互不相交的大块张量且向量计算占比高（`aiv_vec >> aiv_mte2`），扩展至 64 AIV 仍可能获得正向加速。

## 护栏 3（硬件语义设计防线，非实机 A/B 回归）：`Ascend950DT_9582` 名义 `128 MB` L2 下小工作集禁用 `asc_load_l2_cache_mode::NOTALLOC_DROP`

- **证据等级与范围声明（务必区分）**：本条为**基于硬件缓存语义设立的离线设计护栏（hardware-semantics design guard），而非实机 A/B 性能回归测量**；其中 `128 MB` 为该机型（`Ascend950DT_9582`）的名义 L2 容量与 `I28` 范围条件。在 `I28 GBSA` (`V24..V37`) 全程未在实机上开启 `NOTALLOC_DROP` 做负向 A/B 实测，而是直接在离线 Gate 1 用静态断言 `assert "NOTALLOC_DROP" not in kc` 将其拦截，始终保持 `NORMAL_LAST_VICTIM` / `NORMAL_FIRST_VICTIM`。该静态断言**只匹配这一种拼写**：写成枚举裸值 `6`、或经 `constexpr`/`#define`/`using` 别名引入时**照样放行**；要覆盖语义需同时核对数值与别名，或从编译产物反查实际 cache mode 字段。
- **与内置知识卡的边界区分**：内置策略卡 `l2_cache_hint_dtype_conditional` 证明在超大流式工作集（如 fp32 201 MB 读 + 67 MB 写，超过 L2 容量）下使用写旁路与条件化 L2 hint 可获益；内置 API 卡 `asc_load_l2_cache_mode` 明确定义了 `NOTALLOC_DROP = 6` 的硬件语义为“不启用 L2 Cache，若 L2 Cache 中已有同地址缓存会被直接丢弃”。
- **适用机制与正确做法**：当算子总工作集远小于该机型（`Ascend950DT_9582`）名义 `128 MB` L2 容量（例如 `I28 GBSA` 总工作集仅 `6.53 MB`，约占名义 `128 MB` L2 的 `5.1%`）且存在核间或跨调用复用时，按 `NOTALLOC_DROP = 6` 的丢弃语义会主动驱逐原本常驻 L2 的热点行。因此应先核算单次 launch 的输入/输出/工作区字节数相对目标机型名义 L2 容量的占比：
  - 工作集远小于名义 L2 容量且可常驻 L2 时，保持 `NORMAL_LAST_VICTIM` / `NORMAL_FIRST_VICTIM` 并设置离线防线禁止误引入 `NOTALLOC_DROP`；
  - 仅在流式大数据量（工作集接近或超过 L2 容量、明确发生写分配挤出热点输入）时，再参考 `l2_cache_hint_dtype_conditional` 通过配对 ABBA 实测评估 L2 cache hint。

**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`--cce-clone-function dav-3510 无效`、`64-AIV Stage-2 共享工作区回退 aiv_mte2 暴涨`、`NOTALLOC_DROP 小工作集 L2 驱逐护栏`
