---
type: Optimization
title: 'P167: 行批量化向量 softmax（R 行一次搬入 + 2D AR reduce）'
description: 把 softmax 的循环粒度从“一行一次”改成“R 行一批”：一次连续搬运 R 行、用 Pattern::Reduce::AR 一次算出 R 行的 max/sum，逐行只保留 mask/减 max/归一化等必要标量项，把每行的 barrier 与 GetValue 往返摊薄 R 倍。
tags:
- task.optimization
- topic.compute.normalization
- paradigm.elementwise
- topic.data_movement.memory_access
status: draft
sources:
- resource: https://gitcode.com/sijiaali/cannbot-knowledge/merge_requests/2
  role: evidence
created_at: '2026-11-25T00:00:00Z'
updated_at: '2026-11-26T01:48:34Z'
platforms:
- a2
---

# P167: 行批量化向量 softmax（R 行一次搬入 + 2D AR reduce）

## 核心思想

逐行 softmax 的循环体是：

```cpp
for (row = 0; row < rows; row++) {
    DataCopy(x, gm + row*N, N);            // 1 次 DMA
    Muls(x, x, scale, N);
    Add(x, x, mask, N);
    ReduceMax(max, x, N);                   // V→S 读回
    Adds(x, x, -max, N);
    Exp(x, x, N);
    ReduceSum(sum, x, N);                   // V→S 读回
    Muls(x, x, 1/sum, N);
    DataCopy(gm + row*N, x, N);             // 1 次 DMA
}
```

行数 `rows = B*H*S_pad` 可以到 1.5 万（最大 case 14,592 行）。每行有 2 次 DMA、2 次 V→S 读回、~10 次 `PipeBarrier`；标量与同步开销会把 Vector 的有效吞吐吃掉。

行批量化做四件事：

1. **整块 DMA**：R 行在 GM 上连续（行 stride = N，无 gap），一次 1D copy `blockLen = take*N*4B` 搬入/搬出；只有行间存在 pad/stride 时才退回 `blockCount=R + srcGap/dstGap` 的 2D 形式。
2. **2D AR reduce**：`ReduceMax/ReduceSum<float, Pattern::Reduce::AR>(stat, x, tmp, shape={R,N}, true)` 一次产出 R 行的统计量，替代 R 次 `ReduceMax`。
3. **逐行只保留必要 op**：scale/mask 的 `Muls/Add`、`Adds(-max_i)`、`Exp`、`Muls(1/sum_i)` 仍是 per-row（每行 mask/max/sum 不同），但不再附带 per-row 的 DMA 与 reduce；这些 op 在 V pipe 上 in-order 执行，之间不需要 barrier。
4. **barrier/GetValue 摊销**：只在 2D reduce 后做一次 `PIPE_ALL` 读回 R 个统计量，而不是每行一次。

kernel 头注释量化：R=8 时，barrier 与 scalar `GetValue` 从“每行 ~10+2 次”降到“每 8 行 ~12+16 次”。

适用前提：行在 GM 上连续（`[rows, N]` 行主序），行间无依赖，N 不大到 `R*N` 放不进 UB。不适用于 ragged 行或行内需要跨行交互的 softmax 变体。

## 适用场景

- 行在 GM 上连续（`[rows, N]` 行主序）、行间无依赖，`R*N` 能放进 UB。
- softmax 的每行 mask/统计量不同，不能靠 broadcast 一个标量；需要 2D DMA + 2D AR reduce 把 barrier/GetValue 摊薄。
- 不适用于 ragged 行或行内需要跨行交互的 softmax 变体。
- 若 S 已物化且被多遍扫描，优先看整行单载的 softmax 策略（同族，本批未纳入）；本卡侧重逐行循环的批量化，不改变 S 的扫描遍数。

## 验证证据（实测）

全量 case、同设备背对背、task-time 口径：

| 算子 | 场景 | 全量 case | 设备时长（asc / ref） | geomean（vs PyTorch） |
|---|---|---|---|---|
| 25_StridedAttention | 行批量化向量 softmax；无单独子集 | 50/50 | 180.72 / 272.58 us | 1.5083× |

