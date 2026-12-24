---
type: Runbook
title: 掉卡诊断
description: 核对故障时设备可见性、PCIe/RAS/ECC、网络计数与设备映射，区分物理掉卡、设备 OS panic、PCIe 链路异常、已知机制候选和资源或权限问题，避免把心跳丢失直接归因到某个器件。
tags: [task.debugging, topic.architecture, topic.implementation.debugging]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/10d6f2e0695ba1444071a865fb7562fa7520b785/skills/tool-fault-diagnosis/eval-skill/references/card-drop-reference.md
    role: primary
created_at: "2026-12-19T08:35:00Z"
updated_at: "2026-12-19T08:35:00Z"
platforms: ["950", a3, a2]
aliases: [掉卡, device absent, EL0001, PCIe link down, heartbeat lost, Hard LOCKUP]
---

# 掉卡诊断

## 触发与材料

入口包括设备从系统不可见、进程无法访问设备、EL0001、PCIe link down、Hard LOCKUP、心跳丢失或设备健康告警。先记录预期设备集合、故障时实际可见性、时间来源和卡/槽位/逻辑 Device/芯片映射。

进程无法访问设备、查询权限或环境错误、设备有致命告警、设备从系统消失是不同状态；卡仍可查询但有致命告警时，按具体故障定义分析，不凭告警等级称物理掉卡。

| 材料 | 核对 |
| --- | --- |
| npu-smi 存档 | 设备列表、时间、来源与预期集合；不能用任意事后快照替代故障时状态 |
| EL0001 | 读具体设备不存在或异常详情，单码不定掉卡原因 |
| dmesg PCIe link down | 关联 BDF、槽位、时间和恢复；链路断开不直接证明芯片损坏 |
| event_id / ECC / RAS | 按型号版本解码，关联本次设备与时间，保留纠正、重试、恢复状态 |
| 0x800000 与 mte_biu_rdwr_resp | 按适用定义核对非法 GM 地址或跨设备访问超时 |
| DMI 结果 | 按实际版本、设备、检测项解释；单次 PASS 不排除故障 |
| msnpureport / core / KDump | 核对采集方式、型号、复位和时间范围 |

## 网络与链路字段

先核对端点、chip/port、协议、方向、队列、故障窗口和业务负载。端口闪断、超时代答、HCCS credit、RoCE PFC、chip-id/port-id、rp/lp 计数、drp_cnt、cur_pkt 等字段都只作为线索；缺定义、单位或版本时保留原值和解释限制，不能按字段名猜测阈值。

alloc 与 release 的差值可能是在途有效工作；peak 不能当作当前未释放量；计数存在不证明丢包、窝包或流控。代答、丢包或流控观测即使成立，也仍需追原因。

## 机制分诊

| 编号 | 方向 | 闭合证据 |
| --- | --- | --- |
| D001 | 固定设备反复不可见 | 设备映射、负载分配、关联 RAS/链路和受控对照 |
| D002 | PCIe 链路异常 | 对应 BDF/槽位的链路记录与可见性变化 |
| D003 | 灵衢超时代答 | 适用设备代答记录、端点路径与故障窗 |
| D004 | 端口闪断 | 具体端口链路事件、时间、业务影响和恢复 |
| D005 | 丢包或窝包 | 计数定义、时间增量、在途释放和无法推进证据 |
| D006 | RAS/ECC 与 AI Core 关联 | 正确解码事件、时间设备任务和因果链 |
| D007 | A3 跨设备访问或代答 | 适用型号网络记录、非法 GM 地址和生命周期候选 |

掉卡、Hard LOCKUP 或心跳丢失只是现象层。IMP/DISP 访问 UB 寄存器、PCIe L0 到 Recovery、multi_ecc_num、memory_multi_ecc_record 等低层签名必须继续绑定组件、版本、DFX/RAS 原文、设备和时间窗；未闭合只能保留候选。

管理面可见不否定设备 OS panic 或驱动未注册，也不等于物理掉卡。建议分别记录 card_present、device_os_panic、PCIe/RAS 和 known_issue 四层状态。

## 处置与验证

只有在已有硬件定位和产品处置规则支持时，才提出隔离、维护或换件建议；需要即时止损时说明依据和临时性质。检测命令、资源需求和恢复动作按适用版本核对。

机制成立与修复验证分开表述。实际换件、软件或网络修正后，原失败条件、任务结果和相关回归均有记录才限定已解决范围；失败、未执行或覆盖不足保留状态。

## 失效边界

- 本卡只分析已有快照、DFX、告警和验证记录，不现场查卡、复位、DMI 压测或换件。
- CE、UCE、retry 成功/失败和恢复动作不能合并为“未恢复数据损坏”。
- 告警物理地址与 panic 虚拟栈地址属于不同空间，须有匹配映射和故障访问才能定位对象。
- SMMU/CMDQ、资源耗尽、驱动注册失败和芯片缺陷是不同候选，不能因心跳丢失互相替代。

## 与相邻卡的分工

- [AI Core Error 诊断](aicore.md)：RAS/ECC 与 AI Core 异常的因果关联。
- [CANN 错误码规则](../../rulebooks/errcode.md)：EL0001 与设备状态错误入口。
- [msnpureport 设备维测手册](../../../../tools/concepts/msnpureport.md)：故障时维测材料导出与配置恢复。
