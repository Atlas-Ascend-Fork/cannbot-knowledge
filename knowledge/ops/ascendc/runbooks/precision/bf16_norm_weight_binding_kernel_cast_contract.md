---
type: Runbook
title: norm_weight 为 bf16 时 binding 硬拒绝
description: 用例集里有 5 例 norm_weight 是 bf16，binding 只收 fp32 直接抛 RuntimeError；kernel
  增加 dtype 分支在 UB 内 Cast 到 fp32（bf16→fp32 精确）后通过。
tags:
- task.debugging
- topic.precision
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# norm_weight 为 bf16 时 binding 硬拒绝

## 现象

算子 EmbeddingWithInitialLayernormBackward 的全量精度回归分段跑到第 52 例时整段失败（该段 rc=1）：

```
FAILED test_precision.py::test_json_cases - RuntimeError: hidden_states_fp32 / rstd / norm_weight must be float32 (contract)
1 failed, 5 deselected
```

日志前一行是 `[json] 52/57`，说明前 51 例已过。按例清点输入 dtype 组合，发现用例集里有两类：

```
52 cases: ['bfloat16', 'int64', 'float32', 'float32', 'float32']
 5 cases: ['bfloat16', 'int64', 'float32', 'float32', 'bfloat16']   <-- norm_weight 是 bf16
```

binding 的契约检查把三者写死为 fp32：

```cpp
TORCH_CHECK(hidden_states_fp32.scalar_type() == at::kFloat &&
            rstd.scalar_type() == at::kFloat && norm_weight.scalar_type() == at::kFloat,
            "hidden_states_fp32 / rstd / norm_weight must be float32 (contract)");
```

## 适用场景

- 工程形态：torch-extension raw-launch binding + AscendC kernel；输入 dtype 由参考实现的算子语义（而非"看起来应该一致"）决定。
- 平台：310B（Ascend310B1，dav-m300 / DAV_3002），CANN 8.5.1。
- 粒度：host 契约检查 + kernel 内 dtype 分支（UB 内 Cast）；适用于 layernorm/rmsnorm 权重这类"参考实现会 `.to(float32)` 再算"的输入。
- 路线优先级：`recommended_fastpath` = 接受参考实现允许的 dtype 集合，在 kernel 内一次性 Cast 到 fp32（bf16→fp32 精确）；`safety_fallback` = host 侧 `.to(fp32)` 再传（多一次 D2D/拷贝，占用额外设备内存）；`banned` = 收紧契约让用例改 dtype（等于改测试而不是修算子）。
- 不适用：若该输入在参考实现里参与的是低精度运算（没有提升到 fp32），则不应在 kernel 里无条件提升。

## 根因

host 契约检查把 `norm_weight` 过度收紧为"必须 fp32"，而参考实现对它做了显式 `float()` 提升，用例集中确实存在 bf16 权重；bf16 不在允许集合里时 binding 在进入 kernel 前就抛 RuntimeError。

推导：参考链是 `grad_hidden = grad_out_f32 * norm_weight.float() * rstd`，即权重先提升到 fp32；bf16→fp32 是位型精确扩展（无舍入），所以 kernel 完全可以先读 bf16、在 UB 里 `Cast(CAST_NONE)` 成 fp32 再参与乘加，结果与"先 `.to(float32)` 再传"逐位一致。把 dtype 判断放宽到 fp32|bf16 并加一条 kernel 分支即可，不改任何算术路径。

## 解决配方

修复前（binding 只收 fp32；kernel 只有一个 fp32 权重视图）：

```cpp
TORCH_CHECK(hidden_states_fp32.scalar_type() == at::kFloat &&
            rstd.scalar_type() == at::kFloat && norm_weight.scalar_type() == at::kFloat,
            "hidden_states_fp32 / rstd / norm_weight must be float32 (contract)");
...
nwG_.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(nw), H_);
```

修复后（binding 接受 fp32|bf16 并下发 dtype 标志；kernel 按标志加载 + UB 内 Cast）：

