---
type: "Runbook"
title: "联合 DFT 矩阵折叠批维 — 11× 于分离式拼接"
description: 小张量的 rfft2/irfft2 由启动/拷贝主导；用 precomputed 联合 R/T 矩阵把批维折到列上，前向/逆向各一组 matmul，相对分离式拼接约 11×。
tags: [task.optimization, task.design, topic.performance.optimization.optimization_overview, topic.compute.composite, topic.implementation.pipeline]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 联合 DFT 矩阵折叠批维 — 11× 于分离式拼接

## 现象

GlobalFilter（`torch.fft.rfft2` + 复数乘 + `irfft2` + Linear）在 310P 上无法用 FFT（complex dtype 不支持，见 [runtime/dav_m200_no_complex_fft](../runtime/dav_m200_no_complex_fft.md)），B 类基线只能取"可执行的忠实小算子拼接"。第一版基线是**分离式 2D 实 DFT**：逐维做 6 次实数 matmul（前向）+ 4 次（逆向），中间穿插多次 `permute/reshape` 拷贝与 Hermitian 镜像（`torch.roll/flip` + 切片赋值）。该拼接在小张量上非常慢：同一 10 例固定子集、标准脚本 kernel 口径的 geomean 只有参考/实现的比值约 1×（即双方同构同慢）。

把实现改成**联合 DFT 矩阵**后：host 侧 float64 预计算

- 前向 `R`：`(2·h·r_w, h·w)`，`R[(a,b),(n1,n2)] = e^{-2πi(a·n1/h + b·n2/w)}/√(h·w)`；
- 逆变换 `T`：`(h·w, 2·h·r_w)`，由 `P = Fh_inv ⊗ Fw_inv^T` 与 Hermitian 镜像选择矩阵构造（见 [precision/irfft2_inverse_full_spectrum_matrix](../precision/irfft2_inverse_full_spectrum_matrix.md)）；

并把批维 `B·C` 折到矩阵乘的列上。前向一次 matmul 组得到 `(2·h·r_w, B·C)`，复数乘后逆向再一次 matmul 组得到 `(h·w, B·C)`。相对分离式拼接，kernel 口径 geomean **约 11.03×**（单例 3.44×–22.47×，10/10 ≥1.0×），精度 50/50。绝对耗时只保留在 .build/ 的 manifest 内部记录。

## 适用场景

- 工程形态：B 类小算子拼接（torch/torch_npu）实现 `rfft2/irfft2`（或任意小尺寸的线性变换）。
- API 路径：host 侧 `torch.kron`/`complex`/`float64` 预计算 → device 侧 `torch.matmul(..., out=fp32)`、逐元素复数乘、`cat`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（小张量上的固定线性变换；DFT/小矩阵乘链）。
- 路线优先级：`recommended_fastpath`——小 `h·w` 时用联合矩阵；大空间尺寸改用分离式/两级实现（见失效边界）。
- 明确不适用/未验证场景：`h·w` 大时联合矩阵是 `O((h·w)²)` 的内存/计算，**不适用**；输入动态范围超过 hi/lo 两项可覆盖时（|Y| 远超 fp16 范围）不适用。

## 根因

**这类算子的耗时由 kernel 数量与拷贝次数主导，而不是 FLOPs。** 输入 `B·N·C` 只有几千到几万元素（N=h·w 在几十到几百），分离式实现的每一次"维变换"都是一次小 matmul（以启动开销为主）加一次 `permute/reshape` 拷贝；一个 forward 里约 12 次小 matmul + 多级转置 + 镜像的 roll/flip/切片赋值。联合矩阵把它们压缩成：

- 前向：1 个 `R_hi@x_hi`（+ hi/lo 的 2 个修正 matmul）→ 1 个 `(2hr×B·C)` 输出；
- 复数乘：3 个逐元素 op（`Xr*wr - Xi*wi`、`Xr*wi + Xi*wr`、`cat`）；
- 逆向：1 个 `T_hi@y_hi`（+ 1–2 个 hi/lo 修正）→ 1 个 `(hw×B·C)` 输出 + 1 个 reshape/permute。

同时把批维折到列上，一次 matmul 覆盖所有 batch/通道，避免逐维 reshape 的多次全量拷贝。

## 解决配方

### before：分离式 2D 实 DFT（可执行参考，节选 verbatim）

