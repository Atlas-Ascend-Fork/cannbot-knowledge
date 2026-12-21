---
type: Runbook
title: "Ascend 950 BSND 跨步 ND2NZ 扇区拐点与 GQA 波次门控"
description: "在 Ascend 950（dav-c310）MXFP8 FlashAttentionGrad 中，解析免重编 Host ABI 的 BSND 直接跨步 CopySingleMatrixNDToNZ（srcDValue = N * 128 B）与省去 3 次 Transpose 的硬件拐点：仅当 N_kv >= 8 且行跨距对齐 512 B L2 扇区时净快 0.094–0.226 ms，N_kv < 8（如 5:5 或 16:2）反慢 0.227–0.256 ms；同时仅在 tG > 1U 时开启 L2 波次错峰以保持 MHA 零指令膨胀。"
tags:
  - task.optimization
  - topic.data_movement.layout_transform
  - topic.alignment
  - topic.tiling
  - topic.attention
status: draft
sources: []
created_at: "2026-11-26T12:12:00Z"
updated_at: "2026-12-03T10:43:00Z"
platforms:
  - "950"
aliases:
- GQA_WAVE_ONLY
---

# Ascend 950 BSND 跨步 ND2NZ 扇区拐点与 GQA 波次门控

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`，`32` AIC + `64` AIV，`512 B` L2 缓存扇区）、CANN 9.2；实测覆盖 MXFP8（1B `float8_e4m3fn`，`D = 128`）`FlashAttentionGrad` 在 `N_kv ∈ {2, 5, 8, 16, 24}` 下的 4 轮对称 ABBA 配对评测。
>
> **来源说明（2026-11-26）**：跨步 `ND2NZ` 耗时、`L2` 扇区对齐拐点与 `tG > 1U` 门控消融均来自 `Ascend 950` 硬件实测，因原始工程与剖面产物暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 上游双轴动态量化（如二维宽行 `npu_dynamic_mx_quant_with_dual_axis`）原生输出连续 `BSND` `[B, S, N, D]` 布局的转置量化张量（`q_t, do_t, v_t`），而底层算子冻结的 Host `opapi / tiling` 动态库按连续 `BNSD` `[B, N, S, D]` 校验输入形状，期望省去 Host 侧 3 次 `BSND -> BNSD` `Transpose` 内核启动与 HBM 读写。
- 同一套单遍 `KV` 驻留注意力反向内核需同时服务多头注意力（MHA，`tG = N_q / N_kv == 1`）与分组查询注意力（GQA，`tG > 1`），且受 `dav-c310` `SIMD_VF` 指令字数与 I-Cache 预算严格约束。

## 核心机制与三条实测决策准则

### 1. 免重编 Host ABI 的零拷贝视图与占位符跨步信令

对任意 `B >= 1`，连续 `[B, S, N, D]` 与连续 `[B, N, S, D]` 的样本级总跨距恒等（`S * N * D == N * S * D`）且总字节数相同：
- 调用侧可直接传入零拷贝 `t_bsnd.view(B, N, S, D)`（`is_contiguous() == True`，`data_ptr` 不变），零修改通过冻结的 `libcust_opapi.so` / `liboptiling.so` 连续性与形状检查；
- 利用已绑定但默认全零的占位元数据输入（如 `int32` `metadata[0] == 0x42534E44`，即 `'BSND'` 魔数）向 Device 内核传递真实物理排布：当检测到魔数时，AIC `CopySingleMatrixNDToNZ<fp8_e4m3fn_t>`（底层发射 `copy_gm_to_cbuf_multi_nd2nz_b8`）将 `q_t / do_t` 的源行跨距 `srcDValue` 从 `D` 切换为 `N_q * D`，将 `v_t` 切换为 `N_kv * D`；缺省或为 `0` 时严格保持原 `BNSD`（`srcDValue = D`）兼容。

### 2. 直接跨步 `CopySingleMatrixNDToNZ` 的 **`N_kv >= 8`（`512 B` L2 扇区对齐）硬件拐点**

即便 `srcDValue = N * 128 < 65536` 可由单条硬件 `ND2NZ` 指令完成，**省去 3 次 `Transpose` 也并非在所有头数 `N` 上都更快**。跨 `N_kv ∈ {2, 5, 8, 16, 24}`（`B=1, D=128`，1B FP8）实测存在清晰的物理分界：

| 形状配置（`B=1, D=128`） | `N_q : N_kv`（`tG`） | `BSND` `srcDValue`（`q_t / v_t`） | 省去 3 次 `Transpose` 收益 | 纯主核 `BSND - BNSD` 差值 | 端到端 4 轮 ABBA 净差值 | 准入决策 |
|---|:---:|---:|---:|---:|---:|:---:|
| `S=32768` 因果 GQA | `16 : 2`（`8`） | `2048 B / 256 B` | `-106 us` | **`+361.9 us`** | **`+0.2562 ms`**（退化） | **禁止（保持 `BNSD`）** |
| `S=32760` 全注意力 MHA | `5 : 5`（`1`） | `640 B / 640 B` | `-69.2 us` | **`+300.8 us`** | **`+0.2266 ms`**（退化） | **禁止（保持 `BNSD`）** |
| `S=32768` 因果 GQA | `16 : 8`（`2`） | `2048 B / 1024 B` | `-147.1 us` | `+71.7 us` | **`-0.0713 ~ -0.0942 ms`** | **启用 `BSND` 直读** |
| `S=32768` 因果 MHA | `16 : 16`（`1`） | `2048 B / 2048 B` | `-175.8 us` | `+7.3 us`（`< 0.05%`） | **`-0.1825 ~ -0.2264 ms`** | **启用 `BSND` 直读** |
| `S=16384` 全注意力 MHA | `24 : 24`（`1`） | `3072 B / 3072 B` | `-135.0 us` | `+3.2 us`（`< 0.03%`） | **`-0.1197 ~ -0.1324 ms`** | **启用 `BSND` 直读** |

**硬件根因（限定于已测 `B=1, D=128`, 1B FP8 `FlashAttentionGrad` 配置）**：
- **机制判据是扇区对齐 `(N * D * sizeof(T)) % 512 == 0`，当前门控另加保守条件 `N_kv >= 8`**（本配置 `D = 128`、1B 元素 ⇒ `(N * 128 B) % 512 B == 0`，即 `N_q % 4 == 0 && N_kv % 4 == 0`）：`srcDValue ∈ {1024, 2048, 3072} B` 为 **`512 B` L2 缓存行扇区的整数倍**，相邻 AIC 核协同消费扇区内打包的其他头：在 `16:16` / `24:24` MHA 行上纯主核 `MTE2` 跨步增量仅 `+3.2 ~ +7.3 us`（`< 0.05%`），完整兑现省去 `Transpose` 的收益；在 `16:8` GQA 行上纯主核跨步增量为 `+71.7 us`，但仍远小于省去 3 次 `Transpose` 的 `-147.1 us`，端到端净快 `-0.0713 ~ -0.0942 ms`；
- **当 `N = 5`（`srcDValue = 640 B`）**：行跨距不是 `512 B` 的整数倍且步长 `5` 与 2 的幂 L2 Bank 互质，全部 AIC 核同相扫过相同行偏移时产生严重跨扇区分裂与 Bank 冲突，纯主核反慢 `+300.8 us`，远超 `60 MiB` `Transpose` 省下的 `69.2 us`；
- **当 `N_kv = 2`（`16:2` GQA）**：`v_t` 仅 `8 MiB`（Host 转置 `< 20 us`），而在 `8:1` GQA 高容量压力（`L2` 读命中约 `82%`）下执行跨步读取会加剧缓存组驱逐，反慢 `+361.9 us`。
- **范围限定**：两个条件中**只有 `N % 4 == 0`（扇区对齐）是机制判据**；`N_kv >= 8` 是**已测验证范围与保守工程门控，并非已证的必要条件**——已测集合 `N_kv ∈ {2, 5, 8, 16, 24}` 上两者完全共线，唯一能分开它们的 `N_kv = 4`（`512 B` 满扇区，如 `32:4`）尚未做配对实测，故保守回退。上述阈值均仅针对已测 `B=1, D=128` 1B MXFP8 `FlashAttentionGrad`；切换其他算子、`D`、数据类型或 L2/核心规模时须按 `(N * D * sizeof(T)) % 512 == 0` 重新配对实测。

### 3. 仅在 `tG = N_q / N_kv > 1U` 时门控开启 `WAVE_L2`，并在 MHA 上禁用 `PACKED_LSED`

```cpp
// Device 内核准入与门控示意（保持 SIMD_VF = 14,922 字零膨胀、零栈溢出）：
const bool is_bsnd_tvq = (metadata_gm != nullptr) &&
                         (reinterpret_cast<const __gm__ int32_t*>(metadata_gm)[0] == 0x42534E44);
