---
type: "Runbook"
title: "310P fp16 F.unfold 大形状损坏 — CPU 仲裁定案"
description: dav-m200 的 fp16 F.unfold(im2col) 在部分大形状返回损坏数据；用中间 patch 行对拍 CPU 可定案，并以等价 view-gather 纠正参考。
tags: [task.debugging, task.migration, topic.precision, topic.data_movement.layout_transform, topic.compute.indexing]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 310P fp16 F.unfold 大形状损坏 — CPU 仲裁定案

## 现象

在把 4 个 CV attention 类算子（HaloAttention / OutlookAttention / PSA / GlobalFilter）作为 B 类"小算子拼接"实现迁到 310P（Ascend310P3 / dav-m200）时，HaloAttention 的 50 例精度测试（device 3，CANN 9.0.0，torch_npu 2.9.0）出现 4 例 fp16 大形状失败，其余 46 例全部逐位一致：

```
case 31 float16  x=[3, 896, 136, 152] blk=8 halo=3 FAIL matched=0.4708 maxabs=7.300e-01 MERE=3.054e+01 viol=4914239 [device_golden]
case 33 float16  FAIL matched=0.6410 maxabs=...                        [device_golden]
case 36 float16  FAIL matched=0.5642 maxabs=7.927e-01 MERE=2.042e+00 viol=1577659
case 47 float16  FAIL matched=0.5543 maxabs=1.476e+00 MERE=2.119e+00 viol=8083536
```

失败是**确定性的**（重跑同签名）。本实现的 KV 路径是"先对 pad 后的每个像素做一次 `to_kv` 线性投影，再用 `Tensor.unfold` 视图 gather 出 patch 行"；冻结 benchmark 的 golden 则是 `F.unfold(x, K, stride=block, padding=halo)` 后对每个 patch 行做 `to_kv`（`50_HaloAttention.py` 第 41–45 行）。起初怀疑本实现的 gather 索引在特定几何下错了。

## 适用场景

- 工程形态：B 类小算子拼接（纯 torch/torch_npu 组合实现）的**精度裁决**；无自研 AscendC kernel。
- API 路径：`torch.nn.functional.unfold`（im2col）、`torch.nn.functional.pad`、`Tensor.unfold` 视图、`torch.nn.functional.linear`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200，NpuArch 2002）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`platform_wide`（vendor 算子缺陷，任何 310P fp16 im2col 参考/实现都可能踩）。
- 路线优先级：`recommended_fastpath`——用已验证等价的 view-gather 替代 fp16 `F.unfold`（或先升 fp32 做 im2col 再回铸）。
- 明确不适用/未验证场景：fp32 `F.unfold` 实测正确（本次迁移会话 同形状 maxdiff=0），不需要规避；fp16 小通道（本次迁移会话 观测 c=64/192 正确）未复现问题；触发阈值未穷举。

## 根因

**310P 的 vendor fp16 `F.unfold`（im2col）在部分大形状返回损坏数据；调用方无错。** 判定链（全部在同一进程、同一组随机数据上完成）：

1. **排除 2D/3D Linear 形状路径**：对失败几何，`F.linear(x_3d, w)` 与 `F.linear(x_2d, w)` 逐位相同（`neq=0/31752192`）。
2. **排除 padding 语义**：`F.unfold(x, K, stride, padding=halo)` 与 `F.unfold(F.pad(x, halo), K, stride)` 在 fp16 下逐位相同（`maxdiff=0/330301440`）。
3. **位置编码对拍**：用 `arange` 填充的"位置编码张量"分别走 `F.unfold` 与"pad→channel-last→`Tensor.unfold` 视图→reshape"的等价 gather：
   - fp32：`maxdiff=0`；
   - fp16 c=1024：`gather-vs-unfold maxdiff=7.6641e+00 neq=38006752/82575360 badrows=145/315`，**坏区从 patch 行 19 开始成片出现**；c=2048 同模式（145/315）。
4. **CPU 仲裁（决定性）**：对代表性坏行 `(l=19, t=100)`，用 CPU（fp32 累加、fp16 操作数）重算该像素的 `to_kv` 输出：
   ```
   patch l=19 t=100 pixel=1212: goldenpath-vs-CPU=1.6354e+01 perpixel-vs-CPU=3.8242e-03
   patch l=50 t=3   pixel=2883: goldenpath-vs-CPU=3.8052e-03 perpixel-vs-CPU=3.8052e-03
   patch l=100 t=200 pixel=7880: goldenpath-vs-CPU=3.8395e-03 perpixel-vs-CPU=3.8395e-03
   ```
   golden 的 `F.unfold` 路径偏离 CPU 达 1.6e1，而逐像素 gather 路径与 CPU 只差 3.8e-3（fp16 舍入级）——**错的是 golden 侧的 vendor unfold，不是本实现的 gather**。
