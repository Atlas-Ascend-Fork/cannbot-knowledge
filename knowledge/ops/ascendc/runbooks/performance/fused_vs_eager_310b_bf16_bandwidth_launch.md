---
type: Runbook
title: 310B 融合 kernel vs eager：bf16 领先、fp32 打平
description: 逐元素 Rope-backward 在 310B 上单融合 kernel 与原版 eager PyTorch 链对比：bf16 用例融合侧明显更快（eager
  bf16 路径退化），最大 fp32 用例接近打平（HBM 带宽受限），小 shape 融合侧更慢（launch/指令序列开销）。
tags:
- task.optimization
- topic.implementation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 310B 融合 kernel vs eager：bf16 领先、fp32 打平

## 现象

对 `16_Batched2DRopePositionEncodingBackward` 在 310B（dav-m300 / DAV_3002，CANN 8.5.1）上做两条路线的性能对比，口径为 msprof kernel 级 Task_Duration（`--quick`，同进程 warmup=5、repeats=1、同 seed、同输入）：

- **参考路线**：原版纯 PyTorch eager 链 `out = -grad_cos.float()*sin(theta) + grad_sin.float()*cos(theta)`（逐算子拼接，10 个 perf 用例 dtype/形状混合，含 bf16 与最大 fp32）。
- **被测路线**：单个融合 AscendC kernel（3 入 1 出，连续 1-D DataCopy，静态分片，`blockDim=4`）。

观察到的相对结果（同一次会话内，两路线共用输入）：bf16 用例上融合 kernel 明显更快；最大 fp32 用例二者接近打平；小/中等 fp32、fp16 用例上融合 kernel 更慢。10/10 用例均为 valid，未进入 Stage-6 优化循环。

## 适用场景

- 工程形态：无归约、逐元素、含 sin/cos 等超越函数、输出恒 fp32 的算子，从 2201 迁到 310B（route 2201→3002）。
- 已验证平台：310B / dav-m300 / DAV_3002，CANN 8.5.1；参考路线 = 原版 eager PyTorch 链。
- 路线优先级：`recommended_fastpath`（bf16 输入、中大 shape）；小 shape 需评估 launch 开销；最大 fp32 bandwidth-bound shape 不保证融合收益。

## 根因

**该算子逐元素无归约，单 kernel 的收益取决于 eager 链的相对开销：310B 上 eager 的 bf16 路径异常退化（多个算子拼接、单次执行耗时可到数十毫秒量级），融合后收益最大；而最大 fp32 shape 两条路线都受 HBM 带宽限制，融合无法再降总字节数，故接近打平；最小的几个 shape 由 launch 与每 tile 指令序列主导，单 kernel 的 4 个 block、每 tile 约百条向量指令反而比 eager 的若干极小 kernel 更慢。**

依据：
- bf16 用例中 eager 链耗时远高于同 shape 的 fp16/fp32（本 trace 的 perf 日志显示 bf16 例 ref 侧为数十毫秒级），说明瓶颈在 eager bf16 路径而非数据量。
- 最大 fp32 用例元素数约 8.4M，按 3 入 1 出、每元素 4B 估算单次总搬运量约 4 × 8.4M × 4B ≈ 134MB；融合前后总搬运量相同，实测接近 1.0x，表现为受 HBM 带宽限制（本 trace 未采集 GB/s 复算，带宽受限是相对判断，不是定量带宽极限）。
- 最小 shape 只有 64 个元素，单 tile 一条完整 sin/cos 多项式指令链 + 一次 launch，远大于 eager 小算子链的固定开销。

## 解决配方

单个融合 kernel 的核心结构（按 block 静态切分、逐 tile 三段式）：

