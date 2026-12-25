---
title: 单文件多个 extern "C" __global__ kernel 只注册一个 binary，全部输出全零且无报错
summary: 910B2C 构建环境里把多个 extern "C" __global__ kernel 写进同一个 op_kernel/*.cpp 时，host stub 与 kernel 注册只保留一个，其余 kernel 的设备二进制未注册；构建退出码 0、无运行时报错，所有 kernel 连同原本可用的 vector kernel 一起输出全零。单文件只放一个 kernel，多 kernel 拆独立 .cpp 加共享头。
use_when:
  - Cube 流水线拆成多个 kernel 后全部输出全零，构建与运行日志找不到任何报错
  - 之前验证可用的 vector kernel 拆进多 kernel 文件后也开始输出全零
  - 重试多 kernel 方案前想先用两个 trivial kernel 验证注册是否正常
platforms: [a2]
exec_model: []
scope: [toolchain]
tags: [domain/build, domain/kernel-launch, symptom/wrong-result, mechanism/compile-support, technique/probe, api/KERNEL_TYPE_AIV_ONLY, api/aclrtMemcpy]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/failure_patterns/f2_multikernel_cube_registration_breaks.md
---

# 单文件多个 extern "C" __global__ kernel 只注册一个 binary，全部输出全零且无报错

## 适用条件

- 一个算子工程的 `op_kernel/*.cpp` 里写了超过一个 `extern "C" __global__` kernel（例如 Cube 流水线拆成 im2col、repack、GEMM、epilogue 多 kernel），构建与运行全程无报错但输出不对。
- 观测来自 910B2C（a2）上的单次演进实验（conv 与 matmul 类算子），该构建环境下判定为构建/toolchain 缺陷。其他平台与 CANN 版本的注册行为未验证，单文件多 kernel 是否同样失效要先跑最小探针。
- 不覆盖单文件单 kernel 的常规工程；"拆开之后仍全零"的伴随问题本卡只记录现象，根因未定。

## 要点

**判别信号。** 构建退出码 0、无编译错误、无运行时报错，所有 kernel（包括此前单独验证可用的 vector kernel）输出全零。这种"静默失败"与单个 kernel 逻辑错误的区别在于：连已验证的 kernel 一起失效，说明问题在注册层而不是计算层。机制是该环境下 host stub 与 kernel 注册在单文件多个 `extern "C" __global__` 时只保留一个，其余 kernel 的设备二进制未注册。

**最小探针。** 重试任何多 kernel 方案前，先写两个 trivial kernel 放同一文件，看第二个是否输出；再放进独立 `.cpp` 对比。探针能在分钟内区分"注册失效"与"计算写错"。

**处理。** 单文件只放一个 `extern "C" __global__` kernel；多 kernel 拆到独立 `*.cpp` 文件加共享头文件。拆开后仍全零时不要回头怀疑注册，按下面的伴随问题逐项排查。

**同一环境观察到的伴随阻塞（独立于注册问题）。**

| 现象 | 处置 |
| --- | --- |
| 拆成单文件单 kernel 后 AIV im2col 仍输出全零（对 byte-identical 的 Duplicate 加 DataCopyPad 原语） | 根因未定，先修注册问题再回头查 |
| 跨 kernel 的 AIV 到 AIC 数据交接后 AIC 读不到新数据 | host 侧 D2H `aclrtMemcpy` flush 或全局 barrier 保证 L2 可见性；RunOpApi 不排序 AIV/AIC 队列 |
| `KERNEL_TYPE_AIV_ONLY` 声明后设备挂死 | 改用 MIX 默认，避免该声明 |
| `__vector__` kernel 被 host stub 生成器静默跳过（不生成 aclrtlaunch 头文件） | 该构建环境不可用，换 `extern "C" __global__` 写法 |

## 验证与边界

- 全部结论来自 910B2C 上一次 Cube 流水线演进实验的失败记录（单次观测），回退恢复原始 vector kernel 后精度恢复全过；多 kernel 注册失效被归因为该构建环境的 toolchain 问题，未定位到具体构建环节。
- 单文件多 kernel 的注册边界（超过一个即失效，还是特定 kernel 组合才失效）未做变量隔离实验，最小探针是唯一可靠的预检手段。
- 伴随阻塞表里的各项没有逐项复现记录，换环境或版本后须重新验证。
- 该记录未给出可用的 CANN 版本号，复现时先确认工程与工具链形态一致。

## 来源与关联

- 来源：f2_multikernel_cube_registration_breaks.md（`contrib/ascendc/optimizations/evolution_strategies/failure_patterns/`），支持单文件多 kernel 只注册一个 binary 的现象、探针与伴随问题。
- tilingKey 与 kernel 入口的注册映射见 [aclnn 361001：tilingKey 到 funcEntry 的映射与逐 key 注册](../../debugging/host-and-tiling/err-361001-tilingkey-funcentry.md)；910B2C 上 Cube 化的其余平台陷阱见 [910B2C Cube 化的四个平台陷阱：MIX 双入口、跨 pipe 同步、TransDataTo5HD、fractal 序](../../migration/platform-capabilities/plat-a2-cube-traps.md)。
