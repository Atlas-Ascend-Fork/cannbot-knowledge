---
type: Concept
title: TileLang-Ascend 在 A2/A3（910C）上的 tile 硬约束与编译器托管特性
description: TileLang-Ascend 编译后端对 A2/A3 的硬件规格硬编码（L0A/L0B 64KB、L1 524032B≈512KB、L0C 128KB、UB 196352B=192KB、24 核），并存在若干平台级硬约束：A3 无 FP8 TMATMUL（FP8 cube 为 A5 专属，示例在非 A5 上优雅跳过）；int4 仅默认 ascendc target 且 s4 加载无转置模式；UB 拷贝需 32B 对齐；compiler-managed vector mask 仅 A2/A3 可用（A5 不支持）；静态 FP32 行归约的依赖调度在 A3 用 repeat-zero 间距、A2 用 Vector barrier。平台检测按 SoC 名称 910_93/910C 判定为 A3。
tags:
- task.lookup
- topic.architecture
- topic.memory
- topic.alignment
status: stable
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/src/target/codegen_ascend.cc
  role: primary
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/tilelang/utils/target.py
  role: primary
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/docs/ascend/compiler_managed_vector_mask.md
  role: supporting
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/docs/ascend/row_reduce.md
  role: supporting
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/gemm/example_gemm_fp8_pto.py
  role: supporting
created_at: '2026-12-01T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
- a3
aliases:
- a3_constraints
- tilelang_a3_memory_spec
---

# TileLang-Ascend 在 A2/A3（910C）上的 tile 硬约束与编译器托管特性

## 硬件规格（编译后端硬编码）

`src/target/codegen_ascend.cc`（L30-45）为 A2/A3 定义统一内存规格，A5 另有一套：

| 存储层 | A2/A3 | A5/950 系（对照，勿照搬） |
|---|---|---|
| L0A / L0B | 64KB（65536B） | 64KB |
| L1 | 524032B（≈512KB，含保留段） | 同 A2/A3 |
| L0C | **128KB**（131072B） | **256KB** |
| UB | **192KB**（196352B） | **256KB**（950 系 per core） |
| AI 核数 | 24 | 32 AIC / 64 AIV（950DT） |

- 平台检测：`tilelang/utils/target.py` 按 SoC 名称判定——`910_93`/`910C` → **A3**；其它（默认分支）→ A2；无匹配时默认 A3。`determine_platform()` 返回 "A3"/"A2"/"A5" 供示例门控。
- **常数迁移红线**：任何按 950 系标定的 tile 常数（UB 256KB 预算、L0C 256KB、32 核）放到 A3 都会超容量或浪费——A3 侧必须按 192KB UB / 128KB L0C / 24 核重新标定。

## 硬约束清单

1. **A3 无 FP8 cube 路径**：FP8 GEMM（TMATMUL 接受 float8_e4m3/e5m2）需要 A5 Cube 核；A2/A3 不提供 FP8 TMATMUL。示例 `example_gemm_fp8_pto.py` 用 `determine_platform() != "A5"` 优雅跳过而非编译失败——A3 上 FP8 GEMM 需走"升精度替代链路"（如 P128 的 Hi/Lo 思想），不能直出 FP8 cube kernel。
2. **int4 仅默认 `ascendc` target**：`pto` target 不支持 int4；且 s4 的 L1→L0 加载指令**无转置模式**（A/B 两侧都禁），GM 上 int4 是 nibble 打包（低 nibble=偶元素）。详见 P169。
3. **UB 拷贝 32B 对齐**：UB 上的 copy/vector 操作要求 32B 对齐；小长度 buffer 需按 `max(32 // elem_bytes, logical_len)` 兜底分配（P170 的 `ub_len` 即此规则的实例）。
4. **compiler-managed vector mask 仅 A2/A3**：`docs/ascend/compiler_managed_vector_mask.md`——编译器为相邻 count-form Vector API 选择不自设 mask 的重载，跨操作复用共享硬件 mask 状态（`SetMaskNorm/SetVectorMask(full)` 建立入口态）。该特性在 `target="ascendc"/"auto"` 的 A2/A3 上默认启用；**A5 未启用**，PTO 保持原有 lowering。需要阻止事实跨操作传播时可配置回退（保留指令选择但禁复用）。
5. **静态 FP32 行归约的 A3/A2 分叉**：`docs/ascend/row_reduce.md`——`T.reduce_sum/max/min`（末维、每行一个结果）在 A2/A3 走 header-only C++17 实现（`reduce_2d_v2.h` 等）。依赖计算器在 **A3 用调度专属的 repeat-zero 间距**、**A2 关闭该间距改用 Vector barrier**；该间距不是 ISA 级时序保证，换指令调度/编译器/平台需重新验证，无数值规则的依赖保留 Vector barrier。A5、PTO、FP16 及其它归约轴保持原有实现。

## 适用范围与失效边界

- 适用于 `target="ascendc"` 与 `target="auto"` 在 A2/A3 上的编译；A5/950 系的规格与特性开关不同（L0C/UB 翻倍、FP8 cube 可用、无 managed mask）。
- 上述数值来自 tilelang-ascend@24d0bc21 的编译后端与文档；升级 TileLang/CANN 版本后应复查 `codegen_ascend.cc` 的宏与 docs/ascend 文档是否更新。

## 交叉引用

- P168（GEMM 基础 tile）：block 尺寸按本卡的 L0C/L1 规格核对。
- P169（int4/量化 GEMM）：硬约束 2 的完整展开。
- P170（SFA GQA）：硬约束 3 的实例（ub_len 的 32B 对齐 max）。
- P172（手工流水）：UB 双缓冲容量按 192KB 预算。