```cpp
__aicore__ inline void Init(...) {
    block_idx_ = GetBlockIdx();
    num_blocks_ = GetBlockNum();
    total_ = total;
    const uint32_t units = total_ / 32u;                       // 32 元素单元，保证 32B 对齐
    const uint32_t units_per = (units + num_blocks_ - 1u) / num_blocks_;
    uint32_t start = block_idx_ * units_per * 32u;
    uint32_t end = start + units_per * 32u;
    if (end > total_) end = total_;
    my_start_ = (start < total_) ? start : total_;
    my_count_ = (my_start_ < end) ? (end - my_start_) : 0u;
    if (my_count_ == 0u) return;                               // 空工作提前退出
    ... // 3 个输入 TQue + 1 个 fp32 输出 TQue，深度 2
}

__aicore__ inline void Process() {
    if (my_count_ == 0u) return;
    uint32_t off = 0, remain = my_count_;
    while (remain > 0u) {
        uint32_t cur = (remain > TILE) ? TILE : remain;
        CopyIn(off, cur);   // 连续 1-D DataCopy，三路输入
        Compute(cur);       // 全程 fp32 的 cos/sin 多项式 + 乘加
        CopyOut(off, cur);  // 连续 1-D DataCopy，输出
        off += cur; remain -= cur;
    }
}
```

blockDim 由 binding 的 `ROPE_BWD_BLOCKDIM` 环境变量控制，默认 4（探针结论：bd=1 单核在中等 shape 上明显更慢；bd 2–8 平坦（~7% 内）；≥12 无收益；探针时设备有外部争用，只取"平坦区"结论）。

## 设计决策

- 选单融合 kernel 而非"多个小算子拼接"：对 bf16 eager 退化路径最有效，同时把 sin/cos 的中间量留在 UB，避免反复落 GM。
- `blockDim=4` 作为默认值（与同批 GELU/op13 的 T4 结论一致），避免小 shape 上过度分核。
- 由于 geomean 已达标，未进入优化循环；小 shape 的 launch 开销问题在本 trace 中未单独优化（属于已知失效边界）。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002），CANN 8.5.1（pinned），编译机 = 设备机（单机）。
- 软件：torch 2.9.0+cpu / torch_npu 2.9.0，python3 3.10.12。
- 采集：ops-profiling `msprof_profile_run.sh --quick`，kernel 级 Task_Duration；ref = 原 eager 链整链求和，asc = 单融合 kernel。
- kernel：3 入 1 出、连续 1-D DataCopy、TQue 深度 2、UB 预算内。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 性能用例 10/10 valid（harness 主指标 geomean 达到 ≥1.0 阈值）。来源平台：310b；证据等级：tool_observed。
- 同会话相对排序：bf16 用例 3/3 融合侧更快；最大 fp32 用例接近打平；小/中等 fp32、fp16 用例融合侧更慢（最慢的一个小 shape 约 4 倍慢）。来源平台：310b；参考路线 = 原 eager PyTorch 链；证据等级：tool_observed。
- blockDim 探针：bd=1 在中等 fp32 shape 上明显慢于 bd≥2，bd 2–8 平坦，≥12 无收益。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 绝对耗时受同机外部 baseline 任务与另一算子 pytest 争用影响，只能采用同会话内的相对排序；blockDim 探针个别 shape 的最优值被噪声污染（例如随 bd 非单调），只取平坦区结论。
- 结论绑定"参考路线 = 原版 eager PyTorch 链 + 310B dav-m300"；换参考实现或换平台不可直接外推。
- 小 shape 融合侧更慢的问题未优化；未进入 Stage-6 循环（geomean 已 ≥1）。
- 未决项：reproduce and trace root cause to mechanism layer——eager bf16 路径为何在 310B 退化（kernel 数、调度或算子内部实现）未在本 trace 中定位到机制层。

## 坏实践

- 无（未用放宽阈值/删用例规避）。

## 误诊

- 不宜把单次 perf 中某个 shape 的融合侧落后直接当作"kernel 写得慢"：最大 fp32 shape 是带宽受限，融合不可能降低总字节数；最小 shape 是 launch 主导，单 kernel 天然吃亏。判断收益应看 dtype/shape 分层，而不是单一 shape 或 geomean 一个数。

