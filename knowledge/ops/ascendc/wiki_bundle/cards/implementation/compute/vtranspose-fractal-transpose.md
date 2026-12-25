---
title: 任意 perm 转置：MKY 面分解加 UB 内 16x16 分形重排与 vtranspose
summary: 纯搬运 transpose 的泛化路径逐元素占用 32B MTE 槽、有效带宽不到 1% 时，把 perm 分解为 n 轴、k 轴、m 面三段，面内 [k,n] 到 [n,k] 走 GM 行式大块读、UB 内 16x16 NZ 重排、vtranspose 硬件转置、strided 块写四步。实测 16bit 用例提速 12 到 97 倍，结果逐位一致。
use_when:
  - 转置类 kernel 耗时与元素数成正比且远超带宽时间，1023²fp16 实测 1319us 而按带宽折算只需约 11us
  - 行列数不是 16 的倍数，转置尾块的脏数据要不要先清零
  - perm 里 x 末轴被搬动，如 [2,0,1]、[4,3,2,1,0] 这类使最快维步进为整行的排列
  - vtranspose 输出错位但没有报错，检查源布局行距是否 32B
platforms: [a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, mechanism/dma-stride, mechanism/dma-alignment, api/DataCopy, api/Transpose, api/PipeBarrier]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/transpose_mky_vtranspose_nz_fractal.md
---

# 任意 perm 转置：MKY 面分解加 UB 内 16x16 分形重排与 vtranspose

## 适用条件

- 16bit dtype（fp16 与 bf16，按 uint16 位视图搬运，结果逐位一致）、rank 不小于 2、x 末轴被搬动（perm[q]==rank-1 且 q 不等于 rank-1）、K>1、N>16、m 面维数不超过 6 的多维转置。A3（Ascend910B3）实测。
- x 末轴未被搬动的 perm 是恒等尾段，走连续大块拷贝即可，不需要本方案；32/64bit dtype 不适用，vtranspose 没有对应位宽，改用 u16 交织需要奇偶列 scatter、无法向量化。
- 不覆盖 GM 侧 NZ 布局直读：每 32B 一个 burst 的碎片化实测比逐元素还慢，见要点。

## 要点

**先确认病灶。** 纯搬运 transpose 的泛化路径逐元素占用 32B MTE 槽（DataCopyPad 的 blockLen 等于 dtype 大小），y 末轴元素在 x 中步进整行。判据：实测耗时与元素数成正比且远超带宽时间，1023×1024 fp16 实测 1319us 而带宽时间约 11us，有效带宽不到 1%。

**MKY 三段分解。** 把任意 perm 分解为 n 轴（x 末轴，天然连续）、k 轴（y 末维来源的 x 维）、m 面（其余维）。y[m,n,k] 的地址视图：x 面内行 k 步进 xKStride=inStride[pk]、列 n 步进 1；y 面内行 n 步进 yNStride、列 k 步进 1（y 末维）。面内 [k,n] 到 [n,k] 的搬运按四步流水执行：

1. CopyIn 按 GM 行式大块读，blockLen=cols×dtype 大小。GM 侧 srcStride/dstStride 允许任意字节值，32B 对齐只约束 UB 布局；
2. UB 到 UB 的 NZ 重排：nTile/16 条 `DataCopy`（blockCount=rows、blockLen=32B、srcGap=ubRowBytes/32-1），把行式数据拼成紧凑 16x16 块；
3. vtranspose 硬件转置，两参数 `Transpose<uint16_t>` 形式、硬件内联，每块一条；
4. CopyOut 每 16x16 块一条 strided 块写。

**为什么必须 GM 大块读加 UB 内重排。** vtranspose 要求源是连续 256 个 uint16，即 16x16 且行距 32B。GM 直读 NZ 布局等于每 32B 一个 burst，碎片化实测比逐元素还慢；行距不等于 32B 的 UB 布局不报错，只静默产出错位数据。GM 大块读保住带宽，重排成本留在 UB 内。

**尾块不需要清零。** rows<16 时脏行转置后落在 y 序列位置不小于 rows，CopyOut 用 blockLen=rows 截断；cols 不是 16 的倍数时脏列落在 y 序行位置不小于 cols，CopyOut 用 blockCount=cols 截断。

**host tiling 与分核。** host 判定 perm、q、pk，算出 K、N、M 与 xKStride、yNStride、mDim、mStrideX、mStrideY；nTile 按 UB 预算自适应（4×stripBytes 不超过 UB/2）；strip 序号跨核等分，前 rem 个核多 1。

**同步写法。** m 面基址在 x、y 两侧是不同的线性组合（mStrideX 与 mStrideY），kernel 内多维混合进制解码必须两侧独立累加，共用一份累加会读错面。TPipe 托管下细粒度 SetFlag/WaitFlag 有事件 ID 冲突风险，实测曾导致 vec core timeout 挂死；保守用 `PipeBarrier<PIPE_ALL>`，开销可忽略。

## 验证与边界

- 实测（Ascend910B3，单轮数据）：1023×1024 fp16 1319→24us（55 倍）；(2,7,256,256) bf16 1108→18us（62 倍）；(11,13,17,67,67) fp16 13998→363us（39 倍）；4096×4096 bf16 19886→205us（97 倍）；(2,511,2049) fp16 4318→189us（23 倍）。16bit 用例全部提速 12 到 97 倍，转置结果逐位一致。
- vtranspose 源布局是核心红线：GM 直读或行距错误的 UB 布局静默错位，改动布局前先用 16x16 小块核对输出。
- 细粒度事件同步换回 SetFlag/WaitFlag 前先确认事件 ID 分配策略，挂死反例已经出现过一次。
- 实测数字出自单一平台单轮测量，其他平台和其他 shape 迁移前重测。

## 来源与关联

- 来源：transpose_mky_vtranspose_nz_fractal.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持 MKY 分解、四步流水、尾块截断、同步红线与全部实测数字。
- 不改布局、只靠 DataCopy 步距的零拷贝转置与列提取见[用 DataCopy 的 stride 做零拷贝转置与列提取](../data-movement/strided-datacopy-transpose.md)；ND 转 NZ 布局的整体做法见[ND 转 NZ 的布局转换](../../optimization/memory-and-cache/nd-nz-layout-conversion.md)；多维转置的 host 侧对齐 tiling 见[多维转置的对齐 tiling 设计](../tiling-and-launch/transpose-tiling-alignment.md)；SetFlag/WaitFlag 的事件 id 配对规则见[TBuf 流水的显式 SetFlag/WaitFlag 模板与事件 id 规则](../sync-and-pipeline/manual-tbuf-pipeline-explicit-events.md)。
