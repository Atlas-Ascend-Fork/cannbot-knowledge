---
type: Runbook
title: 行归约 partial 缓冲未全清零污染 amax
description: 两级 WholeReduceMax 只在 AlignUp(body,8) 之后清零，body 与对齐点之间的 1~7 个 lane 是未初始化
  UB，进入第二级 max 后污染行 amax 与 scale。
tags:
- task.debugging
- topic.precision
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 行归约 partial 缓冲未全清零污染 amax

## 现象

11_DequantSwigluQuant 的动态量化路径按行求 `amax(|out|)` 再算 `scale = amax/127`。把每行 amax 从 Level-2 `ReduceMax` 换成两级 `WholeReduceMax`（每 64 个 fp32 折成一个 partial，再做一次 128 lane 的归约）之后，多数用例的 scale 已逐位一致，但仍有 10 个用例的 scale 大范围错误：

- 全零输入用例：q 全对（都是 0），但 scale 与 golden 差 0.75（golden 是 1e-10，ours 是某个垃圾值）；
- 若干大 H 用例：scale 只有 83%~90% 的行匹配，q 错 4.8%~5.3%；
- 极端 int32 用例：q 全对或只错 1，但 scale 明显不对。

共同特征：`H/64`（body）不是 8 的倍数，或 H 很小（body=1）；而 `body` 为 8 的倍数**且 `tail==0`**（即 H 为 512 的倍数）的用例 scale 全对。本数据集里 `body%8==0` 的用例恰好都满足 `tail==0`；`body%8==0` 但 `tail>0` 时 tail partial 之后的对齐 padding 仍会污染，并非通用保证（见根因）。

出错版本的 `RowMax` 在写完 body 个 partial 后，只从“对齐后的位置”开始清零：

```cpp
if (tail > 0) {
    uint32_t off = ((p + 7u) / 8u) * 8u;       // tail partial 的 32B 对齐落点
    WholeReduceMax(part[off], src[body * 64u], tail, 1, 1, 1, 8, ...);
    p = off + 1u;                              // tail partial 占 1 个 lane
}
uint32_t pad = ((p + 7u) / 8u) * 8u;           // = off + 8，越过 tail partial
if (pad < 128u) {
    Duplicate(part[pad], 0.0f, 128u - pad);   // abs values >= 0 -> 0 pad is neutral
}
```

## 适用场景

- 工程形态：自实现行归约（两级 `WholeReduceMax`，`ReduceOrder::ORDER_ONLY_VALUE`），partial 缓冲固定 128 个 fp32、第二级用 2 个 repeat 覆盖 128 lane。
- API 路径：`WholeReduceMax(dst, src, mask=64, repeatTimes=body, dstRepStride=1, srcBlkStride=1, srcRepStride=8)`。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：单行归约的 partial 缓冲初始化。
- 路线优先级：recommended_fastpath。

## 根因

第二级归约对 `part[0..63]` 和 `part[64..127]` 整体取 max，所以 partial 缓冲里**每一个**被覆盖的 lane 都参与结果。修复前的清零起点由 `pad = AlignUp(p,8)` 决定，而 `p` 在 tail 分支被推进到 `off+1`（`off = AlignUp(body,8)` 是 tail partial 的 32B 对齐落点），因此 `pad = off+8`，实际只清了 `[off+8, 128)`。未初始化、但仍会进入第二级 max 的 lane 有两段：(1) `[body, off)`——无 tail 时就是 `[body, AlignUp(body,8))` 这 1~7 个 lane；(2) tail partial 之后到下一个对齐边界 `[off+1, off+8)` 的 1~7 个 lane。它们都是上一轮 chunk / 其它算子留在 UB 的未初始化值（绝对值可能远大于真实 amax），被第二级 max 当成 partial 吸收，于是 amax（乃至整行 scale）被污染。H=64 时 body=1、tail=0，漏掉的是 lane 1~7，正好解释“全零输入却算出非零 amax”。注意 tail partial 本身写在 `part[off]`，而 `pad=off+8` 已越过它，所以清零**不会**清掉 tail 归约——真正的缺口是 tail 两侧的对齐 padding。

## 解决配方

修复前（只在对齐点之后清零）：

```cpp
uint32_t p = 0;
if (body > 0) {
    WholeReduceMax(part, src, 64, static_cast<int32_t>(body), 1, 1, 8,
                   ReduceOrder::ORDER_ONLY_VALUE);
    p = body;
}
if (tail > 0) {
    uint32_t off = ((p + 7u) / 8u) * 8u;
    WholeReduceMax(part[off], src[body * 64u], static_cast<int32_t>(tail), 1, 1, 1, 8,
                   ReduceOrder::ORDER_ONLY_VALUE);
    p = off + 1u;   // tail partial 占 1 个 lane；pad=AlignUp(off+1,8)=off+8，越过 tail
}
uint32_t pad = ((p + 7u) / 8u) * 8u;
if (pad < 128u) {
    Duplicate(part[pad], 0.0f, 128u - pad);
}
```