- 本卡为 `draft`：归档包没有逐 trick 隔离 A/B，上表是算子级读数，不能当作本卡策略的隔离收益。
- 同一算子的其他策略改动（本批纳入 P167）共享该算子级读数；子集差异与 dtype/shape 混杂，只说明方向。
- 证据来自原分析环境的优化归档实现；当前工作副本未包含该归档集，复现前需补齐。

## 代码骨架

```cpp
// R=8 行一批
constexpr int64_t ROW_BATCH = 8;
for (int64_t r = slot * ROW_BATCH; r < rows_; r += stride * ROW_BATCH) {
    const int64_t take = (rows_ - r) < ROW_BATCH ? (rows_ - r) : ROW_BATCH;
    // 一次搬入 R 行（行间连续，1D 整块 copy）
    DataCopyExtParams cpIn{1, take * n * sizeof(float), 0, 0, 0};
    DataCopyPad(xf, scGm_[r * n_], cpIn, pp);

    // 每行只做 scale + mask 的 Add
    for (i = 0; i < take; i++) {
        Muls(xf[i * n_], xf[i * n_], scale_, n);
        Add(xf[i * n_], xf[i * n_], mbf[(((r + i) % n_) % stride_) * n_], n);
    }
    // 2D AR reduce：R 行 max 一次出
    const uint32_t shape[2] = {take, n};
    ReduceMax<float, Pattern::Reduce::AR>(stat, xf, reduceTmp, shape, true);
    for (i = 0; i < take; i++) {                       // 逐行减 max + Exp
        Adds(xf[i * n_], xf[i * n_], -stat.GetValue(i), n);
        Exp(xf[i * n_], xf[i * n_], n);
    }
    ReduceSum<float, Pattern::Reduce::AR>(stat[16], xf, reduceTmp, shape, true);
    for (i = 0; i < take; i++) Muls(xf[i * n_], xf[i * n_], 1.0f / stat[16].GetValue(i), n);
    // 一次 2D 搬出
    DataCopyPad(pGm_[r * n_], xf, cpOut);
}
```

## 关键修改点

1. **R 的选择**：R 受 UB 约束。N 是 `S_pad`（本 case 集 ≤ 912），R=8 时 `xfBuf + reduceBuf = 2*R*N*4B ≈ 57KB`；再加压缩 mask（≤40KB）合计约 97KB，仍在 192KB UB 内。R 增大 → 每次 DMA 更大、barrier 摊销更好，但 UB 线性增长（N=912、R=16 时仅 xf+reduce 就约 114KB，再加 mask 已接近上限），且尾块浪费（`R - take`）也增大；具体 R 要按 N 与 mask 大小实测。
2. **`take` 尾批**：`take = min(R, rows - r)`；2D 的 `shape[0]` 和 DMA 的 `blockCount` 都用 `take`，不能固定 R（会越界/写脏）。
3. **2D AR reduce 的 temp 是 `R*N`**：必须分配 `ROW_BATCH*N*4B` 的 reduce temp。这是与逐行 reduce（temp 只需 N）最大的 UB 差异；N 大时要先算 UB 预算。
4. **AR 的输出布局与逐行 API 不同**：本实现用 `stat.GetValue(i)`（连续 R 个）；若改用逐行 `ReduceMax`，结果通常按 `stat[r*8]` 的 8 元素步长排布。换 API 时必须核对输出布局，不能照搬索引。
5. **V→S 读回仍需 barrier**：`ReduceMax/ReduceSum` 之后、`stat.GetValue` 之前必须 `PipeBarrier<PIPE_ALL>`；批量只减少次数，不消除依赖。
6. **逐行 op 之间不要插多余 barrier**：PER-ROW 的 `Muls/Add/Adds/Exp` 在 V pipe 上是 in-order 的 RAW 链，之间不需要 barrier；只在 2D reduce 之后、`stat.GetValue` 之前需要 `PIPE_ALL`。
7. **mask 的 per-row 部分保留**：压缩 mask 每行不同（行索引 `((r+i) % S_pad) % period`），不能提到块级；能在循环外构建的 bias 只构建一次。
8. **与搬出的配合**：`DataCopyPad` 用 `blockCount=1, blockLen=take*n*4B`（行连续无 gap）；若输出行有 pad/stride，要改成 `blockCount=take` + `dstGap`。

