---
type: Optimization
title: 'P172: TileLang Developer 手工 pipe 流水（stages=2 UB 双缓冲 + set_flag/wait_flag mte2→v→mte3 环形事件链）'
description: TileLang Developer 级手工流水范式：UB buffer 按 stages=2 开成三维 (stages, sub_M/VEC_NUM, block_N)，循环外用 set_flag("mte3","mte2",0/1) 预启动两个 stage；循环内按 cur=mm%stages、nxt=(mm+1)%stages 交替——wait mte3→mte2(nxt) 预取下一块并 set mte2→v(nxt)，wait mte2→v(cur) 后计算，set v→mte3(cur) 通知搬出，wait v→mte3(cur) 后 copy 回 GM，最后 set mte3→mte2(cur) 释放该 stage；事件按 pipe 对独立编号，set/wait 数量必须严格配平。
tags:
- task.optimization
- topic.implementation.pipeline
- topic.implementation.synchronization
- topic.data_movement
status: draft
sources:
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/elementwise/elementwise_add_pipeline.py
  role: evidence
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/pipeline/gemm_v0_pipeline.py
  role: evidence
- resource: https://github.com/tile-ai/tilelang-ascend/blob/24d0bc21f1ca896616a6b6dcf12e421a8e005c24/examples/reduce/example_reduce_min_pipeline.py
  role: evidence
created_at: '2026-12-01T00:00:00Z'
updated_at: '2026-12-01T00:00:00Z'
platforms:
- a2
- a3
---

# P172: TileLang Developer 手工 pipe 流水（stages=2 UB 双缓冲 + set_flag/wait_flag mte2→v→mte3 环形事件链）

> 证据来源：tilelang-ascend 开源示例（elementwise/pipeline/reduce 目录，torch 对拍自检）；本卡为 `draft`：上游示例读数未做逐 trick 隔离 A/B，复现以示例自身自检为准。

## 核心思想

TileLang 的 `T.Pipelined(num_stages=N)` 能自动做软件流水，但 Developer 级要手工控制时序时，用"**stages 维 buffer + 手工事件链**"表达：

- **buffer 开 stages 维**：`a_ub/b_ub/c_ub = T.alloc_ub((stages, sub_M // VEC_NUM, block_N), dtype)`，stages=2 即双缓冲 ping-pong；
- **事件链三拍**：`mte2`（GM→UB 搬入）→ `v`（计算）→ `mte3`（UB→GM 搬出）。每个 pipe 对（"mte2","v"、"v","mte3"、"mte3","mte2"）独立编号 0..stages-1；
- **预启动**：循环外先 `T.set_flag("mte3","mte2",0)` 和 `T.set_flag("mte3","mte2",1)` 把两个 stage 的"搬出→搬入"信用都发出去，让第一轮搬入立即可等；
- **循环体**（按 `cur = mm % stages`、`nxt = (mm + 1) % stages` 交替）：
  1. `T.wait_flag("mte3","mte2", nxt)` 等下一 stage 可写 → 预取下一块 `T.copy(...)` → `T.set_flag("mte2","v", nxt)` 通知计算侧；
  2. `T.wait_flag("mte2","v", cur)` 等当前块搬入完成 → 计算（如 `T.add`）→ `T.set_flag("v","mte3", cur)` 通知搬出侧；
  3. `T.wait_flag("v","mte3", cur)` → `T.copy` 回 GM → `T.set_flag("mte3","mte2", cur)` 释放当前 stage，供两拍后再用；
- **配平纪律**：每个 pipe 对的 set/wait 数量必须严格相等（收尾处补 wait/set），否则自锁；多推迟一拍可以加深在飞深度，但被推迟的 set 必须在 stage 收尾补 wait（同 P149 的 RING/PRELAUNCH 纪律）。

**自动流水的参照**：`pipeline/` 目录给出同算子的自动版——GEMM 的 K 循环 `num_stages=3`、向量循环 `num_stages=2`；手工版与自动版二选一：需要精确错峰/不规则依赖时手工，规则流式依赖优先 `T.Pipelined`。

## 适用场景

- elementwise/reduce 等纯 Vector（或 V 主导）算子的 GM→UB→计算→GM 三段流式处理。
- 自动 `T.Pipelined` 给出的同步不满足特定时序（如预取距离 > stages、跨 stage 的乱序依赖）时的手工接管。
- 不适用：规则依赖且 `T.Pipelined` 已足够（别手工）；C/V 跨核同步（那是 cross_flag，见 P171）。

## 验证证据（开源示例自检）