修复后（写 body 之前把 128 lane 全部清零）：

```cpp
// NOTE: the whole 128-lane partial buffer is zeroed BEFORE the body write.
// Zeroing only from AlignUp(body,8) leaves the 1..7 lanes between `body`
// and the aligned pad uninitialised; those garbage lanes then enter the
// level-2 max (root cause of the all-zero / H%512!=0 scale corruption).
__aicore__ inline float RowMax(const LocalTensor<float>& src, uint32_t count)
{
    LocalTensor<float> part = partBuf_.Get<float>();
    LocalTensor<float> mx2 = mxBuf_.Get<float>();
    // Precondition for the fixed 128-lane part: tail==0 ? body<=128 : body<=120.
    Duplicate(part, 0.0f, 128u);                 // abs >= 0 -> zeros are neutral
    uint32_t body = count / 64u;
    uint32_t tail = count - body * 64u;
    uint32_t p = 0;
    if (body > 0) {
        WholeReduceMax(part, src, 64, static_cast<int32_t>(body), 1, 1, 8,
                       ReduceOrder::ORDER_ONLY_VALUE);
        p = body;
    }
    if (tail > 0) {
        uint32_t off = ((p + 7u) / 8u) * 8u;      // keep tail dst 32B aligned
        WholeReduceMax(part[off], src[body * 64u], static_cast<int32_t>(tail), 1, 1, 1, 8,
                       ReduceOrder::ORDER_ONLY_VALUE);
    }
    WholeReduceMax(mx2, part, 64, 2, 1, 1, 8, ReduceOrder::ORDER_ONLY_VALUE);
    SyncVToS();
    float a0 = mx2.GetValue(0);
    float a1 = mx2.GetValue(1);
    return a0 > a1 ? a0 : a1;
}
```

## 设计决策

- 用“先全清零、再覆盖有效 partial”的一次性初始化，代替“精确计算需要清的区间”：清零成本是 128 个 fp32，可忽略，且不会再漏 lane。
- 放弃 Level-2 `ReduceMax`：它在 dav_m300 上的第三步通过 S pipe 做标量拷贝（`*dstLocal = *sharedTmpBuffer`），在本算子里表现为行 amax 陈旧/只取到部分行；两级 `WholeReduceMax`（Level-0）行为可控，且 partial 区间与 repeat 语义可直接核对。
- tail 的 dst 仍保持 32B 对齐（`off = AlignUp(p,8)`），避免第二个 `WholeReduceMax` 的 dst 非对齐。
- 固定 128 lane 的 partial 缓冲对本算子足够（`H/64 ≤ 78`），没有做动态扩容。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002），UB 用户 253952B。
- CANN：8.5.1；bisheng，C++17。
- 归约 API：`WholeReduceMax`，fp32，`ORDER_ONLY_VALUE`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复前全量：10 个用例 scale 失败，其中全零用例 scale 匹配率 0.0、最大绝对差 0.7504；两个 int32 极值用例分别 0.5 / 0.0；大 H 用例 0.832~0.903；int8 聚合匹配率 0.9735。来源平台：310b；证据等级：tool_observed。
- 修复前逐行调试显示：全零行 golden scale=1e-10，ours 为一个非零值；body 非 8 倍数的用例出现“错误行 amax 等于某段前缀 max”的形态。来源平台：310b；证据等级：tool_observed。
- 修复后 scale 失败用例数降为 0；此前 10 个失败用例的 scale 全部一致。来源平台：310b；证据等级：tool_observed。
- 修复后最终全量 69/69 通过，int8 聚合 0.997302、max|Δ|=1。来源平台：310b；证据等级：tool_observed。

## 失效边界

- partial 缓冲固定 128 lane 只适用于 `tail==0` 时 `ceil(H/64) ≤ 128`，或 `tail>0` 时 `body=floor(H/64) ≤ 120`（保证 `AlignUp(body,8) ≤ 127`）；否则需把 partial 扩容到至少 `AlignUp(body,8)+1` lane 并同步提高第二级 `repeatTimes`，或对 `off≥128` 分支加保护/另做尾处理，否则 tail partial 越界或长行被截断。
- 清零依赖“abs≥0 时 0 是 max 的单位元”；若改为有符号 max/min 混合归约，0 不再是中性元，需要改用 ±inf。
- 未决项：没有在 device 上单独注入已知 partial 脏值来复现，只通过 H 与 body 的模 8 相关性和修复前后计数闭环；Level-2 `ReduceMax` 的“不可靠”也只在本算子观察，未做独立最小复现。

## 坏实践

- 只清零“对齐后的尾巴”，把 `body` 到对齐点之间的 lane 默认为已初始化；partial 缓冲是跨 chunk 复用的裸 TBuf，必须整体初始化。
- 把归约结果直接当成“数学 max”，没有先验证 partial 缓冲的每个参与 lane 都写了确定值。