## 常见陷阱

- ❌ **固定 `blockCount=R` 而不处理尾批** → 最后一批越界读/写。
- ❌ **2D AR 的 temp 只按 N 分配** → 归约写越界，UB 踩踏。
- ❌ **把 `stat.GetValue(i)` 当成 `stat[i*8]`**（或反过来）→ 读到相邻统计量，结果错。
- ❌ **reduce 后不加 `PIPE_ALL` 就读 `GetValue`** → scalar 读到旧值；这是“单独跑对、连续跑错”的典型来源。
- ❌ **`Exp` 放在 `Adds(-max)` 之前** → 数学顺序错（必须先减 max 再 exp）。
- ❌ **R 太大** → UB 溢出或尾批浪费；N=912 时 R=8 的 xf+reduce 约 57KB、加 mask 约 97KB，R=16 已接近 192KB 上限。
- ⚠️ **AR reduce 的行宽对齐**：`Pattern::Reduce::AR` 对行宽/对齐有要求；N=Sp 是 16 元素 fp32=64B，天然对齐；换 dtype/N 要重新核对。
- ⚠️ **不要在这个 kernel 里把 MTE2 预取与 V 计算流水化**：该实现的经验是 MTE/V 并发会留下面板的零条带，最终采用串行 + 更大的行块；行批量化不等于“必须流水化 DMA”。
- ⚠️ **`stat` 的复用**：`stat` 前 R 个用于 max、`stat[16]` 起用于 sum；两段不能重叠，偏移要按 buffer 大小核对。

## 与相邻策略的关系

- **长 KV 整行单载 softmax（同族，本批未纳入）**：**重点区分**——本卡把 R 行一批搬入、用 2D AR reduce 摊薄每行的 DMA/barrier/GetValue；该策略把整行载入 UB 后把 S 的 3 遍扫描压成 1 遍。两者共享“行批量化”机制；本卡的 2D AR reduce 可以直接替换该策略里的逐行 ReduceMax/ReduceSum。选择：S 未物化/流式读 → 本卡；S 已物化且被 3 遍扫描 → 整行单载策略；两者可叠加。
- **P99（BroadCast + 批量向量运算）**：区别——P99 依赖每行标量相同（broadcast）；P167 的每行 mask/统计量不同，改的是循环粒度而不是广播。关联——P99 适用于可广播的 per-row 标量，P167 适用于不可广播的 per-row 向量。
- **P84（Vector 效率模式）/ P109（多轴 reduction tiling）/ P68（低延迟 reduce）**：区别——P84/P109/P68 是通用的向量效率/归约 tiling；P167 是 softmax 行批量化 + 2D AR reduce 的具体配方。关联——P167 的 2D reduce 遵循 P109 的多轴 tiling，barrier 纪律复用 P84。
- **P119（online softmax）/ P38（softmax state resident）**：区别——P119 是 KV 流式 online；P38 是状态常驻。关联——P167 在 S 侧做行批量化，若 KV 也流式则先 P119，再把行批量化叠在 softmax 收尾上。

## 代码搜索关键词

```bash
grep -nE "ROW_BATCH|takeU \* n|ReduceMax<.*Pattern::Reduce::AR|ReduceSum<.*Pattern::Reduce::AR" kernel/op_kernel/*.cpp
grep -nE "GetValue|PipeBarrier<PIPE_ALL>|InitBuffer\(.*Buf" kernel/op_kernel/*.cpp
grep -nE "Muls\(xf\[|Exp\(xf\[|Adds\(xf\[" kernel/op_kernel/*.cpp
```
