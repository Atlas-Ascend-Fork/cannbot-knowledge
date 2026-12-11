---
type: "Runbook"
title: "310P softmax 形状相关舍入 — 保持 golden 形状"
description: vendor fp32 softmax 的舍入依赖输入形状：紧凑 (b,S,ci,1,1) 与 expand 后 (b,S,ci,h,w) 差 5.6e-3；合并广播/去广播的优化会改变数值。
tags: [task.debugging, task.migration, topic.precision, topic.compute.reduction]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 310P softmax 形状相关舍入 — 保持 golden 形状

## 现象

PSA（多尺度 Conv2d 分组 + SE 模块 + softmax 的拼接实现）在 310P（device 3）上首轮精度测试，前 3 个 case 全部失败：

```
case  0 S=8 red=4 FAIL matched=0.0145 maxabs=2.413e-02 MERE=7.095e-03 viol=34671
case  1 S=4 red=4 FAIL matched=0.0078 ...
case  2 S=4 red=4 FAIL matched=0.0275 ...
```

全部 fp32、失败程度接近（matched 0.008–0.028），像是某条分支的系统性数值差异。逐级对比（同一组权重）显示：

```
SPC maxdiff 0.0
SE maxdiff 0.0
softmax maxdiff 0.005563788115978241
compact-vs-expanded softmax maxdiff 0.005563788115978241
```

即分组卷积与 SE 模块的输出都逐位一致，**只有 softmax 一步不同**：把同一组 S 值在紧凑张量 `(b,S,ci,1,1)` 上做 softmax，与先 `expand_as(spc)` 成 `(b,S,ci,h,w)` 再做 softmax，结果相差 **5.56e-3**——是 fp32 相对门（2^-13 ≈ 1.2e-4）的 45 倍。

候选实现当时为了省一次全尺寸物化，在紧凑张量上做 softmax 再广播相乘；冻结 golden 则是 `expand_as(SPC_out)` 之后对展开张量做 softmax。

## 适用场景

- 工程形态：B 类小算子拼接迁移（复刻 golden 的广播/归约顺序）。
- API 路径：`torch.nn.functional.softmax`（fp32）、`Tensor.expand_as`、`F.adaptive_avg_pool2d`、分组 `F.conv2d`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`platform_wide`（vendor 归约算子的形状相关 kernel 选择）。
- 路线优先级：`recommended_fastpath`——**按 golden 原张量形状**做 softmax（`expand` 后再 softmax），不要为省物化改形状。
- 明确不适用/未验证场景：本次迁移会话 只在 PSA 的 S 维 softmax 上实测；其他归约算子（sum/max/logsumexp）是否同样形状相关**未验证，推断可迁移**（同族 vendor 实现可能同样按 shape 选 kernel）。

## 根因

**vendor fp32 softmax 的数值结果依赖输入张量的形状。** 对同一组数值：

- 紧凑形状 `(b,S,ci,1,1)`：每个 (b,ci) 只有 S 个元素参与 softmax，kernel 走小 shape 的向量化/归约路径；
- 展开形状 `(b,S,ci,h,w)`：每个 (b,ci,h,w) 位置有 S 个元素，但总元素数放大 h·w 倍，kernel 选择不同的向量化宽度/归约算法。

两条路径的指数/求和/除法实现不同，产生 ~5.6e-3 的舍入差——**数学上等价（每个 (h,w) 位置的 S 值相同、softmax 结果应相同），数值上不等价**。这不是数据损坏（对比 [precision/vendor_fp16_unfold_large_shape_corruption](vendor_fp16_unfold_large_shape_corruption.md) 的 fp16 unfold 损坏），但足以让 fp32 精度门失败。

## 解决配方

### before：紧凑张量上 softmax（省一次 expand 物化）

```python
        spc = torch.stack([conv(x5[:, i]) for i, conv in enumerate(convs)], dim=1)  # (b,S,ci,h,w)
        se = torch.stack([blk(F.adaptive_avg_pool2d(spc[:, i], 1))
                          for i, blk in enumerate(se_blocks)], dim=1)              # (b,S,ci,1,1)
        wts = F.softmax(se, dim=1)                                                 # (b,S,ci,1,1)
        return (spc * wts).view(b, -1, h, w)
```

### after：复现 golden 的展开形状（expand 后 softmax）

