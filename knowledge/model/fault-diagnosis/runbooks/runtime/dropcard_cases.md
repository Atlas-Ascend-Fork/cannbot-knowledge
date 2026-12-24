---
type: Runbook
title: 掉卡官方诊断案例集
description: 收录 oam-tools 固定提交的五条 HIGH 置信度掉卡/挂死案例：DISP 模块硬件 RAS 不可纠正错误、maxpower 压测 SIOE 与 L2BUFFER FATAL、L1 子板故障致 HCCS link down、高频日志刷屏致 console soft lockup、device 硬件故障致 ECC 校验失败。按 RAS 码与日志特征匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.architecture]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-card-drop.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-24T08:02:00Z"
platforms: ["950", a3, a2]
aliases: [CASE-DROP-001, CASE-DROP-002, CASE-DROP-003, CASE-DROP-004, CASE-DROP-005, "81338002", "0x1421", "0x1505", E3005, link_down, soft lockup, ECC verification failed]
---

# 掉卡官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的掉卡/挂死案例，用于在同类告警出现时按 RAS 码与关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-DROP-001 | 压测中报 81338002 告警、Health Status Alarm | npu-smi health 81338002 + RAS 解析 DISP slave 端口 error response（UE） | DISP 模块硬件 RAS 不可纠正错误 |
| CASE-DROP-002 | maxpower 压测连续两级 FATAL | IMU RAS `Module[SIOE] 0x1421` 与 `Module[L2BUFFER] 0x1505` 集中同一 dieid | 内存/L2/HBM-SIOE 链路致命报错，根因待定位 |
| CASE-DROP-003 | 作业拉起 E3005、HCCL 初始化 error 4 | `TsdOpen failed: Device is disconnected` + HDLC link_down fatal + L1 端口先于 NPU down | L1 子板故障致 HCCS link down 与 Device OS panic |
| CASE-DROP-004 | UB 资源接口压测进程卡死 | `UBDEVSHM: area with size does not exist` 刷屏 13 万条 + console soft lockup | 高频接口海量 printk 拖垮 console 输出 |
| CASE-DROP-005 | 算子执行 ECC 校验失败、进程中断 | `VEC instruction error: ECC verification failed when the UB is read` 集中单一 device，压测复现同错 | device 硬件物理缺陷需返板 |

## 判读要点

### CASE-DROP-001 DISP 硬件 RAS

作业侧 HDC/HCCL 失败叠加 `Device is disconnected`/retain error 时，用 npu-smi health 与 RAS 解析定位模块（DISP/TSSUB）与错误类型（slave 端口 error response、不可纠正）；处置为隔离或更换故障板卡，复查 health 恢复后重跑压测。

### CASE-DROP-002 SIOE/L2BUFFER FATAL

两级 FATAL 集中同一 dieid 时先排除算子/软件逻辑，定界到链路可靠性；此类案例源文标注根因尚未定论，处置是继续压测复现并结合 register dump 分析，不能把"待定位"写成已定根因。

### CASE-DROP-003 L1 子板 link down

L1 端口 down 时间早于 NPU 侧告警时优先定界 L1 子板；BMC 日志确认 HDLC Fatal 后，处置为更换 L1 灵衢总线板并复测 E3005 消失。

### CASE-DROP-004 高频日志 soft lockup

soft lockup 的 pc 落在 console 输出函数且回溯到 ubdevshm 高频接口的 printk 时，卡死是日志刷屏所致而非硬件/调度缺陷；处置为对高频重复错误限频、去重或降级。

### CASE-DROP-005 ECC 校验失败

ECC 校验失败集中在单一 device、其他卡报 EOF 为传播表现时，ASCEND_DMI 对疑似设备压测复现同错是确诊物理缺陷的关键证据之一，还需结合健康检测结果（压测项检测失败）与 chip/core 重复性，必要时换 Device 对照，按 [AI Core Error 诊断](aicore.md) 的硬件候选判读纪律闭合后再确诊；处置为换卡留样返厂。

## 失效边界

- 案例根因与验证状态以来源案例原文为准（含"根因尚未定论"的案例如实保留待定状态）；现场型号与版本与案例不一致时按原文标记待核实。
- 个别案例来自 David 回片/早期平台环境，错误码与阈值需按现场核对。
- 案例匹配只按 RAS 码与日志特征比对；特征不吻合时回到 [掉卡诊断](dropcard.md) 的分层排查，不强行归类。

## 与相邻卡的分工

- [掉卡诊断](dropcard.md)：设备可见性、PCIe/RAS/ECC 与设备映射的分层排查。
- [AI Core Error 诊断](aicore.md)：ECC 类错误的算子侧证据链。
- [CANN 错误码规则](../../rulebooks/errcode.md)：E3005/EE9999 与内部码回溯纪律。
