---
type: Guide
title: 多阶段 Cube–Vector 流水的任务与槽位生命周期
description: 说明预加载、消费和回收游标，AIC/AIV 分工，以及 Flash Attention 多阶段流水的启动与排空条件。
tags:
- task.design
- topic.implementation.synchronization
- topic.memory
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P14_cv_pipeline_preload.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P17_cv_parallel_block_sizing.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P19_custom_pingpong_double_buffer.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P20_triple_buffer_rotation.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P21_matrix2x2_buffer_policy.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P40_workspace_double_buffer.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P51_dynamic_aic_aiv_ratio.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P73_cv_parallel_aic_aiv_ratio.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P75_dual_aiv_workload_split.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P80_sink_task_pipeline_injection.md
  role: supporting
created_at: '2026-09-10T13:32:30Z'
updated_at: "2026-12-03T08:17:00Z"
platforms: []
---

# 多阶段 Cube–Vector 流水的任务与槽位生命周期

Cube–Vector 流水把不同任务的矩阵计算、向量处理及数据搬运交错执行。每个任务仍需按自身的数据依赖完成各阶段；环形槽位只是保存不同任务的物理空间，不是完成信号。

对每个槽位，应能区分“可生产”“数据已发布”“消费者正在使用”“所有消费者已完成”四种状态。生产、消费与回收游标可以不同，但再次覆盖一个槽位前必须等到上轮使用结束。三槽、四槽、二乘二索引或简单 `loop % depth` 本身都不证明这一点。事件方向应由真实生产流水与消费流水确定，不能仅按 Buffer 类名或示例注释套用。

## 启动、稳态与排空

流水启动时，后续阶段可能还没有任务；排空时，不能继续等待已经没有生产者的新任务。`isValid` 应与任务身份和发布/消费事件一致，不能通过标记无效绕过仍有参与者等待的同步。验证零任务、单任务、少于槽位深度、多次轮转以及最后一个尾任务。

Flash Attention 的 S2 分块流水除矩阵中间值外，还包含 online softmax 的跨块状态。max/sum 与输出缩放因子应属于同一 query 范围和同一次更新。新增 sink 或 sparse 任务时，需保持有效 token 集合、mask 和状态更新顺序；不能把重复出现的 token 计算两次，或在跳块时跳过必需的事件消费。

GM workspace 要为每核、每槽、每阶段明确定义字节范围。增加槽位可缓解等待，也会增加空间和启动成本，不能由两份改成四份就断言完全并行。更多缓冲也不能消除真正的同任务依赖。

### Attention 尾块的有效宽度、物理行距与字节偏移

对 Flash Attention 尾块，分别登记 QK 写 S、Vector 写 P、PV 读 P 的有效行列、实际字节行距和块起始偏移。先从生产端的真实输出布局和写回重载计算首行及末行的字节区间，再验证消费者按该物理行距定位各行、只处理有效范围。尾块可用紧凑布局，前提是两端计算出的地址一致。用对齐主块与最后一个非对齐块对照，检查行标记和分配边界的哨兵。Fixpipe 的有效尺寸与步长按实际格式核对。[Fixpipe L0C→GM](../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/fixpipe_l0_c_to_gm.md)


在 950DT、CANN 9.1.0 上，可以用常数的 QK 分数以及单位矩阵 V 把 PV 的取数位置直接映射到输出。实测包含 QK 的 FP32 Fixpipe、FP16 的概率矩阵 P 和 PV 的 FP32 读回。对宽 24、实际行距 32 的 P，前置 16 个 FP16 时，第 1 行实际起点是 (16+32)×2=96 字节。若消费方用有效列数推进，就会从 (16+24)×2=80 字节的已初始化行间区域取值。该例单独修复 PV 的 A 面板步长。

```diff
-    t.reserved0 = pv ? valid : features;
+    t.reserved0 = pv ? pitch : features;
```

这里 `reserved0` 是该程序显式传给矩阵装载的 A 行距，单位为元素。宽 24 时，正常、注入和修复的 256 个最终输出分别错 0、231、0 个；首个错项从 0.0999755859375 变成填充值 4。宽 16 和 32 的对照三次都正确。三个形状的 S、P 有效区与保护区在三阶段都没有发生意外改写。由此可单独定位本程序的 P 读取。

