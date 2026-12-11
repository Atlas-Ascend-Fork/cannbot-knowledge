---
type: "Runbook"
title: "固定权重 diag_race 定位整片 C tile 污染"
description: "同进程同一 model 重复跑同一 case、逐 stage 对比，首个分歧 stage 即整片污染入口；并须先排除 hash(key) 每进程权重抽签造成的假象。"
tags: [task.debugging, task.testing, topic.precision, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# 固定权重 diag_race 定位整片 C tile 污染

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，全量精度的失败集会随 run 漂移：入口基线 run1 是 48/50（fp32 边际两例），run2 是 47/50（额外一例 bf16 整片局部损坏）；交付候选 C2 的两次全量也出现不同 case 的整片污染（case11/20/33/42 等，maxabs 0.3–10.8、数千到数万 viol）。用全量结果无法判断“是哪个 stage 坏了”，因为不同 run 的权重都不同。

需要的诊断必须满足两点：

1. 同一次运行内重复跑同一个 case、同一个 model 实例（权重不变），比较每次的输出与各 stage 是否逐位一致；
2. 不需要 reference，只找“第一次出现分歧的 stage”。

为此写了 `diag_race.py`：candidate host 在 `OL55_DEBUG` 下 clone `pooled/logits/attn/vProj/oPatch/folded` 六个 stage；脚本重复跑同一 case，第一次跑作为 baseline，之后每次比较 final 与各 stage，首个出现差异的 stage 就是污染入口。

case11 上 30 次的输出：

```
run 0 baseline established
run 1 FINAL DIFFERS maxabs=0.133789
   stage pooled   maxabs=0 ndiff=0 / 9950208
   stage logits   maxabs=0 ndiff=0 / 103648
   stage attn     maxabs=0 ndiff=0 / 310944
   stage vProj    maxabs=0.788167 ndiff=1216 / 9950208
   stage oPatch   maxabs=0.78833 ndiff=1215 / 9950208
   stage folded   maxabs=0.78833 ndiff=1215 / 9950208
```

即首个分歧 stage 是 `vProj`（`ol_linear` 的 C 输出），attn/logits 完全一致。后续 100 次跑并给 final 做区域统计，捕获到两类事件：一类是“所有 stage 一致、只有 final 不同”（说明末次投影的 C 输出损坏），另一类是 vProj 损坏；区域统计显示损坏是单个 64 行 × 64 列（或 64 列块 × 若干行）的 C tile：

```
run 4 FINAL DIFFERS
   FINAL      maxabs=1.01367 ndiff=4027 / 9950208
     rows n=63 min=2880 max=2943 | cols n=64 min=960 max=1023
     col64 blocks hit 1 -> [15]
run 34 FINAL DIFFERS
   vProj      maxabs=1.26478 ndiff=1984 / 9950208
     rows n=31 min=2496 max=2550 | cols n=64 min=0 max=63
corruption events: 3 / 35 runs
```

这把问题从“全量精度随机失败”收敛到“大 N 的 ol_linear 的单个 C tile 偶发损坏”，后续的 A1–A6 消融都是围绕这个结论展开的。

**关键前提：先排除权重抽签。** 冻结模型用 `torch.manual_seed(hash(key) & 0xFFFFFFFF)` 播种权重；同一 key 在三个进程里的 hash 分别是 2118678860 / 3132328852 / 145465159。跨进程比较时，幅度差异可能只是不同权重，不是竞态；只有在同一进程、同一 model 实例内重复跑，才是固定权重。本脚本正是这样做的。

## 适用场景

- 工程形态：kernel 直调 / 多 stage 自研算子；sporadic 整片污染或非确定性精度问题的定位。
- API 路径：host `OL55_DEBUG` stage clone；`torch.ops.npu.ol_debug_last`；`torch.npu.synchronize`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu。
- 适用粒度：`operator_family`（任何有 stage clone 的多 stage 算子；方法本身是通用的）。
- 路线优先级：`recommended_fastpath`（先做同进程固定权重自一致，再做跨进程/全量比较）。
- 明确不适用/未验证：没有 stage clone 的 build 只能比较 final；无法区分“哪个 stage 坏了”。

## 判别方法

1. 确认输入/权重在同一进程内固定：同一 `ModelNew` 实例、同一输入；不要跨进程比较幅度。
2. 每轮 forward 后 clone 各 stage（host 侧加 debug gate），比较 final 与各 stage 与第一轮是否逐位相同。
3. 首个出现 `ndiff>0` 的 stage 是污染入口；对它做区域统计（行/列范围、64 列块直方图），判断是整 tile、行段还是列 stripe。
4. 统计多次运行的事件率，作为后续消融的基线（本 trace 是 case11 上 3/35）。
5. 对 final-only 的事件，把 final reshape 成 `[rows, C]` 再做同样的区域统计，因为末次投影的 C 输出不在 stage 列表里。

## 探针脚本

```python
#!/usr/bin/env python3
"""Locate the sporadic-corruption stage by self-consistency across runs.

Repeats one case on the candidate with OL55_DEBUG=1 (host clones the stage
outputs) and compares every stage against the first run.  The first stage whose
values differ between a clean run and a corrupted run is the culprit; no
reference implementation is needed.

Usage: OL55_DEBUG=1 python3 diag_race.py <case_idx> [runs]
"""
import os
import sys

import torch
import torch_npu

HERE = os.path.dirname(os.path.abspath(__file__))
OP_DIR = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, OP_DIR)

torch.npu.set_device("npu:0")
DEV = torch.device("npu:0")
NAMES = ["pooled", "logits", "attn", "vProj", "oPatch", "folded"]


def main():
    idx = int(sys.argv[1]) if len(sys.argv) > 1 else 38
    runs = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    import model as ref_entry
    from model_new_ascendc import ModelNew

    groups = ref_entry.get_input_groups()
    x, dim, k, p, s = groups[idx]
    xd = x.to(DEV)
    mod = ModelNew().to(DEV).eval()
    op = torch.ops.npu.ol_debug_last

    base_out = None
    base_int = None
    for r in range(runs):
        with torch.no_grad():
            out = mod(xd, dim, k, p, s)
            ints = [t.clone() for t in op(torch.empty(1, device=DEV))]
        torch.npu.synchronize()
        if len(ints) != len(NAMES):
            raise RuntimeError("expected %d debug tensors, got %d (is OL55_DEBUG set?)"
                               % (len(NAMES), len(ints)))
        if base_out is None:
            base_out, base_int = out.clone(), ints
            print("run %d baseline established" % r, flush=True)
            continue
        d_out = (out.float() - base_out.float()).abs().max().item()
        if d_out == 0.0:
            print("run %d final identical" % r, flush=True)
            continue
        print("run %d FINAL DIFFERS maxabs=%.6g" % (r, d_out), flush=True)
        for name, a, b in zip(NAMES, ints, base_int):
            d = (a.float() - b.float()).abs()
            n = int((d != 0).sum().item())
            print("   stage %-8s maxabs=%.6g ndiff=%d / %d" % (name, d.max().item(), n, d.numel()),
                  flush=True)
        return 0
    print("no corruption in %d runs" % runs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

（后续版本又在 final 差异时加了 `_stats`：把 final/各 stage reshape 成 `[rows, cols]`，打印 rows/cols 范围、64 列块直方图、行段分布；核心逻辑不变。）

## 预防

- 做任何“跨 run 比较”之前，先确认同一进程内权重是否固定；本 trace 的 `hash(key)` 抽签会让跨进程比较产生假的“非确定性”。
- 对 sporadic 问题，先建立“每 N 次跑出几次”的基线，再看消融是否显著改变它；单次通过/失败没有统计意义。
- stage clone 是 torch op：在 raw kernel launch 之后 clone 之前要 `torch.npu.synchronize()`/设备同步，否则可能读到未落盘的旧值（本 trace 的 early clone 就因此加过同步）。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 diag_race 诊断：同进程固定权重重复跑 case11/case38，逐 stage 比较。

- case11 第 1 次差异：`vProj maxabs=0.788167 ndiff=1216`，而 pooled/logits/attn 均 `ndiff=0`，首个分歧 stage 定位到 ol_linear 的 C 输出（来源平台：310p；证据等级：tool_observed）。
- 100 次跑的区域统计：单个 64 行 × 64 列 C tile 损坏（rows 2880–2943、cols 960–1023），或 64 列块 × 31 行；`corruption events: 3 / 35 runs`（来源平台：310p；证据等级：tool_observed）。
- 同一 `hash(key)` 在三个进程中的值分别为 2118678860 / 3132328852 / 145465159，证明跨进程权重不同、跨进程幅度比较无效（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、本算子带 stage clone 的调试 build 上验证；无 clone 的 build 无法逐 stage 定位。
- 该方法找的是“首个分歧 stage”，不是“根因”；首个分歧在 API 内部时（如 MatmulImpl 的 C 通路），还需配合 config 消融/区域统计进一步归因。
- 未决项（优先）：把 stage clone 做到不影响生产路径（环境变量 gate + 设备同步）并保留在交付 build 的调试开关中；对更多 case 统计事件率，建立更稳的消融基线。

## 坏实践

- 用两个进程的输出幅度差判断“有竞态”；本 trace 证明这可能只是 `hash(key)` 抽签得到的不同权重。
- 只比较 final，不比较 stage；无法知道是哪个 kernel 坏了。
- 在 raw kernel launch 后立刻 clone（无设备同步），把“clone 读到旧值”误判为 kernel 竞态。
- 单次跑通过就宣布修复；sporadic 问题必须看事件率。
