---
type: "Runbook"
title: gamma=0 使精度门失效 — 需 gamma=1 结构自检
description: gamma=0 使 golden 输出恒等于 x，主精度门对注意力数学无鉴别力；用 gamma=1 结构自检独立验证注意力路径。
tags: [task.testing, task.migration, topic.precision, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# gamma=0 使精度门失效 — 需 gamma=1 结构自检
## 现象

CrissCrossAttention 的冻结 benchmark 里：

```python
gamma = nn.Parameter(torch.zeros(1))
...
return gamma * (outH + outW) + x
```

`gamma` 被初始化为 0 且 benchmark 从不训练它，所以 golden 的输出**逐位等于输入 x**。这意味着常规精度门（以冻结 Model 为 golden、比较候选输出）无论注意力路径算得对不对都会通过——`gamma*(outH+outW)` 恒为 0，候选只要把 residual 加对就能 50/50。

本会话在实现完 `cc_softmax`、smoke 5/5 通过后注意到这个盲区，补写了一个 `gamma=1` 的结构自检：用同一组 conv 权重和输入，把两侧的 gamma 都设为 1，比较“候选 vs golden 自己的 torch 表达式”。首轮跑 10 个 case 只有 4 个通过：

```
[gamma=1 case 12] [1, 32, 13, 13] float32: matched=0.964497 maxabs=1.284e-01 pass=False
STRUCTURAL 4/10
```

## 适用场景

- 工程形态：算子迁移的精度评测（kernel 直调 / B 类拼接），冻结 benchmark 含零初始化的 residual/scale 参数。
- API 路径：`torch.ops.npu.<op>` 候选、golden 的 torch 表达式、`get_input_groups()`、混合容差比较器。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu 2.9.0（与 frontmatter `platforms` 一致）。
- 适用粒度：same_operator（CrissCrossAttention 的 gamma=0 语义；同类零初始化残差算子的评测方法可参考）。
- 路线优先级：recommended_fastpath（主精度门 + 非退化参数结构自检双轨）。
- 明确不适用 / 未验证场景：gamma 非零的模型主精度门本身有鉴别力，不需要额外结构自检；其他“零初始化参数”的语义需逐 benchmark 确认。

## 判别方法

- **触发**：冻结 benchmark 的最终输出形如 `gamma * f(x) + x`，且 `gamma` 被初始化为 0 / 从不训练；主精度门通过但无法区分不同实现。
- **探针**：在**不修改 frozen 文件**的前提下，重建一个 `gamma=1`（或 benchmark 中其他非退化值）的模型实例，用 golden 自己的 torch 表达式作为参照，比较候选输出。探针脚本见 `## 完整代码`。
- **观测**：首轮 `STRUCTURAL 4/10`，错误集中在 `aH` 的 diag（见同批“尾块重叠列掩码需双份表示”卡）；修复后 10/10。
- **解释**：主精度门只验证了 residual/恒等映射，没有验证注意力数学；必须用非退化参数构造独立参照，才能暴露 kernel 的逻辑错误。

## 根因

`gamma=0` 使 golden 的注意力分支对输出没有贡献：

```
out = 0 * (outH + outW) + x = x
```

候选实现即使 `outH/outW` 完全错误，只要最终 `+ x` 正确，与 golden 的 maxabs 仍是 0。因此该 benchmark 的常规精度门对注意力路径没有鉴别力，属于**评测盲区**，而不是 kernel 的数值精度问题。判别信号是：主精度 50/50 全 bit-exact，但任何注意力实现的输出都相同；需要用非退化参数（gamma=1）把注意力分支重新接入输出。

## 解决配方

在算子目录下增加 `precision/structural_check.py`（与主精度门并行，不替代它）：

- 读取 benchmark 的 `get_input_groups()`，但**只取输入 x**；
- 用与 golden 相同的 seed/权重生成顺序重建 conv 权重（`hash((c, x.device, x.dtype))` 的 cache key 要与 golden 一致）；
- 把 gamma 设为 1；
- 参照用 golden 自己的 torch 表达式（conv/bmm/`_INF`/cat/softmax/...）重写一遍，候选用 `torch.ops.npu.cc_attention_forward`；
- 用与主报告相同的混合容差判定，打印 `[gamma=1 case NN] ... matched=... maxabs=... pass=...` 与 `STRUCTURAL N/M`；
- 结果写 `precision/structural_gamma1.json`，并在报告里注明“结构自检，非绑定门”。

修复后结构自检 10/10（多为逐位，最差 fp16 4.883e-4），主精度仍 50/50。

## 设计决策

- 选择 monkeypatch/重建模型而不是修改 frozen benchmark：frozen 文件不可改，结构自检只在测试进程内把 gamma 设为 1。
- 选择 golden 自己的 torch 表达式作为参照，而不是 numpy 手写：表达式与 golden 同源，避免引入第二套语义；numpy 只用于定位 kernel 中间输出。
- 选择 10 个代表性 case（覆盖 fp32/fp16、不同 h/w、h<8 回退）而不是全量 50：结构自检更慢（要跑 golden 的完整 torch 表达式），10 个足以暴露结构性问题；主精度仍跑全量。
- 当前方案属 recommended_fastpath：主门负责全量数值，结构门负责注意力路径。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9.0。
- 相关文件：
  - `44_CrissCrossAttention/precision/structural_check.py`（本卡完整代码）
  - `44_CrissCrossAttention/precision/prec_run.py`（主精度门）
  - `44_CrissCrossAttention/op_host/cc_attention.cpp`、`op_kernel/cc_softmax.cpp`
- 运行：`ASCEND_RT_VISIBLE_DEVICES=1 python3 precision/structural_check.py 0,1,4,12,15,20,27,33,44,48`。

## 完整代码

```python
#!/usr/bin/env python3
"""L4#44 structural check — verify the attention path with gamma = 1.

The frozen benchmark never trains `gamma`, so the golden output is bit-exactly
`x` and the precision gate cannot discriminate a wrong attention path.  This
script rebuilds both implementations with `gamma = 1` (same conv weights, same
inputs) and compares:

    ref: the golden's own torch expression (conv/bmm/_INF/cat/softmax/...)
    cand: our fused path (torch.ops.npu.cc_attention_forward)

Verdict uses the same mixed tolerance as the main report.  This is a
*structural* check, not the binding gate.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys

import numpy as np
import torch
import torch_npu  # noqa: F401
import torch.nn.functional as F

OP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, OP_DIR)
import cc_kernel  # noqa: F401
import torch.nn as nn

TASK = "/home/<user>/ascendc-kernelgen-data/npu_benchmark/level4/44_CrissCrossAttention.py"
TOL = {"float16": (2 ** -9, 2 ** -9, 0.99, 1e-1), "float32": (2 ** -10, 2 ** -16, 0.99, 1e-2),
       "bfloat16": (2 ** -6, 2 ** -6, 0.99, 1e-0)}


def ref_forward(x, conv_q, conv_k, conv_v, gamma):
    b, c, h, w = x.shape
    pq, pk, pv = conv_q(x), conv_k(x), conv_v(x)
    m = b
    qH = pq.permute(0, 3, 1, 2).contiguous().view(m * w, -1, h).permute(0, 2, 1)
    qW = pq.permute(0, 2, 1, 3).contiguous().view(m * h, -1, w).permute(0, 2, 1)
    kH = pk.permute(0, 3, 1, 2).contiguous().view(m * w, -1, h)
    kW = pk.permute(0, 2, 1, 3).contiguous().view(m * h, -1, w)
    vH = pv.permute(0, 3, 1, 2).contiguous().view(m * w, -1, h)
    vW = pv.permute(0, 2, 1, 3).contiguous().view(m * h, -1, w)
    inf = -torch.diag(torch.tensor(float("inf"), device=x.device).repeat(h), 0).unsqueeze(0)
    eH = (torch.bmm(qH, kH) + inf).view(m, w, h, h).permute(0, 2, 1, 3)
    eW = torch.bmm(qW, kW).view(m, h, w, w)
    cc = F.softmax(torch.cat([eH, eW], 3), dim=3)
    aH = cc[:, :, :, 0:h].permute(0, 2, 1, 3).contiguous().view(m * w, h, h)
    aW = cc[:, :, :, h:h + w].contiguous().view(m * h, w, w)
    outH = torch.bmm(vH, aH.permute(0, 2, 1)).view(m, w, -1, h).permute(0, 2, 3, 1)
    outW = torch.bmm(vW, aW.permute(0, 2, 1)).view(m, h, -1, w).permute(0, 2, 1, 3)
    return gamma * (outH + outW) + x


def main():
    spec = importlib.util.spec_from_file_location("_t44", TASK)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    groups = m.get_input_groups()
    op = torch.ops.npu.cc_attention_forward
    cases = [int(c) for c in (sys.argv[1].split(",") if len(sys.argv) > 1 else
                              [0, 2, 4, 12, 15, 20, 27, 33, 44, 48])]
    out = []
    for ci in cases:
        x = groups[ci][0]
        if x.dtype == torch.bfloat16:
            x = x.float()   # structural check runs the fp32 path
        x = x.to("npu:0")
        c = x.shape[1]
        torch.manual_seed(42)
        rng = torch.get_rng_state()
        torch.manual_seed(hash((c, x.device, x.dtype)) & 0xFFFFFFFF)
        conv_q = nn.Conv2d(c, c // 8, 1).to(x.device, x.dtype)
        conv_k = nn.Conv2d(c, c // 8, 1).to(x.device, x.dtype)
        conv_v = nn.Conv2d(c, c, 1).to(x.device, x.dtype)
        gamma = torch.ones(1, device=x.device, dtype=x.dtype)
        torch.set_rng_state(rng)
        with torch.no_grad():
            ref = ref_forward(x, conv_q, conv_k, conv_v, gamma)
            cand = op(x, conv_q.weight, conv_q.bias, conv_k.weight, conv_k.bias,
                      conv_v.weight, conv_v.bias, gamma)
        dt = str(ref.dtype).replace("torch.", "")
        rtol, atol, req, maxlim = TOL[dt]
        r = ref.float().cpu().numpy()
        q = cand.float().cpu().numpy()
        diff = np.abs(q - r)
        matched = float((diff <= atol + rtol * np.abs(r)).mean())
        mx = float(diff.max())
        ok = matched >= req and mx <= maxlim
        out.append(dict(case=ci, shape=list(x.shape), dtype=dt, matched_ratio=matched,
                        max_abs_error=mx, is_pass=ok))
        print(f"[gamma=1 case {ci:02d}] {list(x.shape)} {dt}: matched={matched:.6f} "
              f"maxabs={mx:.3e} pass={ok}", flush=True)
    npass = sum(1 for o in out if o["is_pass"])
    json.dump(dict(op="44_CrissCrossAttention", kind="structural gamma=1 check",
                   cases=out, summary=f"{npass}/{len(out)}"),
              open(os.path.join(OP_DIR, "precision", "structural_gamma1.json"), "w"), indent=1)
    print(f"STRUCTURAL {npass}/{len(out)}")


if __name__ == "__main__":
    main()
```

## 预防

- 迁移前先读冻结 benchmark 的 forward：如果最终输出是 `gamma * f(x) + x` 且 gamma 初始化为 0，主精度门一定没有鉴别力。
- 对这类模型，主精度门与结构自检都要跑；只跑其一会给出虚假的安全感。
- 结构自检要覆盖 fp32/fp16、不同 h/w、以及 vendor 回退分支（h<8 或 w<8），不要只挑最大 shape。
- 结构自检结果只作为“结构性通过”，不写进主精度 N/N；报告里分开列。

## 验证信号

本卡来自 CrissCrossAttention 在 310P 上的 gamma=1 结构自检。

- 主精度门（gamma=0）全量 50/50 通过，但该门对注意力数学无鉴别力（来源平台：310p；证据等级：tool_observed）。
- 首轮 gamma=1 结构自检 `STRUCTURAL 4/10`，case12 `[1,32,13,13]` `matched=0.964497 maxabs=1.284e-01 pass=False`（来源平台：310p；证据等级：tool_observed）。
- 修复掩码与 fp16 指针后结构自检 `STRUCTURAL 10/10`，最差 fp16 `maxabs=4.883e-04`（来源平台：310p；证据等级：tool_observed）。
- 同期主精度全量 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只适用于最终输出含零初始化 residual/scale 参数的模型；gamma 非零时主门本身有鉴别力。
- 结构自检的参照是 golden 自己的 torch 表达式，不是独立 oracle；它能发现 kernel 逻辑错误，但不能发现 golden 表达式本身的语义问题。
- bf16 在结构自检里被转成 fp32 运行（`x.float()`），没有验证 bf16 kernel 路径。
- 未决项：无。

## 坏实践

- 看到主精度 50/50 就认为注意力数学正确；gamma=0 时任何实现都能过。
- 为了让结构自检通过而修改 frozen benchmark 的 gamma 或 tolerance；正确做法是在测试进程内重建 gamma=1 模型。
- 把结构自检的 10/10 当成全量精度通过；两者必须都跑。

## 误诊

- 无（该卡是主动补的评测方法，不是误诊驱动）。
