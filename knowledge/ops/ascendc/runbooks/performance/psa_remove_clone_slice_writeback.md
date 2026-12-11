---
type: "Runbook"
title: "PSA 去 clone + stack 化 — 消掉拼接侧拷贝开销"
description: golden 为 slice 回写而 clone 全尺寸张量；conv 并不改输入，可对 view 切片直接算、stack 收集结果，precision 保持逐位一致且 kernel 口径 3.05×。
tags: [task.optimization, task.migration, topic.performance.optimization.optimization_overview, topic.compute.composite]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# PSA 去 clone + stack 化 — 消掉拼接侧拷贝开销

## 现象

PSA（多尺度分组 Conv2d（SPC）+ SE + softmax（SPA）的 B 类拼接）在 310P（device 3）上的性能：同一 10 例固定子集、标准脚本 kernel 口径 `geomean 3.050×`（单例 1.131×–5.553×，10/10 ≥1.0×），而实现侧没有任何自研 kernel，只是把 golden 的"clone + 逐组 slice 回写"改成了"对 view 切片直接算 + 一次 stack"。

冻结 golden 的结构（`56_PSA.py`，verbatim）：

```python
        # Step1: SPC module
        # [修复2] view 后加 clone，切断与输入 x 的共享存储，
        # 否则下面的 slice 赋值会原地篡改调用方的输入张量
        SPC_out = x.view(b, S, -1, h, w).clone()  # (b, S, ci, h, w), ci = channel // S
        for idx, conv in enumerate(convs):
            SPC_out[:, idx, :, :, :] = conv(SPC_out[:, idx, :, :, :])
```

这里的 `clone()` 只为给 `SPC_out[:, idx] = ...` 的**原地回写**提供可写缓冲（同时避免篡改调用方输入）；conv 本身并不修改输入。S 次 slice 赋值是纯记账拷贝。

## 适用场景

- 工程形态：B 类小算子拼接迁移（复刻含 in-place slice 赋值的 golden）。
- API 路径：`Tensor.view` 切片、`F.conv2d`、`torch.stack`、`F.adaptive_avg_pool2d`、`F.softmax`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（"clone 仅为回写/防别名"的小算子拼接）。
- 路线优先级：`recommended_fastpath`——对只读切片直接计算 + `stack` 收集；不要保留 golden 的回写式写法。
- 明确不适用/未验证场景：若 golden 的 slice 回写**参与后续语义**（例如多个分支交替读写同一缓冲、或 conv 之间共享被修改的中间状态），不能简单改成 stack；本次迁移会话的 PSA 各 conv 相互独立、只读输入。大 shape（conv 计算占绝对主导）时收益会摊薄。

## 根因

**golden 的 `clone + S 次 slice 回写`是"原地更新"范式的记账开销，不是算法需要。** 具体：

- `SPC_out = x.view(...).clone()`：一次全尺寸拷贝，只为让后面的 `SPC_out[:, idx] = conv(SPC_out[:, idx])` 有独立可写存储（防止原地改调用方输入）；
- S 次 `SPC_out[:, idx] = ...`：每次把一组 conv 输出写回大张量（又是一次全尺寸/分组的拷贝）；
- 后续 SE 分支与加权乘都只**读** `SPC_out`，没有任何地方依赖"原地更新的中间状态"。

改成"对 `x.view(...)[:, i]` 直接做 conv + `torch.stack` 收集"后，语义等价（conv 不改输入、各组独立），但省掉全尺寸 clone 与 S 次回写拷贝。PSA 的 case 都很小（拷贝/启动开销占比高），这部分记账开销在参考侧被放大，成为相对差距的来源之一。

**归因边界**：本次迁移会话在最终实现上一次性测得 3.05×，没有对"去 clone"与"stack 化"分别做隔离测量；因此本卡只声明"该改写组合"的实测结果，不把 3.05× 全部归给某一条改动。

## 解决配方

### before：clone + 逐组 slice 回写（golden 语义）

```python
        SPC_out = x.view(b, S, -1, h, w).clone()  # (b, S, ci, h, w), ci = channel // S
        for idx, conv in enumerate(convs):
            SPC_out[:, idx, :, :, :] = conv(SPC_out[:, idx, :, :, :])

        se_outs = []
        for idx, se in enumerate(se_blocks):
            group = SPC_out[:, idx, :, :, :]          # (b, ci, h, w)
            pooled = F.adaptive_avg_pool2d(group, 1)  # (b, ci, 1, 1)
            se_out = se(pooled)                       # (b, ci, 1, 1)
            se_outs.append(se_out)
        SE_out = torch.stack(se_outs, dim=1)          # (b, S, ci, 1, 1)
        SE_out = SE_out.expand_as(SPC_out)            # (b, S, ci, h, w)
        softmax_out = F.softmax(SE_out, dim=1)        # (b, S, ci, h, w)
        PSA_out = SPC_out * softmax_out               # (b, S, ci, h, w)
        PSA_out = PSA_out.view(b, -1, h, w)           # (b, c, h, w)
        return PSA_out
```

### after：只读切片直接算 + stack（最终实现，verbatim）

