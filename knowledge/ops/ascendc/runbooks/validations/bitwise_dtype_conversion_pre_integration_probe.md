---
type: "Runbook"
title: "位级 dtype 转换接入前逐位探针"
description: "自研 bf16↔f32 位级转换上设备前，用特殊值 + 2×65536 原始位型与 device torch cast 逐位对比，TOTAL_BAD=0 才接入。"
tags: [task.testing, topic.compute.elementwise.type_conversion, topic.precision]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# 位级 dtype 转换接入前逐位探针
## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上为 SlaFwd 写 bf16↔f32 位级转换 kernel 时，普通全量精度门（50 例、MERE/maxabs）不足以证明「逐位等于 device torch」：位级转换的舍入、NaN 符号、次正规/±0、inf 边界都可能在小误差范围内被放过，但会让后续依赖位型的路径（输出 cast、确定性比较）出现难查的偏差。因此接入前专门写了一个逐位探针：mode 0（bf16→f32 vs `x.float()`）与 mode 2（f32→bf16 vs `x.to(torch.bfloat16)`），要求 `TOTAL_BAD=0`。

首轮探针就抓到一个真实缺陷：RNE 链高低半字偏移表写反——特殊值 n=65536 上 `TOTAL_BAD=65659`、随机原始 f32 n=65536 上 65536 个全错（另有一轮 CHANGE_SUMMARY 记为 5312，属 agent_reported，不与本探针 tool 输出混用）（见 [bf16 RNE 偏移表反接卡](../precision/bf16_rne_offset_table_reversed.md)）。

## 适用场景

- 工程形态：kernel 直调（自研位级 dtype 转换 kernel + 探针 op）。
- API 路径：`torch.ops.npu.sla_bf16_cvt_probe(src, mode)`；参考为 device torch 的 `.float()` / `.to(torch.bfloat16)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：operator_family（任何自研位级 dtype 转换的接入前验证）。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：不验证 kernel 的 tile/尾块/集成逻辑（那是 smoke + 全量精度的职责）；非位级转换不适用。

## 判别方法（为什么需要逐位探针）

普通精度门比较的是数值误差（MERE/maxabs），而 bf16 位级转换的失败模式是**位型级**的：
- RNE 方向错（低半字当高半字）时，数值可能仍在容差内（尤其随机正态数据）；
- NaN 只比较「是否 NaN」会漏掉符号位/载荷差异；
- ±0、次正规、65504/65520/65536 边界是 Cast 语义的必争点；
- 后续确定性检查要求三跑 bit-exact，位型不一致会直接炸，但定位成本高。

所以判据必须是「与 device torch cast 逐位一致」：`TOTAL_BAD = 非 NaN 位型不一致 + NaN 语义不一致（符号不同）`，NaN payload 差异单独统计但不计入失败（device torch 可能规范化 payload）。

## 解决配方（完整探针脚本）

```python
#!/usr/bin/env python3
"""Round 2 pre-integration probe: bitwise comparison of the self-developed bf16 dtype
adaptation kernels against the device torch cast (the exact reference used by the
benchmark golden).

  mode 0: bf16 -> f32   vs  x.float()
  mode 2: f32  -> bf16  vs  x.to(torch.bfloat16)

Bad definition (TOTAL_BAD must be 0):
  - any lane where torch and ours are not bit-identical, except NaN lanes, which are
    compared semantically (both NaN and same sign), with payload-only diffs reported
    separately.
"""
from __future__ import annotations

import argparse
import os
import sys

import torch
import torch_npu  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)
import sla_kernel  # noqa: E402,F401  (registers torch.ops.npu.*)


def specials_f32(dev):
    vals = [
        float("inf"), float("-inf"), float("nan"), -float("nan"),
        0.0, -0.0,
        65504.0, 65280.0, 65520.0, 65536.0, -65504.0, -65280.0, -65520.0, -65536.0,
        1e38, -1e38, 3.3895314e38, -3.3895314e38, 3.4028235e38, -3.4028235e38,
        1.17549435e-38, 2.3509887e-38, 1e-40, 5e-41, -1e-40,
        1.0, -1.0, 1.0000001, 0.1, -0.1, 3.1415927, -2.7182817,
    ]
    return torch.tensor(vals, dtype=torch.float32, device=dev)


