---
type: "Runbook"
title: 指针键staging缓存被地址回收污染
description: torch分配器跨调用复用data_ptr，ptr+shape+dtype或ptr+version缓存均可能命中旧内容；持源引用只是必要边界。
tags: [task.debugging, topic.precision, topic.memory]
status: stable
sources: []
created_at: '2026-11-18T15:13:09Z'
updated_at: '2026-11-18T15:13:09Z'
platforms: [310p]
---

# 指针键staging缓存被地址回收污染

## 适用场景

- 工程形态：torch-extension host 侧跨调用缓存权重 permutation/broadcast staging 或 bf16→fp16 widen。
- API 路径：`data_ptr`、`_version`、`std::unordered_map`、缓存 `std::pair<at::Tensor,at::Tensor>` 持源引用、torch caching allocator。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / NpuArch 2002），CANN 9.0.0；frontmatter 仅登记 `310p`。
- 适用粒度：`operator_family`。
- 路线优先级：`banned`——禁止把不含源对象生命周期的裸指针键当作内容身份。
- 明确不适用 / 未验证场景：并发 in-place 修改和缓存淘汰策略需另行评审；持源引用方案的性能与整电池单点收益未验证。

## 现象

为消除小形状 staging 地板，LSTM host 增加按 `(data_ptr,numel,dtype,split,laneW)` 键控的权重缓存。定向探针通过，但连续精度电池中一个此前稳定的用例出现确定性错值；不同 case 释放旧张量后，新张量获得相同地址。

另一项 FFN widen 缓存把键扩为 `(data_ptr,_version,numel)`，小子集通过，完整电池仍出现 `det=False` 和大量 NaN。新对象的 `_version` 又从 0 开始，因此增加 version 并没有消除跨对象地址复用碰撞。

## 失败路线

实际写入的 staging 缓存 lambda 如下，键中没有源对象生命周期或内容身份：

```cpp
    auto cachedStage = [&](const at::Tensor &src, const char *tag, int64_t split, int64_t laneW,
                           int64_t K, bool toHalf) {
        std::ostringstream ks;
        ks << tag << "_" << src.data_ptr() << "_" << src.numel() << "_" << src.scalar_type()
           << "_" << split << "_" << laneW;
        std::lock_guard<std::mutex> lk(gStageCacheMu);
        auto it = gStageCache.find(ks.str());
        if (it != gStageCache.end()) {
            return it->second;
        }
        at::Tensor t = permRows(src, split, laneW, K, toHalf);
        gStageCache.emplace(ks.str(), t);
        return t;
    };
```

客观失败为 `out_md=4.42e-01, matched_ratio=0.7368`；回退该缓存、保留独立的 workspace-empty 改动后，完整 60 项精度恢复。

另一项实际失败实现把 `_version` 加入裸指针键，仍不能标识跨对象内容生命周期：

```cpp
at::Tensor WidenCached(const at::Tensor &t)
{
    // bf16 -> fp16 widen, memoized on (data_ptr, _version): fixture-frozen weights
    // widen once; in-place mutation invalidates via _version.
    static std::mutex mu;
    static std::unordered_map<std::string, at::Tensor> cache;
    const std::string key = std::to_string(reinterpret_cast<uint64_t>(t.data_ptr())) + "_" +
                            std::to_string(static_cast<int64_t>(t._version())) + "_" +
                            std::to_string(t.numel());
    {
        std::lock_guard<std::mutex> lk(mu);
        auto it = cache.find(key);
        if (it != cache.end()) {
            return it->second;
        }
    }
    at::Tensor w = t.to(at::kHalf);
    std::lock_guard<std::mutex> lk(mu);
    if (cache.size() > 128) {
        cache.clear();
    }
    cache.emplace(key, w);
    return w;
}
```

后续安全边界改造让缓存项同时持有源张量，使其地址在缓存项存活期间不能回收。该代码是必要边界的实现，不是本卡宣称的整电池单点修复：

