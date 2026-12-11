---
type: "Runbook"
title: "310P MatmulApiTiling 忽略 C 双缓冲且覆盖 baseK"
description: "SetDoubleBuffer(c=true) 后 tiling 仍打印 dbL0C=1；SetFixSplit 的 baseK=64 被算法覆盖成 256，transLength 可达 397312。"
tags: [task.debugging, topic.implementation.tiling, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# 310P MatmulApiTiling 忽略 C 双缓冲且覆盖 baseK

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）优化中，为了修复 MatmulImpl GM-C 路径偶发丢失单个 64×64 C tile 的问题，agent 在 host 侧 tiling 里调用

```cpp
mm.SetFixSplit(bm, bn, bk);                       // 请求 baseK=64
mm.SetDoubleBuffer(true, true, true, false);      // 请求 A/B/C 双缓冲
AscendC::tiling::TCubeTiling t;
const int64_t rc = mm.GetTiling(t);
```

并加了一次性打印：

```cpp
std::fprintf(stderr, "[ol55] tiling dbL0C=%d baseM=%d baseN=%d baseK=%d transLen=%d\n",
             t.dbL0C, t.baseM, t.baseN, t.baseK, t.transLength);
```

实际运行（device 5）打印为：

```
[ol55] tiling dbL0C=1 baseM=64 baseN=64 baseK=256 transLen=397312
```

三个事实同时出现：

1. `SetDoubleBuffer(c=true)` 没有被 tiling 算法采纳，`dbL0C` 仍是 1（单缓冲）。
2. 请求的 `baseK=64` 被算法覆盖为 256（`SetFixSplit` 的注释本身写的是 initial value/hint）。
3. 该 64×64 tile 的 `transLength` 是 397312 B（约 388KB），远大于当时 kernel 交给 `SetLocalWorkspace` 的 32KB。

随后仍跑固定权重 diag_race（case11 11 次），损坏 3 次，说明 C 双缓冲这条路没有改变损坏行为；同时 `transLength=397312` 反过来解释了前一轮 `enableUBReuse=false` 实验为何恶化。

## 适用场景

- 工程形态：kernel 直调 + host 侧 `matmul_tiling::MatmulApiTiling` 生成 `TCubeTiling`。
- API 路径：`SetFixSplit(baseM,baseN,baseK)`、`SetDoubleBuffer(a,b,c,bias)`、`GetTiling(TCubeTiling&)`；kernel 侧 `MatmulImpl::SetLocalWorkspace`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（310P 上所有用该 tiling 库配置 C 双缓冲/固定 baseK 的算子）。
- 路线优先级：`banned`（把 `SetDoubleBuffer(c)` 当 310P 的 C 竞态修复手段；把 `SetFixSplit` 当精确控制 baseK 的手段）。
- 明确不适用/未验证：其它 SoC / CANN 版本的 tiling 算法是否采纳这些字段未验证。

## 根因

这是 tiling 库的“请求 vs 实际”契约问题，不是调用写法错误：

- `SetDoubleBuffer` 的实现不在随包源码里（在预编译 tiling 库中），可观察到的结果是 `dbL0C` 保持 1；`matmul_tiling_algorithm.h` 里 `dbL0C_ = DB_OFF` 的默认值也提示 normal tiling 路径并不默认开启 C 双缓冲。
- `SetFixSplit` 的头文件注释是 “initial value for parameter M/N/K”，算法可以在满足资源约束时改写；在本 trace 中 64×64 tile 被改成 baseK=256，而 128×256 tile 时请求的 baseK=64 反而被接受（见 [一 C tile 一次 IterateAll 卡](one_ctile_iterateall_forces_basek64_k_order.md)）。所以 baseK 不是稳定的用户可控量。
- `transLength` 是 tiling 算出来的 UB 临时空间需求，kernel 必须按它提供 `SetLocalWorkspace`（`matmul_client.h` 用 `localWorkspace_[cubeTiling.GetTransLength()]` 偏移）；它不是常量，随 tile/baseK 变化，本 trace 见过 135168、331776、397312 等值。

## 尝试实现

```cpp
// 文件：op_host/outlook_attention.cpp（A3，host-only 改动）
mm.SetFixSplit(bm, bn, bk);
// Double-buffer L0C (the C matrix).  diag_race localized the intermittent
// corruption to a single 64x64 C tile of a large-N linear; with dbL0C=1 the
// same L0C buffer is reused for consecutive C tiles and the fixpipe readout
// can race the next tile's Mmad on this platform.  Keep A/B double buffering.
mm.SetDoubleBuffer(true, true, true, false);
AscendC::tiling::TCubeTiling t;
const int64_t rc = mm.GetTiling(t);
TORCH_CHECK(rc != -1, "matmul tiling computation failed");
{
    static bool dbPrinted = false;
    if (!dbPrinted) {
        dbPrinted = true;
        std::fprintf(stderr, "[ol55] tiling dbL0C=%d baseM=%d baseN=%d baseK=%d transLen=%d\n",
                     t.dbL0C, t.baseM, t.baseN, t.baseK, t.transLength);
    }
}
```

## 预防

- 任何依赖 tiling 字段的 kernel 行为，先打印实际 `TCubeTiling`（dbL0C/baseM/baseN/baseK/transLength）再设计实验；不要假设请求值等于实际值。
- 用 `transLength` 动态确定 `SetLocalWorkspace` 的大小（或至少校核 tiling 打印），不要写死 32KB。
- 想改变 K 累加顺序时，不要只改 `SetFixSplit` 的 baseK；先验证 tiling 是否接受。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上的 A3 构建与固定权重 diag_race：host 加 `SetDoubleBuffer(true,true,true,false)` 后打印实际 tiling，并跑 case11 的多次自一致性检查。

- 运行日志打印 `[ol55] tiling dbL0C=1 baseM=64 baseN=64 baseK=256 transLen=397312`，证明 C 双缓冲请求未生效、请求 baseK=64 被覆盖为 256（来源平台：310p；证据等级：tool_observed）。
- 同一构建上 diag_race case11 出现 `corruption events: 3 / 11 runs`，损坏未消失（来源平台：310p；证据等级：tool_observed）。
- 另一次 128×256 tile 的 tiling 打印为 `baseM=128 baseN=256 baseK=64`，说明 baseK 的实际值随 tile 形状变化而非随请求（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 的 `MatmulApiTiling` 上实测；其它版本是否采纳 `SetDoubleBuffer(c)` 未验证。
- 本卡不证明“C 双缓冲一定不能修这类竞态”，只证明“在本平台这个 tiling 路径上请求不生效”。
- 未决项（优先）：定位 `SetDoubleBuffer` 的预编译实现与 `dbL0C_` 的赋值路径，确认 310P normal tiling 是否在代码里硬编码 `DB_OFF`；以及为什么 64×64 tile 会把 baseK 抬到 256。

## 坏实践

- 把 `SetDoubleBuffer(c=true)` 当成已生效的修复继续做验收；实际 tiling 打印 `dbL0C=1`，后面的精度结果会被误读成“C 双缓冲无效”。
- 用 `SetFixSplit(bm,bn,64)` 来“对齐 vendor 的 baseK=64”；tiling 可能把它改成 256，导致 K 累加顺序实验从一开始就不是你以为的配置。
