---
type: Runbook
title: "Ascend 950 E8M0 转置 0x2a 异常与分页逐输入视图守卫"
description: "在 Ascend 950（dav-c310）MXFP8 算子接入与分页注意力（PA_BNBD）中，定位并修复两类耦合陷阱：一是对 torch.float8_e8m0fnu 缩放张量直接调用 .permute(...).contiguous() 会落入 libtf_kernels.so 的 TF AICPU Transpose 算子并异步报错 errorCode=0x2a（ACL_ERROR_RT_AICPU_EXCEPTION），须先经 .view(torch.uint8) 零拷贝重解释字节视图（5D 分页块表建议在 CPU uint8 完成重排后再上卡）再恢复原 dtype；二是多输入 PA_BNBD Host Tiling 必须对 K、V、k_descale、v_descale 逐输入独立查询 InputIsView(idx) 并校验 GetInputStride(idx) != nullptr 与维度数，严禁将全部视图状态耦合于单一输入 K。"
tags:
  - task.debugging
  - topic.compute.quantization
  - topic.data_movement.layout_transform
  - topic.implementation.tiling
  - topic.implementation.error_handling
  - topic.kv_cache
status: draft
sources: []
created_at: "2026-11-26T15:45:00Z"
updated_at: "2026-11-26T15:45:00Z"
platforms:
  - "950"
aliases:
- qfa_tiling_info_parser InputIsView
---

# Ascend 950 E8M0 转置 0x2a 异常与分页逐输入视图守卫

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.1 / 9.2、`torch_npu` MXFP8（`torch.float8_e4m3fn` / `torch.float8_e5m2` 数据配 `torch.float8_e8m0fnu` 块缩放因子）及 `PA_BNBD` 分页 KV Cache 注意力算子。
>
> **来源说明（2026-11-26）**：`libtf_kernels.so` `Transpose` 异步 `0x2a` 报错链路与 `PA_BNBD` 五组 `0x5A` 毒化交错视图步幅位级对齐结果均来自 `Ascend 950` 硬件实测，因测试桩与工程产物暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 在 PyTorch / `torch_npu` 中构造或重排 MXFP8 `E8M0` 块缩放张量（`dtype=torch.float8_e8m0fnu`，如从 `TND` `[total_blocks * pa_bs, KV_N, D // 64, 2]` 重排至 `PA_BNBD` 5D `[total_blocks, KV_N, pa_bs, D // 64, 2]` 或 `[total_blocks, KV_N, pa_bs // 64, D, 2]`），执行 `.permute(...).contiguous()` 或 `.transpose(...).contiguous()` 后在后续同步点收到 `ACL_ERROR_RT_AICPU_EXCEPTION`（`errorCode=0x2a`）。
- 量化分页注意力（如 `QuantFlashAttn` `layout_kv="PA_BNBD"`）同时接收 `K`、`V`（4D `[total_blocks, KV_N, pa_bs, D]`）以及 `k_descale`、`v_descale`（5D 奇偶对交错 `E8M0` 缩放张量），框架侧缓存池按页槽或按 KV 头对其中**部分或全部**张量传入非连续切片视图（如双缓冲页池、投机解码物理块切片或 TP 头切片）。

## 两类耦合故障机制与诊断特征

### 1. `torch.float8_e8m0fnu` 直接调用 `.permute().contiguous()` 落入 TF AICPU `Transpose` 报 `0x2a`

