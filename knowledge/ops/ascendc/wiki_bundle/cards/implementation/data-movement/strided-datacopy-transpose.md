---
title: 用 DataCopy 的 stride 做零拷贝转置与列提取：连读加跳写
summary: UB 到 GM 写回时把转置折进搬运描述符：srcStride=0 连读、dstStride 跳写，一次 DataCopyPad 完成布局重排，省掉独立 Transpose 或第二次拷贝；列提取用 blockCount 加 srcStride 跳过无关列。转置段在向量管成为吞吐墙时，可把整趟转置移进二维搬运描述符，950 上实测相对加速 2.6197 倍且逐字节等价。
use_when:
  - 代码里先 CopyOut 再单独跑一次 Transpose 或 permute，或要按带行距的布局跳行写
  - DataCopyParams 的 stride 是 uint16_t，要填的值超过 65535
  - 转置段耗时随元素量近线性增长，向量管占比高而搬运引擎空闲
  - 按固定间隔跳列提取，想用 blockCount 加 srcStride 描述
platforms: [a2, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/dma-stride, mechanism/dma-alignment, technique/batch-copy, api/DataCopyPad, api/DataCopyExtParams, api/DataCopyParams, api/DataCopy]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p26_stride_fused_transpose.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/mte_descriptor_transpose_scatter.md
---

# 用 DataCopy 的 stride 做零拷贝转置与列提取：连读加跳写

## 适用条件

- 零拷贝转置与列提取模板来自 A2 上 attention 输出写回场景的实践；stride 单位与对齐口径随方向和架构变化，跨架构迁移先按实现头核对。
- 整趟转置折进二维搬运描述符的做法在 950 上完整验证：22/22 用例逐字节等价，配对相对加速 2.6197 倍。
- 一次描述符只表达单维度重排；多维 perm 要组合多次或走 Gather，见关联卡。不覆盖转置已经在搬运引擎上、引擎本身是瓶颈的场景。

## 要点

**零拷贝转置：连读加跳写。** UB 上连续的数据要写进 GM 上带行距的布局时，用 dstStride 表达行间空隙，拷贝次数从两次降为一次，不再单独跑 Transpose：

```cpp
DataCopyExtParams p;
p.blockCount = gCountOneS1;                             // 行组数
p.blockLen   = headDim * sizeof(OUT_T);                 // 每行字节
p.srcStride  = 0;                                       // UB 内连读
p.dstStride  = (tSize - 1) * headDim * sizeof(OUT_T);   // GM 侧跳写
DataCopyPad(attentionOutGm[attenOutOffset], attenOutUb[attenOutUbOffset], p);
```

模板数值按来源原文以字节形式书写；GM 侧 stride 单位在 950 上是字节、UB 侧是 32B 块，且随方向不对称（见关联卡），换架构或换方向先核对实现头再填。

**列提取。** 按固定间隔取列时用 blockCount 加 srcStride 跳过无关列。约束：srcStride 与 blockLen 要满足 32B 对齐；`DataCopyParams` 的 stride 是 uint16_t，最大 65535，超限换 DataCopyExtParams。

**单维度限制。** 一次描述符只表达一个维度的重排，多维转置要组合多次 stride 搬运或改用 Gather。跳写引入访问碎片，效率低于连续写时先评估收益再上。

**整趟转置折进二维描述符。** 转置段耗时随元素量近线性主导、向量管速率有墙、搬运引擎利用率低且发射有富余时，把转置整体从向量管移进搬运引擎，分三段：

1. 装载侧每列组一笔跨距搬运：块数等于行数、块长等于组宽字节、源步距等于行距减组宽、目的步距为 0，片上行俯仰按对齐粒度取整。
2. 宽元素类型用原地低位掩码把目标字节折到元素偏移 0，折叠后跟一次栅障；窄元素类型全程零向量指令。
3. 写出侧每输出行一笔跨距源散写：块长单字节粒度，源步距按片上俯仰的量化单位换算。

红线与违反表现：

| 红线 | 违反的表现 |
| --- | --- |
| 写出侧片上源地址不满足最小对齐（块内字节偏移源形态） | 设备错误 |
| 尾组俯仰公式不同时匹配装载与写出两侧的量化语义 | 首行正确、后续行脏读 |
| 跨管事件对未逐槽配平、尾部未排空 | 过期置位与写可见性问题 |
| 折叠掩码后缺栅障 | 散写读到未折叠数据 |

装载到写出的先后序不能由深度为 0 的队列或裸缓冲建立，要用显式事件对逐槽建立，尾部逐槽排空保证写可见与配对平衡。低位折叠依赖小端序，大端或非零偏移布局要重新推导折叠位置。数值上只允许重排与按位掩码折叠，输出须与基线逐字节等价，任何字节差异优先查俯仰公式与折叠位置。

## 验证与边界

- 连读加跳写模板与约束（uint16 上限、单维度、32B 对齐）来自 A2 的实践沉淀，模板里的数值按该来源原文；跨架构复用前核对 stride 单位。
- 描述符化整趟转置在 950 上验证：全量用例逐字节等价（22/22，经 2 轮修复），配对相对加速 2.6197，每对两 run 均更快，单用例最低约 1.51 倍；窄类型路径的向量管转置指令清零有指令面证据。单轮配对结果，换 shape 与算子要重测。
- 禁止条件任一成立就不实施：步距单位与量化契约无法从目标架构确认；对齐不满足且无重排方案；搬运引擎已是瓶颈（移入反而加重）；逐行散写发射在极宽输出形态下成为新墙。
- 尾部行数不足整块的补零由零缓冲逐行散写维持，目标区与字节数与重构前口径一致，不得吞掉补零差异。

## 来源与关联

- 来源：p26_stride_fused_transpose.md（`contrib/ascendc/runbooks/performance/`），支持连读加跳写模板、列提取写法与上限约束。mte_descriptor_transpose_scatter.md（`ops/ascendc/optimizations/ascendc_performance_strategy/cv_950/`），支持描述符化整趟转置的三段做法、红线清单与加速实测。
- stride 单位与对齐口径见 [DataCopyExtParams 步距单位随方向变：尾块 32B 上取整多读与多核写覆盖](datacopyextparams-stride-tail-round.md)。
- 任意 perm 的转置（面分解加 vtranspose）见 [任意 perm 的转置：MKY 面分解加 vtranspose](../compute/vtranspose-fractal-transpose.md)。
- 多维转置的对齐 tiling 设计见 [多维转置的对齐 tiling 设计](../tiling-and-launch/transpose-tiling-alignment.md)。
