---
type: "Runbook"
title: "310P 无 FFT — 直 DFT 实矩阵乘替代（ERR01007）"
description: dav-m200 的 complex dtype/FFT 全部报 ERR01007（rfft2 fp16 也不支持）；torch.fft 类算子须改直 DFT 实矩阵乘（R/T 联合矩阵），参考在 CPU 执行。
tags: [task.migration, task.design, topic.implementation.error_handling, topic.compute.elementwise.math_function, topic.architecture]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# 310P 无 FFT — 直 DFT 实矩阵乘替代（ERR01007）

## 现象

在 310P（Ascend310P3 / dav-m200，device 3，CANN 9.0.0 / torch_npu 2.9.0）上为 4 个算子做迁移前的 NPU op 支持探针（`npu_support_probe.py`，逐 op 打印 PASS/FAIL）。所有 CV 类 op（unfold/fold/pool/conv/bmm/softmax/linear）都 PASS，但 FFT 相关全部失败：

```
torch.fft.rfft2 fp32                       | FAIL | RuntimeError: Current settings do not support Complex dtype. Please try again with jit_compile=False. [ERROR] 2026-11-10-17:48:34 (PID:1156088, Device:0, RankID:-1) ERR01007 OPS feature not supported
fft chain | FAIL | Current settings do not support Complex dtype. Please try again with jit_compile=False.
[ERROR] 2026-11-10-17:48:34 (PID:1156088, Device:0, RankID:-1) ERR01007 OPS feature not supported
view_as_complex                            | PASS | shape=(4, 5) dtype=torch.complex64 device=npu:0
complex matmul fp32                        | FAIL | RuntimeError: Current settings do not support Complex dtype. Please try again with jit_compile=False. [ERROR] ... ERR01007 OPS feature not supported
rfft2 fp16 input                           | FAIL | RuntimeError: Unsupported dtype Half
```

而 GlobalFilter 的冻结 golden 正是 `torch.fft.rfft2` + 复数乘 + `torch.fft.irfft2`（`49_GlobalFilter.py` 第 35–50 行）。这意味着：**该 golden 在 310P 上根本不可执行**，必须为精度与性能分别设计替代路径。

## 适用场景

- 工程形态：B 类小算子拼接迁移，输入 golden 依赖 `torch.fft`/complex dtype。
- API 路径：`torch.fft.rfft2/irfft2/fft2`、`torch.view_as_complex`、complex `matmul`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200，NpuArch 2002）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`platform_wide`（310P 的 complex/FFT 能力边界）。
- 路线优先级：`recommended_fastpath`——小尺寸 FFT 用**直 DFT 实矩阵乘**；大尺寸 FFT 无可行路径时如实报 `BLOCKED`。
- 明确不适用/未验证场景：直 DFT 的复杂度是每维 `O(N²)`，`h·w` 大时不可行（本次迁移会话最大 `h·w=961`）；其他 complex 算法（复数卷积、复数矩阵乘）同样不可用，未逐一枚举。

## 根因

**dav-m200 不支持 complex dtype 的算子执行，也不支持 `torch.fft`。** 具体表现：

- 任何 complex dtype 的计算 op（包括 `rfft2`、complex matmul）走 complex dtype gate → `ERR01007 OPS feature not supported`；错误信息里建议的 `jit_compile=False` 只是把失败推迟到别处（项目内既有知识卡 `pb_128` 记载会落到 `aclnnMatmul 161002`）。
- `torch.view_as_complex` 能 PASS，但它只是把 `(…,2)` 实张量重解释为 complex64 的**存储视图**，不做计算；一旦参与 complex 运算仍会命中 gate。
- `rfft2` 对 fp16 输入直接 `Unsupported dtype Half`。

因此依赖 FFT 的算子只能走"用实数运算实现同一数学"的路线：直 DFT（预计算 `R/T` 实矩阵 + 复数用实虚部对表示）。

## 判别方法（诊断规则）

**触发**：golden/实现中出现 `torch.fft.*`、complex dtype 张量参与计算、或 `view_as_complex` 后做 complex 运算。

