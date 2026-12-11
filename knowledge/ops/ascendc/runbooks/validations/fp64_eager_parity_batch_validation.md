---
type: "Runbook"
title: "fp64 eager-parity 批量验证 fp32 精度等价"
description: "对每个 fp32 case 同权重构造 ours/eager/fp64 三条链，gate 为 ours-vs-fp64 ≤ 2× eager-vs-fp64，批量产出 §2.3 等价证据。"
tags: [task.testing, topic.precision, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# fp64 eager-parity 批量验证 fp32 精度等价

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，fp32 边际组（本 trace 编号 28/42/43）在 strict comparator 下始终有少量元素越界，而官方 route §2.3 允许用 “fp64 eager-parity” 作为等价精度证据：如果自研实现相对 fp64 真值的误差与 vendor eager 实现相对 fp64 的误差同级（不超过 2×），就说明残余越界不是精度退化，而是与 eager 同级的 fp16-internal 近似差异。

需要一个批量、可重复、同权重的脚本：对每个 fp32 case，用同一组权重构造三条链——

- `ours`：device 上的 `ModelNew`（自研 kernel）；
- `eager`：device 上的 golden torch 链（vendor Linear/bmm/softmax/fold）；
- `fp64`：CPU 上的同一链，float64（绝对真值）；

再比较 `ours-vs-fp64` 与 `eager-vs-fp64` 的 max/MERE，gate 取 `max(2×eager_max, 1e-3)` 与 `max(2×eager_MERE, 1e-12)`。脚本最终对全部 10 个 fp32 case 输出 PASS（含此前缺证据的 case44），并写出 JSON。

关键前提：三条链必须用同一组权重，且 golden 链的参数绑定要与冻结 forward 一致（本 trace 的 frozen forward 有 `num_heads=ks_json, kernel_size=pad_json, padding=stride_json, stride=1` 的位置重绑定，以及 `h_out*w_out != L` 时的 fallback）。参数绑错会得到完全错误的 golden，从而把正常实现判成 FAIL。

## 适用场景

本卡只服务 AscendC 算子的 fp64 精度等价证据构造；通用 harness 脚本部分仅作辅助，不构成独立流程卡。

- 工程形态：评测/验证脚本；官方 route §2.3 的 fp64 eager-parity 证据生产。
- API 路径：`F.linear`/`F.unfold`/`F.avg_pool2d`/`F.adaptive_avg_pool2d`/`F.softmax`/`F.fold`；torch_npu device 与 CPU float64。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu。
- 适用粒度：`operator_family`（任何 fp32 输入、fp16-internal 的 CV/attention 算子；需要按算子替换 golden 链）。
- 路线优先级：`recommended_fastpath`（当 strict 有少量边际越界、且需要证明“与 eager 同级”时）。
- 明确不适用/未验证：只适用于 fp32 输入 case；fp16/bf16 输入不走这条证据路径；其它平台的 vendor 语义可能不同。

## 判别方法

1. 从冻结模型取 `_get_layers` 的权重（与 candidate 同进程同权重），并复现 frozen forward 的参数重绑定与 fallback。
2. 三条链都算完后，把输出统一转 CPU；用 double 计算 maxabs 与 MERE（相对误差均值）。
3. 计算 `gate_max = max(2*eager_max, 1e-3)`、`gate_mere = max(2*eager_MERE, 1e-12)`；`ours <= gate` 即 PASS。
4. 逐 case 打印 `ours / eager / gate`，并写 JSON；不要只看总体是否 PASS，要保留每个 case 的数值以便后续 draw 对比。

## 完整代码

```python
#!/usr/bin/env python3
"""fp64 eager-parity evidence for all fp32 cases (route §2.3).

For each fp32 case: build the golden chain three ways with the SAME weights
(taken from ModelNew._get_layers, which mirrors the frozen seeding, and with
the frozen forward's positional rebinding: num_heads=ks_json,
kernel_size=pad_json, padding=stride_json, stride=1):
  ours  : ModelNew on device (self-developed kernels)
  eager : golden torch chain on device, fp32 (vendor Linear/bmm semantics)
  fp64  : same chain on CPU in float64 (absolute truth)
Gate: ours-vs-fp64 max/MERE <= 2x eager-vs-fp64 max/MERE (>= floor 1e-3 max).
Writes JSON + prints a table.
"""
import json
import os
import sys

import torch
import torch.nn.functional as F

HERE = os.path.dirname(os.path.abspath(__file__))
OP_DIR = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, OP_DIR)

torch.npu.set_device("npu:0")
DEV = torch.device("npu:0")


def chain(x, wv, bv, wa, ba, wp, bp, k, p, s, heads):
    B, H, W, C = x.shape
    attn_dim = (C // heads) * heads
    hd = attn_dim // heads
    k2 = k * k
    h_out = (H + 2 * p - k) // s + 1
    w_out = (W + 2 * p - k) // s + 1
    v = F.linear(x, wv, bv).permute(0, 3, 1, 2)
    v_unf = F.unfold(v, k, p, s)
    L = v_unf.shape[-1]
    if h_out * w_out != L:
        ratio = H / max(1, W)
        w_out = int((L / ratio) ** 0.5)
        w_out = max(1, min(L, w_out))
        h_out = L // w_out
        while h_out * w_out != L and w_out > 1:
            w_out -= 1
            h_out = L // w_out
    vr = v_unf.reshape(B, heads, hd, k2, L).permute(0, 1, 4, 3, 2)
    a = F.avg_pool2d(x.permute(0, 3, 1, 2), kernel_size=s, stride=s)
    if a.shape[2] != h_out or a.shape[3] != w_out:
        a = F.adaptive_avg_pool2d(a, (h_out, w_out))
    ap = a.permute(0, 2, 3, 1)
    lg = F.linear(ap, wa, ba).reshape(B, L, heads, k2, k2).permute(0, 2, 1, 3, 4)
    sm = F.softmax(lg * (hd ** -0.5), dim=-1)
    o = sm @ vr
    outp = o.permute(0, 1, 4, 3, 2).reshape(B, attn_dim * k2 * k2, L)
    fold = F.fold(outp, output_size=(H, W), kernel_size=k, padding=p, stride=s)
    return F.linear(fold.permute(0, 2, 3, 1), wp, bp)


def meres(a, b):
    a = a.double()
    b = b.double()
    d = (a - b).abs()
    rel = d / (b.abs() + 1.0e-12)
    return float(d.max().item()), float(rel.mean().item())


def main():
    from model_new_ascendc import ModelNew
    import model as ref_entry

    groups = ref_entry.get_input_groups()
    idxs = [int(v) for v in sys.argv[1:]] or list(range(len(groups)))
    mod = ModelNew().to(DEV).eval()
    out = []
    for i in idxs:
        x, dim, ks, pad, stride_json = groups[i]
        if x.dtype != torch.float32:
            continue
        B, H, W, C = x.shape
        num_heads = int(ks)
        k = max(1, int(pad))
        s = 1
        p = max(0, int(stride_json))
        if k > H or k > W:
            k = min(k, H, W)
        if s > H or s > W:
            s = 1
        if p >= k:
            p = k // 2
        attn_dim = (dim // num_heads) * num_heads
        if attn_dim == 0:
            attn_dim = num_heads
        xd = x.to(DEV)
        layers = mod._get_layers(C, attn_dim, num_heads, k, p, s, xd)
        w = {n: layers[n] for n in ("wv", "bv", "wa", "ba", "wp", "bp")}
        with torch.no_grad():
            ours = mod(xd, dim, ks, pad, stride_json)
            eager = chain(xd, *[w[n] for n in ("wv", "bv", "wa", "ba", "wp", "bp")],
                          k, p, s, num_heads)
            xc = x.double()
            # torch_npu 不支持 fp64：必须先 .cpu() 再 .double()
            wc = {n: w[n].cpu().double() for n in w}
            fp64 = chain(xc, *[wc[n] for n in ("wv", "bv", "wa", "ba", "wp", "bp")],
                         k, p, s, num_heads)
        om, oe = meres(ours.cpu(), fp64)
        em, ee = meres(eager.cpu(), fp64)
        gate_max = max(2.0 * em, 1.0e-3)
        gate_mere = max(2.0 * ee, 1.0e-12)
        ok = (om <= gate_max) and (oe <= gate_mere)
        row = {"case": i, "shape": list(x.shape), "heads": num_heads, "k": k, "p": p, "s": s,
               "ours_vs_fp64_max": om, "ours_vs_fp64_mere": oe,
               "eager_vs_fp64_max": em, "eager_vs_fp64_mere": ee,
               "gate_max": gate_max, "gate_mere": gate_mere, "pass": bool(ok)}
        out.append(row)
        print("case %2d x=%s h=%d k=%d p=%d s=%d: ours max %.4e MERE %.4e | eager max %.4e"
              " MERE %.4e | gate max %.4e -> %s"
              % (i, list(x.shape), num_heads, k, p, s, om, oe, em, ee, gate_max,
                 "PASS" if ok else "FAIL"), flush=True)
        del fp64, eager, ours
    path = os.path.join(HERE, "fp64_parity_all_fp32.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print("wrote", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

## 设计决策

1. **同权重三链**：从 `ModelNew._get_layers` 取权重，保证 ours/eager/fp64 比的是同一组参数；否则 draw 差异会污染结论。
2. **fp64 在 CPU**：torch_npu 不支持 fp64，对 NPU 张量 `.double()` 会被静默降级为 float（见 [310P torch_npu 无 fp64 卡](../compilation/pb_116_ascend310p_torch_npu_has_no_fp64_double_dtype_si.md)）；必须先 `.cpu().double()`。
3. **gate 取 2× eager**：§2.3 的语义是“与 eager 同级”，不是“比 eager 更准”；floor 1e-3 避免 eager 误差极小时的过度严格。
4. **批量输出 JSON**：保留每 case 的 ours/eager/gate，便于后续 draw 对比与复审。
5. **参数重绑定按冻结 forward**：`num_heads=ks_json, kernel_size=pad_json, padding=stride_json, stride=1`，并复现 `h_out*w_out != L` 的 fallback；否则 golden 链与 candidate 的语义不一致。

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），device 5；torch_npu；CPU float64。
- 文件：`perf/55_OutlookAttention/fp64_parity.py`；输出 `fp64_parity_all_fp32.json`。
- 依赖：candidate 的 `ModelNew`（`model_new_ascendc.py`）与冻结 `model.py` 的 `get_input_groups()`/`_get_layers`。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 fp64 parity 运行（全部 10 个 fp32 case，同进程同权重）：

- 10 个 fp32 case 全部 `-> PASS`，例如 ours max 1.98e-3 vs eager 1.98e-3、case42 ours 2.36e-2 vs eager 2.36e-2、case44 ours 4.97e-3 vs eager 4.97e-3（来源平台：310p；证据等级：tool_observed）。
- 写出 `fp64_parity_all_fp32.json`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 + torch_npu 上验证；其它平台的 vendor 语义可能不同，gate 的 2× 比例可能不适用。
- 只覆盖 fp32 输入 case；fp16/bf16 输入的精度问题不走这条证据。
- golden 链与 candidate 的参数绑定必须严格一致；本 trace 曾因 `F.unfold` 的 dilation/padding 位置参数与 fold 输入通道数写错而得到错误结论。
- 未决项：把脚本泛化为“任意算子的 golden 链 + 参数绑定”模板（当前与 55 的 frozen forward 耦合）；在固定 PYTHONHASHSEED 的评测环境下复跑 3 次，确认 draw 稳定性。

## 坏实践

- 不做同权重三链，而是拿两个进程的输出比较；`hash(key)` 抽签会让权重不同，结论无效。
- 在 NPU 上 `.double()` 后直接当 fp64 用；会被静默降级为 float。
- gate 写成“ours 必须比 eager 更准”；§2.3 的语义是同级，过严会导致永远 FAIL。
- golden 链参数绑定错误（unfold 的 padding/stride、head 布局、fold 通道数）导致正常实现被判 FAIL；必须先在一个已知正确的 case 上校验 golden 链。
