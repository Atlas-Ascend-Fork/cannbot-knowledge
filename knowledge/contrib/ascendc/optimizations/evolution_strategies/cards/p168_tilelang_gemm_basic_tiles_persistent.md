---
type: Optimization
title: 'P168: TileLang GEMM 三级缓冲基础 tile（block 128×256、K_L1=64）+ Persistent 静态分核 + AUTO_SYNC 尾块'
description: TileLang 在 Ascend 上写 GEMM 的基础配方：A/B 分块进 L1（T.alloc_L1）、累加器进 L0C（T.alloc_L0C，fp32），K 维按 K_L1=64 分段，T.gemm_v0 用 init=(k==0) 在首段清 L0C；grid 用 m_num*n_num 一核一块，或用 T.Persistent 在 24 核上静态派发任意块数；开启 TL_ASCEND_AUTO_SYNC 与 TL_ASCEND_MEMORY_PLANNING 后无需手写 barrier，且支持任意非整除 M/N/K 的尾块。
tags:
- task.design
- task.implementation
- topic.implementation.tiling
- topic.memory
- topic.programming_model.execution_unit.cube
status: draft
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/gemm/example_gemm.py
  role: evidence
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/gemm/example_gemm_persistent.py
  role: evidence
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/gemm/example_gemm_tail_block_developer.py
  role: evidence
created_at: '2026-12-01T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
- a3
---

# P168: TileLang GEMM 三级缓冲基础 tile（block 128×256、K_L1=64）+ Persistent 静态分核 + AUTO_SYNC 尾块

> 证据来源：tilelang-ascend 开源示例（gemm 目录，torch 对拍 `assert_close` 自检）；本卡为 `draft`：上游示例读数未做逐 trick 隔离 A/B，复现以示例自身自检为准。

## 核心思想

TileLang 在 Ascend 上的 GEMM 最小可信配方是"显式三级缓冲 + 单 Scope('C') + K 分段累加"：

- **L1 装 A/B 块**：`T.alloc_L1((block_M, K_L1), dtype)` 与 `T.alloc_L1((K_L1, block_N), dtype)`，K 维切成 `K_L1=64` 的段循环搬入；
- **L0C 装累加器**：`T.alloc_L0C((block_M, block_N), accum_dtype)`（fp32），Cube 的 mmad 直接在 L0C 上累加；
- **`T.gemm_v0(A_L1, B_L1, C_L0, init=(k == 0))`**：`init` 表达式在 K 循环首段清零 L0C，之后各段纯累加，省掉单独的清零 pass；
- 推荐基准 tile：`block_M=128, block_N=256, K_L1=64`。按 A2/A3 硬件规格核对：L0C=128KB 恰好容纳 128×256 fp32（131072B）；A_L1=128×64×2B=16KB、B_L1=64×256×2B=32KB，远低于 L1≈512KB，给多缓冲留足余量。

**分核两式**：

1. **整除快径**：`T.Kernel(m_num * n_num)` 一核一块，`bx = cid // n_num, by = cid % n_num`，要求 M/N 整除 block；
2. **Persistent 静态派发**：`for bx, by in T.Persistent([T.ceildiv(M, block_M), T.ceildiv(N, block_N)], core_num, cid)` 把任意块数静态铺到 `core_num=24` 个核上，每个核循环领多块，块数不必整除核数，L1/L0C 复用同一套分配。

**尾块与免手写 barrier**：基础版在 `T.copy` 与 `T.gemm_v0` 之间手写 `T.barrier_all()`；developer 尾块版改为编译器托管——`pass_configs` 开 `TL_ASCEND_AUTO_SYNC: True` + `TL_ASCEND_MEMORY_PLANNING: True` 后，同步由 `ascend_sync_insert` pass 自动插入、UB/L1 地址由 memory planning 统一分配，代码里一个 barrier 都不写，且支持任意非整除 M/N/K 的尾块（copy 自动带掩码）。

## 适用场景

- fp16/bf16 输入、fp32 累加的稠密 GEMM（A/B/C 均为 ND 行主序），M/N/K 任意。
- 初次上手 TileLang-Ascend 的算子：先把本配方跑通再叠加流水（`pipeline/gemm_v0_pipeline.py` 的 K 循环 num_stages=3）。
- 不适用：需要转置加载的 int4（见 P169 约束）；FP8 cube（A3 无 FP8 TMATMUL，仅 A5/950 系，见 ops/tilelang/concepts/a3_tile_constraints.md）。

## 验证证据（开源示例自检）

| 示例 | 形态 | 自检 |
|---|---|---|
| example_gemm.py | 整除快径，手写 barrier_all | `torch.testing.assert_close(c, a@b, rtol=1e-2, atol=1e-2)` |
| example_gemm_persistent.py | Persistent 24 核静态派发 | 同上 |
| example_gemm_tail_block_developer.py | AUTO_SYNC+MEMORY_PLANNING，任意 M/N/K | 同上 |

- 本卡为 `draft`：示例读数来自上游仓库 CI/自检，未做同设备背对背隔离 A/B。

## 代码骨架

