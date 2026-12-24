---
type: Runbook
title: int64 ids 未压缩致 t≥1 行号错位
description: int64 input_ids 按 int32 字对暂存后，prep 只用了 2t 处的低字却没把低字压缩到 t，main kernel
  按紧凑 int32 数组读回时 t≥1 的 id 全错。
tags:
- task.debugging
- topic.precision
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T02:05:00Z'
platforms:
- 310b
---

# int64 ids 未压缩致 t≥1 行号错位

## 现象

算子 EmbeddingWithInitialLayernormBackward 的 prep kernel 把 int64 的 `input_ids` 当作 int32 字对搬进 UB（`ids64` 的 32B 对齐前缀用 `DataCopy`，尾部不足 4 个 token 用标量读），因此 token t 的 id 在 `ids[2t]`（低字），`ids[2t+1]` 是 int64 的高字（对非负 id 恒为 0）。prep 用 `ids.GetValue(2u*t)` 建 rep/nxt 表，然后把 `ids/nxt/rep` 三张表按 `tpad` 长度写回 GM scratch；main kernel 再把 scratch 前 `tpad` 个 int32 当作**紧凑 id 数组**读，并用 `idsL.GetValue(t)` 取行号。

代码状态（修复前，prep 的第二趟）：

```cpp
// ---- rep[t] = smallest t of the group ----
for (uint32_t t = 0u; t < T_; ++t) {
    const int32_t id = ids.GetValue(2u * t);
    rep.SetValue(t, static_cast<int32_t>(tbl.GetValue(id)) - 1);
}
```

设备预校验结果（同一二进制）：

```
T1:          rows_bit_equal=True  zero_rows=4096==4096
T8_dup:      rows_bit_equal=False max_abs=9.328e+00  zero_rows=12288==8192
T21_unique:  rows_bit_equal=False max_abs=2.762e+01 zero_rows=45056==45056
T64_dupheavy: rows_bit_equal=False max_abs=2.094e+01 zero_rows=4096==4096
PREVALIDATE FAIL
```

T1 逐位一致（只有 t=0，低字恰在索引 0）；t≥1 的 id 全错，甚至出现非零行数不匹配（写到不该写的行）。`grad_norm` 始终逐位一致——它不读 id 表。

补充：`zero_rows` 是「候选全输出非零数 vs 候选 golden 索引行非零数」——T8_dup 修复前 `12288==8192` 是 golden 索引行 `{1,3,7}` 修复前只读到 2 行（8192），golden 本身 3 行=12288，并非 golden 期望变化；T21_unique 的 `45056`（11 行）→`86016`（21 行）是修复前→修复后同一用例的变化。

## 适用场景

- 工程形态：AscendC MemBase kernel，dtype 降宽搬运（int64→int32 视图、fp64→fp32 等），中间数组跨 kernel 传参。
- 平台：310B（Ascend310B1，dav-m300 / DAV_3002），CANN 8.5.1。
- 粒度：kernel 间数据契约（scratch 缓冲的布局/长度语义）；适用于"索引/行号由第一个 kernel 算出、第二个 kernel 使用"的分段实现。
- 路线优先级：`recommended_fastpath` = 在使用前把低字就地压缩到紧凑位置（写索引 < 未读索引，安全）；`safety_fallback` = 单独开一块紧凑数组，不覆盖原字对；`banned` = 让下游按"字对数组"的旧布局再解析一次（两处布局假设容易再次漂移）。
- 不适用：id 本身超过 int32 可表示范围（本契约的 id 在 vocab 内，int32 足够）；或上游能直接按 int32 提供输入。

## 根因

int64 的 id 在 UB 里以 int32 字对形式存在，prep 只用 `ids[2t]` 的低字建表却从未把低字压缩到 `ids[t]`，而 main kernel 按紧凑 int32 数组读回 `ids[t]`，于是 t≥1 读到的是别人的高/低字（非负 id 的高字为 0），行号整体错位。

推导：布局是 `[id0_lo, id0_hi, id1_lo, id1_hi, ...]`，`GetValue(t)` 在 t=0 取值正确，t=1 取到 `id0_hi`（0），t=2 取到 `id1_lo`，依此类推——所以 T=1 正确、T>1 的 id 序列是原序列的"偶数索引错位"，写到错误行（解释零行计数不匹配）且行值错。修复后写索引 t 恒小于尚未读取的低字索引 2t（t≥1），原地压缩不会破坏后续读取。

## 解决配方

修复前：

