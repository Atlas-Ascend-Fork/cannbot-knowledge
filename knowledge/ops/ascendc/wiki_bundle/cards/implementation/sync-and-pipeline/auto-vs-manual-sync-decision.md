---
title: 跨流水依赖先查三方覆盖：硬件保证、TQue 队列、cce-auto-sync 各管一段
summary: 核内哪些跨流水依赖不用手动同步，取决于三方分工：硬件只保证有限的流水组合，TPipe-TQue 在正确队列生命周期下覆盖 V 与 MTE 的 RAW/WAR，bisheng 编译器的 cce-auto-sync 只在满足接口约束时插入。核对数据依赖、流水、编程范式与目标架构后，任何一方都没覆盖的依赖必须手动补同步。
use_when:
  - 关掉 --cce-auto-sync 后 kernel 行为改变，或出现同步类错误
  - 静态 Tensor 写法里 MTE2 搬入后 V 直接读，没有走 EnQue/DeQue
  - 两条 MTE2 或 MTE3 搬运的目的地址重叠，结果没以后一次为准
  - 不确定哪些依赖是自动的，同步加少了挂死、加多了性能掉
platforms: [a2, a3, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/synchronization, mechanism/pipe-dependency, mechanism/event-counting, technique/explicit-sync, api/PipeBarrier, api/SetFlag, api/WaitFlag, api/TQueSync, api/AllocEventID, tool/bisheng]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/concepts/simd_auto_manual_synchronization.md
---

# 跨流水依赖先查三方覆盖：硬件保证、TQue 队列、cce-auto-sync 各管一段

## 适用条件

- Atlas A2/A3（NPU 架构 2201）与 Ascend 950（3510）的 SIMD 核内同步决策。三方覆盖表来自官方同步文档的固定提交，本卡没有跨软件版本实验、没有编译或真机复测，换 CANN 或 bisheng 版本先按原文核对接口约束。
- 不覆盖核间与任务间同步，不覆盖 SIMT 线程同步与 VF 内寄存器级同步，不把这些流水级保证推广到那两类场景。

## 要点

**三方各管一段，互相叠加而非互斥。** 判断一对访问是否需要手动同步时，三方都要核对，任何一层没覆盖到就要手动补。

| 责任方 | 可以依赖的保证 | 不能据此推断 |
| --- | --- | --- |
| 硬件 | 950 的 PIPE_V 到 PIPE_V；A2/A3 列出的掩码、搬运随路原子配置及 CTRL 相关 PIPE_S 接口 | 扩大到所有 Scalar 接口、所有架构或所有流水 |
| TPipe-TQue | 正确队列生命周期下，2201 AIV 的 V 与 MTE2/MTE3、MTE2 与 MTE3 的 RAW/WAR | 单流水同步；仅 AllocTensor 或仅用 TBuf 不等于队列同步 |
| bisheng（cce-auto-sync） | 满足接口约束时，AIV 中 PIPE_S 与 V/MTE2/MTE3 双向；2201 上还管 V 到 V | AIC/Cube 内任何自动同步；不兜底地址重叠的 DMA 依赖 |

| 依赖方向 | TPipe-TQue（2201 AIV） | cce-auto-sync | 决策 |
| --- | --- | --- | --- |
| V 到 V | 不覆盖同流水 | 2201 支持；3510 硬件保证 | 950 不用手动 V 屏障 |
| V 与 MTE2/MTE3 双向 | 支持 | 不覆盖 | 静态 Tensor 或未过队列的依赖需显式处理 |
| MTE2 与 MTE3 双向 | 支持 | 不覆盖 | 3510 的框架组合须另核对 |
| S 与 V/MTE2/MTE3 | 不覆盖 | AIV 中限定的 Scalar 接口 | 原始指针与未列入集合的接口不能省 |

**TQue 的生效条件是队列生命周期完整。** `EnQue/DeQue` 与 `AllocTensor/FreeTensor` 正确配对组织；缺少消费端 DeQue 时，即使 DataCopy 加 EnQue 也算不上建立了 MTE2 到 V 的顺序。静态 Tensor 编程不因使用 LocalTensor 获得队列同步。2201 AIC 的框架支持组合按源流水查表（PIPE_M 支持到 MTE1/MTE2/FIX 等），不能当 3510 的完整覆盖表用。