```python
# === 整除快径（手写 barrier 的基础版）===
@tilelang.jit(out_idx=[-1])
def matmul(M, N, K, block_M=128, block_N=256, K_L1=64, dtype="float16", accum_dtype="float"):
    m_num = M // block_M
    n_num = N // block_N

    @T.prim_func
    def main(A: T.Tensor((M, K), dtype), B: T.Tensor((K, N), dtype), C: T.Tensor((M, N), dtype)):
        with T.Kernel(m_num * n_num, is_npu=True) as (cid, _):
            bx = cid // n_num
            by = cid % n_num
            A_L1 = T.alloc_L1((block_M, K_L1), dtype)
            B_L1 = T.alloc_L1((K_L1, block_N), dtype)
            C_L0 = T.alloc_L0C((block_M, block_N), accum_dtype)
            with T.Scope("C"):
                for k in T.serial(T.ceildiv(K, K_L1)):
                    T.copy(A[bx * block_M, k * K_L1], A_L1)
                    T.copy(B[k * K_L1, by * block_N], B_L1)
                    T.barrier_all()
                    T.gemm_v0(A_L1, B_L1, C_L0, init=(k == 0))
                    T.barrier_all()
                T.copy(C_L0, C[bx * block_M, by * block_N])
    return main

# === Persistent + 编译器托管同步（推荐新代码用这套）===
@tilelang.jit(out_idx=[-1], pass_configs={
    tilelang.PassConfigKey.TL_ASCEND_AUTO_SYNC: True,
    tilelang.PassConfigKey.TL_ASCEND_MEMORY_PLANNING: True,
})
def matmul_persistent(M, N, K, block_M=128, block_N=256, K_L1=64, core_num=24, ...):
    ...
    with T.Kernel(m_num * n_num, is_npu=True) as (cid, _):
        ...
        with T.Scope("C"):
            for bx, by in T.Persistent([T.ceildiv(M, block_M), T.ceildiv(N, block_N)], core_num, cid):
                for k in T.serial(T.ceildiv(K, K_L1)):
                    T.copy(A[bx * block_M, k * K_L1], A_L1)
                    T.copy(B[k * K_L1, by * block_N], B_L1)
                    T.gemm_v0(A_L1, B_L1, C_L0, init=(k == 0))   # 无手写 barrier
                T.copy(C_L0, C[bx * block_M, by * block_N])
```

## 关键修改点

1. **`init=(k == 0)` 是累加清零的唯一时机**：表达式在 K 循环首段为真，L0C 清零；后续段 `init=False` 纯累加。漏掉 init 会把上一块的 L0C 残值算进结果。
2. **L0C 容量是 block_M×block_N 的硬顶**：A2/A3 L0C=128KB，fp32 累加器 128×256 正好占满；想放大 block 只能降 accum 精度（不推荐）或缩小另一维。A5/950 的 L0C=256KB 不要照搬（平台差异见 a3_tile_constraints 概念卡）。
3. **Persistent 的 grid 仍是 `m_num * n_num`**（整除网格），核内 `T.Persistent` 循环领块；`T.ceildiv` 只用于块数计算，避免 `M % block_M != 0` 时 grid 与 ceildiv 不一致。
4. **AUTO_SYNC 与手写 barrier 二选一**：开 `TL_ASCEND_AUTO_SYNC` 后手写 `T.barrier_all()` 会与插入的同步叠加，可能造成多余等待；托管版一个 barrier 都不写。
5. **`T.Scope("C")` 圈定 Cube 侧代码**：L1/L0C 分配与 gemm 都在 C scope 内；epilogue（如 ReLU、量化）进 V scope，跨 scope 同步见 P171 的 cross_flag。

## 常见陷阱

- ❌ **忘记 `init=(k==0)`** → L0C 残值累加，结果偏大且随块数漂移。
- ❌ **block_N 超 L0C 容量仍按 A5 示例照搬 256×256** → A2/A3 编译期/运行期 L0C 溢出。
- ❌ **AUTO_SYNC 下又手写 barrier_all** → 重复同步，性能回退且可能自锁。
- ⚠️ **K_L1 取太小**（如 16）→ 单拍 L1→L0 传输量不足，Cube 等数据；64 是 A2/A3 的经验基准，可按 L0A/L0B=64KB 容量上调。
- ⚠️ **Persistent 的 `core_num` 硬编码 24**：A2/A3 是 24 核；跨平台应从 target 查询而非写死。

## 与相邻策略的关系

- **P46（MatmulImpl 高阶 API）/ P86（内部数据通路调优）**：AscendC C++ 侧的等价物；本卡是同一"三级缓冲 + K 分段"思想的 TileLang DSL 表达，TileLang 任务优先用本卡，AscendC 手写时才走 P46/P86。
- **P104（Matmul 多核切分扩展）**：Persistent 静态派发是 P104 思想在 DSL 侧的默认实现。
- **pipeline/gemm_v0_pipeline.py（K 循环 num_stages=3）**：本卡跑通后再叠加的多缓冲流水示例，属于下一档优化。

## 代码搜索关键词

```bash
grep -nE "alloc_L1|alloc_L0C|gemm_v0|T\.Persistent|TL_ASCEND_AUTO_SYNC|TL_ASCEND_MEMORY_PLANNING" examples/gemm/*.py
```
