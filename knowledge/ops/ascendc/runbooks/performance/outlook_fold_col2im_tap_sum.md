---
type: "Runbook"
title: "F.fold(Col2im) 占 79% — k² 次切片累加替代"
description: 310P 上 vendor Col2im 在重叠 fold 上极慢（kernel 级占 79%）；改成 k² 次 strided 切片累加后与 vendor fold 逐位一致，kernel 2.6×、整算子 1.06×→2.01×。
tags: [task.optimization, task.migration, topic.performance.analysis, topic.performance.optimization.optimization_overview, topic.data_movement.layout_transform]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# F.fold(Col2im) 占 79% — k² 次切片累加替代

## 现象

OutlookAttention 的 B 类拼接实现（310P，device 3）首版性能只有 `geomean 1.057×`（10 例固定子集，min 1.0008×/max 1.1315×）——贴着噪声带（±3%），几乎与参考拼接打平。用 `torch_npu.profiler` 做 kernel 级画像（同一进程内跑 ref/asc、按 `kernel_details.csv` 聚合），其中 asc 侧一个 representative case：

```
  kernel 时间占比（同一 forward，聚合 16 个 kernel 名）：
       79.0%  Col2im22
        9.6%  BatchMatMul20
        3.9%  trans_TransData_24
        2.9%  Transpose21
        2.0%  trans_TransData_23
        1.4%  trans_TransData_26
        ...（其余 <1%）
```

**`F.fold`（Col2im）一项就占 79%**，远高于 bmm（9.6%）与转置拷贝（~12%）。参考侧同样被 Col2im 拖累，所以双方都慢、比值贴近 1.0——提升点就在 fold 本身。

## 适用场景

- 工程形态：B 类小算子拼接（torch/torch_npu）里使用 `F.fold`/col2im 的**重叠累加**（kernel_size > stride）。
- API 路径：`torch.nn.functional.fold` / `Tensor.unfold` / 基础切片加法（`y[:, :, rs:re:s, cs:ce:s] += ...`）；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（所有用 fold/col2im 做 patch 重组的小算子拼接）。
- 路线优先级：`recommended_fastpath`——fold 用 k² 次 strided 切片累加替代（本次迁移会话的 50 例逐位一致后采用）。
- 明确不适用/未验证场景：无重叠（`stride ≥ kernel_size`）时 vendor fold 不一定慢，收益可能消失；k 很大（如 9，81 次切片）时 launch 开销占比上升（本次迁移会话的唯一 <1.0 case 就是 k=9/s=1）；大 C/k 组合下切片加法的总元素数仍是 O(B·C·k²·L)，只是常数更小。

## 根因

**vendor Col2im（`F.fold`）在重叠 fold 的特定形状上效率极低。** 同一个 representative 形状、背靠背的 kernel 级对比：

```
fold   : 2 个 kernel，Col2im4 ≈ 99.9%
tapsum : 24 个 kernel，ViewCopy20 ≈ 63.6% + ViewCopy9 ≈ 19.3% + Slice/AsStrided 等
（同一形状背靠背对比：fold 总 kernel 时间 / tap-sum 总 kernel 时间 ≈ 2.6×；
 绝对耗时只进 .build/ 的 manifest 内部记录）
```

vendor `Col2im` 的单 kernel 时间约为等价 k² 次切片累加（无原子操作、每次是一段连续/规则步长的读改写）总 kernel 时间的 2.6 倍。机制上：fold 对每个输出像素累加 `k²/stride²` 个 patch 贡献（stride=1、k=4 时每像素 16 项），重叠意味着写冲突/多次读改写；vendor kernel 在该形状下没有吃到带宽/向量化。**推论（非直接证明）**：Col2im 的 overlap-add 实现在这些形状上退化为低效路径；等价的分 tap 切片累加把"逐像素累加"换成"逐 tap 的规则切片加"，规避了该路径。

逐位一致性：`fold(d)[c, lh*s+kh-p, lw*s+kw-p] += d[c, kh*k+kw, lh, lw]`，把 k² 个 tap 的贡献分别切片加到输出上；本次迁移会话在 benchmark 的 50 个 case（k=1..9、s=1/2、含偶数/奇数）上实测与 vendor fold **逐位一致（maxdiff=0）**。