def bf16_specials(dev):
    vals = [
        float("inf"), float("-inf"), float("nan"), -float("nan"),
        0.0, -0.0,
        65280.0, 65536.0, -65280.0, -65536.0,
        3.3895314e38, -3.3895314e38,
        1.0, -1.0, 0.1, -0.5, 2.0, -3.0,
    ]
    return torch.tensor(vals, dtype=torch.bfloat16, device=dev)


def bits32(t):
    return t.contiguous().view(torch.int32)


def bits16(t):
    return t.contiguous().view(torch.int16)


def compare(kind, ours, ref, n):
    ob = bits32(ours) if ref.dtype == torch.float32 else bits16(ours)
    rb = bits32(ref) if ref.dtype == torch.float32 else bits16(ref)
    neq = (ob != rb)
    if kind == "f32->bf16":
        ref_nan = torch.isnan(ref.float())
        our_nan = torch.isnan(ours.float())
    else:
        ref_nan = torch.isnan(ref)
        our_nan = torch.isnan(ours)
    both_nan = ref_nan & our_nan
    sign_o = (ob.to(torch.int32) < 0) if ob.dtype == torch.int16 else (ob < 0)
    sign_r = (rb.to(torch.int32) < 0) if rb.dtype == torch.int16 else (rb < 0)
    strict_bad = neq & ~both_nan            # non-NaN mismatch (incl. one-sided NaN)
    sem_bad = both_nan & (sign_o != sign_r)  # NaN sign must match device torch
    payload_only = neq & both_nan & ~sem_bad
    bad = strict_bad | sem_bad
    total_bad = int(bad.sum().item())
    total_neq = int(neq.sum().item())
    total_payload = int(payload_only.sum().item())
    print(f"  n={n:6d} neq={total_neq:5d} payload_nan={total_payload} "
          f"TOTAL_BAD={total_bad}", flush=True)
    if total_bad:
        idx = bad.nonzero().reshape(-1)[:8]
        of = ours.reshape(-1).float()
        rf = ref.reshape(-1).float()
        for i in idx.tolist():
            print(f"    bad[{i}] ours={ob.reshape(-1)[i].item():#x} ref={rb.reshape(-1)[i].item():#x} "
                  f"ours_f={of[i].item():.9g} ref_f={rf[i].item():.9g}", flush=True)
        return False
    return True


def mode0_case(dev, x):
    ref = x.float()
    ours = torch.ops.npu.sla_bf16_cvt_probe(x, 0)
    ok = compare("bf16->f32", ours, ref, x.numel())
    return ok


