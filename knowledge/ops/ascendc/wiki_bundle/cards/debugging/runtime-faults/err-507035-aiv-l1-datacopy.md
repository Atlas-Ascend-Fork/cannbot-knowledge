---
title: 纯 AIV kernel 里 UB 与 L1 互拷 DataCopy 是非法指令：编译无告警，运行报 259
summary: 纯 AIV kernel 用 TBuf<TPosition::A1> 加通用 DataCopy 在 UB 与 L1 间搬运，编译零告警，第一条触及 L1 的 DataCopy 执行即触发 aivec 非法指令：errcode 259，流同步层 507035。950 上该硬件通路未以通用 DataCopy 的形式暴露给纯 AIV，改同步无效；L1 溢出改写在实测工具链上不可行，改为缩小 tile 或拆 launch。
use_when:
  - plog 出现 errcode:(259) errorStr: Illegal instruction, which is usually caused by unaligned UUB addresses
  - 流同步报 vector core exception、retCode=0x31，但编译与链接全程零告警
  - 崩溃点固定在第一条触及 L1 的 DataCopy，换成显式事件同步后原样复现
  - 想把 L1 当溢出缓冲缓解 UB 紧张
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, domain/memory-layout, symptom/device-error, symptom/crash, mechanism/platform-capability, technique/probe, api/DataCopy, api/TBuf, tool/plog, error/259, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/concepts/aiv_ub_l1_datacopy_unsupported.md
---

# 纯 AIV kernel 里 UB 与 L1 互拷 DataCopy 是非法指令：编译无告警，运行报 259

## 适用条件

- 纯 AIV kernel（`KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY)`，无 Cube、Mmad、Load2D）把 L1 当片上缓冲用：声明 `TBuf<TPosition::A1>`、`TPipe::InitBuffer` 分配，再用通用 `DataCopy(LocalTensor, LocalTensor)` 在 UB 与 L1 之间往返搬运。
- 实测环境：Ascend950PR（`-DSOC_VERSION=Ascend950PR_9589`）、CANN 9.0.0、bisheng clang 15.0.5（构建时间 2026-03-21），4KB 往返探针单次运行。其他 CANN 版本与后端未测，不得假设已修复或已暴露。
- 不覆盖 MIX kernel 里 AIC 侧的 L1 使用，也不覆盖 950 上 AIV 到 AIC 的 UB→L1 直通通路（见关联卡片）。

## 要点

**判别。** 编译期完全正常：`TBuf<TPosition::A1>` 声明、InitBuffer 分配、`DataCopy` 的 UB↔L1 重载都零告警通过并正常链接。运行期在第一条触及 L1 的 DataCopy 上崩，plog 报文原样如下：

```
EZ9999: ... there is an aivec error exception, core id is 0, error code = 259,
dump info: pc start: 0x120041000000, current: 0x12004100030c, ...
extend info: errcode:(259) errorStr: Illegal instruction, which is usually
caused by unaligned UUB addresses. subErrType: 0x4.
Kernel task happen error, retCode=0x31, [vector core exception].
```

errorStr 里的 unaligned UUB addresses 是 errcode 259 的通用文案，不代表指针真的没对齐：探针缓冲 4KB、按 4096B 对齐分配、搬运长度是 fp32 块的整数倍，对齐没有问题。判别依据是“崩在第一条 L1 DataCopy”加上编译零告警。

**排除同步原因。** 在 UB→L1 与 L1→UB 之间用显式 MTE3→MTE1 SetFlag/WaitFlag 替代 PipeBarrier 后，失败形态完全一致：错误码、subErrType 0x4 都不变，出错 PC 只因新增同步指令前移约 16B。同步不改变发射的指令码，问题在指令层：bisheng 为源或目的为 L1（A1）LocalTensor 的 DataCopy 发出的操作码，AIV 的标量/MTE 单元拒绝执行。

**机制与适用结论。** 351x 公开文档描述了硬件 UB↔L1 通路（MTE3 UB→L1、MTE1 L1→UB），TPosition 枚举也列有 A1，但在这份 CANN 9.0.0 工具链上，从纯 AIV 代码驱动该通路的用户接口要么不是通用 `DataCopy` 模板，要么被门控在带 Cube/AIC 上下文的 kernel 上，要么尚未暴露。探针无法区分这三种可能，对使用者的结论一致：这条写法在该工具链上不可用。

**处理。** 放弃用 L1 做 UB 溢出的改写方向，从这些轴上缓解 UB 紧张：缩小 tile；融合缓冲复用；中间量降精度存储（如 fp16 存储、fp32 计算）；把 kernel 拆成两次 launch，每趟 UB 占用减半。若 UB 翻倍级的收益确实关键，可向 CANN 确认 351x 是否存在未列入公开 API 文档的专用 UB↔L1 intrinsic（Copy、CopyUbufToL1 或 AIV 域的 LoadData 变体），方案不要押在这个答案上。

## 验证与边界

- 全部结论来自一次 4KB 往返（GM→UB→L1→UB→GM）探针的单次运行，共两轮迭代：第一轮两段拷贝间用 PipeBarrier，第二轮换显式 MTE3→MTE1 事件同步，失败形态一致。“编译器静默接受、运行期非法”对 UB→L1 与 L1→UB 两个方向都成立。
- 未测：CANN 9.1 及以后版本、950DT、MIX kernel 里同样写法是否合法。升级工具链后先用同款最小探针复测再下结论。
- 探针无法区分“接口不存在、被门控、未暴露”，不要据此推断 MIX 下通用 DataCopy UB↔L1 的合法性。
- 数据规模、dtype、对齐都排除过，失败与搬运量无关，第一条 L1 指令即触发。

## 来源与关联

- 来源：aiv_ub_l1_datacopy_unsupported.md（`ops/ascendc/concepts/`），判别信号、同步排除实验、机制推断与替代方向均出自该探针报告。
- UB 超容量的流式替代见 [数据超过 UB 容量时经 GM 分趟流式处理](../../implementation/memory-layout/exceed-ub-gm-streaming.md)。
- 950 上 AIV 到 AIC 的 UB→L1 直通通路与同步三件套见 [UB 到 L1 直通与同步](../../implementation/sync-and-pipeline/ub-l1-direct-cv.md)。
- 纯搬运 kernel 的 UB 内限制见 [纯搬运 kernel 需要 VEC 桥接](../../implementation/data-movement/pure-copy-vec-bridge.md)。