`torch.float8_e8m0fnu` 为单字节（`1 Byte`）无符号指数缩放类型。在当前 `torch_npu` 分发路径中：
- 对 NPU 上的 `torch.float8_e8m0fnu` 张量（尤其 4D/5D 块缩放张量）直接执行 `.permute(...).contiguous()`，不会命中 AI Core / Vector 高速字节搬运核，而是回退至传统 TF AICPU 算子库 `libtf_kernels.so` 中的 `Transpose` 实现；
- `libtf_kernels.so` 的 `Transpose` 分支未覆盖 `float8_e8m0fnu` 数据类型枚举（或 5D `E8M0` 描述符），导致 NPU 流在后续 `torch.npu.synchronize()` 或下游算子取数时**异步抛出 `errorCode=0x2a`（`ACL_ERROR_RT_AICPU_EXCEPTION`）**；
- 维度置换与连续化拷贝本质上是**纯字节位置重排**，不涉及任何指数偏置或数值语义转换。将其零拷贝 `.view(torch.uint8)` 重解释为单字节无符号整型即可绕开 `float8_e8m0fnu` 的 TF AICPU 分发陷阱；若重排对象为 5D 分页块表（NPU 上通用 5D `Transpose` 仍可能回退慢速路径），在 H2D 拷贝前或 CPU 侧以 `uint8` 完成 5D `permute().contiguous()` 更稳妥。

### 2. 多输入 `PA_BNBD` Host Tiling 混用单一视图标志或漏判 `GetInputStride == nullptr`

在多输入分页算子的 Host Tiling 解析层（如 `op_host` 下的 `TilingInfoParser` / `libcust_opmaster_rt2.0.so`）中，常见两类对称缺陷：
- **跨输入耦合视图状态**：仅检查 `context->InputIsView(kIdx)`（或仅当 `K` 非连续时才进入非连续步幅计算分支），一旦调用方传入连续的 `K` 但对 `V`、`k_descale` 或 `v_descale` 传入切片视图（例如 `V[:, ::2]` 或 `k_descale[::2]`），Host Tiling 会静默按紧凑行主序步幅计算 `V` / `descale` 物理页偏移，直接读入相邻未选中槽位的脏字节；
- **空指针与空步幅解引用**：未逐输入校验 `const gert::Stride* stride = context->GetInputStride(idx)` 是否为 `nullptr` 以及 `stride->GetDimNum()` 是否与期望维度数一致（4D `K/V` 对应 `dim == 4`，5D `k_descale/v_descale` 对应 `dim == 5`），在混合传入“连续实化张量 + 非连续视图张量”时易触发 Host 段错误或读取全零步幅。

## 修复配方

### 1. Python / `torch_npu` 侧：`torch.uint8` 零拷贝视图重排 `float8_e8m0fnu`

```python
import torch

def permute_e8m0_contiguous_npu(scale_e8m0: torch.Tensor, dims: tuple[int, ...]) -> torch.Tensor:
    """4D 及以下 NPU 原地重排：零拷贝重解释为 uint8 执行搬运，避免落入 libtf_kernels.so Transpose (0x2a)。"""
    orig_dtype = scale_e8m0.dtype  # torch.float8_e8m0fnu (1 byte)
    return scale_e8m0.view(torch.uint8).permute(*dims).contiguous().view(orig_dtype)


def pack_pa_bnbd_5d_scale(
    scale_tnd: torch.Tensor,
    tot_blk: int,
    pa_bs_dim: int,
    kv_n: int,
    inner_dim: int,
    device: torch.device,
) -> torch.Tensor:
    """5D PA_BNBD 块缩放重排（[tot_blk * pa_bs_dim, kv_n, inner_dim, 2] -> [tot_blk, kv_n, pa_bs_dim, inner_dim, 2]）：
    同时规避 float8_e8m0fnu 0x2a 异常与 NPU 5D Transpose 回退。"""
    orig_dtype = scale_tnd.dtype
    scale_pa_u8 = (
        scale_tnd.detach()
        .cpu()
        .view(torch.uint8)
        .view(tot_blk, pa_bs_dim, kv_n, inner_dim, 2)
        .permute(0, 2, 1, 3, 4)
        .contiguous()
    )
    return scale_pa_u8.to(device=device).view(orig_dtype)
```

### 2. Host Tiling 侧（`gert::TilingContext`）：逐输入独立解析形状与步幅

