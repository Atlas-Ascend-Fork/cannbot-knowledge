---
type: "Runbook"
title: "310P 纯 vendor 重组只有 ~1.09×"
description: "小 shape attention 的 golden 约 96 kernel/forward、一半是 Cast/TransData/Transpose；只重排 vendor 算子无法稳定过 1.0× 门，需要融合 kernel 或结构折叠。"
tags: [task.optimization, topic.architecture, topic.data_movement]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 310P 纯 vendor 重组只有 ~1.09×

## 现象

MUSEAttention 是 310P L4 纯生成算子，golden 是若干小 vendor 算子的组合。会话的第一版候选实现按 golden 的语义重新组合了 vendor 算子（预 cast fp16 权重、去掉重复 contiguous、4 个 linear 用 2-D `out=fp32`），期望"更少的 op"带来加速。实际测量：

- 3-case 子集（参照路线=同一 benchmark 的最快忠实拼接参考）：`Total speedup (Σref/Σasc) : 1.09x`，`geomean 1.1016`（其中 case0 相对参考实现 1.102×；绝对耗时只记在 `.build` manifest）；
- 同一实现的 13-case 子集（参照路线=同一 benchmark 的最快忠实拼接参考）：`Geomean : 0.96x`，`Median 0.96x`，`Min/Max 0.94x / 1.00x`；
- 同一代码的 stub 基线（ModelNew 直接继承 golden）：case0 1.001×、case10 0.962×、3-case geomean 0.988。

参考实现的 kernel 分解（case 0，per-forward）显示：

```
kernel 分解（按 op 聚合，同一次采集）：
  - 约 96 kernel/forward；
  - Cast/TransData/Transpose 类 kernel 的数量与总时长占比均超过一半；
  - 最大单项是 [b,h,nq,dv]→[b,nq,h·dv] 的 generic Transpose；
  - 其余主要是各 matmul/conv 前后的 Cast/TransData 与 softmax/conv 本体。
```

即 ~96 kernel/forward，其中 Cast/TransData/Transpose 占一半以上。候选实现即使把 Python/host 层的 op 数降下来，每个 vendor op 内部仍会插入 1-3 个 Cast/TransData kernel，kernel 数地板约 90。结论：纯 vendor 重组只能到 ~1.09×，且在测量偏置内无法稳定判定过门；要稳定过 1.0× 必须减少 vendor op 内部的布局转换（自研融合 kernel）或做代数折叠（如 #57 的 sp_wq/channel 折叠）。

## 适用场景

- 工程形态：B 类纯生成迁移（benchmark `Model.forward` 为拼接标杆，门 ≥1.0×）。
- API 路径：torch_npu eager 小算子组合（matmul/conv/softmax/transpose/cast），310P launch-bound 场景。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：platform_wide（310P 小 shape 组合算子）。
- 路线优先级：safety_fallback（纯重组作为保底路线，通常 0.96-1.09×，不能假设过门）。
- 不适用 / 未验证场景：大 shape/计算密集算子（此时的瓶颈不是 launch/布局转换，#54 可以到 7.46×）；其他平台未验证。

## 根因

310P 的 eager vendor 算子在输入/输出布局不匹配时会自动插入 Cast（fp32↔fp16）与 TransData（ND↔NZ）；这些 kernel 的单次固定开销在小 shape 下与真实计算同量级。golden 的 ~96 kernel/forward 中一半以上是布局转换，候选即使把 host 层 op 数从 ~28 降到 ~25，device 层仍是 ~90 kernel，收益被内部转换吃掉。测量本身还有 ref/asc 分进程的 ~4% 系统偏置（见 validations 的 stub 基线卡），所以 1.09× 与 0.96× 的读数不能互相否定，但都落在"无法稳定过门"的区间。

机制链：

1. 小 shape（如 case0 `[4,5,64]`）的计算量只有几万 MAC，单 kernel 固定开销主导；
2. 每个 vendor matmul/conv 前后至少 1 个 Cast（fp32→fp16）和 1 个 TransData（ND→NZ），合计 ~2-3 个额外 kernel；
3. 参考 ~96 kernel/forward，候选 ~90，相差不到 10%；即使 host 层少几个 op，kernel 数下降有限；
4. 要显著下降必须让自定义 kernel 直接吃 ND 输入/输出（避免 TransData），或把多个 elementwise/reduction 融合进一个 kernel。

## 设计决策

- 纯重组路线被保留为 `safety_fallback`：它的精度最稳（#52 v1.1 全量 50/50、全部 maxabs=0.0），性能约 0.96-1.09×。
- 为了过门，后续转向两类结构性手段：自研 transpose/尾部融合 kernel（未在本 trace 完成）、逐头输出投影（去掉最大的 generic Transpose，见 performance-03）、代数折叠（#57 见 performance-01/02）。
- 没有采用"挑 case / 改阈值 / 改 benchmark"来过门；性能读数如实标注子集与偏置。