```cpp
at::Tensor WidenCached(const at::Tensor &t)
{
    // bf16 -> fp16 widen, memoized per SOURCE TENSOR LIFETIME: the entry keeps a
    // reference to the source, so its data_ptr can never be recycled by the
    // caching allocator while the entry lives (address-reuse collisions were the
    // battery NaN/det=False root cause). In-place mutation bumps _version -> miss.
    static std::mutex mu;
    static std::vector<std::pair<at::Tensor, at::Tensor>> cache;   // (source, widened)
    const int64_t ver = static_cast<int64_t>(t._version());
    {
        std::lock_guard<std::mutex> lk(mu);
        for (auto &e : cache) {
            if (e.first.data_ptr() == t.data_ptr() && e.first.defined() &&
                static_cast<int64_t>(e.first._version()) == ver && e.first.numel() == t.numel()) {
                return e.second;
            }
        }
    }
    at::Tensor w = t.to(at::kHalf);
    static int cloneMode = [] {
        const char *e = std::getenv("FFN_WIDEN_CLONE");
        return e != nullptr ? std::atoi(e) : 1;
    }();
    if (cloneMode) {
        w = w.clone();   // fresh second allocation: the .to() output on H2D-sourced
                         // bf16 weights trips a vendor transdata fault downstream
    }
    std::lock_guard<std::mutex> lk(mu);
    if (cache.size() > 128) {
        cache.clear();
    }
    cache.emplace_back(t, w);
    return w;
}
```

## 根因

torch caching allocator 会在源对象释放后复用相同 `data_ptr`。新张量可以具有相同地址、元素数、dtype 和初始 version，缓存却把旧地址映射到旧内容，属于确定性内容串台，不是 kernel 数值回归。

`_version` 只在同一个 TensorImpl 的原地修改中递增，不能标识跨对象内容生命周期。allocator 复用 ptr 后，`(ptr,version,numel)` 仍可碰撞并返回旧 widen。持源引用可阻止缓存项存活期间的地址回收，但持源后的完整电池仍有其他独立失败，不能据此宣称整电池已经修复。

## 设计决策

裸指针键及裸 `(ptr,version)` 路线均判为 `banned`。LSTM staging 缓存整线回退，不接受“基准输入不变所以指针键够用”的假设，因为 benchmark 不同 case 会重新分配。

FFN 的持源引用只是必要安全边界，不宣称它单独使整电池全绿。缓存淘汰会同时释放 source/widened，需另行验证；如需内容键或不同淘汰策略，必须作为新方案重新验证，不能追认本轮。

## 系统信息

CANN 9.0.0 / Ascend310P3；`lstm_310p_host.cpp` 的 `gStageCache` 和 `cachedStage`，以及 `ffn_310p_host.cpp::WidenCached`。`ws=empty` 是独立保留改动，不与本负结果绑定。

## 预防

- 指针键缓存必须分析源对象生命周期和 allocator 地址回收。
- 把 TensorImpl 生命周期与 `_version` 语义分开分析。
- 连续多个重新分配不同内容的输入做电池，不能只测同一张量 warmup。
- 地址复用、in-place 修改和缓存淘汰都要进入设计审查。
- 发现后回退缓存本身，不通过改测试期望掩盖。

## 验证信号

来源为同一 staging/widen 缓存实验的连续电池、失败输出与回退对照。

- staging 缓存版本出现确定性 `maxdiff=0.442、matched_ratio=0.7368`（来源平台：310p；证据等级：tool_observed）。
- 回退 staging 缓存后，完整 60 项精度、确定性和非有限检查通过（来源平台：310p；证据等级：tool_observed）。
- 裸 `(ptr,version,numel)` widen 缓存出现 `det=False` 与大规模非有限输出（来源平台：310p；证据等级：tool_observed）。
- 改为持源引用后，完整电池仍报告 `det=False` 与 NaN；本信号只支持“持源引用未单独使整电池全绿”，不解释剩余失败的根因（来源平台：310p；证据等级：tool_observed）。
- 后续独立修复在两处 tiling cache 的 fresh-staging H2D 后增加流同步，定向 big-MoE 探针由非有限输出恢复为 `det=True、nf=0`；该信号只关闭 fresh-staging 的定向 NaN 复现，不能归因于持源引用，也不代表当时整电池全绿（来源平台：310p；证据等级：tool_observed）。

## 失效边界

本卡否决不含源生命周期的裸指针键，不证明所有缓存都不可用。持源引用、版本校验和内容键是不同机制；持源方案的完整收益未单变量测量。未决项：如需重试，先做分配器地址复用单元测试，并独立测试并发原地写和淘汰时的生命周期。其他平台未验证，推断可迁移。

## 坏实践

把 `data_ptr` 当内容身份证，认为 `_version=0` 能区分两个先后占用同一地址的新张量，或只以 warmup 重复调用同一批张量验证缓存命中，都会漏掉跨对象碰撞。

## 误诊

最初把 LSTM 失败形状当作 N-mode 的新数值 bug；对照 case 间地址复用后，根因转为 host 缓存污染。FFN 的 NaN 也曾被全归因于 widen；后续 fresh-staging 同步的定向实验独立关闭 big-MoE NaN，因此本卡不宣称持源引用单点修复整电池。
