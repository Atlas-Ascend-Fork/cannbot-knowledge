---
type: Optimization
title: 'P171: TileLang Lightning Indexer 手动 C/V Scope 分离 + FIX cross_flag 跨核同步 + copy 融合 ReLU'
description: TileLang 写 Lightning Indexer 的配方：Cube 侧 with T.Scope("C") 内 Q_L1/K_L1 进 L1、T.gemm_v0(Q, K, C_L0, transpose_B=True, init=True) 打分，T.copy(C_L0, out, enable_relu=True) 在搬运路上融合 ReLU 激活，随后 T.set_cross_flag("FIX", 0) 发完成信号；Vector 侧 with T.Scope("V") 内 T.wait_cross_flag(0) 等 Cube 结果，做 reduce/weight 加权/topk 选择；pass_configs 开 TL_ASCEND_MEMORY_PLANNING 让生命周期不重叠的 UB buffer 复用同段地址，压 UB 占用。
tags:
- task.design
- task.implementation
- topic.attention
- topic.implementation.synchronization
- topic.programming_model.execution_unit.cube
- topic.programming_model.execution_unit.vector
status: draft
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/lightning_indexer/example_lightning_indexer.py
  role: evidence
created_at: '2026-12-01T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
- a3
---

# P171: TileLang Lightning Indexer 手动 C/V Scope 分离 + FIX cross_flag 跨核同步 + copy 融合 ReLU

> 证据来源：tilelang-ascend 开源示例（lightning_indexer 目录，torch 对拍自检）；本卡为 `draft`：上游示例读数未做逐 trick 隔离 A/B，复现以示例自身自检为准。

## 核心思想

Lightning Indexer（DeepSeek DSA 的打分选块算子）是"Cube 打分 + Vector 选择"的典型 CV 混合算子。TileLang 示例用手动 C/V 分离表达：

- **C scope（Cube 核）**：`Q_L1 = T.alloc_L1((BLOCK_M, BLOCK_K))`、`K_L1 = T.alloc_L1((BLOCK_N, BLOCK_K))`，`C_L0 = T.alloc_L0C((BLOCK_M, BLOCK_N), calc_dtype)`；打分 GEMM 用 `T.gemm_v0(Q_L1, K_L1, C_L0, transpose_B=True, init=True)`（K 以 [N,K] 布局直接转置加载，免 host 侧转置）；
- **copy 融合 ReLU**：`T.copy(C_L0, out, enable_relu=True)` 在 L0C→目标的搬运路上顺带做 ReLU，省掉一次独立的 UB 逐元素激活 pass；
- **FIX cross_flag 跨核同步**：Cube 侧完成后 `T.set_cross_flag("FIX", 0)`（FIX pipe 事件 0），Vector 侧 `T.wait_cross_flag(0)` 才开始读打分结果——这是 C/V 两个执行单元之间的硬同步点，事件 id 必须配对；
- **V scope（Vector 核）**：`mm_res_ub` 读打分结果，与 `weight_ub` 加权、`reduce_tmp_ub`/`reduce_g_ub` 做归约，`score_accum_ub` 累积，最后 `topk_dst_ub/topk_index_ub/output_ub` 做 topk 选择（output 是 int 索引）；
- **MEMORY_PLANNING 复用 UB**：`pass_configs` 开 `TL_ASCEND_MEMORY_PLANNING: True` 后，编译器按 buffer 生命周期做地址分配，生命周期不重叠的 buffer 复用同段 UB，显著压低 UB 占用——手动分配时这些 buffer 会各自占位；
- **score 的 ReLU 也可在 host/torch 侧**（示例末尾 `score_1 = score_1.relu()` 的参考实现），kernel 内 enable_relu 与之等价，选一边即可，不要两边都做。

## 适用场景

- CV 混合算子：前段 GEMM（Cube）+ 后段逐元素/归约/选择（Vector），且两段有硬依赖（Vector 必须等 Cube 结果）。
- 需要搬运路上融合激活（ReLU 等逐元素 op）的场景。
- 不适用：纯 Cube 或纯 Vector 算子（不需要 cross_flag）；两段无依赖可并行的场景（等 flag 反而串行化）。

## 验证证据（开源示例自检）

| 示例 | 形态 | 自检 |
|---|---|---|
| example_lightning_indexer.py | C/V 分离 + FIX cross_flag + enable_relu + MEMORY_PLANNING | torch 参考（matmul→relu→加权→topk）对拍 |
| example_lightning_indexer_dynamic_shape.py | 同配方的动态形状变体 | 同上 |

## 代码骨架

