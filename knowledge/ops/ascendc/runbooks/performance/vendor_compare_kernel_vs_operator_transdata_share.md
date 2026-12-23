---
type: "Runbook"
title: "vendor 对比要分 kernel 与端到端（cast 占 79%）"
description: "只看 GEMM kernel 会误判 vendor 快约 2.6×；参考实现的 fp32 权重每 forward 都重做 fp16 拆分与 ND→NZ，转换占该参考总时间 79%，端到端反而更慢。占比只适用于该参考实现与 shape。"
tags: [task.optimization, topic.performance.analysis, topic.data_movement.layout_transform, topic.compute.elementwise.type_conversion]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---

# vendor 对比要分 kernel 与端到端（cast 占 79%）

## 现象

在 Ascend310P3 上优化 WeightedPermuteMLP 时，参考臂（冻结的 `model.py` 在 torch_npu 上跑 fp32 输入）也由 quick profiler 采集。对比逐 kernel 后发现：参考实现的 `MatMul3`（对应 h/w 两个分支 GEMM）单次比我们同形 GEMM 快约 2.6×。据此很容易得出"vendor 的 GEMM 实现更强、我们在 GEMM 上吃亏"的结论，甚至把后续优化方向定成"重写 GEMM 数据流"。

但把参考臂**整条 forward** 的 kernel 按名字汇总后，画面完全不同：同一用例里，参考实现每次 forward 还要跑两次 `trans_Cast`（fp32 权重拆成 fp16 limb）与两次 `trans_TransData`（ND→NZ），两部分合计占该参考总时间的 **79%**；真正的 `MatMul3` 只占约 18%。端到端我们反而更快（该用例约 1.9×），因为我们把冻结权重在 host 侧一次性预打包成 fp16 limb 的 NZ 布局，forward 内零转换。小 shape 上则是另一种结构：GEMM 合计基本持平，差距主要在我们的向量胶水层。

**口径说明**：79%、18%、2.6×、1.9× 等数值只适用于这份参考实现与这个 shape，不是通用常数；"vendor 的 B 命中 L2"是**推断**，不是实测事实（见失效边界）。

## 适用场景

- 工程形态：kernel 直调 vs aclnn/torch_npu 参考实现；性能归因/对比。
- API 路径：msprof Task_Duration 逐 kernel 汇总；参考实现的 `trans_Cast`、`trans_TransData`、`MatMul*` kernel 名。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：`platform_wide`（对比方法）；具体占比只适用于本参考实现与本 shape。
- 路线优先级：`recommended_fastpath`（做性能归因时必须按 operator 端到端对账，而不是只比同名 kernel）。
- 明确不适用/未验证场景：参考实现若已缓存/预打包权重（没有 per-forward 转换），本结论不成立；未在 950/A2 验证。

## 判别方法

**触发**：逐 kernel 对比显示"vendor 的某个 GEMM/MatMul 更快"，准备据此改自己的 GEMM。

**步骤**：

1. 对参考臂跑同一 quick/standard profiler，拿到**整条 forward** 的 kernel 列表，而不是只看同名 kernel。
2. 按 kernel 名汇总所有参考侧 kernel 的耗时份额，特别检查：
   - `trans_Cast*`（dtype 转换，可能是 fp32→fp16 的 limb 拆分）；
   - `trans_TransData*`（ND→NZ 布局转换）；
   - `MatMul*`（真正的 GEMM）；
   - 其它 glue（Transpose/Add/Mul/ReduceMean/Gelu/Softmax）。
3. 同时算出目标实现（ours）同名段的份额，做端到端对账。
4. 检查 vendor GEMM 的输入是否"刚被前一个 kernel 写入"：若是，它可能受益于缓存局部性；但"命中 L2"本身是推断，需要专门探针才能证实，不能只凭速度反推。
5. 只有在**端到端**仍落后、且差距定位到具体段时，才决定优化该段。

**原始观测**（tool output，逐字节选）：

```text
参考臂按 kernel 名汇总（同 case、同窗口，×2 表示每 forward 两次）：
- 大 shape：trans_Cast ×2 ≈ 41%，trans_TransData ×2 ≈ 37%，MatMul3 ×2 ≈ 18%，其余 glue ≈ 4%
- 中等 shape：转换与 MatMul3 的绝对份额都变小，但转换仍占多数
- 小 shape：GEMM 与转换都小，差距转向目标实现的向量 glue（每 NZ 块 32 B 小搬运）
```

（单例耗时属任务内部数据，按跨算子纪律不写入卡内；卡内只保留份额与相对比。）

**解释**（区分实测与推断）：

- 大 shape：vendor 的 `MatMul3` 单次更快；**推断**其 B 操作数刚被 `trans_TransData` 写入、紧接着被 MatMul 读取，因而有缓存局部性优势——这是推断，本 trace 没有单独的 L2 命中率测量。我们的权重常驻 GM，每次从 DRAM 流，等效带宽约 90–105 GB/s（见 [带宽上限卡](streaming_gemm_weight_bytes_per_time_dram_floor.md)）。这是缓存局部性差异的解释，不是 GEMM 实现优劣的实测结论。
- vendor 的 fp32 路径每 forward 都要重新 cast + transdata（权重不是冻结预打包的），转换吃掉 GEMM 优势；端到端我们反而快。
- 小 shape：GEMM 合计基本持平（vendor 的 cast/transdata 也小），差距在我们的向量胶水层——每 NZ 块 32 B 的小搬运 vs vendor 的整块 transpose/cast kernel。

## 解决配方（对比纪律）

- 报告性能时同时给两层：
  1. **kernel 层**：同名 GEMM 的相对比（例如 vendor `MatMul3` 单次 vs 我们同形 GEMM）；
  2. **operator 层**：整条 forward 的端到端相对比，并把参考实现的 cast/transdata 计入。
