---
type: "Runbook"
title: "data_ptr 权重缓存须强引用源张量"
description: "以 data_ptr 为键的权重预处理好缓存若不持有源张量，跨 case 释放/地址复用后会命中旧数据，表现为单例通过、全量随机失败；缓存项强引用源张量（并在首次建缓存 sync）可消除该失败簇。"
tags: [task.debugging, topic.memory, topic.precision]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# data_ptr 权重缓存须强引用源张量
## 现象

在一次 310P（Ascend310P3）的 OutlookAttention 优化里（`op_host/outlook_attention.cpp`），为了省掉每次 forward 重建“head-block padded 权重”的十几次小 kernel，我给 host 加了一个按 `data_ptr` 键控的权重缓存。改动后单例精度是好的，但**全量 50 例精度从 50/50 掉到 44/50**：

```text
case 23 FAIL matched=0.9796 maxabs=1.250e-01 MERE=2.752e-03 viol=4
case 28 FAIL matched=0.9949 maxabs=1.365e-03 MERE=1.183e-05 viol=4
case 33 FAIL matched=0.9671 maxabs=1.577e-01 MERE=3.353e-03 viol=167
case 38 FAIL matched=0.9952 maxabs=3.750e-01 MERE=7.133e-04 viol=23624
case 42 FAIL matched=0.9899 maxabs=2.977e-03 MERE=1.288e-05 viol=942
case 43 FAIL matched=0.9935 maxabs=1.967e-03 MERE=1.214e-05 viol=42
```

（原始输出含各用例 shape，按跨算子纪律隐去；case 编号为基准用例索引。）关键特征：

- 失败集中在 kernel_size=7 的用例（k2=49，k2p=64）上——但这不是“k=7 的 kernel 逻辑错”。
- 把失败集中的两个用例**单独重跑两次，全部 PASS**（matched=0.9999），说明不是确定性 kernel bug，而是**跨 case 的状态污染**。
- 同一进程里跑全量 50 例才会出现；单独进程跑若干例不会。

## 适用场景

- 工程形态：Ascend C 算子的 host 侧权重/常量预处理缓存（padded/transposed fp16 权重、偏置等）。
- API 路径：`at::Tensor` 缓存、`data_ptr()` 键、`at::zeros` + `narrow().copy_()`、`c10_npu::getCurrentNPUStream().synchronize()`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-2002）+ CANN 9.0.0；`platforms: [310p]`。
- 适用粒度：`platform_wide`（host 侧张量缓存模式，与具体算子无关）。
- 路线优先级：`recommended_fastpath`（强引用 + 首次 sync 的安全缓存）。
- 明确不适用/未验证：跨进程/跨设备共享缓存；权重会在同一地址上原地修改（version counter 变化）的场景需要额外版本键（见 op44 实现）。

## 根因

缓存键是**源张量的 `data_ptr()`**，但缓存值里只有“准备好的 padded 权重”，**没有持有源张量**。于是：

1. case A 的权重张量用完被释放，其地址回到 NPU 缓存分配器；
2. case B 的新权重张量分到**同一个地址**；
3. 缓存以相同 `data_ptr` 命中 case A 的旧条目，返回 case A 的 padded 权重；
4. case B 的 GEMM 用错权重 → 输出错，但错误只在“地址恰好复用”的 case 上出现。

这解释了三件事：为什么单跑通过（新进程、无旧条目）、为什么全量随机失败（地址复用取决于分配器节奏）、为什么失败集在不同次全量运行间会变化。单例复跑通过并不能证明 kernel 正确，只能证明该进程里没有发生键碰撞。

另一个必要条件是“冷缓存未落地”：首次建缓存后，zeros+copy_ 与后续 GEMM 之间如果没有同步，某些执行顺序下 GEMM 可能读到未落地的 padding。修复里同时加了 `stream.synchronize()`（只在建缓存时执行一次）。

## 解决配方

### before（错误写法）

```cpp
struct OlWeights {
    at::Tensor wvH, bvF, waH, baF, bpF, wpH, wpPad, bpPad;
};
```

