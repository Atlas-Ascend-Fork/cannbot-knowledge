---
title: 小通道转置 [C,N] 到 [N,C] 的对齐 tiling：tileNA 对齐 32，repeats 不超 255
summary: 把通道维不大于 16 的多维转置统一建模成 [C, N] 到 [N, C]：host 按 UB 预算反解 tile 上限并对齐 32，repeats = tileNA/16 不超 255；kernel 用 vnchwconv 换布局、按 offset 表 Gather，尾块用 curN 区分有效长度写回。offset 表必须按 tileNA 构建，后处理融合进同一 UB 流水避免回 GM。
use_when:
  - 转置算子通道维很小（16 以内），其余各轴可以展平成一根长轴
  - vnchwconv 或 TransDataTo5HD 的 repeats 参数怎么取不知道，超 255 编译失败
  - 转置后还要做 Cast、Relu 等逐元素后处理，不知道要不要回 GM
  - 尾块按 tileNA 写回越界，或者 Gather 结果错位
platforms: [a2]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/tiling, domain/memory-layout, mechanism/dma-alignment, mechanism/ub-capacity, technique/align-tile, api/TransDataTo5HD, api/Gather, api/SetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p114_transpose_nd_tiling_with_alignment.md
---

# 小通道转置 [C,N] 到 [N,C] 的对齐 tiling：tileNA 对齐 32，repeats 不超 255

## 适用条件

- 小通道转置：通道维 C 不大于 16，其余轴可展平成长轴 N，目标形态 [C, N] 到 [N, C]。C 过大，或重排后各小通道轴在目标布局中不再相邻时，改走通用 transpose 方案，本卡配方不适用。
- 配方按 a2 平台的 runbook 来源编写，来源未附上板实测数据；16、32、255 这些界值来自来源记载的 API 与硬件约束，跨平台使用前先核。
- 覆盖三种用法：纯转置、转置加逐元素后处理、多条相邻小通道轴合并成一个 C。

## 要点

**先统一建模再切分。** 多维输入压成两根轴：C 为通道维（多条相邻小轴可合并，前提是它们在目标布局中仍相邻），N 为其余轴乘积。

**host 侧 tiling 从 UB 预算反解，再对齐、再摊核：**

```cpp
uint32_t C = channelDim;
uint32_t N = totalElements / C;
uint32_t perElemBytes = 16 * C + 32;              // 每元素的 UB 开销
uint32_t tileNMax = AlignDown(ubBudget / perElemBytes, 32);
tileNMax = Min(tileNMax, 255 * 16);               // repeats 上限约束
uint32_t tileN = AlignUp(CeilDiv(N, blockDim), 32);
if (tileN > tileNMax) {                           // 重摊分核数，tile 仍保持 32 的倍数
    uint32_t minTiles = CeilDiv(N, tileNMax);
    uint32_t alignedTiles = CeilDiv(minTiles, blockDim) * blockDim;
    tileN = AlignUp(CeilDiv(N, alignedTiles), 32);
}
uint32_t tileNA = AlignUp(tileN, 32);
uint32_t repeats = tileNA / 16;                   // 必须 <= 255
```

UB 预算按 tileNA 乘 (16*C+32) 字节核对，不得超过 ubSize 减去保留字节。

**kernel 侧按 tileNA 组织。** 每 tile 走 CopyIn、Compute、CopyOut：Compute 内先做逐元素处理，转 half，再用 vnchwconv（或 TransDataTo5HD 一类换布局指令）换布局，最后按 offset 表 Gather 输出。offset 表按 tileNA 构建（`SetValue` 填 p*C+c）。尾块的实际长度 curN 可能小于 tileNA，UB 内仍按 tileNA 对齐组织，CopyOut 按 curN*C 字节写回。

**变体取舍。** 转置后有 Cast、Relu 等逐元素后处理时，把后处理融进同一 UB 流水，不要中间回 GM；多条相邻小通道轴能合并就合成一个 C，合并后仍要满足 C 不大于 16。

**已知陷阱。** C 轴与 N 轴展平顺序写反会得到错误布局；repeats 超过 255 编译失败；offset 表按 tileN 而不是 tileNA 构建会让 Gather 错位；尾块不区分 curN 与 tileNA 会越界写；后处理不融合会多一次 GM 往返。

## 验证与边界

- 配方来自 a2 平台的 runbook，标记 stable，来源未附上板实测与性能数字；C 不大于 16、repeats 不超 255、tileNA 对齐 32 都是来源记载的约束，属机制层结论。
- 尾块写回长度按 curN*C 计算，tileNA 只用于 UB 组织；两者混淆是越界与错位的共同来源。
- UB 预算与 kernel 实际分配是否一致，可按关联卡片逐项对账。

## 来源与关联

- 来源：p114_transpose_nd_tiling_with_alignment.md（contrib/ascendc/runbooks/performance/），支持建模、tiling 推导、offset 表组织与陷阱清单。
- UB 预算与 kernel 实际分配的对账见 [tiling 的 UB 预算与 kernel 实际分配对不上：逐项清单与判别](../../debugging/runtime-faults/err-507035-tiling-ub-budget.md)。
- 用 DataCopy stride 做零拷贝转置的另一条路见 [用 DataCopy 的 stride 做零拷贝转置与列提取](../data-movement/strided-datacopy-transpose.md)。
