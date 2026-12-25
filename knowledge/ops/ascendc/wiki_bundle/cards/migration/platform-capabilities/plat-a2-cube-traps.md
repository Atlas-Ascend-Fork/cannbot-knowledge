---
title: 910B2C Cube 化的四个平台陷阱：MIX 双入口、跨 pipe 同步、TransDataTo5HD、fractal 序
summary: 在 910B2C（DAV_2201）上把 AIV 算子 Cube 化时，四类平台陷阱会静默产出垃圾、全零或挂死且 CANN 不报错：纯 AIC 内核被编成 MIX 双入口、PipeBarrier 不建立 MTE2 到 V 的顺序、TransDataTo5HD 使整核 no-op、vendor fractal 的 N 序与 2D 不同。逐条按指纹判别并采用给定替代写法。
use_when:
  - Cube 化后上板输出垃圾或挂死，返回码与日志都干净，CANN 不报任何错
  - __global__ __aicore__ 且无 __vector__ 的内核被编成 mix_aic 加 mix_aiv 双入口
  - MTE2 搬运后立即向量读输出恒 0，标量读前想插 MTE2_S 事件却发现编译不过
  - TransDataTo5HD 留在内核里时整核无输出，rc=0 无日志，魔数写不进 GM
platforms: [a2]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/migration, symptom/wrong-result, symptom/hang, mechanism/platform-capability, mechanism/pipe-dependency, technique/probe, api/KERNEL_TASK_TYPE_DEFAULT, api/KERNEL_TYPE_AIC_ONLY, api/TransDataTo5HD, api/GetValue, api/SetFlag]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x21.md
---

# 910B2C Cube 化的四个平台陷阱：MIX 双入口、跨 pipe 同步、TransDataTo5HD、fractal 序

## 适用条件

- 适用于在 910B2C（DAV_2201）上把 AIV 算子 Cube 化为 AIC 内核的场景，以及一切读写 vendor fractal 布局的 conv 类内核。四条纪律从该平台的实测排障归纳，官方文档没有记载，违反时 CANN 不报错。
- 不覆盖 fp32 累加精度上限与 Kahan 兜底类的精度路由问题；950、310P 等其他平台的同类行为不适用本卡结论，移植前按机制重新核对。

## 要点

四条陷阱的现象与处理对照：

| 陷阱 | 现象指纹 | 处理 |
| --- | --- | --- |
| 任务类型未声明 | 输出垃圾或挂死，无报错 | 内核首行 KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIC_ONLY) |
| 跨 pipe 同步失效 | MTE2 写后向量读恒 0 | 只用 SetFlag/WaitFlag 事件对，标量读前 MTE2_MTE3 加 V_S |
| TransDataTo5HD | 整核 no-op，rc=0 无日志 | 标量 UB gather 加事件与 cast 往返，DataCopyPad 写出 |
| fractal N 序猜错 | 数值错，特定参数下被掩盖 | 固定 ci1G=2 的 kd 探针定序 |

**任务类型必须显式声明。** `__global__ __aicore__` 且没有 `__vector__` 标注的内核，会被编译成 MIX 双入口（mix_aic 加 mix_aiv）；AIV 入口执行 cube 指令产出垃圾甚至挂死。处理：内核首行写 `KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIC_ONLY)`。

**跨 pipe 同步只用 HardEvent。** 判别：MTE2 搬运之后立刻用向量指令读，输出恒为 0，说明 DMA 尚未落地就被读取；`PipeBarrier<PIPE_MTE2>` 在本平台不建立 MTE2 到 V 的顺序。本平台也不存在 MTE2_S 事件。处理：顺序保证一律用 SetFlag/WaitFlag 事件对；GetValue 标量读之前用 MTE2_MTE3 加 V_S 的事件链替代。

**TransDataTo5HD 静默杀死内核。** 判别：保留该指令（scatter_vnchwconv_b16）时整个内核 no-op，返回码 0、无日志，往 GM 写魔数也不落地。处理：改成标量 UB gather（`dst[hw*16+lane] = src[lane*HW+hw]`）加 S_V 事件、精确 cast 往返、V_MTE3 事件，最后用 DataCopyPad 写出。

**vendor fractal 的 N 序用探针判定。** 判别：3D conv backprop-filter 的 dw 分形序是 (kd, ci1, kh, kw, ci0)，kd 排在 ci1 之外，与 2D forward 的 k 序 (ci1, kh, kw, ci0) 不同；ci1G=1 或 kd=1 时两序重合，差异被掩盖，错序表现为数值错而非崩溃。处理：固定 ci1G=2，分别构造 kd=1 与 kd=3 的输入比较结果即可定序。

**垃圾输出先过布局不变量探针，再信比对数值。** 精度比对脚本在 NaN 掩码不匹配时可能提前返回，MERE/MARE 停留在默认 0.0；MERE 为 0 但 FAIL 不代表有限值精确。探针阶梯：全 1 输入是布局不变量，任何布局排列下结果不变，用它先确认基本正确性；再 ramp 看 k 序，再 one-hot 看落点；规模从单 tile 到多 unit 再到多 ci1 逐级放大。对每个嫌疑留排除证据：毒药测试预填魔数、把 AIC 核数设为 1 的单核调试、相位间 host 全同步，避免把平台陷阱误修成算法问题。

## 验证与边界

- 四条纪律在 910B2C（DAV_2201）的 conv backprop-filter Cube 化过程中实测归纳；MTE2_S 缺失与 TransDataTo5HD 整核 no-op 属单平台观测，2201 系列其他型号未逐一验证，换 CANN 版本先复核。
- fractal 序结论限 3D conv backprop-filter 的 dw 输出；2D forward 与其他 fractal 布局未覆盖，不能外推。
- kd=1 与 ci1G=1 掩盖差异的机制是从两序重合推导的，探针定序本身已实测。
- 布局不变量探针阶梯与排除证据手法是通用定位方法，不限于本平台。

## 来源与关联

- 来源：disc_x21.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持四条平台纪律的现象指纹、替代写法、探针阶梯与排除证据手法。
- MIX 内核的 AIC/AIV 角色划分与启动配置见 [MIX kernel 的 AIC/AIV 角色隔离](../../debugging/runtime-faults/err-507046-mix-role-blockdim.md)。
- 910B2C 同 launch 内 GM 写后读与跨核 flag 不可靠的问题见 [同 launch 内 GM 写后读与跨核 flag 不可靠](../../debugging/runtime-faults/err-107000-same-launch-gm.md)。
- HardEvent 方向的确定方法与各引擎配对表见 [HardEvent 按生产者到消费者方向确定](../../implementation/sync-and-pipeline/event-direction-producer-consumer.md)。