```cpp
TORCH_CHECK(hidden_states_fp32.scalar_type() == at::kFloat &&
            rstd.scalar_type() == at::kFloat &&
            (norm_weight.scalar_type() == at::kFloat ||
             norm_weight.scalar_type() == at::kBFloat16),
            "norm_weight must be float32 or bfloat16");
...
nwG_.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(nw), H_);
nw16G_.SetGlobalBuffer(reinterpret_cast<__gm__ bfloat16_t*>(nw), H_);
...
LocalTensor<bfloat16_t> nw16 = b_nw16_.Get<bfloat16_t>();
if (nwDtype_ == 0u) {
    DataCopy(nwL, nwG_[off_], cnt_);
} else {
    DataCopy(nw16, nw16G_[off_], cnt_);
}
SetFlag<HardEvent::MTE2_S>(0);
...
SetFlag<HardEvent::MTE2_V>(0);
WaitFlag<HardEvent::MTE2_V>(0);
if (nwDtype_ != 0u) {
    // contract: ref does norm_weight.to(float32) -- bf16->fp32 is exact
    Cast(nwL, nw16, RoundMode::CAST_NONE, cnt_);
    PipeBarrier<PIPE_V>();
}
Duplicate(acc, 0.0f, static_cast<int32_t>(cnt_));
```

（`Init` 增加 `uint32_t nwDtype` 形参，kernel 入口透传，成员 `nwDtype_` 默认 0 = fp32。）

## 设计决策

- 用 kernel 内分支而不是 host `.to(fp32)`：host 转换要多一块设备内存 + 一次 D2D，在本算子"输出已占数百 MB、宿主 shmem 紧张"的情况下代价明确。
- bf16 分支复用同一块 `nwL`（fp32）目标：两条路径之后的算术完全相同，避免两套代码发散。
- 契约检查只放宽 `norm_weight`；`hidden_states_fp32`/`rstd` 仍保持 fp32（用例集中它们恒为 fp32，且参考实现提升后才参与运算）。
- 用整型 `nwDtype` 标志而不是两个 kernel 实体：保持单 kernel 二进制、单 aclrtlaunch。

## 系统信息

- 平台 310B / Ascend310B1 / dav-m300，CANN 8.5.1；kernel 内 `Cast`/`PipeBarrier` 来自 CANN 8.5.1。
- 契约常量：norm_weight 为一维 [H]，H 为 16 的倍数；用例集中 5 例为 bf16。
- 设备锁内分段跑 pytest（≤6 例/进程，逐例 `empty_cache`）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复前：第 52 例抛 `RuntimeError: hidden_states_fp32 / rstd / norm_weight must be float32 (contract)`，该段 rc=1。来源平台：310b；证据等级：tool_observed
- 修复后：同一段 `chunk 48-54 rc=0`，包含原第 52 例在内的后段全部通过；新二进制上复跑 chunk 0-6 回归也 rc=0。来源平台：310b；证据等级：tool_observed
- 合并全量回归 75/75 PASS（57 JSON 无 SKIPPED + 18 补充），最低 matched_ratio 仍 ~0.99999 量级。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：**未单独验证"bf16 权重路径"与"fp32 权重路径"在极端幅值输入上的逐位一致性**（仅有全量用例整体通过的证据）。
- 若参考实现某天不再对权重做 fp32 提升（例如直接在 bf16 上乘），本 kernel 的"先 Cast 再算"就不再等价。
- 只放宽了 `norm_weight`；若用例集未来把 `rstd`/`hidden` 改成 bf16，需要另行设计（会引入非精确的 bf16 输入语义）。
- `Cast(CAST_NONE)` 的 bf16→fp32 精确性依赖硬件 cast 语义；换成 fp16 时同样精确，但换回 bf16 以外的低精度（如 fp8）需重估。

## 坏实践

- 一开始把输入 dtype 按"参考输入的典型值"写死成 fp32，且在报告里写成"契约"，而契约实际来自参考实现的提升语义——应先用例集清点 dtype。
- 前 51 例通过后就把"精度全绿"当成结论；直到跑到第 52 例才暴露，说明分段边界恰好把问题推后了。

## 误诊

- 曾怀疑是第 52 例的 shape/边界导致越界；实际是 dtype 契约，与 shape 无关。