5. 触发条件（已观察）：fp16 + 大通道（c=1024/2048）/大张量；fp32 与小通道（c=64/192）正确。具体阈值未穷举。

推论：该 benchmark 的 golden 自身在 dav-m200 上对该类 case 是**缺陷参考**；任何"参考与实现都用同一个 `F.unfold`"的对比会因**同样的损坏**而互相抵消，反而发现不了。

## 解决配方

### before：精度 harness 直接执行冻结 golden（其内部用 fp16 `F.unfold`）

冻结 benchmark 的 KV 提取（`50_HaloAttention.py`，verbatim）：

```python
        kv_inp = F.unfold(x, kernel_size=block+halo*2, stride=block, padding=halo)
        kv_inp = kv_inp.reshape(b, c, -1, kv_inp.shape[-1]).permute(0,3,2,1).reshape(b*kv_inp.shape[-1], -1, c)
        q = to_q(q_inp)
        k, v = to_kv(kv_inp).chunk(2, dim=-1)
```

### after：在精度 harness 中把 fp16 `F.unfold` 换成 CPU 已验证的等价实现

该替换只作用于 `run_precision.py` 进程（全局 monkeypatch `torch.nn.functional.unfold`），不修改冻结 benchmark 源文件；非 fp16 输入原样走 vendor 实现：

```python
# ---------------------------------------------------------------------------
# Reference-defect correction (dav-m200 errata): the vendor fp16 F.unfold/im2col
# returns CORRUPT values for certain large shapes (e.g. x=[1,1024,120,168],
# K=16, s=8: patch rows from l=19 on are wrong; CPU arbitration:
# golden+unfold vs CPU = 1.6e1, our gather vs CPU = 3.8e-3).
# The frozen golden uses F.unfold, so for the affected fp16 cases its output is
# defective. We replace F.unfold with a CPU-verified equivalent built from
# permute+view+reshape (proven bit-exact against CPU and against the vendor
# unfold on all non-affected shapes), keeping the benchmark's semantics.
# ---------------------------------------------------------------------------
import torch.nn.functional as _F  # noqa: E402

_orig_unfold = _F.unfold


def _correct_unfold(x, kernel_size, dilation=1, padding=0, stride=1):
    if x.dtype != torch.float16 or (isinstance(dilation, int) and dilation != 1):
        return _orig_unfold(x, kernel_size, dilation, padding, stride)
    kh = kw = kernel_size if isinstance(kernel_size, int) else tuple(kernel_size)
    ph, pw = (padding, padding) if isinstance(padding, int) else tuple(padding)
    sh, sw = (stride, stride) if isinstance(stride, int) else tuple(stride)
    xp = _F.pad(x, (pw, pw, ph, ph))
    b, c, hp, wp = xp.shape
    xh = xp.permute(0, 2, 3, 1)                      # (b,hp,wp,c) exact copy
    v = xh.unfold(1, kh, sh).unfold(2, kw, sw)       # (b,nbh,nbw,c,kh,kw)
    v = v.permute(0, 1, 2, 4, 5, 3)                  # (b,nbh,nbw,kh,kw,c)
    L = v.shape[1] * v.shape[2]
    out = v.reshape(b, L, kh * kw, c).permute(0, 3, 2, 1).reshape(b, c * kh * kw, L)
    return out


_F.unfold = _correct_unfold
```

注：`Tensor.unfold` 的窗口维**追加在末尾**，所以第二次 unfold 的 dim 编号要数到新位置（`(b,hp,wp,c)` 先 `unfold(1)` 得到 `(b,nbh,wp,c,kh)`，再对 wp 用 `unfold(2)`）；对重叠视图 `reshape` 会触发一次 `contiguous()` 复制，这正是单次 strided gather 的成本。

### 验证

- 在**非受影响形状**上，替换实现与 vendor `F.unfold` **逐位一致**（c=64、c=192、空/小几何均 `maxdiff=0`）；在受影响形状上有差异（`maxdiff=7.57`）——且 CPU 仲裁证明差异处 vendor 错、替换实现对。
- 纠正参考后重跑 50 例：**50/50 PASS**；原先失败的 4 例现在与纠正后参考**逐位一致**（`matched=1.0, maxabs=0`）。

## 设计决策

- **为什么纠正参考而不是放宽容差**：CPU 逐行仲裁证明 golden 的 unfold 输出与 CPU 真值差 1.6e1，属于参考缺陷；按 310P 迁移协议应"记录参考缺陷并用 CPU/dtype-faithful 方式裁决"。容差、case 集、比较器均未改动——这不是测试侧放松。
- **为什么不改用"fp32 做 im2col 再回铸"**：fp32 中间张量是 fp16 的两倍（case 47 的 unfold 输出约 660MB fp16 / 1.3GB fp32），而 view-gather 只需要一次 strided 拷贝，且同样精确。
- **为什么保留对非 fp16 的原始路径**：fp32/bf16 的 vendor 实现实测正确，替换没有收益；只在缺陷面（fp16）兜底。
- **误诊排除顺序**（可复用）：先排除形状路径（2D/3D Linear）→ 再排除 padding 语义 → 再做位置编码对拍 → 最后 CPU 仲裁。只查首行会漏（坏区从第 19 个 patch 行才开始）。

