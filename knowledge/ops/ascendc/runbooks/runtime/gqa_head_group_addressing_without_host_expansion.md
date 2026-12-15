---
type: "Runbook"
title: GQA 头组寻址：host 不物化 H→HV 扩展，核内按 u/(HV/H) 读
description: q/k 只有 H 个头而 value 侧有 HV 个头时，不再在 host 做 expand+contiguous 物化，改为打包 H 个头、kernel 用 u/(HV/H) 算 q/k 基址；全量 50/50 不变。
tags: [task.optimization, topic.data_movement, topic.compute.indexing]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/data_structures/GlobalTensor/SetGlobalBuffer.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-11T07:14:16Z'
platforms: ["310p"]
---

# GQA 头组寻址：host 不物化 H→HV 扩展，核内按 u/(HV/H) 读

## 现象

一个 分块递推线性注意力的 q/k 是 GQA 布局：`q,k` 的形状是 `[B,T,H,K]`，而 `v`（以及 `beta`/`g`）是 `[B,T,HV,V]`，`HV = H * group`。kernel 的任务粒度是 value unit `u ∈ [0, B*HV)`，每个 unit 需要读“自己那个 value 头”对应的 q/k。

初始做法是 host 直接做组展开：

```cpp
    auto to32 = [&](const torch::Tensor& t, bool expandGroup) -> torch::Tensor {
        torch::Tensor x = t.to(torch::kFloat32);
        if (expandGroup && group > 1) {
            x = x.unsqueeze(3)
                   .expand({B, T, H, group, x.size(3)})
                   .reshape({B, T, HV, x.size(3)})
                   .contiguous();
        }
        return x;
    };
    torch::Tensor q32 = to32(q, true);
    torch::Tensor k32 = to32(k, true);
```

`expand` 是视图，但 `reshape(...).contiguous()` 会**真的把 q/k 复制 `group` 份**（`[B,T,HV,K]` 的 f32 张量），随后又要在打包时再拷一次进 `f32all`。对 `group>1` 的案例（本例 40/50 例是 `state_v_first`、多数 `group>1`），这是全尺寸的冗余搬运与内存占用。

## 适用场景

- 工程形态：kernel 直调 + host 打包（raw launch）；GQA/MQA 布局的注意力类算子。
- API 路径：host `unsqueeze/expand/reshape/contiguous` 与 `narrow().copy_`；kernel `GlobalTensor::SetGlobalBuffer` + 基址算术。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/m200）+ CANN 9.1.0。
- 适用粒度：`operator_family`（value 侧头数 ≥ query 侧头数、且 kernel 按 value unit 并行的算子）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：`HV` 不是 `H` 的整数倍（无头组语义）；q/k 与 v 的 token 布局不同（需要额外重排）时不适用。

## 判别方法

1. **查 host 里有没有 `expand(...).contiguous()` 或 `repeat_interleave`**：只要 `group>1` 且后续有 `contiguous`/`copy_`，就是在物化冗余。
2. **算一遍浪费量**：q/k 各多 `group` 倍元素；本例 `group = HV/H`，打包段从 `2*(B*HV*Tp*128)` 降到 `2*(B*H*Tp*128)`（q/k 各少 group 倍）。
3. **确认 kernel 侧能算回头索引**：unit `u` 对应的 value 头是 `u`，对应 q/k 头是 `u / (HV/H)`；只要 host 打包时按 `H` 个头排，kernel 用整数除法即可。
4. **精度判据**：这是纯寻址改动，验收应为“全量精度报告不变”（本例 50/50，误差指标不变）。

## 根因

**根因句：host 为了“让每个 value unit 都能按 `u` 直接索引 q/k”，把 q/k 物理展开成 `HV` 份；但 kernel 完全可以用 `u / (HV/H)`（即 `u / group`）反算 q/k 头，展开是不必要的全尺寸复制。**

推导：设 `group = HV/H`。value unit `u` 的 value 头是 `u`；同一个 unit 的 q/k 头是 `u / group`（整数除法，`group` 个连续 unit 共享一个 q/k 头）。host 只需按 `H` 个头打包 q/k（打包量少 `group` 倍），kernel 读 q/k 时用 `qkBase = (bh / group) * Tp * K128 + c*T64*K128`，其余（v/g/beta/output）仍按 `u` 索引。

## 解决配方

注意：下文 kernel 入参沿用 `H` 表示 value 头数（即上文的 `HV`）、`Hq` 表示 query 头数（即上文的 `H`），符号与上文不同。

kernel 入参与打包段：把 `Hq`（= query 头数）单独传入，q/k 段长度按 `Hq` 计算（verbatim）：

```cpp
    int32_t Bf, int32_t H, int32_t Hq, int32_t Tp, int32_t T, int32_t Mc, int32_t units,
```

```cpp
    // 段序: q32(Hq) | k32(Hq) | rawg32(HV) | dt_bias[HV,128] | A_log[32]。
    // P136 head grouping: value unit u 读取 q/k 的 u/(H/Hq) 头，不再物化扩展。
    {
        __gm__ float* base = reinterpret_cast<__gm__ float*>(f32all);
        const int64_t qSeg = static_cast<int64_t>(Bf) * Hq * bhEls;
        const int64_t gSeg = static_cast<int64_t>(Bf) * H * bhEls;
        gmQ.SetGlobalBuffer(base, qSeg);
        gmK.SetGlobalBuffer(base + qSeg, qSeg);
        gmRG.SetGlobalBuffer(base + 2 * qSeg, gSeg);
        gmGBias.SetGlobalBuffer(base + 2 * qSeg + gSeg,
                                static_cast<int64_t>(H) * K128);
        gmALog.SetGlobalBuffer(base + 2 * qSeg + gSeg + static_cast<int64_t>(H) * K128,
                               32);
    }
```

