---
title: 507035 与 507015 故障先判环境与隔离重跑：探针、争用与连带分诊
summary: 算子上板报 507035、507015 或 507014 时，host 错误码无法区分内核缺陷、NPU 争用还是前序崩溃连带。先查 npu-smi AICore 争用、在同卡跑只读已知算子探针、并对失败用例独立进程单测隔离重跑，确认属确定性内核缺陷后再读 plog 二分。
use_when:
  - 新编译 kernel 首批用例即报 507035 或 507015，拿不准是卡状态异常还是代码越界
  - 共享开发机跑出 507015 aicore exception 且 plog 带 fixp_error，怀疑多任务争用
  - 批量测试偶发流同步失败且紧邻用例精度严重错乱，需区分状态连带与真实缺陷
  - 查 507035 或 507015 首屏命中大量细分卡，需要先确定环境隔离与 plog 分诊入口
platforms: [950, a3]
exec_model: []
scope: [host, kernel, toolchain]
tags: [domain/verification, domain/env-toolchain, symptom/device-error, symptom/nondeterministic, mechanism/async-fault-surfacing, mechanism/platform-capability, technique/probe, technique/bisect, tool/plog, error/507035, error/507015, error/507014]
status: stable
sources:
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/ol_274_507035_vendor_op_probe_before_infra.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/compilation/ol_189_507015_aicore_exception_npu_contention.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/validations/st_batch_507014_isolated_rerun_triage.md
  - cannbot-knowledge@611841e9cff62e001068558c924487807b4e8cfa:knowledge/ops/ascendc/runbooks/runtime/kernel_runtime_fault_plog_first_triage.md
---

# 507035 与 507015 故障先判环境与隔离重跑：探针、争用与连带分诊

## 适用条件

- Ascend 950（`dav-3510`）或 A3 上自定义算子在流同步阶段报 `507035`、`507015` 或 `507014`，需先区分硬件/共享卡争用/状态连带与确定性内核缺陷。
- 不替代内核根因定位：一旦同设备探针通过且隔离重跑稳定复现，须立即转 [507035/507015 plog 位图与二分分诊](../runtime-faults/err-507035-plog-triage.md) 提取 `Bit map is`、`errorStr`、`errcode` 并二分。

## 要点

**第一步：查共享卡争用。** `507015 aicore exception`（尤其 plog 含 `fixp_error`、`retCode=0x26`、`subErrType:4`）在主机多任务争用与内核地址越界下的报文特征完全一致，改代码前先查 AICore 占用：

```bash
npu-smi info | grep -E "AICore|Memory-Usage|Process"
```

AICore 占用 >50% 即存在争用嫌疑，>100% 过载为首要嫌疑，应等待空闲或切独占空闲卡复测，避免在争用卡上误追内存越界。

**第二步：同设备跑只读已知算子探针，定界卡状态与内核。** 在同一 `device_id` 上用官方算子做最小计算与同步，不加载自定义 kernel：

```bash
python3 -c "import torch, torch_npu, torch.nn.functional as F
torch.npu.set_device(0)
x = torch.randn(16, 16, device='npu')
y = F.gelu(x).sum(); torch.npu.synchronize()
print('VENDOR_PROBE_OK', float(y))"
```

- 探针通过：设备计算通路健康，故障在自定义算子侧，进入第三步与 plog 分诊。
- 探针失败或报 `507033`：属环境或卡状态异常，停止改 kernel；先查容器设备挂载与 [容器 NPU 初始化失败排查](../../environment/toolchain/container-device-init-failures.md)，恢复与复位边界见 [507035 与 507015 分级恢复与设备复位边界](err-507035-recovery-reset.md)，禁在共享卡盲目复位。

**第三步：批跑失败按错分类并单测隔离重跑，排除状态连带。** 批量测试若出现 `507035`/`507015`/`507014` 且紧随其后的用例数值严重错乱，先核查相邻性，将失败用例提取为最小集、按独立进程（独立 `aclInit`/`SetDevice`/`Stream`）重跑：

- 独立进程重跑全过且误差达标：判为运行时偶发或前序流同步失败的状态连带，归档首跑与重跑日志，不误改算法。
- 独立进程重跑仍稳现 `507035`/`507015`：确认为确定性缺陷，立即转 [507035 向量核异常 plog 分诊](../runtime-faults/err-507035-plog-triage.md)，先读 plog 的 `Bit map is`、`errorStr` 与 `errcode`，再按单 tiling 路径与跳层二分缩小到最小触发单元。

## 验证与边界

- 同设备只读探针在 Ascend 950（CANN 9.0.0）定界了 `507035` 为 fp32 UB 越界；`npu-smi` 争用判别在 Atlas A3（`soc=Ascend910_9382`，CANN 9.0.0）实测验证；`507014` 批跑状态连带隔离重跑在 Ascend 950（CANN 9.1.0）实测验证。
- 本卡只覆盖环境/连带定界与分诊入口，不展开具体驱动复位命令；分级恢复与复位边界见 [507035 与 507015 分级恢复与设备复位边界](err-507035-recovery-reset.md)，具体越界/同步代码修复不在本卡范围。

## 来源与关联

- 来源：ol_274_507035_vendor_op_probe_before_infra.md、ol_189_507015_aicore_exception_npu_contention.md、st_batch_507014_isolated_rerun_triage.md、kernel_runtime_fault_plog_first_triage.md。
- 关联：[507035 向量核异常：从 plog 取出错现场并二分到最小触发单元](../runtime-faults/err-507035-plog-triage.md)、[507035 与 507015 分级恢复与设备复位边界](err-507035-recovery-reset.md)、[程序崩溃、Kernel 挂起超时与偶发异常的分流定位流程](crash-hang-triage-checklist.md)、[容器里 NPU 设备可见却初始化失败](../../environment/toolchain/container-device-init-failures.md)。
