---
type: Operator
title: Dense Flash Attention 反向数据链与归约
description: dense 反向的五矩阵公式、GQA 梯度所有权、变长边界、P/dS 转置复用和梯度数值路径。
tags:
- task.design
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/johan_lee/cannbot-skills_1023/blob/e45d70d8b1aa1a111086ba146791298258803520/plugins-official/catlass-op-generator/catlass-cpp-generator/knowledge/operator/flash-attention-grad/flash-attention-grad-patterns.md
  role: primary
- resource: https://gitcode.com/cann/ops-transformer/blob/97e06c5ebb3f6a8d7c7661c40adfe063fd166e45/attention/flash_attn_grad/README.md
  role: supporting
- resource: https://gitcode.com/cann/ops-transformer/blob/97e06c5ebb3f6a8d7c7661c40adfe063fd166e45/attention/flash_attn_grad/docs/torchapi_flash_attn_grad.md
  role: supporting
- resource: https://gitcode.com/cann/catlass/blob/2b6c6a6d5bd26559578cf7e3b2fb64af51f64e52/include/catlass/arch/arch.hpp
  role: supporting
- resource: https://gitcode.com/cann/catlass/blob/2b6c6a6d5bd26559578cf7e3b2fb64af51f64e52/include/catlass/gemm/tile/tile_copy.hpp
  role: supporting
- resource: https://gitcode.com/cann/catlass/blob/2b6c6a6d5bd26559578cf7e3b2fb64af51f64e52/include/catlass/gemm/tile/tile_mmad.hpp
  role: supporting
- resource: https://gitcode.com/cann/catlass/blob/2b6c6a6d5bd26559578cf7e3b2fb64af51f64e52/include/catlass/gemm/tile/ascend950/copy_l0c_to_gm.hpp
  role: supporting
- resource: https://gitcode.com/cann/asc-devkit/blob/bc50e8825e59807694f0a525095adbead5a40d37/include/basic_api/kernel_struct_fixpipe.h
  role: supporting
created_at: '2026-10-20T00:00:00Z'
updated_at: '2026-11-17T07:28:29Z'
platforms:
- '950'
verified:
- by: process:fag-as-built-code-cross-check
  at: '2026-10-20T00:00:00Z'
---

# Dense Flash Attention 反向数据链与归约

## 语义与输入关系

由 Q/K/V、前向输出 O、上游梯度 dO 和前向 LSE 求 dQ/dK/dV。
本族 KV 全选，不接收块稀疏 mask 或反向 metadata 分核表；块稀疏反向另见其家族卡。
来源覆盖 Ascend 950 的 dense 反向，Q/K/V/O/dO 为同种 FP16 或 BF16，LSE 为 FP32。

支持域由当前接口确认；来源包含 BNSD、BSND 与 TND。
TND 的长度数组为 B 个累计终点，段 b 取前后终点之差；BNSD/BSND 的数组表示逐 batch 长度。
布局不能只按形状猜测，TND 的一个任务不能跨两个 sequence 段。
GQA/MQA 中 `Hq = Hkv * group`，query head h 使用 KV head `floor(h/group)`。

## 五矩阵反向

```text
S  = scale * Q @ K^T
P  = exp(S - LSE)
D  = rowsum(dO * O)
dP = dO @ V^T
dS = P * (dP - D)
dQ = scale * dS @ K
dK = scale * dS^T @ Q
dV = P^T @ dO
```

前向 LSE 已给出归一化信息，反向不需要重建 online softmax 的历史 max/sum 状态。
scale 在 S 和 dQ/dK 各自对应的计算处出现；dP、dS 与 dV 不额外乘 scale。
输入中的 O/LSE 必须与同一次前向的 scale 和有效区域一致。

## Query 所有权与共享梯度

一个候选任务拥有 `(batch, query-head, query-block)`，在任务内遍历全部有效 KV 块。
Q/dO 和逐行 D 可在该任务内常驻，K/V 随 KV 块推进。
dQ 由本任务跨 KV 累加；同一 KV 行的 dK/dV 则需要累加所有 query 块与所属 GQA query head 的贡献。
尾 query/KV 块分别使用有效行列，不把补齐行纳入 P/dS 或正式梯度。

## 中间量的存活与布局

P 只依赖 S/LSE，可在 S 就绪后先算，与 dP 生产重叠；dS 才需要 P、dP 和 D 全部就绪。
S 与 dP 的完成分别表达，不能因 S 完成就发布 dP。
P 的最后消费者是 dV，dS 的消费者包括 dQ 和 dK。
S/dP 暂存可在消费后分别让给 dK/dV，dQ 则跨 KV 扫掠保留。
一种流水候选让当前 KV 块的 QK/dP 两次矩阵乘法与上一块的 dV/dQ/dK 三次矩阵乘法交错，
每份 P/dS 保留所属 query/KV 坐标，循环结束后还须完成最后一块的三次梯度计算。

以下为来源中采用输入元素 2 B、累加元素 4 B、Q/dO 各一份、K/V 与 P/dS 各双缓冲时的候选预算：

```text
L1_bytes = 2*(M*D*2) + 4*(N*D*2) + 4*(M*N*2)
L0C_bytes = 2*max(M*N, N*D)*4 + M*D*4
```

预算中的两块临时区分别表达 S→dK 和 dP→dV 的生命周期复用，不是所有实现固定使用三块的要求。
P/dS 在不同梯度计算中需要原视图与转置视图；物理块布局若字节序等价，可复用存储而不再搬运转置。
原视图为 M×N 时，转置视图必须为 N×M；非方块才能有效暴露把两者混用的错误。

## 数值路径

来源中 S/dP、LSE、D、行归约及矩阵累加保持 FP32，P/dS 在后续矩阵乘前窄化到输入 dtype。
提前降低 LSE 或 S 精度会改变接近零的梯度。
FP32 workspace 统一归约并在末尾转换，与按块转成输出 dtype 后累加具有不同的舍入顺序。
dQ 独占不等于三个梯度都可直接低精度输出，GQA 的 dK/dV 尤其要核对跨 head 归约。
原子归约也不等于确定性归约。

重点区分：非方阵 Q/KV、TND 不等长段、GQA/MQA、非方 Tile 的转置视图、尾块以及大 head dimension 下的存储峰值。
S、dP、P、D、dS、dQ/dK/dV 是相应的算子检查点。
