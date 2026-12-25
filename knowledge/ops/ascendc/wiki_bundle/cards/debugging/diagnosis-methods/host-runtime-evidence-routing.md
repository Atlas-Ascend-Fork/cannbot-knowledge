---
title: host runtime 故障排查：先固定最早失败与证据，再按返回码分流
summary: ACL/ACLNN 返回码异常时从同一轮运行中最早失败的调用查起，返回码只定检查方向不证明根因；在失败线程调其他接口前先保存 aclGetRecentErrMsg，并核对 err_msg_mode 收集范围；连续失败不能只留最后一个。Event 零超时返回 107000 不代表任务未完成，MemcpyAsync 成功返回的含义按 Host 内存分配族二分。
use_when:
  - "Event 已完成后 aclrtSynchronizeEventWithTimeout(ev, 0) 仍返回 107000"
  - "aclrtMemcpyAsync 传 malloc 内存竟然等复制完成才返回，与 Async 预期不符"
  - "同轮多个调用失败，后面清理成功的返回把最早失败盖掉了"
  - "aclnn 返回 561003 或 561112，怀疑算子包没有装对"
platforms: [a2, 950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/device-error, symptom/env-error, symptom/wrong-result, mechanism/async-fault-surfacing, api/aclGetRecentErrMsg, api/aclrtSynchronizeEventWithTimeout, api/aclrtCreateEventExWithFlag, api/aclrtMemcpyAsync, tool/plog, error/107000, error/561003]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/debugging/runtime/evidence_discipline_and_error_routing.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/debugging/runtime/runtime_topics_event_memcpy_lifecycle.md
---

# host runtime 故障排查：先固定最早失败与证据，再按返回码分流

## 适用条件

- ACL/ACLNN host 侧返回码异常、输出参数错误、Context/Stream/Event 时序可疑、Memcpy 容量或方向不符、异步完成读取异常、资源重复或提前释放、Kernel 包来源可疑的排查。证据表明最早失败属编译、AI Core、tiling、纯精度或多卡通信时，先转对应专项。
- 证据纪律与返回码分流是流程性结论；Event 与 MemcpyAsync 的实测条目来自 910B1（a2）加 CANN 9.0.0 的有限记录，不外推其他版本、芯片或全部创建方式。

## 要点

**先保存不会重现的证据。** 记录第一个非零返回值、API 名、线程、设备、Context、Stream、输入摘要与复现命令；在失败线程调用其他 ACL 接口之前读取并保存 `aclGetRecentErrMsg()`，后续调用会改变最近错误文本，重复读取不能替代保存。读取前先核对初始化配置的 `err_msg_mode` 收集范围：配置为进程级时，失败线程读到的文本可能属于别的线程，按范围关联日志再归因。只截取与本次进程、线程、设备、时间窗匹配的 plog，保留原始时间戳。同步接口暴露的设备错误要追溯到队列里最早的异步任务，同时保留同步点作为 host 观察位置。错误文本、错误码与日志互相矛盾时不任选其一作结论，记录冲突保持未定。

**连续失败不能只保留最后一个。** Event wait 先失败、随后的复制成功不能补偿失败的 wait；host 工作失败后的清理成功不能把函数返回改成成功。一处修改后首错消失、出现新数据错误时，保存前后证据并针对新失败重新归因。

**返回码分流（只定方向，不证明根因）。**

| 返回码 | 可确认的范围 | 下一步 |
| --- | --- | --- |
| 0 | 接口约定成功 | 继续查输出参数与完成边界，成功返回不等于任务完成 |
| 161001 | 必需指针参数为空 | 核对全部必填参数（描述对象、executor、workspace） |
| 161002 | 参数不满足约定 | 查 dtype、shape、format、属性范围与输入间推导 |
| 561003 | Kernel 查找失败 | 核对进程看到的算子包根、vendor 配置、算子名、dtype/format 与 SoC |
| 561107 | 算子包路径缺失 | 记录进程实际环境与初始化脚本来源，不临时拼接路径 |
| 561112 | 二进制 Kernel 库未加载 | 区分文件不存在、配置未指向、依赖无法解析、命中另一份包；重装不作第一步 |