## 解决配方

### before：`F.fold`（v1，1.057×）

```python
        out = (attn @ v).permute(0, 1, 4, 3, 2).reshape(B, attn_dim * kk * kk, L)
        out = F.fold(out, output_size=(H, W), kernel_size=kk, padding=padding, stride=stride)
        out = self._lin(out.permute(0, 2, 3, 1).reshape(-1, attn_dim),
                        proj.weight, proj.bias, layers["pw16"])
```

### after：`_fold_sum`（k² 次 strided 切片累加，完整函数 verbatim）

```python
def _fold_sum(d, C, k, p, s, H, W):
    """F.fold (col2im) as a k*k series of strided shift-adds.

    Verified bit-identical to the vendor Col2im on the benchmark shapes and
    ~2.6x faster at the kernel level on dav-m200 (Col2im is the single most
    expensive kernel of this op: 79% of the case-4 kernel time).

    fold(d)[c, lh*s+kh-p, lw*s+kw-p] += d[c, kh*k+kw, lh, lw]
    """
    B = d.shape[0]
    Lh = (H + 2 * p - k) // s + 1
    Lw = (W + 2 * p - k) // s + 1
    d5 = d.reshape(B, C, k * k, Lh, Lw)
    y = torch.zeros(B, C, H, W, dtype=d.dtype, device=d.device)
    for kh in range(k):
        r0 = kh - p
        i0 = max(0, (0 - r0 + s - 1) // s)
        i1 = min(Lh - 1, (H - 1 - r0) // s)
        if i1 < i0:
            continue
        rs, re = r0 + i0 * s, r0 + i1 * s + 1
        for kw in range(k):
            c0 = kw - p
            j0 = max(0, (0 - c0 + s - 1) // s)
            j1 = min(Lw - 1, (W - 1 - c0) // s)
            if j1 < j0:
                continue
            cs, ce = c0 + j0 * s, c0 + j1 * s + 1
            y[:, :, rs:re:s, cs:ce:s] += d5[:, :, kh * k + kw, i0:i1 + 1, j0:j1 + 1]
    return y
```

调用处：

```python
        out = (attn @ v).permute(0, 1, 4, 3, 2).reshape(B, attn_dim * kk * kk, L)
        out = _fold_sum(out, attn_dim, kk, padding, stride, H, W)
        out = self._lin(out.permute(0, 2, 3, 1).reshape(-1, attn_dim),
                        proj.weight, proj.bias, layers["pw16"])
```

索引要点：tap `(kh,kw)` 的输入窗口 `(lh,lw)` 映射到输出 `(lh·s+kh-p, lw·s+kw-p)`；`i0/i1`（及 `j0/j1`）把 `lh`（`lw`）裁剪到 `[0, Lh-1]` 且输出坐标落在 `[0,H-1]`（`[0,W-1]`）的合法区间，`rs:re:s` 与切片 `i0:i1+1` 同长。

### 验证

1. 对拍：同一随机输入下 `_fold_sum` vs `F.fold`，representative 形状 `maxdiff=0.0`（`refmax 20.91`）。
2. 快速精度：替换后抽 5 例（覆盖 k=2/3/4/9、s=1/2、fp16/bf16/fp32）全部 `matched=1.0, maxabs=0`。
3. 全量：v2 全量 50 例复跑 **50/50 PASS、全部逐位一致**。
4. 性能（同一 10 例固定子集，标准脚本）：`1.057× → 2.010×`（9/10 ≥1.0，min 0.953×/case7、max 2.696×）。

## 设计决策

