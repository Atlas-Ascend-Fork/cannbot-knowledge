---
title: "连续完整结果一次性大块直写 GM 以消除逐段搬出开销"
summary: "当 UB 内计算结果已按目标 GM 地址连续排布且本轮数据完整时，直接发起单次大块连续写回，消除原本用于非连续 gather/scatter 场景的逐段拷贝、索引计算和多余中间队列。"
use_when:
  - "计算结果在 UB 中已经连续排布，却仍按 token、行或分片循环多次发射 MTE3 写回"
  - "通用非连续写回路径同时承接了规则连续输出用例，引入多余索引与队列切换开销"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/data-movement, mechanism/bandwidth-bound, technique/batch-copy]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-06-direct-contiguous-output.md"
---

# 连续完整结果一次性大块直写 GM 以消除逐段搬出开销

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：访存 / MTE

- 计算结果在 UB 中已按输出地址连续排布，却仍按 token、row、expert 或片段逐个 copy out。
- gather/scatter 的非连续分支覆盖了连续输出 case，导致普通 case 也承担索引计算和多次 MTE 发射。
- 后续没有对中间输出作变换，结果只需要写入最终 GM 区间。

## 要点

### 机理与适用逻辑

对连续完整的结果，最佳搬出路径是一次或少量大块 copy。将连续性作为 tiling 路由条件，连续 case 直接从 UB 写最终 GM；非连续 case 保留 gather/scatter 模板。收益来自少掉的 copy 描述、索引访问、queue 操作与同步，而不是改变最终字节数。

### 实施改法

```cpp
// 伪代码：IsSingleContiguousRange 由输出 layout、offset 和本轮有效元素共同证明。
// before: 对每个逻辑片段计算目的地址并分别搬出。
for (uint32_t part = 0; part < partNum; ++part) {
    CopyOut(outGm[OutputOffset(part)], resultUb[ResultOffset(part)], partBytes);
}

// after: 连续完整区间直接一次性写回；其余规格走原通用模板。
if (IsSingleContiguousRange(outputLayout, validElems)) {
    CopyOut(outGm[baseOffset], resultUb, totalBytes);
} else {
    GatherOrStridedCopyOut();
}
```

如果连续区间超过 UB 中当前结果范围，可分为少量连续 chunk；不要为了凑成一次 copy 额外重排或复制整块数据。

### 直写路径判据与队列精简

在将逐段写回重构为大块连续直写之前，须核对三项前提：其一，本轮 UB 中生成的元素在目标 GM 逻辑地址上严格连续无空洞；其二，所有写回字节均属于当前核独占的输出区间，不会与相邻核产生写覆盖竞争；其三，输出尾块长度与地址对齐满足 MTE3 写回约束。满足上述条件后直接合并为单次连续搬出并删去冗余中转队列，可同时降低 MTE3 发射次数与同步等待成本。

## 验证与边界

### 观测与验收

比较连续与非连续输出两组的 MTE copy 数、索引/Scalar 指令数和 `aiv_time`。连续快路径应覆盖完整结果区间；有 hole、重复写或交错 layout 的 case 必须回退。

### 停止规则与边界

- 连续性需包含目的地址递增、元素无洞、无别名冲突和本轮结果完整四项，不能只检查逻辑 token 连续。
- 写回长度只覆盖有效元素；尾块、drop/pad 和空输出不得按对齐长度越界写 GM。
- 如果非连续路径本身已由 DMA stride 高效表达，不要强行先在 UB 重排再直写。
- 输出存在跨核重叠或原子累加语义时，不能改为普通直写。

## 来源与关联

- 原始技术参考：[`mem-06-direct-contiguous-output.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-06-direct-contiguous-output.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](aligned-contiguous-copy-layout.md)。
