---
type: "Runbook"
title: "显式 attention 先按 b·h·S²·4B 预估 score 内存"
description: "显式 matmul+softmax+matmul 的 attention 会物化 [b,h,Sq,Skv] score；42GB 设备上最大 case 的 golden 自身 OOM，需先算 footprint、独占设备并记录不可执行 case。"
tags: [task.migration, topic.memory, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 显式 attention 先按 b·h·S²·4B 预估 score 内存

## 现象

OptimizedFlashAttention（#54）的 golden 是显式 `matmul + softmax + matmul`，会把 `[b, n_heads, S_q, S_kv]` 的 score 张量物化到 device。会话在跑大 case 前用一段脚本统计了 50 个 case 的 score 元素数：

```
total score elems 8033324552 =32.1 GB fp32
最大单 case: 2147483648 elems = 8.6 GB fp32
```

（脚本逐 case 输出 B、S、b*8*S*S 与 use_rope/use_alibi；这里只保留总量与最大单 case。）

本 benchmark 最大 case 的 score 张量 2.1e9 元素 = 8.6GB fp32（另有 2.1GB fp32 的 alibi bias）。运行该 case 的 golden 时 OOM：

```
torch.OutOfMemoryError: NPU out of memory. Tried to allocate 8.00 GiB
(NPU 0; 42.67 GiB total capacity; 18.64 GiB already allocated;
18.64 GiB current active; 1.82 GiB free; 25.04 GiB reserved in total by PyTorch).
```

即 golden 自身在最大 shape 上不可执行。后续在其他任务释放显存后，其余大 case（score ≤4.3GB）都通过，最大的 case 仍被排除；最终 #54 精度报告为 49/49（50 例中最大 case 因 golden OOM 不可执行）。

## 适用场景

- 工程形态：attention 算子迁移的精度/性能验证规划。
- API 路径：显式 `torch.matmul(q, k^T)` + `softmax` + `matmul(attn, v)` 的 golden（非 fused/online-softmax）。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0；单卡 42.67GiB。
- 适用粒度：operator_family（显式 attention）。
- 路线优先级：recommended_fastpath（验证规划阶段的容量检查）。
- 不适用 / 未验证场景：已融合/online-softmax 的实现不物化 score，不适用；不同卡型/显存容量的阈值需重算。

## 根因

显式 attention 的 score 张量大小是 `B × n_heads × S_q × S_kv × sizeof(dtype)`。fp32 下每个元素 4B；case45 为 `4 × 8 × 8192 × 8192 × 4B = 8.6GB`。golden 还会同时持有 softmax 的临时张量（同量级）、ALiBi bias（`8 × 8192 × 8192 × 4B = 2.1GB`）以及 Q/K/V 等，峰值需求超过 42GB 设备在"已有 18.64GB 被其他任务占用"时的可用显存，因此 OOM。

计算式：

```
score_bytes = B × n_heads × S_q × S_kv × 4
最大 case（按 b·n·S² 代入）：4 × 8 × 8192 × 8192 × 4 = 8,589,934,592 B = 8.0 GiB
alibi_bytes = n_heads × S_q × S_kv × 4 = 8 × 8192 × 8192 × 4 = 2.0 GiB
```

golden 的 QK 输出 + softmax 输出/临时 + alibi + PV 输入等叠加，峰值远高于 8GB。

## 设计决策

- 在跑大 case 前先做 footprint 估算（脚本读 case JSON 的 shape），据此决定哪些 case 需要独占设备、哪些可以批量跑。
- 大 case 单独跑、避免与其他会话并发；本次 OOM 时设备上已有 18.64GB 被其他任务占用。
- golden 自身 OOM 的 case 记录为"不可执行/排除"，在报告中明确写出（49/49，case45 排除），不把它算成候选的精度失败。
- 没有为了跑 case45 而改 golden、降 dtype 或缩小 shape；那会改变任务语义。

## 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），单卡 42.67GiB；device 5。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/54_OptimizedFlashAttention/perf/performance.json`、`precision/optimizedflashattention_precision.json`
  - `/home/<user>/ported_ops/310P/L4/54_OptimizedFlashAttention/OPTIMIZATION_STATE.md`
  - `/tmp/s3probe/probe_out32_big.py`（相关大 shape 探针）
- benchmark：`54_OptimizedFlashAttention.py`（最大 case 的 use_alibi=True、use_rope=False）。

## 完整代码

footprint 估算脚本（verbatim，trace 内实际使用）：

```python
cd /home/<user>/ascendc-kernelgen-data/npu_benchmark/level4 && python3 - <<'EOF'
import json
c=[json.loads(l) for l in open("54_OptimizedFlashAttention.json") if l.strip()]
rows=[]
for i,x in enumerate(c):
    t=[j for j in x["inputs"] if j["name"]=="x"][0]
    B,S,D=t["shape"]; A={j["name"]:j.get("value") for j in x["inputs"] if j["type"]!="tensor"}
    rows.append((i,B,S,B*8*S*S,A.get("use_rope"),A.get("use_alibi")))
tot=sum(r[3] for r in rows)
print("total score elems", tot, "=%.1f GB fp32"%(tot*4/1e9))
for r in sorted(rows,key=lambda r:-r[3])[:12]: print(r)
print("--- rope/alibi combos:")
import collections
print(collections.Counter((r[4],r[5]) for r in rows))
EOF
```

通用判据：

```
score_bytes = B * n_heads * S_q * S_kv * 4   # fp32
alibi_bytes = n_heads * S_q * S_kv * 4       # use_alibi 时
# 峰值还要加 softmax 临时（同量级）与 Q/K/V
```

## 性能影响

- case45 的 golden 需要至少 8.6GB score + 2.1GB alibi + softmax 临时；在 42.67GiB 设备上与其他任务并发时不可执行。
- 该 case 不在 #54 的 9-case 性能子集里（性能子集是 0,3,5,6,10,20,30,38,40），因此 OOM 不影响 [ofa 卡](../performance/ofa_dead_qk_before_rope_skip.md) 的 7.46× 组合 perf 结论（参照路线=冻结 golden 的最快忠实拼接；7.46× 是跳过死 QK + 表缓存 + scale 折 q 三项合计），但影响精度覆盖（49/50）。
- 对候选融合/online-softmax 实现，不物化 score 可以避免该内存瓶颈（本 trace 未实现）。

## 预防

- 跑大 case 前先按公式估算 score/alibi/softmax 峰值；列出可能 OOM 的 case。
- 大 shape 单独跑，先 `npu-smi info` 确认无残留进程；避免与其他会话并发。
- 报告里明确"golden OOM，不可执行"的 case，不要算作候选失败或候选通过。
- 如果必须覆盖该 case，考虑候选侧实现 online-softmax 以降低内存，而不是改 golden。

## 验证信号

本卡来自 310P L4 会话 3 的 OptimizedFlashAttention 迁移（device 5，CANN 9.0.0）：

- 50 个 case 的 score 总元素 8,033,324,552（32.1GB fp32）；最大单 case 2.1e9 元素（8.6GB）（来源平台：310p；证据等级：tool_observed）
- 最大 case 的 golden OOM 原文：`Tried to allocate 8.00 GiB (NPU 0; 42.67 GiB total capacity; 18.64 GiB already allocated; 1.82 GiB free)`（来源平台：310p；证据等级：tool_observed）
- 其余大 case（score ≤4.3GB）在其他任务释放显存后通过（来源平台：310p；证据等级：tool_observed）
- 最终精度 49/49 PASS，最大 case 因 golden OOM 排除（来源平台：310p；证据等级：tool_observed）

## 失效边界

- OOM 与设备上其他任务占用强相关；在完全空闲的 42.67GiB 设备上，case45 是否可执行未验证（可能仍因 softmax 临时/alibi 峰值而 OOM）。
- 公式只适用于显式物化 score 的实现；fused/online-softmax 不适用。
- 不同 dtype 的 score 元素大小不同（fp16 2B、bf16 2B）；本 trace 的 #54 全 fp32。
- 未验证：其他卡型/显存容量下的阈值。
- 未决项（优先）：在空闲设备上单独重跑最大 case，确认是"绝对内存不足"还是"并发占用导致"；并测量 golden 的峰值显存（msprof memory 或 torch_npu 显存统计）。

## 坏实践

- 把 golden 自身 OOM 当成候选实现的精度失败。
- 在不检查设备占用的情况下批量跑最大 case，导致 OOM 后误判为 kernel 问题。
- 为了跑通 case45 而改 golden/降 dtype/缩 shape。
- 报告里只写 49/49 而不写 case45 的排除理由。

## 误诊

- 最大 case OOM 时，agent 先怀疑是并发精度任务（#52/#53）占用显存；检查发现是其他会话/任务已占 18.64GB，释放后其余大 case 通过，但最大 case 仍因 8.6GB score + 2.1GB alibi + softmax 临时被排除。
- 一度考虑"把最大 case 的 scores 分块/在线 softmax"来跑 golden；正确方向应是候选实现 online-softmax，而不是改 golden 的语义。
