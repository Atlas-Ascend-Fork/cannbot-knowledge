---
type: Runbook
title: 非对齐 H 回退先 narrow 导致越界写
description: 非对齐 H 的 host 回退在 kernel 启动前就 narrow+contiguous 物化 rows×H 输出缓冲，而 kernel
  按 rows×cols_pad 写，造成越界写；应先在完整 padded 缓冲上启动、返回前再 narrow。
tags:
- task.debugging
- topic.precision
- topic.memory
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# 非对齐 H 回退先 narrow 导致越界写

## 现象

18_FusedAddRmsnorm 的 raw-launch host binding 对“行宽 H 不是 32B 对齐”的输入走列填充（pad 到 32B 整数倍）回退路径。全量 pytest 中两个非对齐用例失败：

```
test_precision.py::test_extra[unaligned-2x257-float32] FAILED            [ 30%]
test_precision.py::test_extra[unaligned-3x205-bfloat16] FAILED           [ 32%]
```

对齐 H 的全部用例通过；失败集中在走填充回退的用例。最初怀疑是 cast/精度问题，实际是 host 侧缓冲尺寸错误。

## 适用场景

- 工程形态：torch 扩展 raw-launch（C++ host binding + `aclrtlaunch_<sym>`），kernel 按 32B 对齐的 tile 宽度搬运。
- 触发条件：H 不满足 32B 对齐（fp32 为 8 元素、fp16/bf16 为 16 元素的倍数），host 需 pad 到 `cols_pad` 后启动。
- 路线优先级：`recommended_fastpath`（分配完整 padded 输出 → 启动 kernel → 返回时再 narrow+contiguous）。
- 不适用：H 天然 32B 对齐的直接路径（直接 `at::empty(hidden.sizes())`）。

## 根因

非对齐 H 回退路径在 kernel 启动前就执行了 `at::empty({rows, cols_pad}).narrow(1,0,H).contiguous()`：`.contiguous()` 立即把 view 物化成一个 `rows×H` 的新连续缓冲并返回其 `data_ptr`，而 kernel 按 `rows×cols_pad` 个元素写入，于是越过缓冲末尾形成堆越界写（同一路径下 `weight` 又用了二维 pad helper 生成 `[H, cols]` 而非 `[cols]`）。越界量小于对齐余量时可能“数值上碰巧通过”，更大时触发失败。

## 解决配方

修复前（启动前 narrow 物化，缓冲区小于 kernel 写入宽度）：

```cpp
const int64_t cols = ((cols_i + align_elems - 1) / align_elems) * align_elems;
auto pad = [&](const at::Tensor& t, int64_t trailing) {
    at::Tensor p = at::zeros({t.size(0), cols}, t.options());
    p.narrow(1, 0, trailing).copy_(t);
    return p;
};
h_run = pad(hidden, cols_i);
r_run = pad(residual, cols_i);
w_run = pad(weight, cols_i);              // weight 是 1-D，这里生成的是 [H, cols]
y_out = at::empty({rows_i, cols}, hidden.options())
            .narrow(1, 0, cols_i).contiguous();   // <-- 启动前就物化成 rows×H
```

修复后（完整 padded 缓冲跨 launch 存活，返回时再 narrow；weight 按 1-D pad）：

```cpp
const uint32_t cols = ((cols_i + align_elems - 1) / align_elems) * align_elems;
auto pad2d = [&](const at::Tensor& t) {
    at::Tensor p = at::zeros({t.size(0), static_cast<int64_t>(cols)}, t.options());
    p.narrow(1, 0, cols_i).copy_(t);
    return p;
};
h_run = pad2d(hidden);
r_run = pad2d(residual);
w_run = at::zeros({static_cast<int64_t>(cols)}, weight.options());  // 1-D [cols]
w_run.narrow(0, 0, cols_i).copy_(weight);
y_out = at::empty({rows_i, static_cast<int64_t>(cols)}, hidden.options());  // 完整 padded
// ... launch(block_dim, stream, ..., rows, cols, cols_real_f, eps_f); ...
if (cols != static_cast<uint32_t>(cols_i)) {
    return y_out.narrow(1, 0, cols_i).contiguous();   // <-- 启动之后再 narrow
}
return y_out;
```

## 设计决策

- 把“完整 padded 输出”作为生命周期跨越 launch 的唯一输出缓冲；narrow/contiguous 只发生在 kernel 完成后的返回点。
- weight 是 1-D `[H]`，必须单独按 `[cols]` 填充；不能复用 2-D 的 pad helper。
- padding 列填 0，对 `sum(x^2)` 无贡献；均值仍除以真实 `cols_real`，语义不变。

## 系统信息

- 平台：Ascend310B1（dav-m300 / DAV_3002），单设备 npu:0；CANN 8.5.1。
- 运行时：torch 2.9.0+cpu / torch_npu 2.9.0；pytest 由 `/home/.../l2/pylibs` 提供。
- 形态：raw-launch torch 扩展，host 负责 pad/分配/launch。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 失败用例：两个非对齐行宽用例（fp32 与 bf16 各一）FAILED（对齐 H 的用例全过）。来源平台：310b；证据等级：tool_observed。
- 同一修复前，一个非对齐 fp16 用例在数值上通过（越界仅约 4 个元素），说明“数值通过”不能排除越界。来源平台：310b；证据等级：tool_observed。
- 修复后全量：`79 passed, 0 failed`（含 3 个非对齐回退用例）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 越界的具体字节数/是否踩坏相邻分配未实测；不同 shape 的越界余量不同，不能据“某用例通过”推断安全。
- 仅验证 fp32/fp16/bf16 三 dtype 与已覆盖的 H；未对超大 H 或极端小 H 做专门越界探测。
- 该 host 回退路径与 kernel 的 32B 对齐假设强绑定；若 kernel tile 宽度策略变化需同步复核。

## 坏实践

- 在 launch 之前对输出做 narrow+contiguous，导致传给 kernel 的缓冲尺寸与 kernel 写入宽度不一致。
- 用“数值是否通过”判断是否存在越界写；越界量小于对齐余量时数值可能仍然正确。
- weight 用二维 pad helper 处理 1-D 输入。

## 误诊

- 初期把非对齐用例失败归因于 cast/精度（fp32/bf16 舍入），实际是 host 输出缓冲越界写；对齐用例不受影响这一点是区分两类原因的关键信号。