**cce-auto-sync 的生效条件有三条门槛。** 一是选项实际开着：异构编译直调、Kernel 直调与自定义算子工程默认开启 `--cce-auto-sync=on`，显式设 off 会全部失效，编译命令要核对；二是接口操作基础 Tensor（LocalTensor/GlobalTensor），原始指针和带 Layout 的扩展 Tensor 不在保证内；三是 PIPE_S 只覆盖明确列出的集合（`LocalTensor::GetValue/SetValue/operator()`、`GlobalTensor::GetValue/operator()`、GetReduceRepeatMaxMinSpr、GetReduceRepeatSumSpr、GetMrgSortResult）。950 的标量原子 AtomicAdd/Cas/Exch/Max/Min 不在该集合，与 MTE2/MTE3 有 GM 数据依赖时手动处理。

**必须手动补同步的典型场景。**

| 场景 | 动作 |
| --- | --- |
| 两条 MTE2 搬运 UB 目的地址重叠 | 两次搬运间加 `PipeBarrier<PIPE_MTE2>()` |
| 两条 MTE3 搬运 GM 目的地址重叠 | 两次搬运间加 `PipeBarrier<PIPE_MTE3>()` |
| 静态 Tensor 的 MTE2 到 V 或 V 到 MTE3 | 显式跨流水同步，不能指望编译器 |
| 原始指针标量访问与搬运有依赖 | 按实际流水手动同步 |
| Cube 中依赖未被合法队列组合管理 | 编译器不会补，用架构支持的显式同步 |
| 缓冲循环复用 | 同时查 RAW 与 WAR，只等搬入完成不够 |

**手动接口与事件管理。** 同流水用 `PipeBarrier<pipe>()`，不支持 PIPE_S，`PIPE_ALL` 会扩大范围拖慢性能。跨流水用 `SetFlag/WaitFlag` 或 `TQueSync`：事件名按源流水_目的流水解释，`MTE2_V` 表示 V 等 MTE2；SetFlag 不阻塞源流水，WaitFlag 才阻塞并消费标志。事件类型与 ID 必须一致成对，同事件同 ID 连续发未消费的 SetFlag 属于未定义行为，全流水屏障修复不了配对错误。TPipe-TQue 范式下事件 ID 用 `AllocEventID`/`FetchEventID` 获取；静态 Tensor 自管时用 0 到 5，6 和 7 为系统保留。Lock/Unlock 只有 950 支持，MutexID 须经 AllocMutexID 分配，不得嵌套相同 MutexID。

**检查编译器实际插入了什么。** 加 `--cce-auto-sync-log=<file>` 与 `-g`（直调工程经 ascendc_compile_options、算子工程经 add_ops_compile_options 传入），日志中 line before 表示紧接该源码行之前插入；再用 `-DCMAKE_ASC_RUN_MODE=sim` 的仿真构建查指令日志（如 core0.veccore0.instr_log.dump，解析示例仅 2201）。TPipe-TQue 没有独立同步日志，编译器日志没列的事件不代表框架没插入。

**950 的一个特例。** 950 的 `PipeBarrierImpl<PIPE_V>()` 不调用 pipe_barrier，是空操作；旧代码里保留它只为迁移兼容，新写的 950 代码不能把它当有效同步手段。

## 验证与边界

- 三方划分、覆盖表与生效条件绑定来源引用的官方文档固定提交，不表示所有 CANN 或编译器版本相同；复现或迁移时记录产品、架构、版本与选项，再核对该版本的接口约束。
- 本卡没有执行编译、仿真或真机实验，检查方法与对照思路来自来源文档的验证入口。
- 2201 的框架覆盖表不能推广到 3510；3510 上的框架组合须另行核对对应文档。
- 事件配对正确与功能通过都不足以单独证明同步充分；精度异常、结果不稳定或卡死是线索，还要排除越界、未初始化与事件错误。
- PipeBarrierImpl 空操作是具体 API 实现的结论，不能表述为 950 上所有 Vector 依赖都没有硬件同步。

## 来源与关联

- 来源：simd_auto_manual_synchronization.md（`ops/ascendc/concepts/`），支持三方划分、覆盖对照表、生效条件、手动场景与检查方法。
- 事件 id 池只有 8 个、超额静默挂死见 [事件 id 池耗尽](../../debugging/runtime-faults/event-id-pool-exhaustion-hang.md)。
- 950 上另一条"同步指令实际不同步"的边界见 [DataCacheCleanAndInvalid 不是 GM fence](../../debugging/runtime-faults/fake-sync-noop-barrier.md)。
- TBuf 流水缺同步的表现见 [TBuf 流水缺同步](../../debugging/runtime-faults/err-507015-tbuf-missing-sync.md)。
