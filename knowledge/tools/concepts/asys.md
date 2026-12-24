---
type: Concept
title: asys 设备维测手册：收集、解析、检测与性能采样
description: 覆盖 asys collect/launch/stacktrace/info/health/diagnose/config/profiling/analyze 的命令契约、产物结构、前置依赖、环境变量覆盖、信号 35 风险、产品支持矩阵和故障排查。
tags: [task.debugging, task.lookup, topic.implementation.debugging, topic.architecture]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/collect-and-launch.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/analyze-files.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/info-and-health.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/diagnose-and-config.md
    role: primary
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/profiling.md
    role: supporting
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/constraints.md
    role: constraint
  - resource: https://gitcode.com/cann/cannbot-skills/blob/2053386677bb0ab96839782a5d0ce9ebc49e0588/tools/tool-asys/references/faq.md
    role: supporting
created_at: "2026-12-19T07:53:00Z"
updated_at: "2026-12-24T06:20:00Z"
platforms: ["950", a3, a2]
aliases: [asys, asys collect, asys launch, asys analyze, 实时堆栈, coretrace, Unified Bus]
---

# asys 设备维测手册：收集、解析、检测与性能采样

asys 是一键式故障维测工具，覆盖故障信息收集、业务复跑、实时堆栈导出、软硬件与健康信息展示、硬件检测、环境配置、系统级性能采样和六类文件解析。本卡是固定提交参考文档的使用手册；短路由视图保留在 [asys 一键式故障信息收集工具的命令路由与使用约束](asys_command_routing_and_constraints.md)。

## 场景到命令

| 目标 | 命令 |
| --- | --- |
| 不复跑业务，收集现有故障信息 | asys collect --task_dir=<dir> --tar="True" --output=<dir> |
| 复跑业务并收集 | asys launch --task="<command>" --tar="True" --output=<dir> |
| 卡住进程导出实时堆栈 | asys collect -r=stacktrace --remote=<pid> --all [--quiet] --timeout=<1..60> --output=<dir> |
| 查看软硬件、Device 状态 | asys info -r=status\|software\|hardware [-d=<id>] |
| 健康检查 | asys health [-d=<id>] |
| 硬件/组件检测 | 组件检测 `asys diagnose -r=component`；其他检测模式 `asys diagnose -r=<mode>`（stress_detect、hbm_detect、cpu_detect、aicore_stl_detect） |
| 压测配置查询/恢复 | asys config -d=<id> --get\|--restore --stress_detect |
| 系统级性能采样 | asys profiling -r=<types> -p=<seconds> -d=<id> [--aic_metrics=<metric>] |
| 解析既有文件 | asys analyze -r=trace\|coredump\|stackcore\|coretrace\|ub\|aicore_error |

--output 是路径前缀，不带时输出到执行目录；各子命令落盘位置不同：collect、launch 等模式的最终目录为 `output/asys_output_<时间戳>`；`diagnose` 不传 `--output` 时只在终端显示，指定输出目录时写入该目录下 `diagnose_result_<时间戳>.txt`；profiling 结果为 `asys_profiling_result_<时间戳>`。取值为空、无效、无写权限或创建失败时 asys 报错退出。

## 收集与复跑

collect 不复跑业务，可指定 --task_dir 收集算子编译产物与 dump；未指定或未命中时按环境变量自动收集。launch 必须传完整业务命令，会拉起子进程；用户主动终止 launch 时业务子进程可能仍存活，需要另行终止。内部脚本直接后台执行的方式无法感知结束点，asys 不支持。

自动收集要求执行 asys 时的 ASCEND_PROCESS_LOG_PATH、NPU_COLLECT_PATH、DUMP_GRAPH_PATH、ASCEND_WORK_PATH、ASCEND_CACHE_PATH、ASCEND_CUSTOM_OPP_PATH 与业务运行时一致，否则材料可能不完整。launch 会临时接管 NPU_COLLECT_PATH、ASCEND_PROCESS_LOG_PATH、ASCEND_WORK_PATH：外部预设会被覆盖；复跑脚本内再设置同名变量又会覆盖 asys 的接管值。需要改变采集内容时，修改工具目录 ascend_system_advisor/asys/conf/asys.ini 的 launch 段，或让复跑任务显式输出到可控目录。

