---
type: Runbook
title: 310P Profiling 配置、指标口径与工具边界
description: 核对 torch_npu Level1/PipeUtilization 配置与 kernel_details.csv、mac_ratio 和 cube_utilization 的不同口径、310P GetSystemCycle 不支持边界，以及仿真与采样模式的当前官方范围。
tags: [task.debugging, task.optimization, topic.performance.analysis, topic.architecture]
status: stable
sources:
  - resource: https://gitcode.com/Ascend/pytorch/blob/3b8280e0f59e3a70653b2923f9aa63a32b00e30c/docs/zh/developer_notes/ascend_pytorch_profiler_user_guide.md
    role: primary
  - resource: https://gitcode.com/Ascend/pytorch/blob/3b8280e0f59e3a70653b2923f9aa63a32b00e30c/torch_npu/profiler/experimental_config.py
    role: implementation
  - resource: https://gitcode.com/Ascend/msprof/blob/221a1bece94dc22a7c1492568a152636e51e8cf6/docs/zh/user_guide/profile_data_file_references.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/docs/zh/api/SIMD-API/basic_api/tool_interface/system_resources_and_variables/GetSystemCycle_ISASI.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/impl/basic_api/dav_m200/kernel_operator_sys_var_impl.h
    role: implementation
  - resource: https://gitcode.com/cann/asc-devkit/blob/8746f7ced6cef47e3fd7abd64c0eb827e28e2b56/examples/01_simd_cpp_api/01_utilities/08_simulator/README.md
    role: constraint
  - resource: https://gitcode.com/cann/oam-tools/blob/32c2b306d697046335ed28b6c202d5bab34c94c0/docs/zh/user_guide/profiling/msprof_cmd/processorai_accelerator_system_data.md
    role: supporting
created_at: '2026-09-29T08:00:00Z'
updated_at: '2026-11-02T03:59:00Z'
platforms: [310p]
---

# 310P Profiling 配置、指标口径与工具边界

## 现象

310P 性能分析涉及 torch_npu 配置、msprof 指标、kernel 内 cycle 接口、仿真样例和 PMU 采集模式。混用这些工具的字段或采样粒度，会把配置能力、理论估算和实际逐任务记录误认为同一种证据。

## 适用场景

- 工程形态：310P AscendC 性能分析中的 profiler 配置审查、指标判读和工具能力核对。
- API 路径：`_ExperimentalConfig`、`ProfilerLevel.Level1`、`AiCMetrics.PipeUtilization`、`kernel_details.csv`、`GetSystemCycle`、`msopprof simulator`、`--aic-mode`。
- 平台与版本边界：310P 的 `GetSystemCycle` 不支持结论同时覆盖 AI Core 和 Vector Core；`aicore_time` 警告限定 Atlas 300I Pro。当前仿真样例矩阵列出 950、A3、A2，未列 310P。
- 适用粒度：固定官方文档和实现中的配置、字段及平台约束。
- 路线优先级：`recommended_fastpath`（先确认指标口径和采集模式，再作性能分析）。
- 未验证场景：未执行 profiler 或 simulator；不保证任意 torch_npu/CANN 组合都能产出全部 310P 指标或产物。

## 判别方法

### torch_npu 配置与产物名称

当前文档通过 `experimental_config` 配置 Level1 与 PipeUtilization，`_ExperimentalConfig.__init__` 也直接包含 `profiler_level` 和 `aic_metrics` 参数：

```python
import torch_npu.profiler as tnp

cfg = tnp.experimental_config._ExperimentalConfig(
    profiler_level=tnp.ProfilerLevel.Level1,
    aic_metrics=tnp.AiCMetrics.PipeUtilization,
)
```

`kernel_details.csv` 是文档列出的输出名称。这些事实不表示 Level1 无条件、完整替代 msprof，也不保证每个 310P 运行组合都提供全部指标；CSV 行顺序本身不能证明 Host 发射顺序、邻接或因果关系。

### mac_ratio 与 cube_utilization 不是同一字段

`mac_ratio` 表示矩阵指令 cycle 占比；`cube_utilization` 的官方公式为：

```text
cube_utilization = total_cycles / (freq * core_num * task_duration)
```

因此不能把 `cube_utilization` 当作 `mac_ratio`，也不能由前者直接推出矩阵指令忙闲程度。本卡不进一步主张它必然包含 CV 融合核中的 vector 工作。

`aicore_time` 是理论估算值；Atlas 300I Pro 的频率调整会使其不准确，官方不建议将其作为参考。

### 310P 不使用 GetSystemCycle 做相位计时

产品支持表明确列出 310P AI Core 与 Vector Core 均不支持 `GetSystemCycle`。dav_m200 的 `GetSystemCycleImpl` 同时发出 `ASCENDC_REPORT_NOT_SUPPORT` 并返回 0，因此 310P 上不能把该接口用作相位计时来源，也不应把全零读数解释为寻址问题。

### 当前仿真样例与 PMU 采集模式

当前 `msopprof simulator` 官方样例的支持矩阵列出：950 对应 CANN 9.1.0 及以上，A3 和 A2 对应 CANN 9.0.0 及以上；310P 未列入，不能按该样例路径使用。也不能反向改写成“模拟器只支持 950”。该矩阵是当前样例证据，不是对所有历史 cannsim/npusim 版本的审计。

`sample-based` 按固定周期采样 PMU，`task-based` 按任务粒度采集。两者记录粒度不同，不能把 sample-based 记录直接当作与 task-based 逐任务一一对应的样本。

## 预防

- 分别核对 `mac_ratio` 与 `cube_utilization` 的定义，不用字段名猜测忙闲口径。
- 在 310P 上选择外部 Profiling 数据，而不是 `GetSystemCycle` 相位计数。
- 对齐 Profiling 数据前先确认采集模式；不要依赖私有 SQLite 路径或假定的逐任务连接关系。

## 失效边界

- 本卡不包含项目管道占比、加速比、优化结论、profiler 崩溃根因或无条件 CSV 产物保证。
- 仿真样例矩阵只说明当前官方样例范围；其他工具版本须另行核对对应来源。
- 未进行真实运行验证，故不提供运行验证信号。
