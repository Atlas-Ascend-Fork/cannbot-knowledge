---
title: 跨核 flag 三类陷阱：mode 选错、flagId 撞号、WaitFlag 默认 PIPE_S 静默竞速
summary: 手写 AIC↔AIV 握手时 mode 与 flagId 都没有安全默认：mode 0 请求的是跨 AI Core 同步，AIC↔AIV 用 mode 2；同一安装里有两个同名 SYNC_AIC_AIV_FLAG（框架 13、算子私有 9）。CrossCoreWaitFlag 的管道模板参数默认 PIPE_S，恰是记录中会竞速的选择，CrossCoreSetFlag 却没有默认。写 Wait 时显式给管道。
use_when:
  - 握手编译通过、launch 返回 0，aclrtSynchronizeStream 永不返回且全程无报错
  - 审查握手只读了 Set 的管道，Wait 写成不带管道实参的 CrossCoreWaitFlag<4>(flag)
  - 从某个算子的 tool.h 抄了 SYNC_AIC_AIV_FLAG 字面量，或自定义了同名常量
  - MIX kernel 里 GetBlockNum()==1，想据此删掉核间通知
platforms: [950]
exec_model: [cube]
scope: [cross-core, kernel]
tags: [domain/synchronization, symptom/hang, mechanism/deadlock, mechanism/pipe-dependency, api/CrossCoreSetFlag, api/CrossCoreWaitFlag, api/SYNC_AIC_AIV_FLAG]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/crosscorewaitflag_default_pipe_s_races.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/synchronization/cross_core_channels_and_reuse.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/handrolled_aic_aiv_handshake_arch_scoped_flag_and_mode.md
---

# 跨核 flag 三类陷阱：mode 选错、flagId 撞号、WaitFlag 默认 PIPE_S 静默竞速

## 适用条件

- 手写 AIC↔AIV（MIX）握手或审计核间 flag 协议的 kernel：mode、flagId、管道三个维度任一写错，表型都是 launch 返回 0、`aclrtSynchronizeStream` 永不返回的静默挂死，或编译干净却偶发竞速。
- mode 与 flagId 的实测在 Ascend950PR（957b）与 CANN 9.1.0 上完成；WaitFlag 默认管道的事实读自同一安装的 arch35 公开头文件（源码核对，无设备运行）。910_93 的 dav_c220 头带同名常量但未在该平台运行。
- 不覆盖核内 HardEvent 的账目配平（见关联卡片）；`SyncAll` 的参与约束另见关联卡片。

## 要点

**三类陷阱各有签名。**

| 写错什么 | 现象 | 判别 |
| --- | --- | --- |
| modeId | 静默挂死，launch rc=0 无报错 | mode 0 是跨 AI Core 同步，mode 1 是同一 AI Core 内 Vector 核间，mode 2 才是同一 AI Core 内 AIC↔AIV；拿 0 当默认等于请求另一种同步 |
| flagId | 同为静默挂死，换对 flag 才恢复 | 同一安装里同名常量可能有两个值；自定义同名常量会报 reference ambiguous，名字唯一时错值无任何信号 |
| 管道 | 编译干净、运行竞速或停滞 | Wait 的管道模板参数有默认值 PIPE_S，省略后调用点上看不出 |

**mode 与 flagId 实测。** Ascend950PR/957b（CANN 9.1.0）：`CrossCoreSetFlag<0, PIPE_FIX>(0)` 13 次全挂；`CrossCoreSetFlag<2, PIPE_FIX>(SYNC_AIC_AIV_FLAG)` 5/5 双侧逐位一致。CANN 自带 arch35 MIX matmul 两个方向都用 mode 2 且管道不同（一方向 PIPE_FIX、另一方向 PIPE_MTE3），与"AIC→AIV 与 AIV→AIC 方向不对称"的既有记录一致。取值方法：从同架构的已交付 vendor 算子抄 mode 与 flag，再确认 id 解析到框架常量而不是本地定义。

