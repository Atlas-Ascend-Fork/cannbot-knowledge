---
type: Optimization
title: 'P162: Decode KV-Tile 任务粒度 + Head 级 KV 复用（(b,h) → (b, kv-split) + split/merge）'
description: decode / 小 M attention 中 H 个 query head 共享同一份 K/V 行；按 (b,h) 发射 task 会把同一份 K/V gather H 遍，KV 流量被放大 H 倍，且每个 tile 的 gather→cast→vector 链堆满逐 head barrier。把 task 改为 (b, KV 分片)，每个 tile 只 gather 一次、G 个 head 在 UB 内复用，再用 split/merge 补并行度。
tags:
- task.optimization
- topic.attention
- topic.kv_cache
- topic.data_movement.memory_access
- topic.implementation.tiling
status: stable
sources:
- resource: https://gitcode.com/sijiaali/cannbot-knowledge/merge_requests/2
  role: evidence
created_at: '2026-11-05T00:00:00Z'
updated_at: '2026-11-26T01:48:34Z'
platforms:
- a2
---

# P162: Decode KV-Tile 任务粒度 + Head 级 KV 复用（(b,h) → (b, kv-split) + split/merge）

> 证据来源：内部归档的全量 50-case、同设备背对背 A/B（2 个算子）；本仓不附带该归档，复现前需补齐。卡片文本来源见 sources。

## 核心思想

decode 类 attention（q_len 很小，M=1..8）中，同一 batch 的 H 个 query head
共享同一份 K/V 行。若 task 粒度是 `(b, h)`，每个 head 的 task 都要把同一份
K/V 从 GM 重新 gather 一遍，**KV 流量被放大 H 倍**；同时每个 tile 的
gather → cast → vector 链上都要走一遍逐 head 的 barrier，形成 PIPE_ALL 风暴。

把 task 改成 `(b, KV 分片)`：

- 每个 KV tile 只 **gather 一次** K 列块到 UB，cast 到 fp32；
- 在该 tile 上循环 G 个 head：`Broadcast(q) × K → Mul → ReduceSum(AR)`，
  gather 次数与 H 解耦；
- PV 复用同一份已 gather 的 K（第二次读命中 L2），
  `Broadcast(p) × K → Mul → ReduceSum(RA)`；
- 每个 tile 写部分结果 `partAcc[S,H,Dc]` 与 `partM/partL`，第二个 kernel 按
  `(b,h)` 做 online 合并。

流量从 `O(H × KV)` 降到 `O(KV)`；batch×KV 分片不足时，再用 split/merge 补并行度。
配套纪律：每 chunk 只做**一次** PIPE_ALL（不是每 D-chunk 一次），
chunk c+1 的 gather 与 chunk c 的计算 ping-pong 重叠。

## 适用场景

- decode / 小 M attention：q_len 小（1-8），GQA、MQA、MLA、稀疏 decode，
  H 个 head 共享同一份 KV（或同一组 page）。
- KV 流量占主导：kv 长、head 多，gather 与 cast 的 GM/UB 搬运是主矛盾。
- 小 M 场景保持**纯 AIV**，不要强行上 Cube：小 shape 下 Cube ring 的多 launch
  与 host 打包开销会压倒计算量（同类配方实测只有 0.3-0.5×）。
- 不适用：每个 head 有独立 K/V；大 M / prefill（计算形态变了）；极小负载且
  KV 分片数不足（split/merge 固定开销会吃掉收益）。

## 验证证据（实测）

全量 case、同设备背对背、task-time 口径：

| 算子 | 场景 | 全量 case | 设备时长 | geomean（vs PyTorch） |
|---|---|---|---|---|
| 75_BatchDecodeMlaPaged | MLA decode，H 个 head 共享 KV | 50/50 | 3212.8 → 139.4 us（**23.1×**） | 0.124 → 2.970 |
| 84_GqaSparseDecodeKernel | GQA paged top-k 稀疏 decode | 50/50 | 2061.3 → 90.0 us（**22.9×**） | 1.466 → 40.25 |

- 75 逐 case：median 2.69×、max 14.29×；除 case13（B=1,H=32,kv=80，小负载固定
  开销，0.51×）外全部 ≥0.99×。
- 84 的 baseline 本身有 4/50 精度失败；重排后 50/50 全过，收益方向不受影响。

## 代码骨架

```cpp
// === host：按 (b, kv-split) 规划 task，而不是 (b, h) ===
const int64_t totalRows = kvLen * batch;
int64_t baseSplit = std::max<int64_t>(64, totalRows / (2 * aivCoreNum));
// batch * kvHeadNum < aivCoreNum 时，再按 uniq page 跨步 split 一次

// === split kernel：每个 tile 只 gather 一次 K ===
for (int64_t tile = 0; tile < tilesPerTask; ++tile) {
    DataCopy(kUb, kGm[rowBase], tileBytes);            // K 只搬这一次
    Cast(kFp32, kUb, RoundMode::CAST_NONE, ...);
    for (int64_t h = 0; h < gSize; ++h) {              // G 个 head 复用同一份 K
        Broadcast(qBrc, qUb[h * d], ...);
        Mul(tmp, qBrc, kFp32, ...);
        ReduceSum(accS[h], tmp, ...);
    }
    // online softmax（见 P119）：m/l running 更新
    // PV 复用同一份 K（L2 命中）：per head Broadcast(p) × K → ReduceSum(RA)
    // 写 partAcc[S,H,Dc] + partM/partL；每 chunk 仅一次 PIPE_ALL
}

// === merge kernel：task=(b,h) ===
mStar = Max(mPart, ...);
w     = Exp(mPart - mStar);
o     = Sum(w * accPart) / Sum(w * lPart);
lse   = mStar + Log(lStar);
```

