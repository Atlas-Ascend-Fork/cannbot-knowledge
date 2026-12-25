---
title: msprof 在进程启动时绑定 NPU：ASCEND_RT_VISIBLE_DEVICES 必须设在 profiler 启动环境
summary: 共享机器上 msprof 批量测性能时每条 case 都报 rtSetDevice 507033、进程却活着：profiler 在进程启动时已绑定物理设备 0，wrapper 进程内后设的 ASCEND_RT_VISIBLE_DEVICES 不起作用。把变量写进 msprof 自己的启动环境，并按每条 case 的输出判定成功。
use_when:
  - 批量测量每条 case 的输出日志都有 open device 0 failed, runtime result = 507033
  - npu-smi 显示目标卡空闲，报错却停在 device 0
  - 长跑数小时的测量任务进程一直活着，事后才发现整批数据无效
platforms: [310p, 950]
exec_model: []
scope: [toolchain]
tags: [domain/profiling, symptom/device-error, mechanism/launch-overhead, technique/ab-compare, technique/guard-check, api/ASCEND_RT_VISIBLE_DEVICES, tool/msprof, error/507033]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_557_a_profiler_launched_benchmark_binds_its_npu_at_r.md
---

# msprof 在进程启动时绑定 NPU：ASCEND_RT_VISIBLE_DEVICES 必须设在 profiler 启动环境

## 适用条件

- 通过 msprof 或注入式 profiler 启动 benchmark、验收跑批，尤其在与他人共享的机器上：性能命令与精度命令的环境设置不一致时高发。
- 实测在两个平台完成：Ascend310P3 加 CANN 9.1.0（两例批量验收跑批），Ascend950DT 加 CANN 9.1.0（只改变量生效时点的受控对照）。
- 绑定发生在进程启动时这一机制按上述两平台实测归纳；torch_npu.profiler 等其他注入式 profiler 推断同样适用，未逐个验证。

## 要点

**先认现象签名。** 批量测量每条 case 的输出日志都有 `open device 0 failed, runtime result = 507033`（或 rtSetDevice 507033, device retain error），而 `npu-smi` 显示的是目标卡空闲。此时要查的是谁占着设备 0，不是目标卡。共享机器上把这类失败解释成偶发或瞬态，是一个需要用设备 0 检查去驳斥的假设，不是结论。

**机制与修法。** msprof 注入的 profiler 在被测进程启动时初始化 runtime 并绑定物理卡；wrapper 脚本在进程内、即 init 之后才按 --device 参数设置 ASCEND_RT_VISIBLE_DEVICES 就已经晚了，profiler 早已附到物理设备 0。修法是把 ASCEND_RT_VISIBLE_DEVICES 写进 msprof 进程自己的启动环境，性能路径与精度路径同环境，finalize 检查的重跑也要覆盖。在 950DT 上以目标物理卡 3 做的三阶段对照：

| 阶段 | 启动 msprof 时 | 应用初始化后 | 实际绑定的物理卡 |
| --- | --- | --- | --- |
| 正常 | 3 | 3 | 3 |
| 注入错误配置 | 0 | 3 | 0 |
| 修复（外层恢复为 3） | 3 | 3 | 3 |

三次采集与导出均成功，按应用 PID 核对 op_summary 与 task_time，算子名、设备号、流与任务号一一对应，采集身份确认。

**进程活着不等于数据有效。** 曾有一例验收跑批 2.5 小时全部 case 快速失败（约 90 秒一条），父进程一直活着，只查进程存活的监督方式放行了整批无效测量。长跑测量必须按每条 case 的成功信号（输出日志的判定结果）检查，不能只看进程状态。

## 验证与边界

- 实测：310P 上两例批量验收，修复（把变量放进 msprof 子进程环境）后 10/10 出数；950DT 上只改变量生效时点的对照表如上，绑定随启动环境走。
- 设备 0 被其他租户占用是共享机器条件；独占机器上 wrapper 后设变量的写法可能碰巧可用，仍不构成正确做法。
- torch_npu.profiler 等其他注入式 profiler 未逐个验证，按机制推断适用。

## 来源与关联

- 来源：ol_557_a_profiler_launched_benchmark_binds_its_npu_at_r.md（ops/ascendc/runbooks/performance/），支持现象签名、绑定机制与两平台验证。
- aclrtSetDevice 507033 的容器成因（缺驱动库注入）见 [容器里 NPU 设备可见却初始化失败](container-device-init-failures.md)；CANN 版本错配时 msprof 的环境要求见 [编译期与运行时 CANN 版本不一致](cann-version-mismatch-aicore-exception.md)；测量口径见 [A/B 测量纪律](../../optimization/profiling/ab-measurement-discipline.md)。
