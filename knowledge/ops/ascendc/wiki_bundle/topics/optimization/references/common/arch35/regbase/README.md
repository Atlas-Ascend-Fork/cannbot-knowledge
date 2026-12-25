# Reg VF 范例库

> 适用架构：arch35（A5 / DAV_3510）；本文 RegBase / Reg / MicroAPI / VF 内容为 arch35 独占。

> 本 catalog 的实现范围是 DAV_3510 / A5。先按 [代际范围](../../architecture-scope.md) 筛选；readiness 不代表跨代兼容。


本目录按**计算模式**组织 VF 算法条目。`vf_catalog.json` 记录匹配提示、设计说明路径、构建契约和接入形式；每个条目说明“为什么这样写”和“怎么使用”。真实工程见 samples 的开源算子表，接口和精度问题见 RegBase 陷阱索引。

实施顺序：编码前查本目录 catalog/说明及 samples 开源算子表，新算子至少核对一个有 RegBase 证据的真实工程，改造现有 VF 时可采用任一匹配样本，但必须实际打开代码；然后实现并编译。首次编译/集成失败后才读 [CANN / Reg VF 编译问题 FAQ](cann_version_compat_faq.md)；API 或精度问题按需进入 [RegBase 陷阱索引](../../../regbase/pitfalls/index.md)，不需要其 design/paradigm 部分。

## 先看 readiness

| readiness | 能做什么 | 不能做什么 |
|---|---|---|
| `reference_only` | 做算法和 shape/layout 选型 | 在完成目标工程最小编译复核前不能称为实现候选 |

## 怎么找到条目

先用源码语义、公式和 shape/layout 匹配 `vf_catalog.json` 的 `match_hints`，再读条目说明；不要只搜现有 API 名。特别是：

- 看到 `rope`、`rotary`、`rotary position embedding`，或 `x*cos + rotate(x)*sin`、前后半交换乘加，即使基线没有 `Reg`/`MicroAPI`，也必须把 `paired-segment-rotate` 列为候选，完整读取其说明和代码后再按布局排除。
- 量化先按数据依赖路由：MX/shared-exponent/block-scale/FP4-FP8 Pack 优先匹配 `shared-exponent-pack`；同一 UB 行先求 amax/min-max scale、再做动态量化匹配 `two-pass-amax-cast`。仅有量化 dtype、外部静态 scale、dequant/requant 或量化 MatMul 名称时不得硬套；须记录两个条目的选中/排除理由。
- 向量计算链（elementwise、activation 或其他向量运算，不限算子类型）已 UB 驻留且 VEC 耗时主导时，把 `register-resident-vector-chain` 列为候选：整链寄存器化、消除每个向量 API 的 UB 读写与链内 staging。其他条目未命中不排除该路径，这是深度 VEC bound 的正常分析路径而非例外。
- 命中候选不等于允许复制。仍须比较 `preconditions`、`readiness`、源/目标构建契约，制定目标工程的编译、精度和性能验证方案。

## 计算模式

| 计算模式 | 范例 ID | readiness | 入口 |
|---|---|---|---|
| 短归约轴转置后沿长伴生轴向量化 | `reduce-small-axis-transpose` | `reference_only` | [说明](reduce_small_axis_transpose.md) |
| 单行或多行全量驻留 UB，稳定归约后逐元素输出 | `reduce-row-full-load` | `reference_only` | [说明](reduce_row_full_load.md) |
| 跨 UB chunk 维护 running max/sum | `reduce-online-max-sum` | `reference_only` | [说明](reduce_online_max_sum.md) |
| RoPE/rotary 或两个对齐分段以不同 offset load，乘加留在寄存器 | `paired-segment-rotate` | `reference_only` | [说明](paired_segment_rotate.md) |
| amax/min-max 与 Cast/Pack 两遍扫描同一 UB 数据 | `two-pass-amax-cast` | `reference_only` | [说明](two_pass_amax_cast.md) |
| shared exponent、reciprocal、低比特 Pack 寄存器流水 | `shared-exponent-pack` | `reference_only` | [说明](shared_exponent_pack.md) |
| 任意向量计算链整链寄存器驻留：load 一次、链内接力、store 一次 | `register-resident-vector-chain` | `reference_only` | [说明](register_resident_vector_chain.md) |

目录结构、讲解章节和构建契约检查：

```bash
python3 .asc_harness/resources/wikis/optimization/scripts/validate_vf_examples.py
```

代码与说明用于完成选型和目标工程适配；条目未覆盖的分支应明确记录为范例缺口。

## 实施顺序

1. 同时查本目录 catalog/说明和独立 RegBase skill 的开源算子表，命中任意一边后实际打开代码并记录可/不可复用点；两边均无时记录 `no_matching_reference_implementation`。
2. 以 shape、布局、UB 容量和精度语义选择模式，不按算子名硬套。
3. 读取 catalog 的 `match_hints`、`readiness`、设计说明路径、`example_build_contract`，再完整读取命中说明与代码片段。
4. 运行 `.agents/skills/asc-harness-query-find-samples/scripts/vf_preflight.py --expect-vf` 比较范例/目标构建契约。不同或未知时先做单 dtype、单 VF 的 C API 编译探针；转换使用目标 C API 的舍入、位置和饱和模式，不依赖旧 trait 探针。
5. 新代码使用 `c_api/asc_simd.h` 中目标架构支持的 C API；不修改 SDK，不手工补命名空间别名，不凭记忆拼 API。
6. 首次编译/集成失败后读 FAQ，保存完整证据、只处理首错并做同环境反例/最小探针；API 或精度问题改查独立 RegBase skill 对应索引。
7. 在目标工程分别完成编译、精度、性能验证；结论须有对应的目标环境证据。

外层以裸指针规划 UB 和缓冲槽位，GM↔UB 使用 `asc_copy_gm2ub_align` / `asc_copy_ub2gm_align`，槽位复用由 `asc_sync_notify` / `asc_sync_wait` 管理。热计算链、mask/tail、Cast/Pack 均保持在 C API 寄存器路径。
