---
type: "Runbook"
title: DFT 逆变换需全网格 W，不能用半谱 R 转置
description: 49_GlobalFilter 的直调 DFT 逆变换误用半谱矩阵 R 的转置做 GEMM，输出全错；补一张 h*w × h*w 的全网格逆矩阵 W 后 fp32 maxabs 降到 1.9e-7。补充实例：rfft2 镜像范围/符号 + kron 构造逆变换 T
tags: [task.debugging, topic.precision, topic.compute.composite, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# DFT 逆变换需全网格 W，不能用半谱 R 转置

## 现象

整改 `49_GlobalFilter`（L4 的 2D DFT 滤波算子，310P 上 `torch.fft` 不可用，改成直调 DFT/IDFT + 自研 AscendC kernel）时，第一版用两张矩阵实现：

- 正变换：`R[(a,b),(n1,n2)] = e^{-2πi(a*n1/h + b*n2/w)} / sqrt(h*w)`，形状 `[2*h*r_w, h*w]`（实部/虚部两半，`r_w=w/2+1` 是半谱列数）；
- 逆变换：直接拿 `R` 的转置 `R^T` 做 `R^T @ M`，再做 hi/lo 三分块累加。

第一轮精度测试 case 0（fp32，`x=[2,49,32]`, h=7,w=7）输出：

```text
case  0 float32   x=[2, 49, 32] h=7 w=7 FAIL matched=0.0000 maxabs=3.275e-01 MERE=6.153e+05 viol=3094
TOTAL 0/1 PASS
```

`matched=0`、`MERE 6e5` 说明输出不是“差一点”，而是结构上就不对。逐段调试显示：输入的 `Xr/Xi` 在 forward 后与参考对得上（修正其他 bug 后），但 `mre/mim`（复数乘结果）和最终 `Y` 大面积错误；逆变换的几何关系不成立。

## 适用场景

- 工程形态：kernel 直调；在 310P 上用自研 AscendC kernel 做 DFT/IDFT（`torch.fft`/`aclnn` FFT 在 dav-m200 不可用）。
- API 路径：`MatmulImpl`（NN/AT 变体）+ 平台 `Sin/Cos` 生成 DFT 表；host 的 hi/lo fp16 三分块 GEMM。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：same_operator（49_GlobalFilter 的 DFT 结构）；对一般 DFT 实现可参考。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：一维/多维 FFT 的其他实现、使用 FFT 库的平台不适用。

## 根因

2D 实输入 DFT 的**正变换**可以只算半谱：对实数输入，输出满足 Hermitian 对称，`w` 方向只保留 `r_w = w/2+1` 个频率即可重建全部信息。因此 forward 矩阵 `R` 的形状是 `[2*h*r_w, h*w]`（行按 `(a,b)`，列按 `(n1,n2)`），这是合法的。

但**逆变换**不是 `R^T @ M`：`M` 只有半谱（`h*r_w` 行），`R^T` 是 `[h*w, 2*h*r_w]`，乘出来只是“正频率部分的贡献”，缺少负频率（Hermitian 镜像）的共轭项。要得到完整的实信号，必须用一张**全网格** `[h*w, h*w]` 的逆矩阵 `W[(n1,n2),(k1,k2)]`，其中已经包含正/负频率的贡献（等价于把 Hermitian 镜像折叠进 `W` 的虚部符号里）。

第一版用 `R^T`，相当于只做了半个逆变换，输出自然全错；错误幅度与信号同量级（maxabs 0.327，信号约 0.3），符合“缺一半频率分量”的结构性错误。

## 解决配方

### 1）kernel 侧：同一张表同时产出半谱 R 和全网格 W

`GfTables` 增加 `wre/wim` 两个输出，`EmitRow` 复用于两张表：

```cpp
// one row of cos/-sin over the n columns: angle = x1*(col/w) + x2*(col%w)
__aicore__ inline void EmitRow(int64_t row, float x1, float x2, int64_t dstRow,
                               const GlobalTensor<float> &rg, const GlobalTensor<float> &ig)
{
    for (int32_t off = 0; off < n_; off += CHUNK) {
        const int32_t m = (n_ - off < CHUNK) ? (n_ - off) : CHUNK;
        VToMte2();
        DataCopy(a_, n1_[off], m);
        Mte2ToV();
        Muls(a_, a_, x1, m);
        DataCopy(t_, n2_[off], m);
        Mte2ToV();
        Muls(t_, t_, x2, m);
        Add(a_, a_, t_, m);
        PipeBarrier<PIPE_ALL>;
        SinCosPoly(s_, u_, a_, t_, c_, i_, m);
        Muls(u_, u_, scale_, m);
        Muls(s_, s_, -scale_, m);
        PipeBarrier<PIPE_ALL>;
        VToMte3();
        DataCopy(rg[dstRow * n_ + off], u_, m);
        DataCopy(ig[dstRow * n_ + off], s_, m);
        Mte3ToV();
    }
    (void)row;
}
```

`Process` 里先产半谱 R（`rows = h*rw`），再产全网格 W（`rowsW = n`，即 `h*w` 行）：

```cpp
// (1) half-spectrum forward matrix R: row (a*rw+b)
const int64_t rows = h_ * rw_;
for (int64_t r = GetBlockIdx(); r < rows; r += GetBlockNum()) {
    const int64_t aa = r / rw_, bb = r % rw_;
    const float ca = 6.283185307179586f * static_cast<float>(aa) / static_cast<float>(h_);
    const float cb = 6.283185307179586f * static_cast<float>(bb) / static_cast<float>(w_);
    EmitRow(r, ca, cb, r, reGM_, imGM_);
}
// (2) full-grid inverse matrix W: row (n1*w+n2), columns k=(k1,k2)
const int64_t rowsW = n_;
for (int64_t r = GetBlockIdx(); r < rowsW; r += GetBlockNum()) {
    const int64_t a1 = r / w_, a2 = r % w_;
    const float ca = 6.283185307179586f * static_cast<float>(a1) / static_cast<float>(h_);
    const float cb = 6.283185307179586f * static_cast<float>(a2) / static_cast<float>(w_);
    EmitRow(r, ca, cb, r, wreGM_, wimGM_);
}
```

### 2）host 侧：逆变换改成 `Wre @ Mre + Wim @ Mim`（6 个 hi/lo 项，全部加）

before（用半谱 R 的转置）：

```cpp
// y = R^T·Mre (hi/lo, 6 terms)
gemm_at(rreH, mreH, Y, N, BC, rows);
gemm_at(rreH, mreL, tmp, N, BC, rows);
axpy(tmp, Y, 1.0f);
gemm_at(rreL, mreH, tmp, N, BC, rows);
axpy(tmp, Y, 1.0f);
gemm_at(rimH, mimH, tmp, N, BC, rows);
axpy(tmp, Y, -1.0f);
...
```

after（全网格 W，NN，所有项为正）：

```cpp
// y = Wre@Mre + Wim@Mim  (full grid, hi/lo)
at::Tensor wH = at::empty({N, N}, kF16), wL = at::empty({N, N}, kF16);
split(wre, wH, wL);
at::Tensor wiH = at::empty({N, N}, kF16), wiL = at::empty({N, N}, kF16);
split(wim, wiH, wiL);
at::Tensor Y = at::empty({N, BC}, kF32);
gemm_nn(wH, mreH, Y, N, BC, N);
gemm_nn(wH, mreL, tmp, N, BC, N);
axpy(tmp, Y, 1.0f);
gemm_nn(wL, mreH, tmp, N, BC, N);
axpy(tmp, Y, 1.0f);
gemm_nn(wiH, mimH, tmp, N, BC, N);
axpy(tmp, Y, 1.0f);
gemm_nn(wiH, mimL, tmp, N, BC, N);
axpy(tmp, Y, 1.0f);
gemm_nn(wiL, mimH, tmp, N, BC, N);
axpy(tmp, Y, 1.0f);
```

### 3）配套的符号修复

`GfAdd` 原实现只做 `dst += src`，忽略了 `axpy` 的 `-1` scale，导致负项被当成正项加。改成带 scale 的 signed add：

```cpp
// GfAdd::Init(src, dst, total, scale, pipe); Process(): dst += src * scale
Muls(t_, s_, scale_, m);
Add(d_, d_, t_, m);
```

（本卡的核心根因是逆变换矩阵几何；signed add 是同轮发现的配套缺陷，若只改 W 不改符号，虚部项仍会错。）

## 设计决策

- 选择“两张表（半谱 R + 全网格 W）”而不是“在 host 里把半谱镜像成完整谱”：镜像逻辑在 host 上要处理共轭/负频率的索引，容易出错且多一次大张量拷贝；kernel 里直接生成 W 与 R 共用 `EmitRow`，代码路径一致。
- 选择 `gemm_nn` 而不是 `gemm_at`：W 是 `[n,n]`、按行主序存储，NN 直接匹配；AT 需要转置 A，反而增加一次布局转换。
- 保留 hi/lo 三分块：49 的 golden 真值是 CPU fp32，三分块把 fp32 乘积的精度补回来；全网格 W 只是几何正确，精度仍靠 hi/lo。

## 预防

- 实输入 DFT 的“半谱”只适用于正变换；逆变换必须显式包含 Hermitian 镜像，或用全网格逆矩阵。
- 写 DFT/IDFT 时先把矩阵形状写成注释：forward `[2*h*rw, n]`，inverse `[n, n]`；如果 inverse 的 A 是 `[n, 2*h*rw]`，基本可以判定缺负频率。
- 逆变换的符号要单独验证：`sin` 项的符号、`axpy` 的 scale 是否被 kernel 忽略。

## 验证信号

来源：在 310P 上运行 `49_GlobalFilter` 的官方 precision runner（npubench-precision/v1 口径），对比 device golden。

- before：case 0 `matched=0.0000 maxabs=3.275e-01 MERE=6.153e+05 viol=3094`，`TOTAL 0/1 PASS`（来源平台：310p；证据等级：tool_observed）。
- 修完全网格 W + signed add 后：case 0 `matched=0.9955 maxabs=1.900e-07 MERE=6.535e-06 viol=0`，case 1 `1.0000 / 6.104e-05 / 5.485e-06`，case 2 `1.0000 / 2.441e-04 / 2.835e-06`，case 3 `0.9938 / 1.788e-07 / 4.170e-06`，`TOTAL 4/4 PASS`（来源平台：310p；证据等级：tool_observed）。
- 最终 50 例全量连续三次 `TOTAL 50/50 PASS`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡针对 2D 实输入 DFT（`rfft2/irfft2` 语义）；复数输入、1D DFT、其他维度的索引顺序需要重新推导。
- 全网格 W 的内存是 `n×n`（n=h*w，最大 961），fp32/fp16 表会占几十 MB；如果 n 更大，需要分块或流式生成，本 trace 未验证。
- 未验证其他 shape 的 `h/w` 与 `r_w` 边界（h=1、w=1、奇数 w 等）。

### 未决项

1. 把“forward 半谱 / inverse 全网格”的矩阵形状与 Hermitian 镜像关系写成单元测试，防止后续重构再次误用 `R^T`。
2. 验证 n 更大（>1024）时全网格 W 的显存/性能，必要时改成按行块生成。
3. 确认 signed add 的 `scale` 在 hi/lo 六个项中的符号组合是否对所有 case 都正确（本 trace 只覆盖 50 个 case）。

## 坏实践

- 用正变换的半谱矩阵转置直接当逆变换矩阵。
- 只修矩阵几何、不修 `axpy` 的符号（kernel 的 add 忽略 scale）。
- 把“输出全错、MERE 巨大”归因于精度/量化，而不是先检查线性代数的形状与频率覆盖。

## 误诊

- 误诊为“hi/lo 三分块精度不够”：三分块的残差是 `lo·lo` 量级（约 5e-7），远小于观测到的 1e-1；真正的问题是缺负频率。
- 误诊为“GEMM 的 A/B 布局错”：把 `R^T` 换成全网格 W 后，同一套 GEMM 布局就对了。
- 误诊为“Sin/Cos 表精度”：表精度是后续另一个问题（见 precision-02），在本轮不是主因。

## 补充实例：rfft2 镜像范围/符号 + kron 构造逆变换 T

### 现象

在 310P 上实现 GlobalFilter 的 `torch.fft.rfft2/irfft2` 替代路线时（平台不支持 complex/FFT，见 [runtime/dav_m200_no_complex_fft](../runtime/dav_m200_no_complex_fft.md)），逆变换被写成"半谱 → 全谱 Hermitian 镜像 → 联合实矩阵 `T` 一次乘出"。CPU 上与冻结 golden 的对拍一开始就全错：

```
B=2 N=49 C=32 h=7 w=7:   joint maxabs=1.006e-01 rel=8.57e-01
B=1 N=403 C=32 h=31 w=13: joint maxabs=1.171e-01 rel=9.50e-01
B=4 N=667 C=512 h=23 w=29: joint maxabs=1.525e-01 rel=9.61e-01
```

相对误差 ~0.86–0.96（几乎完全错）。先怀疑矩阵的 reshape/permute 布局，逐个几何排查后确认：**前向 `R` 矩阵正确（对 `rfft2` 差 1e-7），错的是逆变换 `T` 的闭式推导**。手推的系数有两处问题：

1. **镜像范围**：对于 `k2 ≥ r_w`，全谱 `X_full[k1,k2] = conj(X[(h-k1)%h, w-k2])`；镜像源列 `b = w-k2` 的范围是 `1 ≤ b ≤ w - r_w`。偶数 `w` 时 `w - r_w = w/2 - 1`，**不等于 `w//2`**（例：w=6，r_w=4，镜像 b∈[1,2]，而 `w//2=3` 多算了一列）。
2. **共轭符号**：`conj(X)` 不改实部、**翻转虚部**；因此全谱虚部是 `M_id·Xi − M_mir·Xi`，不是 `M_id + M_mir`。闭式里写成 `+mask·sin(th2)` 的项符号不对。

即使修了这两处，闭式仍有布局/符号的耦合风险（本次迁移会话 反复两次仍错）。最终改用**构造式**：从 `P = Fh_inv ⊗ Fw_inv^T`（Kronecker）与镜像选择矩阵 `M_id/M_mir` 直接生成 `T`，用数值对拍验收。

### 适用场景

- 工程形态：B 类小算子拼接中，用实矩阵乘实现 `rfft2/irfft2` 的**逆变换**（含 Hermitian 镜像）。
- API 路径：`torch.kron`、`torch.complex`（仅 host 侧 float64 预计算）、`torch.matmul`；device 端只跑实数矩阵乘。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2（矩阵在 host 预计算，结论本身与设备无关）。
- 适用粒度：`operator_family`（所有需要 rfft2/irfft2 语义的实矩阵实现）。
- 路线优先级：`recommended_fastpath`——用 kron 构造 + 数值对拍，不要手推闭式。
- 明确不适用/未验证场景：前向 `rfft2` 的 `R` 矩阵没有镜像项，闭式 `e^{-iθ}` 直接对拍即可，不需要本构造；`h*w` 很大时 `kron` 的 `O((h·w)^2)` 内存不可行（本次迁移会话最大 h·w=961，约 15MB complex128；更大空间尺寸未验证）。

### 根因

**irfft2 的半谱→全谱映射是"共轭镜像"，其索引范围与符号在闭式系数中极易写错。** 正确的镜像映射（k2 方向）：

- 直接项：`X_full[k1, k2] = X[k1, k2]`（`k2 < r_w`）；
- 镜像项：`X_full[k1, k2] = conj(X[(h-k1)%h, w-k2])`（`k2 ≥ r_w`），等价地，源列 `b = w-k2 ∈ [1, w-r_w]`、源行 `a = (h-k1)%h`。

于是 `y = (1/√(h·w))·Re(P·X_full)`，其中 `P = Fh_inv ⊗ Fw_inv^T`（`vec(Fh·X·Fw) = (Fh ⊗ Fw^T)·vec(X)`，`F_inv = e^{+iθ}`）。把 `X_full` 拆成实/虚部：

- `X_full_re = (M_id + M_mir)·Xr`
- `X_full_im = (M_id − M_mir)·Xi`（共轭翻转虚部）
- `y = (1/√(h·w))·[P_re·X_full_re − P_im·X_full_im]`

即 `T_re = P_re·(M_id+M_mir)/√(h·w)`、`T_im = −P_im·(M_id−M_mir)/√(h·w)`，且 `y = T_re·Yr + T_im·Yi`。构造式把这个映射写成显式矩阵，任何符号/范围错误都会在数值对拍里立刻暴露。

### 解决配方

#### before：手推闭式（镜像范围用 w//2、虚部符号错）

```python
        # inverse: T[(n1,n2),(a,b)] = e^{+iθ1} + [1<=b<=w//2]·e^{+iθ2}, scaled 1/(h·w)
        th1 = 2.0 * math.pi * (
            a.view(1, 1, h, 1) * n1.view(h, 1, 1, 1) / h
            + b.view(1, 1, 1, r_w) * n2.view(1, w, 1, 1) / w)
        a2 = ((h - a) % h).view(1, 1, h, 1)
        b2 = (w - b).view(1, 1, 1, r_w)
        th2 = 2.0 * math.pi * (
            a2 * n1.view(h, 1, 1, 1) / h + b2 * n2.view(1, w, 1, 1) / w)
        mask = ((b >= 1) & (b <= w // 2)).to(torch.float64).view(1, 1, 1, r_w)
        scale = 1.0 / (h * w)
        t_re = (torch.cos(th1) + mask * torch.cos(th2)).reshape(h * w, h * r_w) * scale
        t_im = (torch.sin(th1) + mask * torch.sin(th2)).reshape(h * w, h * r_w) * scale
```

#### after：kron 构造（最终版，verbatim）

```python
        # inverse: constructive T = Re/Im(P @ M)/sqrt(hw) with
        #   P = Fh_inv ⊗ Fw_inv^T   (vec(Fh X Fw) = (Fh ⊗ Fw^T) vec(X), F_inv = e^{+iθ})
        #   M_id/M_mir: half-spectrum -> full Hermitian spectrum; the conjugate
        #   mirror flips the sign of the imaginary part.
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
```

最终 `T = cat([t_re, t_im], dim=1)`（`(h·w, 2·h·r_w)`），逆变换 `y = T @ [Yr; Yi]`（实虚部堆叠、批维折到列上）。

#### 验证

`T` 对 `torch.fft.irfft2` 的逐几何对拍（float32 矩阵）：

```
h=7 w=7: T maxabs 4.768e-07
h=4 w=6: T maxabs 3.576e-07      ← 偶数 w，镜像范围坑在此暴露
h=11 w=7: T maxabs 4.768e-07
h=2 w=2: T maxabs 2.980e-08      ← 无镜像
h=1 w=5: T maxabs 1.192e-07
h=3 w=2: T maxabs 1.192e-07
h=7 w=11: T maxabs 7.153e-07
h=31 w=13: T maxabs 1.192e-06
h=23 w=29: T maxabs 1.907e-06
h=31 w=31: T maxabs 3.099e-06
```

全链路（R + 复乘 + T）与冻结 golden 的对拍：`maxabs 4e-08–1.7e-07`（相对 3e-07–1.2e-06）。

### 设计决策

- **为什么用构造式而不是继续修闭式**：闭式把"镜像范围、共轭符号、行列布局"三者耦合在一个表达式里，本次迁移会话 两次修正后仍错；构造式把语义拆成 `P`（纯频域相位）与 `M`（纯索引选择），任何一处错都能被数值对拍定位。
- **为什么 host 侧用 float64 预计算再转 fp32**：矩阵元素是三角函数，float64 预计算避免矩阵自身的舍入，转换后 fp32 的误差在本次迁移会话的 1e-6 量级可接受（fp32 门 1.2e-4）。
- **为什么先验证 R 再验证 T**：R 没有镜像项，先确认前向正确可以把"布局错误"与"镜像错误"分开。
- **为什么 `P = kron(fh, fw.t())`**：`vec(Fh·X·Fw) = (Fh ⊗ Fw^T)·vec(X)` 是标准恒等式；`Fw.t()` 需 `.contiguous()`（`kron` 对非连续输入会报 view 错误）。

### 系统信息

- 平台：Ascend310P3（dav-m200）；矩阵 host 预计算（float64 → float32），device 只做实数 matmul。
- 相关文件：
  - `49_GlobalFilter/model_new_ascendc.py`（`_get_joint` 的最终构造）
  - `49_GlobalFilter/precision/debug_gf.py`（R/T 逐级对拍）
  - `49_GlobalFilter/model.py`（可执行分离式参考，镜像修复版）

### 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11）的 GlobalFilter 实现调试（CPU 对拍与设备精度运行）。

- 闭式错误：全链路 `rel=0.86–0.96`；`h=2,w=2`（无镜像）也错，说明基础项也有问题（来源平台：310p；证据等级：tool_observed）。
- 构造式 T 对 `irfft2`：10 组几何 `maxabs 2.98e-08–3.10e-06`（含偶数 w、w=2、h=1、大 h·w）（来源平台：310p；证据等级：tool_observed）。
- 全链路与冻结 golden：`maxabs 4.1e-08–1.7e-07`、相对 3e-07–1.2e-06（来源平台：310p；证据等级：tool_observed）。
- 最终整算子精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- `kron` 的内存是 `O((h·w)^2)`：本次迁移会话最大 `h·w=961`（约 15MB complex128）可行；更大的空间尺寸（如 h·w ≥ 4096）会到 GB 级，**未验证**，此时应改为两级小矩阵乘而不是显式 kron。
- 前向 R 的闭式在 `h`/`w` 极大时同样有内存问题（`2·h·r_w × h·w`），未验证。
- `platforms` 仅 `[310p]`；但本结论是纯数学/实现语义，与硬件无关（**未验证，推断可迁移**）。
- 未决项（优先）：**为 h·w 较大的场景设计两级（分离式）逆变换**并验证与 kron 构造的等价性，避免显式全谱矩阵。

### 坏实践

- 手推镜像闭式后只对拍奇数 `w` 的几何（`w=7` 时 `w//2 == w-r_w`，掩盖范围错误）；必须覆盖偶数 `w`（如 `w=6`、`w=2`）。
- 闭式里把"实部镜像"和"虚部共轭"用同一个 mask/符号处理——共轭会翻转虚部符号，两者不能共用一套系数。
- 用非连续矩阵直接 `torch.kron`（报 `view size is not compatible ...`）；对 `Fw.t()` 先 `.contiguous()`。

### 误诊

- 误诊假设："全链路错是 reshape/permute 布局问题"——隔离测试里确实有一处测试脚本的 permute 写错（`Y.real.permute(2,0,1,3)` 应为 `permute(1,2,0,3)`），修正后仍错，才转向镜像系数本身（证据等级：tool_observed）。
- 误诊假设："`h=2,w=2` 无镜像，错误一定来自布局"——无镜像时闭式的基础项也错（系数符号），说明不能只用"有镜像的几何"调试（证据等级：tool_observed）。
