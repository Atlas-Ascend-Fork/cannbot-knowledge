---
title: "按生命周期复用片上 UB 缓冲并消除临时数据 GM 中转"
summary: "临时中间结果若仅在同核后续阶段消费，应直接在片上 UB 内初始化并按不重叠生命周期复用缓冲槽位，避免为清零、暂存或格式过渡额外写回 GM 再读回，同时扩大有效 tile 尺寸。"
use_when:
  - "同核相邻阶段为清零、scale 或中间暂存开辟独立 GM workspace，造成额外 MTE3 与 MTE2 往返"
  - "多个生命周期互不重叠的临时张量各自常驻 UB，挤占空间导致 tile 被迫缩小"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/memory-layout, domain/data-movement, mechanism/buffer-reuse, technique/reuse-buffer]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-04-ub-buffer-reuse.md"
---

# 按生命周期复用片上 UB 缓冲并消除临时数据 GM 中转

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：访存 / UB

- 相邻阶段之间存在 GM 写回后立即读回，或仅为清零、暂存、scale/metadata 准备开辟独立 GM 中转。
- 多个临时张量生命周期不重叠，却长期各自占用 UB；为此缩小 tile 或增加额外 copy。
- trace 显示短生命周期的 GM 写读、无效 buffer 初始化或额外同步多于真正的结果写回。

## 要点

### 机理与适用逻辑

UB 是同核流水的低延迟工作集。将生产者输出直接交给后续消费者，或让后续阶段复用前一阶段已经释放的 buffer，可同时减少 GM 流量、MTE 指令和 buffer 占用。关键是生命周期分析：复用仅在前一数据已被最后一次消费且不同步访问时安全；否则必须保留独立 buffer 与事件边界。

### 实施改法

host tiling 需要把复用后的峰值 UB 用量而不是各逻辑 buffer 的静态和写入预算。若多个阶段有重叠，改为 ping-pong/ring buffer，并显式保存每个 buffer 的生产、消费、释放事件。

### 实施核对清单

1. 在目标芯片与 CANN 版本上通过接口查询确认所选 C API 的原型、对齐要求与同步约束，不跨代际套用 RegBase/VF 写法。
2. 保持 Host Tiling 侧的缓冲容量预算、对齐粒度、循环次数与 Device Kernel 侧消费逻辑严格一致，防止单侧改动引发越界或性能回退。
3. 每次只改变单一优化变量，保留基线对照输入与精度校验记录，便于在收益不达预期时快速回滚。

## 验证与边界

### 观测与验收

记录 GM 读写字节、MTE 发射次数、峰值 UB 占用和 `aiv_time`。分别验证 buffer 生命周期相邻、部分重叠与完全并行的分支，确保复用只覆盖无重叠路径。

### 停止规则与边界

- 复用前必须完成前一消费者的读取；不能只因两个 `UB 指针` 类型相同就 alias。
- 复用 buffer 的 dtype、长度、对齐、offset 和初始化语义必须兼容，tail 不能借用未初始化区域。
- 只在 UB 内清零不等价于保持 GM 输出语义；凡是外部可见或后续核读取的数据仍要按约定写回。
- 缓冲复用导致 tile 变小、增加同步或破坏双缓冲重叠时，应以峰值吞吐实测决定是否保留。

## 来源与关联

- 原始技术参考：[`mem-04-ub-buffer-reuse.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-04-ub-buffer-reuse.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](ub-fusion-intermediate-reuse.md)。