收集产物包含 software_info.txt、hardware_info.txt、status_info.txt、health_result.txt 与 dfx 下的 bbox、data-dump、graph、ops、stackcore、atrace、log。health_result.txt 记录全部故障码，终端 health 只显示前 5 组。Device 固件/系统日志、黑匣子、stackcore、coretrace 需要 root；run 包安装日志还要求安装用户与应用执行用户一致。

## 实时堆栈

实时堆栈用于训练、推理进程卡住场景，业务未卡死时可能信号发送失败、bin 生成超时或解析失败，不支持对同一卡住进程并行导出。执行前建议清理 $HOME/ascend/atrace/，文件过多会拉长检索时间。

命令会向目标进程发送信号 35。若业务设置 ASCEND_COREDUMP_SIGNAL=none，信号会终止进程且无法导出；使用 --quiet 前必须确认该变量为非 none 或未设置。超时报错时按 plog 顺序排查：先看 attr init success 是否完成初始化，再看信号集是否关闭，然后确认业务是否已释放资源，最后按 ERROR 查具体异常。

## 六类解析

| -r | 输入 | 依赖 | 支持面 |
| --- | --- | --- | --- |
| trace | trace 日志二进制文件 | 产生 trace 与执行解析的 asys 环境版本一致 | 全系列 |
| coredump | core 文件与匹配可执行文件 | gdb | 全系列 |
| stackcore | stackcore 文本，可用 --file 或递归 --path | readelf、addr2line | 全系列 |
| coretrace | coretrace 文件 | addr2line | 仅 950PR/950DT |
| ub | Unified Bus 二进制目录 | — | 全系列 |
| aicore_error | 日志/dump 目录，或自动收集 | — | 全系列 |

coredump 输出 process、stack、maps 三段；--symbol=0 解析所有带地址行，--symbol=1 保留 gdb 原始堆栈并只解析 in ?? () 行。stackcore 与 coretrace 要求在获取文件的环境中执行，--symbol_path 按逗号顺序查找且不扫描子目录。解析结果出现 ? 时，依次核对动态库是否带 -g、链接是否带 -rdynamic、--symbol_path 是否指向匹配动态库；行号偏差还可能来自优化级别。

aicore_error 触发关键字是 there is an aicore error exception 与 there is an aivec error exception；若材料中有多个错误，只按日志时间解析第一次出现的问题。复现前建议清理日志，--output 不能是 --path 或其子目录。

## info、health 与 diagnose

info -r=status 展示芯片型号、功耗、温度、健康状态、CPU/AI Core 规格与利用率、HBM 信息；software 查 Host 与 CANN 版本；hardware 查 Host 与 Device 规格。-d 仅在 status 模式有效。

health 不指定 Device 时显示全部设备；指定异常设备时终端只显示前 5 组故障。Healthy 与提示级别共用状态值，不能把 Healthy 理解为完全没有告警项；完整故障看 health_result.txt 与目标版本故障定义。

| 检测 | 结果 | 判读 |
| --- | --- | --- |
| stress_detect | Pass/Warn | Warn 表示检测失败；查 plog ERROR AML，错误码首位 1 任务、2 精度、3 硬件 |
| hbm_detect | Pass/Warn | Pass 后数值表示新增 ECC 错误数；错误码首位 1 任务、4 硬件 |
| cpu_detect | Pass/Warn/Fail | Warn 是任务调度问题；Fail 表示检测出硬件故障 |
| aicore_stl_detect | Pass/Warn/Fail | 仅 950PR/950DT；Warn 可能是硬件或软件问题，Fail 表示硬件故障 |
| component | Pass/Fail | 当前仅 AI Vector，不支持并行 |

