---
type: Runbook
title: Engram Fetch 超时：异步报错、请求容量与配套版本隔离
description: 以公开 Fetch 超时案例说明如何从原始设备日志定位首个失败、构造不改变前反向时序的复现，并区分实际请求数、容量、拓扑与安装版本。
tags:
- task.debugging
- topic.data_movement
- topic.memory
status: stable
sources:
- resource: https://gitcode.com/cann/ops-transformer/issues/6178
  role: primary
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/override/deepseek_v4_1/engram/ascendc.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/torchtitan_npu/models/deepseek_v4_1/engram/core.py
- resource: cann-recipes-raw/torchtitan-npu/8a71d8940e877cc9f2e5f4b977b4f18d48539592/tests/unit_tests/models/deepseek_v4_1/test_engram.py
created_at: '2026-10-16T16:33:12Z'
updated_at: '2026-12-24T07:12:59Z'
platforms:
- '950'
---

# Engram Fetch 超时：异步报错、请求容量与配套版本隔离

## 触发条件与适用范围

Ascend 950 多卡 Host Engram 训练在 Fetch/FetchGrad 附近出现超时、设备错误或后续同步点失败时，先用独立查表请求排除模型配置和上层训练因素。本卡采用公开 [ops-transformer #6178](https://gitcode.com/cann/ops-transformer/issues/6178) 的原始观测和后续复测，不将未知原因归结为硬件故障。

## 先找最早的设备失败

案例中的 Python 栈在 FetchGrad 包装逻辑读取 `num_unique.item()` 时报告 `507035`，但设备日志更早已经出现前向 `EngramFetchTrainArch35::TimeoutCheck` 的 tag 4/5 超时，等待值为 `60000000 us`。

设备异步执行时，Python 从 Fetch 返回只说明提交已经返回；后续 `.item()`、D2H 或同步可能才暴露之前的失败。因此应同时记录最早的设备错误、时间/rank/算子标识和最终 Python 栈。不能仅凭栈位于 FetchGrad 就认定反向内核是根因。

## 复现必须保留原有时序

先将模型缩减为：初始化通信组 → 分配并注册 Host 表 → 生成合法行 ID → Fetch → FetchGrad → 结果检查。不要为了“排查同步”先在 Fetch 与 FetchGrad 之间插入全卡 barrier 或 D2H 数值检查；这些操作可能改变待复现的并发行为。

公开案例的最小输入为：

| 项目 | 取值 |
| --- | --- |
| 通信规模 | 单机 8 卡，一个 8-rank HCCL 组 |
| 每 rank Host 表 | pinned FP32，shape `[327680, 256]` |
| 表生命周期 | 注册一次，后续地址保持不变 |
| 行 ID | int32，固定随机输入，位于合法全局行范围 |
| 每 rank 实际 ID 数 | 12288 |
| `num_max_tokens_per_rank` | 12288 |
| 调用顺序 | Fetch 后直接 FetchGrad，再检查结果 |

完整复现脚本在 Issue 中。上述输入在当时环境的首轮前向失败，设备错误先于 Python 的后续检查点。这一案例证明独立 lookup 即可触发问题，但尚不能单靠它确定内核内部根因。

## 分清请求数与容量

`num_max_tokens_per_rank` 限制每 rank 每次 Fetch 的请求容量，不是 Engram 表的总行数，也不是训练总 token 数。当前实现传入展开后的行 ID，因此规划时应满足：

\[
\text{capacity}\ge B\times S_{local}\times\sum_{n\in\mathrm{orders}}H_n
\]

其中 `B` 为局部 microbatch 大小，`S_local` 为本次调用的局部序列长度，`H_n` 为第 n 阶的哈希头数。Flash 在 2、3、4 阶各用 8 头，每个 token 对一张表产生 24 个 ID。例如 `B = 1`、`S_local = 512` 时，本 rank 发起 12288 个请求。以实际传入的 `indices.numel()` 为准，单次请求数无需再乘层数、梯度累积次数或通信组规模。

接收端可能收到组内所有 rank 的请求，因此 `recv_local_entry` 按 `num_max_tokens_per_rank × rank_size` 预留行 ID，其中 `rank_size` 是查表通信组的 rank 数。核对五个元数据张量时参见[融合查表的编译接入边界](../../guides/engram/ascendc_compile_boundary.md)。

容量影响后端缓冲规划，盲目增大不是通用修复。建议在同一安装环境下分别改变实际请求数和容量：

| 实验 | 实际请求数 | 容量 | 所隔离的因素 |
| --- | ---: | ---: | --- |
| A | 12288 | 12288 | 小请求基线 |
| B | 12288 | 98304 | 容量规划变化 |
| C | 98304 | 98304 | 实际请求负载变化 |

这是诊断设计，不是已完成的三组结果。Issue 初次复现只完成了 A；此前短序列成功与长序列失败使用的包路径不同，不能据此推断故障阈值。

## 核对实际加载版本，而非仅看安装目录

记录进程使用的 CANN、算子包、Torch Extension、PyTorch/torch_npu 版本及模块/动态库来源；自编包还应记录源码 commit。完成 `.run` 和 wheel 构建不等于已安装，已安装也不等于当前进程加载了它。

同时记录通信组规模、Host 表注册方式和实际部署拓扑，按同一套输入做对照。目录名中的版本、相同芯片型号或“换卡后能跑”都不足以单独证明软件兼容或硬件根因。

## 本案例的闭环及其限制

Issue 后续使用 ops-transformer `df1d648ad137c24893e57d1061a387dc4b10fbfc` 编译并安装自定义算子包及完整 Torch Extension，重新运行相同 8 卡 A 组输入，连续两轮全部 rank 数值检查通过，且正常退出；Fetch 与 FetchGrad 间没有新增 barrier。

这证明配套组件更新后该复现已通过。由于算子包和扩展同时更新，不能把修复独占归因于某一个 PR，也不能推广为任意 weekly 包、所有请求大小或整网配置已验证。

如果独立复现仍失败，将最小输入、实际加载版本、首次设备错误、失败阶段和复现次数提交给算子团队；训练接入侧保留可重复的触发条件，不在缺乏证据时改写算子或强加全卡同步。
