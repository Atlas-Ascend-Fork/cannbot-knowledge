---
type: Optimization
title: 'P170: TileLang SFA GQA 的 REPLICATE_H 头拆分（head_kv>64 → 64/block）与 L1/L0C/UB 三级分配'
description: TileLang 写稀疏 FlashAttention GQA 的配方：head_kv 超过 64 时设 REPLICATE_H = head_kv//64 把同一批 Q head 复制到多核、每核只算 H_per_block=64 个 head，Vector 侧再按 v_block=H_per_block/2 分两半；UB 分配按 32B 对齐（ub_len=max(32/elem_bytes, v_block)）；任务网格是 batch×seq×REPLICATE_H×kv_group 四维压一维；L1 存 q/kv/acc_s、L0C 存 acc_s 与 acc_o 两个累加器、UB 存 online softmax 状态（m_i/sumexp/acc_o 的 v_block 份）；中间量全部外置 4 块 workspace。
tags:
- task.design
- task.implementation
- topic.attention
- topic.memory
- topic.alignment
status: draft
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/sparse_flash_attention/example_sparse_flash_attn_gqa.py
  role: evidence
created_at: '2026-12-01T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
- a3
---

# P170: TileLang SFA GQA 的 REPLICATE_H 头拆分（head_kv>64 → 64/block）与 L1/L0C/UB 三级分配

> 证据来源：tilelang-ascend 开源示例（sparse_flash_attention 目录，torch 对拍自检）；本卡为 `draft`：上游示例读数未做逐 trick 隔离 A/B，复现以示例自身自检为准。

## 核心思想

GQA 形态的稀疏 FlashAttention（SFA）里，一个 KV 组要服务 `head_kv` 个 query head。TileLang 示例的拆法：

- **REPLICATE_H 头拆分**：`head_kv > 64` 时 `REPLICATE_H = head_kv // 64`，否则为 1。同一批 head 被复制到 REPLICATE_H 个核上，每核只算 `H_per_block = 64` 个 head——64 是 Cube 单 GEMM 的 M 维舒适区，H 再大 L0C 放不下两个累加器；
- **Vector 侧再劈一半**：`v_block = H_per_block // 2`，两个 Vector 核各处理 32 个 head 的 softmax/累加；
- **UB 32B 对齐**：softmax 状态向量长度 `ub_len = max(32 // (accum_dtype.bits // 8), v_block)`——即使 v_block=4 也至少按 32B 对齐的长度分配，避免 UB 拷贝对齐异常；
- **任务网格四维压一维**：`block_num = batch * seq_len * REPLICATE_H * kv_group`，核内用 `bx=cid % (seq*REPLICATE_H)`（S）、`by=cid // (seq*REPLICATE_H) % batch`（B）、`bz = ... % kv_group`（H）拆回逻辑坐标；
- **三级分配各司其职**：L1 存 `q_l1[H_per_block, D]`、`kv_l1[BI, D]`、`acc_s_l1[H_per_block, BI]`；L0C 存 `acc_s_l0c`、`acc_o_l0c` 两个 fp32 累加器；UB 存 online softmax 全部状态（`acc_o[v_block, D]`、`m_i`、`m_i_prev`、`sumexp`、`acc_s_ub`、`acc_s_ub_`、`sumexp_i_ub`）；
- **中间量外置 workspace**：`workspace_idx=[4, 5, 6, 7]` 四块（kv 收集、acc_s 的 fp32/dtype 两份、acc_o），`@tilelang.jit` 声明为输出外置，避免与 UB/L1 常驻量争地址；
- **topk 断言**：`topk % block_I == 0`，否则 index=0 的 padding 会加载错误 KV（示例头部 assert 明确）。

## 适用场景

- GQA/MQA 形态的稀疏 attention（paged/topk KV），head_kv 大（>64）且每 KV 组 head 数整除 64。
- D=128 左右的 head dim，BI=64 的 index 分块。
- 不适用：head_kv ≤ 64 的小头数（REPLICATE_H=1 即可，拆分会浪费核）；head_kv 非 64 整除（需先 padding 或改用别的不均匀拆分）。

## 验证证据（开源示例自检）

| 示例 | 形态 | 自检 |
|---|---|---|
| example_sparse_flash_attn_gqa.py | REPLICATE_H 拆分 + 三级分配 + 4 块 workspace | sfa_golden.py torch 参考对拍 |

## 代码骨架

