---
type: "Runbook"
title: 精度回归先逐 case 对比旧构建指标
description: 优化后出现 16 个 npubench FAIL 时，用逐 case metric 与同代优化前日志对比，确认指标完全相同、失败集=既有 §2.3 集合。
tags: [task.debugging, task.testing, topic.precision, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# 精度回归先逐 case 对比旧构建指标
## 现象

在 Ascend 310P 上给 OptimizedFlashAttention 做完 softmax 行分组后，跑全量 npubench-precision/v1（49 例，case45 因 golden 自身 OOM 跳过），得到 `SUMMARY 33/49 PASS`：cases 8、16、21、22、24、28、29、31、34、36、40、41、43、44、48、49 失败，`maxabs` 从约 1.3e-3 到 1.5e-2，`viol` 最多 39984。工程目录里一份旧的 `precision/optimizedflashattention_precision.json` 显示 49/49 PASS、且 case8/16/21/22/24/28 的 `maxabs=0`——看起来像是新优化引入了严重精度回归。实际排查发现：这份 JSON 属于更早的实现代际（host-ATen 版本），当前交付口径是“34/50 npubench + 16 例 §2.3 eager-parity 裁决 = 50/50”；用同代构建改动前的逐 case 日志对比后，新旧指标完全一致。

## 适用场景

- 工程形态：kernel 直调算子的精度门（npubench-precision/v1，device golden）
- API 路径：`check_impls.py` + `npubench_compare.compare_outputs`；fp32 用例的 §2.3 eager-parity 裁决
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0
- 适用粒度：`same_operator`
- 路线优先级：`recommended_fastpath`（精度回归判别的第一步）
- 明确不适用 / 未验证：实现代际发生变化（precision JSON 与当前二进制不是同一实现）时不适用；其他算子未验证

## 判别方法

1. 不要拿“更早实现代际”的 precision JSON 当回归基线。先确认这份 JSON 对应的实现（本例交付报告写明当前是 34/50 npubench + 16 例 §2.3；旧 JSON 是 2026-11-11 的 host-ATen 版本）。
2. 找同代构建的“改动前”逐 case 日志（本例 `precision/prec_r2_check.log`），用逐 case 元组（verdict, matched, maxabs）与新日志对比，而不是只比 PASS 数。
3. 若逐 case 指标完全一致 ⇒ 没有回归；若失败集与 §2.3 裁决集完全重合 ⇒ 这些 FAIL 是既有裁决项，不是新优化引入。
4. 只有逐 case 指标出现差异时，才继续做新旧二进制输出对比或算子开关二分。

## 探针代码

逐 case 指标对比（改动前同代日志 vs 改动后日志）：

```bash
cd /home/<user>/ported_ops/310P/L4/54_OptimizedFlashAttention; python3 - <<'EOF'
import re
def parse(path):
    d={}
    for line in open(path):
        m=re.match(r"\.?case\s+(\d+)\s+(PASS|FAIL)\s+matched=([\d.]+)\s+maxabs=([\d.eE+-]+)", line)
        if m:
            d[int(m.group(1))]=(m.group(2),m.group(3),m.group(4))
    return d
old=parse('precision/prec_r2_check.log'); new=parse('/tmp/prec54_fix.log')
print('old cases',len(old),'new',len(new))
diff=[(i,old[i],new[i]) for i in sorted(new) if i in old and old[i]!=new[i]]
missing=[i for i in sorted(new) if i not in old]
print('diffs:',diff)
print('missing in old:',missing)
print('old pass',sum(1 for v in old.values() if v[0]=='PASS'),'new pass',sum(1 for v in new.values() if v[0]=='PASS'))
EOF
```

确认 §2.3 失败集与实现代际：

```bash
cd <54_OptimizedFlashAttention>; grep -n "2.3\|§2\|50/50\|npubench\|case 8\|fp64" REMEDIATION_REPORT_54_OptimizedFlashAttention.md | head -40
ls -la precision/*.json precision/*.log
```

## 观测与解释

- 新构建 16 FAIL 的完整列表与指标：cases 8/16/21/22/24/28/29/31/34/36/40/41/43/44/48/49（`maxabs` 1.3e-3~1.5e-2，`viol` 1~39984）。
- 改动前同代日志 `prec_r2_check.log`：case8 `FAIL matched=0.9969 maxabs=2.539e-03 viol=32`，case16 `FAIL matched=0.9982 maxabs=1.319e-03 viol=1`——与新构建完全相同。
- 逐 case 对比脚本输出：`old cases 49 new 49`、`diffs: []`、`old pass 33 new pass 33`。
- 实现报告写明：npubench 34/50 PASS；其余 16 例（全部 `use_rope=True`）按 §2.3 eager-parity（`max|ours−fp64| ≤ max(2·max|eager−fp64|, 1e-3)`）判 PASS ⇒ 50/50。
- 结论：新构建与改动前构建逐 case 指标完全一致，没有精度回归；16 FAIL 是既有 §2.3 裁决集。旧 JSON 是过期证据。

## 验证信号

来源：2026-11-30 在 Ascend310P3 上对 OptimizedFlashAttention 做 softmax 行分组后的精度回归排查。

- 新构建全量 npubench：49 例中 33 PASS、16 FAIL，失败列表与指标见上（来源平台：310P；证据等级：tool_observed）。
- 改动前同代日志逐 case 指标：case8 `matched=0.9969 maxabs=2.539e-03 viol=32`、case16 `matched=0.9982 maxabs=1.319e-03 viol=1`（来源平台：310P；证据等级：tool_observed）。
- 逐 case 对比结果：`diffs: []`，`old pass 33`、`new pass 33`（来源平台：310P；证据等级：tool_observed）。
- 报告中的 §2.3 裁决：16/16 例 ratio 0.814–1.129 全 PASS，整体 50/50（来源平台：310P；证据等级：artifact_verified，读取自实现报告；非本 trace 工具输出）。

## 失效边界

- 只在“同一实现代际”成立；跨代际的 precision JSON 不能作为回归基线。
- §2.3 裁决的可迁移性依赖新旧构建逐 case 指标相同；若指标有差异，必须重跑 fp64 eager-parity。
- 只在 310P 验证。
- 未决项：无（本次判别闭环）。

## 误诊

- 误诊 1：把旧 `optimizedflashattention_precision.json` 的 49/49 当作当前基线，初步判断“新优化导致 16 例精度回归”（agent_reported，后被逐 case 对比否定）。
- 误诊 2：把 case8/16 的 FAIL 归因于“分组 softmax 的尾部 `Duplicate` 缺少 `PIPE_ALL`”，并补了屏障；补前补后逐 case 指标完全相同，证明该假设错误（agent_reported，后被指标对比否定）。

## 坏实践

- 用过期 JSON / 不同实现代际的证据做回归基线。
- 看到 FAIL 就动 tolerance 或改期望值：本例失败集是既有 §2.3 裁决项，优化本身逐位不变；放宽容差会掩盖真实状态并违反反投机取巧纪律。

## 预防

- 每次改内核前保存“改动前同代构建”的逐 case 精度日志（含 matched/maxabs），作为回归基线。
- 回归判定先比逐 case 元组，再比 PASS 数；PASS 数相同但集合不同同样是回归。
- 记录 precision JSON 对应的构建时间/实现代际，避免跨代际误用。
