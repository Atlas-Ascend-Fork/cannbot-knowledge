---
type: "Runbook"
title: 507014 归属：plog fault kernel 名判责
description: "间歇 aicore 超时先读 plog 的 fault kernel_name：eager TBE 核（te_*）在该进程内自研 kernel 尚未运行时才是平台翻转，自研核才查自己的同步；再拿历史 .so 做 A/B 对照。"
tags: [task.debugging, topic.architecture]
status: stable
sources: []
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 507014 归属：plog fault kernel 名判责

## 现象

在一次多算子并行的 310P 开发会话里，同一个算子（FlashAttentionBwd 纯 kernel 迁移）的测试反复出现 `aicore timeout`（错误码 507014），而且"时好时坏"：

- 第一次冒烟：用例 0 跑完、用例 1 挂，日志报 `rtDeviceSynchronizeWithTimeout execution failed, reason=aicore timeout`，plog 的 fault kernel 是 `op70_fabwd1_310p_1`（自研 k1）；
- 其后同一设备、同一套二进制，挂死又出现在**输入电池生成阶段**——那时自研 kernel 还没被 launch，plog 的 fault kernel 变成 `te_reducemaxd_c374fb29...__kernel0` 和 `te_transpose`（eager TBE 核）；
- 期间还有"金丝雀（纯 eager 小形状）通过、几分钟后同样操作又挂"的情况，说明是间歇的。

如果不加区分，很容易把这些 507014 全部当成"我的 kernel 有竞态"，把时间烧在错误的二分上。

## 适用场景

- 工程形态：kernel 直调 + 长 eager 输入生成（评测电池）的混合负载。
- API 路径：plog（`/root/ascend/log/debug/plog/plog-*.log`）、`npu-smi info`、历史构建产物 `.so` 的对拍运行。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002 / m200）+ CANN 9.1.0（驱动 26.2.rc1）。
- 适用粒度：platform_wide（所有 310P 上的"间歇 aicore 超时"归因）。
- 路线优先级：recommended_fastpath（先判责，再决定是否改 kernel）。
- 明确不适用/未验证场景：确定性挂死（每次同点必挂）不适用——那通常是配置/代码问题，不是平台翻转；未在其他平台验证。

## 根因

310P 上存在**间歇性的平台级 kernel 挂死**：同一份二进制、同一用例在几分钟内可能一次通过、一次超时；在该进程内自研 kernel 尚未运行的前提下，被挂死的可以是 eager TBE 核（`te_transpose`、`te_reducemaxd`）——这些核来自评测 harness 的输入生成与参考实现，与自研 kernel 无关。把这种挂死当成自研缺陷会误导排查。

判责的关键信息在 plog 的异常行里：`fault kernel_name=<name>`。自研 kernel 的名字是注册名（例如 `op70_fabwd1_310p_1`），eager 算子是 `te_<op>_<hash>__kernel0`。两者一眼可分。只有在 fault kernel 是自研核、且能在同配置上用历史 `.so` 稳定复现时，才回到自己的同步/事件纪律上查。

## 判别方法（探针）

**第 1 步：从 plog 取 fault kernel 名（自研 or eager）**

```bash
grep -iE "timeout|te_|fabwd|kernel.*json" /root/ascend/log/debug/plog/plog-<PID>_<ts>.log | head -6
```

原始观测（同一次会话里两个不同进程）：

```
[ERROR] RUNTIME(896172,python3):... [davinci_kernel_task.cc:1210]...[DFX_INFO]AI Core kernel execution failed, device_id=5, stream_id=22, report_stream_id=22, task_id=532, flip_num=0, fault kernel_name=te_reducemaxd_c374fb29a29318203c0713d4f64b40f757832e37f34f869a90797d74340aa199__kernel0, ...

[ERROR] RUNTIME(727601,python3):... [davinci_kernel_task.cc:1210]...[DFX_INFO]AI Core kernel execution failed, device_id=4, stream_id=0, report_stream_id=0, task_id=2508, flip_num=0, fault kernel_name=op70_fabwd1_310p_1, ...
```

前者是 eager 归约核（输入生成阶段），后者是自研 k1。

**第 2 步：对自研核做历史 `.so` 的 A/B 对拍**

用旧版本（例如 r1 的 `libascendc*.so`）在同一设备、同一配置上重复跑 4~5 次：

