---
title: 量化 golden 与器件量化模型不一致：先判归属再动 kernel
summary: 量化算子出现"很像 kernel bug"的精度失败时，先判差异归属：golden 把 P 建模成 HiFloat8 而器件量化成 MXFP8，会产生随 s2 奇部变化的假缺陷。四个判据定归属：回归斜率、舍入网格签名、第三方精确基准裁决、改器件不读的输入对比字节。参考侧另有两种反向失效：golden 复用实现自身的有损步骤（假通过），容差大于信号量级（全零也通过）。
use_when:
  - 失败按 s2 分组划分：128/256/512/1024 通过而 384/640/768/896/1152 失败，dQ/dK 全程正常
  - 失败时每个 kv 块退化程度相同，逐行统计标准差只有 0.0096，不是某一块被破坏
  - 量化算子验收里全零输出也能拿 matched_ratio 约 1.0 通过判定门
  - 反向 golden 对某个中间量施加了与 kernel 相同的取整或量化步骤
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/cast-chain, mechanism/relative-error, mechanism/nan-propagation, technique/ab-compare, technique/bit-exact-compare]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/quant_reference_must_not_share_lossy_step.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/diagnostics/reference_quantisation_model_mismatch.md
---

# 量化 golden 与器件量化模型不一致：先判归属再动 kernel

## 适用条件

- 量化或低精度算子精度验收中的差异归属判别：失败到底记在算子头上还是参考实现头上。非量化算子且输出量级为 O(1) 时，容差类失效通常不触发。
- 实测绑定 Ascend950DT（SoC Ascend950DT_9582）与 CANN 9.2.0，MXFP8 反向算子的 dQ/dK/dV 判别。HiFloat8 的具体偏置数值依赖该格式实现，换平台需重测；判别方法本身按机制推断可迁移。
- 本卡只做差值归属判定，不含任何"该算子精度达标"的结论。

## 要点

**先看症状再决定要不要进 kernel。** MXFP8 反向的 dV 在部分 s2 上超门限：128/256/512/1024 通过，384/640/768/896/1152 失败；失败时每个 kv 块退化程度相同（逐行统计 k 的标准差仅 0.0096，没有一行接近 1.0）；与 s1 无关；换 4 个随机种子结论不变。此时去 kernel 找"随 kv 块数变化的状态"方向就错了，真正的缺陷在参考实现。

**判据一：量回归斜率，不要只量距离。** rel_l2 把系统性缩放和噪声混在一起。改量回归斜率 `k = <device, gold> / <gold, gold>`，结构立刻显形：k 只取决于 kv 块数的奇部（3、6、12 对应 0.919；5、10 对应 1.045；1、2、4、8、16 对应 0.997），先预测后验证的 4 个点全部命中。

**判据二：只随奇部变就是舍入网格签名。** 块宽本身是 2 的幂，所以奇块数等价于奇 s2；softmax 后 P 约为 1/s2，即 (1/odd) 乘 2 的幂。2 的幂因子只平移浮点指数，尾数由奇部决定；"只随尾数变"是舍入网格的签名，循环、缓冲乒乓、竞态都不关心尾数，这一步就该把嫌疑从 kernel 转向数值格式。本例根因：golden 把 P 建模成扁平 HiFloat8 round-trip，器件把 P 量化成 MXFP8（E4M3 payload 加每 32 元素一个 E8M0 块缩放，沿收缩轴）。块缩放的作用正是消除量级依赖，所以器件的相对误差与量级无关、golden 的与量级有关；HiFloat8 是渐变精度格式，离 1.0 越远尾数越窄，实测 HiF8 对 P 的偏置最大 +7.8%。

**判据三：用双方都没生产的第三方基准裁决。** 两个模型之间的差值只是关于这一对的证据，不能单独指认其中一个。用精确 P 和双方共用的 E4M3 dO 离线重算 `dv_exact = p_exact^T · doDec`：device 对 exact 在 s2=128 到 1536 上平坦（rel_l2 0.051 到 0.059），golden 对 exact 与 HiF8 偏置逐项对应（s2=384 时 k=1.0789、s2=896 时 k=0.8961，约 1e-3 量级一致而非逐位相等）。golden 的误差就是它 P 模型的偏置。

