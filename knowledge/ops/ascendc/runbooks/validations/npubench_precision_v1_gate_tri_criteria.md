---
type: "Runbook"
title: npubench-precision/v1 比较器口径与临界值
description: fp32 门同时卡 matched_ratio≥0.9、MERE<2^-13、cap violations=0；相对误差按 |ours| 归一、小值掩码取 |ours|<2^-14 且要 |diff|≤2^-30，临界例会在 MERE 第 4 位抖动。
tags: [task.testing, topic.precision]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# npubench-precision/v1 比较器口径与临界值

## 现象

在 310P 的整改会话里，多个算子反复出现“matched_ratio 已经 ≥0.9、viol=0，但仍然 FAIL”的情况。最典型的是 `49_GlobalFilter` 的 case 12：

```text
case 12 float32 x=[2, 203, 64] h=29 w=7 FAIL matched=0.9835 maxabs=5.886e-07 MERE=1.223e-04 viol=0
n_total 50 n_pass 49
```

`matched=0.9835`（≥0.9）、`maxabs=5.9e-7`（很小）、`viol=0`，唯一失败的是 `MERE=1.223e-4`，而阈值是 `2^-13 = 1.2207e-4`——只超了约 0.2%。随后连续三次全量重跑又都是 `TOTAL 50/50 PASS`，说明这是临界抖动，不是稳定的算法缺陷。

另一些 case 则是 `matched` 差一点（如 50 的 fp16 `matched=0.8939` vs 0.9），或者 `viol` 少量（如 55 的 `viol=2`）。这三种失败模式对应比较器的三个独立检查项，不能混为一谈。

## 适用场景

- 工程形态：精度门（npubench-precision/v1）的本地复现与调试；所有 310P 整改/迁移会话。
- API 路径：`npubench_compare.py` 的 `benchmark_accuracy/compare_outputs`；本地 runner 的 `ALLCLOSE_TOLERANCES`/`NPU_LIMITS`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0；比较器是 310P campaigns 的镜像实现。
- 适用粒度：evaluation_mechanism（评测机制特有的比较器口径，不属于 agent 工作流；按评测机制知识保留在 runbooks）。
- 路线优先级：recommended_fastpath（按比较器原样复现）。
- 明确不适用/未验证场景：其他 bench 版本/其他 dtype（hifloat32）未验证；不是 kernel 实现知识。

## 判别方法/根因

比较器的实际代码（节选）：

```python
ALLCLOSE_TOLERANCES = {
    "float32": (1.0e-3, 2 ** -13),
    "float16": (9.0e-2, 2 ** -10),
    "bfloat16": (1.0e-1, 2 ** -7),
}
NPU_LIMITS = {
    "float16": (2 ** -11, 2 ** -16, 2 ** -10),
    "bfloat16": (2 ** -8, 2 ** -16, 2 ** -7),
    "float32": (2 ** -14, 2 ** -30, 2 ** -13),
    "hifloat32": (2 ** -12, 2 ** -28, 2 ** -11),
}
REQUIRED_MATCHED_RATIO = 0.9


def benchmark_accuracy(candidate, reference, data_type):
    golden = candidate.float()
    actual = reference.float()
    name = _dtype_name(data_type)
    small_thr, small_err, rel_thr = NPU_LIMITS.get(name, NPU_LIMITS["float32"])
    atol, rtol = ALLCLOSE_TOLERANCES.get(name, ALLCLOSE_TOLERANCES["float32"])

    absdiff = (actual - golden).abs()
    absgold = golden.abs()
    small_mask = absgold < small_thr
    normal_mask = ~small_mask
    small_ok = absdiff <= small_err
    rel_err = absdiff / (absgold + 1.0e-7)
    normal_ok = rel_err <= rel_thr
    matched = torch.where(small_mask, small_ok, normal_ok)
    total = int(matched.numel())
    matched_count = int(matched.sum().item())
    matched_ratio = matched_count / total if total else 1.0
    allclose = absdiff <= (atol + rtol * absgold)
    violations = int((~allclose).sum().item()) if total else 0
    mere = float(rel_err.mean().item()) if total else None
    checks = {
        "max_error_cap": violations == 0,
        "required_matched_ratio": matched_ratio >= REQUIRED_MATCHED_RATIO,
        "MERE": mere is None or mere < rel_thr,
    }
```

关键口径（容易误读）：

1. **参数顺序是 `benchmark_accuracy(candidate, reference, reference.dtype)`**，函数内部把 `golden = candidate.float()`、`actual = reference.float()`。所以：
   - `absdiff = |reference - candidate|`（对称）；
   - `absgold = |candidate|`，**相对误差按 |ours| 归一**，不是按 |ref|；
   - `small_mask = |ours| < small_thr`，**小值掩码取自 candidate**。