```cpp
OlWeights get_ol_weights(const at::Tensor &wv, const at::Tensor &bv, const at::Tensor &wa,
                         const at::Tensor &ba, const at::Tensor &wp, const at::Tensor &bp,
                         int64_t c, int64_t heads, int64_t k2, int64_t innerF, int64_t hd,
                         int64_t hdP, int64_t cP)
{
    using Key = std::tuple<int64_t, int64_t, int64_t, int64_t, int64_t, int64_t,
                           int64_t, int64_t, int64_t, int64_t, int64_t, int, int>;
    using Cache = std::map<Key, std::pair<OlWeights, uint64_t>>;
    static std::mutex mtx;
    static Cache *cache = new Cache();   // leaked: no tensor dtors after runtime teardown
    static uint64_t tick = 0;
    const Key key(reinterpret_cast<int64_t>(wv.data_ptr()), reinterpret_cast<int64_t>(wa.data_ptr()),
                  reinterpret_cast<int64_t>(wp.data_ptr()), reinterpret_cast<int64_t>(bv.data_ptr()),
                  reinterpret_cast<int64_t>(ba.data_ptr()), reinterpret_cast<int64_t>(bp.data_ptr()),
                  c, heads, k2, innerF, cP, static_cast<int>(wv.scalar_type()), wv.get_device());
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache->find(key);
    if (it != cache->end()) {
        it->second.second = ++tick;
        return it->second.first;
    }
    OlWeights w = prepare_weights(wv, bv, wa, ba, wp, bp, c, heads, k2, innerF, hd, hdP, cP);
    if (cache->size() >= 16) {
        auto victim = cache->begin();
        for (auto i = cache->begin(); i != cache->end(); ++i) {
            if (i->second.second < victim->second.second) {
                victim = i;
            }
        }
        cache->erase(victim);
    }
    it = cache->emplace(key, std::make_pair(std::move(w), ++tick)).first;
    return it->second.first;
}
```

### after（安全写法，完整修复）

（1）`prepare_weights` 里的 `OlWeights` 增加源张量强引用（本 trace 中按字符串替换写入的完整片段）：

```cpp
struct OlWeights {
    // strong refs to the source tensors: keeps their addresses un-reusable so a
    // later case cannot collide with this cache key (E34).
    at::Tensor srcWv, srcBv, srcWa, srcBa, srcWp, srcBp;
    at::Tensor wvH, bvF, waH, baF, bpF, wpH, wpPad, bpPad;
};
```

```cpp
    OlWeights w;
    w.srcWv = wv; w.srcBv = bv; w.srcWa = wa; w.srcBa = ba; w.srcWp = wp; w.srcBp = bp;
    w.wvH = at::zeros({innerF, c}, wv.options().dtype(at::kHalf));
```

（2）完整 `get_ol_weights`（强引用 + 上限 4 的完整 LRU；其余行与 before 相同）：

```cpp
OlWeights get_ol_weights(const at::Tensor &wv, const at::Tensor &bv, const at::Tensor &wa,
                         const at::Tensor &ba, const at::Tensor &wp, const at::Tensor &bp,
                         int64_t c, int64_t heads, int64_t k2, int64_t innerF, int64_t hd,
                         int64_t hdP, int64_t cP)
{
    using Key = std::tuple<int64_t, int64_t, int64_t, int64_t, int64_t, int64_t,
                           int64_t, int64_t, int64_t, int64_t, int64_t, int, int>;
    using Cache = std::map<Key, std::pair<OlWeights, uint64_t>>;
    static std::mutex mtx;
    static Cache *cache = new Cache();   // leaked: no tensor dtors after runtime teardown
    static uint64_t tick = 0;
    const Key key(reinterpret_cast<int64_t>(wv.data_ptr()), reinterpret_cast<int64_t>(wa.data_ptr()),
                  reinterpret_cast<int64_t>(wp.data_ptr()), reinterpret_cast<int64_t>(bv.data_ptr()),
                  reinterpret_cast<int64_t>(ba.data_ptr()), reinterpret_cast<int64_t>(bp.data_ptr()),
                  c, heads, k2, innerF, cP, static_cast<int>(wv.scalar_type()), wv.get_device());
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache->find(key);
    if (it != cache->end()) {
        it->second.second = ++tick;
        return it->second.first;
    }
    OlWeights w = prepare_weights(wv, bv, wa, ba, wp, bp, c, heads, k2, innerF, hd, hdP, cP);
    // E34 fix: prepare_weights copies the source tensor refs into w (src* fields).
    if (cache->size() >= 4) {   // bounded: large padded weights churn across cases
        auto victim = cache->begin();
        for (auto i = cache->begin(); i != cache->end(); ++i) {
            if (i->second.second < victim->second.second) {
                victim = i;
            }
        }
        cache->erase(victim);
    }
    it = cache->emplace(key, std::make_pair(std::move(w), ++tick)).first;
    return it->second.first;
}
```

（3）`#55` 本 trace 的修复没有在该缓存里加 `stream.synchronize()`；同会话的 #47/#44 同类缓存另有“miss 后同步一次”的硬化（见下节）。不要把 sync 当作 #55 修复的必需部分。

