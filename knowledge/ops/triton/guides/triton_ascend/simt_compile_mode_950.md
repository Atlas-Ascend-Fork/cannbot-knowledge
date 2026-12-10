---
type: Guide
title: 950 系列的 SIMT 编译模式选择（compile_mode）
description: Ascend 950 系列（950PR/950DT）上编写含离散/非结构化访存 kernel 时的编译路径选择：compile_mode 三取值（simd / simd_simt_template 默认 / simt_only）的分流差异、混合模式只对离散访存走 SIMT 的快速通道规则、DynamicCV 开关的回退语义。
tags: [task.implementation, topic.compilation]
status: stable
sources:
- resource: https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/docs/zh/architecture_design_and_core_features.md
  role: primary
created_at: '2026-11-06T08:48:37Z'
updated_at: '2026-11-06T08:48:37Z'
platforms: ['950']
---


# 950 系列的 SIMT 编译模式选择（compile_mode）
适用平台：**950 系列（950PR/950DT）**（SIMT 能力只在这两个架构上提供）。触发条件：在 950 上编写的
kernel 含**非结构化/离散访存**（间接索引的 load/store、离散 mask），需要决定编译路径。

> 边界声明：本卡只记录 `compile_mode` 的取值、分流与回退契约及选用的前置条件（上游固定 commit 文档中的能力与约束）；「怎么写更快」类的选型收益建议不属于本目录，不在本卡展开。
## 1. 三种 compile_mode
| `compile_mode` | 含义 | 编译路径 |
|---|---|---|
| `"simd"` | 纯 SIMD：结构化访存走 DMA；非结构化走标量循环 | `Triton IR → Linalg IR → AscendNPU IR` |
| `"simd_simt_template"`（**默认**） | 混合：结构化仍走 SIMD；离散访存尽量走 SIMT 模板 | `Triton IR → Linalg IR → AscendNPU IR` |
| `"simt_only"` | 纯 SIMT：直接下发 Triton IR 给 NPU IR 处理 | `Triton IR → AscendNPU IR` |
用法：
```python
# 纯 SIMD
kernel[grid](..., compile_mode="simd")

# 混合（默认；Ascend 950PR&950DT系列产品 上离散访存优先走 SIMT）
kernel[grid](..., compile_mode="simd_simt_template")

# 纯 SIMT
kernel[grid](..., compile_mode="simt_only", num_warps=32)
```
## 2. 三种模式对离散访存的分流差异
| 阶段 | `"simd"` | `"simd_simt_template"` | `"simt_only"` |
|---|---|---|---|
| 离散 mask 处理 | 拆成连续/离散边界，用 load + select / store 处理 | 950 且张量维数 ≤ 5：标记后交给下游；否则同左 | 不运行 |
| 非结构化访存 | 展开为标量循环 | 尽量转为 SIMT 间接访存（维数 ≤ 5）；失败则回退标量循环 | 不运行 |
| TritonToLinalg | 常规 Linalg IR 降级 | 常规 Linalg IR 降级 | 不运行 |
关键点：混合模式**不会**把整个 kernel 切到 SIMT，只对离散/非结构化访存点走 SIMT 快速通道，
其余仍走 SIMD：
- `load`/`store` → `indirect_load`/`indirect_store`（维数 ≤ 5）；
- `atomic` 操作 → `hivm.custom(symbol="__builtin_indirect_atomic")`；
- 不满足条件（非 950、维数 > 5 等）则回退为标量循环，与 `"simd"` 一致。
## 3. 配套：DynamicCV 流水优化（950）
对同时包含 Cube 矩阵计算和 Vector 计算的 kernel，设置 `enable_dynamic_cv_pipeline=True` 后编译器
尝试插入多缓冲和核间同步使计算与搬运交错执行。**回退语义**：若 kernel 不满足条件（例如不含矩阵
乘法）或优化无法完成，编译器会把 IR 回退到优化前状态、把该开关置回 `False`、恢复被调整的编译
选项后继续编译——即开启它是安全的，但不报错不代表已生效。
## 4. 失效边界
- SIMT 能力与 DynamicCV 仅适用于 950 系列；在 910B/910C 上设置这些选项不会获得对应路径。
- 旧版文档/卡片中的 `compile_mode="unstructured_in_simt"` 对应现行默认的 `"simd_simt_template"`
  （更名映射见官方编译选项参考的“编译选项清理与兼容性”一节）；跨版本核对时以本卡固定 commit 的
  取值表为准。
- 是否真正走了 SIMT 快速通道，用 IR dump 确认是否出现 `indirect_load`/`indirect_store`，不要只凭
  编译选项推断。
- 与既有卡的关系：[force_simt_only_discrete_access_950](../../optimizations/patterns/force_simt_only_discrete_access_950.md)（钉在旧 commit）用底层开关 `force_simt_only=True` 开 SIMT；本卡的 `compile_mode="simt_only"` 是同一能力的编译选项层封装（置 `force_simt_only=True` 且 `parallel_mode="simt"`）。新代码优先用 `compile_mode`；旧卡的开关写法在其 commit 下仍成立。
- 来源 host 说明：本卡来源页只存在于 `github.com/triton-lang/triton-ascend`（固定 commit），gitcode 镜像停留在旧版本，故未重钉。

## 参考

- [architecture_design_and_core_features.md](https://github.com/triton-lang/triton-ascend/blob/ae07d3d13917a53300bb74127604242f7bf02f2e/docs/zh/architecture_design_and_core_features.md)（primary）