修改后输出不变时，依次比较源码编译产物、部署产物与运行时命中证据；内容哈希相同只证明文件一致，不证明哪个被进程加载，没有命中证据时结论保持未定。

**Event 零超时与创建方式。** 910B1 加 CANN 9.0.0 实测：同一 Event 已完成后传 timeout=0 仍返回 107000，不能据此判断任务未完成；必须在截止时间内取得结果时用已确认的正超时并检查实际返回值。`aclrtCreateEventExWithFlag` 创建的 Event 不能用 aclrtQueryEvent、aclrtResetEvent，状态查询用 aclrtQueryEventStatus 加 aclrtEventRecordedStatus 具名常量；该 Event 首次 record 前可报告 COMPLETE，不证明计划提交的工作已完成。计时加跨流等待需要 ACL_EVENT_TIME_LINE 按位或 ACL_EVENT_SYNC（9.0 头文件值 8 与 1，组合值 9），仅 TIME_LINE 不能用于 StreamWaitEvent；等待成功不证明计时有效，实测仅等待消费流时耗时查询返回 107006，查询前先同步生产流或结束 Event。复用错轮读到旧数据时成对检查两件事：wait 是否成功、等待的 record 是否位于本轮生产之后。

**MemcpyAsync 返回边界按 Host 内存分配族二分。**

| Host 内存 | 成功返回的含义 | 消费数据前 |
| --- | --- | --- |
| aclrtMallocHost 等锁页内存 | 任务已提交，复制未完成 | 等执行复制的 Stream 完成再读或释放 |
| malloc 等非锁页内存 | 此复制任务完成后才返回 | 查返回值、完整输出与生产关系 |
| 分配来源不明 | 无判定依据 | 先查分配族，不同时套用前两种语义 |

目标是计算与复制重叠时，非锁页内存的完成返回不能证明获得了异步性能。EP 形态不支持 Host 到 Host 异步复制；RC 形态部分涉 Host 方向按 D2D 处理，须同时核对产品型号与运行形态。

**修复与清理纪律。** 提出可推翻的假设，做最小修改，同一补丁至少独立运行三次才报 PASS；不删除、反转、短路验证器或失败分支，不用 sleep 替代同步。部分初始化失败只清理创建成功、归当前代码负责且使用已结束的资源：输入成功输出失败时保存输出首错并回收自有资源；异步任务已提交后失败先取完成证据再释放，不按创建顺序倒序释放；释放本身失败时保留原始首错。工具函数内 Create/DestroyContext 后出现 107002 或调用者 Stream 失效，先恢复调用者原 Context。

## 验证与边界

- 返回码分流与证据纪律为排查流程归纳；107000、107006 与标志组合值为 910B1、CANN 9.0.0 的有限实测，复用语义限定 ExWithFlag，不能套用到 aclrtCreateEvent、CreateEventWithFlag。
- 非连续 Tensor 的最大访问位置按 `offset + sum((viewDims[i]-1) * stride[i])` 估算，仅适用非空、非负步长的普通 ND 视图；空 Tensor（任一维为 0）无元素访问，不走该式；结果是元素位置，判断字节容量还需乘元素大小。
- err_msg_mode 各档位的行为在实测前不外推；错误收集范围与线程归属的关联按初始化配置核对。

## 来源与关联

- 来源：evidence_discipline_and_error_routing.md（`ops/ascendc/debugging/runtime/`），支持证据纪律与返回码分流；runtime_topics_event_memcpy_lifecycle.md（同目录），支持 Event 零超时、MemcpyAsync 边界与资源生命周期条目。
- 设备侧故障从 plog 取现场见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
- 校验函数 bool 返回值被当错误码的相邻坑见 [校验函数的 bool 返回值被当成错误码](../host-and-tiling/err-161001-aclnn-bool-return.md)。
