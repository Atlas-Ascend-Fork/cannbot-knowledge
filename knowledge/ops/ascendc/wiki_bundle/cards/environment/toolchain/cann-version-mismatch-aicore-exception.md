---
title: 编译期与运行时 CANN 版本不一致伪装成内核 bug：基线也失败先查环境
summary: a2 上旧 CANN 头库编译的 device .so 能加载能 launch，却在第一个 ReduceMax 处必然 aicore exception，未改动的基线内核同样复现。先固定源码、设备与输入，只切换编译与运行的 CANN 配套做归因，恢复后才定为环境问题；再统一编译、运行与 Python 侧的版本配套。
use_when:
  - aicore exception code 0x40、mte error 0x380300007d、loopend executed before loop, lcnt=0
  - 改版与未改动的 pristine 基线在首个 case 就一起报 507015、507014 或 507035
  - msprof 性能跑批全部 case 报 ERR 或 Could not load this library
  - 进程内张量用 npu:0，直连 npu:N 跑自定义 kernel 报 507035 或 507015
platforms: [a2]
exec_model: []
scope: [toolchain, host]
tags: [domain/env-toolchain, symptom/device-error, mechanism/vendor-shadowing, technique/ab-compare, technique/pin-path, api/ASCEND_HOME_PATH, api/ASCEND_RT_VISIBLE_DEVICES, error/507035, error/507015, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/f19_cann_version_mismatch_aicore_exception_910b2c.md
---

# 编译期与运行时 CANN 版本不一致伪装成内核 bug：基线也失败先查环境

## 适用条件

- a2（Ascend 910B 系列，实测型号 910B2C）。主场景：ASCEND_HOME_PATH 默认指向系统安装的旧版 CANN 8.5.1，而设备侧运行环境是 CANN 9.1，用旧版头文件与库编译出自定义 kernel。
- 补充判别形态来自同一平台上 BatchMatmul 与 FusionAttention 两条优化线的实测。
- 版本配套的排查顺序可推断迁移到其他版本组合，具体错误码语义未在其他 CANN 版本实测。

## 要点

**先认报错形态。** 用旧版头文件、库加 bisheng 编出的 device .so 能加载、能 launch，但在第一个 ReduceMax（softmax）处必然报：

```text
aicore exception code 0x40
mte error 0x380300007d
loopend executed before loop, lcnt=0
```

**基线同样复现是环境线索，归因还要做一步切换实验。** 未改动的基线内核同样复现是最强的环境信号；基线与改版也可能共享同一个内核缺陷或同一份构建缓存，所以归因依据是单变量切换：固定基线源码、设备与输入，只切换编译与运行所用的 CANN 配套，重新编译并重跑，同时用 ldd 和启动日志确认进程实际加载的库与预期一致。切换配套后恢复，才把原因定为环境。

**统一三个层面的配套。**

- `export ASCEND_HOME_PATH=<目标 CANN 安装根>`，不要把本机绝对路径写死到内核或脚本里。
- 把该安装的 bin 与 tools/profiler/bin 前置到 PATH，否则命中的旧版 msprof 会 dlopen 失败；LD_LIBRARY_PATH 加它的 lib64 与 runtime/lib64，避免运行库仍被旧版本遮蔽。
- Python 侧用与 CANN 配套的环境：CANN 9.1 配 torch 2.12 加 torch_npu 2.12。系统 python3 的旧版 torch 配新版 CANN 会出现符号与 ABI 问题。

**两个脚本的差别。** evaluate_ascendc.sh 自己 source 环境；msprof_profile_run.sh 不会，跑性能前不设 LD_LIBRARY_PATH 的表现是全部 case 报 ERR 或 Could not load this library。

**自建 launch 骨架的排查顺序，每步用未改动基线对照。** task type 与编译 arch（dav-c220-cube 只编 cube 指令集）→ device 映射（进程内张量一律 npu:0，物理卡号由 ASCEND_RT_VISIBLE_DEVICES 选择；直连 npu:N 报 507035、507015 时先查映射再看代码）→ sys-workspace（Matmul 高阶 API 缺 SetSysWorkspaceForce 的形态）→ 指针与越界。

**错配期的换个写法就正常要复核。** 本次 SetFlag/WaitFlag(EVENT_ID3) 手工事件写法曾被怀疑有问题，改用 TQue 只是绕过了那一次编译；换到配套的 9.1 后原写法正常，证明是环境误判而非写法缺陷。

## 验证与边界

- 实测：910B2C 上 8.5.1 编译加 9.1 运行的错配组合及其修复；两条优化线复测了基线复现的判别形态（首个 case 报 507015、507014、507035 且基线 wheel 同样复现）。
- 基线也失败是强信号但非充分条件，共享内核缺陷或共享构建缓存时同样成立，归因以切换实验为准。
- 机制层未追：为何恰在第一个 ReduceMax 处崩，0x40 与 0x380300007d 的含义来源未解释。
- 错误码语义与版本配套关系在其他 CANN 版本与芯片上未实测。

## 来源与关联

- 来源：f19_cann_version_mismatch_aicore_exception_910b2c.md（contrib/ascendc/optimizations/evolution_strategies/discovered/），支持报错形态、切换实验与三层面配套清单。
- 设备错误码的日志取证见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)；profiler 启动环境的另一类坑见 [msprof 在进程启动时绑定 NPU](profiler-binds-device-start.md)。
