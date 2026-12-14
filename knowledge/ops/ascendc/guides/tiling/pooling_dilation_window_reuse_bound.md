---
type: Guide
title: 膨胀池化的输入覆盖区间与 UB 打包
description: 从输出 tile 反推输入区间与采样孔洞，比较连续打包和逐行对齐的片上容量。
tags:
- task.design
- topic.implementation.tiling
- topic.memory
status: stable
sources:
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/fc33fed50c87891c5115af1314e7b0a83067d708/skills/ascend-op-workflow/references/tiling/pooling.md
  role: primary
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/e5e95d15403190acff21cd092e65c2b0f75f661f/skills/ascend-op-workflow/references/tiling-knowledge/pooling/patterns.md
  role: supporting
created_at: '2026-11-26T06:39:57Z'
updated_at: '2026-11-28T01:13:56Z'
platforms:
- agnostic
---

# 膨胀池化的输入覆盖区间与 UB 打包

以下按算子给定的采样坐标推导逻辑区间。实际片上容量、填充语义和搬运模式是输入条件。

## 从输出位置确定采样

设单轴输入长 `D`，窗口有 `K>0` 个采样点，输出步长 `S>0`，膨胀率 `d>0`，左右填充 `pL,pR`。输出 `o` 的第 `j` 个点在 `i=o*S-pL+j*d`，`0≤j<K`。有效核长为 `Keff=(K-1)*d+1`。在规格采用 floor 且没有额外边界修正时，`O=floor_div(D+pL+pR-Keff,S)+1`。ceil mode、最后窗口修正、空输出和非法尺寸按算子自己的规则处理。对每个合法输出分配一个写者，窗口内按输入边界处理每个采样点。

MaxPool 用规格规定的 padding 及并列值、索引、NaN 规则。比如负数窗口内只有 −5 时，把 padding 作为 0 参与最大值会得到 0。AvgPool 的有效计数按 `count_include_pad` 等属性计算。例如输入 `[6]`、`K=3,S=d=1,pL=pR=1`，计入两侧填充的分母为 3，结果为 2。只计有效位置时分母为 1，结果为 6。

## 用 stride 与 dilation 判断复用

窗口重叠上界的同余推导和 dilation 反例见 [Split-C、Split-W 与 Multi-W 指南的采样重叠章节](../pooling/split_c_split_w_multi_w_capacity_contract.md)。用该上界判断窗口间的复用机会，再根据输出分片、布局和真实片上驻留核算实际搬运范围。

## 布局与 UB 槽位怎样决定切分

标准紧凑 NCHW 的 W 连续，NHWC 的 C 连续。分块布局、视图和非标准 stride 按真实地址求搬运范围。[原生布局与转换成本](../pooling/native_layout_and_conversion_cost.md)

| 分工候选 | 需要满足的条件 | 成本项 |
|---|---|---|
| 按输出行或平面分核 | 一个核计算同一输出行中相邻的多个窗口 | 输入行能否在 UB 中留到下一窗口，跨核重复读几行 |
| 按 C 块分核 | 各通道独立，按实际 stride 取窗口中的通道片 | NHWC 每个位置的通道块连续，NCHW 可以分 C 平面 |
| 按 `OH×OW` 或 `C×OW` 组合分核 | 单轴独立输出太少，组合后的每个输出仍有唯一写者 | 任务数、碎片搬运、各轴尾长 |
| 小图或单个 C 块全载 | 输入工作集、输出及临时量能同时驻留 | 全载不可行时沿 W 或 OW 再分段，跨段维护窗口状态 |

设 `winB`、`outB` 是各自一个物理槽的对齐字节数，`cin`、`cout` 是对应槽数，另有实际比较/累加中间量及固定预留。需满足 `cin*winB+cout*outB+tmpB+reserve≤U`。若 `kH*kW*Ct` 个数据确实打包成一个连续 UB 槽且只作一次整体对齐，`winB=align_up(kH*kW*Ct*e,a)`。若每行独立分配，则分别对齐再相加。以 `kH=kW=3,Ct=3,e=2 B,a=32 B` 为例，整体 54 B 对齐后占 64 B，每行 18 B 独立对齐则共 96 B。输入双槽时分别是 128 B、192 B，输出和临时量仍需另计。GM 侧的断续行、通道片和 dilation 间隔保留各自地址。[Split-C、Split-W 与 Multi-W 的容量和分发](../pooling/split_c_split_w_multi_w_capacity_contract.md)

## 从输出片反查所需输入区

一段从 `o0` 起、含 `t>0` 个合法连续输出的 tile，其输入地址包围区间为 `[o0*S-pL, (o0+t-1)*S-pL+(K-1)*d]`。与 `[0,D-1]` 取交集得到合法搬运范围，区间内仍可能有步孔。沿用原卡的 `D=9,K=3,S=d=2,pL=pR=0` 例，首片输出 0、1 用输入 0、2、4、6，末片输出 2 用 4、6、8。两片各自拥有对应输出，输入 4、6 可能被重复读取。若搬入连续包围区，首片传 7 个位置，其中 4 个实际参与采样，UB 容量按稠密搬运核算。

实现时让 Host 交接有效输出起点、tile 长度及实际布局，Kernel 由输出轴公式求输入起点与写回范围。边界至少分别核对首窗 padding、最后一个合法采样、stride/dilation 产生的不可达位置。若返回最大值索引，再加一个跨窗并列元素例，核查输出索引是输入元素位置并符合原算子约定。[池化索引与阶段归属](multiaxis_tails_pool_indices_and_phase_ownership.md)