```python
REPLICATE_H = head_kv // 64 if head_kv > 64 else 1
H_per_block = head_kv if REPLICATE_H == 1 else 64
v_block = H_per_block // 2
ub_len = max(32 // (DataType(accum_dtype).bits // 8), v_block)  # UB 32B 对齐

block_num = batch * seq_len * REPLICATE_H * kv_group

with T.Kernel(block_num, is_npu=True) as (cid, vid):
    bx = cid % (seq_len * REPLICATE_H)                    # S
    by = cid // (seq_len * REPLICATE_H) % batch           # B
    bz = cid // (seq_len * REPLICATE_H) // batch % kv_group  # H

    q_l1     = T.alloc_L1([H_per_block, D], dtype)
    kv_l1    = T.alloc_L1([BI, D], dtype)
    acc_s_l1 = T.alloc_L1([H_per_block, BI], dtype)
    acc_s_l0c = T.alloc_L0C([H_per_block, BI], accum_dtype)
    acc_o_l0c = T.alloc_L0C([H_per_block, D], accum_dtype)

    acc_o    = T.alloc_ub([v_block, D], accum_dtype)      # online softmax 状态
    sumexp   = T.alloc_ub([ub_len], accum_dtype)
    m_i      = T.alloc_ub([ub_len], accum_dtype)
    m_i_prev = T.alloc_ub([ub_len], accum_dtype)
    indices_ub_ = T.alloc_ub([BI], indices_dtype)
    kv_ub    = T.alloc_ub([D], dtype)
    acc_s_ub  = T.alloc_ub([v_block, BI], accum_dtype)
    acc_s_ub_ = T.alloc_ub([v_block, BI], accum_dtype)
    sumexp_i_ub = T.alloc_ub([ub_len], accum_dtype)
```

## 关键修改点

1. **`REPLICATE_H` 的整除前提**：`head_kv % 64 == 0` 才能均匀拆；非整除时要么 pad 到 64 倍数、要么退化为 REPLICATE_H=1，不能四舍五入。
2. **UB 32B 对齐用 max 兜底**：`ub_len = max(32 // elem_bytes, v_block)`——v_block 小的配置下，对齐长度反而更大，分配按 ub_len、逻辑只用前 v_block 个；漏了这个 max 会在小配置下触发 UB 拷贝对齐错误。
3. **两个 L0C 累加器是 L0C 预算的大头**：`acc_s_l0c[64,64] fp32=16KB + acc_o_l0c[64,128] fp32=32KB`；H_per_block 放大到 128 时 acc_o_l0c 就到 64KB，两个累加器+L1 转置会逼近 A2/A3 的 128KB L0C 上限——这是 64/block 拆分的根本动机。
4. **workspace 维度压平**：示例把 `[*block_num, ...]` 四维注释改写为 `T.Tensor([block_num, ...])` 压平形式，索引统一 `cid` 基址，避免多维 strided workspace 的地址计算开销。
5. **`vid` 与 `v_block` 配对**：Vector 侧一半 head 的偏移是 `vid * v_block`；H_per_block=64 时两 V 核各 32 head，写错会算重复 head。

## 常见陷阱

- ❌ **`topk % block_I != 0` 不处理** → padding index=0 加载错误 KV（示例 assert 已挡，自定义改动时勿删）。
- ❌ **UB 分配漏 32B 对齐 max** → 小 v_block 配置下 UB copy 报错。
- ❌ **REPLICATE_H 拆分后 grid 仍按 head_kv 算** → block_num 少乘 REPLICATE_H，部分 head 漏算。
- ⚠️ **acc_s 需要 dtype/fp32 两份 workspace**：L0C 出来是 fp32，但下一步 gemm 要 dtype 输入，两份都外置；省一份会导致精度或类型错误。
- ⚠️ **L1 的 acc_s_l1 与 L0C 的 acc_s_l0c 并存**：L0C 累加结果先落 L1 再进 UB 做 softmax，三级各有角色，不能合并省掉 L1 中转。

## 与相邻策略的关系

- **P140（MLA 的 M-tile 放大到 qHeads，UB/L0 自适应）**：同族思想——单 GEMM 的 M 维 = 共享同一 KV 的 query 行数；P140 是 AscendC 侧按 UB/L0 自适应放大，本卡是 DSL 侧按 64/block 均匀拆分，方向相反（一个放大一个限顶），选择取决于 head 数与 L0C 预算。
- **P116（GQA grouped M head merge）**：P116 把多 head 合并进 M 维；本卡在 head 超 64 时拆到多核，两者是同一 M 维容量约束的两端。
- **P142（Attention UB 常驻 O 累加器）**：本卡的 `acc_o` UB 常驻与 P142 同机制，DSL 侧表达。
- **P119（online softmax）**：UB 内 m_i/sumexp 的 online 更新遵循 P119。

## 代码搜索关键词

```bash
grep -nE "REPLICATE_H|H_per_block|v_block|ub_len|alloc_L1|alloc_L0C|alloc_ub|workspace" examples/sparse_flash_attention/example_sparse_flash_attn_gqa.py
```
