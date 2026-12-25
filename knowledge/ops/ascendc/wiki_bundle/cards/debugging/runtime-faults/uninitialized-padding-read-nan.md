---
title: 读到未初始化的 pad 行与未清零的 workspace 槽：NaN 污染归约与偶发崩溃
summary: 按对齐尺寸分配 UB tile、按有效行列搬运时，对齐补出的 pad 行从未写入，pattern 归约按 padded srcShape 全量读取，NaN 进入 max 和 sum；多槽流水 workspace 只清一个槽时，其余槽的 padded 行残留旧值，偶发崩溃或精度错。处理：归约前整 tile 预填恒等元（max 填 -inf、sum 填 0），workspace 覆盖所有槽的被读区域。
use_when:
  - 大 R 用例精度失败、first fail @ elem 0，打印归约输出 lane 见 p1=nan p2=nan p3=nan
  - 行 sum 远超 Σexp(x-m) ≤ R 的上界，或行 max 卡在首块 partial 不随后续块增长
  - 同 shape 两个 case 一个崩一个不崩、本地不复现；workspace 紧凑写 [0, validCount)、整块读
platforms: [950, a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, domain/memory-layout, symptom/wrong-result, symptom/precision-mismatch, symptom/crash, mechanism/uninitialized-memory, mechanism/nan-propagation, technique/prefill-identity, api/ReduceMax, api/Duplicate, api/DataCopyPad, tool/printf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ar_reduce_pad_rows_identity_prefill.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p139_multi_slot_workspace_zero_init.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p139_multi_slot_workspace_zero_init.md
---

# 读到未初始化的 pad 行与未清零的 workspace 槽：NaN 污染归约与偶发崩溃

## 适用条件

- 两类"写了的区域小于读的区域"：按对齐尺寸分配 UB tile、按有效行列搬运、再对 padded srcShape 做 pattern 归约的 reduce kernel；多槽（预发射）流水里一次性零初始化只覆盖部分槽的 workspace。
- pad 行形态在 Ascend950PR（arch35）、CANN 9.2.0 实测；多槽 workspace 形态在 910c（a3）上以 SparseFlashAttention 的随机崩溃实测，修复后连续 3 轮 20/20 稳定收口。
- 快表路径（R 全载、无 pad 行）不触发；直接对原始输入求和且无 exp 变换的 sum 不能预填 -inf（见要点）。

## 要点

**判别一：pad 行 NaN。** 大 R（三趟）用例失败、`first fail @ elem 0`、编译与调用无报错时，用 PRINTF 打印归约输出 dst 的前 aUbFactorAlign 个 lane：有效行 lane 数值正常、pad 行 lane 是 nan 即中招。行 sum 用上界判据 `s0 > R`（softmax 里 Σexp(x-m) ≤ R）比"max 应该多大"可靠，用例输入范围不同时 partial 接近 0 未必异常。机制：CopyIn 只写有效行，DataCopyPad 的 paddingValue 只补有效行内的尾，对齐补出的 pad 行（validARows..aUbFactorAlign-1）从未写入；AR 归约按 padded srcShape 全量读取，未初始化位型按 float 解释常为 NaN，max 的比较对 NaN 恒取旧值（卡在首块 partial），exp(NaN-m)=NaN 使 sum 发散。

**处理：整 tile 预填归约恒等元。** 逐行搬运之前先用 Duplicate 填满整个对齐 tile，再加 `PipeBarrier<PIPE_ALL>` 保证写可见；有效区随后被 DataCopyPad 覆盖，恒等元只残留在 pad 区：

```cpp
auto t = preInBuf_.Get<T>();
AscendC::Duplicate(t, NegInfDType(),
    static_cast<int32_t>(aUbFactorAlign * rUbFactorAlign));
AscendC::PipeBarrier<PIPE_ALL>();
```

恒等元按归约语义选：max 填 -inf；Sub+Exp 之后的 sum 填 -inf（经 exp 变 0）；直接对原始输入求和的 sum 必须填 0，填 -inf 会把和打成 -inf；ReduceMin 应填 +inf（未实测）。bf16 的 -inf 用位桥构造（0xFF80 经 union 重解释），不用标量 cast。参数形态用带显式 sharedTmpBuffer 的五参归约：不带 sharedTmpBuffer 的四参 ReduceMax 实测更差（36/46 且 6 个 aclnn-FAIL）；srcShape 传 align 值并配 srcInnerPad=true，传有效宽度加 false 会让归约按连续内存读、把 pad 列当数据（27/46）。

**判别二：多槽 workspace 的残留槽。** 双槽（预发射）流水里一次性零初始化只填了 slot0 的 K/V，后续槽的 padded 行 [validCount, tileDim) 从未初始化；gather 只写紧凑的 [0, validCount)，消费方（AIC GEMM、softmax）读整个 tile 宽度，残留 NaN 或 inf 位型经 Q·K^T 放大成输出 NaN，表型是偶发崩溃或精度错，内容随机、本地与服务端表现不同。判别：同 shape 两个 case 一个崩一个不崩、失败不随 shape 稳定复现时，先列"写入范围 < 读取范围"的槽，再查数据越界。处理：零初始化遍历全部槽，并对消费方直接读取的 score、prob 等 padded 区域一并清零；零填充开销实测小于 1%，连跑 3 轮 20/20 稳定即收口。

**审读清单。** InitBuffer 尺寸用的对齐因子与搬运实际写入范围之差就是未初始化区；srcShape 传 align 还是 valid、srcInnerPad 是否配套；多槽结构逐槽、逐缓冲画覆盖矩阵，任何被整块读的 padded 区域都要有确定值。

## 验证与边界

- 实测（950PR，CANN 9.2.0）：预填 -inf 前后 38/46 变 46/46，探针显示 pad 行 lane 从 nan 变 -inf；UT 51/51。
- 实测（910c，即 a3）：SparseFlashAttention K/V 全槽加 prob 零填充后连续 3 轮 20/20、无 NaN 抖动，性能损失小于 1%。
- 未验证：其他归约 pattern（SA 等）的同类风险按机制推断；ReduceMin 预填 +inf 未实测；NaN 从 pad 行传播到有效行累加值的确切实现路径未追到归约实现层。
- isReuseSource=true 实测无变化；改 tiling UB 预算修不了这类失败，UB 溢出不是该类精度错的成因。
- 会被全部写满的 workspace 不必预清零，预清零只针对"紧凑写、整块读"的缓冲，见关联卡片。

## 来源与关联

- 来源：ar_reduce_pad_rows_identity_prefill.md（`ops/ascendc/runbooks/precision/`），支持 pad 行 NaN 的判别探针、恒等元预填配方与负尝试清单。
- 来源：p139_multi_slot_workspace_zero_init.md（contrib 的 runbooks/performance/ 与 optimizations/evolution_strategies/cards/ 下同名两份），支持多槽 workspace 残留槽的判别与全槽零初始化。
- DataCopyPad 的补齐与残留 UB 另见 [DataCopyPad 32B 打包偏移与首次 launch 残留 UB](datacopypad-packing-first-garbage.md)；会被全部写满的 workspace 用 empty 替代 zeros 见 [全写满的 workspace 不必 memset](../../optimization/memory-and-cache/avoid-memset-written-workspace.md)。