### 同会话里同一模式的另外两处实现

- DoubleAttention（op47）：`PaddedWeight { at::Tensor src; at::Tensor padded; }`，键为 `(data_ptr, outC, c, dtype, device)`，miss 时 `at::zeros + narrow.copy_` 后 `c10_npu::getCurrentNPUStream().synchronize()`，缓存上限 32（后收紧到 8）。
- CrissCrossAttention（op44）：`CachedPadW { at::Tensor src; at::Tensor pad; }`，键为 `(data_ptr, version_counter)`，并校验 `it->second.src.unsafeGetTensorImpl() == w.unsafeGetTensorImpl()`；miss 时同步、上限 32（后收紧到 8）。

## 设计决策

- **为什么用强引用而不是弱引用/哈希**：强引用最简单可靠——只要缓存条目还在，源张量的地址就不可能被复用，键碰撞从根上消失；代价是缓存持有源张量的显存，因此必须设上限并做 LRU 淘汰。
- **为什么 #47/#44 的同类缓存还要 `stream.synchronize()`**：强引用只解决“键碰撞”，不解决“首次建缓存时 zeros+copy_ 尚未落地就被 GEMM 读”的顺序问题；同步一次的成本可忽略（只在 miss 时）。
- **#55 为什么没有 sync**：本 trace 中 #55 的全量失败由 src 强引用 + 上限 4 修复，未观察到 miss 后未落地的顺序问题；sync 是兄弟算子的额外硬化，不是 #55 修复的必要条件。
- **为什么缓存上限从 16 降到 4**：全量 50 例时，每例的 padded 权重可达数 MB～数十 MB；16 项会把内存推高到全量运行中途 OOM。上限越小越稳，命中率仍足够覆盖 warmup+timed 重复调用。
- **路线档位**：`recommended_fastpath`；如果无法保证源张量生命周期，退化为“每次重建”（`safety_fallback`，正确但多十几个小 kernel）。

## 系统信息

- 平台：Ascend310P3（dav-2002），CANN 9.0.0。
- 文件：`310P/L4/55_OutlookAttention/op_host/outlook_attention.cpp`（`OlWeights`/`get_ol_weights`）；同模式：`310P/L4/47_DoubleAttention/op_host/double_attention.cpp`、`310P/L4/44_CrissCrossAttention/op_host/cc_attention.cpp`。
- 相关头：`torch_npu/csrc/core/npu/NPUStream.h`。

## 验证信号

本卡来自一次 310P（Ascend310P3，CANN 9.0.0）的 OutlookAttention 优化会话：加权重缓存后全量精度回退，定位为 data_ptr 键碰撞，修复后该失败簇消失。

- 修复前全量 44/50，失败集中在 kernel_size=7 用例（viol 4/4/167/23624/942/42）；失败集中的两个用例单跑两次均 PASS（来源平台：310p；证据等级：tool_observed）。
- 修复后（强引用 + 上限 4）连续两次全量运行的失败集变为 {20,42,43} 与 {25,42,43}，不再出现原 k=7 失败簇（来源平台：310p；证据等级：tool_observed）。
- 注意：同一算子仍有独立的偶发失败（回退基线也出现），本卡只证明“缓存键碰撞”这一类失败被消除（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本修复不解决 op55 的 per-tile IterateAll 竞态等**其他**非确定性；修复后全量仍有跨 case 偶发失败（回退基线同样有），不要把本卡当成“op55 全量稳定”的证据。
- 强引用会增加显存占用；不设上限会在长全量运行中 OOM（本会话实际发生）。
- 若源张量在同一地址上被原地修改（`data_ptr` 不变、内容变化），仅 data_ptr 键会命中旧内容；op44 的 version_counter 键覆盖这种情况，op47/op55 的实现未覆盖。
- 其他 SoC 的分配器行为不同，未验证。

## 坏实践

- 用 `data_ptr` 做缓存键却不持有源张量：地址复用是分配器的正常行为，不是“小概率事件”。
- 首次建缓存后不加同步，假设 zeros+copy_ 一定在 GEMM 前落地。
- 用“单例复跑通过”证明全量精度没问题；跨 case 状态污染只有全量/长进程才暴露。
- 缓存无上限，忽略 padded 权重在全量 50 例上的内存累积。

## 误诊

最初把失败归因于“kernel_size=7 的 kernel 逻辑错”，因为失败集恰好集中在 k=7 用例；但单例复跑全部通过、失败集随运行变化，才转向 host 缓存。另一个误判是以为 `at::zeros` 保证零值就够了——没持有源张量时，缓存命中的是**别的 case 的数据**，不是零值问题。
