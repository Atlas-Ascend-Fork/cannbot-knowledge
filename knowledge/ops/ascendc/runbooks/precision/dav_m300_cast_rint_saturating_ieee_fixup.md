---
type: Runbook
title: 310B CAST_RINT 降转饱和 errata 与 IEEE 修正
description: dav-m300 上 fp32→fp16/bf16 的 CAST_RINT 为饱和转换（NaN→0、溢出/±Inf→dtype max），需在
  fp32 域用 Compare/Select 修正回 IEEE 语义。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# 310B CAST_RINT 降转饱和 errata 与 IEEE 修正

## 现象

在把 AdaptiveInstanceNormalization2DBackward 迁移到 310B（dav-m300 / DAV_3002，CANN 8.5.1）时，kernel 的 fp32 计算结果在 Phase2 末尾用 `Cast(y, gv, RoundMode::CAST_RINT, cur)` 降转到 fp16/bf16 输出。该算子的 `std` 来自 randn，`grad_var ∝ std^-3`，因此 fp32 中间结果经常出现极大有限值以及 ±Inf/NaN；但 device 输出与 torch 语义不一致。

为定位，编写并执行 `probe_cast.py`：一个最小单 block cast 探针 kernel（输入 fp32，`Cast(..., CAST_RINT, n)` 到 T，再 cast 回 fp32），输入向量包含 65504、65520、70000、1e6、1e9、±Inf、NaN、±3.5e38。实测原文（节选）：

```
--- fp16 ---
  in=70000.0 out=65504.0
  in=1000000.0 out=65504.0
  in=-1000000.0 out=-65504.0
  in=       inf out=65504.0
  in=      -inf out=-65504.0
  in=       nan out=0.0
--- bf16 ---
  in=1000000.0 out=999424.0
  in=       inf out=3.3895313892515355e+38
  in=      -inf out=-3.3895313892515355e+38
  in=       nan out=0.0
```

结论：`CAST_RINT` 在 dav_m300 上是**饱和转换**，不是 IEEE 最近舍入到 Inf——NaN 被映射为 0，有限溢出和 ±Inf 被钳到 ±dtype max。torch 的 `.to(float16/bfloat16)` 对 NaN 保 NaN、对溢出/Inf 保 ±Inf，因此该 errata 会让含 std=0 或大动态范围的用例出现 NaN 位置失配与溢出符号/种类失配。

## 适用场景

- 工程形态：AscendC torch-extension raw-launch（`torch.ops.npu.*`），kernel 内自行做 fp32→fp16/bf16 输出降转。
- API 路径：`Cast(dst, src, RoundMode::CAST_RINT, count)`，dav_m300 的 `vec_vconv` 实现。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1。
- 粒度：逐元素输出降转（本算子主 kernel 与通道归约 kernel 两处）。
- 路线优先级：recommended_fastpath（在 fp32 域做一次 Compare/Select 修正，代价约为每 tile 7 个向量指令）。
- 不适用：输出本身为 fp32（无降转）；或迁移契约明确允许特殊值透传（须在报告声明）。

## 根因

dav_m300 的 `CAST_RINT` 降转指令对非有限值采用饱和语义（NaN→0，|v|>溢出中点→±dtype max），而 torch/IEEE 语义要求 NaN→NaN、溢出→±Inf；两者在 std 可接近 0 的 AdaIN 反向输出域必然分叉。

机制推导：fp16 的 RNE 溢出中点是 65520（`65504` 与 `65536` 的精确中点，fp32 可精确表示；tie-to-even 下中点舍入到偶数的 `65536`，即溢出为 Inf），bf16 的中点是 `2^128 - 2^119 ≈ 3.39617752923046e38`（bf16 max `3.3895313892515355e38` 与 `2^128` 的中点，同样可被 fp32 精确表示，tie→even→Inf）。因此正确修正是：先做饱和 `Cast`，再用 fp32 源值与阈值做**闭区间**比较：`v >= +TH` → +Inf 位型，`v <= -TH` → -Inf 位型（中点本身必须归 Inf；用 `GT/LT` 的开区间会漏掉精确 tie 点、保留饱和值）；NaN 用 `Compare(v, v, EQ)` 得到「非 NaN」掩码（NaN 时 EQ 为 false），用 `Select` 把 NaN 位型写回。注意不能只对「超 dtype max」判断，因为 65520 与 65504 之间还必须保持 RNE 的 65504。

## 解决配方

Before（Phase2 输出降转，主 kernel）：

```cpp
if constexpr (sizeof(T) == 4) {
    Adds(y, gv, 0.0f, cur);
} else {
    Cast(y, gv, RoundMode::CAST_RINT, cur);   // 饱和：NaN->0, 溢出->dtype max
}
PipeBarrier<PIPE_V>();
```

