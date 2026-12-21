---
type: Runbook
title: "MXFP8 注意力前反向：FP32 LSE 与量化 P 行质量分母契约"
description: "在 Ascend 950 MXFP8/FP8 量化 FlashAttention 前向 O = P_quant @ V_quant 与反向梯度联合对齐中，辨析量化前 FP32 row_sum（及 LSE = m + log(row_sum_fp32)）与量化后 P_quant 实际行质量两种归一化分母契约；跨约定混用前向 O 与反向 D = rowsum(dO * O) 会引入约 0.019 的因果 rel_l2 漂移。"
tags:
  - task.debugging
  - topic.precision
  - topic.compute.quantization
  - topic.attention
status: draft
sources: []
created_at: "2026-11-26T10:00:00Z"
updated_at: "2026-12-11T09:45:00Z"
platforms:
  - "950"
---

# MXFP8 注意力前反向：FP32 LSE 与量化 P 行质量分母契约

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.2；适用于 MXFP8 / FP8 量化 `FlashAttention` 前向（`FA`）与反向（`FlashAttentionGrad`）联合开发及跨框架金标对齐。
>
> **来源说明（2026-11-26）**：前反向分母耦合带来的因果 `rel_l2` 漂移量级来自 `Ascend 950` 算子精度对齐实测，因原始对齐脚本与数据暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 前向注意力将在线未归一化概率 $P^{\text{unnorm}}_{ij} = \exp(S_{ij} - m_i)$（或归一化后的 $P_{ij}$）量化为 MXFP8（`E4M3` 数据 + 每 32 元素 `E8M0` 块尺度）送入 Cube 计算 $O = P_{\text{quant}} V_{\text{quant}}$，同时保存 `LSE` 供反向重计算 $P = \exp(S - \text{LSE})$ 与 $D_i = \sum_d dO_{id} O_{id}$。
- 算子单独测前向或单独用合成 `(O, LSE)` 测反向看似接近阈值，但将真实量化前向产出的 `(O, LSE)` 喂入反向（尤其在因果掩码 `causal=True` 或尖峰分布下）时，`dQ / dK / dV` 出现系统性 `rel_l2` 抬升。

## 偏差症状与数学根因

在精确 `FP32` 注意力中，行和 $\ell_i^{\text{fp32}} = \sum_j \exp(S_{ij} - m_i)$ 严格等于概率权重之和，因此归一化输出 $O_i = (\sum_j \exp(S_{ij} - m_i) V_j) / \ell_i^{\text{fp32}}$ 满足行权重归一，反向中间标量 $D_i = \sum_d dO_{id} O_{id} = \sum_j P_{ij} dP_{ij}$ 严格成立。

但在 **MXFP8 块量化路径**中：
1. 每 `32` 个元素的共享 `E8M0` 2 的幂尺度、RNE/随机舍入以及 `E4M3` 最大有限值 `448` 饱和截断，使得 Cube 实际消费的量化矩阵行和 $\hat{\ell}_i = \sum_j \hat{P}_{ij}$ **不再精确等于** 量化前的 $\ell_i^{\text{fp32}}$（在因果掩码短有效行或高置信尖峰行上相对偏差尤为明显）。
2. 反向梯度核心项为 $dS_{ij} = P_{ij}(dP_{ij} - D_i)$，其中 $D_i = \sum_d dO_{id} O_{id}$ 直接线性依赖前向输出的幅值比例！若前向 `O` 使用的归一化分母与反向参考系（以及 `LSE` 定义）采用不一致的约定，$D_i$ 会产生系统性缩放偏置，进而沿每一列传导至 `dS`、`dQ` 与 `dK`。

## 两种参考契约对比与对齐检查

开发或对齐金标前，必须先显式锁定上游框架采用下列哪一种自洽契约，**严禁跨契约混搭**：

| 维度 | 契约 A：量化前 `FP32 row_sum` / `LSE` 约定（主流训练框架如 `TransformerEngine` `gpu_te` MXFP8） | 契约 B：量化后 `P_quant` 实际行质量重归一化约定 |
|---|---|---|
| 前向 `LSE` 保存值 | $\text{LSE}_i = m_i + \ln(\ell_i^{\text{fp32}})$（纯 `FP32` 在线统计量） | 若重算行质量需显式区分，仍须保留真实 `FP32 LSE` 供指数中心对齐 |
| 前向 `O` 归一化分母 | 除以量化前 `FP32` $\ell_i^{\text{fp32}}$（或先在 `FP32` 除以 $\ell_i^{\text{fp32}}$ 再对 $P$ 做 MXFP8 量化） | 除以量化后实际参与 `MmadMx` 的行和 $\hat{\ell}_i = \sum_j \hat{P}_{ij}$ |
| 反向 `P` 重构与 `D` 计算 | 由 $P_{ij} = \exp(S_{ij} - \text{LSE}_i)$ 重构概率，且 $D_i = \sum_d dO_{id} O_{id}$ 与契约 A 的 `O` 配对 | 反向参考必须同样使用按 $\hat{\ell}_i$ 归一的 `O` 与匹配的导数链条 |
| 混用后果 | 若把契约 B 产出的 `O` 传给契约 A 的反向（或反之），在因果掩码测试中直接引入约 **`0.019`** 的 `rel_l2` 因果漂移 | 同左 |

