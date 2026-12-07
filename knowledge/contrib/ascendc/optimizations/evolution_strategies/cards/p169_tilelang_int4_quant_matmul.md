---
type: Optimization
title: 'P169: TileLang int4/int8 量化 GEMM（GM nibble 打包 + CAST_RINT + L0C int32 累积 + UB per-channel scale）'
description: TileLang 在 Ascend 上写量化 GEMM 的配方：int4 只能走默认 ascendc target（pto target 不支持），且 s4 的 L1→L0 加载指令无转置模式，transpose_A/transpose_B 一律禁用；GM 上 int4 是 nibble 打包（低 nibble=偶元素、高 nibble=奇元素），量化用 T.tile.cast(mode="CAST_RINT") 在 device 上完成；int8×int8 在 L0C 以 int32 累积后 copy 到 workspace，再由 Vector 核按 VEC_NUM=2 切 block_M，在 UB 内做 fp32 per-channel scale 乘法并 CAST_RINT 出 fp16。
tags:
- task.implementation
- topic.precision
- topic.implementation.tiling
- topic.programming_model.execution_unit.cube
status: draft
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/w4a4_matmul/example_w4a4_matmul.py
  role: evidence
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/quant_batch_matmul/example_quant_matmul.py
  role: evidence
created_at: '2026-12-01T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
- a3
---

# P169: TileLang int4/int8 量化 GEMM（GM nibble 打包 + CAST_RINT + L0C int32 累积 + UB per-channel scale）

> 证据来源：tilelang-ascend 开源示例（w4a4_matmul、quant_batch_matmul 目录，torch 对拍自检）；本卡为 `draft`：上游示例读数未做逐 trick 隔离 A/B，复现以示例自身自检为准。

## 核心思想

**int4（W4A4）的四条硬约束**（示例头注释明确）：

1. int4 kernel 只能走**默认 `ascendc` target**；`pto` target 不支持 int4；
2. s4 的 L1→L0 加载指令**没有转置模式**（A 侧无转置加载、B 侧转置加载也不可用），`transpose_A/transpose_B` 一律禁用——转置需求必须在 host 侧或独立 pass 提前物化；
3. GM 上 int4 是 **nibble 打包**：两个元素共享一字节，低 nibble=偶元素、高 nibble=奇元素；`(M, N)` 第 r 行的字节跨度是 `N/2`；
4. 量化在 device 上做：`T.tile.cast(q_ub, a_ub, mode="CAST_RINT", count=block_M*block_N)` 把 fp16 值域 [-8, 7] 的数据 RINT 取整后打包成 int4，全链路不出 NPU。

**int8 量化 GEMM 的累积-定标链**（quant_batch_matmul）：

- `T.alloc_L0C([block_M, block_N], "int32")`：int8×int8 在 L0C 以 int32 累积（`T.gemm_v0(A_L1, B_L1, C_L0, init=(bk==0))`）；
- L0C int32 结果先 `T.copy` 到 GM workspace（`workspace_idx=[4]` 外置），再按 **`VEC_NUM=2` 把 block_M 切成两份**（`block_M_2 = block_M // 2`），两个 Vector 核各读 `workspace[bm*block_M + vid*block_M_2, ...]` 进 UB；
- UB 内定标：per-channel scale（fp32，`scale[N]`）逐元素乘（`c_scale[bm_v, bn_v] *= scale_ub[bn_v]`），per-tensor 时先 `T.tile.fill(scale_ub, scale_ub[0])` 广播成向量；dtype 链用 `T.tile.cast(..., mode="CAST_RINT")` 做 int32→fp32→fp16 的受控舍入；
- pass_configs 开 `TL_ASCEND_AUTO_SYNC + TL_ASCEND_AUTO_CV_SYNC + TL_ASCEND_AUTO_CV_COMBINE`：Cube 段与 Vector 段由编译器自动缝合（combineCV），无手写 cross flag。

## 适用场景

- W4A4 权重量化推理 GEMM（int4 输入已在 [-8,7] 值域的 fp16 数据在 device 上量化）。
- int8 per-tensor / per-channel 量化 GEMM（`scale_size` ∈ {"1", "N"} 编译期分发）。
- 不适用：需要转置加载的 int4（硬约束 2）；FP8 cube 路径（A3 无 FP8 TMATMUL）。

## 验证证据（开源示例自检）

| 示例 | 形态 | 自检 |
|---|---|---|
| example_w4a4_matmul.py | int4 nibble 打包 + CAST_RINT 量化 + int32 L0C 累积 | torch 参考链（量化→int4 GEMM→输出）对拍 |
| example_quant_matmul.py | int8 per-tensor/per-channel，VEC_NUM=2 双 V 核定标 | `ref = (A.int32 @ B.int32).fp32 * scale` 对拍 |

## 代码骨架

