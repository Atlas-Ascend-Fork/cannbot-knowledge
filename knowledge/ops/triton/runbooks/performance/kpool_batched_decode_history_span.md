---
type: Runbook
title: KPool 解码按请求顺序更新并连续读取历史窗口
description: KPool 解码同时更新尾缓存和量化 KV 时，按闭池分布对照请求分核与历史读取的收益。
tags: [task.optimization, topic.compute.indexing]
status: stable
sources:
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/171
  role: evidence
created_at: '2026-12-08T13:06:21Z'
updated_at: '2026-12-09T07:51:18Z'
platforms: ['950']
---

# KPool 解码按请求顺序更新并连续读取历史窗口

## 触发条件

Ascend 950PR 的 KPool batched decode 在同一次调用里既维护两平面 tail 环，又可能生成完整池的量化 KV。每个请求内部按 token 时间顺序更新。跨请求并行的前提是请求之间的可写位置独立。分开记录批大小 B、每请求 token 数 T、池长 P 和实际闭池数；相同 B/T 下纯暂存、同时闭池与错峰闭池的工作量不同。

## 先核对两个写入条件

- 只有位置和 KV 目的槽都非负，且 `pos % P == P - 1`，才生成本池的 KV。
- 只有位置和 tail 槽都非负，才将当前 key、score 写入 tail。两个目的槽的有效性分别判断。

先消费闭池所需的旧历史，再写本 token 的 tail。实测实现用 `pos % R` 确定环内物理行，用 tail 槽映射选择环块。非空输入的实测入口要求 `R >= P` 且 `R % P == 0`。闭池时 `pos % P == P - 1`，因此物理末行 `end = pos % R` 也满足 `end % P == P - 1`。同一环块内的 `[end - P + 1, end]` 恰好是本池连续的 P 行，可以对两个平面都去掉历史读掩码。最后一行仍可能是旧数据，须用本轮输入替换。

迁移到其他槽位映射时，先按真实地址核对这 P 行是否按时间顺序连续、属于同一环块且都可读。例如 P=4、R=8，若闭池末行独立映射到槽 2，历史窗口为 `7, 0, 1, 2`，应逐行取模或拆成两段。下面的 `pool_slot` 是池内行号。

```python
prior = pool_slot[:, None] < P - 1
old_key = tl.load(Tail + rows)
old_score = tl.load(Tail + rows + TAIL_GATE)
keys = tl.where(prior, old_key, key[None, :].to(tl.float32))
scores = tl.where(prior, old_score, gate[None, :].to(tl.float32))
```

## 两步消融与最终组合

| 对照 | 在该步实际改变的内容 | 29 例设备几何加速 |
| --- | --- | ---: |
| 首版 → R3 | 请求从交错分核改为每核一段连续请求，保持请求内时序 | 1.11121×，20 例加快 |
| R3 → R4 | 去掉两次历史载入的 prior 掩码，保留当前行替换 | 1.08748×，28 例加快 |
| 首版 → 最终配对候选 | 沿用 R9 的静态切片和均衡分核，并调整大索引计算及入口检查 | 1.25997×，27 例加快 |

前两步各取每例 20 次设备采样。最终组合用父、候选、候选、父的顺序，各臂预热 5 次、采 20 次，按每版 40 次均值取逐例比，再求几何平均。P=16、B=128、T=4 的错峰形状仅为 0.967×。选择分核时同时保留错峰场景和稀疏闭池场景。

## 验证信号

- （来源平台：Ascend 950PR；证据等级：artifact_verified）R9 迭代版与最终配对候选分别通过 52/52 个正式精度用例，均覆盖两条回滚后重写轨迹。配对计时使用一个融合 kernel，未主动驱逐 L2。[条目 4：闭池对照与精度记录](https://gitcode.com/cann/cannbot-knowledge/issues/171#note_208324161)
- （来源平台：Ascend 950PR；证据等级：tool_observed）本次在 R3、R4 各运行一个纯暂存和一个闭池样例，通过冻结 Torch 参考。tail 两平面及未写区按位比较；已写 FP8 与 scale 遵循原验证器的编码和数值规则。两组均有零个相邻编码或有界差异。该复验覆盖去掩码这一步。

batch 或 token 数为零时，实测入口直接返回两个缓存。对非空输入，入口检查 `R >= P` 且 `R % P == 0`。若另一个接口允许有效历史跨越物理环尾，需要逐行取模或将传输拆成两段。若并行请求可能写同一地址，还须按接口规定的先后次序串行化相关写入。只给最后一行加掩码无法解决这两类问题。验证时同时观察 KV 和 tail，只检查返回张量形状会漏掉写错环槽。
