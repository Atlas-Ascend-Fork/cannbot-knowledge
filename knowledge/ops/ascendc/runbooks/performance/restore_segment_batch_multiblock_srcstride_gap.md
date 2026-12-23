---
type: "Runbook"
title: "restore 分段批处理：srcStride 按块间间隙合并 sg 条小搬运"
description: "restore 每段一条小搬运，段数越多指令越多；用一条 blockCount=sg 的多块载入 + 一条连续 store 替代，并在 S8==S、S%8==0、间隙可入 uint16 时启用，小 shape 相对提升 33%。"
tags: [task.optimization, topic.data_movement.data_copy, topic.data_movement.memory_access, topic.alignment]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---

# restore 分段批处理：srcStride 按块间间隙合并 sg 条小搬运

## 现象

在 Ascend310P3 上优化 WeightedPermuteMLP 的 Stage-6。完成 acast 的 16×16 瓦片化后，逐算子画像显示 restore 成为一个 256 通道小 shape 用例的第一大向量开销（约 28%），另一 512 通道用例约 14%。restore 的数据流是把 GEMM 输出按段（seg）还原成 hE/wE 平面：对每个 item，先载入 c 平面一行（连续），再对每个段 sd 载入 h 段与 w 段（每段 S 个 float、128 B 级），最后写回。段数 `sg` 在该用例是 8，因此每个 item 需要 8 条 h 载入 + 8 条 w 载入 + 16 条小 store；每核的指令数随 sg 线性增长，而每段只有 128 B，DMA 事务开销远大于字节。

关键点是 `srcStride` 的语义：它表示**块与块之间的间隙**，不是"下一个块的起点"，也不是"重复读"。因此只要段间间隙能用一个 uint16 表示，就可以把 sg 条小搬运合并成一条 `blockCount=sg` 的多块载入，目标地址是连续的一行。

## 适用场景

- 工程形态：kernel 直调，自定义向量核 `wpmm_restore`。
- API 路径：`DataCopy` + `DataCopyParams{blockCount, blockLen, srcStride, dstStride}`；`srcStride` 以 32 B datablock 为单位表示块间间隙。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：`same_operator`（段式 gather/还原；机制对同类"多段小搬运"可迁移，但未验证）。
- 路线优先级：`recommended_fastpath`。
- 明确不适用/未验证场景：`S8!=S`（段内有 padding）或 `S%8!=0` 时不能合并（会带入 padding 字节）；段间间隙超过 65535 datablock 时 `uint16` 截断；`sg==1` 时没有可合并的段，走原路径；未在 950/A2 验证。

## 根因

原实现每个段一条 `DataCopy`，段数 `sg` 直接乘进每核指令数：

```text
每平面指令数 = sg 条载入 + sg 条 store
```

这些搬运的源地址之间只隔着固定的行跨度（h 平面段间差 `w·hcs − S`，w 平面差 `h·wcs − S`），目标地址在 `[c]` 行内连续。多块 `DataCopy` 的 `srcStride` 正好表达"读完 blockLen 后跳过多少 datablock 再读下一块"，因此可以用一条指令完成整行段收集；目标侧因为段在逻辑行里连续，直接一条连续 store。收益来自把 `2·sg` 条小事务的发射/完成固定开销压成 2 条，而不是减少字节。

## 解决配方

改动在 `wpmm_restore` 的 fast path（`c + 2·seg·S ≤ CHUNK` 且 `sg·S ≤ CHUNK`）内，插入一个分段批处理分支，原逐段循环保留为回落。

新增前置条件与间隙计算（verbatim）：

```cpp
    if (c <= wpmmg::CHUNK && (int64_t)c + 2 * (int64_t)sg * S <= wpmmg::CHUNK
        && sg * S <= wpmmg::CHUNK) {
        /* opt_iter_40 batching preconditions: 8-aligned unpadded segments and
         * both inter-segment gaps representable as uint16 datablock counts. */
        const int64_t hGapL = ((int64_t)w * hcs - S) / 8;
        const int64_t wGapL = ((int64_t)h * wcs - S) / 8;
        const bool segBatch = (S8 == S) && (S % 8 == 0) && (sg > 1)
            && hGapL >= 0 && hGapL <= 65535 && wGapL >= 0 && wGapL <= 65535;
        const uint16_t hGap = (uint16_t)hGapL, wGap = (uint16_t)wGapL;
```

批处理分支（verbatim）：

```cpp
            DataCopy(acc, gc1[(int64_t)item * ccs], c);
            /* opt_iter_40: when the segments are 8-aligned and unpadded
             * (S8==S, S%8==0) the sg per-segment copies collapse into ONE
             * multi-block copy: srcStride is the GAP between the end of one
             * segment and the start of the next (m200 semantics), and the
             * destination is the contiguous row. */
            const bool segBatch = (S8 == S) && (S % 8 == 0) && (sg > 1);
            if (segBatch) {
                DataCopy(tmp, gh1[(((int64_t)bb * sg) * w + ww) * hcs + (int64_t)hh * S],
                         DataCopyParams{(uint16_t)sg, (uint16_t)(S / 8), hGap, 0});
                DataCopy(w1, gw1[(((int64_t)bb * sg) * h + hh) * wcs + (int64_t)ww * S],
                         DataCopyParams{(uint16_t)sg, (uint16_t)(S / 8), wGap, 0});
                PipeBarrier<PIPE_ALL>();
                DataCopy(gCE[dstC], acc, c);
                DataCopy(gHE[dst8], tmp, c);
                DataCopy(gWE[dst8], w1, c);
                PipeBarrier<PIPE_ALL>();
                continue;
            }
            for (int32_t sd = 0; sd < sg; ++sd) {
```

