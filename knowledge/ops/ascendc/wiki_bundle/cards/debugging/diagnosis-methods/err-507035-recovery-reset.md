---
title: 507035 与 507015 分级恢复与设备复位边界
summary: 507035/507015 后按四级止损：重启进程重建 NPU context，识别 ~547s aicpu 超时锁卡并切卡，遇 npu-smi 挂起或 D 状态进程停止重试，仅在独占物理卡且已导出黑匣子后由 root 复位芯片。
use_when:
  - 507035 或 507015 后同进程继续跑用例出现级联失败，需决定重启还是升级恢复
  - 批跑挂死或报 507015 后后续用例全红，怀疑触发 ~547s aicpu 超时锁卡
  - npu-smi info 挂起、超时或出现 D 状态进程，测试无法继续
  - 准备在宿主机执行 npu-smi set -t reset，需核对芯片编号、权限与复位前导出
platforms: [950, a3]
exec_model: []
scope: [host, toolchain]
tags: [domain/env-toolchain, domain/verification, symptom/device-error, symptom/hang, mechanism/async-fault-surfacing, mechanism/platform-capability, technique/probe, technique/guard-check, tool/plog, tool/acl, error/507035, error/507015]
status: stable
sources:
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/ops/ascendc/runbooks/compilation/direct_launch_requires_empty_task_queue_stream.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/ops/ascendc/runbooks/compilation/ol_189_507015_aicore_exception_npu_contention.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/ops/ascendc/runbooks/compilation/950_matmul_api.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/ops/ascendc/runbooks/compilation/aiv_only_tiling_getcorenumaic_mismatch.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/ops/ascendc/runbooks/validations/is_available_true_507033_probe.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/tools/concepts/msnpureport.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/tools/concepts/msnpureport_export_and_device_config.md
  - cannbot-knowledge@6a035adcf9a3873342cf7f3ad0e265f5a58f5ef3:knowledge/runtime/apis/device_management/aclrt_reset_device_force.md
---

# 507035 与 507015 分级恢复与设备复位边界

## 适用条件

- Ascend 950（`dav-3510`）或 A3 上算子报 `507035`、`507015`，或批跑出现挂起、`npu-smi` 超时、D 状态进程时，按风险从进程恢复升级到设备复位。
- 只给恢复与复位止损边界，不替代根因定位；先按 [隔离重跑分诊](err-507035-isolated-probe-triage.md) 与 [plog 分诊](../runtime-faults/err-507035-plog-triage.md) 收集证据。

## 要点

**L1 进程级恢复（首选）。** `507035`/`507015` 后先重启 Python/测试进程重建 NPU context，不在已 abort 的 context 续跑或把级联失败当新根因。`aclrtResetDeviceForce(deviceId)` 仅一次清空 Primary Context 保留引用并释放默认 Context/Stream，仍等待未完成任务，多线程共享设备禁单线程提前调用；它不替代进程重启，也不解除硬件/驱动锁死。

**L2 单卡 547s 中毒（wedge）与切卡。** 挂起或 `507015` 可自致设备约 `547s` 中毒（aicpu op-execute timeout），导致后续用例级联失败。每用例独立子进程加硬超时，遇卡死记 `WEDGED` 并跳过，不原地重试。`docker restart` 无法清除宿主机卡死 aicore，需切真正空闲的物理卡。

**L3 驱动级锁死止损。** `npu-smi info` 挂起/超时，或出现 D 状态进程且 `kill -9` 无效时，立即停止重试，保留日志，清理可终止进程，等待或申请宿主机运维介入；设备锁定期间勿反复重试，盲目 `npu-smi reset` 曾致驱动长时间无响应。

**L4 独占物理卡芯片级复位边界（最后手段）。** 仅当同时满足「物理卡独占 + 宿主机 root 权限 + 先完成必要 `msnpureport` 日志/黑匣子导出」时，才执行 `npu-smi set -t reset -i <id> -c <chip_id>`；禁共享卡盲目复位。`npu-smi set -t reset` 在 507033 节点缺失场景确认为 root-only 且恢复未验证。需核查/设置 TaskSchedule 自动复位时，业务退出后由 root 执行 `msnpureport config --get/--set --accelerator_recover`；`--accelerator_recover 0` 保留现场，需重启环境，重启后默认自动复位。

## 验证与边界

- 507035 后重启进程重建 NPU context 来自 Atlas A3 实测；507015 争用对照在 Atlas A3（`soc=Ascend910_9382`，CANN 9.0.0）验证，同来源扩展记录补充了 Ascend 950 联调观测到的 ~547s 自致锁卡、独立子进程硬超时、`WEDGED` 与 `docker restart` 不清宿主机卡死 aicore。
- 驱动级锁死、`npu-smi` 超时与 D 状态进程 `kill -9` 无效来自 950 上 507035 联调；`npu-smi set -t reset` root-only 来自 507033 节点缺失观测，该场景恢复未验证。`aclrtResetDeviceForce(deviceId)` 以 API 文档为准，不解除硬件/驱动锁死；`msnpureport` 执行前按目标驱动版本核对帮助输出并保留复位前现场。

## 来源与关联

- 来源：direct_launch_requires_empty_task_queue_stream.md（重启进程恢复 context）；ol_189_507015_aicore_exception_npu_contention.md（547s 中毒、独立子进程、WEDGED、docker restart）；950_matmul_api.md（npu-smi 挂起勿重试、reset 风险）；aiv_only_tiling_getcorenumaic_mismatch.md（驱动锁死、D 状态进程）；is_available_true_507033_probe.md（reset root-only、恢复未验证）；msnpureport.md、msnpureport_export_and_device_config.md（黑匣子导出、芯片复位、accelerator_recover）；aclrt_reset_device_force.md（Primary Context 边界）。
- 关联：[507035 与 507015 先判环境与隔离重跑](err-507035-isolated-probe-triage.md)、[507035 向量核异常 plog 分诊](../runtime-faults/err-507035-plog-triage.md)、[容器里 NPU 设备可见却初始化失败](../../environment/toolchain/container-device-init-failures.md)。