```python
@tilelang.jit(pass_configs={
    tilelang.PassConfigKey.TL_ASCEND_MEMORY_PLANNING: True,
})
def lightning_indexer(...):
    @T.prim_func
    def main(...):
        with T.Kernel(..., is_npu=True) as (cid, vid):
            with T.Scope("C"):                       # Cube 侧
                Q_L1 = T.alloc_L1((BLOCK_M, BLOCK_K), input_dtype)
                K_L1 = T.alloc_L1((BLOCK_N, BLOCK_K), input_dtype)
                C_L0 = T.alloc_L0C((BLOCK_M, BLOCK_N), calc_dtype)
                ...
                T.gemm_v0(Q_L1, K_L1, C_L0, transpose_B=True, init=True)
                T.copy(C_L0, out, enable_relu=True)   # 搬运路融合 ReLU
                T.set_cross_flag("FIX", 0)            # 通知 Vector：打分就绪

            with T.Scope("V"):                       # Vector 侧
                mm_res_ub   = T.alloc_ub((VECTOR_BASEG, VECTOR_BASEN), calc_dtype)
                weight_ub   = T.alloc_ub(VECTOR_BASEG, calc_dtype)
                reduce_tmp_ub = T.alloc_ub((VECTOR_BASEG, VECTOR_BASEN), calc_dtype)
                reduce_g_ub = T.alloc_ub(VECTOR_BASEN, calc_dtype)
                score_accum_ub = T.alloc_ub(S2, calc_dtype)
                topk_dst_ub   = T.alloc_ub(2 * TOP_K, calc_dtype)
                topk_index_ub = T.alloc_ub(TOP_K, calc_dtype)
                output_ub     = T.alloc_ub(TOP_K, "int")
                T.wait_cross_flag(0)                  # 等 Cube 打分
                ...                                   # 加权/归约/topk
    return main
```

## 关键修改点

1. **cross_flag 的事件 id 必须成对**：`T.set_cross_flag("FIX", 0)` 与 `T.wait_cross_flag(0)` 的 id 一致；多组 C/V 交互时用不同 id（0/1/2…）区分，id 错配会自锁或读到未就绪数据。
2. **`transpose_B=True` 是 gemm_v0 的合法选项**（fp16/bf16 的 L1→L0 加载有转置模式）；但 int4 例外——见 P169 的硬约束。
3. **`enable_relu` 只在 copy 出口生效**：激活融合在搬运路上；若后续还要对同一数据做别的逐元素 op，ReLU 之后的中间值不再可得，需要规划好融合顺序。
4. **MEMORY_PLANNING 与手动 UB 分配互斥**：开了 planning 就不要假设两个 buffer 地址不同（可能复用）；依赖"两 buffer 同时有效"的代码必须确认生命周期重叠，否则被规划器复用踩数据。
5. **C/V Scope 的 buffer 归属**：L1/L0C 分配只在 C scope 合法，UB 分配只在 V scope 合法；跨 scope 传递靠 GM/workspace 或 cross_flag 约定的共享区，不能直接引用对方 scope 的 buffer。

## 常见陷阱

- ❌ **set/wait cross_flag 的 id 不配平** → 自锁或数据竞争（"单独跑对、连续跑错"的典型）。
- ❌ **Vector 侧漏写 `T.wait_cross_flag(0)`** → 读到 Cube 未完成的打分，结果随机错。
- ❌ **ReLU 在 kernel 内 enable_relu 与 torch 参考侧各做一次** → 双激活不等价（ReLU 幂等但与其他 op 组合时顺序错）。
- ⚠️ **FIX pipe 同步语义**：`set_cross_flag("FIX", …)` 绑的是 FIX（L0C→搬运）pipe 事件，与 MTE/V 事件不同族；需要 MTE2 就绪时不能用 FIX flag 替代。
- ⚠️ **combineCV 替代手写**：`TL_ASCEND_AUTO_CV_SYNC + TL_ASCEND_AUTO_CV_COMBINE` 可用编译器自动缝合 C/V（见 P169 的量化 GEMM），手写 Scope+cross_flag 与 combineCV 二选一，混用会产生重复同步。

## 与相邻策略的关系

- **P163（attention 分阶段 launch 的 Cube/AIV 分工）**：P163 讲"分多个 launch"的编排；本卡是"单 launch 内 C/V Scope 分离 + cross_flag"，两者是同一 CV 分工思想在 launch 粒度上的两种取舍——单 launch 省打包开销、多 launch 边界更清晰。
- **P28（自定义 HardEvent 生产者-消费者）/ P29（AIC-AIV CrossCore Sync）**：AscendC C++ 侧的等价同步原语；`set/wait_cross_flag` 是它们在 TileLang DSL 的映射。
- **P172（手工 set_flag/wait_flag 流水）**：cross_flag 管 C/V 跨核，P172 的 set_flag/wait_flag 管同核 pipe 间（mte2→v→mte3）；两者互补。

## 代码搜索关键词

```bash
grep -nE "Scope\(\"C\"\)|Scope\(\"V\"\)|set_cross_flag|wait_cross_flag|enable_relu|MEMORY_PLANNING" examples/lightning_indexer/*.py
```