**探针**（可执行，取自 `npu_support_probe.py` 的 FFT 段，verbatim）：

```python
    # --- GlobalFilter: FFT path ---
    xf = torch.randn(2, 7, 7, 32, device=dev, dtype=torch.float32)
    probe("torch.fft.rfft2 fp32", lambda: torch.fft.rfft2(xf, dim=(1, 2), norm="ortho"))
    try:
        xff = torch.fft.rfft2(xf, dim=(1, 2), norm="ortho")
        w = torch.randn(7, 4, 32, 2, device=dev, dtype=torch.float32)
        wc = torch.view_as_complex(w)
        probe("complex mul", lambda: xff * wc)
        probe("torch.fft.irfft2 fp32", lambda: torch.fft.irfft2(xff * wc, s=(7, 7), dim=(1, 2), norm="ortho"))
    except Exception as e:  # noqa: BLE001
        print(f"fft chain | FAIL | {e}")
    probe("view_as_complex", lambda: torch.view_as_complex(torch.randn(4, 5, 2, device=dev, dtype=torch.float32)))
    probe("complex matmul fp32", lambda: torch.matmul(
        torch.randn(4, 5, dtype=torch.complex64, device=dev),
        torch.randn(5, 6, dtype=torch.complex64, device=dev)))
    probe("rfft2 fp16 input", lambda: torch.fft.rfft2(xf.half(), dim=(1, 2), norm="ortho"))
```

**观测**：上述 5 条 FAIL 输出（ERR01007 / Unsupported dtype Half），`view_as_complex` PASS。

**解释**：complex dtype 的计算能力缺失；`view_as_complex` 的 PASS 是假象（只是存储视图）。因此：

1. **精度**：冻结 golden 在设备上不可执行 → binding truth 用 CPU 上执行的冻结 `Model`（fp32 rfft2/irfft2 在 CPU 完全可用）。
2. **性能基线**：B 类要求"可执行的忠实小算子拼接"→ 用直 DFT 实矩阵乘实现同一数学（分离式或联合矩阵），作为 ref；实现侧再做优化（见 [performance/joint_dft_matrix_batch_fold](../performance/joint_dft_matrix_batch_fold.md)）。

## 解决配方

直 DFT 的核心替换（完整实现见 [performance/joint_dft_matrix_batch_fold](../performance/joint_dft_matrix_batch_fold.md) 与 [precision/irfft2_inverse_full_spectrum_matrix](../precision/irfft2_inverse_full_spectrum_matrix.md)）：

```python
# 前向 rfft2（ortho）：X = R @ x_vec，R[(a,b),(n1,n2)] = e^{-2πi(a·n1/h + b·n2/w)} / √(h·w)
# 复数用实/虚部两张实张量表示并堆叠成单矩阵：
#   R = cat([cos(θ), -sin(θ)], dim=0) / √(h·w)      # (2·h·r_w, h·w)
# 逆变换 irfft2：T 由 kron(Fh_inv, Fw_inv^T) 与 Hermitian 镜像选择矩阵构造
#   y = T_re @ Yr + T_im @ Yi
# 复数乘：Yr = Xr*wr - Xi*wi；Yi = Xr*wi + Xi*wr
```

要点：

- 矩阵元素 host 侧 float64 预计算、按 `(h,w,device)` 缓存；
- 批维 `B·C` 折到 matmul 的列上，一次覆盖；
- 精度靠 hi/lo 拆分（[precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact](../precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md) / [precision/fp16_operand_fp32_accum_hi_lo_split](../precision/fp16_operand_fp32_accum_hi_lo_split.md)）；
- 镜像与符号细节见 [precision/irfft2_inverse_full_spectrum_matrix](../precision/irfft2_inverse_full_spectrum_matrix.md)（偶数 w 的镜像范围是 `b ≤ w-r_w`）。

### 验证

