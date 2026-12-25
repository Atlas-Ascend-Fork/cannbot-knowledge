---
title: "Tiling 识别 Identity 等价退化场景并路由纯搬运快路径"
summary: "在 Host Tiling 阶段预先识别权重全为恒等值、缩减轴长度为 1 或无变换的退化输入，直接分派纯数据搬运快路径跳过冗余计算与中间转换，需确保判定条件与数值语义严格等价。"
use_when:
  - "归约轴长度为 1、广播无展开或缩放偏移为恒等值时，kernel 仍走完整重计算流水"
  - "需要判断某退化 shape 能否安全旁路计算阶段，直接以等价搬运缩短单核耗时"
platforms: [a2, a3, 950]
exec_model: [simd, regbase]
scope: [host, kernel]
tags: [domain/tiling, domain/data-movement, mechanism/bandwidth-bound, technique/guard-check]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-07-identity-pure-copy.md"
---

# Tiling 识别 Identity 等价退化场景并路由纯搬运快路径

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。 RegBase / Reg C API / VF 部分仅适用于 arch35。
- **适用 bound**：访存 / Scalar

- 算子存在退化语义：reshape 前后逻辑索引不变、split 恰为连续块、参数使重排/插值/规约退化为 copy。
- 通用路径仍在建立 stride、magic-div、索引表或临时 UB，而最终输出元素与输入存在一一直接映射。
- 该条件可由 shape、axis、layout 和属性在 tiling 阶段完整证明。

## 要点

### 机理与适用逻辑

通用数据变换的地址计算与临时 UB 主要服务于非平凡映射。identity 条件成立时，这些准备工作只增加 Scalar/VEC 指令和同步；单独的 pure-copy kernel 可以按输出元素的 grid-stride 分工直接复制，或走最小化的连续 按方向选择搬运 C API 路径。

### 实施改法

```cpp
// 伪代码：SameLogicalIndexMapping 和线程分工代表 tiling/template 路由，不是固定 API。
// tiling: 用语义谓词选择模板，不能只比较 element count
bool isIdentity = SameLogicalIndexMapping(inputShape, outputShape, axes, layout);
tilingKey = isIdentity ? TILING_KEY_PURE_COPY : TILING_KEY_GENERAL;

// kernel: pure-copy 不分配通用路径的 stride/magic-div/index UB
if constexpr (TILING_KEY == TILING_KEY_PURE_COPY) {
    for (uint64_t i = GlobalThreadOffset(); i < elemCount; i += GlobalThreadStride()) {
        y[i] = x[i];
    }
} else {
    BuildMetadataAndRunGeneralTransform();
}
```

若 copy 仍需 format/stride 变换，它不是 identity，必须使用保留正确 physical layout 的 copy 模板；不要把“shape 相同”误判为“地址映射相同”。

### 恒等退化判定与数值等价护栏

Host Tiling 路由纯搬运快路径时必须严格证明输入到输出的逐位等价性，绝不能仅依据算子名称或维度相等就跳过计算。需要核验的全部条件包括：输入与输出 dtype 一致且无隐式精度转换、不存在 NaN 规范化或特殊值语义变化（例如乘以 1.0 或加 0.0 在浮点负零与 NaN 场景下的行为差异）、以及广播/归约维度确为退化恒等态。只有全部前提同时成立时才派发纯搬运 TilingKey。

## 验证与边界

### 观测与验收

分别记录 identity 与非 identity 两组 `aiv_time` 和指令数。有效快路径应删除通用路径特有的 UB 分配、元数据初始化和索引计算；非 identity 路径的性能与结果不能受影响。

### 停止规则与边界

- 判定必须覆盖 shape、axis、layout、stride、dtype、offset 和 alias 约束；仅元素数相同不足以证明可直接 copy。
- 输入输出可能重叠时需使用满足 overlap 语义的实现，不能默认并行 copy 安全。
- 必须保留 general fallback 并让 tiling 以运行时谓词路由，不能用 CSV 行号或测试 shape 白名单。
- pure-copy 仍要正确处理空 tensor、尾块和多核分片边界。

## 来源与关联

- 原始技术参考：[`mem-07-identity-pure-copy.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-07-identity-pure-copy.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../../implementation/data-movement/pure-copy-vec-bridge.md)。