2. **fp32 的 `small_thr = 2^-14 = 6.1e-5`，`small_err = 2^-30 ≈ 9.3e-10`**：凡是 |ours| < 6.1e-5 的元素，必须与参考差 ≤ 1e-9——几乎是“精确 0”。这比“相对 1.22e-4”苛刻得多。
3. **`max_error_cap` 用 `atol + rtol*|ours|`**：fp32 是 `1e-3 + 1.22e-4*|ours|`；`viol` 是超出该 cap 的元素数，必须为 0。它与 `matched`/`MERE` 是**三个独立检查**，任意一个失败都 FAIL。
4. **MERE 是 `rel_err.mean()`**（不是 max、不是 median），且 `rel_err` 的分母是 `|ours|+1e-7`；小值元素的相对误差会放大 MERE。一个 `maxabs=5.9e-7` 的结果仍可能 MERE 超 1.22e-4（49 case12 就是）。
5. **fp16 的 `small_thr=2^-11=4.88e-4`、`small_err=2^-16`、`rel_thr=2^-10`**；bf16 是 `2^-8/2^-16/2^-7`。fp16 的 `matched=0.8939` 差 0.006 就失败，不能用“maxabs 只有 1.95e-3”自我安慰。

## 解决配方（按失败项分流）

- **只差 `matched_ratio`**：说明有一批元素的相对误差超过 `rel_thr`（或小值元素超过 `small_err`）。先看 `matched_count`/`small_count`/`normal_count`，判断是“小值掩码”还是“普通相对误差”；小值掩码失败通常意味着输出在某些位置“该为 0 却不是 0/该很小却差很多”。
- **只差 `MERE`**：说明整体相对误差的均值超阈值；即使 maxabs 很小，也可能是大量小值元素的相对误差拉高。需要降“平均相对误差”，不是只压 max。
- **只差 `viol`**：说明少量元素的绝对误差超过 `1e-3 + 1.22e-4*|ours|`；这通常是 cap 边界/离群点，优化“平均值”没用，要针对离群元素。
- **临界抖动**：像 49 case12 这种 `MERE` 只超 0.2% 的，连续重跑可能通过；报告里应写“临界例 + 重跑结果”，不要用一次 FAIL 推断算法缺陷，也不要用一次 PASS 掩盖抖动。

## 设计决策

- 选择在本地 runner 里**逐行镜像**比较器，而不是自己写“近似 allclose”：口径差异（按 |ours| 归一、small_mask 取 candidate、三个独立检查）会让调试方向完全相反。
- 选择把 `checks` 三个键分别打印，而不是只打印一个 `ok`：本 trace 的多次误诊都是因为只看了 maxabs/matched。
- 没有修改比较器/放宽阈值：这是评测口径，改它属于测试侧放松。

## 预防

- 对拍时同时打印 `matched_ratio / MERE / maxabs / viol / small_count / normal_count`；不要只看 maxabs。
- 看到“matched≥0.9、viol=0、仍 FAIL”，先算 MERE，再看小值掩码。
- 对临界例至少重跑 2–3 次，报告里标注“临界/抖动”；不要用单次结果下结论。
- 不要在 fp32 case 上用 fp16 的容差直觉；fp32 的小值掩码 `2^-14/2^-30` 非常苛刻。

## 验证信号

来源：在 310P 上读取本地 `npubench_compare.py`（310P campaigns 的镜像）并用它跑 `49_GlobalFilter` 的全量精度。

- 比较器代码确认：`small_ok = absdiff <= small_err`、`rel_err = absdiff/(absgold+1e-7)`、`matched = where(small_mask, small_ok, normal_ok)`、`checks = {max_error_cap, required_matched_ratio, MERE}`（来源平台：310p；证据等级：artifact_verified，代码文件在 trace 中被完整读取）。
- 49 case12：`matched=0.9835 maxabs=5.886e-07 MERE=1.223e-04 viol=0`，`n_total 50 n_pass 49`——只差 MERE（阈值 `2^-13=1.2207e-4`）（来源平台：310p；证据等级：tool_observed）。
- 随后连续三次全量：`TOTAL 50/50 PASS`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡是 310P campaigns 的 `npubench-precision/v1` 镜像；其他 bench 版本/其他 dtype（hifloat32）可能不同。
- 不讨论“如何让 kernel 更准”，只讨论“如何正确读门禁结果”；具体精度修复见各 precision 卡。
- 比较器的 `small_mask` 取 candidate 是一个实现 quirk；如果上游 verifier 改成按 reference 取，本卡的归一化结论需要复核。

### 未决项

1. 确认官方 verifier 的 `_benchmark_accuracy` 参数顺序是否在所有 310P 任务中一致（本 trace 的镜像是按 `candidate, reference` 实现的）。
2. 统计 49 case12 的 MERE 抖动分布（多次重跑的均值/方差），判断临界例的判定稳定性。
3. 把三个检查项的分流规则写进本地 runner 的输出，减少误诊。

## 坏实践

- 只看 `maxabs` 或 `matched_ratio` 就判断“过了/没过”。
- 把 `matched≥0.9` 当成唯一门，忽略 MERE 和 cap violations。
- 对临界例只跑一次，或用放宽容差/改 golden 的方式“消除”抖动。

## 误诊

- 误诊为“maxabs 很小所以应该过”：49 case12 的 maxabs 5.9e-7，但 MERE 超阈值。
- 误诊为“matched 0.98 肯定过”：matched 只是一项，MERE 可以独立失败。
- 误诊为“viol=0 就没事”：viol 是 cap 检查，和 MERE/matched 独立。