```
.OLD_SO_OK ['2.634e-02', '6.420e-02', '2.833e+00']
.OLD_SO_OK ['2.634e-02', '6.420e-02', '2.833e+00']
.OLD_SO_OK ['2.634e-02', '6.420e-02', '2.833e+00']
.OLD_SO_OK ['4.973e-02', '1.495e-01', '1.347e+00']
```

旧核 5/5 通过、新核同配置约 50% 挂 → 新代码引入（回到自己的同步纪律查）；旧核也挂 → 先按平台翻转处理（换设备/等自愈/重试）。

**第 3 步：新核自己的开关矩阵**

在 host 侧加环境开关（不给 kernel 加调试分支，避免改变 codegen），例如"跳过前导 kernel 的 launch"或"关掉某子段"，做 3~5 发的小矩阵，看挂死是否随开关消失。

## 设计决策

- 把"判责"放在"修代码"之前：间歇挂死的期望成本远高于一次 plog grep，先分清平台/自研可以避免整轮误工。
- 用 host 环境开关而不是 kernel 内调试分支做二分：本算子的源码形态对编译器调度敏感（历史上有"剥掉调试机制后 aicore 崩溃"的先例），kernel 内加分支会污染判据。
- 金丝雀（纯 eager 小形状）只作为"设备当前是否可跑"的粗筛，不作为"我的 kernel 正确"的证据——金丝雀通过后仍可能在下一步挂。

## 系统信息

- 平台：Ascend 310P3 × 6（device 0–5），CANN 9.1.0，驱动 26.2.rc1。
- plog 路径：`/root/ascend/log/debug/plog/plog-<PID>_<timestamp>.log`；异常同时会写 `extra-info/data-dump/`。
- 工程：`70_FlashAttentionBwd/`（`kernel/op70_fabwd.cpp`、`host/op70_host.cpp`、`tests/probe_feat.py`、`tests/smoke*.log`）。

## 验证信号

来源：op70 迁移会话中多次 507014 的判责过程。

- 同一会话两个进程的 plog 分别把 fault kernel 指为 `te_reducemaxd_...__kernel0`（输入生成阶段，自研 kernel 未运行）与 `op70_fabwd1_310p_1`（自研 k1）（来源平台：310p；证据等级：tool_observed）。
- 历史 r1 `.so` 在"新核约 50% 挂"的配置上连续 5 发 `OLD_SO_OK`（来源平台：310p；证据等级：tool_observed）。
- 据此把后续的 eager 核挂死判为平台翻转，未再为其修改 kernel；自研核的挂死最终定位到另一张卡（前导 kernel 的事件残留）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- "eager 核挂 = 平台问题"只在**该进程内自研 kernel 尚未运行**时成立；若 eager 与自研 kernel 在同一进程内交错，eager 挂死也可能是自研 kernel 残留状态导致（本例后来确实发现前导 kernel 的事件残留会影响后继 kernel，见 [level2_reducesum_internal_event_pair_residue_507014](level2_reducesum_internal_event_pair_residue_507014.md)），不能只看名字就下结论。
- 平台翻转是否可通过复位/自愈恢复、以及自愈的触发条件，未系统验证；只观察到"换设备/等待后恢复"。
- 未验证场景：确定性挂死、A2/A3 平台。
- 来源边界：plog 判责流程为本机 CANN 安装观察，未纳入可恢复来源。
- 未决项：把"fault kernel 名 + 旧 .so A/B + 开关矩阵"固化成脚本化的三步判责流程（当前是人工执行）。

## 坏实践

- 看到 507014 就改自己的同步：把多次平台翻转当成自研竞态，烧掉了多轮二分。
- 用"金丝雀通过"当作"设备健康"的充分条件：同一设备在几分钟后仍可能挂。
- 在 kernel 里加调试分支来二分挂死：改变 codegen 后判据失效（本算子的历史经验）。

## 误诊

- 一度根据"所有失败例都带 cap"认定 cap 路径必挂，随后 T4（完整 cap 配置）通过，证明是间歇性而非配置相关（agent_reported）。
- 一度把"新核同配置约 50% 挂、旧核 5/5 过"直接归因为"plain DMA 替换 Nd2Nz 引入竞态"，后续 bisect 排除了 Nd2Nz 回退与 validRows 回退，真正触发器是前导 kernel 的 launch（agent_reported）。
