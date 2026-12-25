---
title: 310P 没有 FFT 与 complex 计算：报 ERR01007，小尺寸用直 DFT 实矩阵乘替代
summary: 310P（dav-m200）上 complex dtype 计算与 torch.fft 全报 ERR01007 OPS feature not supported，rfft2 对 fp16 输入报 Unsupported dtype Half；view_as_complex 只是存储视图，参与计算仍报错；jit_compile=False 只推迟失败。替代是直 DFT 实矩阵乘，O(N²) 只适合小尺寸，大 FFT 没有可行路径。
use_when:
  - 迁移含频域计算的算子，冻结 golden 在 310P 设备端根本跑不起来
  - 错误信息提示 Please try again with jit_compile=False，按提示重试后依然失败
  - view_as_complex 构造张量成功，一参与复数运算就报错
  - 迁移前逐算子探测支持度，golden 或实现里有 torch.fft 链
platforms: [310p]
exec_model: []
scope: [host]
tags: [domain/migration, mechanism/platform-capability, symptom/device-error, technique/probe, tool/acl, tool/msprof, error/ERR01007, error/161002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/dav_m200_no_complex_fft.md
---

# 310P 没有 FFT 与 complex 计算：报 ERR01007，小尺寸用直 DFT 实矩阵乘替代

## 适用条件

- 310P（Ascend310P3，dav-m200，NpuArch 2002）上的算子迁移或能力评估，golden 或实现依赖 `torch.fft`、complex dtype 运算。结论在 CANN 9.0.0、torch 2.9.0+cpu、torch_npu 2.9.0.post2 上逐算子探针实测。
- 对照信号：同一探针里 unfold/fold/pool/conv/bmm/softmax/Linear 全部通过，说明失败只限 complex/FFT 一族，不是设备整体异常。
- 其他平台的 complex/FFT 支持范围不同，本卡结论未在其他平台验证，使用前先跑同样的探针。

## 要点

**用三行探针定能力边界。** 迁移前对可疑算子逐个探测，比整链跑完再看省得多：

```python
probe("torch.fft.rfft2 fp32", lambda: torch.fft.rfft2(xf, dim=(1, 2), norm="ortho"))
probe("view_as_complex", lambda: torch.view_as_complex(torch.randn(4, 5, 2, device=dev)))
probe("complex matmul fp32", lambda: torch.matmul(torch.randn(4, 5, dtype=torch.complex64, device=dev),
                                                  torch.randn(5, 6, dtype=torch.complex64, device=dev)))
```

310P 上的实测结果：rfft2、rfft2 加复数乘加 irfft2 的整链、复数 matmul 全部报 `Current settings do not support Complex dtype. Please try again with jit_compile=False. ... ERR01007 OPS feature not supported`；rfft2 对 fp16 输入报 `Unsupported dtype Half`；`view_as_complex` 通过。

**三个易错点。** `view_as_complex` 的通过只是把 (…,2) 实张量重解释成 complex64 的存储视图，不执行计算，一参与复数运算仍命中 complex dtype gate；按报错提示改 `jit_compile=False` 只是把失败推迟到别处（既有记录是落到 `aclnnMatmul` 报 161002），没有产生可用路径；ERR01007 是平台 op 能力缺失，换 torch 版本或编译选项不会改变。

**替代做法：直 DFT 实矩阵乘。** 用实数运算精确实现同一数学，不做近似：

- 前向 rfft2（ortho 归一化）：`X = R @ x_vec`，`R[(a,b),(n1,n2)] = e^{-2πi(a·n1/h + b·n2/w)} / √(h·w)`；复数矩阵拆成实虚两张实张量并堆叠成单矩阵 `R = cat([cosθ, -sinθ], dim=0) / √(h·w)`，形状 (2·h·r_w, h·w)。
- 逆变换 irfft2：`T` 由 `kron(Fh_inv, Fw_inv^T)` 与 Hermitian 镜像选择矩阵构造，`y = T_re @ Yr + T_im @ Yi`；偶数 w 的镜像范围是 `b ≤ w - r_w`。
- 复数乘拆实虚：`Yr = Xr*wr - Xi*wi`，`Yi = Xr*wi + Xi*wr`。
- 矩阵元素在 host 侧 float64 预计算，按 (h, w, device) 缓存；批维 B·C 折到 matmul 的列上一次覆盖。

**精度真值与性能基线分开设计。** 精度真值用 CPU 上执行的冻结 golden（fp32 rfft2/irfft2 在 CPU 完全可用）；性能基线必须是设备侧可执行的忠实直 DFT 拼接，因为 msprof 采不到 CPU 上的 kernel，CPU 参考时间无意义。实测一个 FFT 类算子精度 50/50 通过（CPU golden 口径），性能相对忠实分离式 DFT 拼接约 11.03 倍（10 例固定子集）。

**尺寸边界。** 直 DFT 的复杂度是每维 O(N²)，只适合小尺寸；实测工程里最大 h·w=961。h·w 上千的场景没有可行路径，如实上报不可行，不要用截断频谱或降采样的近似 FFT 硬凑，那会改变语义、过不了精度验收。

## 验证与边界

- 探针结果、精度 50/50 与 11.03 倍均为 310P 单设备实测（CANN 9.0.0，torch_npu 2.9.0.post2）；性能倍数的参照是忠实分离式 DFT 拼接，不是原始 torch.fft（它在设备上不可执行，没有可比基线）。
- 复数卷积、复数矩阵乘等其他 complex 计算不可用的判断来自同一 complex dtype gate，未逐一枚举，遇到时先用探针确认。
- `jit_compile=False` 落到 `aclnnMatmul` 161002 来自项目内既有记录，本次实测未复验该落点。
- 本卡结论绑定 310p；其他平台的 complex/FFT 能力不同且未验证，不要照搬"没有 FFT"的结论。

## 来源与关联

- 来源：dav_m200_no_complex_fft.md（`ops/ascendc/runbooks/runtime/`），支持 ERR01007 判别、三个易错点、直 DFT 配方、精度与性能数字及其限定。
- 310P 缺 DataCopyPad 时的替代决策见 [310P 无 DataCopyPad 的替代](../../implementation/data-movement/datacopypad-fallback-replacement.md)。
- 310P 上 fp32 矩阵乘的内部量化与逐 op 舍回见 [310P 参考算术量化到 fp16](../../precision/verification/vendor-ref-quantized-fp16.md)。