### 最小隔离诊断探针（Python）

当联合前反向出现 `~0.01–0.03` 量级的稳定 `rel_l2` 台阶时，运行以下固定输入对照立即定位是否为分母契约混用：

```python
# 固定同一组 (Q, K, V, dO)，仅切换传入反向算子的前向 O 构造方式：
# 1) O_fp32_denom : P_fp32 = softmax(S); P_mx = mx_quant_dequant(P_fp32); O_a = P_mx @ V_mx
# 2) O_qmass_denom: P_mx = mx_quant_dequant(exp(S - m)); O_b = (P_mx / P_mx.sum(-1, keepdim=True)) @ V_mx
# 两者共用同一份 LSE = logsumexp(S, dim=-1) 调用待测 backward：
dq_a, dk_a, dv_a = fag_under_test(Q, K, V, O_a, dO, LSE)
dq_b, dk_b, dv_b = fag_under_test(Q, K, V, O_b, dO, LSE)
# 若其中一组相对目标参考 rel_l2 骤降（如消除 ~0.019 偏差），提示归一化或量化路径存在差异，而非 Cube/Vector 指令 bug。
# 注意：上面两臂除分母口径不同外，量化相对归一化的先后也不同（O_a 先归一化后量化，O_b 先量化后归一化），
# 因此本探针只能把问题定位到「归一化/量化路径」这一类，不能单独归因于分母契约；要分离这两个因素，
# 需再加一臂：保持 O_a 的先归一化后量化顺序，只把分母换成量化后 P 的行和。
```

## 验证信号

- 在 `Ascend 950` 因果掩码（`causal=True`）MXFP8 前反向闭环测试中，将采用量化后行质量归一的前向 `O` 直接喂给按 `FP32 LSE / row_sum` 契约构建的反向算子时，产生约 **`0.019`** 的稳定因果 `rel_l2` 漂移；统一为与上游 `TransformerEngine` 一致的 `FP32 row_sum / LSE` 契约后，该系统性偏置完全消失（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **与其他量化误差源的正交边界**：本卡仅解决前向输出行归一化分母与反向 `D = rowsum(dO * O)` / `LSE` 的契约一致性问题。若统一分母契约后仍存在显著误差，需分别排查：
   - 算子内部是否误用 `HiFloat8` 代替 `MXFP8`（块尺度与尾数位宽不同）；
   - `E8M0` 尺度在 `L1 -> L0` 时是否颠倒了 `DN / ND` 方向；
   - 极小梯度幅值下是否因测试阈值缺少合理 `atol` 噪声底而被纯 `rel_l2` 放大。
2. **全遮蔽行（All-Masked Row）边界**：当某一行被掩码全部屏蔽导致 $\ell_i^{\text{fp32}} = 0$ 时，无论采用契约 A 还是契约 B，分母求逆前都必须做零行保护（置 `O_i = 0`、`D_i = 0`）；**仅保护分母不够**——全遮蔽行的 `S` 与 `LSE` 同为 `-inf` 时，反向按 `exp(S - LSE)` 重构概率会得到 `exp(-inf -(-inf)) = NaN`，因此该行的**重构概率也必须显式置零**，防止产生 `0 / 0 = NaN` 污染整张梯度图。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`MXFP8 FlashAttention row_sum LSE mismatch`、`quantized P_quant row mass normalization`、`rowsum dO O backward 0.019 rel_l2 drift`、`TransformerEngine MXFP8 LSE contract`

## 相关知识

- 内置知识卡 `ops/ascendc/guides/mxfp8_fa_fag_dtype_consumer_binding`：核查注意力前反向内部消费的数据类型（区分 `MXFP8` 与 `HiFloat8`）。
- 内置知识卡 `ops/ascendc/guides/diagnostics/reference_quantisation_model_mismatch` 与 `ops/ascendc/runbooks/validations/quant_reference_must_not_share_lossy_step`：构建独立高精度参考与对齐目标量化模型的验证准则。
- [Ascend 950 MXFP8：E8M0 尺度 NZ 方向与 L1 双缓冲](mxfp8_cube_load_l0_mx_scale_dn_nd_to_nz_double_buffer_950.md)：若误差达 `rel_l2 > 0.1` 量级，优先排查 `E8M0` 尺度的 `DN / ND` 布局配对。
