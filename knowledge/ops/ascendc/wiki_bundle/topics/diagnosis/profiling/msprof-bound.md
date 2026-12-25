# msprof 归档的瓶颈判据

## 主 Bound 判定（msprof 归档）

本节适用于 **`msprof` 经 Step 2～3 得到的归档目录**（`round_NNN/`）。判据与 `/asc-harness-tools-simulate-npu` 流水图路径**同一套优先级表**，同时保留数据来源和计量区别。

> MC² 多 rank 算子同样使用本节判定规则，但需额外注意 MTE2 污染问题（见 [采集协议与列映射核对方法](../metric-sources.md)）。

### 输入与输出

| 项目 | 说明 |
|------|------|
| **输入** | 从归档中的 `op_summary_*.csv`、`summary.txt` 等抽取的**单核侧**各流水线 **busy 占 case（或 task）总时长** 的百分比；口径须与 `/asc-harness-tools-simulate-npu` 流水分析中的「占 case」可比 |
| **不适用** | msprof 聚合指标**无**可对照流水图的气泡时间；报告中气泡列标注「不适用」，**不得**填写气泡数值 |
| **输出** | **主 bound 档位**：`MTE2 BOUND` / `CUBE BOUND` / `VEC BOUND` / `FIXP BOUND` / `MTE3 BOUND` / `SCALAR BOUND` / **无 bound** |

按[列映射核对步骤](../metric-sources.md)只读调用 真机性能采集（`skill:asc-harness-tools-profile-npu`），传入实际表头与采样范围。仅使用已确认分母的占比。缺 PUSHQ 或 SCALARLDST 时，跳过依赖该项的分支，不用 VEC 或 SCALAR 总占比替代。比较集合不全时不能判定全局最大。高优先级条件未知时，仅列出候选，不能据此宣布无瓶颈。

### 判定规则（与 `/asc-harness-tools-simulate-npu` 一致）

在已得到各流水线 busy 占比后，**从上到下**匹配**第一条成立**：

| 优先级 | Bound 类型 | 判断规则 |
|--------|-----------|----------|
| 1 | MTE2 BOUND | MTE2 busy 占 case > 80%，或（MTE2 在 8 条中占比最大且 > 70%） |
| 2 | CUBE BOUND | CUBE busy 占 case > 80%，或（CUBE 在 8 条中占比最大且 > 70%） |
| 3 | VEC BOUND | PUSHQ busy 占 case > 80% |
| 4 | FIXP BOUND | FIXP busy 占 case > 80% |
| 5 | MTE3 BOUND | MTE3 busy 占 case > 80% |
| 6 | SCALAR BOUND | SCALAR busy 占 case > 80%，或 SCALARLDST busy 占 case > 80% |
| — | **无 bound** | 以上条件均不满足 |

「占比最大」比较对象为上述单元对应的统计。

---
