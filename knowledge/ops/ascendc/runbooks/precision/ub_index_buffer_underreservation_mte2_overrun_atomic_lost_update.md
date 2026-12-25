---
type: "Runbook"
title: 索引双缓冲预留不足致 MTE2 越界写入相邻 TBuf，污染原子目标地址造成丢更新
description: 多批次且 blockTiling 与 sliceSize 不对齐时，起点在切片内偏移 r>0 的批次实际覆盖行数按 ceil((r+L)/sliceSize) 计算（相对对齐起点最多多 1 行；分配容量可用 ceil(ubTilingSize/sliceSize)+1 行的保守上界），而容量公式只预留 +2；ROUND_UP32 后可差 2 个元素（8 字节）。MTE2 越界写落入 TPipe 相邻 TBuf 的控制数据（如 stride 表），与标量写竞争产生脏值，使原子累加目标地址错误、丢更新，表现为固定的精度损失而非崩溃。
tags: [task.debugging, topic.memory, topic.precision, topic.alignment]
status: draft
sources: []
created_at: '2026-12-14T09:00:00Z'
updated_at: '2026-12-25T01:05:26Z'
platforms: ["agnostic"]
---

# 索引双缓冲预留不足致 MTE2 越界写入相邻 TBuf，污染原子目标地址造成丢更新

## 现象

- 精度验证**固定丢失一小部分**（如 240/10800，输出 97.7778%），每轮误差数量基本一致
- 无崩溃、无非法地址报错；仅在**多批次处理**且批次起点不落在切片边界的 shape 上出现
- 同一代码在另一平台/核数配置下通过（tiling 量偏移后不再越界）
- 误差与重复索引/原子累加场景相关：期望位置未更新，而非数值精度不足

## 适用场景

- 工程形态：Ascend C kernel；`TPipe` 上分配多个 `TBuf`，其中一个保存控制类数据（stride/偏移表/标志位）并被标量读取参与地址计算
- 数据形态：按 `sliceSize` 分片处理，块内再按批次循环；`blockTilingSize % sliceSize != 0`（批次起点不对齐）
- 索引缓冲：双缓冲（double buffer）用于批量搬入；容量按 `ceil(ubTilingSize/sliceSize)×rankSize + 常量小预留` 规划
- 明确不适用：单批次全对齐 shape；纯数值精度问题（浮点累加序/取整）

## 根因

容量需求与容量公式不匹配，越界量恰好落在相邻 TBuf：

1. **实际搬入量（诊断用）**：批次起点在切片内偏移为 `r`（`0 ≤ r < sliceSize`）、实际批长为 `L`（`L > 0`）时，索引覆盖的切片行数 = `ceil((r + L) / sliceSize)`，需求 = `ceil((r + L) / sliceSize) × rankSize`。只有 `r + L` 跨过上一对齐边界时才比对齐起点（`ceil(L / sliceSize)`）多 1 行，最多多 1 行；"不对齐就多一行"只是保守上界，并非必然多一行（例：`sliceSize=8`、`L=9`、`r=1` → `ceil(10/8) = 2` 行，与对齐起点相同）。
2. **分配容量（规划用）**：可用保守上界 `(ceil(ubTilingSize/sliceSize) + 1) × rankSize`（预留 `+1 行 × rankSize`）；原容量公式：`ceil(ubTilingSize/sliceSize)×rankSize + 2`（预留写死为 +2，而非按最坏情况 +rankSize）。
3. `InitBuffer` 容量经 32B 对齐后（`ROUND_UP32(bytes)/sizeof(dtype)`）仍差 2 个元素 = 8 字节
4. `CopyIn` 的 MTE2 写越界 8 字节，落点 = 索引双缓冲之后的下一个 TBuf 首部（如 `strideListBuf[0]`）
5. 该 TBuf 被标量写（stride/outputShape）与 MTE2 异步越界写**竞争**：
   `AllocTensor → CopyIn(MTE2 异步) → 标量写 stride → DSB → 原子操作`，落地顺序不定
6. 部分批次 stride 读到脏值（如索引残留 0/1），原子累加目标地址 = 基址 + idx×脏 stride → 更新写到错误位置 → 丢更新

之所以"固定丢一小部分"：竞争时序在相同输入下确定性较强，且只影响不落在切片边界的部分批次。

## 解决配方

规则：

1. 索引双缓冲预留按**最坏批次需求**：`+rankSize`（或 `+1 行 × 行维度`），不用固定 +2
2. `InitBuffer` 前按 `ROUND_UP32` 后的元素数校验最坏需求，而不是按字节数近似
3. 或者强制批次对齐切片（从源头消除"不对齐批次"）
4. UB 布局隔离：控制类 TBuf（stride/偏移表）不与可能越界的搬运 buffer 相邻；可加哨兵填充
5. 依赖该索引/stride 的标量写与原子操作，放在搬运完成（EnQue/Wait）之后，消除竞争窗口

## 验证信号

- 元素级对账成立：按实际起点 r 与批长 L 计算覆盖需求 `ceil((r+L)/sliceSize)×rankSize`（如 2130），与 32B 对齐后的容量（如 2128）比较：需求 − 容量 = 2 元素 = 8 字节越界（分配容量可用 `(ceil(ubTilingSize/sliceSize)+1)×rankSize` 保守上界）（来源平台：agnostic；证据等级：tool_observed）
- 越界字节数 ≤ 相邻 TBuf 首部大小，且被污染字段参与地址计算 → 与"丢更新"症状吻合（来源平台：agnostic；证据等级：tool_observed）
- 跨平台复算：另一平台核数/tiling 偏移后不越界 → 支持"窄窗数值巧合"而非平台固定缺陷（来源平台：agnostic；证据等级：tool_observed）
- 修复预留量后：原失败 shape 精度恢复，且边界 shape（批次恰好不对齐）通过（来源平台：agnostic；证据等级：tool_observed）

## 预防

- 容量公式中的"小常量预留"一律视为可疑：改为按最坏批次/最坏对齐需求推导
- 对"块内分批 + 双缓冲 + 切片对齐"组合，补一条不对齐 shape 的回归用例
- 精度失败若表现为"固定比例丢更新"，先查容量与落点，而不是先查量化 scale

## 失效边界

- 本卡结论与平台无关（容量公式与 UB 布局机制），但具体越界量取决于 tiling 参数与 dtype
- 若越界量超过相邻 TBuf 剩余空间，可能表现为崩溃/非法地址而非精度问题（走另一类判别）
- 异步搬运与标量写的竞争强度依赖调度时序，未在三类以上平台验证时不下"必然触发"结论

## 误诊

- 误诊为量化 scale 偏移：identity/varying 差分不成立时即排除
- 误诊为数值累加序/取整差异：误差呈"位置缺失"而非"数值偏差"，且每轮数量一致
- 误诊为"多核原子冲突"：原子冲突应在同一目标地址上，本例是目标地址算错
- 误诊为"不对齐必多一行"：诊断对账须按实际起点偏移 r 与批长 L 复算 `ceil((r+L)/sliceSize)` 行，不能把 `+1 行` 保守上界当成实际搬入量