- 探针：FFT/complex 全部 ERR01007；CV op 全部 PASS（来源见验证信号）。
- GlobalFilter 精度 50/50（CPU golden 为 binding truth）；性能相对"可执行忠实分离式 DFT 拼接"约 11.03×（10 例固定子集）。

## 设计决策

- **为什么不让 golden 在 CPU 上算完再把结果搬到设备**：精度可以（CPU 即 binding truth），但性能基线不能用 CPU（msprof 看不到设备 kernel，ref 时间无意义）；性能基线必须是可执行的设备侧忠实拼接。
- **为什么不近似 FFT（如只取低频）**：会改变语义、过不了精度门，也违反"不用近似/伪造数据硬凑"的迁移纪律；直 DFT 是精确的数学等价。
- **为什么选择实矩阵乘而不是自研 FFT kernel**：本次迁移会话的尺寸极小（`h·w` 几十到几百），直 DFT 的 `O(N²)` 可接受；自研 FFT kernel 的成本/风险远高于收益。大尺寸场景应报 `BLOCKED` 而不是硬做。

## 系统信息

- 平台：Ascend310P3（dav-m200，NpuArch 2002），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `50_HaloAttention/probes/npu_support_probe.py`（FFT/complex 探针）
  - `49_GlobalFilter.py`（冻结 golden，torch.fft 路径）
  - `49_GlobalFilter/model.py`（可执行忠实分离式 DFT 参考）
  - `49_GlobalFilter/model_new_ascendc.py`（联合 DFT 矩阵实现）
  - `49_GlobalFilter/precision/run_precision.py`（CPU binding truth）

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-10/11，device 3）的 op 支持探针、GlobalFilter 精度与性能测量。

- 探针（device 3）：`torch.fft.rfft2 fp32 FAIL ... ERR01007 OPS feature not supported`；`complex matmul fp32 FAIL ... ERR01007`；`rfft2 fp16 input FAIL Unsupported dtype Half`；`view_as_complex PASS`（来源平台：310p；证据等级：tool_observed）。
- 对照：同探针中 `F.unfold/F.fold/avg_pool/adaptive_avg_pool/bmm/softmax/Linear/conv2d` 全部 PASS（来源平台：310p；证据等级：tool_observed）。
- GlobalFilter：精度 50/50（CPU golden）；性能相对可执行忠实分离式 DFT 拼接约 11.03×（10 例固定子集）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 直 DFT 的 `O((h·w)²)` 只适合小尺寸；大 FFT（`h·w` 上千）没有可行路径，应报 `BLOCKED`（本次迁移会话 未做大规模验证）。
- 除 FFT 外的其他 complex 计算（复数卷积、复数矩阵乘等）同样不可用，未逐一枚举；遇到时先用探针确认。
- `view_as_complex` 的 PASS 不代表 complex 计算可用——只代表存储重解释可用。
- `platforms` 仅 `[310p]`；其他平台的 complex/FFT 支持不同，**未验证，推断可迁移**（先跑探针）。
- 未决项（优先）：**确认 `jit_compile=False` 的真实落点**（项目知识卡称落到 `aclnnMatmul 161002`），以及是否存在任何 complex 计算的可行路径（如 AI CPU 回退）；当前只到"不可用"。

## 坏实践

- 看到 `view_as_complex PASS` 就以为 complex 计算可用——后续 complex 运算仍会 ERR01007。
- 用 `jit_compile=False` 重试 FFT——只是把失败推迟（项目知识卡记载落到 161002），没有可用路径。
- 用近似 FFT（截断频谱/降采样）硬凑精度——语义不忠实，违反迁移纪律。
- 让性能基线跑 CPU——msprof 采不到设备 kernel，ref 时间无意义。

## 误诊

- 误诊假设："complex matmul 失败只是 torch 版本/编译选项问题，换 jit 选项即可"——ERR01007 是平台 op 能力缺失；错误信息里的 `jit_compile=False` 只是把失败推到别处（证据等级：tool_observed）。
- 误诊假设："`view_as_complex` 能过，说明 complex 支持"——它只是存储视图，不执行计算（证据等级：tool_observed）。
