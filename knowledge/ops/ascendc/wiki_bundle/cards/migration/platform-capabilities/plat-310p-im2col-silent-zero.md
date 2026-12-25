---
title: 310P 硬件 im2col 在 stride 与 filter 都大于 1 时静默输出全零
summary: 310P（dav-m200）上用 LoadData3DParamsV2Pro（mode 0）或 V1 多块（mode 3）做硬件 im2col 时，stride 大于 1 且 filter 大于 1 的组合不报错、A 面板全零；filter 为 1x1 或 stride 为 1 时正常。落地方案是 4 相位堆叠成 stride-1 图后走硬件 im2col，或软件 im2col；V1 单块（mode 1）有一次通过反例，未复核不能判死。
use_when:
  - 310P 上 stride=2、3x3 卷积核的 conv 用 LoadData3DParamsV2Pro 展开，输出全零且无报错
  - 全零不随 l1W 改变，换 10、12、14、16 四个宽度每个 m、每个 tap 都是 0
  - filter 换成 1x1 后 stride=2 立即正常，能解出 m 到 (h·S, w·S) 的栅格映射
  - 准备在 310P 上给硬件 im2col 加 stride 支持，想确认哪些参数组合可用
platforms: [310p]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/data-movement, symptom/wrong-result, mechanism/platform-capability, technique/probe, technique/guard-check, api/LoadData3DParamsV2Pro, api/LoadData3DParamsV1, api/Mmad]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/310p_im2col_stride_gt1_filter_gt1_silent_zero.md
---

# 310P 硬件 im2col 在 stride 与 filter 都大于 1 时静默输出全零

## 适用条件

- 适用于 310P（Ascend310P3 / dav-m200，CANN 9.0.0）上用 LoadData3DParamsV2Pro（mode 0）或 LoadData3DParamsV1 多块（mode 3）做卷积滑窗硬件 im2col 展开的 kernel 直调场景；参数编码里 filterConfig 同时带 filterH、filterW、strideH、strideW。
- 证据来自单一探针（固定 C1=1、有限 filter 矩阵），不能外推到所有算子与形状；V1 单块（mode 1）不在本卡结论范围内。

## 要点

**判别：全零有指纹。** 探针把 fmap 填成 1,2,3 这类斜坡、B 放单位阵，A 面板理论上应逐元素复现窗口内容；实际在 mode 0 与 mode 3 上每个 m、每个 tap 都是 0，且换 l1W=10/12/14/16 四个宽度结果不变。这是参数组合被硬件判为不可用，且没有错误码。数据没搬进来或布局算错的指纹不同：那类问题通常随宽度或 m 变化。看到全零先做宽度扫描，四个宽度全零时优先怀疑参数组合非法，不要继续调 l1W、mStart、l1H。

**成立的组合与反例。**

| 参数组合 | 行为 |
| --- | --- |
| stride=2 加 filter 1x1（mode 0 与 mode 3） | 正常，能解码出 m 到 (h·S, w·S) 的栅格映射，R=(l1W-1)/S+1 |
| stride=1 加 filter 3x3（V2Pro，M=16 单块探针） | 通过 |
| stride=1 加 filter 3x3（mode 3 多块，M=48） | 有一次 FAIL 观测（max|diff| 约 8.96e2，bad=5984/6912） |
| stride=2 加 filter 3x3（mode 0 与 mode 3） | A 面板全零，四个宽度全部复现 |
| stride=2 加 filter 3x3（V1 单块 mode 1，M=16 prepad） | 一次 PASS（max|diff|=0，bad=0/2304），最终探针未复跑，未定论 |

**替代写法。** stride 大于 1 且 filter 大于 1 时，mode 0/3 上不要走硬件 im2col。已落地的方案是 4 相位堆叠：host 把输入按 (h%2, w%2) 拆成 4 个相位平面，拼成一张 stride-1 的图，filter 与权重按相位重排，之后 S=1 的硬件 im2col 正常工作；代价是 host 侧拆相位与重排权重，且 s=2 时 K 维含零 tap，代价未量化。其余选择是软件 im2col 或窗口直读，把 stride 吸收进地址计算，搬运量随 filter 的 tap 数放大。filter 为 1x1 时硬件 im2col 仍可用，已验证。

**机制层现状与探针设计。** V2Pro 走 img2colv2_cbuf_to_ca，V1 走 img2col_cbuf_to_ca，两者不属于同一 intrinsic 家族；头文件只给参数编码，没有参数组合合法性表。窗口覆盖假设（最后窗口要求 l1W 不小于 (R-1)·S + kH）只能解释部分宽度，l1W 加到 16 仍全零，机制未定论。探针必须同时扫 filter 1x1 加 stride 大于 1、filter 大于 1 加 stride 大于 1 两组；只测前一组会得出支持 stride 的假结论。

## 验证与边界

- mode 0/3 的全零：k=3x3、s=2、P=0、prepad 后 H=W=10，l1W=10/12/14/16 下 A 面板所有 (m, tap) 全零，max|diff|=1.024e+03、bad=1936/2304（310P，CANN 9.0.0，单次上板探针）。
- V1 单块（mode 1）的 s=2 加 filter 3x3 只在 M=16 prepad 探针上通过过一次，最终探针未复跑；这条不能当可用依据，也不能据此把 V1 整体判死。
- mStart 非 0、stride 大于 1 加 filter 1xN/Nx1、dilation 与 stride 的交互、其他 l1H/l1W、其他代际均未验证，不外推。
- 硬件为何返回全零、是否存在精确的非法条件，机制层未公开；4 相位方案的代价未量化。

## 来源与关联

- 来源：310p_im2col_stride_gt1_filter_gt1_silent_zero.md（`ops/ascendc/runbooks/performance/`），支持全零指纹、参数组合对照表与 4 相位替代方案；机制描述依据其中引用的 dav_m200/kernel_operator_mm_impl.h 与 kernel_struct_mm.h 实现核对。
- 手写 Mmad 在 910B2C 上的静默错误（LoadData3D 只对 16x16 正确）见 [手写 Mmad 的静默错误](../../debugging/runtime-faults/manual-mmad-silent-corrupt.md)。
- 310P 上没有 DataCopyPad 时的替代决策见 [310P 没有 DataCopyPad](../../implementation/data-movement/datacopypad-fallback-replacement.md)。
