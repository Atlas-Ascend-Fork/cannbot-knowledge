---
title: "对齐并连续化访存布局以消除主路径非对齐搬运开销"
summary: "当主路径频繁触发补齐搬运或非对齐 stride 导致 MTE 有效带宽远低于连续大块传输时，须将 tile 边界与行跨度按 32B 对齐组织为连续区间，把非对齐与尾块隔离至受控分支。"
use_when:
  - "MTE 搬运占比偏高，主循环频繁走 DataCopyPad 或短尾分支导致带宽利用率低"
  - "逻辑连续张量因行跨度或切分边界未按 32B 对齐而退化为碎片化 DMA 传输"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/data-movement, domain/memory-layout, mechanism/dma-alignment, technique/align-tile]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-01-aligned-contiguous-copy.md"
---

# 对齐并连续化访存布局以消除主路径非对齐搬运开销

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：访存 / MTE

- 主路径频繁走 `按方向选择补齐搬运 C API`、非对齐 copy 或短尾分支，MTE 实际传输效率低于连续大块搬运。
- 逻辑连续但物理 row stride、内轴长度、L1 切分块或格式转换边界没有满足对齐要求。
- 同一算子同时覆盖对齐和非对齐规格，后者迫使全部规格使用保守 copy 模板。

## 要点

### 机理与适用逻辑

连续、对齐的读写能降低传输描述符、padding 和尾块处理成本，并使 UB/L1 与 cache-line 分段稳定。优化不是把任意 shape 强行补齐，而是将合法的对齐条件显式进入 tiling：主模板只处理连续对齐区间，尾块或非连续输入使用独立正确路径。这样快路径没有额外分支，慢路径也不会越界或误读。

### 实施改法

```cpp
// 伪代码：AlignBytes/IsContiguous/CopyAligned 代表由 tiling 和当前 CANN API 实现的判定与搬运。
// before: 所有规格沿用同一保守 copy，主路径也承担 stride、padding 和 tail。
CopyWithGenericStride(inGm, outUb, logicalRows, logicalCols, logicalStride);

// after: tiling 按物理连续性与对齐选择主/尾模板。
bool fastPath = IsContiguous(layout) && IsAligned(innerBytes, alignBytes) &&
                IsAligned(l1SliceBytes, alignBytes);
if (fastPath) {
    CopyAligned(inGm, outUb, alignedBytes);
} else {
    CopyStridedOrTail(inGm, outUb, physicalStride, validBytes);
}
```

对齐条件必须按 dtype 和实际物理 format 推导；NZ/ND、scale、不同转置方向的连续内轴并不相同。若只能让大部分 tile 对齐，应将主区与 tail 分开切分，避免主循环每轮做尾块判断。

### 布局规整与尾块隔离准则

实施时先审计主路径全部 GM 与 UB 搬运的起始地址、行跨度（stride）以及单次突发长度是否满足 32B 硬件对齐要求。对于内轴本身不对齐或高维步长零碎的输入，优先在 Host Tiling 阶段合轴或按对齐块宽规划缓冲，把确需补齐的尾块严格收敛到循环边界的受控分支中，确保占主体工作量的常规 tile 全程走高吞吐连续对齐搬运路径。

## 验证与边界

### 观测与验收

比较对齐与非对齐模板的 MTE 有效字节率、copy 指令数和 `aiv_time`。分开覆盖连续主区、非连续输入、未对齐内轴和尾块；优化后只有满足谓词的 case 应切到快路径。

### 停止规则与边界

- 不能仅按逻辑 shape 判定连续；要同时检查 format、实际 pitch、offset、转置和 dtype 字节数。
- padding 的填充值、tail mask、写回范围与访问上界必须在慢路径独立验证，不能复用快路径长度。
- 对齐阈值来自当前 API/硬件契约；950 历史提交中出现 16B、32B、64B、128B 等不同约束，不能抽成一个全局常量。
- 若对齐切分显著缩小 tile、降低并行度或增加无效搬运，应保留通用路径并以实测决定路由。

## 来源与关联

- 原始技术参考：[`mem-01-aligned-contiguous-copy.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-01-aligned-contiguous-copy.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../../implementation/data-movement/dma-32b-minimum-granularity.md)。
