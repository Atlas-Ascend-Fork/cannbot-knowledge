---
type: "Runbook"
title: "Halo KV 逐像素投影再 gather — 行数降 K²/block²"
description: 逐 patch 做 KV 线性投影会重复计算同一像素 K²/block² 次；改为对 pad 后每个像素投影一次、再用 Tensor.unfold 视图 gather patch 行，逐位等价且大幅降 GEMM 行数。
tags: [task.optimization, task.migration, topic.performance.optimization.optimization_overview, topic.attention, topic.compute.composite]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# Halo KV 逐像素投影再 gather — 行数降 K²/block²

## 现象

在 310P 上把 HaloAttention 这类"block + halo 的局部 attention"作为 B 类小算子拼接实现时，性能一开始只比参考拼接快约 9%（两个 case 的冒烟：1.082× / 1.096×），远低于这类大 GEMM 算子应有的空间。绝对耗时只保留在 .build/ 的 manifest/reconstruction 内部记录。分析 case 形状后发现：`to_kv` 投影是最大的单项开销（部分大 case 的 KV 投影 FLOPs 达 10^11 量级），而冻结 golden 的计算顺序是

```
kv_inp = F.unfold(x, kernel_size=block+2*halo, stride=block, padding=halo)   # (b, c*K², L)
k, v = to_kv(kv_inp).chunk(2, dim=-1)                                        # 对每个 patch 行做线性
```

即**对展开后的每个 patch 行做一次 KV 线性投影**——同一个 padded 像素会被 `K²/block²` 个 patch 引用，于是同一像素的投影被重复计算了 `K²/block²` 次。对 `block=8, halo=4` 是 `256/64 = 4×`；对 `block=7, halo=2` 约 `121/49 ≈ 2.47×`。把 KV 投影改成"每个 padded 像素投影一次，再 gather 出 patch 行"后，KV GEMM 的行数从 `b·L·K²` 降到 `b·(h+2·halo)·(w+2·halo)`（某代表 case：189,486 行 → 83,214 行，2.28×），且在精度上**逐位不变**。

## 适用场景

- 工程形态：B 类小算子拼接（torch/torch_npu 组合）实现 block/halo 结构的 attention（HaloAttention 等）。
- API 路径：`F.pad` → `permute+reshape`（channel-last）→ `F.linear`/`matmul(..., out=fp32)` → `Tensor.unfold` 视图 gather → `reshape`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（同一"halo/overlap patch + 逐行线性"模式的算子）。
- 路线优先级：`recommended_fastpath`——逐像素投影 + gather；gather 用 `Tensor.unfold` 视图（一次 strided copy），不要对高通道张量再 `F.unfold`。
- 明确不适用/未验证场景：`halo=0` 时 `K²/block² = 1`，没有重复计算，收益消失；KV 投影不是瓶颈（小 case、启动/拷贝主导）时收益小；需要逐像素结果被后续原地修改的语义时，先确认 gather 的拷贝语义。

## 根因

**重复的 KV 投影行。** golden 的 `to_kv` 作用在 `F.unfold(x)` 的 patch 行上；由于线性层对每一行独立（输出行只依赖该行输入与固定的 K 维归约顺序），而同一 padded 像素出现在 `K²/block²` 个 patch 中，patch-based 实现把同一像素投影了 `K²/block²` 次。KV 投影在这些 case 上是主导项（大 GEMM），所以减少行数直接等价于减少主导 FLOPs：

```
golden 行数  ≈ b · (h/block) · (w/block) · K²      （K = block + 2·halo）
逐像素行数  = b · (h + 2·halo) · (w + 2·halo)
比值 ≈ K² / block²   （大 h,w 时；padding 边界会略降）
例：block=8, halo=4 → ≈4×；block=7, halo=2 → ≈2.47×；block=8, halo=2 → ≈2.25×
```

**逐位等价的依据**：线性层按行独立；同一像素的行在两种顺序下输入值相同、K 维归约顺序相同，fp32 累加结果相同。本次迁移会话在修正参考缺陷后，50 例全部逐位一致（含此前失败的 4 例大形状），实测证实了这一点。

## 解决配方

### before：patch-based（golden 的语义）

```python
        kv_inp = F.unfold(x, kernel_size=block+halo*2, stride=block, padding=halo)
        kv_inp = kv_inp.reshape(b, c, -1, kv_inp.shape[-1]).permute(0,3,2,1).reshape(b*kv_inp.shape[-1], -1, c)
        q = to_q(q_inp)
        k, v = to_kv(kv_inp).chunk(2, dim=-1)
```