- **为什么不用 `conv_transpose2d` 做 fold**：310P 的 fp32 conv 内部是 fp16 操作数 + fp32 累加，与 fp32 fold 的逐位语义不一致；改用它就破坏"逐位一致"的前提。分 tap 切片累加是纯 fp32 加法，保持精确。
- **为什么不用原子加/`index_add`**：切片累加对每个 tap 是规则的读改写，无需冲突处理；原子操作在 NPU 上代价高且顺序不定。
- **为什么接受 k² 次 kernel 启动**：k=2..7 时 4–49 次小 kernel 的启动开销远小于 Col2im 的耗时；k=9（81 次）时收益最小（case7 0.953×），如实记录。
- **为什么可以按 tap 顺序累加而不担心 fp32 求和顺序**：本次迁移会话在 benchmark 全部形状上实测逐位一致（vendor 的实现顺序与 tap 序在该形状族下结果相同）；但这**不是普适保证**，换形状需重新对拍。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `55_OutlookAttention/model_new_ascendc.py`（`_fold_sum` + 调用点）
  - `55_OutlookAttention/scripts/profile_kernels.py`（torch_npu.profiler kernel 聚合）
  - `55_OutlookAttention/scripts/fold_probe.py`（fold vs tap-sum 对拍与计时）
  - `55_OutlookAttention/precision/precision_outlook_attention.json`（v2 全量 50 例）
  - `55_OutlookAttention/perf/perf_summary_merged.json`（v2 逐 case 来源与完整性）

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11/12，device 3）的 OutlookAttention 画像、fold 原型对拍、全量精度与标准 msprof 性能测量。

- kernel 画像：`Col2im22` 占 **79.0%**、`BatchMatMul20` 占 9.6%（同一 forward 的 kernel 时间占比）（来源平台：310p；证据等级：tool_observed）。
- fold vs tap-sum kernel 级：同一形状背靠背对比，fold 总 kernel 时间约为 tap-sum 的 **2.6×**（来源平台：310p；证据等级：tool_observed）。
- 对拍：representative 形状 `maxdiff=0.0`；快速 5 例全部 `maxabs=0`；v2 全量 50/50 逐位一致（来源平台：310p；证据等级：tool_observed）。
- 性能（同一 10 例固定子集、相对参考拼接路线）：`1.057× → 2.010×`，9/10 ≥1.0，min 0.953×/max 2.696×（来源平台：310p；证据等级：tool_observed）。

## 性能影响

同一算子内部两条路线的相对代价（参照路线 = 冻结 benchmark 的 `F.fold` 拼接；来源平台：310p；标准脚本 kernel 级 Task_Duration）：分 tap 切片累加路线在 10 例固定子集上 geomean **约 2.01×**（相对 v1 的 1.057×）；kernel 级 fold 本身约 2.6×。弱项为 k=9/s=1 的 case（81 taps，0.953×）。

## 失效边界

- 无重叠（`stride ≥ kernel_size`）时 fold 没有冲突，vendor 路径可能已经很快，收益消失。
- k 很大（≥9）时 k² 次切片/启动开销上升；本次迁移会话的 k=9 case 是唯一 <1.0 的。
- 逐位一致只在 benchmark 的形状/dtype 族上实测；其他形状的 fp32 求和顺序可能不同，**未验证，推断可迁移**（需重新对拍）。
- `platforms` 仅 `[310p]`；其他平台的 Col2im 实现不同，收益/等价性未验证。
- 未决项（优先）：**把 k² 切片合并成更少的向量化加法**（例如按 kh 行先合并 kw 方向），降低 k 大时的启动开销，并在 k=9 的 case 上复测。
- 与相邻卡片的关系：本卡的 `F.fold` 在 50 例与 vendor 逐位一致，[F.unfold 大形状损坏卡](../precision/vendor_fp16_unfold_large_shape_corruption.md) 的结论**不外推**到 `F.fold`；[Halo KV 逐像素投影卡](halo_kv_per_pixel_projection_gather.md) 是绕开高通道 `F.unfold` 的另一条路线（逐像素投影 + view gather），与本卡的 fold 加速解决不同问题。

## 坏实践

- 把 `F.fold` 当"便宜的布局算子"——在本次迁移会话的 overlap 形状上它是 79% 的 kernel 时间。
- 只测端到端、把差距归因给 bmm/转置——不做 kernel 画像会漏掉 Col2im。
- 用 fp16 的 conv_transpose 提速——会把逐位一致变成 fp16 舍入误差，破坏精度门。

## 误诊

- 误诊假设："差距在 5D bmm 与转置拷贝"——kernel 画像显示 bmm 9.6%、转置 ~12%，Col2im 79%（证据等级：tool_observed）。
- 误诊假设："tap-sum 只能用 fp16/近似才快"——纯 fp32 切片加法即可 2.6×，且逐位一致（证据等级：tool_observed）。
