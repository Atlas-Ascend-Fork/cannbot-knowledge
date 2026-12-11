---
type: Runbook
title: "按 dtype 生成极值用例并检查非有限参考"
description: "打分前检查高精参考的 NaN/Inf，保留预期边界用例。950DT 交叉熵的逐项损失有限、CPU 均值参考为 Inf 时，读回设备输出，对照 FP16 求和与 FP32 累加。"
tags: [task.debugging, topic.precision, topic.data_movement]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/precision/ol-191-magnitude-test-inputs-must-be-dtype-aware-and-nan.md
    role: primary
created_at: "2026-08-30T16:00:00Z"
updated_at: "2026-12-03T07:17:00Z"
platforms: [a3, "950"]
aliases: ["OL-191"]
---

# 按 dtype 生成极值用例并检查非有限参考

> 原 OKF v1 卡号：**OL-191**。
> 现象分类：precision_issue；观测置信度：single_run（单次观测）。
> 触发信号：
> - applies_to: soc=all; cann=all; bisheng=n/a; op_class=all (test-infra: case generation + scoring)

`applies_to: soc=all; cann=all; bisheng=n/a; op_class=all (test-infra: case generation + scoring)`
`verified_on: test-infra (dtype-independent — fp16/bf16 input generation + oracle scoring)`

**Principle (two coupled rules)**:
1. **按 dtype 选择幅值。** `[1e20, 1e30]` 转成 FP16 会超过最大有限值 65,504，转成 BF16 仍在有限值范围内。输入有限时，乘积或归约仍可能溢出，例如两项约 `1e20` 的乘积超过 FP32 的最大有限值。先检查转换后的输入，再结合乘积、累加和输出各自的 dtype 及归约长度选择幅值。小幅值测试同时考虑正常数和次正规数。
2. **评分时检查参考。** 参考合同要求有限值时，直接按参考原 dtype 检查。如果 FP64 参考出现 NaN 或 Inf，按比较器约定记录 DEGENERATE 或 INVALID_REFERENCE。要求验证非有限值的用例按该要求检查 NaN、Inf 和符号。

先从用例合同生成每个输出中要求有限值的位置掩码 `finite_masks`。若整个输出必须有限，将该输出的掩码全部置真。若合同允许某些位置产生 NaN 或 Inf，按预期位置、类型及 Inf 符号逐项比较，并保留该用例的边界覆盖。

```python
invalid = [
    name for name, mask in finite_masks.items()
    if not torch.isfinite(ref[name][mask]).all()
]
if invalid:
    invalid_references.append((case_id, invalid))
    continue
```

**有限输入仍可触发 FP16 中间求和溢出。** 交叉熵每项 loss 可以是有限值，但将很多项累加成 FP16 标量时会超出 FP16 的最大有限值 65,504，除以样本数前已经得到 Inf。先对同一组输入和每项 loss 做 `isfinite`，再对照低精度 sum、仅提高 sum 的 dtype 后的 mean、以及较小的 N。下列 CPU 探针用均匀 logits 来隔离累加，保持 C 和输入模式一致。

```python
import torch
import torch.nn.functional as F

print(torch.__version__)
for n in (4096, 20480):
    logits = torch.zeros((n, 128), dtype=torch.float16)
    target = torch.zeros(n, dtype=torch.long)
    assert torch.isfinite(logits).all()
    terms = F.cross_entropy(logits, target, reduction="none")
    print(n, bool(torch.isfinite(terms).all()), terms[0].item(),
          terms.sum(dtype=torch.float16).item(),
          (terms.sum(dtype=torch.float32) / n).item(),
          F.cross_entropy(logits, target, reduction="mean").item())
```

**950DT 交叉熵的设备输出和均值参考分开检查。** 固定输入和标签，在设备上生成 logits，调用 `F.cross_entropy(logits.float(), labels, reduction="none")`，保留 FP32 逐项 loss 以及按输出合同转换成 FP16 的副本。将两份结果和 logits 读回 CPU。用 FP64 从 logits 和标签独立计算逐项交叉熵，先核对设备 FP32 结果，再核对 FP16 舍入。若每项 loss 都有限而均值参考是 Inf，对同一份 FP16 副本只切换 CPU 求和的 dtype，观察哪一步首次出现 Inf。

