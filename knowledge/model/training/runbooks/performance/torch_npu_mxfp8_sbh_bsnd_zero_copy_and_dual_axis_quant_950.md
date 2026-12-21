---
type: Runbook
title: "Ascend 950 MXFP8 注意力反向：B=1 零拷贝视图与二维双轴量化"
description: "在 Ascend 950（torch_npu）MXFP8 注意力反向集成中，当上游激活为连续 SBH [S, 1, N*D]（B=1）时，利用其与 BSND [1, S, N, D] 的线性内存等价性执行零字节 .view()，并直接在二维 [S_pad, N*D] 上调用 4 次 npu_dynamic_mx_quant_with_dual_axis；较 8 次单轴量化+转置提速 2.59 倍（单算子省 2.15 ms、Ring CP2 省 3.84 ms），较 BNSD 窄行双轴量化亦缩短量化核 39.6% 并省 40 MiB 显存。"
tags:
  - task.optimization
  - topic.compute.quantization
  - topic.data_movement.layout_transform
  - topic.attention
status: draft
sources: []
created_at: "2026-11-26T10:00:00Z"
updated_at: "2026-11-29T12:00:00Z"
platforms:
  - "950"
---

# Ascend 950 MXFP8 注意力反向：B=1 零拷贝视图与二维双轴量化

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.2、`torch_npu`；适用于上游训练框架以 `SBH`（`[S, B, N*D]`）持有激活且 **`B == 1`** 的长序列 MXFP8 注意力反向与 Ring Context Parallel（CP）集成。
>
> **来源说明（2026-11-26）**：核耗时、算子任务数、峰值显存与 ABBA 配对时延均来自 `Ascend 950` 硬件实测，因原始训练适配代码与剖面文件暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 上游 Transformer / 扩散长序列训练框架以连续 `SBH`（`[S, B, H]`，其中 `H = N * D` 且 **`B == 1`**）布局传入 `Q, K, V, dO`，而底层 MXFP8 注意力反向算子需要这四组输入沿序列轴与头维轴的两套动态块量化表示（`float8_e4m3fn` 数据 + `float8_e8m0fnu` 尺度）。
- profiling 显示注意力主核之外存在大量 `Transpose`、`Contiguous`、`TensorMove` 或多次窄尾维量化核下发开销。

## 冗余转置与窄行量化瓶颈

常见低效接入方式存在两级隐藏损耗：
1. **8 次单轴量化 + 物理转置基线**：先将 `[S, 1, N*D]` 经 `.reshape(S, N, D).permute(1, 0, 2).contiguous()` 物理重排为 `BNSD` `[1, N, S, D]`，再分别对 `X` 与 `X.transpose(-2, -1).contiguous()` 调用 `8` 次单轴 `npu_dynamic_mx_quant`，单次反向额外耗费 **`2.2–4.0 ms`** 在 `Transpose` 与重复量化启动上。
2. **即便已改用 `4` 次双轴量化，仍先转 `BNSD` `[B*N*S, D]` 窄行输入**：若先把 `[S, 1, N*D]` 物理转置为 `BNSD` 后展平为 `[N*S, D]`（例如 `S=32760, N=5, D=128` 时形状为 `[163800, 128]`）再调用 `npu_dynamic_mx_quant_with_dual_axis`，一方面产生多余的 `Transpose` 与 `BF16` `do_bnsd` 暂存显存，另一方面尾维仅 `128` 元素导致 `DynamicMxQuantWithDualAxis` 的 `UB / MTE2` 行突发带宽利用率偏低。

## 零拷贝视图与二维双轴量化实现

当且仅当 **`B == 1` 且输入为连续 `[S, 1, N*D]`** 时，任意元素 `(s, 0, n, d)` 在 `SBH` `[S, 1, N*D]` 与 `BSND` `[1, S, N, D]` 中的线性偏移均为 `(s * N + n) * D + d`——**两者物理内存排列 100% 逐字节等价**！同时，在 MXFP8 块大小为 `32` 且 `D % 32 == 0`（如 `D=128`）时，沿 `H = N*D` 连续每 `32` 元素分块与在每个头 `D` 内每 `32` 元素分块完全一致，沿 `S` 维每 `32` 行分块也与各头独立沿 `S` 分块完全一致。

