---
type: Runbook
title: "a profiler-launched benchmark binds its NPU at runtime init, BEFORE any wrapper-level env var applies — export"
description: "msprof 启动的 benchmark 在进程启动时就绑定 NPU，wrapper 里后设 ASCEND_RT_VISIBLE_DEVICES 无效——要在 profiler 自己的启动环境里 export（曾因此浪费 2.5h 测垃圾数据） 手调通过、批量测试失败时，在两个应用进程内核对物理卡映射、实际加载的算子库和输入。使用 msprof 采集时，在启动前设置设备掩码。"
tags: [task.optimization, topic.compilation, topic.performance.analysis]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: "2026-12-03T04:22:45Z"
platforms: ["310p", "950"]
aliases: ["OL-557", "msprof 启动时绑定物理 NPU，如何核对算例进程和加载的算子库"]
---

# a profiler-launched benchmark binds its NPU at runtime init, BEFORE any wrapper-level env var applies — export

**OL-557** — **a profiler-launched benchmark binds its NPU at runtime init, BEFORE any wrapper-level env var applies — export `ASCEND_RT_VISIBLE_DEVICES` in the profiler's OWN launch env.** msprof's injected profiler attaches to physical device 0 if the profiled wrapper sets the var only post-init (from `--device`); on a shared box every case then fails `rtSetDevice 507033` while the process looks alive — liveness ≠ output-validity (W5 checked `ps`, not per-case success). Fix landed: `benchmark_acceptance.py` perf_env carries the var like the precision path. reduce_sum 310p 2026-08-17 (2.5 h of garbage perf measurement, 507033 in every app_output.log). backend=all.

<!-- applies_to_backend: all -->

`applies_to: soc=all (msprof / profiler-injected measurement harnesses); cann=all; bisheng=n/a; op_class=all`
`verified_on: soc=Ascend310P3; cann=9.1.0 (reduce_sum 310p benchmark-acceptance lane, 2026-08-17)`

## 适用场景

通过 msprof 或注入 profiler 启动算例，需核对进程启动时的物理卡映射。原错误日志来自 Ascend310P3。另在 Ascend950DT 上按应用 PID 和导出的真实任务核验物理设备，两次实测均使用 CANN 9.1.0。

**Principle**: msprof's injected profiler initialises the runtime when the profiled
process STARTS. A wrapper script that sets `ASCEND_RT_VISIBLE_DEVICES` from a `--device`
argument does so AFTER that init — the profiler daemon has already attached to PHYSICAL
device 0. On a shared box, if device 0 has another tenant, every case then fails
`rtSetDevice 507033 (device retain)` — and a harness that only checks process liveness
(`ps` shows the process; critic W5 verified the orphan was ALIVE, not that its cases
were SUCCEEDING) will march through the whole case set fast-failing (~90 s/case) for
hours, producing a full set of garbage measurements that look like a completed run.
Two rules: (a) export `ASCEND_RT_VISIBLE_DEVICES` in the msprof process's OWN
environment, never rely on the profiled wrapper to set it post-init; (b) liveness is
not output-validity — a long-running measurement job must be checked on per-case
success signals (app_output.log verdicts), not on the process being alive.

**Concrete anchor**: `benchmark_acceptance.py:595`（a5_ops 路径，未迁移） — the
landed fix: `perf_env["ASCEND_RT_VISIBLE_DEVICES"] = str(lane)`, mirroring what the
precision path already did; covers the finalize-gate re-run too.