diagnose 与 config 必须在物理机且 root 下执行。stress_detect 需要安装算子二进制包，并涉及电压调整。检测前后的电压核对必须对同一设备显式指定 `-d`：省略 `-d` 时 diagnose 检查所有适用设备、而 config 只默认操作 Device 0，照通用示例执行会查错对象。以 Device 2 为例：检测前后均用 `asys config -d=2 --get --stress_detect` 记录，压测也显式 `asys diagnose -d=2 -r=stress_detect`；确认该卡未恢复时执行 `asys config -d=2 --restore --stress_detect` 并复查。多卡按实际受测 ID 分别记录和核对。

## profiling

profiling 底层下发 msprof，按 -p 周期采样系统级指标，类型支持 dvpp、aicore、os、memory、link、power，可逗号分隔。-d 只支持单个 Device；--aic_metrics 在包含 aicore 时生效，支持 PipeUtilization、ArithmeticUtilization、Memory、MemoryL0、MemoryUB、ResourceConflictRatio、L2Cache、MemoryAccess。

日志会回显实际下发的 msprof 命令，并提示等待约 -p 秒。该功能适合看整卡资源趋势；单算子耗时拆解走 msprof 主路径。

## 使用约束

- 仅支持 Ascend EP；不支持 RC，也不支持集群、容器、虚拟机和云场景的一键式收集。
- 相同用户、同机器、相同时间段同时作业时，数据会交叉。
- 不建议多进程并行执行；组件检测与同一进程堆栈导出禁止并行。
- trace 日志过多会显著拉长执行时间，默认在 $HOME/ascend/atrace/。
- 综合检测与环境配置仅在物理机 root 下可用。
- 符号解析依赖 gdb、readelf、addr2line；stress_detect 依赖算子二进制包。
- coretrace 与 aicore_stl_detect 仅 950PR/950DT；综合检测、config、profiling 不支持 Atlas 200I/500 A2、Atlas 推理系列、Atlas 训练系列。

## 常见故障

| 现象 | 处置 |
| --- | --- |
| 复跑前曾 Ctrl+Z，新任务崩溃或 BrokenPipe | 先查找并终止残留推理/训练进程，再重新 launch |
| 实时堆栈超时 | 按初始化、信号集、业务是否结束、具体 ERROR 的顺序查 plog |
| 产物里缺 Device 固件或黑匣子 | 以 root 执行；普通用户采集范围受限 |
| 缺算子编译过程信息 | 复跑场景设置 NPU_COLLECT_PATH，系统才会生成 op_compile_stats.log |
| 符号是问号 | 核对 -g、-rdynamic、--symbol_path 与匹配动态库 |

## 失效边界

- 本卡覆盖固定提交中的产品矩阵与命令契约；实际版本以 asys --help、工具日志和目标版本手册为准。
- 故障码详细含义不在本卡内，需查目标版本黑匣子错误码列表与健康管理故障定义。
- profiling 结果文件字段解释归性能调优工具文档。
- analyze -r=aicore_error 是信息整理与提示入口，不等同于根因结论；错误类型与证据链走 AI Core Error 诊断流程。

## 与相邻卡的分工

- [asys 一键式故障信息收集工具的命令路由与使用约束](asys_command_routing_and_constraints.md)：已标记 deprecated 并由本卡替代（`replaced_by` 指向本卡），保留旧版短路由视图供历史引用。
- [Ascend C 诊断向导](../../ops/ascendc/guides/diagnostics/index.md)：各解析模式的输出语义与判读既有卡系列。
- [msaicerr 使用手册](msaicerr.md)：AI Core Error 深入分析与 dump 解析；旧卡 [msaicerr AI Core Error 分析工具的三模式命令与约束](msaicerr_aicore_error_analysis.md) 已废弃并由其替代。
- [msnpureport 设备维测手册](msnpureport.md)：提供 stackcore、coretrace、Unified Bus 等输入材料。
- [昇腾训练推理工具全景](ascend_tool_landscape_routing.md)：从问题域路由到工具。
