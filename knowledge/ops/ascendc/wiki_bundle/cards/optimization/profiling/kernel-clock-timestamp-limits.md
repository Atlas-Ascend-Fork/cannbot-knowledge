---
title: kernel 内 clock 计时的干扰与时间戳丢失排查
summary: clock 只适合测同一线程内一段局部代码的相对周期差，打印落在测量区内、跨核比较相加、区间含同步等待都会让数字不可信。asc_time_stamp 默认关闭，要加 -DASCENDC_TIME_STAMP_ON 重新编译、自定义 ID 大于 0xffff；没有输出先查 SIMD 路径、编译开关、入图场景与 dump 设置。950/A3/A2 支持，310P 与 910 的公开文档不支持。
use_when:
  - kernel 里用 clock() 取的周期差忽大忽小，怀疑不代表真实耗时
  - asc_time_stamp 编译通过却没有任何时间戳输出
  - 多个核各自打的点想拼成一条全局时间线
  - 想确认某平台或某编程模式支不支持 clock 或 asc_time_stamp
platforms: [950, a3, a2]
exec_model: [simd, simt]
scope: [kernel]
tags: [domain/profiling, domain/compute-vector, mechanism/sync-overhead, mechanism/compile-support, technique/probe, api/clock, api/asc_time_stamp, api/ASCENDC_TIME_STAMP_ON, tool/printf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/kernel_clock_and_time_stamp_measurement.md
---

# kernel 内 clock 计时的干扰与时间戳丢失排查

## 适用条件

- 在 kernel 内部用 `clock()` 测局部代码的相对周期差，或用 `asc_time_stamp` 按阶段输出结构化时间戳时用这张卡：怎么摆正测量区、哪些偏差要显式声明、时间戳没有输出怎么查。
- 平台支持矩阵（当前公开 tuning 文档口径）：`clock` 在 950 支持 SIMD 与 SIMT、A3 与 A2 支持 SIMD；`asc_time_stamp` 在 950/A3/A2 支持 SIMD 加 NPU 上板调试。310P/310B 与 910/Kirin 当前文档不支持，列出仅用于排除。A2/A3 标 SIMD 只表示文档未承诺 SIMT 或 VF 变体，不代表其他开发路径没有能力；架构未知时先取 `__NPU_ARCH__` 或 SoC 信息再选接口。
- 不覆盖接口原型、参数与头文件约束（按目标 CANN 版本的 API 文档与公开头文件核对），也不覆盖 profiling 类接口（`asc_prof_start` 等）与 host 侧计时口径（见[计时口径](kernel-only-median-timing.md)）。

## 要点

**先按"要不要结构化记录"选接口。** `clock()` 返回 `uint64_t`，是从程序开始到调用时刻的时钟周期数，只适合测同一线程里一段局部代码的相对周期差：`start = clock()` 到 `end = clock()`，看 `end - start`。需要跨阶段的结构化记录（哪个记录来自哪一步）用 `asc_time_stamp`，它在 SIMD kernel 中按用户描述符输出时间戳信息（含当前 cycle、PC、Kernel 入口等字段），主要用途是 NPU 上板调试，公开文档声明不支持算子入图场景。不要把 `clock` 的输出拼成时间戳格式冒充打点接口。

**摆正测量区，数字才可信。** 三件事：

1. 把 `printf` 与 `asc_dump` 移出测量区域，调试输出本身污染周期结果，落在 start 与 end 之间的读数不可信。
2. 确认 start 与 end 在同一线程、同一逻辑阶段。`clock` 的数值不跨线程、不跨核直接比较或相加，不同核的值不能当一条全局同步时间线。
3. 只让一个代表线程打印结果，或把结果写回 GM 由 host 汇总。多核都要看时先固定来源关系（Block 与线程 ID、阶段标签），多核输出不天然有序。

**五类剩余偏差要显式声明。** 测量区干净之后，这些因素仍会进入数字，结论里写明，不当噪声忽略：测量区间含等待或同步时，测到的是等待加执行，不是纯计算时间；首次执行含未预热路径，与稳态不可比；编译优化会改写甚至消除被测代码，同一份源码的读数随构建配置变化；调度会改变执行顺序与等待；单次测量抖动大，必须说明测了几次、取哪个统计量。`clock` 不是 profiling 采集器，它只返回一个计数，没有结构化记录与阶段语义，要时间线或阶段统计就换对应能力。

**周期数是相对量。** 跨核、跨线程、跨次运行之间只比较差值与趋势，不做绝对时间换算。

**asc_time_stamp 的三个前置条件。** 该能力默认关闭，编译时传入 `-DASCENDC_TIME_STAMP_ON` 并重新编译，只改开关不重编译是"没有输出"的高发原因；自定义 ID 取大于 `0xffff` 的值，`[0, 0xffff]` 预留给 AscendC 内部模块；控制每核累计 dump 数据量，并检查 `ASCENDC_DUMP` 设置。

**时间戳没有输出的排查顺序。**

1. 调用是否位于 SIMD 支持的 kernel 路径；
2. 重新编译时确实传入了 `-DASCENDC_TIME_STAMP_ON`；
3. 不在 CPU 调试、不在算子入图场景；
4. 每核累计 dump 数据量与 `ASCENDC_DUMP` 设置；
5. kernel 是否在执行到打点位置之前就失败或提前返回。

**逐级验证，每步只加一个变量。** 先只保留两次 `clock()` 调用、输出放在测量区之外，记录 `end - start` 与重复测量的分布；差值为零或大幅波动时先核对计数精度、优化与调度，不加变量乱猜。`asc_time_stamp` 先用一个大于 `0xffff` 的 ID 单点验证，确认有记录输出再铺开到多阶段。结论落笔前去掉调试输出，在可比输入与构建配置下重建无输出干扰的基线，记录差异；不要求有无调试代码时周期趋势一致。

## 验证与边界

- 平台支持面以"当前公开 tuning 文档"的声明为口径，最终以目标 CANN 版本的公开 API 文档、公开头文件与实际编译验证为准；目标版本与来源不一致时以目标版本文档为准。
- 五类偏差（同步、冷启动、编译优化、调度、测量次数）是来源给出的归因清单，本卡没有各自的量值；"编译优化会消除被测代码"意味着换构建配置后要重新确认被测代码还在。
- 测量区内的调试输出污染无法事后修正，这类数字不能当被测代码的真实耗时；跨构建比较时保证测量区内代码与编译配置可比。
- `asc_time_stamp` 不支持算子入图场景，来自当前公开文档声明；CPU 调试路径同样不适用。
- printf 的输出链路问题与打印掩盖竞态的证伪手段见 [kernel 侧打印与断言的排查纪律](../../debugging/diagnosis-methods/kernel-printf-discipline.md)。

## 来源与关联

- 来源：kernel_clock_and_time_stamp_measurement.md（`contrib/ascendc/runbooks/performance/`），支持接口选型、测量区纪律、五类偏差、asc_time_stamp 前置条件与无输出排查顺序、平台矩阵。
- host 侧计时口径（事件法、去首跑中位数）见[计时口径](kernel-only-median-timing.md)。
- 打印扰动时序与无输出判别的通用流程见[kernel 侧打印与断言的排查纪律](../../debugging/diagnosis-methods/kernel-printf-discipline.md)。