因此可以直接在二维宽行 `[S_pad, N*D]` 上执行 `4` 次双轴量化，实现零转置预处理与宽突发读取：

```python
import torch
import torch.nn.functional as F
import torch_npu

def prep_mxfp8_qkv_do_b1_sbh(x_sbh: torch.Tensor, num_heads: int, head_dim: int):
    # 硬前置校验：仅当 B == 1、连续存储且 head_dim 为 32 的整数倍时零拷贝与跨头拼行等价成立！
    s_len, batch, hidden = x_sbh.shape
    assert batch == 1, f"SBH<->BSND zero-copy view only valid for B==1, got B={batch}"
    assert hidden == num_heads * head_dim and head_dim % 32 == 0
    if not x_sbh.is_contiguous():
        x_sbh = x_sbh.contiguous()

    # 零字节视图折叠为二维宽行 [S, N*D]（如 [32760, 640] 而非窄行 [163800, 128]）
    x_2d = x_sbh.view(s_len, hidden)

    # 若 S 不是 32 的整数倍（如 32760 -> 32768），仅在序列尾补零至 32 对齐
    rem = s_len % 32
    if rem != 0:
        x_2d = F.pad(x_2d, (0, 0, 0, 32 - rem))
    s_pad = x_2d.shape[0]

    # 单次双轴量化同时产出两套正交规约轴的 E4M3 数据与 E8M0 尺度（Q/K/V/dO 共 4 次调用）
    x_q1, scale1, x_q2, scale2 = torch_npu.npu_dynamic_mx_quant_with_dual_axis(
        x_2d, axis1=-2, axis2=-1
    )
    # 输出数据可直接零拷贝 .view(1, s_pad, num_heads, head_dim) 按 BSND 传给底层内核；
    # 反向输出的 dQ/dK/dV [1, s_pad, num_heads, head_dim] 切片 [:s_len] 后同样零拷贝 .view(s_len, 1, hidden) 返回 SBH。
    return x_q1.view(1, s_pad, num_heads, head_dim), scale1, x_q2.view(1, s_pad, num_heads, head_dim), scale2
```

> **Ring CP 通信配套消减提示**：在 2 卡 Ring CP 反向循环中，同步排查并移除内步未使用的单步接收缓冲 `.clone()`（实测单 rank 可省 `256 MiB` HBM 与 `216 us` `TensorMove`），并将 `torch.cat` 输出直接喂给 P2P 发送而非先做 `ZerosLike` 预分配拷贝（发送准备耗时可再降 `39.5%`，`824 -> 498 us`）。

## 验证信号