def mode2_case(dev, x):
    ref = x.to(torch.bfloat16)
    ours = torch.ops.npu.sla_bf16_cvt_probe(x, 2)
    ok = compare("f32->bf16", ours, ref, x.numel())
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="npu:0")
    args = ap.parse_args()
    dev = torch.device(args.device)
    torch.npu.set_device(dev)
    ok = True

    print("== mode 0: bf16 -> f32 (exact widen) ==", flush=True)
    for n in (16, 48, 128, 4096, 4096 + 16, 8192 + 48, 65536):
        base = torch.randn(n, dtype=torch.float32, device=dev).to(torch.bfloat16)
        sp = bf16_specials(dev)
        x = torch.cat([sp, base[: n - sp.numel()]]) if n > sp.numel() else sp[:n]
        ok &= mode0_case(dev, x)

    print("== mode 2: f32 -> bf16 (torch RNE bit chain) ==", flush=True)
    for n in (16, 48, 128, 4096, 4096 + 16, 8192 + 48, 65536):
        base = torch.randn(n, dtype=torch.float32, device=dev) * torch.exp(
            torch.randn(n, device=dev) * 20.0)
        sp = specials_f32(dev)
        x = torch.cat([sp, base[: n - sp.numel()]]) if n > sp.numel() else sp[:n]
        ok &= mode2_case(dev, x)

    # random raw f32 bit patterns: covers NaNs/infs/subnormals uniformly
    print("== mode 2: random raw f32 bit patterns ==", flush=True)
    g = torch.Generator(device="cpu").manual_seed(20261202)
    for n in (4096 + 16, 65536):
        rand_i = torch.randint(0, 2 ** 32 - 1, (n,), dtype=torch.int64, generator=g).to(torch.int32)
        x = rand_i.view(torch.float32).to(dev)
        ok &= mode2_case(dev, x)

    # random bf16 bit patterns for the widen path
    print("== mode 0: random raw bf16 bit patterns ==", flush=True)
    for n in (4096 + 16, 65536):
        rand_i = torch.randint(0, 65536, (n,), dtype=torch.int32, generator=g).to(torch.int16)
        x = rand_i.view(torch.bfloat16).to(dev)
        ok &= mode0_case(dev, x)

    print("PROBE_RESULT=" + ("PASS" if ok else "FAIL"), flush=True)
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
```

使用纪律：
1. 加 `--device npu:N`，在目标 device 上跑，参考必须是**同一 device** 的 torch cast（benchmark golden 用的就是它）。
2. 判定只看 `TOTAL_BAD`，必须为 0；NaN payload 差异单独打印、不掩盖符号错误。
3. 探针通过后再接入 forward，并跑 smoke + 全量精度；探针不替代集成测试。

## 设计决策

- 参考选 device torch cast 而不是 CPU/numpy：golden 本身走 device torch，CPU 端实现可能有不同的 NaN 规范化。
- 输入同时覆盖「特殊值 + 随机原始位型」：特殊值抓边界语义，65536 随机位型抓均匀分布的 NaN/inf/次正规。
- NaN 只比较「双方都是 NaN 且符号相同」：payload 差异不计失败，因为 device torch 可能规范化 payload；但会打印 payload_nan 计数供观察。
- 退出码 0/3，便于 gate 脚本串联（`PROBE_RC`）。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`，`bash build.sh`。
- 平台：Ascend310P3（dav-m200）。
- 相关文件：`perf/101_SlaFwd/opt_iter_02/probe_bf16_cast.py`、`op_kernel/sla_kernels.cpp`（`sla_bf16_cvt`）、`ops.h`/`register.cpp`（`sla_bf16_cvt_probe`）。
- 运行：`flock -w 7200 /tmp/ascend_device1.lane bash -c '... python3 -u probe_bf16_cast.py'`。

## 验证信号

- 首轮探针：mode 2 特殊值 n=65536 `TOTAL_BAD=65659`、随机原始 f32 n=65536 全错（65536）；后定位为高低半字偏移表写反；修复后 mode 0/2 在特殊值与 2×65536 原始位型上全部 `TOTAL_BAD=0`，`PROBE_RESULT=PASS`（来源平台：310p；证据等级：tool_observed）。
- 接入后 R2 全量精度 50/50、确定性 5/5（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 探针只验证独立 cvt kernel；`sla_fuse` 的 bf16 直出路径共享同一个 `Bf16Narrower` 类但 tile/补零逻辑不同，仍必须用 smoke（9 个 bf16/fp16 例）+ 全量精度覆盖。
- 只覆盖 bf16↔f32；其它 dtype 的位级转换需另写参考语义。
- NaN payload 的规范化差异被忽略；若下游依赖 payload，需要更严格的比较。
- 未决项：无。

## 坏实践

- 只用正态随机数据验证 Cast：会漏掉 inf/NaN/±0/次正规/65520 等边界。
- 只比较数值 `maxabs` 而不比较位型：RNE 方向错也可能落在容差内。
- 用 CPU 的 torch cast 当参考：与 device golden 的 NaN 规范化可能不同。
- 探针通过就直接上全量 perf，不跑 smoke/精度：独立 kernel 与集成路径的 tile 逻辑不同。

## 误诊

- 首轮失败时曾怀疑 device torch 的 bf16 cast 有 bug（因为参考值看起来像低半字）；实际是自研偏移表反接。先做 mode 0 对照（不依赖 RNE 表）可以快速排除 torch。
