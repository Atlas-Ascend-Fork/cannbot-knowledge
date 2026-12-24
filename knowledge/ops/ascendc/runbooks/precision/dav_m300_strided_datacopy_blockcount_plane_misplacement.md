---
type: Runbook
title: 多块 strided GM→UB DataCopy 平面错位
description: 310B 上 blockCount=32 的 2D strided DataCopy 没有把 cos/sin 四个半平面按目标地址落位，直读用例全错；改成逐行连续
  1-D 拷贝后全部匹配。
tags:
- task.debugging
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 多块 strided GM→UB DataCopy 平面错位

## 现象

位运算修复后，冒烟出现规律分布：广播路径与小直读全部 `matched=1.0`，但 Rope 的「直读 cos/sin（cosS==S）」且每 group 行数较多（33 行/组、tile 32 行）的用例 `matched=0.035275`，max_abs 约 10。用模式化输入进一步定位（x=0..63 重复、cos=1、sin=0，期望输出纯 interleave）：

```
bad rows (flat, of 132): [0, 1, 2, ..., 19] ... total 132
first bad row: 0 head: [-1.0, -1.0, -1.0, ...]  expected: [0.0, 2.0, 4.0, ...]
single-group bad rows: [0..32] of 33
S=64 single-group bad rows: [0..63] of 64
```

输出恒为 -1.0 反推（lane0: e=0,o=1; lane1: e=2,o=3）得到 cos 低半平面=1.0 正确、**sin 低半平面=1.0（应为 0）**，即 sin 平面装进来的是 cos 的数据。此前 blockCount=2 的直读小用例是通过的，出错的是 blockCount=32 的多块 strided 装载。

## 适用场景

- 工程形态：AscendC MemBase kernel，把 GM 中每行固定长度的 cos/sin 半行分平面搬入 UB。
- API 路径：`DataCopy(LocalTensor<T>&, GlobalTensor<T>&, const DataCopyParams&)`（blockCount / blockLen / srcStride / dstStride）。
- 已验证平台：310B（dav-m300）+ CANN 8.5.1；路线优先级：safety_fallback（逐行 1-D 拷贝规避）。
- 不适用：blockCount=1 的 strided 拷贝（观测正常，最终 CopyOut 仍在用）。

## 根因

在这块 310B/CANN 8.5.1 上，`blockCount=32` 的多块 2D strided GM→UB 拷贝没有把四个 cos/sin 半平面按目标地址正确落位——由「sin=0、cos=1 时输出恒为 -1.0」反推出 sin 低半平面读到的是 cos 数据，相邻平面/陈旧内容被写进了错误的目标平面。改为对每一行发连续的 1-D 拷贝（每行 32 个半元素 = 64B，32B 对齐）后，源地址完全由显式行偏移决定，不再依赖 strided 推进，四个平面全部正确。

## 解决配方

修改前（多块 strided 装载，平面错位）：

```cpp
DataCopyParams params;
params.blockLen = static_cast<uint16_t>(half_d_ * sizeof(T) / 32);            // 2 blocks
params.srcStride = static_cast<uint16_t>(d_len_ * sizeof(T) / 32 - params.blockLen); // 2 blocks
params.dstStride = 0;
params.blockCount = static_cast<uint16_t>(t);                                  // =32
DataCopy(cs_local[0], cos_global_[row * d_len_], params);
DataCopy(cs_local[t * half_d_], cos_global_[row * d_len_ + half_d_], params);
DataCopy(cs_local[2 * t * half_d_], sin_global_[row * d_len_], params);
DataCopy(cs_local[3 * t * half_d_], sin_global_[row * d_len_ + half_d_], params);
```

修改后（逐行连续 1-D 拷贝，四个半平面）：

```cpp
const uint32_t plane = TILE_ROWS * half_d_;
if (!bcast) {
    for (uint32_t r = 0; r < t; r++) {
        uint32_t src = (row + r) * d_len_;
        DataCopy(cs_local[r * half_d_], cos_global_[src], half_d_);
        DataCopy(cs_local[plane + r * half_d_], cos_global_[src + half_d_], half_d_);
        DataCopy(cs_local[2 * plane + r * half_d_], sin_global_[src], half_d_);
        DataCopy(cs_local[3 * plane + r * half_d_], sin_global_[src + half_d_], half_d_);
    }
}
```

CopyOut 侧同样避免多块 strided：`params.blockCount = 1`，逐行发 `a`/`b` 两个半行拷贝。

## 设计决策

- 选择「逐行连续 1-D」而不是「修 strided 参数」：行内半行正好 64B（32×fp16/bf16），天然满足 32B 块对齐，逐行拷贝不需要任何 stride 语义。
- 由于广播路径本来就只搬 1 行，逐行方案不增加广播路径开销；直读路径多出 (t-1) 次 MTE2 指令，但消除了一整类平面错位风险。
- 该权衡在后续性能采集里表现为直读路径相对广播路径略慢，属已知规避代价。

## 系统信息

- 平台：310B（Ascend310B1 / dav-m300 / DAV_3002）
- 软件栈：torch_npu 2.9.0 + CANN 8.5.1，远程 aarch64 同机编译运行
- kernel 结构：MemBase，TILE_ROWS=32，QUEUE_DEPTH=2，cos/sin 四半平面 staging

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 多块 strided 版本：直读多 tile 用例 `matched=0.035275`，且 sin=0 时输出恒为 -1.0，反推 sin 平面=1.0（读到 cos 数据）；同批 blockCount=2 的小直读用例 `matched=1.000000`。来源平台：310b；证据等级：tool_observed
- 逐行 1-D 版本：冒烟 10 个形态（fp16/bf16 × 直读/广播/大 S/多 group）全部 `matched=1.000000`，bf16 含大 S 广播逐位一致。来源平台：310b；证据等级：tool_observed
- 最终全量精度 67/67 通过（含跨 tile、广播、边界形态）。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：reproduce and trace root cause to mechanism layer——尚未用独立探针二分 embedding 到具体失败块（只证明 blockCount=32 出错、blockCount=2 通过；确切阈值与是参数单位误读还是硬件缺陷未定性）。在定性前不要假定「所有 blockCount≥2 都坏」。
- 多块 strided MTE3（UB→GM）未观测到异常（最终仍用 blockCount=1，未做多块对照）。
- 若行内半行不是 32B 整数倍，逐行 1-D 方案不再成立，需要重新设计对齐。

## 坏实践

- 先用「看起来最省指令」的多块 strided 方案并让广播路径的通过掩盖了直读路径的问题；跨代迁移时对 MTE 2D 语义应先做最小对照（blockCount=1/2/N 各一组）。
- 分析文档曾把结论写成「所有 t≥2 直读用例全错」，但同批冒烟里 blockCount=2 的直读用例实际通过——结论外推超出了观测，后续排查因此多花一次。