```python
        ci = channel // S
        x5 = x.view(b, S, ci, h, w)  # view; the group convs make their own copy

        spc = torch.stack([conv(x5[:, i]) for i, conv in enumerate(convs)], dim=1)  # (b,S,ci,h,w)
        se = torch.stack([blk(F.adaptive_avg_pool2d(spc[:, i], 1))
                          for i, blk in enumerate(se_blocks)], dim=1)              # (b,S,ci,1,1)
        # NOTE: the vendor fp32 softmax is shape-dependent (compact (b,S,ci,1,1)
        # vs expanded (b,S,ci,h,w) differ by ~5.6e-3). Keep the golden's exact
        # shape (expand then softmax) for bit-exactness.
        wts = F.softmax(se.expand_as(spc), dim=1)                                  # (b,S,ci,h,w)
        return (spc * wts).view(b, -1, h, w)
```

关键点：

- **不要**为了"去 clone"顺手把 softmax 改成紧凑张量上做——310P 的 fp32 softmax 形状相关，紧凑 vs 展开差 5.6e-3（见 [precision/vendor_softmax_shape_dependent_rounding](../precision/vendor_softmax_shape_dependent_rounding.md)）；本实现保留了 `expand_as` 后的 softmax。
- `x5[:, i]` 是非连续切片，conv 内部会自己处理；与 golden 的 `SPC_out[:, idx]` 输入值相同。
- SE 模块与 conv 权重 cache 的 seed 规则与 golden 一致（PSA 的 `seed_key=(channel,reduction,S)` 不含 device/dtype，CPU/设备权重天然一致）。

### 验证

- 精度：50/50 PASS、全部 `matched=1.0, maxabs=0`（逐位一致）。
- 性能（同一 10 例固定子集、标准脚本）：`geomean 3.050×`（min 1.131×/max 5.553×，10/10 ≥1.0×）。

## 设计决策

- **为什么去 clone 是安全的**：clone 的语义目的是"给回写一个可写副本、不污染输入"；当我们取消回写（改用 stack）后，conv 的输入就是原始 view，conv 不修改输入，无需副本。
- **为什么保留 `expand_as` + softmax**：精度优先；紧凑 softmax 的优化已被实测否定（见 [precision/vendor_softmax_shape_dependent_rounding](../precision/vendor_softmax_shape_dependent_rounding.md)）。这是"性能优化被精度证据否决"的一个实例。
- **为什么用 stack 而不是预分配 `torch.empty` 再逐组写入**：stack 是一次成形的多输入拷贝，避免 Python 层 S 次 slice 写与随之而来的同步点。
- **为什么不做更激进的融合**：S 组 conv 的 kernel 大小不同（3,5,...,2S+1）、权重不共享，无法批量成一个 conv；SE 的 1×1 conv 已极小。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `56_PSA.py`（冻结 benchmark）
  - `56_PSA/model_new_ascendc.py`（无 clone + stack + expanded softmax）
  - `56_PSA/precision/precision_psa.json` / `.md`
  - `56_PSA/perf/delivery_row.md`、`56_PSA/OPTIMIZATION_STATE.md`

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11，device 3）的 PSA 实现、全量精度与标准 msprof 性能测量。

- 精度：50/50 PASS、全部 `matched=1.0/maxabs=0`（来源平台：310p；证据等级：tool_observed）。
- 性能（同一 10 例固定子集、相对参考拼接路线）：`geomean 3.050×`，单例 1.131×–5.553×，10/10 ≥1.0×（来源平台：310p；证据等级：tool_observed）。
- 同轮 softmax 形状修正后仍保持 3.05×，说明主要收益不依赖紧凑 softmax（来源平台：310p；证据等级：tool_observed）。

## 性能影响

同一算子内部两条路线的相对代价（参照路线 = 冻结 benchmark 的 clone + 切片回写拼接；来源平台：310p；标准脚本 kernel 级 Task_Duration）：只读切片 + stack 路线在 10 例固定子集上 geomean **约 3.05×**。PSA 的 case 很小，收益主要来自消除全尺寸 clone 与 S 次回写拷贝/启动；大 shape 下 conv 计算占比升高，相对收益会摊薄（未验证）。

## 失效边界

- 各分组/分支必须相互独立且只读共享输入；若 golden 的原地更新参与跨分支语义（读写交替、共享可变缓冲），不能直接改 stack。
- 大 shape 下 conv 计算占主导，收益摊薄（本次迁移会话的 case 都较小，**未验证**大 shape 的收益）。
- 3.05× 是"去 clone + stack 化 + 保留展开 softmax"的组合结果，单项贡献**未隔离测量**。
- `platforms` 仅 `[310p]`；其他平台**未验证，推断可迁移**（这是执行顺序/拷贝量优化，与硬件无关，但需各自复测数值）。
- 未决项（优先）：**对"去 clone"与"stack 化"做隔离 A/B**（各只改一项），给出单项贡献，避免把组合收益误归因。

## 坏实践

- 照抄 golden 的"clone 后原地 slice 回写"——clone 与回写在拼接实现里是纯开销。
- 在"去 clone"时顺手把 softmax 改成紧凑形状——实测 5.6e-3 数值偏差（见 [precision/vendor_softmax_shape_dependent_rounding](../precision/vendor_softmax_shape_dependent_rounding.md)）。
- 用 Python 循环逐组写预分配张量——不如一次 `torch.stack`。

## 误诊

- 误诊假设（早期实现文档）："紧凑 softmax 也是可保留的收益项"——实测 fp32 差异 5.6e-3，被精度否决并回退；最终 3.05× 不依赖它（证据等级：tool_observed）。
- 误诊假设："clone 是防篡改输入的必要保护"——clone 的目的是给回写缓冲；取消回写后不再需要（conv 不改输入）（证据等级：tool_observed）。