**flagId 按架构取值，名字还会重载。** 同一安装里两个 `SYNC_AIC_AIV_FLAG`：框架头（`dav_3510/kernel_operator_sync_impl.h`）为 13，算子私有（weight_quant_batch_matmul_v2 的 tool.h）为 9；用框架的。官方文档写 flagId 范围 0–10 且标注 A2 产品，与框架常量 13 矛盾，矛盾未裁决：不要为了凑文档范围去改一个实测能工作的 kernel。文档同时警告 `CrossCoreSetFlag` 与 Matmul 高阶 API 并用有 flag-id 冲突风险，手写路线与库路线不要混在一个 kernel 里。

**WaitFlag 的默认管道恰落在竞速选项上。** arch35 头文件里 `CrossCoreSetFlag` 无默认（必须写管道），`CrossCoreWaitFlag` 两个模板参数都有默认，省略时静默取 PIPE_S。PIPE_S 同时在向量侧与 Cube 侧的拆分集合里，等待在两侧都下发，既不报错也不会被丢弃。既有记录里 cube→vec 结果等待的管道选择中，PIPE_S 竞速、PIPE_MTE2 确定性停滞。规则：握手两侧的管道都显式写出，即使想用的值恰好等于默认；审计时 grep `CrossCoreWaitFlag<` 并检查模板实参个数，只读 Set 侧管道的审查顺序恰好会漏掉它。

**身份空间与计数容量。** HardEvent 用于核内流水交接，CrossCore flag 用于核间，二者的标识空间和作用域不能混用，核内 HardEvent 也不是跨核 mode 的可移植模板参数。无界 tile 编号直接当 flagId 可能因硬件截断与其他通道碰撞；高阶 Matmul、同步实现或嵌套组件占用哪些 id 要按实例与版本核对，单一文件搜索无命中不能证明整条调用链没有占用。计数语义的容量限制针对未消费通知的积压：只要每轮发布都被对应消费，总轮数可以超过容量数字，不能推出"循环必须少于 16 轮"这类限制；反之总 Set/Wait 次数相等也证明不了任意时刻不积压溢出。

**参与者与测量纪律。** MIX 即使 `GetBlockNum()==1` 仍可能含一个 AIC 与多个 AIV，不能只看逻辑 block 数删核间通知；分核分支、空工作核、尾轮都可能让对端失约。共享环境的 A5 机器上连只存常量的纯向量 kernel 都测出过 3 过 3 挂：环境基线约五成时单次运行不说明任何问题，对照必须包含一个能通过的臂，否则只是在比较失败。

## 验证与边界

- 实测（950PR/957b，CANN 9.1.0）：mode 0 全挂 0/13，mode 2 加框架 flag 5/5 双侧逐位一致；单消费者握手形态。
- 管道默认值与两侧拆分集合为源码核对（arch35 公开头文件），无设备运行；"PIPE_S 竞速、PIPE_MTE2 停滞"来自既有 KB 记录，非本来源实测。一份同步审计 guide 明确不把 950 上"无模板 Wait 与显式默认实参"的差异写成普遍不同的 C++ 语义，跨版本复用前先查实际声明。
- flag 范围 0–10 与框架常量 13 的矛盾未裁决；a2/a3 上的 mode 语义与 flag 取值未验证。
- 手写握手的其余维度（每消费者 flag、非对称管道、GM 可见性）与托管抽象的对照见关联卡片。

## 来源与关联

- 来源：handrolled_aic_aiv_handshake_arch_scoped_flag_and_mode.md（`ops/ascendc/runbooks/runtime/`），支持 mode 语义、flag 撞号与测量纪律。
- 来源：crosscorewaitflag_default_pipe_s_races.md（`ops/ascendc/runbooks/runtime/`），支持 WaitFlag 默认管道的源码事实与审计规则。
- 来源：cross_core_channels_and_reuse.md（`ops/ascendc/guides/synchronization/`），支持身份空间、计数容量与参与者边界的结论。
- 手写握手的完整子情形阶梯与托管抽象见 [MIX 下 pipe Reset 清全局事件池](err-507015-mix-cube-handshake.md)；SyncAll 的参与约束与批调度见 [SyncAll 全核栅障的参与约束](err-507035-syncall-deadlock.md)。
