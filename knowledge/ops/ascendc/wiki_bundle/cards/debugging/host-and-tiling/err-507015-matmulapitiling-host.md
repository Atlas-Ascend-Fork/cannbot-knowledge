---
title: host 侧 MatmulApiTiling 实测坑：transB 三处一致，workspace 不足报 507015
summary: host 侧为 Cube 算子生成 TCubeTiling 的实测约束：转置标志必须在 host SetBType、kernel SetTensorB、MatmulType 模板参数三处同值，不一致时 Cube 按错误布局读数、不报错、结果全错；SetBufferSpace 要查返回值；SetFixSplit 与 depthA1 有前置条件；custom-op 路径 workspace 不足时大 seq 同步超时 507015。
use_when:
  - "结果全错但不崩，检查发现 host 与 kernel 两侧的 transB 值不同"
  - "大 seq（4096 及以上）场景流同步超时报 507015，小 seq 正常"
  - "kernel 声明 KERNEL_TYPE_AIC_ONLY 后首 case 即 507015"
  - "SetBufferSpace 超配 L1 后拿到的 tiling 跑不出正确结果"
platforms: [a2]
exec_model: [cube]
scope: [host, kernel]
tags: [domain/compute-cube, domain/tiling, symptom/wrong-result, symptom/device-error, mechanism/workspace-reserved, mechanism/stale-artifact, api/MatmulApiTiling, api/SetBufferSpace, api/SetFixSplit, api/MatmulGetTmpBufSizeV2, api/REGIST_MATMUL_OBJ, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p117_matmul_api_tiling_host_recipe.md
---

# host 侧 MatmulApiTiling 实测坑：transB 三处一致，workspace 不足报 507015

## 适用条件

- 在 host tiling 里用 `MatmulApiTiling` 为 attention 类双 BMM 链（QK^T 与 PV）生成 TCubeTiling，kernel 侧经 `REGIST_MATMUL_OBJ` 消费的场景。
- 实测平台 a2（910B 类）：transB 三处不一致、SPLIT_CORE 宏冲突、workspace 不足三个坑在同一 attention 算子的多个并行实现中复现并修复。950 等其他平台未验证，容量常量按目标平台查。
- 覆盖实测踩到的坑与前置条件，Matmul 高阶 API 的常规用法不展开。

## 要点

**transB 三处一致。** host tiling 的 `SetBType(..., transB)`、kernel 的 `mm.SetTensorB(kGM, transB)`、`MatmulType<TPosition, CubeFormat, T, transB>` 模板参数必须同值。host 为 true、device 为 false 时 Cube 按错误布局读 B 矩阵，不报错、结果全错。bmm1 的 B 是 K 的转置，忘加 transpose 同样造成 shape 错位。

**C 的 position 与 kernel 模板参数一致。** host `SetCType` 的 TPosition 必须与 kernel 侧 MatmulType 的 C 模板参数严格一致：kernel 的 C 在 VECCALC（片内消费、不经 GM）时，host 必须 `SetCType(TPosition::VECCALC, ...)`；GM 与 VECCALC 混配报 507015 或静默出错。CType 用 DT_FLOAT。

**SetBufferSpace 查返回值。** 传入 (l1Size, l0cSize) 后检查返回值，失败则缩小 s1Base/s2Base 重试或返回错误码；不查返回值时超配 L1 会产出不可用的 tiling。L1、L0C 容量经 PlatformAscendCManager 的 `GetCoreMemSize` 实查，512KB/128KB 之类的兜底默认值只作降级用。

**SetFixSplit 与 depthA1 有前置条件。** SetFixSplit 仅在 d 属于 (64,128] 时启用，固定 shape 的 d 在范围外可豁免；depthA1 从 2 改 3 仅当 baseK 不小于 singleCoreK 且当前 depthA1 为 2，无条件改 3 会在 K 多轮循环场景读越界 A1。bmm1 与 bmm2 各自独立 `GetTiling`，共享一份 TCubeTiling 时 kernel 必挂。

**custom-op 路径 507015 的三个触发条件**（同一算子三个并行尝试全部复现）：

| 触发 | 处理 |
| --- | --- |
| 把 user workspace 参数设为 system workspace | 生成的 launch wrapper 已注入系统 workspace，kernel 内 `REGIST_MATMUL_OBJ(&pipe, GetSysWorkSpacePtr(), ...)` 直接用，不要再传 |
| 自定义 SPLIT_CORE_CUBE/SPLIT_CORE_VEC 宏配合 KERNEL_TYPE_AIC_ONLY | 宏触发 Matmul server/client 分裂路径，与 AIC-only 声明冲突，首 case 即 507015，删除宏 |
| workspace 不足 | 用 `MatmulGetTmpBufSizeV2(tiling, bufSize)` 计算、多 matmul 取 max 并留余量，实测 1MiB 起兜底；不足时大 seq（4096 及以上）同步超时 507015 |

**能跑的 .so 不等于能 rebuild 的源码。** 上述任一参数不一致时，旧构建产物仍可运行，重编译即崩；调通后把 build 产物连同源码一起归档再继续。

**TilingData 传递。** direct-launch 场景把 TCubeTiling 从 GM 拷到 local 时按 8 字节字传输加尾部字节补齐，逐字节 GM 事务会放大启动开销。

## 验证与边界

- transB 三处不一致、SPLIT_CORE 宏冲突、workspace 不足三个坑在 a2 平台同一算子的三个并行实现中全部复现并修复；SetFixSplit 的 d 范围与 depthA1 前置条件来自同批配方的约束复核。
- workspace 1MiB 兜底是实测经验值，非官方下限；L1/L0C 容量以 GetCoreMemSize 实查为准，兜底常量勿照抄到其他平台。
- 此处的 507015 是 workspace 或配置类冲突的同步超时表现，与 L0 事件窗口类的 507015 成因不同；先按上表核对配置，再查事件握手。
- host 与 device 参数一致的校验没有编译期报错，全靠三处对照；重构时三处一起改。

## 来源与关联

- 来源：p117_matmul_api_tiling_host_recipe.md（`contrib/ascendc/runbooks/performance/`），支持 transB 一致性、SetBufferSpace/SetFixSplit/depthA1 约束与 507015 三个触发条件。
- `REGIST_MATMUL_OBJ` 的调用位置契约见 [REGIST_MATMUL_OBJ 必须在 kernel 入口调用](../runtime-faults/regist-matmul-obj-entry-contract.md)。
- 事件窗口类的 507015 见 [批量 launch 随机 507015：事件握手不覆盖 DMA 窗口](../runtime-faults/err-507015-l0ab-event-conflict.md)。
- MatmulImpl 的开销与调优旋钮见 [MatmulImpl 的固定开销与调优旋钮](../../optimization/compute-efficiency/matmulimpl-overhead-tuning-knobs.md)。