```python
# terms 是从设备读回的 CPU FP16 张量，每个样本一项。
n = terms.numel()
assert torch.isfinite(terms).all()
# 修复前：低精总和可能在除以 n 之前溢出。
low_sum = terms.sum(dtype=torch.float16)
mean_before = low_sum.float() / n
# 修复后：按允许高精累加的参考合同先用 FP32 求和。
wide_sum = terms.sum(dtype=torch.float32)
mean_after = wide_sum / n
```

如果生产比较器使用的参考仍非有限，按其约定记录 `INVALID_REFERENCE`。提高累加精度用来判断原因。正式更换 golden 前需核对其 dtype 合同，并按原要求重新评分。

## 适用场景

- 适用技术与问题域：AscendC 精度问题（现象分类：precision_issue）。
- 适用平台：原输入幅值案例在 Atlas A3 归档。参考求和溢出分别用独立 CPU 输入和 950DT（A5）设备输出复验。

## Evidence
- lightning_indexer_grad (A3, 2026-05-27): 4 large_mag cases (#6 #7 #25 #26) had fp64-autograd oracle = nan/inf (gradients overflow fp16/bf16); classified DEGENERATE → final 34/34 scoreable PASS + 4 degenerate, instead of a misleading 34/38 "fail".
- Ascend 950DT（A5）、CANN 9.1.0，独立合成 128 类交叉熵。对于行 r、列 c，FP16 logits 为 `((r % 11) - 5) / 8 + (0.125 if c % 2 else -0.125)`，标签为 `(7*r + 3) % 128`。正常、降低 CPU 求和精度、恢复 CPU 求和精度三次运行中，同一形状的设备 logits、FP32 和 FP16 逐项 loss 的散列分别一致。三种形状的设备 FP32 逐项 loss 对 CPU FP64 参考的最大绝对误差均小于 2.3e-7。回读的 FP16 逐项 loss 为 4.734375 或 4.984375。

| 样本数 N | 正常 FP32 参考均值 | 注入后 FP16 sum | 注入后参考均值 | 修复后 FP32 参考均值 |
| ---: | ---: | ---: | ---: | ---: |
| 128 | 4.859375 | 622 | 4.859375 | 4.859375 |
| 13312 | 4.859375 | 64704 | 4.8605769231 | 4.859375 |
| 20480 | 4.859375 | Inf | Inf | 4.859375 |

在 20480 行时，回读的 FP16 逐项值精确求和为 99520。FP16 参考先出 Inf，按有限值合同记为 `INVALID_REFERENCE`。恢复 FP32 累加后，舍入过的逐项值均值为 4.859375；直接用 logits 按 FP64 计算的数学均值为 4.8598225032。

## 验证信号

- 均匀 logits 对照使用上面的全零输入，C=128。逐项 loss 均有限且为 4.8515625。N=4096 时 FP16 sum 为 19872，内建 FP16 mean 为 4.84765625。N=20480 时 FP16 sum 和内建 mean 均为 Inf。两组用同一批逐项 loss 按 FP32 求和再除以 N，均得到 4.8515625（来源平台：Host CPU，PyTorch 2.14.1+cpu；证据等级：tool_observed）。

## 失效边界

上述均匀 logits 对照只覆盖受测 Host 参考和评分分类。950DT 用例覆盖设备逐项交叉熵、FP16 输出舍入与 CPU 参考求和。设备逐项结果如已出现非有限值，应从该输出上游继续定位。不同输入、算子和构建需各自复核。

## Other instances (predicted)
Any low-precision (fp16/bf16) op test harness with magnitude-sweep coverage; especially backward / reduction / softmax-denominator / cumulative ops where accumulation can overflow even when inputs are in-range.

<!-- 迁移自 porter OPERATIONAL_KNOWLEDGE.md OL-191（category=none，convert_ol_to_okf.py --faithful-fallback，B2 整档忠实搬运）。confidence/severity/reproduce_count 未升格。 -->