```cpp
// 对 K (4D)、V (4D)、k_descale (5D)、v_descale (5D) 每个输入索引 idx 独立调用，严禁共享布尔标志：
static bool ResolveInputOuterStrides(
    const gert::TilingContext* context,
    const size_t idx,
    const size_t expected_dims,
    uint64_t& out_dim0_stride,
    uint64_t& out_dim1_stride) {
    if (context == nullptr) {
        return false;
    }
    const gert::StorageShape* storage_shape = context->GetInputShape(idx);
    if (storage_shape == nullptr) {
        return false;
    }
    const gert::Shape& logical_shape = storage_shape->GetOriginShape();
    if (logical_shape.GetDimNum() != expected_dims) {
        return false;
    }

    // 默认按逻辑形状推导紧凑连续步幅（兜底连续输入或未填充的空 Stride）
    uint64_t contig_dim1 = 1ULL;
    for (size_t d = 2; d < expected_dims; ++d) {
        contig_dim1 *= static_cast<uint64_t>(logical_shape.GetDim(d));
    }
    const uint64_t contig_dim0 = static_cast<uint64_t>(logical_shape.GetDim(1)) * contig_dim1;

    if (!context->InputIsView(idx)) {
        out_dim0_stride = contig_dim0;
        out_dim1_stride = contig_dim1;
        return true;
    }

    const gert::Stride* stride = context->GetInputStride(idx);
    if (stride == nullptr || stride->GetDimNum() != expected_dims) {
        // InputIsView(idx) 为真但步幅元数据缺失或维度不匹配时，严禁静默改写为紧凑步幅；
        // 返回 false 交由上层报错或触发调用侧 .contiguous() 实化回退（仅当另有运行期契约明确证明连续布局时才允许采用紧凑步幅）。
        return false;
    }
    const int64_t s0 = stride->GetDim(0);
    const int64_t s1 = stride->GetDim(1);
    // 外轴合法广播步幅（0）或非法负步幅均不可静默改写为紧凑步幅；须返回 false 交由报错或实化回退。
    if (s0 <= 0 || s1 <= 0) {
        return false;
    }
    out_dim0_stride = static_cast<uint64_t>(s0);
    out_dim1_stride = static_cast<uint64_t>(s1);
    return true;
}
```

> **部署增量提示**：仅修改 Host Tiling 步幅解析逻辑（如 `op_host` 下的 `TilingInfoParser` 与 `arch35` Tiling 实现）只会变更 `libcust_opmaster_rt2.0.so`，而 `libcust_opapi.so`、`libcust_opsproto_rt2.0.so` 与 `libtransformer_aicpu_kernels.so` 的二进制哈希保持完全不变。

## 验证信号