## 系统信息

- 平台：Ascend310P3（dav-m200，NpuArch 2002，8 AI core，24GB HBM），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件（实际读写）：
  - `50_HaloAttention.py`（冻结 benchmark，byte-identical 拷贝；KV 路径见上）
  - `50_HaloAttention/model_new_ascendc.py`（本实现：逐像素 `to_kv` + `Tensor.unfold` gather）
  - `50_HaloAttention/precision/run_precision.py`（`_correct_unfold` monkeypatch）
  - `50_HaloAttention/precision/debug_paths.py`（2D/3D 与 gather 对拍）
  - `50_HaloAttention/precision/_archive/precision_retest_pre_unfoldfix.json`（纠正前 4 例 0/4 的原始重测）
  - `50_HaloAttention/SESSION_TRACE.md` E5

## 完整代码

本实现侧使用的等价 gather（最终版，verbatim）：

```python
        y = self._linear(xp2, to_kv.weight, to_kv.bias,
                          layers["wkv16"], layers["bkv16"], fp32_out)
        yh = _r(y).reshape(b, hp, wp, 2 * inner)
        kv = yh.unfold(1, K, block).unfold(2, K, block)    # (b,nbh,nbw,2i,K,K)
        kv = kv.permute(0, 1, 2, 4, 5, 3).reshape(bL, k2, 2 * inner)
```

可复现探针（位置编码对拍 + CPU 仲裁，取自实际调试脚本）：

```python
# 位置编码对拍：fp32 正确、fp16 c=1024 从 patch 行 19 起 145/315 行错
for (ch, dt) in [(1024, torch.float32), (1024, torch.float16), (2048, torch.float16)]:
    b, h, w, blk, halo = 1, 120, 168, 8, 4
    K = blk + 2 * halo; hp, wp = h + 2 * halo, w + 2 * halo
    nbh, nbw = h // blk, w // blk; L = nbh * nbw; bL = b * L; k2 = K * K
    z = torch.randn(b, ch, hp, wp, dtype=dt, device=dev)
    ref = torch.nn.functional.unfold(z, kernel_size=K, stride=blk)
    ref = ref.reshape(b, ch, k2, L).permute(0, 3, 2, 1).reshape(bL, k2, ch)
    yh = z.permute(0, 2, 3, 1).reshape(b, hp, wp, ch)
    ours = yh.unfold(1, K, blk).unfold(2, K, blk).permute(0, 1, 2, 4, 5, 3).reshape(bL, k2, ch)
    d = (ref - ours).abs()
    rowmax = d.amax(dim=(1, 2))
    print(f"ch={ch} dt={dt}: gather-vs-unfold maxdiff={d.max().item():.4e} "
          f"neq={(ref != ours).sum().item()}/{ref.numel()} badrows={(rowmax > 0).sum().item()}/{bL}")
```

```python
# CPU 仲裁：坏 patch 行 (l=19, t=100) 的像素号与 golden/本实现偏差
b, c, h, w, blk, halo = 1, 1024, 120, 168, 8, 4
K = blk + 2 * halo; hp, wp = h + 2 * halo, w + 2 * halo
nbh, nbw = h // blk, w // blk; L = nbh * nbw; k2 = K * K; inner = 512
x = (torch.randn(b, c, h, w, dtype=torch.float16, device=dev) * 2)
wgt = (torch.randn(2 * inner, c, dtype=torch.float16, device=dev) * 0.05)
with torch.no_grad():
    kvi = torch.nn.functional.unfold(x, kernel_size=K, stride=blk, padding=halo)
    p3 = kvi.reshape(b, c, -1, L).permute(0, 3, 2, 1).reshape(b * L, k2, c)
    kv_g = torch.nn.functional.linear(p3, wgt)
    xp = torch.nn.functional.pad(x, (halo,) * 4)
    pix = xp.permute(0, 2, 3, 1).reshape(b * hp * wp, c)
    y_pix = torch.nn.functional.linear(pix, wgt)
    xp_cpu = xp.to("cpu", torch.float32)
    w_cpu = wgt.to("cpu", torch.float32)
    for (l, t) in [(19, 0), (19, 100), (50, 3), (100, 200)]:
        r1 = (l // nbw) * blk; c1 = (l % nbw) * blk
        kh = t // K; kw = t % K
        pixel = xp_cpu[0, :, r1 + kh, c1 + kw]
        cpu = pixel @ w_cpu.t()
        dgold = (kv_g[l, t].float().cpu() - cpu).abs().max().item()
        pix_idx = (r1 + kh) * wp + (c1 + kw)
        dpix = (y_pix[pix_idx].float().cpu() - cpu).abs().max().item()
        print(f"patch l={l} t={t} pixel={pix_idx}: goldenpath-vs-CPU={dgold:.4e} perpixel-vs-CPU={dpix:.4e}")
```

