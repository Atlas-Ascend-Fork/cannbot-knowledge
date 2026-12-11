---
type: "Runbook"
title: m200 多 burst DataCopy 零洞（未定因观察）
description: 44_CrissCrossAttention 的 cc_combine 在长进程里偶发零洞（固定尾部 128B、随分配历史变化）；256B 单 burst 分片在本算子 0/120 稳定。根因未定（可能是 UB 旧值/核内流水或拷贝尾部），256B 仅作本算子 workaround。
tags: [task.debugging, topic.data_movement.data_copy, topic.memory, topic.alignment]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# m200 多 burst DataCopy 零洞（未定因观察）

## 现象

在优化 `44_CrissCrossAttention` 时，`cc_combine` kernel 需要把 `a/b/x` 三个大扁平 buffer 分段读入 UB、合成后再写回。原来的 `LoadFlat/StoreFlat` 每 512 个 float 发一次 `DataCopy`，用 `DataCopyParams` 切成 8 个 burst：

```cpp
constexpr int64_t kBurstUnits = 8;   // 256B per burst
...
const int64_t nb = elems / 8;          // 32B units
const int64_t bc = nb / kBurstUnits;   // whole 256B bursts
DataCopyParams p;
p.blockCount = static_cast<uint16_t>(bc);
p.blockLen = static_cast<uint16_t>(kBurstUnits);
p.srcStride = 0;
p.dstStride = 0;
DataCopy(dst, src[off], p);
```

精度回归时出现**非确定性失败**：某些 case 单独跑是 bit-exact，放进长进程 harness 的某个 case 序列里就失败。导出的失败 tensor 分析显示：

```text
all 32-groups: [604, 605, 606, 607, 940, 941, 942, 943, 972, 973, 974, 975, 988, 1084, 1085, 1086, 1087]
group 604: elements 19328..19359  chunk 37 pos 384 (chunk elems 18944..19455)
group 605: elements 19360..19391  chunk 37 pos 416
group 606: elements 19392..19423  chunk 37 pos 448
group 607: elements 19424..19455  chunk 37 pos 480
...
sign of bad values: [0.0] n zero: 544
```

规律：**每个出问题的 512-element chunk，坏元素都是最后 128 个（位置 384..511，即最后 512B / 最后 2 个 256B burst），值恰好是 0**。哪些 chunk 出问题每次运行会变（chunk 37/58/60/61/67…），说明与分配历史/时序有关。

## 适用场景

- 工程形态：kernel 直调；GM↔UB 的扁平大块拷贝（elementwise combine、gather/scatter 的行缓冲、layout 转换）。
- API 路径：basic_api 的 `DataCopy(dstLocal, srcGlobal, DataCopyParams)` / 反向；UB 复用与 MTE2/MTE3 流水。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：exact_task（44_CrissCrossAttention 的 cc_combine 语境）。
- 路线优先级：safety_fallback（256B 单 burst 的 workaround；更小 32B 单次仅作备选，DMA 数太多）；不把 256B 当作平台级默认处方。
- 明确不适用/未验证场景：AIV/AIC 的 L1↔L0 拷贝未验证；其他芯片的 burst 行为未验证。

## 根因

根因未定。观察到的零洞与分配历史/时序相关，可能是：(a) 多 burst DataCopy 尾部丢失；(b) UB 旧值/缓冲复用竞态；(c) 核内流水或同步问题。本 trace 未把三者完全隔离。用压力测试把现象量化：

| 每次拷贝大小 | 组织形式 | 结果 |
|---|---|---|
| 512 float (2KB) | `blockCount=8, blockLen=8`（8×256B） | 8/40 次出现洞，丢失最后 128 elements（512B，最后 2 个 burst） |
| 512 float (2KB) | 简单重载 `DataCopy(dst, src, n=512)` | 10/40 次出现洞（简单重载内部仍拆 burst） |
| 256 float (1KB) | 简单重载 | 12/80 次出现洞，每次丢最后 32 elements（128B） |
| 64 float (256B) | 简单重载（单 burst） | 0/120 次出现洞 |

观察结论：在本算子的压力测试里，256B（64 个 fp32）的单 burst 拷贝 0/120 稳定；2KB/1KB 会偶发零洞。零洞内容是目的 UB 里原来的内容（`at::zeros` 场景下为 0），所以容易被误判为“kernel 没写”。注意：多 KB 的 GM↔UB DataCopy 在 310P 是常规用法，上述数据不足以推出“平台级尾部丢失阈值”。

## 解决配方

before（8-burst，偶发丢尾）：

```cpp
constexpr int64_t kBurstUnits = 8;   // 256B per burst
...
DataCopyParams p;
p.blockCount = static_cast<uint16_t>(bc);
p.blockLen = static_cast<uint16_t>(kBurstUnits);
p.srcStride = 0;
p.dstStride = 0;
DataCopy(dst, src[off], p);
```

after（每次最多 64 个 fp32 = 256B 的单 burst）：