**Evidence**: reduce_sum 310p (2026-08-17, first instance): acceptance perf path
silently measured garbage for 2.5 h — every case's app_output.log showed `open device
0 failed 507033` while the parent process looked alive; discovered only on output
audit, not by any liveness check.

**Evidence (2nd instance — and a misdiagnosis trap)**: sort 310p (2026-08-18,
benchmark-acceptance lane, cannbot-skills msprof path, same shared host): kw-1's
all-fail perf loop (`rtSetDevice device retain error 507033`) was first logged in the
failures ledger as "transient device state" after a later probe passed — the flap-with-
device-0-occupancy symptom makes the transient reading plausible. kw-3 root-caused it
to this rule: `_run_msprof_quick`/`_run_msprof_standard` launched msprof WITHOUT
`ASCEND_RT_VISIBLE_DEVICES` (the wrapper app set it only in-process); msprof's
collector then probed PHYSICAL device 0, held by another tenant. Fixed at the harness
layer (cannbot-skills commit 3d94e270): export the var into the msprof subprocess env
in both launch paths. Diagnostic signature: app log shows `open device 0 failed,
runtime result = 507033` while npu-smi shows the TARGET device free — check who holds
device 0, not the target device. Post-fix: 10/10 cases measured both sides (geomean
0.814×). Lesson-in-lesson: "transient" on a shared box is a hypothesis to refute with
the device-0 check, not a verdict.

同一用例手调通过、批量失败时，为两次运行各保留一条进程记录，把 PID、输入指纹、初始化前的可见设备、逻辑号对应的物理卡，以及进程实际映射的算子库指纹放在一起比较。物理卡不同时，在同一张健康卡上重跑原库。物理卡相同而库不同时，用批量入口加载手调时的库。若输入、物理卡和库都相同，且失配只在连续执行时出现，再检查前序用例和进程状态。[连续 ST 与独立运行的二分](../precision/st_continuous_run_fail_independent_repro_pass.md)

### 950DT 上怎样确认采到了目标卡

在 Ascend950DT、CANN 9.1.0 上，手调算例和 msprof 批量都运行同一个 FP16 算子。三个用例为单段带 bias、两段带 bias、两段无 bias。目标为物理卡 3，各进程均使用逻辑设备 0。只改变 `ASCEND_RT_VISIBLE_DEVICES` 生效的时点：

| 阶段 | 启动 msprof 时 | 应用初始化后 | ACL 查到的物理设备 | 三个设备任务导出的物理设备 |
| --- | --- | --- | ---: | ---: |
| 正常 | 3 | 3 | 3 | 3 |
| 注入错误配置 | 0 | 应用中改为 3 | 0 | 0 |
| 修复 | 在外层恢复为 3 | 3 | 3 | 3 |

修复时，把目标卡写入启动 msprof 的环境。三次采集和导出均成功。按应用 PID 核对 `op_summary` 与 `task_time`，三例的算子名称、设备号、流和任务号均能对应。同一动态库和输入在两张健康卡上的输出都与 CPU 参考逐位一致。这组结果确认采集身份；原 310P 用例的 507033 由其自身日志支持。

**Other instances (predicted)**: any msprof- or torch_npu.profiler-wrapped benchmark
on shared NPUs, any lane-allocated parallel run whose perf command differs from its
precision command in env setup, and any watchdog that supervises a measurement job by
process state alone.

**Cross-ref**: CLAUDE.md "Shared NPU — 性能测试前检查" (the shared-box pre-check this
env bug defeats), P9 in shared/ANTI_PRESSURE_PROTOCOLS.md (507033 is an infra signal —
here it was swallowed by a fast-failing loop instead of escalated). backend=all.


### 单独运行通过、批量运行失败时检查实际加载的库

在 950DT、CANN 9.1.0 上，同一线性算子分别由命令行和 pytest 启动。各进程通过 `aclrtGetDevice` 和 `aclrtGetPhyDevIdByLogicDevId` 获得逻辑设备与物理卡，在 `/proc/self/maps` 确认 .so 的实际路径和 inode，再核对文件散列、输入位型和 CPU 参考。批量入口的修复只涉及所选库的文件名。以下是测试中实际改回的一行。

```diff
-    default = 'wrong.so'
+    default = 'repaired.so'
```

四次进程都在同一张物理卡上。单独运行和正常批量的三个用例均正确。批量选错库时，单段及双段有偏置用例各错 240/256 个输出，无偏置用例始终正确；pytest 的数值断言失败，退出 1。改回已知正常的库后，pytest 的三个用例均正确，退出 0。直接启动的进程在完整回读后退出 137，进程收尾单独记账。这个受控对照将设备映射相同而制品不同的情况，与上节制品相同而映射改变的情况区分开。（来源平台：950；证据等级：tool_observed）

## 验证信号

单独运行和 pytest 批量运行分别核对了实际物理卡及进程映射的库。

- 在同一张卡上，仅让 pytest 选错算子库，两个带偏置样本各错 240/256 个 FP16。恢复正确库后错值归零，无偏置样本始终正确。（来源平台：Ascend950DT，CANN 9.1.0；证据等级：tool_observed）