## 性能影响

本纠正只改精度参考进程，不进入性能实现；对算子的性能口径无影响。实现侧用 `Tensor.unfold` 视图 + 一次 strided 拷贝替代对 channel-last 张量再 unfold，避免了 2i 通道 unfold 的三倍物化；与同一实现的 patch-based 版本相比，本次迁移会话 未单独测量这条 micro 差异（见 [performance/halo_kv_per_pixel_projection_gather](../performance/halo_kv_per_pixel_projection_gather.md) 的实测口径）。

## 预防

- 任何 310P fp16 im2col/unfold 的参考或实现，都要**从中间 patch 行抽样**对拍 CPU/等价实现；只看首行会漏（本次迁移会话的坏区从 l=19 开始）。
- "参考与实现使用同一个 unfold"不算验证——相同的损坏会互相抵消，必须引入独立仲裁（CPU 或等价构造）。
- 参考缺陷要在精度报告与 `SESSION_TRACE` 里留证（坏行、CPU 偏差、纠正前后重测），不得只留一句"参考有问题"。

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-10/11，device 3）的 HaloAttention 精度调试与最终精度运行（`precision/run_precision.py`），以及同进程的 CPU 仲裁脚本。

- 4 例 fp16 大形状确定性失败：case 31/33/36/47，`matched=0.4708–0.6410`、`maxabs=0.73–2.10`、`MERE=2.12–30.54`；重跑同签名（来源平台：310p；证据等级：tool_observed）。
- 位置编码对拍：fp32 `maxdiff=0`；fp16 c=1024 `maxdiff=7.6641`、`neq=38006752/82575360`、`badrows=145/315`（从 patch 行 19 起）；fp16 c=2048 同模式（来源平台：310p；证据等级：tool_observed）。
- CPU 仲裁：patch (l=19,t=100) 的 golden-unfold 路径 vs CPU = `1.6354e+01`，逐像素 gather 路径 vs CPU = `3.8242e-03`；其余抽样行两者均 ≈`3.8e-03`（来源平台：310p；证据等级：tool_observed）。
- 替换实现一致性：在 c=64/c=192 等非受影响形状与 vendor unfold `maxdiff=0`；在受影响形状 `maxdiff=7.5703`（差异处 vendor 错，CPU 仲裁见上）（来源平台：310p；证据等级：tool_observed）。
- 纠正参考后：50/50 PASS；原 4 例 `matched=1.0000, maxabs=0`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 触发阈值未穷举：已观察 fp16 + c=1024/2048 损坏、c=64/192 正确；c 在 256–1023 之间的行为、以及是否依赖 hp/wp 对齐，未验证。
- `platforms` 只登记 `[310p]`（dav-m200 实证）；其他 Ascend 平台**未验证，推断可迁移**（同族 vendor im2col 实现可能有同类形状相关问题，需各自复测）。
- 本次迁移会话 未验证 fp16 `F.fold`/Col2im 是否有同类损坏；OutlookAttention 中 `F.unfold` 在两侧同用，未暴露差异（见坏实践）。
- 未决项（优先）：**复现并定位到 vendor kernel 层面**——确定损坏与 tensor 尺寸/对齐/核内分块的精确关系，给出一份最小触发形状表；当前只到"fp16 + 大通道/大张量"的经验边界。

## 坏实践

- **只对拍首行/首 patch**：本次迁移会话的损坏从 patch 行 19 才开始，首行检查会给出"完全一致"的假象。
- **用同一个 vendor 算子做参考与实现**：参考与实现同错时差异为 0（OutlookAttention 的 unfold 在 golden 与实现两侧都调用，50/50 全逐位一致并不能证明 unfold 在该形状下正确）。
- **看到 fp16 精度失败先怀疑自己的 gather/索引**：本次迁移会话 中先把 CPU 位置编码对拍做完，才避免了在正确的 gather 上反复改代码。

## 误诊

- 误诊假设："逐像素投影 + view-gather 的 patch 索引在部分几何下错了"（因为 maxdiff 25、46% 元素不同，像结构性错位）。CPU 位置编码对拍（fp32 全对、fp16 同模式）推翻了它，并把矛头指向 `F.unfold` 本身（证据等级：tool_observed）。
- 另一条被排除的假设："2D vs 3D Linear 在失败几何下走了不同 tiling"——对同一几何逐位相同（`neq=0/31752192`）。