- **对比 8 次单轴量化 + 转置基线**：切换为 `B=1` 零拷贝视图 + `4` 次 `npu_dynamic_mx_quant_with_dual_axis` 后，Host/Device 量化预处理整体提速 **`2.59x`**，单算子反向端到端节省 **`2.15 ms`**，双卡 Ring CP2 反向端到端节省 **`3.84 ms`**（来源平台：Ascend 950；证据等级：artifact_verified）。
- **对比已使用 4 次双轴量化但先转 `BNSD` `[163800, 128]` 的基线**（输入 `SBH [32760, 1, 640]`，`B=1, N=5, D=128`，补齐至 `[32768, 640]`）：
  - 全部 `16/16` 个量化操作数张量（数据与 `E8M0` 尺度）在对齐视图后逐字节严格相等（`torch.equal == True`）（来源平台：Ascend 950；证据等级：artifact_verified）；
  - 因行宽由 `128` 扩至 `640` 提升 `UB / MTE2` 突发效率，`DynamicMxQuantWithDualAxis` 核耗时下降 **`39.6%`（`433.6 -> 262.0 us`）**，`Transpose` 核数量由 **`10` 降至 `5`**（计算流总任务数 `54 -> 37`，非主核辅助耗时 `-43.9%`），省去 `BF16` 暂存张量降低峰值分配显存 **`40.00 MiB`**，ABBA 双轮配对整步反向净快 **`0.226 ms`**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`B > 1` 严禁使用 `.view()` 互转 `SBH` 与 `BSND`（静默乱序高危边界！）**：
   当 `B > 1` 时，`[S, B, N*D]` 与 `[B, S, N, D]` 相差真实的 `[S, B] <-> [B, S]` 物理维度交换；此时若省去 `permute/transpose` 直接调用 `.view(B, S, N, D)`，不会触发形状报错，但会把不同样本与不同时间步的 Token 静默混排，直接破坏模型训练收敛！`B > 1` 时必须显式执行 `permute(1, 0, 2)` 或走原生支持 `SBH` 步幅的入口。
2. **`head_dim % 32 == 0` 跨头拼行条件**：将 `[S_pad, N, D]` 折叠为 `[S_pad, N*D]` 做最后一维 `32` 元素 MX 分块等价于按头独立分块，充要条件是 **`N == 1 || D % 32 == 0`**（`D % 32 == 0` 如 `D=64, 96, 128`；`N == 1` 时没有内部头边界，任意 `D` 都不会跨头混算，如 `16:1` MQA 的 KV 侧。另注：若底层 `DynamicMxQuantWithDualAxis` 自身仍要求末维 `32` 对齐，那属**算子约束**而非此处的跨头折叠约束）。若 `D` 不是 `32` 的倍数（例如 `D=48` 或 `D=80`），跨头拼接会让 `32` 元素量化块横跨两个注意力头的边界，改变 `E8M0` 块尺度语义！
3. **非连续输入与序列尾块清零**：若上游 `x_sbh` 来自切片或转置视图导致 `is_contiguous() == False`，`.view()` 会抛运行时异常或读错步幅，必须先 `.contiguous()`；当 `S % 32 != 0` 做尾行补零时，必须用确定性 `0` 填充（禁止用 `torch.empty` 未初始化内存，否则尾行垃圾值或 `NaN` 会污染最后一组的沿 `S` 轴 `E8M0` 尺度！）。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`npu_dynamic_mx_quant_with_dual_axis SBH BSND`、`DynamicMxQuantWithDualAxis 2D S H`、`B=1 SBH BSND zero-copy view`、`MXFP8 attention backward Transpose overhead`

## 相关知识

- 内置知识卡 `model/inference/apis/torch_npu/npu_dynamic_mx_quant_with_dual_axis`：`npu_dynamic_mx_quant_with_dual_axis` 的参数签名、返回张量及基础对齐约束。
- 内置知识卡 `model/training/guides/torch_npu_swiglu_dual_axis_training_contract`：FFN SwiGLU 双轴 MX 量化的形状配对规则，与本卡注意力 `Q/K/V/dO` 二维宽行双轴量化互补。
- [Ascend 950 BSND 跨步 ND2NZ 扇区拐点与 GQA 波次门控](../../../../ops/ascendc/runbooks/performance/bsnd_direct_stride_nd2nz_512b_l2_sector_and_gqa_wave_gate_950.md) 与 [Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正](../../../../ops/ascendc/runbooks/performance/bsn2_zero_transpose_kt_loadl0bmx_srcstride16_and_s1_s2_direct_read_950.md)：本卡是 Host 侧的零拷贝视图与双轴量化，这两张是同一条路径的内核侧——跨步 `CopySingleMatrixNDToNZ` 的 `N_kv >= 8`／`512 B` 扇区拐点，以及把直读扩到 5 路转置张量后的步距修正。Host 侧发了零拷贝视图不等于内核侧一定更快，拐点条件按那两张卡判。