```python
        spc = torch.stack([conv(x5[:, i]) for i, conv in enumerate(convs)], dim=1)  # (b,S,ci,h,w)
        se = torch.stack([blk(F.adaptive_avg_pool2d(spc[:, i], 1))
                          for i, blk in enumerate(se_blocks)], dim=1)              # (b,S,ci,1,1)
        # NOTE: the vendor fp32 softmax is shape-dependent (compact (b,S,ci,1,1)
        # vs expanded (b,S,ci,h,w) differ by ~5.6e-3). Keep the golden's exact
        # shape (expand then softmax) for bit-exactness.
        wts = F.softmax(se.expand_as(spc), dim=1)                                  # (b,S,ci,h,w)
        return (spc * wts).view(b, -1, h, w)
```

### 验证

修复后 PSA 首 case `final maxdiff 0.0`，全量 50 例 `matched=1.0000, maxabs=0`。

## 设计决策

- **为什么放弃"紧凑 softmax"这个优化**：它只省一次 `(b,S,ci,h,w)` 的 expand 物化（PSA 的 case 都很小，拷贝/启动占主导），却引入 5.6e-3 的数值偏差；精度门优先。回退后整算子仍有 3.05× 性能（clone 去除与 stack 化的收益仍在）。
- **为什么不"两种形状都算、取平均/对齐"**：参考语义是展开形状，直接复现即可；任何混合都可能引入新的偏差。
- **为什么把这条当作平台知识而不是实现失误**：同一公式、同一输入，仅改变形状就产生 45 倍于 fp32 门的差异，属于 vendor 算子行为；下一个在 310P 上做"softmax 前后广播/去广播"优化的人都会踩。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `56_PSA.py`（冻结 benchmark：`expand_as` 后 softmax）
  - `56_PSA/model_new_ascendc.py`（修复后的 softmax 形状）
  - `56_PSA/precision/debug_psa.py`（SPC/SE/softmax 逐级对拍）
  - `56_PSA/precision/precision_psa.json` / `.md`

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11，device 3）的 PSA 精度调试与全量精度运行。

- 失败签名：case 0/1/2 `matched=0.0078–0.0275`、`maxabs≈0.024`、`MERE≈7e-3`（来源平台：310p；证据等级：tool_observed）。
- 逐级对拍：`SPC maxdiff 0.0`、`SE maxdiff 0.0`、`compact-vs-expanded softmax maxdiff 0.005563788115978241`；同一 golden 路径重复 softmax `maxdiff=0.0`（来源平台：310p；证据等级：tool_observed）。
- 修复后：首 case `final maxdiff 0.0`；全量 50/50 PASS、全部 `matched=1.0/maxabs=0`（来源平台：310p；证据等级：tool_observed）。
- 同轮性能：kernel 口径 geomean 3.050×（10 例固定子集，min 1.131×），说明回退 softmax 形状后仍保留主要收益（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 PSA 的 `(b,S,ci,1,1)` vs `(b,S,ci,h,w)` softmax 上实测；其他形状对（如 1D vs 2D、不同 h·w 比例）**未验证，推断可迁移**。
- 其他归约算子（sum/max/logsumexp/mean）是否同机制**未验证**；改动其输入形状的优化同样应先做两形状对拍。
- 与 [precision/vendor_fp16_unfold_large_shape_corruption](vendor_fp16_unfold_large_shape_corruption.md) 的 fp16 unfold 损坏不同：本问题是舍入级（5.6e-3），不会产生完全错误的数据；但同样会因为"参考与实现同形状"而被掩盖。
- 未决项（优先）：**枚举 vendor softmax 的形状敏感边界**（哪些形状会切换到不同 kernel/算法、差异量级），给出一张可查表，避免每次优化都靠对拍发现。

## 坏实践

- "softmax 前后广播/去广播是数学等价变换，可以随便合并"——在 310P 上数值不等价。
- 用展开形状的结果去"验证"紧凑形状（或反之）时，只在同一形状内自洽，不做两形状对拍。
- 看到分组卷积 + SE 的失败先怀疑 conv/slice 路径，而不先逐级对拍。

## 误诊

- 误诊假设："分组 conv 在 `x.view(...)[:, i]` 的非连续切片上结果不同"——逐级对拍显示 `SPC maxdiff 0.0`、`SE maxdiff 0.0`，与 conv 路径无关（证据等级：tool_observed）。
- 误诊假设："softmax 的差异来自 expand 后重复元素的相对误差累积"——同一 golden 路径重复计算 `maxdiff=0.0`，且紧凑与展开的差异是确定性的 5.56e-3，属于 kernel 算法差异（证据等级：tool_observed）。
