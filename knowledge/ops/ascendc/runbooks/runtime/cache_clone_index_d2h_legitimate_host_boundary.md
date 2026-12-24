---
type: Runbook
title: cache clone + index D2H 属合法 host 边界
description: out-of-place cache clone 与 index 的 CPU contiguous 读取是输出构造/排序决策的 host
  边界，不是把算子语义搬到 host 的 composite 实现。
tags:
- task.implementation
- topic.architecture
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# cache clone + index D2H 属合法 host 边界

## 现象

KvRmsNormRopeCache 的接口是“输入 cache → 输出 cache（未写位置保持原值）+ 按 index scatter”。在 raw-launch 绑定里
为了让 kernel 只写“被 index 命中的位置”，采用了两处 host 侧操作：

1. `k_cache.clone()` / `ckv_cache.clone()` 作为输出张量（fp16/bf16 原 dtype，不经过 device cast）。
2. 用 `index.to(at::kCPU).contiguous()` 读取 index，仅用于判断“是否存在重复目标 / 谁是最后一个写者”，再生成 skip 掩码。

评审时需要回答：这是否算“把算子计算搬到 host”的 composite 实现？是否会破坏 kernel 承载全部计算语义的约束？

## 适用场景

- 工程形态：raw-launch AscendC 算子，输出为“输入 tensor 的 clone + 稀疏写入”。
- 平台：Ascend310B1 / dav-m300 / DAV_3002 + CANN 8.5.1，实机验证。
- 粒度：host 绑定层的输出构造与 index 预处理边界。
- 路线：`recommended_fastpath`（clone 输出 + 排序决策型 D2H）。
- 不适用：需要 host 计算算子数值（RMSNorm/RoPE/量化舍入）的场景；那属于 composite，应下放到 kernel。

## 根因

把这两类 host 操作判为“合法边界”的判据是：**它们不产生任何算子数值结果**。

- cache clone：输出张量的“未写位置”必须与输入逐位相同。clone 继承 fp16/bf16 原 dtype，bytes 级复制，不引入 device
  端 cast kernel；若在 kernel 里先清零再逐位补齐，反而要额外读写全部 cache。clone 属于输出分配，不是算子数学。
- index D2H：只读取 index 的整数值，按 mode 计算“目标地址 key”并反向扫描去重；不计算 v、k_embed、不决定量化舍入、
  不产生写出的数据。它只影响“哪些行发起 DataCopy”，等价于一次参数预处理。真正落到 cache 的值全部由 kernel 计算并写入。
- 该 D2H 同步不计入 msprof 的 kernel Task_Duration（它不是 device kernel），性能口径不受污染。

## 解决配方

实现（host 绑定，节选）：

```cpp
// 输出 = 输入 cache 的 clone（原 dtype，未写位置 bit-exact；无 device cast）
at::Tensor kc_out = k_cache.clone();
at::Tensor ck_out = ckv_cache.clone();

// index 仅用于“同址多写”的排序决策：反向扫描，非最后写者标 skip
if (rows > 1) {
    at::Tensor ic = index.to(at::kCPU).contiguous();     // 只读整数，不做算子数学
    const int64_t* ip = ic.data_ptr<int64_t>();
    for (int64_t gg = (int64_t)rows - 1; gg >= 0; --gg) {
        ... // 按 mode 编 key：(b,n,idx) / (idx,n) / (cb,t,n)
        if (!seen.insert(key).second) skipv[gg] = 1;
    }
}
const uint32_t has_skip_u = has_skip ? 1u : 0u;
uint8_t* skip_ptr = has_skip ? gm(skip_npu) : gm(kc_out);
```

kernel 侧承载全部数值语义（RMSNorm 的 mean/rsqrt/gamma、RoPE 偶奇解交织、fp32→契约 dtype 的 CAST_RINT 舍入、
六种 cache 布局的偏移计算与 DataCopy）；host 只提供 clone 输出与“是否跳过该行”的布尔掩码。

## 设计决策

- clone 输出而不是 `empty` + 全量拷贝：clone 本身就是一次 copy，未命中位置天然正确，且保持 dtype。
- index D2H 只在 `rows>1` 时做；唯一 index 时 skip 掩码不分配，kernel 走 `has_skip=0` 零开销分支。
- 不把“去重”放进 kernel 逐行比较 index：那需要 O(rows²) 或额外同步；host 反向扫描一次 O(rows) 且不影响 device 口径。
- 任何需要读 kv/gamma/cos/sin 数值才能得到的结果都不放在 host；否则即越界为 composite。

## 系统信息

- 平台：Ascend310B1 / dav-m300 / DAV_3002；CANN 8.5.1；torch_npu 2.9.0。
- 工程：`TORCH_LIBRARY_IMPL(npu, PrivateUse1, ...)` + `ACLRT_LAUNCH_KERNEL`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 精度：`check_rewrite.py` 对拍中，clone 输出的未命中位置在 50 个 JSON 用例与 6 个 mode 补充用例上逐位保持（50/50 输出组 matched=1.0、6/6 mode 精确）；最终 pytest 精度汇总为 **176/176 PASS**（含 6 mode × 2 dtype、重复索引、负/越界、S=1 广播、subnormal、确定性）。来源平台：310b；证据等级：tool_observed。
- 性能：skip 掩码对官方唯一索引不生效（`has_skip=0`），11/11 perf case valid，geomean 相对改写后 ref ≥1×；index D2H 未进入 Task_Duration 口径。来源平台：310b；证据等级：tool_observed。
- 语义边界：kernel 内完成两 phase 归约/缩放/RoPE/CAST 与全部 cache 偏移写；host 代码中无 v/k 数值运算。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：无（边界判据“host 不产生数值结果”已被代码与精度/性能验证支撑）。
- index D2H 会同步当前 stream，per-call 增加 host 墙钟时间；大 rows 时 D2H 与 host 扫描有成本（本算子行数上限内可接受）。
- 若 index 在调用前由异步 device 操作产生，D2H 的同步语义保证读到当前流已完成的 index；跨流场景未验证。
- 该判据不适用于“host 侧做量化 round/clamp”等会改变输出值的预处理。

## 坏实践

- 不要把 scatter 的目标计算或量化舍入搬到 host 再逐行 H2D 写回：那是 composite，破坏“kernel 承载计算语义”，且 H2D 往返会拖垮性能。
- 不要为了“纯 kernel”而把 cache 输出改成 `empty` 后由 kernel 补齐全部未命中位置：多出的全量读写没有语义收益。

## 误诊

- 曾担心 `index.to(kCPU)` 会让 msprof 把 D2H 时间算进算子 Task_Duration；实测 Task_Duration 为 kernel 时间，D2H 不入口径，性能数据可用。若按“host 有 D2H 就等于 composite”一刀切，会误判该实现越界。

