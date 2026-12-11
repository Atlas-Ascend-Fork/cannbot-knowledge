---
type: Runbook
title: "310P torch_npu 无 fp64：double 静默降级 float"
description: "Ascend310P torch_npu 不支持 fp64，double 被静默降级为 float（仅警告）——真值合成脚本要避开 double dtype"
tags: [task.debugging, topic.compute.elementwise.type_conversion, topic.compilation]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: '2026-12-04T04:34:16Z'
platforms: ["310p"]
aliases: ["PB-116"]
---

# 310P torch_npu 无 fp64：double 静默降级 float

## 适用场景

- 工程形态：验证/评测脚本；在 NPU 上构造 fp64 参考（CPU double）与 device 实现对比，或做 truth-synthesis。
- API 路径：`torch.Tensor.double()` / `.cpu()` / `torch_npu` 的 dtype 支持；`F.linear` 的 dtype 检查。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu。
- 适用粒度：platform_wide（310P/torch_npu 上所有需要 fp64 参考的验证脚本与 truth 合成）。
- 路线优先级：recommended_fastpath（`.cpu().double()`，不要在 NPU 上 `.double()`）。
- 明确不适用/未验证：其它平台可能真正支持 fp64；torch_npu 其它版本是否仍静默替换未验证。

> 历史记录（PB-116，别名保留）：本卡合并既有 PB-116 与 55_OutlookAttention 的可复核实测。PB-116 原记录来自 gelu 310P 的 truth-synthesis 场景，跨算子细节不再在此展开；平台侧问题见 [`PB-114`](pb_114_ascend310p_torch_npu_f_gelu_aclnngelu_ignores_th.md)。

## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上，`torch_npu` 对 NPU 张量执行 `.double()` 时不会报错，而是打印警告 `Device do not support double dtype now, dtype cast replace with float` 并静默返回 float32 张量。结果是：在 NPU 上构造 fp64 参考（truth-synthesis / fp64 eager-parity）时，脚本以为拿到的是 fp64，实际是 fp32；若与 CPU 侧真 double 张量混用，参考链会报 `RuntimeError: mat1 and mat2 must have the same dtype, but got Double and Float`。

`applies_to: soc=Ascend310P3 (dav-m200); cann=9.0.0; bisheng=n/a; op_class=all`
`verified_on: soc=Ascend310P3; cann=9.0.0 (gelu 310p, 2026-08-13)`

- **Severity**: MEDIUM — silent precision-floor downgrade in any golden/truth pipeline.
- **Symptom**: `torch_npu` warns "Device do not support double dtype now, dtype cast replace with float" and computes at fp32; the returned tensor is fp32.
- **Consequence**: truth-synthesis scripts that request an fp64 golden ON 310P NPU silently get fp32. fp64 oracles must run on CPU (or the truth labeled fp32). Name and document the actual dtype of the artifact (e.g. `cpu_truth_outputs.pt` under `truth_source=310p_vendor_native` holds vendor-native fp32, NOT fp64).
- **Evidence**: gelu 310p kw-3 (2026-08-13) — truth re-synthesis for the 310p_vendor_native regime. Cross-ref [`PB-114`](pb_114_ascend310p_torch_npu_f_gelu_aclnngelu_ignores_th.md) (the companion truth-regime decision), OL-323 (artifact identity must be derivable).

## 补充：55_OutlookAttention 的可复核实测（dav-m200 / CANN 9.0.0）

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上做 fp64 eager-parity（§2.3）证据时，需要把 device 上的权重转成 CPU 的 float64 参考。第一版写法是在 NPU 张量上直接 `.double()`：

```python
wc = {n: w[n].double().cpu() for n in w}      # w[n] 在 NPU 上
...
fp64 = chain(xc, *[wc[n] for n in ("wv","bv","wa","ba","wp","bp")], ...)
```

运行即报：

```
RuntimeError: mat1 and mat2 must have the same dtype, but got Double and Float
```

日志里的 torch_npu 警告：

```
Warning: Device do not support double dtype now, dtype cast replace with float
```

即 `.double()` 在 NPU 张量上被静默替换成 float（不抛错），`wc` 实际是 float32；而 `xc = x.double()` 是在 CPU 上做的真 double。两端 dtype 混用，参考链崩溃。

修复：先把权重搬到 CPU，再 `.double()`：

```python
wc = {n: w[n].cpu().double() for n in w}
```

修复后 fp64 eager-parity 对全部 10 个 fp32 case 正常输出并全部 PASS（`fp64_parity_all_fp32.json`）。

## 判别方法

1. 看到 "must have the same dtype, but got Double and Float" 时，先检查 double 张量是在哪个 device 上创建的。
2. 在日志里搜 `Device do not support double dtype now, dtype cast replace with float`；这是 torch_npu 静默降级的标志。
3. 用 `t.dtype` / `t.device` 打印确认；fp64 参考张量一律在 CPU 上创建/转换。

## 验证信号

- 修前报错 `RuntimeError: mat1 and mat2 must have the same dtype, but got Double and Float`，并伴随 `Device do not support double dtype now, dtype cast replace with float` 警告（来源平台：310p；证据等级：tool_observed）。
- 修后（`.cpu().double()`）fp64 parity 对 10 个 fp32 case 全部 `-> PASS`，并写出 `fp64_parity_all_fp32.json`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 补充结论只在 Ascend310P3 + CANN 9.0.0 + torch_npu 上验证；其它平台/版本可能真正支持 fp64 或在 `.double()` 时抛错而非静默降级。
- 该结论只针对 torch_npu 张量的 dtype 转换；CPU 上的 fp64 计算本身不受影响。

## 坏实践

- 在 NPU 张量上直接 `.double()` 并假定得到 double；torch_npu 只打印警告，实际仍是 float。
- 看到 `must have the same dtype` 报错就去改参考链的 matmul 写法，而不检查 dtype 转换发生在哪个 device 上。
- 拿不同进程/不同权重 draw 的数值比较 fp64 参考；先固定同一 draw 再谈精度。
