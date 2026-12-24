---
type: Runbook
title: 逐行 scale 输出：UB 暂存 + 32B MTE3
description: 每行动态 scale 不用逐行 GM 标量写，而是在 UB 攒满 8 个 fp32 后做一次 32B 对齐的 MTE3 DataCopy，host
  侧把 scale 张量 pad 到 8 元素。
tags:
- task.implementation
- topic.data_movement
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T02:05:30Z'
platforms:
- 310b
---

# 逐行 scale 输出：UB 暂存 + 32B MTE3

## 现象

11_DequantSwigluQuant 的第二个输出是每行一个 fp32 的 `scale`（行数 T 与每行元素数 H 都可能不是 32B 对齐的倍数）。第一版用 `GlobalTensor::SetValue(row, sc)` 在归约循环里逐行写回；随后出现“某些用例 scale 读到未初始化值”的现象，且 chunk 分块边界随 H 变化时，按 chunk 直接 `DataCopy` 的 GM 起始偏移也未必 32B 对齐。

表现之一是：全零输入的行 scale 应为 `1e-10`，但读回值离 golden 差 0.75（该用例的根因后来查明是 RowMax partial 未清零，见 [`whole_reducemax_partial_buffer_full_zero.md`](whole_reducemax_partial_buffer_full_zero.md)，并非 scale 写回本身）；另一个是 chunkR<8 的用例里，每个 chunk 的起始行不是 8 的倍数，scale 写回偏移不对齐。

## 适用场景

- 工程形态：动态量化/归一化算子，每行一个 fp32 的 scale 输出；行数 T 与块划分不保证 32B 对齐。
- API 路径：`GlobalTensor::SetValue`（标量 GM 写） vs `DataCopy`(MTE3) + `SyncSToMte3/SyncMte3ToS`。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：scale 输出通路与 host 输出张量分配。
- 路线优先级：recommended_fastpath（UB 暂存 + 32B MTE3）；不推荐逐行标量 GM 写。

## 根因

MTE3/DataCopy 按 32B 最小块搬运（机制解释/旁证：a2 [`datacopy_32.md`](datacopy_32.md)、950 [`datacopy_chunk_32b_err99999.md`](../compilation/datacopy_chunk_32b_err99999.md)；本卡 310B trace 未单独做非 32B 写回丢字节/错位对照），逐行 fp32 标量写无法形成批量对齐事务；块起点不保证 32B 对齐时写回偏移也会错位（另有一个「标量写与后续读的可见性顺序」的怀疑，但本 trace 未独立证实，不作为平台事实，见失效边界）。解法是把 scale 先在 UB 里攒成 8 个 fp32（正好 32B），再做一次 `DataCopy`：

- 攒满即 flush，flush 的 GM 起始行以 8 行为步长，天然 32B 对齐；
- 块内最后一个不满 8 行的尾组，用 `AlignUp32(pending)` 一次写出；它只会越过块尾，不会写到下一个块的有效 scale（块划分保证非末块行数是 8 的倍数），host 侧对输出张量多 pad 7 个 fp32 即可；
- `pending` 与 chunk 边界解耦后，chunkR 不必再强取 8 的倍数。

## 解决配方

修复前（逐行标量写，且 chunk 直接 DataCopy 依赖对齐）：

```cpp
for (uint32_t r = 0; r < rows; ++r) {
    float amax = RowMax(ab[r * H_], H_);
    float sc = amax / 127.0f;
    if (!(sc >= 1e-10f)) sc = 1e-10f;
    outSG_.SetValue(row0 + r, sc);        // 逐行 GM 标量写
    Duplicate(uf[r * H_], sc, H_);
}
```

修复后（8 行 UB 暂存 + 32B MTE3；块按 8 行单元划分）：

```cpp
// Per-row scale output: accumulate 8 fp32 in UB (32B) and flush with a 32B
// aligned MTE3 DataCopy.
__aicore__ inline void ScaleWrite(float v)
{
    LocalTensor<float> scv = scBuf_.Get<float>();
    scv.SetValue(scPending_, v);
    ++scPending_;
    if (scPending_ == 8u) {
        SyncSToMte3();
        DataCopy(outSG_[scFlushRow_], scv, 8u);
        SyncMte3ToS();
        scFlushRow_ += 8u;
        scPending_ = 0;
    }
}

__aicore__ inline void ScaleFlushTail()
{
    if (scPending_ == 0) return;
    LocalTensor<float> scv = scBuf_.Get<float>();
    SyncSToMte3();
    DataCopy(outSG_[scFlushRow_], scv, AlignUp32Elems(scPending_));
    SyncMte3ToS();
    scPending_ = 0;
}
```