注意：第一版把 `DataCopyParams` 的 `srcStride` 直接写表达式，编译器报 `-Wc++11-narrowing`（int→uint16_t）；终版把间隙先算成 `int64_t`、校验范围后再 `uint16_t`，并在外层 `if` 里算好 `hGap/wGap` 供分支使用。

## 设计决策

- 用"多块载入 + 一条连续 store"，而不是"每段 store 也合并成多块"：`gHE/gWE` 的目标行在逻辑上连续（段就是行的连续子区间），一条 `DataCopy(gHE[dst8], tmp, c)` 即可；只有源侧有间隙。
- 门控选择 `S8==S && S%8==0 && sg>1`：段内 padding 或非 8 对齐会破坏 `srcStride` 的 datablock 计算；`sg==1` 没有收益。
- 保留原逐段循环作为回落，不删除：50 例中有 35 例 `sg==1`，本来就走原路径，无损失；9 例启用批处理，其余因 padding/对齐回落。
- 没有用 host 侧预重排替代：段间间隙由形状决定，预重排会引入额外一次全量拷贝，收益不如直接在 device 侧合并。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200），8 核。
- 相关文件：`kernel/op_kernel/wpmm_glue.cpp`（`wpmm_restore`）。
- 静态覆盖核验：对全 50 例计算启用条件，9 例启用批处理、35 例 `sg==1` 走原路径、无接近 uint16 上限的间隙（最大 2560）。
- 采集：device 3 严格准入，5 例正确性探针 + 同窗口背靠背配对（两臂各 10 例）。

## 完整代码

见「解决配方」中的前置条件块与批处理分支；两段均为 verbatim。原逐段循环未改动，续接在 `for (int32_t sd = 0; sd < sg; ++sd)` 之后。

## 性能影响

- 同窗口配对（opt37 vs opt40）10 例 geomean 1.0556×，C≤512 子集 1.0843×，ref-arm drift 0.9942，无一例回退。
- 两个真实走批处理路径的小 shape 用例分别 +33.0%、+14.6%；其余用例 +0.3%～+2.8%。
- 参照路线：opt37；来源平台：310P。

## 预防

- 用 `srcStride` 前先确认它的单位（32 B datablock）与语义（块间间隙），不要按"下一块起点"或"重复读"理解。
- 计算间隙时用 64 位并显式检查 0..65535，再窄化成 uint16；否则大 shape 会静默截断。
- 只在段内无 padding、段长 8 对齐时启用；否则会搬运 padding 字节或错位。
- 改完做全 population 的静态覆盖核验（哪些例启用、最大间隙多少），再跑精度门与配对性能。

## 验证信号

来源说明：以下为该会话在 Ascend310P3（device 3）上的 5 例正确性探针、全 50 例静态覆盖核验、同窗口配对与完整精度门；参照路线为 opt37。

- 5 例正确性探针 PASS 且与 opt37 逐位一致（来源平台：310P；证据等级：tool_observed）。
- 全 50 例静态核验：9 例启用批处理、35 例 `sg==1` 走原路径、其余 6 例不在该 fast path（C 更大）；最大间隙 2560 datablock，无 uint16 截断风险（来源平台：310P；证据等级：tool_observed）。
- 10 例配对：geomean 1.0556，C≤512 1.0843，ref drift 0.9942，无回退；两例 +33.0%/+14.6%（来源平台：310P；证据等级：tool_observed）。
- 晋升门禁：50/50 PASS + 50/50 bit-exact（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- `S8!=S`（段内有 padding）或 `S%8!=0` 时不启用；`sg==1` 时无收益。
- 段间间隙超过 65535 datablock 时 `uint16` 会截断；本 trace 最大 2560，但更大 shape 必须先检查。
- fast path 本身要求 `c + 2·sg·S ≤ CHUNK`；更大的 C 走原路径，本优化不生效。
- 未验证，推断可迁移：其他"多段 gather 成连续行"的 restore/scatter 类 kernel；若源段长不是 8 的倍数或段间有可变间隙，需要重新推导 `srcStride`。
- 未决项：把同样的分段批处理推广到 meanlim/gelu 的多块载入，收益未测（画像显示 restore 是当时最大项，先做它）。

## 坏实践

- 把 `srcStride` 当"重复读同一段"使用：在 m200 上它表示"无间隙"，源会继续往后读，静默读串数据。
- 用 32 位表达式直接初始化 `uint16_t` 字段：编译器报 narrow，且大 shape 可能截断；必须显式范围校验。
- 只按"段数多"就合并，不检查段内 padding：会把 padding 当真实数据搬进目标行。

## 误诊

- 初版曾把 restore 的慢归因为"c 平面 store 太大"；实际 c 平面每 item 已是一条连续 store，慢的是 h/w 的 `sg` 条 128 B 段搬运。