```python
        # ---- rfft2: stage 1 along h ----
        xs = x32.permute(1, 0, 2, 3).reshape(h, B * w * C)
        a_re = (eh_re @ xs) / sqrt_hw
        a_im = (eh_im @ xs) / sqrt_hw
        a_re = a_re.reshape(h, B, w, C).permute(1, 0, 2, 3)
        a_im = a_im.reshape(h, B, w, C).permute(1, 0, 2, 3)

        # ---- rfft2: stage 2 along w ----
        ar = a_re.permute(0, 1, 3, 2).reshape(B * h, C, w)
        ai = a_im.permute(0, 1, 3, 2).reshape(B * h, C, w)
        xr = ar @ ew_re.t() - ai @ ew_im.t()
        xi = ar @ ew_im.t() + ai @ ew_re.t()
        ...

        # ---- irfft2: Hermitian mirror to the full w spectrum ----
        xf_re = torch.empty(B, h, w, C, dtype=torch.float32, device=x.device)
        xf_im = torch.empty(B, h, w, C, dtype=torch.float32, device=x.device)
        xf_re[:, :, :r_w] = yr
        xf_im[:, :, :r_w] = yi
        n_neg = w - r_w
        if n_neg > 0:
            mir = torch.roll(yr[:, :, 1:n_neg + 1].flip(2).flip(1), shifts=1, dims=1)
            mii = torch.roll(yi[:, :, 1:n_neg + 1].flip(2).flip(1), shifts=1, dims=1)
            xf_re[:, :, r_w:] = mir
            xf_im[:, :, r_w:] = -mii
        ...
```

### after：联合矩阵（`_get_joint` + `_mm_hl` + forward 核心，verbatim）

```python
    @staticmethod
    def _get_joint(h, w, device):
        key = (h, w, str(device))
        m = _JOINT_CACHE.get(key)
        if m is not None:
            return m
        r_w = w // 2 + 1
        n1 = torch.arange(h, dtype=torch.float64)
        n2 = torch.arange(w, dtype=torch.float64)
        a = torch.arange(h, dtype=torch.float64)
        b = torch.arange(r_w, dtype=torch.float64)
        sqrt_hw = math.sqrt(h * w)
        # forward: theta1[(a,b),(n1,n2)] = 2π(a·n1/h + b·n2/w); R = e^{-iθ}/sqrt(hw)
        th = 2.0 * math.pi * (
            a.view(h, 1, 1, 1) * n1.view(1, 1, h, 1) / h
            + b.view(1, r_w, 1, 1) * n2.view(1, 1, 1, w) / w)
        r_re = torch.cos(th).reshape(h * r_w, h * w) / sqrt_hw
        r_im = (-torch.sin(th)).reshape(h * r_w, h * w) / sqrt_hw
        # inverse: constructive T = Re/Im(P @ M)/sqrt(hw) with
        #   P = Fh_inv ⊗ Fw_inv^T, M_id/M_mir: half -> full Hermitian spectrum
        fh = torch.complex(torch.cos(2.0 * math.pi * a.view(h, 1) * n1.view(1, h) / h),
                           torch.sin(2.0 * math.pi * a.view(h, 1) * n1.view(1, h) / h))
        fw = torch.complex(torch.cos(2.0 * math.pi * n2.view(w, 1) * n2.view(1, w) / w),
                           torch.sin(2.0 * math.pi * n2.view(w, 1) * n2.view(1, w) / w))
        P = torch.kron(fh, fw.t().contiguous())  # (h·w, h·w)
        m_id = torch.zeros(h * w, h * r_w, dtype=torch.float64)
        m_mir = torch.zeros(h * w, h * r_w, dtype=torch.float64)
        rows = (torch.arange(h).view(h, 1) * w + torch.arange(r_w).view(1, r_w)).flatten()
        cols = (torch.arange(h).view(h, 1) * r_w + torch.arange(r_w).view(1, r_w)).flatten()
        m_id[rows, cols] = 1.0
        n_neg = w - r_w
        if n_neg > 0:
            rm = (torch.arange(h).view(h, 1) * w + torch.arange(r_w, w).view(1, n_neg)).flatten()
            ai = ((h - torch.arange(h).view(h, 1)) % h).expand(h, n_neg).flatten()
            bi = (w - torch.arange(r_w, w).view(1, n_neg)).expand(h, n_neg).flatten()
            m_mir[rm, ai * r_w + bi] = 1.0
        t_re = (P.real @ (m_id + m_mir)) / sqrt_hw
        t_im = -(P.imag @ (m_id - m_mir)) / sqrt_hw
        # stack real/imag into single matrices (one matmul group per transform)
        R = torch.cat([r_re, r_im], dim=0).to(torch.float32).to(device)      # (2·h·r_w, h·w)
        T = torch.cat([t_re, t_im], dim=1).to(torch.float32).to(device)      # (h·w, 2·h·r_w)
        m = {
            "R": R, "R_hi": R.half(), "R_lo": (R - R.half().float()).half(),
            "T": T, "T_hi": T.half(), "T_lo": (T - T.half().float()).half(),
            "h": h, "w": w, "r_w": r_w,
        }
        _JOINT_CACHE[key] = m
        return m

    @staticmethod
    def _mm_hl(m_hi, m_lo, x_hi, x_lo):
        """(M_hi + M_lo) @ (x_hi + x_lo), fp16 operands, fp32 accumulate."""
        out = torch.empty((m_hi.shape[0], x_hi.shape[1]), dtype=torch.float32,
                          device=x_hi.device)
        torch.matmul(m_hi, x_hi, out=out)
        if x_lo is not None:
            tmp = torch.empty_like(out)
            torch.matmul(m_hi, x_lo, out=tmp)
            out += tmp
        tmp = torch.empty_like(out)
        torch.matmul(m_lo, x_hi, out=tmp)
        out += tmp
        return out
```