| 示例 | 形态 | 自检 |
|---|---|---|
| elementwise_add_pipeline.py | stages=2 手工双缓冲 add | torch add 对拍 |
| gemm_v0_pipeline.py | GEMM K 循环自动流水 num_stages=3 | torch matmul 对拍 |
| example_reduce_min_pipeline.py | reduce 向量循环 num_stages=2 | torch reduce 对拍 |

## 代码骨架

```python
stages = 2
# 预启动：两个 stage 的 mte3→mte2 信用都先发出去
T.set_flag("mte3", "mte2", 0)
T.set_flag("mte3", "mte2", 1)

a_ub = T.alloc_ub((stages, sub_M // VEC_NUM, block_N), dtype)
b_ub = T.alloc_ub((stages, sub_M // VEC_NUM, block_N), dtype)
c_ub = T.alloc_ub((stages, sub_M // VEC_NUM, block_N), dtype)

for mm in T.serial(loop_count):
    cur = mm % stages
    nxt = (mm + 1) % stages
    # 1. 预取下一块（nxt）
    T.wait_flag("mte3", "mte2", nxt)
    T.copy(A[...], a_ub[nxt])
    T.copy(B[...], b_ub[nxt])
    T.set_flag("mte2", "v", nxt)
    # 2. 当前块计算（cur）
    T.wait_flag("mte2", "v", cur)
    T.add(c_ub[cur], a_ub[cur], b_ub[cur])
    T.set_flag("v", "mte3", cur)
    # 3. 当前块搬出并释放 stage
    T.wait_flag("v", "mte3", cur)
    T.copy(c_ub[cur], C[...])
    T.set_flag("mte3", "mte2", cur)
# 收尾：按循环次数与 stages 配平补 wait/set（省略）
```

## 关键修改点

1. **事件 id 按 pipe 对独立编号**：("mte2","v")、("v","mte3")、("mte3","mte2") 三对各有 0..stages-1 的 id 空间；id 跨对复用是合法的（互不影响），但同一对内的 set/wait id 必须对应。
2. **cur/nxt 取模是 ping-pong 的骨架**：`cur = mm % stages` 是当前计算块、`nxt = (mm+1) % stages` 是预取块；stages>2 时同理，预取距离可以是 mm+1..mm+stages-1 任意组合。
3. **预启动的 set 数量 = stages**：循环外少发一个，第一轮 wait 就自锁；多发会在收尾时多一个未消费信用，同样需要配平消化。
4. **buffer 三维化的索引纪律**：所有 copy/计算都按 `[cur]`/`[nxt]` 索引到 stage 层；漏索引直接踩相邻 stage 的数据。
5. **手工与自动互斥**：同一代码段里 `T.Pipelined` 与手写 set_flag/wait_flag 不要混用——自动插入的事件会与手工事件叠加错序。

## 常见陷阱

- ❌ **set/wait 数量不配平** → 自锁（等一个永远不会发的信用）或数据竞争（stage 提前复用）；"单独跑对、连续跑错"多由此起。
- ❌ **预启动漏发或 id 写错** → 第一轮 `wait_flag("mte3","mte2", nxt)` 永远等待。
- ❌ **copy 用 `[cur]` 而计算用 `[nxt]`** → 读到尚未搬入的 stage，结果错。
- ⚠️ **stages 加大不等于更快**：stages=2 通常已覆盖 mte2/v/mte3 三拍重叠；再加深受 UB 容量与事件 id 位宽约束，收益递减。
- ⚠️ **尾块**：`loop_count` 非 stages 整数倍时，收尾处要对残余 stage 补 wait/set，否则最后一次搬出的信用泄漏。

## 与相邻策略的关系

- **P28（自定义 HardEvent 生产者-消费者同步）**：AscendC C++ 侧的等价原语（MTE2_MTE1/MTE1_M/M_FIX 等事件）；`T.set_flag/wait_flag` 是 DSL 映射。
- **P149（CV 环加深：RING 槽与 PRELAUNCH 硬约束）**：P149 的"被推迟的 Set 必须配平补 Wait"纪律与本卡的配平纪律同源，CV 环场景优先参考 P149。
- **P21（二维矩阵缓冲 2x2BufferPolicy）**：P21 处理切 M 与切 K 两个维度同时流水的二维 buffer；本卡是单维 stages，需要二维时参照 P21。
- **P171（cross_flag）**：同核 pipe 间事件（本卡）与跨核 C/V 事件（P171）互补，别混用。

## 代码搜索关键词

```bash
grep -nE "set_flag|wait_flag|stages|alloc_ub" examples/elementwise/elementwise_add_pipeline.py
grep -nE "num_stages|T\.Pipelined" examples/pipeline/*.py examples/reduce/*.py
```
