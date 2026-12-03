---
type: "Runbook"
title: "跨机复现 torch 输入失败时先查 ATEN_CPU_CAPABILITY（x86_64 两构建实测）"
description: "同一 seed、同一 torch.randn，跨机生成不出逐位相同输入时的一条排查路径：在 import torch 之前设 ATEN_CPU_CAPABILITY=default 再比对 sha256。本组实测环境（x86_64，torch 2.11.0+cu130 对 2.7.1+cpu，单算子 50 例/150 输入）下，标量路径取得 150/150 而 avx2 为 129/150，且两个 torch 版本在标量路径下结果相同；据此在该环境中把能力派发而非版本号作为首查项。avx512 只抽查了 1 例（最小一档，不含最大 case）。样本中 rand/randint 稳定、randn 不稳定。另记一个实操坑：能力标签拼法逐版本不同（2.11 为 DEFAULT，2.7.1 为 NO AVX），据该字符串设门会误拒，应按数据 sha256 判定。"
tags: ["task.testing", "topic.precision", "topic.compute.random_sampling"]
status: draft
sources: []
created_at: "2026-11-04T04:50:00Z"
updated_at: '2026-11-23T22:28:14Z'
platforms: ["agnostic"]
aliases: ["输入复现不了", "同样的种子不同的数据", "换机器 golden 对不上", "ATEN_CPU_CAPABILITY", "torch.randn 不一致", "bit-exact input mismatch"]
---

# 跨机复现 torch 输入失败时先查 ATEN_CPU_CAPABILITY（x86_64 两构建实测）

> 来源说明：本卡为私下实测沉淀，无可公开引用的来源，故 `sources: []`、`status: draft`。
> 正文保留触发条件、探针、原始观测与验证信号，证据强度以此为准。

## 现象

算子验收需要复现 producer 当初生成的输入。生成器用的是显式 `torch.Generator()` + `manual_seed`，
走 `torch.rand` / `torch.randn` / `torch.randint`，没有 numpy、没有 python `random`、没有全局 seed。
按同样的 seed 在另一台机器上重跑，结果**部分**对得上：

- `boxes` 50/50 逐位一致，`box_index` 50/50 一致
- `x` 只有 **29/50** 一致，21 例不一致
- 21 例的 leg 模式完全一致：`(x=False, boxes=True, box_index=True)`

**部分匹配比完全不匹配更危险**：看上去 58% 健康，实际有 21 例的 gold 是按错误输入算出来的。

## 适用场景

- 跨机器/跨环境复现他人生成的测试输入，要求逐位一致（算子验收、golden 复算、ST 移植）。
- 生成链路只用 torch 的 CPU RNG，不涉及其他随机源。
- 已验证平台：x86_64 主机 CPU；本例在 950 算子任务上下文中测得。

## 本组环境下的实测归因

在下述固定环境中，变化 `ATEN_CPU_CAPABILITY` 能改变结果而变化 torch 版本不能。
这是**该环境下的观察**，不是跨环境的普遍因果断言。

`_random_tensor` 按 `torch.rand(1, generator=g).item() < 0.5` 分两臂：`randn` 臂与 `rand` 臂。
分支判定本身取自 `rand`，跨版本稳定，所以可在本机算出每例走哪臂。实测：

| 臂 | 例数 | 在 torch 2.11.0+cu130 上 `x` 逐位一致 |
|---|---|---|
| `rand` 臂 | 28 | **28/28** |
| `randn` 臂 | 22 | **1/22** |

即在**本样本**中 `rand`/`randint` 的流跨这两个版本稳定，`randn` 不稳定。样本为单算子 50 例。

进一步扫 `ATEN_CPU_CAPABILITY`（必须在 `import torch` **之前**设，ATen 在 init 时读取，之后赋值被静默忽略）：

| `ATEN_CPU_CAPABILITY` | 自报 capability | 150 个输入身份逐位绑定 |
|---|---|---|
| `default` | DEFAULT | **150/150** |
| `avx2` | AVX2 | 129/150，失败的正是那 21 个 `x` |
| `avx512` | AVX512 | **只抽查 1 例的 1 个 leg**（case 6 的 `x`，shape [1, 8, 8, 3]，numel 192，属上面那 21 个失败 `x` 之一）：与 avx2 同字节 |