```python
        # ---- direct rfft2: (h*w, B*C) -> stacked (2*h*r_w, B*C) ----
        x2 = x32.permute(1, 2, 0, 3).reshape(h * w, B * C)
        x_hi = x2.half()
        x_lo = None
        if strict:
            x_lo = (x2 - x_hi.float()).half()
        X = self._mm_hl(m["R_hi"], m["R_lo"], x_hi, x_lo)
        hr = h * r_w
        Xr = X[:hr].reshape(h * r_w, B, C)
        Xi = X[hr:].reshape(h * r_w, B, C)

        # ---- complex multiply by the learned filter ----
        wr = weight[..., 0].reshape(h * r_w, 1, C)
        wi = weight[..., 1].reshape(h * r_w, 1, C)
        Yr = Xr * wr - Xi * wi
        Yi = Xr * wi + Xi * wr

        # ---- direct irfft2 ----
        ycat = torch.cat([Yr.reshape(h * r_w, B * C), Yi.reshape(h * r_w, B * C)], dim=0)
        y_hi = ycat.half()
        y_lo = (ycat - y_hi.float()).half()
        y = self._mm_hl(m["T_hi"], m["T_lo"], y_hi, y_lo)
        y = y.reshape(h, w, B, C).permute(2, 0, 1, 3).reshape(B, N, C)
        return y.to(dtype)
```

要点：

