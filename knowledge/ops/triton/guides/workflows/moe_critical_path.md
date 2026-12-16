---
type: Guide
title: MoE 分布式/融合算子关键路径诊断导航
description: MoE/EP 融合或 host 编排算子出现挂死、精度偏移、容量越界、融合变慢时的症状→探针→查卡导航；只给定位顺序与验证信号，不复制约束正文。
tags: [task.debugging, topic.mixture_of_experts, topic.parallelism, topic.implementation.synchronization]
status: stable
sources:
- resource: https://gitcode.com/Ascend/Triton-distributed-ascend/blob/3ce98845752651a1c5c69317c283254aca770de1/python/triton_dist/function/ascend/mega_moe/ops/forward.py
  role: supporting
created_at: '2026-12-04T00:00:00Z'
updated_at: '2026-12-16T10:00:00Z'
platforms: [a2, a3]
---

# MoE 分布式/融合算子关键路径诊断导航

## 触发条件

- 多卡 MoE/EP 任务在 verify/bench 阶段挂死、超时、退出码非 0，或结果与参考偏差明显。
- 融合单 kernel 版本比 host 编排基线更慢，或 launch 数检查失败。
- 路由分布变化后出现越界、丢行、重复行、梯度为零等异常。

本卡只做**定位顺序**：先缩小到“通信 / 同步 / 元数据 / tile / 精度 / 契约”哪一层，
再跳到对应约束卡。不要一上来就调 tile 或换后端。

## 探针顺序

1. **先分清挂死还是算错**：进程未退出、日志停在集合调用 → 通信/同步层；进程正常退出但数值偏 → 元数据/精度层。
2. **确认拓扑**：打印 `_dist.json` 的 `world_size`、EP 组大小、rank→device 映射；与 `torchrun --nproc_per_node` 是否一致。
3. **确认集合调用同构**：每个 rank 是否都执行了同一组 `all_gather`/`all_reduce`/`barrier`；空路由 rank 是否被跳过。
4. **确认容量**：打印每 rank 发送/接收行数、`ceil(tokens*topk*capacity_factor)`；是否贴边或溢出。
5. **确认布局**：抽样比对 `send_token_indices == send_route_indices // topk`、`route_to_send` 逆映射、丢弃 route 是否为 `-1`。
6. **确认 phase 同步**：融合路径检查 scope 是否关闭 auto sync、set/wait 是否成对、barrier 是否在所有 program 外层。
7. **确认 tile**：打印 `BM/BN/BK` 与 `BM*BN`，对照 L0C 预算；是否 2 的幂且 ≥16。
8. **确认 launch**：静态 AST 计数与 profiler `kernel_details.csv` 行数是否都符合契约。
9. **确认精度链**：逐梯度比对 dtype；`grad_routing` 是否 FP32；部分和是否为 FP32。

## 症状 → 查卡

| 症状 | 优先探针 | 查卡 |
|---|---|---|
| 进程停住、无 kernel 日志 | 第 2、3 步 | [moe_dist_constraints.md](../constraints/moe_dist_constraints.md) L1.2/L1.6 |
| 单 rank 正常、多 rank 结果不一致 | 第 3、5 步 | [moe_dist_constraints.md](../constraints/moe_dist_constraints.md) L1.7 |
| 接收行数超出缓冲 / 越界写 | 第 4 步 | [moe_dist_constraints.md](../constraints/moe_dist_constraints.md) L1.3 |
| 丢行、重复行、逆映射错 | 第 5 步 | [moe_routing_metadata_constraints.md](../constraints/moe_routing_metadata_constraints.md) L1.1–L1.4 |
| wave 表为空或越界 | 第 5 步 | [moe_routing_metadata_constraints.md](../constraints/moe_routing_metadata_constraints.md) L1.6 |
| 融合 kernel 挂死 | 第 6 步 | [moe_fused_constraints.md](../constraints/moe_fused_constraints.md) L1.2、[ascend_ext_sync_scopes.md](../../apis/ascend_ext_sync_scopes.md) |
| phase 间读到旧数据 | 第 6 步 | [moe_fused_constraints.md](../constraints/moe_fused_constraints.md) L1.4 |
| tile 编译失败 / L0C 溢出 | 第 7 步 | [moe_grouped_gemm_constraints.md](../constraints/moe_grouped_gemm_constraints.md) L1.1–L1.2 |
| 每次 shape 变都重编译 | 第 7 步 | [moe_fused_constraints.md](../constraints/moe_fused_constraints.md) L1.8 |
| launch 数检查失败 | 第 8 步 | [moe_launch_contract.md](../constraints/moe_launch_contract.md) L1.1–L1.3 |
| 梯度偏大/偏小、routing 梯度 dtype 错 | 第 9 步 | [moe_gradient_constraints.md](../constraints/moe_gradient_constraints.md) |
| 融合版本反而更慢 | 第 6、7 步 | 先确认 launch 数是否真为 1，再看 tile 与同步点数量 |

## 验证信号

- **挂死类**：修复后同一用例连续跑多轮（含空 rank、全丢弃、热点路由）均正常退出；
  所有 rank 的日志都到达同一 phase 末尾。
- **算错类**：布局类输出精确相等；数值类逐 rank 通过并 `all_reduce(MIN)` 为真；
  全丢弃/零 dy/未使用专家三条退化用例得到精确 0。
- **性能类**：同协议下 candidate median 不劣于基线；融合路径的 profiler 行数等于契约值；
  同步点数量与 phase 图一致。
- **契约类**：AST 与运行时两项都通过，`precheck.json` 的 `delivery_contract_source` 与
  实际生效值一致。

## 停止条件

- 拓扑与用例不一致（world/EP 组大小对不上）时先修用例，不要改 kernel。
- 容量溢出且 `capacity_factor` 已按任务上界时，先确认路由是否合法，不要盲目放大缓冲。
- 融合路径在目标架构缺少设备侧同步能力时，先退回 host 编排基线并记录限制，不要伪造单 launch。