```cpp
// ---- rep[t] = smallest t of the group ----
for (uint32_t t = 0u; t < T_; ++t) {
    const int32_t id = ids.GetValue(2u * t);
    rep.SetValue(t, static_cast<int32_t>(tbl.GetValue(id)) - 1);
}
```

修复后（同一趟顺带压缩低字，并注释安全条件）：

```cpp
// ---- rep[t] = smallest t of the group; compact low words to ids[t] ----
// (ascending: write index t, read index 2t, so a write can never clobber
//  a not-yet-read low word)
for (uint32_t t = 0u; t < T_; ++t) {
    const int32_t id = ids.GetValue(2u * t);
    rep.SetValue(t, static_cast<int32_t>(tbl.GetValue(id)) - 1);
    ids.SetValue(t, id);
}
```

压缩后的写回保持原样（标量写 → MTE3 前有 `S_MTE3` 屏障）：

```cpp
SetFlag<HardEvent::S_MTE3>(0);
WaitFlag<HardEvent::S_MTE3>(0);
DataCopy(scratchG[0], ids, tpad_);
DataCopy(scratchG[static_cast<uint64_t>(tpad_)], nxt, tpad_);
DataCopy(scratchG[2u * static_cast<uint64_t>(tpad_)], rep, tpad_);
```

## 设计决策

- 选择"就地压缩"而不是新增缓冲：K1 的 UB 预算里 tbl（词表）+ 三张 token 数组已占大头，省一块 `tpad` int32。
- 压缩放在第二趟（升序 rep 计算）而不是单独一趟：读 `2t`/写 `t` 天然安全，且与 rep 写入同一循环，少一趟标量遍历。
- 下游布局保持"紧凑 int32"：main kernel 的 `DataCopy(idsL, idsG_, tpad_)` + `GetValue(t)` 不用改，从契约上把"scratch 前段是紧凑 id"固定下来。
- 第一趟（降序链表头插）不能做压缩：它读 `2t` 且遍历方向相反，写 `t` 会破坏尚未读取的低字。

## 系统信息

- 平台 310B / Ascend310B1 / dav-m300，CANN 8.5.1；prep 单 block 执行。
- 缓冲：`b_ids_` 按 `2*T_MAX` int32 分配（int64 视图），`b_nxt_/b_rep_` 各 `T_MAX` int32，`tpad` 按 8×int32=32B 向上取整。
- 设备锁内跑 `dev_prevalidate.py` 做逐位对比。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复前：T8_dup `zero_rows=12288==8192`（非零行数不匹配；`zero_rows` 为「候选全输出非零数 vs 候选 golden 索引行非零数」，修复前 golden 索引行 `{1,3,7}` 只读到 2 行=8192，golden 本身 3 行=12288，不是 golden 期望变化）、T21_unique（修复前字对误读只写出 11 行，zero_rows=45056）/T64 行值最大绝对差 ~1e1–1e2 量级，而 T1 逐位一致、grad_norm 全程一致。来源平台：310b；证据等级：tool_observed
- 修复后：T21_unique 立即逐位一致（`max_abs=0`、`zero_rows=86016==86016`，同一用例由修复前 11 行变为 21 行）；T8_dup 的非零行计数恢复为 12288==12288，行值残差转入下一张卡的链路同步问题。来源平台：310b；证据等级：tool_observed
- 最终同一二进制全量 75/75 PASS。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：**无**（根因与修法都在代码行级闭环）。
- 仅适用于"非负且 < 2^31"的 id；若契约允许负数 id，高字为 0xFFFFFFFF 的补码特性会让"高字恒为 0"的假设失效。
- 若 T 小于 4（无 32B 对齐前缀），仅搬运路径改为标量读（仍写 `ids[2t]` 低字对布局），压缩仍必须做（下游按紧凑布局读），否则 t≥1 仍错位；本 trace 未单独测 T=2/3。
- 若下游改动 scratch 布局，两处契约必须同改。

## 坏实践

- 用"T=1 通过"来确认 id 路径，掩盖了 t≥1 的整体错位；最小用例对该类缺陷没有覆盖力。
- 把"int64 视图当 int32 字对"这个隐式布局写进两个 kernel 却没有在注释/契约里显式声明，导致 prep 与 main 各按自己的理解读同一块 scratch。

## 误诊

- 第一时间怀疑 K1 的链表头插/rep 计算有错，甚至怀疑 CPU `index_add_` 的重复索引顺序；实际上 prep 的 rep/nxt 表是对的（后续设备回读证实），错在 main 读回的布局。