- `R`/`T` 是 `(2·h·r_w × h·w)` / `(h·w × 2·h·r_w)` 的实矩阵（实虚部堆叠），host 侧 float64 预计算、按 `(h,w,device)` 缓存；
- 批维 `B·C` 折到列上：一次 matmul 覆盖所有 batch/通道，避免逐维 transpose 拷贝；
- 精度靠 hi/lo 拆分（[precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）；逆变换操作数 `y_lo` 必须总是拆（[precision/fp16_operand_fp32_accum_hi_lo_split](../precision/fp16_operand_fp32_accum_hi_lo_split.md)）；
- 镜像/构造细节见 [precision/irfft2_inverse_full_spectrum_matrix](../precision/irfft2_inverse_full_spectrum_matrix.md)。`torch.fft` 不可用的证据见 [runtime/dav_m200_no_complex_fft](../runtime/dav_m200_no_complex_fft.md)。

### 验证

- 精度：50/50 PASS（fp32 例 maxabs ~1e-7；fp16 ≤6e-5；bf16 ≤2.4e-4）。
- 性能（同一 10 例固定子集、标准脚本）：相对分离式拼接路线 `geomean ≈ 11.03×`（单例 3.44×–22.47×，10/10 ≥1.0×）。

## 设计决策

- **为什么把批维折到列而不是行**：矩阵乘 `(2hr × hw) @ (hw × B·C)` 让 `R/T` 只随几何变化（可缓存），输入/输出沿列排列也便于 `reshape(h,w,B,C).permute(2,0,1,3)` 还原；若把 batch 放行，矩阵形状随 batch 变化，无法缓存。
- **为什么不用逐维分离式但把拷贝合并**：分离式每维的矩阵更小、FLOPs 更低，但 kernel 数与拷贝次数多；本算子规模小，启动/拷贝主导，FLOPs 不是矛盾。
- **为什么保留 hi/lo**：310P fp32 matmul 是 fp16 操作数 + fp32 累加；不做 hi/lo 达不到 fp32 门（见 [precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）。hi/lo 只增加 1–2 次小 matmul，相对 11× 的收益可忽略。
- **为什么矩阵缓存在 host 构建**：`kron`/三角函数的构建成本不应计入每次 forward；按 `(h,w,device)` 缓存，prefill 一次。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `49_GlobalFilter/model_new_ascendc.py`（联合矩阵实现）
  - `49_GlobalFilter/model.py`（可执行分离式参考）
  - `49_GlobalFilter/perf/delivery_row.md`、`49_GlobalFilter/OPTIMIZATION_STATE.md`
  - `49_GlobalFilter/precision/precision_global_filter.json`

## 完整代码

`_get_joint`/`_mm_hl`/forward 核心已在上文"解决配方"完整内联；`forward` 的 dtype 分派与 `strict` 判定：

```python
        dtype = x.dtype
        x32 = x.view(B, h, w, C).float()
        r_w = w // 2 + 1

        # NOTE: the frozen golden casts x to float() BEFORE building its cache
        # key, so the key dtype is ALWAYS float32 (the original dtype only
        # comes back in the final cast). Replicate exactly, otherwise the
        # random filter differs from the benchmark's for fp16/bf16 inputs.
        key = (dim, h, r_w, x.device, x32.dtype)
        ...
        m = self._get_joint(h, w, x.device)
        strict = dtype == torch.float32  # fp16/bf16 activations are fp16-exact
```

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11，device 3）的 GlobalFilter 实现、精度与标准 msprof 性能测量。

- 平台能力：torch.fft/complex 在 310P 上 ERR01007（详见 [runtime/dav_m200_no_complex_fft](../runtime/dav_m200_no_complex_fft.md)），分离式/联合式实矩阵 DFT 是唯一可行路线（来源平台：310p；证据等级：tool_observed）。
- 数学链路：构造式 T 对 `torch.fft.irfft2` 在 10 组几何上 `maxabs 2.98e-08–3.10e-06`；全链路（R+复乘+T）对冻结 golden `maxabs 4.1e-08–1.7e-07`（来源平台：310p；证据等级：tool_observed）。
- 精度：50/50 PASS（fp32 ~1e-7；fp16 ≤6e-5；bf16 ≤2.4e-4）（来源平台：310p；证据等级：tool_observed）。
- 性能（同一 10 例固定子集、相对可执行忠实分离式 DFT 拼接路线）：geomean **约 11.03×**，单例 3.44×–22.47×，10/10 ≥1.0×（来源平台：310p；证据等级：tool_observed）。

## 性能影响

同一算子内部两条路线的相对代价（参照路线 = 可执行忠实分离式 DFT 拼接；来源平台：310p；标准脚本 kernel 级 Task_Duration）：联合矩阵路线在 10 例固定子集上 geomean **约 11.03×**（单例 3.44×–22.47×）。收益来自 kernel 数/拷贝次数的数量级下降，而非 FLOPs。

## 失效边界

- `h·w` 大时联合矩阵是 `O((h·w)²)`：`R` 有 `2·h·r_w·h·w` 个元素，`P` 是 `(h·w)²`；本次迁移会话最大 `h·w=961`（P 约 15MB complex128），更大空间尺寸**未验证**，应改用分离式或两级小矩阵乘。
- 分离式与联合式的交叉点未测量；不能把"11×"当作大尺寸的通用预期。
- hi/lo 两项覆盖的动态范围有限；频谱幅值远超 fp16 范围时需要更多项或 fp32 载体。
- `platforms` 仅 `[310p]`；其他平台**未验证，推断可迁移**（实现语义与硬件无关，但 fp32 matmul 的输入精度策略可能不同）。
- 未决项（优先）：**测出联合式与分离式的交叉尺寸**（按 h·w 扫描），并给出大尺寸下的两级实现。

## 坏实践

- 在小张量线性变换上继续优化 FLOPs（如换更快的 FFT 算法）——瓶颈是启动/拷贝，不是乘加。
- 每次 forward 重新构建 `R/T`/`kron`——构建成本会吃掉收益，必须缓存。
- 逐维做 matmul 后逐维 transpose 回原布局——每个 transpose 都是一次全量拷贝。

## 误诊

- 误诊假设："分离式已经是小算子拼接的忠实基线，性能差距应该不大"——实际 kernel 数/拷贝主导，联合矩阵路线约 11×（证据等级：tool_observed）。