```python
# === W4A4：device 侧量化 + int4 GEMM ===
a_ub = T.alloc_ub((block_M, block_N), "float16")
q_ub = T.alloc_ub((block_M, block_N), "int4")
T.tile.cast(q_ub, a_ub, mode="CAST_RINT", count=block_M * block_N)  # fp16[-8,7] → int4

A_L1 = T.alloc_L1((block_M, block_K), "int4")     # nibble 打包进 L1
B_L1 = T.alloc_L1((block_K, block_N), "int4")
C_L0 = T.alloc_L0C((block_M, block_N), "int32")   # int32 累积
# T.gemm_v0(A_L1, B_L1, C_L0, init=...)           # 禁止 transpose_A/transpose_B

# === int8 量化 GEMM：L0C int32 累积 + V 核 UB 定标 ===
VEC_NUM = 2
block_M_2 = T.ceildiv(block_M, VEC_NUM)
c_ub    = T.alloc_ub([block_M_2, block_N], accum_dtype)   # int32
c_scale = T.alloc_ub([block_M_2, block_N], scale_dtype)   # fp32
c_out   = T.alloc_ub([block_M_2, block_N], out_dtype)     # fp16
scale_ub = T.alloc_ub([block_N], scale_dtype)

for bk in T.serial(k_num):
    T.copy(A[bm*block_M, bk*block_K], A_L1)
    T.copy(B[bk*block_K, bn*block_N], B_L1)
    T.gemm_v0(A_L1, B_L1, C_L0, init=(bk == 0))
T.copy(C_L0, workspace_1[bm*block_M, bn*block_N])          # L0C → GM
T.copy(workspace_1[bm*block_M + vid*block_M_2, bn*block_N], c_ub)  # 双 V 核各取一半

if scale_size == "N":
    T.copy(scale[bn*block_N], scale_ub)
else:
    T.copy(scale[0], scale_ub)
    T.tile.fill(scale_ub, scale_ub[0])                     # per-tensor 广播
T.tile.cast(c_scale, c_ub, mode="CAST_RINT", count=block_M_2*block_N)
for bm_v, bn_v in T.Parallel(block_M_2, block_N):
    c_scale[bm_v, bn_v] *= scale_ub[bn_v]                  # per-channel 定标
T.tile.cast(c_out, c_scale, mode="CAST_RINT", count=block_M_2*block_N)
T.copy(c_out, C[bm*block_M + vid*block_M_2, bn*block_N])
```

## 关键修改点

1. **nibble 序**：低 nibble=偶元素、高 nibble=奇元素；host 侧手工打包或解包时顺序弄反会成对交换相邻元素。
2. **`CAST_RINT` 是唯一受控舍入入口**：量化（fp16→int4）与输出（fp32→fp16）都走 `T.tile.cast(mode="CAST_RINT")`，保证与 torch 参考的 round-to-nearest 一致；不要用 truncate。
3. **L0C int32 → GM workspace → UB 的搬运是定标链的骨架**：L0C 不能在原地乘 fp32 scale，必须经 GM 中转再由 V 核读取；`workspace_idx` 在 `@tilelang.jit` 上声明外置。
4. **`VEC_NUM=2` 与 `vid` 偏移**：`T.Kernel(..., is_npu=True) as (cid, vid)` 的 vid 区分同一 Cube 核下的两个 Vector 核；偏移一律用 `bm*block_M + vid*block_M_2`，写错会两半互相覆盖。
5. **per-tensor scale 必须先广播**：`T.tile.fill(scale_ub, scale_ub[0])` 把标量扩成 `(block_N,)` 向量再乘，不能直接用标量参与 `T.Parallel` 逐元素乘。

## 常见陷阱

- ❌ **用 `pto` target 编译 int4** → 编译失败；int4 必须默认 ascendc target。
- ❌ **int4 配 transpose_A/transpose_B** → s4 加载指令无转置模式，编译/运行错误。
- ❌ **nibble 高低序打包反了** → 相邻元素两两交换，精度全错。
- ❌ **per-channel scale 用 per-tensor 的广播路径**（或反之）→ 整行/整列定标错误。
- ⚠️ **workspace 生命周期**：AUTO_CV_COMBINE 下 Cube 段写 workspace、Vector 段读 workspace 的同步由编译器插入；手动改 buffer 时需保持读写段边界清晰。

## 与相邻策略的关系

- **P48（多量化模式编译期分发）**：`scale_size` ∈ {"1","N"} 的 Literal 编译期分发与 P48 的 TilingKey/宏分发同思想，DSL 侧用 Literal 类型参数实现。
- **P49（硬件加速反量化）**：P49 用 AscendDequant 融合指令；本卡在 DSL 侧用 cast+逐元素乘表达等价链路，V 核定标部分可对照参考。
- **P128（FP32-via-BF16 Hi/Lo 保精度）**：都是"Cube 不吃某 dtype 时的替代链路"；本卡是 int 链路，P128 是 fp32 链路。

## 代码搜索关键词

```bash
grep -nE "int4|CAST_RINT|nibble|transpose" examples/w4a4_matmul/*.py
grep -nE "VEC_NUM|workspace_idx|scale_size|T\.tile\.fill|CAST_RINT" examples/quant_batch_matmul/*.py
```
