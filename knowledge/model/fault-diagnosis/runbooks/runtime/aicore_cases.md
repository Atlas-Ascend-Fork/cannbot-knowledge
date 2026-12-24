---
type: Runbook
title: AI Core Error 官方诊断案例集
description: 收录 oam-tools 固定提交的五条 HIGH 置信度 AI Core Error 案例：MoeFinalizeRoutingV2Grad 缺 MTE3 与向量单元同步、QuantBatchMatMulV3 非法地址访问、SDMA 目的地址越界致 SMMU 页表失败、NLLLoss2d CheckShape 误用 storage_shape、TP/TP+CP 下 Tensor 与 DTensor 混用。按关键日志特征匹配同类问题，根因与处置方向以案例原文为准。
tags: [task.lookup, task.debugging, topic.architecture]
status: stable
sources:
  - resource: https://gitcode.com/cann/oam-tools/blob/dc94911e08b90f213c1e347d4b2a3bfa50693c67/skills/tool-fault-diagnosis/eval-skill/references/cases-aicore-error.md
    role: primary
created_at: "2026-12-23T06:41:00Z"
updated_at: "2026-12-24T08:02:00Z"
platforms: ["950", a3, a2]
aliases: [CASE-AIC-001, CASE-AIC-002, CASE-AIC-003, CASE-AIC-004, CASE-AIC-005, RAW hazard, MPU address access is invalid, transfer page error, storage_shape, DTensor, mssanitizer]
---

# AI Core Error 官方诊断案例集

本卡收录 oam-tools 故障诊断案例库中已转正（HIGH 置信度）的 AI Core Error 案例，用于在同类异常出现时按关键日志特征比对确认是否同一问题；候选案例（未补证）不参与匹配。案例正文含完整日志原文、排查路径与验证状态，本卡只保留判读所需的现象、首错特征、根因与处置方向。

## 案例索引

| 案例 | 现象 | 关键特征 | 根因方向 |
| --- | --- | --- | --- |
| CASE-AIC-001 | mssanitizer 检出 UB 上 RAW hazard | `PIPE_V Write` 与 `PIPE_MTE3 Read` 同址竞争，汇聚在 moe_finalize_routing_v2_grad_base.h | MTE3 与向量单元共享 UB 缺硬件事件同步 |
| CASE-AIC-002 | 融合算子执行失败、设备进入 ERROR 态 | `fault kernel_name=QuantBatchMatMulV3` + `The MPU address access is invalid` | 算子实现非法地址访问 |
| CASE-AIC-003 | SDMA 任务异常、Stream 同步 0x20b | `transfer page error, smmu return terminate` + dst_addr 超出 PyTorch 固定内存区间 | 目的地址越界致 SMMU 页表翻译失败 |
| CASE-AIC-004 | aclnnNLLLoss2d 参数检查失败 | `Shape of out tensor should be [1], but current is [[1` | CheckShape 误用 storage_shape 校验非连续输出 |
| CASE-AIC-005 | 分布式训练前向失败 | `npu_rms_norm got mixed torch.Tensor and DTensor` + c10d.send 缺分片策略 | TP/TP+CP 下融合算子未适配 DTensor |

## 判读要点

### CASE-AIC-001 RAW 同步缺失

mssanitizer 报告 `Potential RAW hazard` 且访问对汇聚到同一内核源文件时，聚焦算子内硬件流水线依赖而非外部内存或调度；修复是在 MTE3 与向量单元互访路径上补充事件同步，并以 mssanitizer 三类检查回归。

### CASE-AIC-002 非法地址访问

RUNTIME 明确打印 fault kernel_name 后，设备侧 `The MPU address access is invalid` 即可定界到算子访存非法；修复是地址计算、指针传递、张量边界与 tiling 校验，另由设备管理侧补充异常后的隔离与恢复机制。

### CASE-AIC-003 SDMA 地址越界

`transfer page error, smmu return terminate` 先定界 SMMU 翻译失败；追溯 SQE 地址来源（InitFixedFeatureMap 命中即框架申请）并计算 dst_addr+size 是否超出固定内存区间，避免误判 SDMA/SMMU 硬件故障。修复是核对框架固定内存申请大小与 offset 计算。

### CASE-AIC-004 CheckShape 误用

最早错误落在 aclnn 宿主侧 CheckShape 而非设备执行时，检查形状校验用的是 view_shape 还是 storage_shape：非连续输出在 reduction 非 none 时应按 view_shape 校验元素个数。

### CASE-AIC-005 DTensor 混用

堆栈终止在分布式算子分发处的类型检查（mixed torch.Tensor and DTensor）时，排查并行路径下融合算子的分布式张量适配；短期可关闭融合路径改用兼容实现，长期补齐 DTensor 传播与分片策略注册。本条案例发生于 torchtitan-npu（910B）DeepSeek-V4 训练，日志证据集中在 TP 与 TP+CP 路径（`npu_rms_norm` 混用、`c10d.send` 缺分片策略），同一问题的完整定位与修复方向见 [torchtitan-npu deepseek-v4-flash 开启 TP/TP+CP 报 DTensor 类型与分片策略错误的根因定位](../../../training/runbooks/runtime/dtensor_mixed_types_tp_tp_cp_failures.md)；来源正文标题与检索标签含 FSDP，但未提供 FSDP 场景证据，适用范围按证据收窄为 TP/TP+CP。

## 失效边界

- CASE-AIC-005 的芯片为 910B（框架 torchtitan-npu），不在 frontmatter `platforms`（950/a3/a2）声明范围内；判读方法可通用，结论外推到 950/a3/a2 需按现场框架版本核对。
- 案例根因与验证状态以来源案例原文为准；现场型号、版本与案例不一致时按原文标记待核实，不直接套用结论。
- 案例匹配只按关键日志特征比对；特征不吻合时回到 [AI Core Error 诊断](aicore.md) 的四证据链收敛，不强行归类。

## 与相邻卡的分工

- [AI Core Error 诊断](aicore.md)：嵌套错误字段、首错与四证据链方法。
- [msaicerr 使用手册](../../../../tools/concepts/msaicerr.md)：AI Core Error 材料分析与 Dump 解析工具。
- [CANN 错误码规则](../../rulebooks/errcode.md)：retCode 0x26/0x20b 与错误码体系。