const uint32_t v_src_d  = is_bsnd_tvq ? (tN2 * 128U) : 128U;  // 调用侧须先满足 N*128 < 65536!
const uint32_t qo_src_d = is_bsnd_tvq ? (tN  * 128U) : 128U;

// 仅当 GQA 复用比 tG = tN / tN2 > 1U 时旋转 Q-tile 起始波次相位；
// tG == 1U (MHA) 严格保持原线性遍历，不启用额外 8 MiB PACKED_LSED 预打包工作区。
const uint32_t tG = tN / tN2;
const uint32_t q_step_idx = (tG > 1U) ? ((step + core_wave_phase) % active_q_tiles) : step;
```

```python
# Host 调用侧门控准则（D == 128, 1B MXFP8）：
use_bsnd_direct = (
    n_kv >= 8
    and (n_q * 128) % 512 == 0
    and (n_kv * 128) % 512 == 0
    and (max(n_q, n_kv) * 128) < 65536
)
```

## 验证信号

- 按 **`(N * 128) % 512 == 0`（机制判据）且 `N_kv >= 8`（保守门控，`N_kv = 4` 未测）** 门控切换 `BSND` 直接跨步 `CopySingleMatrixNDToNZ` 后，`16:8`、`16:16`（含 `32K×32K`、`16K×32K`、`32K×16K`）与 `24:24` 五组配置在 4 轮 ABBA 测试中端到端稳定净快 **`0.094–0.226 ms`**（`Transpose` 数由 `5` 降至 `2`），同时 `5:5` 与 `16:2` 保持 `BNSD` 规避了 `+0.227–0.256 ms` 的跨步退化（来源平台：Ascend 950；证据等级：artifact_verified）。
- 将 `WAVE_L2` 门控在 **`tG > 1U`** 并移除 `tG == 1U` MHA 下无跨头复用收益的 `8 MiB` `PACKED_LSED` 预写阶段（该阶段在 `16:16` MHA 上净慢 `+0.106 ms` 且增加 `192` 条 VF 指令）后，单核 `SIMD_VF` 严格保持 **`14,922` 字**（`0` 寄存器溢出，远离 `> 15,900` 字的 VF I-Cache 退化悬崖），`16:2` GQA 端到端净快 **`0.410–0.454 ms`**（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **`Nd2NzParams.srcDValue` 的 `uint16_t` 溢出红线（`< 65,536` 元素）**：
   `CopySingleMatrixNDToNZ` 将 `srcDValue` 窄化为 `uint16_t`（上限 `65,535` 元素，对 1B FP8 即 `65,535 B`）。在 `D = 128` 1B FP8 下必须校验 **`N <= 511`**（若迁移至 2B `BF16/FP16` 且按字节折算或更大 `D`，上限按比例收紧）；一旦 `N * D >= 65536`，会发生 `uint16_t` 静默截断读错地址或退化为极慢的逐行标量 DMA 循环！
2. **元素位宽与 `head_dim` 变化时的扇区公式重算**：本卡的 `N_kv >= 8` 与 `N % 4 == 0` 阈值基于 **1B 元素、`D = 128`（单头行宽 `128 B`，`4` 头凑满 `512 B` 扇区）** 导出；若元素为 2B（单头 `256 B`）或 `D = 64`（单头 `64 B`），必须重新按 `(N * D * sizeof(T)) % 512 == 0` 与实测 `Transpose` 字节量标定拐点，禁止跨位宽机械照搬常数 `8`。
3. **非零默认占位张量冲突风险**：复用输入槽位传 `0x42534E44` 魔数仅适用于调用方与内核共同约定的自有保留/全零元数据张量；严禁覆写公开标准算子已定义的有效属性或指针字段。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`CopySingleMatrixNDToNZ BSND srcDValue`、`copy_gm_to_cbuf_multi_nd2nz_b8 512B L2 sector`、`N_kv >= 8 BSND Transpose crossover`、`GQA_WAVE_ONLY tG > 1U`、`0x42534E44 BSND zero-host-rebuild`

## 相关知识

- [Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正](bsn2_zero_transpose_kt_loadl0bmx_srcstride16_and_s1_s2_direct_read_950.md)：将本卡的 3 张量 `0x42534E44` 直读扩展为覆盖 `k_t + k_descale_t` 及 `S2/S1` 的 5 张量 `0x42534E32` 零转置直读；漏看会残留 `k_t/k_descale_t` 转置或在因果对角 `kSplitSize=128` 触发 `srcStride=8` 错行。
- 关联候选卡 `cv_coupled_backward_s2_stationary_ub_to_l1_950`（Ascend 950 注意力反向：KV 驻留 L1 与 UB 直写消除中间工作区）：提供本卡所依托的单遍 `S2` 驻留外层流水骨架；漏看易误引入冗余全局中间工作区。
- 关联候选卡 `torch_npu_mxfp8_sbh_bsnd_zero_copy_and_dual_axis_quant_950`（Ascend 950 MXFP8 注意力反向：B=1 零拷贝视图与二维双轴量化）：产出连续 `BSND` 双轴量化张量的上游预处理入口；漏看易在 `B > 1` 或非连续输入误用 `.view()`。