### after：逐像素投影 + `Tensor.unfold` 视图 gather（最终版，verbatim 片段）

```python
        # ---- kv side: per-pixel projection on the padded image, then unfold ----
        xp = F.pad(xw, (halo, halo, halo, halo))          # (b,c,Hp,Wp)
        hp, wp = xp.shape[2], xp.shape[3]
        xp2 = xp.permute(0, 2, 3, 1).reshape(b * hp * wp, c)
        y = self._linear(xp2, to_kv.weight, to_kv.bias,
                          layers["wkv16"], layers["bkv16"], fp32_out)
        # gather the patch rows straight out of the channel-last pixel tensor:
        # one strided copy (b*L*K2*2inner) instead of unfold-on-transposed
        # (which would materialise the same data three times).
        yh = _r(y).reshape(b, hp, wp, 2 * inner)
        kv = yh.unfold(1, K, block).unfold(2, K, block)    # (b,nbh,nbw,2i,K,K)
        kv = kv.permute(0, 1, 2, 4, 5, 3).reshape(bL, k2, 2 * inner)
        k, v = kv.chunk(2, dim=-1)
```

要点：

- `F.pad` 的 padding 必须与 golden 的 `F.unfold(padding=halo)` 语义一致（左/右/上/下各 halo）；
- `Tensor.unfold(dim, size, step)` 把窗口维**追加在末尾**，连续两次 unfold 时第二次的 dim 要数到新位置（`(b,hp,wp,c)` 先 `unfold(1)` → `(b,nbh,wp,c,K)`，再对 wp 用 `unfold(2)`）；
- 对重叠视图做 `reshape` 会触发一次 `contiguous()` 拷贝——这正是"单次 strided gather"的成本；不需要再对 2i 通道张量做 `F.unfold`（那会物化 ~3 份数据）。
- 投影的 dtype 策略与 golden 对齐：fp16 例原生 fp16；fp32 例 `matmul(x.half(), w16.t(), out=fp32)`（310P 的 fp32 matmul 等价实现，见 [precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）；bf16 例走 fp16 副本 + bf16 舍入落点（见 [precision/ol_102_fp16_bf16_per_op_rounding_chain](../precision/ol_102_fp16_bf16_per_op_rounding_chain.md)）。

### 验证

- 精度：50/50 PASS；35 个 device-golden case 逐位一致（含大形状）；15 个 bf16 例对 CPU literal `matched≥0.996`。
- 性能（同一算子内、相对"参考拼接（patch-based）路线"、来源平台 310p，标准脚本 `msprof_profile_run.sh --quick --warm-up=3 --device=3`，kernel 级 Task_Duration）：13 例固定非 bf16 子集的 geomean **约 1.48×**（单例 1.09×–3.53×，13/13 ≥1.0×）。大 GEMM 占比越高的 case 收益越大；两个冒烟 case 在加入视图 gather 前后约 1.08×→1.09×、1.10×→1.10×（小 case 由启动/拷贝主导，gather 微优化只贡献 ~1%）。

## 设计决策

- **为什么不改 golden 的语义、只改执行顺序**：逐像素投影是"同一线性层的重排"，数学与数值都等价；把优化限制在"投影粒度"而不动 attention 的 matmul 结构，风险最小。
- **为什么 gather 用 `Tensor.unfold` 视图而不是 `F.unfold`**：对 `(b,2i,hp,wp)` 做 `F.unfold` 会把 2i 通道的 patch 数据物化一次（输出 `b·2i·K²·L`），叠加后续 reshape/permute 的拷贝，数据被搬多份；视图 gather 只有一次 strided copy。
- **为什么先做精度再谈性能**：该优化依赖"行独立 + 同一 K 归约顺序"的逐位等价性；本次迁移会话 先用 50 例逐位一致证实，再以同一实现测性能，避免"快了但错了"。
- **为什么 bf16 例不计入性能门**：参考侧 bf16 在 dav-m200 上不可执行/无硬件（见 [validations/bf16_cpu_dtype_faithful_golden_on_310p](../validations/bf16_cpu_dtype_faithful_golden_on_310p.md)），比值无意义；性能门用 13 个非 bf16 case。

## 系统信息

- 平台：Ascend310P3（dav-m200，NpuArch 2002），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件（实际读写）：
  - `50_HaloAttention.py`（冻结 benchmark，patch-based KV）
  - `50_HaloAttention/model_new_ascendc.py`（逐像素投影 + 视图 gather + `_linear`/`_r`）
  - `50_HaloAttention/precision/run_precision.py`（50 例精度）
  - `50_HaloAttention/SESSION_TRACE.md`（E4/E5）

## 完整代码

KV 投影用到的 fp32-out 线性 helper（与 golden 的 fp32 语义逐位一致）：

```python
    @staticmethod
    def _linear(x2d, w, b, w16, b16, fp32_out):
        """x2d: (M,K) contiguous; w: (N,K); b: (N,) or None."""
        if fp32_out:
            out = torch.empty((x2d.shape[0], w.shape[0]), dtype=torch.float32,
                              device=x2d.device)
            xh = x2d if x2d.dtype == torch.float16 else x2d.half()
            torch.matmul(xh, w16.t(), out=out)
            if b is not None:
                out += b
            return out
        if x2d.dtype == torch.float16 and w.dtype != torch.float16:
            # bf16 case: weights live in bf16, compute in fp16 copies
            return F.linear(x2d, w16, b16)
        return F.linear(x2d, w, b)
```

## 性能影响

同一算子内部两条路线的相对代价（参照路线 = 冻结 benchmark 的 patch-based 拼接；来源平台：310p；标准脚本 kernel 级 Task_Duration）：逐像素投影 + 视图 gather 路线在 13 例非 bf16 固定子集上 geomean **约 1.48×**（单例 1.09×–3.53×）。收益随 KV-GEMM 占比上升；小 case（启动/拷贝主导）约 1.1×。bf16 例因参考不可执行未计入。

## 预防

- 实现任何"patch/窗口重复引用像素"的线性投影前，先算 `K²/block²`（或窗口重叠倍数）；>1 就考虑"逐元素投影 + gather"。
- gather 后先用 50 例/大形状做逐位对拍，再测性能；行独立与 K 归约顺序是逐位等价的前提。
- `Tensor.unfold` 的窗口维在末尾、重叠视图 reshape 会拷贝——写成 `unfold(1).unfold(2)` 并用位置编码张量验证索引。

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-10/11，device 3）的 HaloAttention 实现、50 例精度运行与标准 msprof 性能测量。

- 精度：50/50 PASS；35 个 device-golden case `maxabs=0`（逐位一致），15 个 bf16 例对 CPU literal `matched≥0.996`（来源平台：310p；证据等级：tool_observed）。
- 小 case 冒烟（2 例）：`1.082x / 1.096x`（来源平台：310p；证据等级：tool_observed）。
- 最终 13 例非 bf16 固定子集：相对参考拼接路线 geomean **约 1.48×**，单例 1.09×–3.53×，13/13 ≥1.0×（来源平台：310p；证据等级：tool_observed）。
- 视图 gather 与 `F.unfold` 的 CPU 位置编码对拍：`maxdiff=0.0`（小几何）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- `halo=0`：`K²/block²=1`，无重复投影，本优化的收益为零（本次迁移会话有 1 个 halo=0 case，未观察到收益）。
- 小 case：KV GEMM 占比低，启动/拷贝主导，方案只带来 ~1% 级收益。
- 逐位等价依赖"线性层按行独立 + 同一 K 维归约顺序"；若参考使用跨行耦合的操作（如归一化、行间 softmax 前的批归一化），逐像素投影不再等价。
- `platforms` 仅 `[310p]`；其他平台**未验证，推断可迁移**（这是执行顺序优化，与硬件无关，但数值一致性需各自复测）。
- 未决项（优先）：**在更多 blk/halo 组合与尾部边界（h/w 不被 block 整除）上验证逐位等价**；本次迁移会话的冻结 benchmark 保证 h、w 可被 block 整除，通用实现需要处理尾块。

## 坏实践

- 直接照抄 golden 的"先 unfold 再投影"顺序——在重叠窗口上把主导 GEMM 放大了 `K²/block²` 倍。
- 对高通道张量用 `F.unfold` 再做 gather——物化 2i 通道的 patch 数据，拷贝量远超必要。
- 把 gather 写成逐 patch 的 Python 循环或 `index_select`——丢失单次 strided copy 的效率。

## 误诊

- 误诊假设（本次迁移会话修参考前）："逐像素投影与大形状失败有关"——实际大形状失败是 vendor fp16 unfold 缺陷（见 [precision/vendor_fp16_unfold_large_shape_corruption](../precision/vendor_fp16_unfold_large_shape_corruption.md)）；逐像素投影本身与 CPU 逐行一致（3.8e-3，fp16 舍入级）。