```cpp
// 块划分按 8 行单元，保证每个块的起始行是 8 的倍数（GM 偏移 32B 对齐）
uint32_t units = (T_ + 7u) / 8u;
uint32_t unitsPerBlock = (units + blockNum_ - 1u) / blockNum_;
uint32_t u0 = blockIdx_ * unitsPerBlock;
if (u0 >= units) {
    start_ = T_;
    count_ = 0;
} else {
    uint32_t u1 = u0 + unitsPerBlock;
    if (u1 > units) u1 = units;
    start_ = u0 * 8u;
    uint32_t end = u1 * 8u;
    if (end > T_) end = T_;
    count_ = end - start_;
}
scFlushRow_ = start_;
...
ScaleFlushTail();   // Process 末尾
```

host 侧：scale 输出按 `AlignUp32(T)` 分配并返回 `narrow(0,0,T)` 视图；`chunkR` 不再强制 8 的倍数。

## 设计决策

- 选“8 行 UB 暂存”而不是“每 chunk 一次 DataCopy”：后者要求 chunkR 是 8 的倍数，且分块起点仍可能在任意行；前者把对齐问题收敛到单一 flush 点。
- 保留 `SyncSToMte3` / `SyncMte3ToS` 两个方向：`SetValue` 是 S 侧写 UB，MTE3 读它；下一次 flush 前又要等 MTE3 读完。两条依赖都显式建。
- 静态量化分支写全 0 也走同一个 `ScaleWrite(0.0f)`，避免两条写回路径各写一套。
- 拒绝“把 scale 输出改成每行单独一个 tensor/再在 host 侧拼”的方案：输出契约要求连续 `[T]`，拼接会引入额外 kernel 或 host 同步。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- 输出：`(q int8 [T,H], scale fp32 [T])`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复后 `scale` 在全部 69 个用例上均满足容差（scale 失败用例数 0）；最终 69/69 通过，int8 聚合 0.997302、max|Δ|=1。来源平台：310b；证据等级：tool_observed。
- 逐位比较的若干用例 `scale` bitwise equal（max_rel=0、ulp_max=0）；另一个用例最大 18 ulp 但仍在容差内。来源平台：310b；证据等级：tool_observed。
- host 侧 scale 张量为 `AlignUp32(T)` 分配的 `narrow` 视图；尾组 flush 使用 `AlignUp32Elems(scPending_)`。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 非末块的行数必须是 8 的倍数，否则尾组 flush 会覆盖下一块的有效 scale；该前提由“按 8 行单元分块”保证，改动分块逻辑时必须重新检查。
- host 必须为 scale 输出多 pad 最多 7 个 fp32；若 host 按精确 T 分配，尾组 flush 会越界写。
- 若 `blockNum`/分块方式改变，`start_`/`count_`/`scFlushRow_` 必须同步重算；这些量是两个侧（host 与 kernel）的隐式契约。
- 未决项：没有用工具直接观测 `GlobalTensor::SetValue` 与本方案在 310B 上的可见性差异；“标量写不可见”只是当时的怀疑，后来发现全零用例的根因是归约 partial 未清零。

## 坏实践

- 在动态 scale 输出上用逐行 `GlobalTensor::SetValue`，把 32B 批量事务/对齐问题留给运气（「可见性问题」只是未证实的怀疑，见失效边界；本卡保留 8 行 UB 暂存 + 32B 对齐是设计选择/机制依据，并非 310B 已独立验证的平台事实）。
- 先写“每 chunk 一次 DataCopy + 强制 chunkR 为 8 的倍数”，再发现块起点不对齐；对齐应由数据布局（8 行单元）保证，而不是靠 chunkR 的巧合。

## 误诊

- 曾把全零用例的 scale 异常归因于 `GlobalTensor::SetValue` 标量写回不可见；但改成 UB+MTE3 写回后该用例仍失败，直到把归约 partial 缓冲整体清零才消失。`SetValue` 的可见性问题并未被本 trace 独立证实，不能当作平台事实引用。