**要点**：这 150/150 是在 **torch 2.11.0+cu130** 上取得的，而 producer 钉的是 **2.7.1+cpu**——
即**在这两个构建之间**，版本不同而标量路径下结果一致。因此在本环境排查时，应先查能力派发而非版本号；
这**不足以**支持"版本在任何环境下都不是变量"的一般结论。"标量 vs 向量化"这条分界由 `default` 与
`avx2` 两档各 150 leg 的逐例比对支撑；`avx512` 一侧**只有 1 例的 1 个 leg**与 `avx2` 同字节，
因此只能说*在那 1 例上* `default` 独立、`avx2`/`avx512` 同组，不足以把这条分界推广到 avx512。

## 解决配方

在 `import torch` **之前**设标量路径：

```python
import os
os.environ["ATEN_CPU_CAPABILITY"] = "default"   # 必须早于 import torch
import torch
```

## 坏实践：按 capability 字符串设门

`torch.backends.cpu.get_cpu_capability()` 的返回**拼法逐版本不同**：torch 2.11 返回 `"DEFAULT"`，
torch 2.7.1 返回 `"NO AVX"`——**同一条标量路径，两种拼法**。据该字符串设拒绝门，会在完全正确的
运行时上误拒（实测：一个要求 `== "DEFAULT"` 的门在 2.7.1 上直接拒掉了正确环境，一次生成都没做）。

把它**降级为观测记录**，判定交给数据本身的 sha256。把显示名当身份，是这条坑的本体。
按枚举把 `"NO AVX"` 加进白名单也不对：下一个运行时换第三种拼法（如 `SVE256`）会以同样方式再挂一次。

## 验证信号

- 标量路径下 150/150 身份绑定，含最大的 case（x 48MiB、numel 12,582,912）；avx2 下稳定复现同样 21 例失败（来源平台：950；证据等级：tool_observed）。
- 失败例的 `x` sha256 在 `default` 下等于 producer 持有值，在 avx2 下不等（逐例 expected vs got 均留档）（来源平台：950；证据等级：tool_observed）。
- 该 21 例随后在真实绑定运行时上由独立一方复跑确认（来源平台：950；证据等级：tool_observed）。

## 失效边界

- 仅在 **x86_64 主机 CPU** 上验证。**未验证 aarch64**，也未验证其他 torch 构建。
- **avx2 与 avx512 只在那 1 例上彼此一致**，因此本卡**没有**确立逐 ISA 的行为差异，只确立了标量 vs 向量化这一条分界。
- 只覆盖 `randn`；`rand`/`randint` 在本例稳定，但未对其他分布（如 `normal_` 的其他入口、`randperm`）做验证。
- 样本是一个算子的 50 例 / 150 leg，不是跨算子普查；**只比较了两个 torch 构建**（2.11.0+cu130 与 2.7.1+cpu），不足以论证版本在其他构建组合下也无影响。
- `avx512` **只抽查了 1 例的 1 个 leg**（case 6 的 `x`，shape [1, 8, 8, 3]，numel 192，即最小一档，**不含**最大的
  48MiB case），未逐例验证。该档证据强度是 1 个 leg，而 `default`/`avx2` 两档各是 150 个 leg 的逐例比对；
  引用 avx512 行时按 1 例看待，"标量 vs 向量化"这条分界只在所测范围内成立。
- 本卡解决的是**输入身份**，不解决任何真实数值缺陷：输入对齐后仍失败的用例是真差异，另查根因。

**未决项**：branch-A 中有 1 例（numel 768、float16）在 avx2 下仍一致，原因未明。已排除两个解释：
不是 dtype（另一例同为 branch-A float16 却不一致），也不是"numel 小"（另有三例 numel 192 比它更小且不一致）。
记为未解释的巧合，无结论依赖它。

## 相关

- [PyTorch 移植 ST 随机流不一致：逐位移植 RNG](st_port_rng_stream_mismatch.md) —— 那张卡是**两个不同生成器算法**
  （C++ 自定义 LCG+Box-Muller vs `torch.randn`）导致的流不一致，修法是逐位移植对方的 RNG；本卡是**同一个
  `torch.randn` 与自己**在不同向量化派发下不一致，修法是设 `ATEN_CPU_CAPABILITY`。**读错会白做工**：按那张卡
  去移植一个你链路里根本不存在的 C++ RNG，而真正该设的环境变量一直没设。