```cpp
// GM<->UB copy for the flat combine buffers.  A *multi-burst* DataCopy
// (blockCount=8, blockLen=8) on dav-m200 sporadically loses its last two bursts
// (measured: the final 128 of 512 elements come back as whatever UB held before,
// allocation-history dependent), while a single 256B burst completes.
constexpr int64_t kFlatBurstElems = 64;   // 256B per copy, one burst

__aicore__ inline void CopyBurstsIn(const LocalTensor<float> &dst, const GlobalTensor<float> &src,
                                    int64_t off, int64_t elems)
{
    for (int64_t done = 0; done < elems; done += kFlatBurstElems) {
        const int64_t n = (elems - done < kFlatBurstElems) ? (elems - done) : kFlatBurstElems;
        DataCopy(dst[done], src[off + done], static_cast<uint32_t>(n));
    }
}

__aicore__ inline void CopyBurstsOut(const GlobalTensor<float> &dst, const LocalTensor<float> &src,
                                     int64_t off, int64_t elems)
{
    for (int64_t done = 0; done < elems; done += kFlatBurstElems) {
        const int64_t n = (elems - done < kFlatBurstElems) ? (elems - done) : kFlatBurstElems;
        DataCopy(dst[off + done], src[done], static_cast<uint32_t>(n));
    }
}
```

规则：
1. 在本算子语境下，若出现同样的尾部零洞，可先按 256B（64 个 fp32 / 128 个 half）单 burst 分片作为 workaround；这不是 310P 的平台级上限；
2. workaround 下，更大的块拆成多次 256B 拷贝，每次地址和长度都 32B 对齐；
3. 输出 buffer 即使是 `at::empty`，出问题时也会表现为“部分元素是旧值”；用 `at::zeros` 会把问题变成“确定性的 0 洞”，便于定位，但**不要用 zeros 掩盖**——该写的还是要写。

## 设计决策

- 本算子选择 256B 而不是 2KB/1KB 作为 workaround：压力测试显示 2KB 和 1KB 都会丢尾部；256B 是唯一 0/120 的粒度。代价是 DMA 指令数增加（36,992 个 float 需要约 578 次拷贝/张量），该 kernel 是 memory-bound 的小算子，正确性优先。注意：多 KB DataCopy 在 310P 是常规用法，不能据此认为平台不支持大块拷贝。
- 没有选择 `DataCopyPad`：在 m200 上该接口的 ExtParams 重载是 no-op（见 runtime-04）。
- 没有把 `at::zeros` 作为长期修复：zeros 只能把“随机旧值”变成“确定的 0”，输出仍然是错的；必须修拷贝本身。

## 预防

- 本算子语境下，出现同类零洞时可先按 256B 分片作为 workaround；不要据此把 256B 当成 310P 所有大块 DataCopy 的默认规则（多 KB 是常规用法）。
- 精度 harness 里如果出现“单独跑对、长进程里错”的零洞，先隔离 UB 复用/同步与拷贝粒度，再下结论。
- 压力测试要跑足够多次（本 trace 用 40/80/120 次），因为丢失率约 10–30%，跑 5 次可能碰不到。

## 验证信号

来源：在 310P 上对 `cc_combine` 的扁平拷贝做压力测试（同一输入重复调用，统计所有元素是否一致）。

- 8-burst 2KB 版：8/40 次出现洞，洞固定落在 chunk 位置 384..511（最后 128 个元素），值全为 0（来源平台：310p；证据等级：tool_observed）。
- 单次 2KB 简单重载：10/40 次出现洞（来源平台：310p；证据等级：tool_observed）。
- 1KB（256 float）：12/80 次出现洞，每次丢最后 32 个元素（128B）（来源平台：310p；证据等级：tool_observed）。
- 256B（64 float）：0/120 次出现洞（来源平台：310p；证据等级：tool_observed）。
- 改用 256B 分片后，`44_CrissCrossAttention` 的全量精度回归两次均 50/50 通过（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了 fp32 的 GM↔UB 扁平拷贝；half 拷贝的理论上限按字节数折算（128 个 half = 256B），但未单独做压力测试。
- 本卡的零洞与分配历史/时序相关，也可能是 UB 旧值、核内流水或缓冲复用竞态；本 trace 未把“拷贝尾部丢失”与“UB 复用 race”完全隔离。同主题卡：[shared_ub 跨流水线同步卡](../precision/shared_ub_cross_pipeline_per_direction_sync.md)、[scalar_read 卡](../precision/scalar_read_cannot_see_mte3_ub_write.md)。
- 多 KB 的 GM↔UB DataCopy 在 310P 是常规用法；256B 只是本算子语境的 workaround，不是平台上限。
- 256B 是经验安全值，不保证所有 CANN 版本/所有地址对齐下 100% 无洞；关键路径建议保留一次校验或压力测试。

### 未决项

1. 用最小 kernel 隔离“多 burst 拷贝尾部丢失”“UB 复用 race”“核内流水同步”三者，确认 2KB 单次拷贝是否真的丢尾；在此之前不下平台级结论。
2. 测 half/bf16 拷贝的 256B 边界是否同样安全。
3. 评估把多个 256B 拷贝合并成 `blockCount=N, blockLen=8` 的可行性（如果该形式稳定，可减少指令数）。

## 坏实践

- 用 8-burst 的 `DataCopyParams` 一次拷 2KB，并假设它和 CPU memcpy 一样可靠。
- 用 `at::zeros` 初始化输出，看到“洞是 0”就以为 kernel 逻辑正确。
- 把“长进程 harness 里偶发错”直接归因于 golden 或随机种子。
- 把本卡的 256B workaround 当成 310P 所有大块 DataCopy 的普适规则。

## 误诊

- 误诊为“combine kernel 的 `acc_` WAR race”：加了 `Mte3ToMte2` 后仍然有洞；真正的洞来自拷贝本身。
- 误诊为“at::empty 没写满”：把输出改成 `at::zeros` 后洞变成确定的 0，但仍然存在。
- 误诊为“msprof 并发导致的数据污染”：压力测试在没有 profiler 的进程里也能复现。
- 把零洞直接归因于多 burst DataCopy 尾部丢失——也可能是 UB 旧值/缓冲复用 race 或同步问题。