### 两段 Matmul 与 per-token INT4 量化的交接

对于两段 Matmul 加 per-token INT4 量化，依次把 C→V、V→C 和 C→V 三次交接列成表。每条记录写入时实际物化的 dtype、物理行距和有效字节区间，以及写入、发布 READY、等待和读取所在流水。读取时对照同一槽代次的参考值，先定位首个差异，再单独更改那一段的等待复验。对有任务和零工作 AIV lane 都核信号参与条件；按逻辑行指定唯一的 scale 写者，并验证该写者的统计范围覆盖量化所需的数据。用对齐与非对齐 N、零工作 lane 和同输入多轮复跑检查，避免用单次输出通过判断槽交接。

在 Ascend950DT、CANN 9.1.0 上，每个 token 在一次 MIX 发射内使用一个 AIC 和两个 AIV 子块，完成两段矩阵乘和两段向量工作。物理行距均为 32 个元素。对同一 token 的三个交接区分别核对发布端、等待端、各自的逻辑字节范围和首尾值，再逐项检查完整中间结果及行间预填。

| 交接 | 实际物化 | 本例集合事件及参与者 |
| --- | --- | --- |
| 第一段矩阵乘 → 分行转换 | FP32 | AIC 发布 flag 8，两块 AIV 各等待并核对分给自己的行 |
| 分行转换 → 第二段矩阵乘 | FP16，数值为第一段的 0.5 倍 | 两块 AIV 均发布 flag 9，AIC 等待并读取有效面板 |
| 第二段矩阵乘 → INT4 量化 | FP32，乘负单位矩阵的结果 | AIC 发布 flag 10，两块 AIV 均等待，从整个 token 求 absmax/7，各写自己的行，只有 lane 0 写 scale |

宽 24 的两行 FP32 数据，行首相对缓冲区在字节 0 和 128，各含 96 个有效字节；转换后相应的 FP16 行首为 0 和 64，各含 48 字节。单行用例中，lane 1 转换的有效行数为零，仍参加三次集合事件。

在本次试验中，第二个 token 的输入幅度可为第一个的两倍。改错的位置仅在最后一步选用的 scale；修复时恢复当前 token 刚算出的值。

```diff
- const float selected = token ? previous.GetValue(0) : fresh;
+ const float selected = fresh;
```

| 第二个 token | 前三次交接 | 正常、错误、修复的 INT4 错值数 |
| --- | --- | --- |
| 2 行 × 32 列，scale 应为 2 | 三版 FP32、FP16、FP32 均与逐元素参考一致 | 0、55、0（共 64 个） |
| 2 行 × 24 列，scale 应为 2 | 三版有效区及尾部预填均一致 | 0、41、0（共 48 个） |
| 1 行 × 16 列，两个 token 的 scale 都为 1 | block 1 的输出行数为零，两个 block 均完成量化阶段 | 0、0、0（共 16 个） |

两个多行用例中，第二个 token 的 scale 在正常、错选和修复时依次为 2、1、2。三次交接的值均匹配参考，首差可定位在最后一次选取 scale。去掉端点记录并再次运行，最终码值和 scale 均逐位相同。这里验证了交接检查和合法旧 scale 的数值后果。历史版本是否缺少特定等待，仍需当时的同步证据。

## 分工与粒度

增大 query 块或 KV 块可能提高矩阵效率，但同时增加中间值、L1/UB 和向量阶段的工作量。应结合各阶段的实际耗时与资源峰值调整粒度，不能只比较 Cube 的利用率。

改变 AIC:AIV 模式后，编译实例、Host 启动、核编号、工作区划分及同步参与者必须一致。将 M/S1 的不同行分给多个 AIV，需要无遗漏、无重叠地处理尾行，未分到工作但参与同步的核也要遵守协议。来源中的 K=2048、16 行边界、固定核数和吞吐翻倍都不是通用模式选择规则。

验证以完整时延和逐阶段流水为依据，并覆盖不同核配比、尾块和多轮槽位复用。基础约束见[执行模式与 Host 合同](execution_mode_and_host_contracts.md)、[跨核通道复用](../synchronization/cross_core_channels_and_reuse.md)和[缓冲所有权](../memory/buffer_ownership_and_slot_layout.md)。
