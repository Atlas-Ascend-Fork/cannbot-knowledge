---
type: Runbook
title: 固定偏移 softmax 下 zero-pad 车道须掩码
description: 非对齐 Sk 用零填充到 32B 行边界时，固定偏移 softmax 会把 pad 车道算成 exp(-30) 而非 0；必须用 1/0
  lane mask 把 pad 车道逐出分母。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 固定偏移 softmax 下 zero-pad 车道须掩码

## 现象
15_AttentionSoftmaxWithSoftcappingAndDropout 的最后一维 Sk 在 JSON 用例里并不都是 32B 对齐（fp32 出现 28、14、1；fp16 出现 8；bf16 出现 56）。host 侧把每行零填充到 32B 元素边界（fp32 为 8 元素、fp16/bf16 为 16 元素）后才交给 kernel；kernel 采用固定偏移 softmax：

```
z = 30*(tanh(x/30) - 1) = -60/(exp(2*clip(x/30))+1)
out = exp(z) / sum(exp(z))
```

其中 `clip(t) = clamp(t, -8.8, 8.8)`（Mins/Maxs 防 `exp` 溢出；|t|≤8.8 时与恒等式一致，外侧 tanh 已饱和）。

如果 kernel 把补出来的 0 当作普通输入，`x=0 → t=0 → e=1 → z=-30 → exp(z)=9.4e-14`，这个值不是 0；而极端行（例如全 -100，`z≈-60`，真实 `exp(z)≈8.8e-27`）的 pad 项 `9.4e-14` 会比所有真实项大 13 个数量级，直接污染分母。现象是极端行输出被压平、row_sum 明显偏离 1。

## 适用场景
- 触发条件：softmax 的最后一维在 host 端被零填充到对齐边界，且 kernel 用“常量偏移”做 softmax（不是先减 row-max）。
- 工程形态：AscendC kernel 的级联归约（level-1 + level-2）需要每行结构一致，不能像单次 `ReduceSum(..., cols_real)` 那样只按真实长度归约。
- 已验证平台：310B / dav-m300 / DAV_3002 + CANN 8.5.1。
- 粒度：整 chunk 行块。
- 路线优先级：`safety_fallback`——只要存在非对齐 Sk 就必须加 mask；若能把 padding 放进 kernel 内且所有归约都按 `cols_real` 截断，可不加 mask。
- 不适用：Sk 本身 32B 对齐、无补零；或使用 row-max 平移（pad 0 会被减成 -max，仍非零，同样有风险，见失效边界）。

## 根因
固定偏移 softmax 的平移量是常量 30，而不是每行的最大值，因此“输入 0”并不映射到 `exp=0`，而是映射到 `z=-30、exp(-30)≈9.4e-14`；对于真实 logits 全部接近 -30 的行，真实 exp 项约 `e^-60`，pad 项反而大 13 个数量级，分母被 pad 支配。根因是“对齐补零”与“固定偏移”组合后，pad 车道贡献了非零且相对极大的权重；必须在 `exp` 之后、归约之前用每行 1/0 mask 把 pad 车道乘成精确 0。

## 解决配方
padding 与 mask 的配合（修改后的 binding + 修改后的 kernel）：

```cpp
// host：非对齐 Sk 单条 constant_pad_nd 补 0 到 cols_i=round_up(Sk, 32B/elem)
x_run = at::constant_pad_nd(x.reshape({rows, sk}), {0, cols_i - sk});
// kernel 收到 cols(对齐后) 与 cols_real(真实 Sk)
```

```cpp
// kernel：预建 per-row 1/0 mask，[0,cols_real)=1，[cols_real,cols)=0
if (has_mask_) {                       // has_mask_ = (cols_real_ < cols_)
    LocalTensor<float> mask = mask_buf_.Get<float>();
    Duplicate(mask, 0.0f, chunk_ * cols_);
    for (uint32_t j = 0; j < chunk_; ++j) {
        Duplicate(mask[j * cols_], 1.0f, cols_real_);
    }
}
// 在 exp 之后、归约之前：
if (has_mask_) {
    LocalTensor<float> mask = mask_buf_.Get<float>();
    Mul(exp, exp, mask, total);        // pad 车道精确 0
}
```

## 设计决策
- 把 mask 建成“常量 0 + 逐行前 cols_real 置 1”的整 chunk 张量，避免在归约内做 per-row 条件分支。
- `exp` 值乘 0 得到精确 0，level-1/level-2 归约对 0 求和不会改变结果。
- mask 在 chunk 级只建一次（256KB UB 预算内）；`has_mask_=false` 时不分配、不乘，零开销。
- host 侧用单条 `at::constant_pad_nd` 替代 `zeros + strided copy_`（少一条 device op）。

## 系统信息
- 平台：Ascend310B1（dav-m300 / DAV_3002）。
- 工具链：CANN 8.5.1，torch_npu 2.9.0，aarch64。
- 验证脚本：`evidence/prevalidate.py`（小规模逐元素 NPU vs CPU，含 padded/all -100 用例）。
- 全量用例：50 JSON + 21 边界 + 9 subnormal + 2 特殊值 + 3 确定性 = 85。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- padded fp32 小行宽（非 2 的幂列宽）两组：`max_abs` 分别 3.28e-07 与 4.17e-07，`row_sum0` 分别 0.99999994 与 0.99999988。来源平台：310b；证据等级：tool_observed。
- padded bf16 小 batch 多行组：`max_abs=0.0, row_sum0=1.00023651`；padded fp16 小行宽组：`max_abs=0.0`。来源平台：310b；证据等级：tool_observed。
- 极端行 `all -100` fp32/fp16：`row_sum=1.0, max_abs=0.0`。来源平台：310b；证据等级：tool_observed。
- 全量 pytest：`85 passed`。来源平台：310b；证据等级：tool_observed。

## 失效边界
- 若改用“减 row-max”，零 pad 会被减成 `-max`，`exp(-max)` 同样非零；mask 或按真实长度截断仍是必须的，不能因为“已减 max”而省略。
- mask 只覆盖 host 补出的车道；若 kernel 内部还有额外的 stride 填充（PATH_C 的 512-stride），需要用 `cols_real` 之外的零初始化保证尾部为 0（本实现另有一次 `Duplicate(pad,0,...)`）。
- 若 `cols_real == cols`（已对齐），`has_mask_=false`，本卡不触发。
- 未决项：reproduce and trace the exact exp-domain contribution on a row whose real logits straddle -30（当前只有全 -100 的极端行证据）。

## 坏实践
- 认为“补 0 对 softmax 无影响”——那是减 row-max 且 pad=0 恰好等于 max 附近的特例，固定偏移下不成立。
- 只在最终输出上裁掉 pad，而不在归约前把 pad 权重清零。

## 误诊
（无）