## 关键修改点

1. **task 重排**：`(b,h)` → `(b, kv-split)`；`baseSplit ≈ totalRows/(2*cores)`，
   下限 64；并行度不足时按 uniq page 跨步 split。
2. **gather 只做一次**：每个 KV tile 的 K 列块搬入 UB、cast fp32 后，所有 G 个
   head 共用；PV 复用同一份 K（L2 命中），不做第二次 GM 往返。
3. **head 循环只做向量链**：`Broadcast(q)×K → Mul → ReduceSum(AR)`；
   PV 为 `Broadcast(p)×K → ReduceSum(RA)`。
4. **部分结果落盘**：`partAcc[S,H,Dc]` + `partM/partL`，merge kernel 做
   online 合并；`acc` 只乘纯 exp 权重，`l*` 的分母单独乘 `l_s`。
5. **head 分组**：`G=min(H,16)`，g8=8 对齐；H>16 分两遍扫描，第二遍的 K 由
   L2 供给。
6. **host 侧 32B 预 pad/repack**：q/kv/out 行距与 V 列偏移任一非 32B 对齐时，
   先重排成对齐布局再进 kernel（原因见陷阱 1）。

## 常见陷阱

- ❌ **V gather 的 32B 对齐**：V 的 GM 源地址 = 行基址 + `D*szT`。当 `D*szT`
  ≡ 16 (mod 32)（例如 D=24/40/56）时，MTE 装载会静默破坏 V，表现为**散布的
  元素级偏差**且跨配置的最大误差稳定——极易误判成竞态。行距本身非对齐时同理。
  修复：host repack 条件扩展为"行距或 V 列偏移任一非 32B 对齐"。
- ❌ **同步纪律**：gather 的 MTE2 写与 cast 的 V 读之间必须 PIPE_ALL；标量
  `GetValue` 读 V/adv 结果（m/resc/stat）前也要 PIPE_ALL。V pipe 内部可免屏障，
  跨 pipe 不能省。
- ❌ **尾 tile / 指示函数**：`Min(Max(x,0),1)` 会把 x=0（恰好有效的首行/末行）
  判成无效；改成 `x+1` 偏移（x≥1 → 1）。
- ❌ **chunk 步进**：`W>Dc` 时按实际消耗宽度 `c += w`，不能用 `c += W_` 跨过
  kpe 区；ping-pong 槽位跟随实际 chunk 计数。
- ❌ **UB 预算**：本结构在 180KB 附近是硬边界，超了会出现间歇性 aicore
  exception 或部分 task 写丢失。
- ❌ **小负载回退**：batch=1、head 多、kv 很短时，split/merge 的固定开销大于
  收益（实测有 0.51× 的单点）。case 分布里小负载占比高时，保留一个
  `per-(b,h)` 或不分片的 fallback 路由。

## 与相邻策略的关系

- **P116（GQA Grouped-M 头合并）**：区别——P116 把 G 个 query head 合进 Cube
  matmul 的 M 维，解决"单 task M 太小"的 cube 效率；本卡不要求 Cube，按 KV tile
  重排纯 AIV task，解决"同一份 KV 被重复 gather H 遍"的流量。关联——两者都利用
  head 共享；Cube decode 可先 P116 合 M、再本卡做 KV 分片与并行。
- **P57（FlashDecode G 分核归约）**：区别——P57 切 G 轴补核数，本卡切 KV 轴补
  并行度并减少重复 gather；关联——两者都在 B×N2 小、核用不满时启用，可组合
  （G 分核 + KV 分片）。
- **P119（Two-Pass → Online Softmax）**：区别——P119 是 KV 流式读取的单遍化；
  本卡是 task 粒度与 KV 复用。关联——本卡的 split kernel 依赖 online softmax
  做 running 状态，否则要落中间 S；P119 是必要配套。
- **P142（Attention UB 常驻 O 累加器）**：区别——P142 让单 task 内的 O 跨 KV
  tile 常驻 UB，减少 tile 间往返；本卡把 O 拆成 partAcc 落 GM 再 merge，换取
  跨 task 并行。关联——split kernel 内部若仍走多个 KV tile，可继续用 P142。
- **P122（KV 堆叠大块化）**：区别——P122 服务 Cube mmad 的 N/K 维，把 KV 堆到
  512；本卡服务纯 AIV 的 gather 复用，按 KV 分片。关联——都关心 KV 粒度，
  但一个优化 mmad 喂饱率，一个优化重复搬运。

## 代码搜索关键词

```bash
# 检测逐 (b,h) 发射、KV 被重复读（本卡适用信号）
grep -nE "taskIdx.*=.*b.*\*.*h|for.*hidx|hIdx|kvHeadNum" op_kernel/*.cpp op_host/*.cpp
grep -nE "Broadcast|ReduceSum|DataCopy.*kGm|Gather" op_kernel/*.cpp
# 检测是否已做 KV 分片/head 复用（已做则不适用）
grep -nE "kvSplit|splitIdx|partAcc|partM|partL|merge" op_kernel/*.cpp op_host/*.cpp
```
