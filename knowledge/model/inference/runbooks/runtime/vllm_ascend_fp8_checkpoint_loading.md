---
type: Runbook
title: vLLM Ascend FP8 权重加载排障：BF16 回退与 KV 头复制
description: 分离 dummy 与真实权重加载故障，核对 FP8 weight 和 weight_scale_inv 配对、KV 头复制下的 TP norm
  分片，并复验 BF16 回退和 ACLGraph。
tags:
- task.debugging
- task.testing
- topic.precision
- topic.parallelism
- topic.graph_execution
status: stable
sources:
- resource: https://github.com/vllm-project/vllm-ascend/blob/ceac1a2bdff3139ca8fbd1a60b3a9befd68cadf2/.agents/skills/vllm-ascend-model-adapter/references/fp8-on-npu-lessons.md
  role: primary
created_at: '2026-11-27T07:03:15Z'
updated_at: '2026-11-30T02:40:17Z'
platforms:
- agnostic
aliases:
- FP8-on-NPU Lessons
scope:
  schema: model.inference.v1
  any_of:
  - all_of:
      framework:
      - vllm
---

# vLLM Ascend FP8 权重加载排障：BF16 回退与 KV 头复制

## 适用场景

在昇腾 NPU 上用 vLLM Ascend 加载 FP8 checkpoint 时，如果出现 `fp8 quantization is currently not supported in npu`、真实分片漏键，或 TP 拓扑下 Q/K norm 形状失配，按下列步骤定位。A2/A3 的适配笔记记录过上述 FP8 执行报错。判断目标设备能否运行该路径时，核对实际软硬件版本、层方法和量化格式，可参照[原生 FP8 执行规则](../../optimizations/rules/vllm_ascend_native_fp8_execution.md)中适用于当前后端的条目。

## 先分离架构与权重问题

1. 使用 `--load-format dummy` 检查模型构造、加载入口和最小请求路径，记录启动和首个失败点。
2. 用完整真实权重重复启动。检查权重名称重映射、实际读取到的 shard 和 FP8 缩放张量。漏键和真实张量的形状分片问题可能在这一步才出现。
3. 若当前 FP8 执行路径不可用，并且该模型和加载器支持 BF16 回退，可选择加载期 FP8 → BF16 路径。按 checkpoint 格式把每个量化 `*.weight` 与对应的 `*.weight_scale_inv` 配对并反量化，核对双方映射和形状。缺少权重、缺少 scale 或配对无法解释时中止加载并报告具体键。
4. `GET /v1/models` 可访问后，发起固定文本请求。若交付包含视觉语言功能，再发起一条固定图文请求。遇到服务就绪但业务请求失败，参照[首请求分诊](vllm_ascend_first_request_false_ready.md)。

## TP 超过 KV 头数时的检查

若 `tp_size > num_key_value_heads`，并出现 `128 vs 64` 一类维度冲突，先核对各 rank 的 KV 头复制关系，再对照 Q/K norm 参数、目标张量形状及 loader 的分片方式。复制的 KV 头应使用与本地布局对应的 norm 加载路径。分别测试常规 TP 拓扑和触发复制的拓扑，确认实际的头数和 head dimension 与分片假设一致。

## ACLGraph 复验

真实权重在 eager 中通过而图模式失败时，从已知稳定的小 capture 形状开始。目标设备和 HCCL 版本支持时，可将 `HCCL_OP_EXPANSION_MODE=AIV` 作为通信展开对照项。每次只调整一项配置，并保留相同请求的成功或首错记录。`--enforce-eager` 用于临时隔离，目标图模式的验收见[多模态、EP 与 ACLGraph 分阶段验收](../validations/vllm_ascend_multimodal_ep_aclgraph_acceptance.md)。

验收记录分开列 dummy 检查与真实权重检查。只有完整真实权重的加载和约定请求实际通过，才能记录相应功能通过。这里整理的是排障步骤，具体版本、模型与拓扑需要用目标环境复验。
