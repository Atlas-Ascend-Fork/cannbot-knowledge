---
type: Guide
title: GQA 任务几何与 Split-KV 并行条件
description: 区分 head 分组、查询行、物理 stride 和可用核数。
tags:
- task.optimization
- topic.implementation.tiling
- topic.performance.analysis
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-tiling-design/references/flashattention/design/shape.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-tiling-design/references/flashattention/foundation/composition.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-tiling-design/references/flashattention/patterns.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/ops/ascendc-tiling-design/references/flashattention/subfamilies/base_design.md
  role: supporting
created_at: '2026-09-11T04:27:49Z'
updated_at: "2026-12-03T04:54:00Z"
platforms: []
---

# GQA 任务几何与 Split-KV 并行条件

GQA中G=Hq/Hkv要求Hkv>0且整除；实际计算行数mEff=curBq*curG，容量规划通常使用Bq*gMax，不必一次包含全部G。分组融合可改善K/V复用，但不是数学正确性的必需条件；curG=1或分组切分仍可计算相同输出，只是资源/性能不同。

一个明确任务网格为B*Hkv*ceil(Sq/Bq)*ceil(G/gMax)，每任务保留query/head起点和curBq/curG尾数。来源r=g*Bq+i是head外层、query内层映射，不能因文字称Bq-major就改变公式。行间使用名义Bq还是curBq作stride，必须在Q加载、mask、P/V与输出解码中一致。BSND输出元素偏移为(((b*Sq+q)*Hq+h)*Dv+d)，query行步长Hq*Dv；gOff须明确按head、行还是元素计量。

**当前 KV 组的 head 写回**

单组 attention 通过时，还应检查多组的尾 head。单组没有相邻 KV 组，落在输出总分配内的跨组写入只有在多组用例中才可能覆盖下一组的有效结果。先确认当前任务实际写出的 head 索引是否达到下一组的首个 head。

对连续等宽的 GQA head 分组，`kvGroup` 所有的 head 区间是 `[kvGroup*G, (kvGroup+1)*G)`。若当前 tile 的首个 head 位于该区间，只写物理块宽与组内剩余 head 数的较小值。先判断首 head 是否已到上界再做无符号减法，无有效 head 时跳过写回。其他 head 排布以真实逻辑区间为准。即使下一组的地址落在输出总缓冲内，本任务也不能写该区间。

用单组和至少两个组做对照，选最后一个 head tile 未填满的形状。只运行当前组时检查下一组输出及共用中间缓冲的哨兵。保留相同输入，逐项比较裁剪前后的写回 head 索引、实际地址和输出，再查输出队列的 stride 单位。同步参与者仍按原协议执行。

**修复前后的写回上界**

下面的独立用例让每组从首个 head 开始，物理 tile 宽度为 4。三个版本只改变一行。

```diff
- const unsigned upper = groups * perGroup;
+ const unsigned upper = (group + 1) * perGroup;
```

在 950DT、CANN 9.1.0 上，先由 QK、softmax 和 PV 算出每个 head 的八通道结果，再让每个发布组写入各自预填的观察区。三组、每组三个有效 head 时，错误版中第 0 组多写 head 3，第 1 组多写 head 6，共 16 个通道。按本组末端裁剪后，多写数归零。单组三个 head 和三组各四个 head 在三个版本中都没有多写。各组应写的结果和保护值均正确。复查共享输出出现的实际覆盖时，还需对应任务在同一物理地址上的写入记录。

九次写回进程以及生成 QK、softmax、PV 的前置 attention 进程均退出 0。

DataCopyPad参数长度若接口单位为字节，D需乘dtype字节；示例{1,D}不能跨重载复制。Dqk决定QK归约，Dv决定PV输出列，两者无需相同。MHA是G=1的数学特例，不要求源码与GQA完全同一分支。

Split-KV按K/V区间生成局部最大值、指数和与加权V，再用全局最大值重标度合并；局部区间内部仍可使用Cube和在线softmax，不是Vector专属。空/全mask区间需中性状态，不能计算-inf-(-inf)后把NaN传播给合并。

是否缺少并行应先比较原始任务数与物理可用AIC数。若usedCoreNum=min(totalTasks,aicNum)，条件totalTasks<usedCoreNum永远不成立，不能作为启用Split-KV的判据。Sq=1或Sk>2048是场景启发，已有足够任务时也可能因其他瓶颈受益，仍需计额外workspace、归约、尾片和launch开销。

Vector FA快/慢10–100倍、固定__mix__(1,2)以及统一增加AIV均无通用证据。增加AIV可能争用UB/带宽或改变同步参与者；更多AIV对应AIC:AIV数值比降低，不能把比例名称与方向混淆。