After（新增 IEEE-cast 修正；`T` 为 half 或 bfloat16_t）：

```cpp
template <typename T> struct IeeeCastTraits;
template <> struct IeeeCastTraits<half> {
    static constexpr int16_t POS_INF = 0x7C00;
    static constexpr int16_t NEG_INF = static_cast<int16_t>(0xFC00);
    static constexpr int16_t QNAN    = 0x7E00;
    static constexpr float   TH      = 65520.0f;    // fp16 RNE 溢出中点（精确 tie 点，GE 时归 Inf）
};
template <> struct IeeeCastTraits<bfloat16_t> {
    static constexpr int16_t POS_INF = 0x7F80;
    static constexpr int16_t NEG_INF = static_cast<int16_t>(0xFF80);
    static constexpr int16_t QNAN    = 0x7FC0;
    static constexpr float   TH      = 3.39617752923046e38f;  // bf16 RNE 溢出中点 2^128-2^119（fp32 精确可表示）
};

__aicore__ inline void CastIeee(const LocalTensor<T>& dst,
                                const LocalTensor<float>& src, uint32_t cur) {
    Cast(dst, src, RoundMode::CAST_RINT, cur);      // 先拿饱和结果
    PipeBarrier<PIPE_V>();
    if constexpr (sizeof(T) != 4) {
        LocalTensor<uint8_t> mask = b_mask_.Get<uint8_t>();
        // Select 在 dav_m300 只有 half/float 特化；bf16 按位重解释为 half
        LocalTensor<half> dh   = dst.template ReinterpretCast<half>();
        LocalTensor<half> pos  = b_pos_.Get<T>().template ReinterpretCast<half>();
        LocalTensor<half> neg  = b_neg_.Get<T>().template ReinterpretCast<half>();
        LocalTensor<half> nanv = b_nan_.Get<T>().template ReinterpretCast<half>();

        Compare(mask, src, src, CMPMODE::EQ, cur);   // NaN 处为 0
        PipeBarrier<PIPE_V>();
        Select(dh, mask, dh, nanv, SELMODE::VSEL_TENSOR_TENSOR_MODE, cur);
        PipeBarrier<PIPE_V>();
        CompareScalar(mask, src, IeeeCastTraits<T>::TH, CMPMODE::GE, cur);   // 闭区间：tie 点 == TH 也归 Inf
        PipeBarrier<PIPE_V>();
        Select(dh, mask, pos, dh, SELMODE::VSEL_TENSOR_TENSOR_MODE, cur);
        PipeBarrier<PIPE_V>();
        CompareScalar(mask, src, -IeeeCastTraits<T>::TH, CMPMODE::LE, cur);  // 负侧对称：tie 点 <= -TH 归 -Inf
        PipeBarrier<PIPE_V>();
        Select(dh, mask, neg, dh, SELMODE::VSEL_TENSOR_TENSOR_MODE, cur);
        PipeBarrier<PIPE_V>();
    }
}

__aicore__ inline void BuildCastConsts() {
    if constexpr (sizeof(T) != 4) {
        LocalTensor<int16_t> p = b_pos_.Get<T>().template ReinterpretCast<int16_t>();
        LocalTensor<int16_t> n = b_neg_.Get<T>().template ReinterpretCast<int16_t>();
        LocalTensor<int16_t> q = b_nan_.Get<T>().template ReinterpretCast<int16_t>();
        Duplicate(p, IeeeCastTraits<T>::POS_INF, ADB_TILE);
        Duplicate(n, IeeeCastTraits<T>::NEG_INF, ADB_TILE);
        Duplicate(q, IeeeCastTraits<T>::QNAN,    ADB_TILE);
        PipeBarrier<PIPE_V>();
    }
}
```

调用点改为 `CastIeee(y, gv, cur);`，并在 `Init` 中为 16-bit 输出申请 `b_mask_`（`ADB_TILE/8+32` 字节）与 pos/neg/nan 三块常量 buffer，在 Phase2 入口调用一次 `BuildCastConsts()`。

## 设计决策