- 结论必须写清"哪一层更快"；不能把 kernel 层的 2.6× 直接说成 operator 层落后。
- 若目标实现有 host 预打包/预转换，必须在对比中说明它把 per-forward 转换成本移到了 forward 外；否则会高估自己或低估 vendor。
- 判断 vendor GEMM 速度时，先看它的输入是否刚被写入；但把"缓存命中"写成实测事实之前必须有专门探针，否则只能标推断。

## 设计决策

- 采用"先整条 forward 汇总，再下钻同名 kernel"的顺序：避免被单个 kernel 的相对比带偏。
- 没有因此去重写 GEMM 数据流：大 shape 已在权重流带宽上限附近（4 B/参数不可压缩），小 shape 的差距在向量层；重写 GEMM 不会改变字节。
- 把"vendor 的 fp32 是 fp16 多趟逼近"作为解释框架：golden 与独立 CPU fp32 参考只差约 2.4e-7，说明参考输出是 fp32 级，不可能是单趟 fp16。
- "vendor B 命中 L2"只作为推断参与归因，不作为实测证据；因此本卡的结论是"end-to-end 我们更快"，而不是"vendor GEMM 更弱"。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200），8 核。
- 相关文件/采集：参考臂 quick profiler 目录（`/tmp/msprof_quick_ref_*`）的 `task_time_*.csv`；目标实现的 lane3 profiler 目录；`scripts/compare_lane3_pair.py`（同窗口配对）。
- 数据口径：msprof Task_Duration，按 kernel 名与出现次数汇总；同 case、同窗口。

## 性能影响

- 大 shape：kernel 层 vendor `MatMul3` 单次相对目标实现同形 GEMM 约快 2.6×；operator 层目标实现相对参考约快 1.9×，因为参考侧 cast+transdata 占其总时间 79%（均只适用于该参考实现与该 shape）。
- 小 shape：GEMM 合计基本持平（目标实现略慢），但参考侧转换也小；端到端目标实现慢约 1.5×，差距在向量胶水层（目标实现向量侧约 1.6× 于参考）。
- 参照路线：参考实现（torch_npu fp32 forward）；来源平台：310P。

## 预防

- 性能对比先汇总整条 forward 的所有 kernel，再下钻；不要只 grep 同名 kernel。
- 看到 vendor 的 GEMM 快，先确认其 B 操作数是否刚被写入；若要声称 L2 命中，必须有专门探针，否则标推断。
- 目标实现若有 host 预打包，必须在报告里注明"转换在 forward 外"，否则对比不公平。
- 同时报 kernel 层与 operator 层，并明确哪一层是结论依据。
- 任何百分比/倍数都写明"只适用于该参考实现与 shape"，不要外推成通用常数。

## 验证信号

来源说明：以下为该会话在 Ascend310P3 上对参考臂与目标实现的 quick profiler 逐 kernel 汇总；占比与倍数只适用于该参考实现与该 shape。

- 参考臂逐 kernel：`trans_Cast_8` 与 `trans_TransData_9` 各出现 2 次，合计占该用例参考总时间约 79%；`MatMul3` 出现 2 次，约占 18%（来源平台：310P；证据等级：tool_observed）。
- 同用例端到端：目标实现相对参考约 1.9×（大 shape）；小 shape 目标实现约慢 1.5×，差距在向量侧（来源平台：310P；证据等级：tool_observed）。
- 参考臂 `MatMul3` 单次相对目标实现同形 GEMM 约快 2.6×（kernel 层）（来源平台：310P；证据等级：tool_observed）。
- golden 与独立 CPU fp32 参考逐元素差约 2.4e-7，支持"参考输出是 fp32 级、由多趟 fp16 逼近"的解释（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- 参考实现若缓存了转换结果（权重冻结/预打包），per-forward cast/transdata 份额会消失，端到端结论可能反转。
- **"vendor 的 B 命中 L2"是推断**：本 trace 只用速度与 kernel 顺序解释，没有测量 L2 命中率，也没有隔离"更优 L0 复用"等实现优势。
- 79%、18%、2.6×、1.9×、1.5× 只在这份参考实现与这个 shape 上测得；其他 vendor 实现/其他代际的 kernel 组成不同，不可外推。
- 小 shape 的"向量侧差距"是逐 kernel 汇总的归因，未拆到每条指令。
- 未验证，推断可迁移：其他"vendor 每次重做 dtype/layout 转换"的参考实现；若 vendor 也预打包，本卡的 79% 不适用。
- 未决项：vendor 的 `MatMul3` 是否还有超出缓存局部性的实现优势（如更优的 L0 复用）未单独隔离。

## 坏实践

- 只看同名 GEMM kernel 就断言"vendor 更快/我们 GEMM 差 2.6×"：忽略参考实现的 per-forward 转换与可能的缓存局部性。
- 把 vendor 的 fp32 权重当成"比我们的 fp16 limb 多流字节"：两者都是 4 B/参数；vendor 还额外付转换。
- 不看 kernel 出现次数：`x2` 表示每 forward 两次，按单次比会低估参考总成本。
- 把"缓存命中"写成实测事实：没有 L2 命中率探针就只能标推断。

## 误诊

- 曾据 kernel 层 `MatMul3` 2.6× 得出"我们的 GEMM 实现落后"的结论，并准备重写 GEMM 数据流；整条 forward 对账后修正为"kernel 层 vendor 快、operator 层我们快"。
- 曾把 vendor GEMM 远超 DRAM 上限的等效速度当成"vendor 有更高 DRAM 带宽"；更合理的解释是其 B 刚被写入、有缓存局部性优势——该解释是推断，超出 DRAM 上限本身就说明不是纯 DRAM 读数。
