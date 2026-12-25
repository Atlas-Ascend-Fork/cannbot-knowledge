---
title: 跨 launch 的 L0B 竞态：单跑精度通过不能证明无竞态
summary: MIX kernel 同一进程多次 launch 时间歇报 507015（L0B read/write conflict in the MTE），而单次 accuracy 通过；同一二进制还可能间歇静默污染。退出排空与事件 id 拆分都可能是无效修法。用同 case 重复 launch 统计 crash/corruption rate 作判据，自适应二分定位最小 chunk。
use_when:
  - 同一 case 一分钟前 PASS，现在大量 op_bound violations，max_abs 明显超容差
  - 退出补全排空、把共用的事件 id 拆到新 id，仍报 L0B conflict
  - 失败 chunk 对半拆到 1 仍能复现崩溃，与 chunk 大小无关
  - 单跑 accuracy 全过，quick-batch 多次 launch 后间歇整块崩溃
platforms: [a2, a3]
exec_model: [cube]
scope: [kernel, cross-core]
tags: [domain/verification, domain/synchronization, symptom/device-error, symptom/nondeterministic, symptom/precision-mismatch, mechanism/event-counting, technique/probe, technique/bisect, tool/plog, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x161.md
---

# 跨 launch 的 L0B 竞态：单跑精度通过不能证明无竞态

## 适用条件

- MIX（AIC 参与）kernel 在同一进程内多次 launch 的评测或联调：单 launch accuracy 口径通过，成批跑间歇崩溃或精度污染，报错固定为 507015（L0B read/write conflict in the MTE (same address)）。
- 来源素材未指明具体设备型号与 CANN 版本；同一错误族在 Ascend910B2C（CANN 9.1.0）上有实测记录，方法部分与平台无关。
- 不覆盖单次 launch 内的事件窗口问题（那次故障单跑也可能复现，见关联卡片），也不覆盖确定性数值错。

## 要点

**症状分层。** 同一内核、同一设备：单 launch 准（accuracy 口径），成批跑间歇整块崩溃；崩溃落在某个 chunk 的某个 case 上，与 chunk 大小无关，对半拆到 chunk=1 仍可能复现。更危险的是静默污染：同一二进制在某些 case 上约一半 launch 给出大量 op_bound violations（max_abs 明显超出容差），而一分钟前同一 case 还 PASS。崩溃至少报错，静默污染会以偶发精度失败的形式混进性能数据。

**单次全量精度通过不能作为无竞态的结论。** 交付检查至少要对最可疑的一两个 case 做“同一 case 重复多次 launch”的探针，统计 crash 与 corruption 两个比率；修复后的结论同样以重复 launch 探针加全量精度为准。

**常见但可能无效的修法。** 两类改动都可能没有改善：kernel 退出补全排空（MTE2_MTE1、M_MTE1、MTE1_MTE2、M_FIX、PIPE_ALL）；把与 L0B ping-pong 信用共用 id 的 FIX_M/M_FIX/MTE1_MTE2 拆到新 id。竞态不一定在“块退休排空”，也不一定是简单的事件 id 撞车。下一步应证明某组事件 id 在某一时刻确实空闲（覆盖运行时分支实际使用的 id），再拆 ping-pong 信用；静态 grep 看到的 id 占用可能少于实际路径。

**先复现归因再改内核。** 用未改动的种子二进制在同一进程内重复 launch，确认竞态是否本来就存在；记录失败 chunk 的边界与 case 编号，二分时保持 launch 次数与 repeats 不变。

**评测侧的自适应二分。** 把固定 chunk 循环换成自适应二分：先按较大 chunk 跑，失败的 chunk 对半拆（如 10 到 5 到 2 到 1），单 case 仍失败的如实记 failed_case。每 case 数值仍取 task_time.csv 的 Task_Duration 之和除以 repeats，时间口径不变。代价：干净套件耗时明显上升，带崩溃的窗口可能翻数倍；跨窗口 geomean 漂移可达数个百分比，只认同窗口同设备的 paired 比值。

## 验证与边界

- 症状分层与“单跑通过不算数”来自同一进程多次 launch 的案例归纳；来源为草案级，未附逐 case 数据包，设备型号与 CANN 版本未记录。
- “退出排空与 id 拆分可能无效”是负结果，该来源没有给出已验证的有效修法，具体根因未定位；引用时不要当成这两类修法普遍无效。
- chunk=1 仍复现说明与 chunk 大小无关，不排除与具体 case 数据相关；复现实验保持输入与 launch 序列一致。
- 507015 在 plog 里的解码形态与排查入口见关联卡片。

## 来源与关联

- 来源：disc_x161.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持症状分层、无效修法清单与评测方法。
- launch 内事件握手不覆盖 DMA 窗口的同类 507015 见 [L0A/L0B 事件窗口冲突](err-507015-l0ab-event-conflict.md)。
- 首 launch 读残留 UB 的静默污染见 [DataCopyPad 打包偏移与首 launch 残留](datacopypad-packing-first-garbage.md)。
- 失败集合漂移的签名分诊见 [同一 kernel 两次运行结果不同](nondeterminism-four-hazards.md)。
- plog 的打开方法与错误码检索见 [507035 向量核异常排查](err-507035-plog-triage.md)。