- 先用饱和 `Cast` 再修正，而不是「在 fp32 域把越界值替换成某种能被饱和 cast 成 Inf 的值」：饱和 cast 永远产生不了 Inf，所以必须在 cast 之后改位型。
- bf16 通过 `ReinterpretCast<half>` 复用 half 的 `Select`：`vsel` 是 16-bit lane 的按位选择，不关心数值解释；常量按 bf16 位型 `Duplicate` 到 int16 视图。接口注释虽写「T half/Float」，impl 的 `static_assert` 只约束 mask 类型，按位路径可用，并已由探针与全量精度实证。
- NaN 用 `Compare(src, src, EQ)` 一次比较得到；不要用「abs(v)>dtype max」判断 NaN。
- 代价：每 tile 1 Cast + 3 Compare/CompareScalar + 3 Select，16-bit 路径额外 3×TILE×2B 常量 + mask，本算子 UB 预算仍够。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）。
- 工具链：CANN 8.5.1（远程 CANN，bisheng 编译），raw-launch（`aclrtlaunch_*`）。
- 算子形态：torch-extension，双 kernel（主归约/逐元素 + 通道归约）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 探针原始（修正前，fp16）：`in=70000 → 65504`、`in=1e6 → 65504`、`in=inf → 65504`、`in=-inf → -65504`、`in=nan → 0`；bf16：`in=inf → 3.3895e38`、`in=nan → 0`。来源平台：310b；证据等级：tool_observed。
- 探针修正后（fp16，**早期 GT 配方**）：`in=70000 → inf`、`in=1e6 → inf`、`in=inf → inf`、`in=-inf → -inf`、`in=nan → nan`、`in=65520 → 65504`；bf16 同样 `inf→inf, -inf→-inf, nan→nan`。⚠ 其中 `65520 → 65504` 是旧 `CMPMODE::GT` 在精确 tie 点上残留的差异：torch/IEEE RNE 给 `inf`（CPU 实测 `torch.tensor(65520.).to(torch.float16)=inf`）。本卡配方已改为 `GE`（负侧 `LE`）并使用精确中点常数，该点现回 `inf`；详见失效边界。来源平台：310b；证据等级：tool_observed。
- 全量精度在加入修正并通过通道归约修正后为 82/82 通过（50 JSON + 32 补充，含 std=0/负/tiny/huge 与 subnormal），无 failed tag。来源平台：310b；证据等级：tool_observed。
- 最终 pytest 4 项测试全部通过（含 json 全量、边界、subnormal、确定性）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：errata 的硬件/ISA 层根因未追踪（只到 probe 层）；不同 CANN 版本或 310B 子型号是否仍饱和未验证。
- 该修正只覆盖 kernel 内的 `Cast(CAST_RINT)` 降转；若改用 `DataCopy` 的转换重载或外部 aclnn cast，需重新实证。
- NaN 只保证「是 NaN」，不保证 payload/符号位与 torch 逐位一致（写入 canonical qNaN）。
- 阈值比较必须用**闭区间**：fp16 精确中点 `65520.0f` 与 bf16 精确中点 `3.39617752923046e38f` 都是 tie-to-even→Inf 的点。旧配方 `CMPMODE::GT`（正侧）/`LT`（负侧）在这些点上判否，会保留饱和的 ±dtype max（fp16 `65520→65504`），与 torch `.to(float16/bfloat16)` 给 ±Inf 不同；若沿用近似 bf16 常数 `3.396e38f`（比精确中点低约 `1.77e34`，约数百个 fp32 值），`GT` 还会把该带内本应舍入到 bf16 max 的值误置 ±Inf。本卡已改 `GE/LE` + 精确中点，`v==65520.0f` 与 bf16 精确中点都与 torch 一致；沿用旧 `GT/LT` 或近似常数的版本必须在报告中声明该 tie 点/带内偏差。
- subnormal 不在本 errata 范围：本算子 Div/Muls 路径的 subnormal 用例通过（无 FTZ 迹象），见 [相关卡片](../precision/subnormal_no_ftz_div_muls_cast_310b.md)。
- 若上层契约允许特殊值透传（例如明确只要求有限值域），可不修正，但必须在报告中声明输入域限制。

## 坏实践

- 把 `CAST_RINT` 当 IEEE cast 直接用于输出，随后用「fp16 溢出应为 Inf」的假设写测试/阈值——会在 std=0 的平面上出现 NaN 位置失配，误判为 reduction 错误。
- 只在主 kernel 修 cast、忘记第二个归约 kernel（见 [grad_weight Inf/NaN 语义卡](adain_bwd_grad_weight_inf_nan_per_element_scale.md)）：grad_weight/grad_bias 仍会残留 NaN 失配。
- 用 DataCopy 的隐式 dtype 转换来「顺带」做降转——底层仍是同一饱和转换，不会绕过 errata。

## 误诊

- 初看 `grad_input ratio=0.994` 且 `nan_mm>0` 时容易归因为「归约顺序/精度不足」；实际是 cast 把 NaN 变成 0。判别方法：看 nan_mm 是否等于 unmatched 数、且失败集中在 std=0 的平面。