## 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），device 5；warmup=3 / repeats=1，标准脚本 `msprof_profile_run.sh --quick`。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/52_MUSEAttention/op_host/muse_attention.cpp`
  - `/home/<user>/ported_ops/310P/L4/52_MUSEAttention/perf/performance.json`、`perf_report.md`
  - `/tmp/msprof_quick_ref_52_MUSEAttention_c0/.../op_summary_*.csv`
  - `/tmp/s3probe/base52.log`（stub 基线）
- benchmark：`52_MUSEAttention.py`（B 类，标杆 = 最快忠实小算子拼接）。

## 完整代码

参考实现 kernel 分解脚本（verbatim）：

```python
# 从 op_summary_*.csv 聚合 per-forward kernel 时长
import csv,sys,collections
rows=list(csv.DictReader(open(sys.argv[1])))
agg=collections.defaultdict(lambda:[0.0,0])
for r in rows:
    try: d=float(r['Task Duration(us)'])
    except: continue
    agg[r['Op Name']][0]+=d; agg[r['Op Name']][1]+=1
n_runs=4
tot=0
print(f"{'per-fwd us':>10} {'cnt/fwd':>7}  op")
for n,(t,c) in sorted(agg.items(), key=lambda kv:-kv[1][0]):
    print(f"{t/n_runs:10.2f} {c/n_runs:7.2f}  {n}")
    tot+=t
print("TOTAL/fwd", tot/n_runs, "kernels/fwd", sum(c for _,c in agg.values())/n_runs)
```

stub 基线（用于校准测量偏置）：

```python
# model_new_ascendc.py（stub）
from model import Model as _GoldenModel
class ModelNew(_GoldenModel):
    pass
```

## 性能影响

- 参考：~96 kernel/forward，布局转换类 kernel 数量与总时长占比均超过一半（msprof 聚合；来源平台：310p）。
- 纯 vendor 重组（参照路线=同一 benchmark 的最快忠实拼接参考）：3-case 1.09×（geomean 1.1016）、13-case 0.96×（min 0.94/max 1.00）；同代码 stub 0.988（来源平台：310p）。
- 结论：纯重组的收益上限约 1.09×，且落在 ~4% 测量偏置内，不足以稳定过 1.0× 门。

## 预防

- 在 B 类小 shape 迁移前，先跑参考实现的 msprof kernel 分解；如果 Cast/TransData/Transpose 占一半以上，直接规划融合 kernel 或代数折叠，不要指望重组 vendor op 过门。
- 用 stub 基线校准测量偏置；0.96-1.04 的读数不要当作胜负结论。
- 把纯重组保留为 safety_fallback，并如实标注其精度与性能。
- 不要用"Python 层 op 数减少"来预测 device kernel 数。

## 验证信号

本卡来自 310P L4 会话 3 的 MUSEAttention 迁移与优化（device 5，CANN 9.0.0）：

- 参考实现 kernel 分解：~96 kernel/forward，Cast/TransData/Transpose 的数量与总时长占比均超过一半（来源平台：310p；证据等级：tool_observed）
- 纯重组 3-case：geomean 1.1016×（case0 1.102×）（来源平台：310p；证据等级：tool_observed）
- 纯重组 13-case：geomean 0.96×、min 0.94/max 1.00（来源平台：310p；证据等级：tool_observed）
- 同代码 stub：case0 1.001×、case10 0.962×、3-case geomean 0.988（来源平台：310p；证据等级：tool_observed）

## 失效边界

- 只适用于 launch-bound 的小 shape；大 shape/计算密集算子（如 #54 的 S=2048+ attention）不适用，后者可以靠结构优化达到 7.46×。
- 1.09× 是"在测量偏置内"的上限，不代表所有纯重组都 ≤1.09；不同算子/不同机器负载会变。
- 结论依赖 310P 的 vendor op 内部 Cast/TransData 行为；其他代际未验证。
- 未决项（优先）：在受控（空载、多次重复）条件下重测纯重组的 13-case geomean，给出置信区间；并量化"每减少一个 Cast/TransData kernel"对整体时延的贡献。

## 坏实践

- 把 1.09×（3-case）当成"纯重组可以过门"的证据，忽略 13-case 0.96× 与 stub 0.988 的偏置。
- 只统计 host 层 op 数，不统计 device kernel 数。
- 为了过门而挑选 case、改阈值或改 benchmark。

## 误诊

- agent 最初按"参考 ~96 kernel，我们的 host 层只有 ~28 op"估算能到 3.4×；实际 device 层仍有 ~90 kernel，3-case 只有 1.09×、13-case 0.96×。根因是 vendor op 内部的 Cast/TransData 没有被 host 层的 op 数反映出来。
- 3-case 的 1.0868× 一度被认为是稳定收益；13-case 与 stub 基线显示它落在测量偏置内。
