---
title: 310P 参考算术被内部量化到 fp16：逐 op 探针定舍入链，再照链复刻
summary: 310P 的 torch fp32 matmul/conv 在 device 上是 fp16 操作数 RNE 舍入加 fp32 累加，纯 fp32 实现反而与 device golden 差 1 到 4 ulp 过不了紧门；scatter 累加链按 dtype 与参考实现双重不对称。复刻前用两操作数探针和双链逐位计数定参考链；torch.exp2(-inf) 返回 NaN 属参考缺陷，实现侧改有限大负数加自然 Exp。
use_when:
  - 纯 fp32 实现与 CPU fp64 只差 1e-7，却与 device golden 差 1e-4 量级，fp32 末态过不了 MERE < 2^-13 这类紧门
  - scatter/index_add 类算子换 dtype 后逐位相等性忽好忽坏，同族算子的累加链套不上
  - masked softmax 参考里 score 逐位正确而 den=sum(e) 变 NaN，输出饱和成 ±65504
  - 微探针打印 exp2(-inf) -> [nan, nan, 0.0, 1.0, 2.0]，同输入 exp(-inf) 是 0.0
platforms: [310p]
exec_model: [cube]
scope: [host, kernel]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, mechanism/accumulator-precision, mechanism/rounding-mode, mechanism/nan-propagation, technique/ab-compare, technique/bit-exact-compare, api/Mmad, api/Exp]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ol_553_scatter_accumulate_numeric_semantics_are_dtype_a.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/310p_torch_exp2_neg_inf_nan_reference_errata.md
---

# 310P 参考算术被内部量化到 fp16：逐 op 探针定舍入链，再照链复刻

## 适用条件

- 310P（Ascend310P3，dav-m200）上以 device 输出为 golden 的算子移植与验收：先判参考算术的真实舍入链，再决定复刻路线或按缺陷归类。实测 CANN 9.0.0，exp2 探针在 torch_npu 2.9。
- 不覆盖其他代际：950、a2、a3 的 fp32 matmul 语义不同，推断不可迁移。参考是 CPU 真 fp32/fp64 真值，或输出门较松（纯 fp32 已能过）时，复刻路线不适用。
- exp2 的 NaN 行为绑定 torch_npu 版本，升级后先重跑微探针再下结论。

## 要点

**先判参考 matmul 是否 fp16 内部量化，用两操作数探针。** 取两个都非平凡的操作数 A、B（不要用 1 或 0），device 上算 gold = A@B；CPU 侧构造 rnd = Q16(A)@Q16(B)（fp32 累加）与 fact = 纯 fp32 A@B。gold 与 rnd 逐位相同、与 fact 差约 1e-3，参考即为 fp16 操作数加 fp32 累加。实测四组形状（K/V=64/48、64/64、24/61、128/112）全部逐位相同，与纯 fp32 模型差 6.984e-04 到 2.272e-03。辅助指纹：纯 fp32 实现与 CPU fp64 只差 1e-7，却与 device golden 差 1e-4 且集中在 fp32 末态输出。此时在向量路径里换累加次序没有用（实测 seq/tree/slice 等七种次序全部差 1 到 4 ulp），方向本身就错；n=1 的 matvec 与 n=16 的 matmul 逐位相同只是"同一路径"的线索，不能单独作判据。

**逐 op 定档：eager fp32 算子按 op 区分。** matmul/bmm/conv 是 fp16 操作数加 fp32 累加（fp16 模拟与 device 同舍入类，matched 0.9994 到 1.0；纯 fp32 模拟 matched 只有 0.17 到 0.25）；softmax/sigmoid/SiLU/layer_norm/exp/adaptive_avg_pool1d 是精确 fp32（maxabs 1e-7 到 6.1e-5），不受该规则影响。CPU 参考侧用 `x.half().float()` 加 fp32 累加模拟，纯 fp32 参考会系统性高估候选误差；"同舍入类"不等于逐位一致，不同 K 切分仍可能挂紧门。

**torch 侧的逐位等价写法。** 2 维 `torch.matmul(fp16, fp16, out=fp32)` 与 golden 的 fp32 matmul 逐位一致（小样本与 M=33280/K=384/N=1536 大 shape 均 maxabs=0.0）；3 维/4 维传 fp32 out 直接报 expected dtype Half but got dtype Float，带 batch 维保留普通 fp32 matmul。fp16 输出再 cast 回 fp32 不等价（maxabs 9.77e-4）。kernel 侧逐位复现用裸 `Mmad`：操作数 `Cast(CAST_NONE)` 舍到 fp16、同一 K 分块（Kpad 16 对齐补到 64/128，补零行列不影响 fp32 和）、四条同步边沿齐全、CO1 按 BLOCK_MODE_MATRIX 的分形映射读出；`LoadData2dParams` 的 srcStride A 侧固定 4 个分形、B 侧是 Kpad/16，两者互换在 Kpad=64 时被掩盖、Kpad=128 时整片错。`MatmulImpl` 的 VECCALC(UB) 操作数路径实测与 vendor 累加一致但走软件仿真较慢；GM/ND 操作数路径的精度通过集随 tiling 声明游走（同一份数据仅改 tiling 声明，通过数 0/4 到 3/4 变动），不能作逐位复现路径。

