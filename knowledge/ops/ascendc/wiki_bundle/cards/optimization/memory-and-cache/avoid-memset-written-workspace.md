---
title: 写满才读的 workspace 用 at::empty 替代 at::zeros，省掉每次调用的清零
summary: host 每次 forward 分配大块 workspace 或输出 buffer 时，若 kernel 会写满全部区域、没有读前未写，at::empty 替代 at::zeros 可消除每次调用对数百 MB 到 GB 级内存的 memset；大 shape 下 memset 常是 memory-bound 地板的组成部分。必须逐区域审计写入覆盖，padded 或未写行会被读取的区域禁用。
use_when:
  - 画像里每次调用都有一段与计算无关的清零写，耗时随 shape 增大线性增长
  - workspace 或输出 buffer 在 kernel 里是先整块写满、之后再读
  - 大 shape 时长停在搬运地板，memset 占比可观
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/workspace, symptom/perf-regression, mechanism/bandwidth-bound, technique/ab-compare, technique/guard-check, api/blockDim]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x39.md
---

# 写满才读的 workspace 用 at::empty 替代 at::zeros，省掉每次调用的清零

## 适用条件

- host 每次 forward 分配大块 workspace 或输出 buffer（数百 MB 到 GB 级），且 kernel 对全部区域都是先写满、之后再读，不存在读前未写。
- 来源按 A2 场景记录该策略；机制本身是 host 侧分配与清零语义，与设备无关。来源未附具体实测倍数，采用前先在目标环境小规模验证。
- 不覆盖：依赖零初始化语义的部分写区域；存在 padded 行或未写区域会被后续读取的布局；kernel 计算逻辑本身（改动只落在 host 分配侧）。

## 要点

**判别：清零是不是纯开销。** 逐区域核对 workspace（各中间缓冲与元数据区）与输出 buffer 的写入覆盖：每个区域是否被 kernel 写满后才读，是否存在 padded 行或未写槽位被读。全部区域都先写后读时，`at::zeros` 的清零写是纯开销，大 shape 下它构成 memory-bound 地板的一部分；只要有一个区域读前未写，该区域保留 zeros。动态核数下还要确认任务覆盖完整，没有核漏写自己分到的区域。

**处理。** 全写满的区域把 `at::zeros({totalBytes})` 改成 `at::empty({totalBytes})`；输出 buffer 同理，只在只读实际写出行时安全。可与动态核数配合：`blockDim = min(coreNum, totalTasks)`，小 shape 不拉满空转核，大 shape 免掉 memset。两者互补：前者减每次调用的清零成本，后者减空转核。

**验证。** 同设备 A/B：固定 shape 与输入，交替运行 zeros 版与 empty 版，多次 warmup 后取中位数，确认 memset kernel 从时间线消失且输出逐元素一致。全量精度覆盖所有 shape、各分区空写与满写路径、padded 行与输出尾部，与参考实现逐元素比对确认无 NaN 或垃圾值。

**红线。** 部分写或依赖零初始化的区域改用 empty 会引入垃圾值与 NaN 类未定义行为；审计必须逐区域做并留档，不能只看大分区。

## 验证与边界

- 来源是策略记录（A2 场景），未附单例加速倍数；"memset 是 memory-bound 地板"的量级随 shape 与分配大小变化，收益先用代表 shape 实测再推广。
- 与减少 launch 次数类优化作用在不同成本项，可叠加；两者不要互相替代。
- memset 是否真的来自 at::zeros 可用时间线确认；async 分配的清零还有跨 stream 覆盖结果的失败形态，见关联卡。

## 来源与关联

- 来源：disc_x39.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持判别、处理与红线全部内容。
- at::zeros 的异步零初始化跨 stream 覆盖写出的故障形态见 [at::zeros 异步零初始化跨 stream 覆盖](../../debugging/runtime-faults/zeros-async-stream-overwrite.md)。
- 读到未初始化 pad 行或多槽 workspace 的污染见 [未初始化 pad 行与 workspace 污染](../../debugging/runtime-faults/uninitialized-padding-read-nan.md)。