- 将 `PA_BNBD` 5D `k_descale`（`[4, 4, 512, 2, 2]`）与 `v_descale`（`[4, 4, 8, 128, 2]`）的重排改为 `.view(torch.uint8)` 路径后，`torch.float8_e8m0fnu` 触发的 `libtf_kernels.so` `Transpose` `errorCode=0x2a`（`ACL_ERROR_RT_AICPU_EXCEPTION`）彻底消除（来源平台：Ascend 950；证据等级：artifact_verified）。
- 在 `B=2, Q_S=1024, KV_S=1024, Q_N=16, KV_N=4, D=128, pa_block_size=512, total_blocks=4`（`layout_kv="PA_BNBD"`，因果掩码 `mask_mode=3`）下，将未选中的交错页块槽与头槽全部填充 `0x5A` 毒化哨兵字节，独立实测 5 组非连续视图用例——① 仅 `K` `dim0[::2]`（`stride=[524288, 65536, 128, 1]`）、② 仅 `V` `dim1[:, ::2]`（`stride=[524288, 131072, 128, 1]`）、③ 仅 `k_descale` `dim0[::2]`（`stride=[16384, 2048, 4, 2, 1]`）、④ 仅 `v_descale` `dim1[:, ::2]`（`stride=[16384, 4096, 256, 2, 1]`）、⑤ 四路张量同时 `dim01[::2, ::2]` 双轴跨步切片——全部 5 组输出的 `(O, LSE)` 与全连续实化参考达到 **100% SHA-256 逐比特一致**（`eff_bf16_ulp = 0`、`max_fp32_ulp = 0`、`0` 非有限元素，相对 CPU FP64 参考 `cos(O) = 0.998764`、`cos(LSE) = 0.99999956`）（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`.view(torch.uint8)` 仅限纯字节位置搬运算子**：`permute`、`transpose`、`reshape`、切片与 `contiguous` 只搬移字节而不解释位模式，使用 `uint8` 视图严格无损；**严禁**对已重解释为 `uint8` 的 `E8M0` 张量直接执行算术运算、`clamp` 或类型转换（`E8M0` 编码为 `2^(byte - 127)` 且 `0xFF` 表示 `NaN`，非普通线性整数）。
2. **内部块内维度（`pa_bs`、`D` 与奇偶对维 `2`）仍须保持连续且满足硬件对齐**：`PA_BNBD` 逐输入视图步幅支持针对的是外层块维 `dim0`（`total_blocks`）与头维 `dim1`（`KV_N`）的非连续跨步；单页内部 `[pa_bs, D]` 数据面及 5D 缩放张量的末三维 `[pa_bs, D // 64, 2]` / `[pa_bs // 64, D, 2]` 仍须满足 Cube `ND2NZ` 与 `load_cbuf_to_cb_mx` 的连续与对齐约束，不可对最内层 `D` 或奇偶对维 `2` 传入跨步切片。
3. **与其他 `torch_npu` / CANN 步幅问题的边界区分**：
   - 若张量并非 `float8_e8m0fnu`，而是 `float16` / `float32` 将外层维度置换到最内维后调用 `.contiguous()` 出现设备挂死，属于 `Transpose` 内核尾块挂死问题而非 `0x2a` AICPU 类型缺失；
   - 若通过 C API 直接调用二段式 `aclnnXxxGetWorkspaceSize`（绕过 `torch_npu` OpPlugin），还需确认调用方 `aclCreateTensor` 正确填充了真实 `strides` 数组而非默认紧凑步幅。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`float8_e8m0fnu permute contiguous 0x2a`、`ACL_ERROR_RT_AICPU_EXCEPTION libtf_kernels.so Transpose`、`float8_e8m0fnu view uint8 transpose`、`PA_BNBD InputIsView GetInputStride nullptr`、`k_descale v_descale per-input view stride`

## 相关知识

- 关联候选卡 `mxfp8_cube_load_l0_mx_scale_dn_nd_to_nz_double_buffer_950`（Ascend 950 MXFP8 Cube 缩放：奇偶对交错、ND2NZ 与双缓冲）：`PA_BNBD` 中 5D `k_descale` / `v_descale` 末维奇偶 `E8M0` 对交排与 `ND2NZ` 装载的硬件契约。
- 关联候选卡 `torch_npu_mxfp8_sbh_bsnd_zero_copy_and_dual_axis_quant_950`（Ascend 950 MXFP8 注意力反向：B=1 零拷贝视图与二维双轴量化）：`torch_npu` 下 MXFP8 张量与 `E8M0` 缩放因子的零拷贝视图处理模式。
- 内置知识库参考（`[built-in]`）：`ops/ascendc/runbooks/compilation/pb_46_torch_npu_contiguous_copy_of_a_transpose_to_innerm`（常规浮点转置最内维 `.contiguous()` 挂死规避）、`ops/ascendc/runbooks/compilation/507035_getinputstride_unfilled_misjudge`（`InputIsView` 为真但 `GetInputStride` 未填充全零步幅的兜底判据）、`ops/ascendc/runbooks/precision/aclnn_direct_path_stride_metadata_lost`（直调 `aclnn` 路径步幅元数据传递检查）。
