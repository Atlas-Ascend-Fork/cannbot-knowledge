# 检索性能配对验收

`paired_acceptance.py` 复用现有检索用例，在本地串行运行两份检出的 CLI。只判定清单中明确列出的组。即使全部通过，生产 HTTP 和读卡性能仍须分别验收。

## 准备样本

先固定 A（原服务版本）和 B（拟发布版本）的提交、本地改动、依赖、数据、索引选项、硬件配额和随机种子。两边各自准备相同内容和治理规则的索引。运行同一版本的采样器，使用同一 Python 解释器。单独评估 FTS5 时，A 和 B 只改变加速开关。请保留原始基线和独立的业务期望。

使用现有 `evals/retrieval_cases.yaml` 中的用例 ID 声明分组。例如在仓库根目录运行下面的命令，示例只测一组。输出目录必须是新目录。若传入其他用例文件，两个命令须使用相同的 `--cases`。

```bash
printf 'groups:\n  filtered: [manual_catlass_bsa_scope]\n' > /tmp/cannbot-groups.yaml
python3 evals/paired_acceptance.py sample --groups /tmp/cannbot-groups.yaml \
  --a-root "$BASELINE" --b-root "$CANDIDATE" --out-dir "$NEW_RUN"
python3 evals/paired_acceptance.py compare --groups /tmp/cannbot-groups.yaml \
  --a "$NEW_RUN/A.jsonl" --b "$NEW_RUN/B.jsonl" --json
```

每侧先预热一次，按轮交替先跑 A 或 B。每组每侧至少三轮，每轮至少 100 次。长清单需用 `--samples` 提高每轮次数以覆盖全部用例。先用小样本核对流程时结论为待复测。比较器核对批次、语料、用例文件、清单和样本编号。保留命中顺序、评分、过滤及证据等业务字段的摘要，去掉仓库路径和提交状态。结果文件不包含查询和卡片原文。

## 判定与使用范围

- 每轮用墙钟时长计算每秒成功数。分别计算每组各轮的 B 减 A，延迟 P50、P95、错误率、超时率、拒绝率的差值中位数均不得大于零，每秒成功数的差值中位数不得小于零。判断使用原始精度。JSON 保留各轮值。任意配对的结果变化或候选新增失败都不能通过。
- 退出码 0 只代表已声明组通过。非零时查看 `overall` 与分组原因。基线失败、缺样、计划不一致或无效记录需重新采样。对明显变慢的个例单独复测。缺少证据或出现退化时维持原版本，关闭未经验证的可选优化后再比较。
- 正式验收还需历史回归和独立冻结的未调优样本，覆盖短词、中英文、标识符、过滤、无命中。预期错误与故障注入单独核验。用 MCP SDK 在隔离部署环境按并发 1、2、4、8 分别测搜索、读卡、搜索后连续读两卡，记录请求到完整响应的时间、总墙钟、失败和未完成数。分别采集重启后首次调用和预热后的样本，记录资源峰值、磁盘占用和[手动切换版本](../mcp-server/docker/READONLY_RELEASE.md)时的中断窗口。现有 CLI 采样器不生成这些 HTTP 数据。
