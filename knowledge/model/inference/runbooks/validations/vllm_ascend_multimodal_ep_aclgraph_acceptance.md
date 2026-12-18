---
type: Runbook
title: vLLM Ascend 多模态、EP 与 ACLGraph 分阶段验收
description: 依次验证文本、图文请求、ACLGraph 回放和长输入容量，区分 TP/EP 下的理论与实测长度，并逐项报告 MTP、FlashComm1
  和多模态证据。
tags:
- task.testing
- topic.multimodal
- topic.graph_execution
- topic.parallelism
- topic.model_serving
status: stable
sources:
- resource: https://github.com/vllm-project/vllm-ascend/blob/ceac1a2bdff3139ca8fbd1a60b3a9befd68cadf2/.agents/skills/vllm-ascend-model-adapter/references/multimodal-ep-aclgraph-lessons.md
  role: primary
created_at: '2026-11-27T07:03:16Z'
updated_at: '2026-11-30T02:40:17Z'
platforms:
- agnostic
aliases:
- Multimodal EP ACLGraph Lessons
scope:
  schema: model.inference.v1
  any_of:
  - all_of:
      framework:
      - vllm
---

# vLLM Ascend 多模态、EP 与 ACLGraph 分阶段验收

## 适用场景

用于 vLLM Ascend 视觉语言模型在昇腾 NPU 上的接入验收。根据目标设备、框架版本、完整权重和 TP/EP 拓扑确定要测的功能。逐项核对设备与软件栈的支持情况，并用目标配置和实际请求验证。若使用 dummy 权重或临时减小 `num_hidden_layers` 加速检查，记录当时的配置和结果，并在最终验收前恢复真实权重与完整层数。减少语言模型层数后仍需验证保留的 ViT 路径。

## 从单请求到容量验收

| 顺序 | 操作 | 通过信号 |
| --- | --- | --- |
| 1 | 检查 `GET /v1/models`，向 `/v1/chat/completions` 发送一条固定文本请求 | 返回预期的服务模型，文本请求成功且输出有效 |
| 2 | 发送一条固定文本加图像请求 | 图文请求成功并返回有效输出，保存媒体输入和响应以便复验 |
| 3 | 在目标配置中启用 ACLGraph，重跑已通过的最小请求 | 请求执行过程中出现 `Replaying aclgraph` 等实际回放证据 |
| 4 | 在任务选定的条件下运行容量基线 | 保存长输入长度、序列数限制、请求结果和首错。可从 `max-model-len=128k`、`max-num-seqs=16` 候选起测 |
| 5 | 基线通过后按目标扩展负载 | 需要更高并发时分别验证 32 或 64 等候选序列数，记录失败条件和可用上限 |

遇到就绪后首请求崩溃，转[首请求分诊](../runtime/vllm_ascend_first_request_false_ready.md)。EP 与 ACLGraph 同开时，编译预热、图捕获和多模态编码器 profiling 都可能拉长启动。根据日志进度、首个硬错误和任务给定的超时判断，再用 eager 对照隔离图路径。

## 按功能分别填写证据

- **ACLGraph**：记录配置和实际请求的回放信号。文本回放与图文回放分别记录。
- **多模态**：记录输入媒体、处理器配置以及实际图文响应。
- **EP 与 FlashComm1**：在此接入验收清单中针对 MoE 模型，记录实际并行配置和对应的执行证据。非 MoE 标为不适用。
- **MTP**：核对模型配置与权重索引是否同时提供所需参数，再记录目标环境是否实际启用和验证。

结果区分「支持且已验证」「框架当前版本不支持」「checkpoint 缺少配置或权重」「不适用」。对尝试失败或证据不足的功能，保留日志并单独标为失败或待验证，避免把缺少实测写成框架限制。

## 容量报告与部署默认

分别记录模型配置的 `max_position_embeddings` 和当前硬件、完整权重、TP/EP 及执行模式下实际启动并服务通过的最大长度。把已测输入长度、并发限制、回放证据与失败配置一起保存。128k 与 16、32、64 都是候选验收点，结论以实际通过的配置为准。

当部署要求 EP 加 ACLGraph，且这套组合已用目标配置和真实请求验收时，把通过的组合写入部署默认。将 eager 结果及其配置记录为故障隔离路径。