每 chunk 的基址（verbatim）：

```cpp
            const int64_t tBase = bh * Tp + static_cast<int64_t>(c) * T64;
            const int64_t qkTBase = (bh / (H / Hq)) * Tp + static_cast<int64_t>(c) * T64;
            const int64_t qBase = tBase * K128;
            const int64_t qkBase = qkTBase * K128;
```

读 q/k 时改用 `qkBase`（verbatim，两处）：

```cpp
                DataCopy(P1, gmQ[qkBase],
```

```cpp
                DataCopy(P1, gmK[qkBase],
```

host 侧：打包按 `H` 个头、`to32` 不再做组展开（verbatim）：

```cpp
    // ---- staging: dtype→f32；P136 head grouping 消除 q/k 的 H→HV 物化 ----
    auto to32 = [&](const torch::Tensor& t) -> torch::Tensor {
        return to_float_exact(t, stream, f32);
    };
```

```cpp
    const int64_t units = B * HV;
    const int64_t segN = B * HV * Tp * 128;
    const int64_t qSegN = B * H * Tp * 128;
```

```cpp
    // ---- 5 段 f32 打包单指针: q(H) | k(H) | rawg(HV) | dt_bias | A_log ----
    const int64_t packedN = 2 * qSegN + segN + HV * 128 + 32;
    torch::Tensor f32all = at::empty({packedN}, f32);
    {
        auto dst = f32all.view({packedN});
        dst.narrow(0, 0, qSegN).copy_(q32b.reshape({-1}));
        dst.narrow(0, qSegN, qSegN).copy_(k32b.reshape({-1}));
        dst.narrow(0, 2 * qSegN, segN).copy_(rg32b.reshape({-1}));
        dst.narrow(0, 2 * qSegN + segN, HV * 128).copy_(gb32.reshape({-1}));
        dst.narrow(0, 2 * qSegN + segN + HV * 128, 32).copy_(al32.reshape({-1}));
    }
```

blocked 预排时的头数（verbatim）：

```cpp
        return src.transpose(1, 2).contiguous().view({B, x32.size(2), Tp, 128});
```

## 设计决策

- **为什么用整数除法而不是 host 侧再传一张映射表**：`group` 个连续 unit 共享一个 q/k 头是 GQA 的定义，`u/(H/Hq)`（即 `u/group`）是闭式；传表增加参数与一致性风险。
- **为什么保留 `2*qSegN` 的两段（q 与 k）而不是合并**：`f32all` 是单指针打包（裸 launch 参数指针过多的规避），段序改动会牵连核内偏移；这里只改每段长度与偏移公式。

## 性能影响

- 收益是“少搬 `group` 倍的 q/k”：host 侧不再物化 `[B,T,HV,K]` 的 f32 张量，打包量从 `3*segN` 降到 `2*qSegN + segN`。
- 该版本（与 bf16 cvt、eye 持久化组合）只完成精度验证（50/50），**未执行性能采集**；因此不给出相对收益（未验证）。
- 单例侧：quick 一直受全局 msprof 锁与首-session 罚项影响，未拿到可用对比（未验证）。

## 验证信号

310P3 / CANN 9.1.0 上的实测：

- 组合版本（bf16 cvt + eye 持久化修正 + head grouping）全量 50 例：**case[50/50] 全部 matched**，退出码 0（来源平台：310p；证据等级：tool_observed）。
- 前 44 例（含 `case7`/`case22` 两个曾经的失败案例）在更早一次读数里已全 matched（来源平台：310p；证据等级：tool_observed）。
- 段偏移改动后 kernel 能正常构建、launch 并跑完全量电池（来源平台：310p；证据等级：tool_observed）。
- 性能：**未验证**——未执行性能采集，因此不声称任何相对收益（来源平台：310p，仅精度实测；证据等级：tool_observed）。

## 失效边界

- `HV % H != 0` 时无头组语义，禁止用 `u/(HV/H)`。
- 只有当“value unit 与 q/k 头的映射是连续分组”时成立；若实现是 strided 映射（例如 interleaved），需要改成显式映射。
- 只在 310P3/CANN 9.1.0 实测；其他平台未验证（未验证，推断可迁移——纯索引算术）。
- 未决项：性能收益未测（应测 host 侧搬运量的下降与全量几何平均）。
- 未决项：`gvalid`/`Tp` 在不同 `H` 下的边界（例如 `H=1, HV=4`）已跑过全量电池，但未单独做逐例误差对比，只有整体 50/50。

## 坏实践

- 用 `expand(...).contiguous()` 展开 GQA 头：`expand` 本身免费，但后面的 `contiguous`/`copy_` 会把视图实体化，白搬 `group` 倍数据。
- 在 kernel 里用 `u * K` 之类的“按 value 头算 q/k 偏移”：value 头数 ≠ q/k 头数，必须除 `group`。
- 只改 host 不改 kernel（或反之）：段长与偏移必须同时改，否则 kernel 读到错位数据（构建能过、结果全错）。

## 误诊

- 曾把 bf16 案例的弱项先归到“q/k 组展开的搬运税”（agent_reported 早期假设）；实际 bf16 的主因是 host cast 的固定税（后续用 cvt kernel 处理），head grouping 主要省的是 f32 案例的 host 搬运。