**scatter 累加链按 dtype 与参考实现双重不对称。** 写 kernel 前先探针：对每个 dtype 把参考分别对两条候选链（原生 dtype 逐步链式加；fp32 累加加一次末轮 RNE）跑若干 shape，数逐位相等，实现胜出的链。NPU aclnn 参考下的 index_put 实测：fp32 原生链式（4/4），fp16 是 fp32 影子缓冲加一次末轮舍入（原生链式只 3/11，影子缓冲实现逐位 46/46），bf16 原生链式（7/7，fp32 影子 0/7）。链是 (SoC, 参考实现) 这一对的属性，同族算子可被不同参考评分：CPU aten 兜底参考下的 scatter 里 bf16 变成 fp32 影子加一次 RNE（逐位 16/16 对 2 到 3/16 的原生链式），且 fp16 原生链式对 fp64 真值 MERE 达 4.77，影子缓冲才保得住容差。继承同族算子的链表前先确认参考落在 NPU aclnn 还是 CPU 兜底，不同就对本算子的参考重跑双链探针。

**参考自身的链式地板不是 kernel 缺陷。** bf16 原生链式在抵消重槽位上继承参考的 1-ULP 链式地板：严格相对门 MARE 约 1.0 而 MERE 6-9e-4 在阈内，且自实现、CANN 输出、CPU 原生三方逐位一致。动 kernel 之前先做三方 diff；此签名下判定加"与 CANN 输出等价"档，属设计的判定阶梯，不放宽容差也不改 kernel。

**exp2(-inf) 返回 NaN 是参考缺陷。** 310P 的 torch_npu `exp2` 对 -inf 返回 NaN（同输入 `exp(-inf)` 返回 0，`exp2(-1e30)` 返回 0，与 FTZ 无关）。冻结 golden 在异构 kv_len 的 pad 位 masked_fill(-inf) 后统一 `exp2(s - m)`，pad 位变 NaN；先 `den = e.sum(-1)` 再清零 e 救不回分母（清零只影响 e），NaN 经 PV matmul 放大成 ±65504/1e7 垃圾。判别指纹：score 逐位正确、e 的有限位置 maxabs 约 6e-8、den 为 NaN、matched_ratio 恰等于无 padding 请求的占比。实现侧掩码改有限大负数（如 -1e30）加自然 `Exp`：`exp((s-m)·ln2)` 对有限负数正常下溢到 0，避开 exp2；若必须保留 -inf 语义，至少在调 Exp 前替换成有限大负数或清零。参考侧不改冻结 golden，用按精确 kv_len 分组、无 padding 的 dtype-faithful compose 绑定，受影响 case 用 CPU golden 裁决并在报告里归类为 reference 问题。

## 验证与边界

- 裸 Mmad 逐位只在 Kpad=64/128 且 K 小于等于 80 的形状上验证（K=128 的裸探针曾整片错，修 B 侧 srcStride 后只证到 K=80/Kpad=128 逐位）；更大 K 由主内核精度覆盖，不做全形状逐位声明。
- 两操作数探针在操作数退化（取值 1/0 或单操作数脉冲）时区分不了操作数量化与只量化输出，必须用非平凡操作数。
- GM/ND MatmulImpl 的负结果只覆盖 golden 逐位对齐 vendor bmm 的逐位敏感算子；下游有 fp16 容差或 probs 先 cast fp16 时 GM-fed 可通过。两条 MatmulImpl 路径累加序的确切机制（stepK/ND2NZ/K 分块）未追到指令级。
- torch.tanh(-inf)=NaN 是同族线索，来源缺 device 探针输出，不写成平台结论。
- Kpad 大于 128 未验证，UB 预算可能超限；复刻前提是参考本身正确，exp2(-inf)=NaN 这类参考缺陷按缺陷归类并 CPU 裁决，不要把实现也改成 NaN 去"匹配"。

## 来源与关联

- 来源：310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md（`ops/ascendc/runbooks/precision/`），支持两操作数探针、逐 op 分档、裸 Mmad 与 MatmulImpl 路径边界；ol_553_scatter_accumulate_numeric_semantics_are_dtype_a.md（同目录），支持双链探针规则与按 dtype、按参考实现的链表；310p_torch_exp2_neg_inf_nan_reference_errata.md（同目录），支持 exp2(-inf)=NaN 的判别与实现、参考两侧处置。
- MatmulImpl 的调度侧约束（未 Init 挂死、每核多次 IterateAll、transB 路径）见 [310P MatmulImpl 使用约束](../../debugging/runtime-faults/matmulimpl-usage-constraints.md)。
- Exp 的溢出与 subnormal 行为（950 侧）见 [3510 上 Exp 把 subnormal 清零、大输入溢出 inf：判别与 clamp 上界](../special-values/exp-overflow-ftz-clamp.md)。