**判据四：改器件不读的输入并对比字节。** 找算子确证不消费的输入（本例 p_scale 只出现在 kernel 入口签名里，从不被读），改它并对比输出哈希：P_SCALE 取 1/2 时器件 dv 哈希不变，取 3 时 golden 的 dv 哈希变了而器件仍逐字节不变。不需要机理假设即可证明 p_scale 这条通道上的差异全在参考侧；这条对照只承重这一条通道，s2 失败的归因由判据三承重。顺带的自检：2 的幂缩放使 golden 字节完全不变，符合正规范围内浮点格式应有的行为。

**参考侧的两种反向失效。** 与假失败相对，两种失效会让坏实现测成正确。其一是 golden 复用实现自身的有损步骤：反向 golden 对 ds 施加了与 kernel 相同的 HiFloat8 取整，主导误差在两侧抵消。逐项检查 golden 的每一步，问被测实现是否也做了这一步；参考应当在该步骤上比实现更精确。其二是容差大于信号量级：固定绝对容差按 O(1) 张量标定，梯度类张量常在 1e-2 以下，某分档判据 bf16 档 rtol=atol=2^-6、门为 matched_ratio 不低于 0.99，被测梯度量级约 9e-4 时全档失去分辨力；max|golden|=0.01809、atol 小于峰值的另一例里全零输出仍以 matched_ratio=0.9995 通过。atol 大于峰值只是充分条件，真正的判据是元素分布：绝大多数元素量级低于 atol 时该门不可能失败。每次报告分档结果都同时跑全零对照并发布原始分数行，全零也通过则该档结论无效；必要时只放大被测张量到真实量级后重测。

**修 golden 时把器件的钳位一并复制。** 把 golden 的 P 模型改成与器件一致（每 32 元素沿收缩轴取 amax，归一到 [256,512)，E4M3 量化后乘回块缩放）后，dV 在全部 s2 上平到 rel_l2 约 0.0466（原先 0.072 到 0.157）。写这个模型会撞到坑：E4M3FN 的最大正规数是 448（0x7F/0xFF 是 NaN），落在 (448,512) 的组会 cast 成 NaN 并污染整张 golden，RN 舍入下越过约 464 即变 NaN，确切阈值与实现相关，一律钳到 448 最稳。器件侧本来就有这个钳位，模型不复制的话只在个别 s2 上吐 NaN，很难归因。

## 验证与边界

- 全部数字实测于 Ascend950DT + CANN 9.2.0；HiF8 偏置、E4M3 的 NaN 阈值都依赖具体格式实现，换平台先重测。
- "奇部决定"是 P 约为 1/s2 带来的特化形式；可迁移的结论是"只随尾数变就看舍入网格"，不是 odd 函数本身。
- 一条失败的预测照录：预期 P_SCALE=3 会把原本通过的 s2=512 弄坏，实测没有（matched_ratio=0.9949）。偏置不是"典型值尾数"的简单函数，只有 HiF8 网格的某些尾数区间是坏的；机理只在"失败 s2 被修好"方向上成立，反方向未完全刻画。
- 共用有损步骤导致假通过、建错量化格式导致假失败，是参考侧失效的两个方向；判据一和判据四不互相替代，各承重各自通道。
- 梯度类张量量级远小于 O(1)，固定 atol 判据在其上普遍不可用；放大被测量时只动被测张量，不动输入与判据。

## 来源与关联

- 来源：reference_quantisation_model_mismatch.md（`ops/ascendc/guides/diagnostics/`），支持四个归属判据、MXFP8 与 HiFloat8 建模差异及 448 钳位；quant_reference_must_not_share_lossy_step.md（`ops/ascendc/runbooks/validations/`），支持共用有损步骤与容差大于信号两类假通过及其对照要求。
- golden 须复刻 kernel 的量化与舍回语义的总纲见 [golden 要复刻被测侧的数值语义：输入同源、输出量化、中间舍回与索引策略](golden-must-replicate-kernel-semantics.md)。
- 比对阈值与近零兜底口径见 [自建 MERE/MARE 比较器的口径：阈值按输出 dtype 取，近零改绝对误差](comparator-relative-error-caliber.md)。
- 全零对照与用例有效性（哨兵取值须能 FAIL）见 [红基线必须失败：ST 用例无效的六种测试侧成因](red-baseline-must-fail.md)。
