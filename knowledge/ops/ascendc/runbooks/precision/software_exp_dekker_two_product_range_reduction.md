---
type: Runbook
title: 软件 exp 需 Dekker 双乘规约 (<2 ulp)
description: fp32 直接算 y=x*log2e 的乘积舍入会带来约 46 ulp 误差；用 Dekker 拆分恢复乘积残差后软件 exp 降到约 2
  ulp。
tags:
- task.implementation
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# 软件 exp 需 Dekker 双乘规约 (<2 ulp)

## 现象

11_DequantSwigluQuant 的 SwiGLU 需要 `exp(-gate)`，而 int8 输出对最后一个 fp32 位非常敏感：`scale` 已逐位一致，仍有少量元素在 `.5` 边界翻转 ±1。

对 dav_m300 的能力核对显示 `Exp` 在 impl 里映射为单条 `vexp`（`UNARY_VEC_NORMAL_T32(ExpImpl, vexp, float, ...)`），属于近似指令，不能支撑 int8 逐位对齐。于是用“范围规约 + 多项式 + 指数位拼接”自写 fp32 exp，CPU 侧逐步验证：

1. 直接 `y = x*log2e`（fp32）+ `n=rint(y)` + `f=y-n` + 7 阶 Horner + `2^n` 拼接：**max 65 ulp，mean 14.4 ulp**，与 `torch.exp` 逐位相等只有 11.9%；
2. 把 `log2e` 拆成 `CHI + CLO` 两项（`f=(y-n)+x*CLO`）：仍有 **max 46 ulp，mean 12.7 ulp**；
3. 单独测多项式本身：max 1.55 ulp，说明误差不在多项式。

## 适用场景

- 工程形态：int8 量化输出、需要与 CPU `expf` 对齐的激活/门控；目标 dtype fp32。
- API 路径：只有 `Mins/Maxs/Muls/Adds/Mul/Sub/Cast(CAST_RINT)/ShiftLeft`（dav_m300 上 `Exp` 存在但映射为单条 `vexp` 近似指令、精度不足以支撑 int8 逐位对齐；无 `Exp2`/`Pow`，int32 的 And/Or 不可用）。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：`ExpF32` 单函数。
- 路线优先级：recommended_fastpath（软件 exp + Dekker 规约）。

## 根因

误差主项是**乘积 `x*log2e` 在 fp32 里的舍入**，不是系数表示、也不是多项式阶数。`y = fl(x·log2e)` 的误差最多 0.5 ulp(y)；当 `|y|≈114` 时其绝对误差约 4e-6，而 `2^f` 对 f 的敏感度是 `ln2`，折算成相对误差约 2.7e-6 ≈ 46 ulp。把 `log2e` 拆成高低两项只修正了“系数的表示误差”，修正不了“乘积本身的舍入误差”。必须在乘法层面恢复残差：用 Dekker 双乘把 `x*CHI` 的乘积误差算出来，再加回 `x*CLO`。

## 解决配方

修复前（普通 fp32 规约，误差 46~65 ulp）：

```cpp
__aicore__ inline void ExpF32(const LocalTensor<float>& dst, const LocalTensor<float>& src,
                              const LocalTensor<float>& tmp, const LocalTensor<int32_t>& ibuf,
                              uint32_t count)
{
    Muls(dst, src, 1.4426950408889634f, count);          // y = x * log2(e)
    Mins(dst, dst, 128.0f, count);
    Maxs(dst, dst, -126.0f, count);
    Cast(ibuf, dst, RoundMode::CAST_RINT, count);        // n = rint(y)
    Cast(tmp, ibuf, RoundMode::CAST_NONE, count);        // (float)n
    Sub(dst, dst, tmp, count);                           // f = y - n
    Muls(tmp, dst, 1.525273380405984e-05f, count);       // c7
    Adds(tmp, tmp, 1.5403530393381606e-04f, count);
    Mul(tmp, dst, tmp, count);
    Adds(tmp, tmp, 1.3333558146428443e-03f, count);
    Mul(tmp, dst, tmp, count);
    Adds(tmp, tmp, 9.618129107628477e-03f, count);
    Mul(tmp, dst, tmp, count);
    Adds(tmp, tmp, 5.550410866482158e-02f, count);
    Mul(tmp, dst, tmp, count);
    Adds(tmp, tmp, 2.402265069591007e-01f, count);
    Mul(tmp, dst, tmp, count);
    Adds(tmp, tmp, 6.931471805599453e-01f, count);
    Mul(tmp, dst, tmp, count);
    Adds(tmp, tmp, 1.0f, count);                         // tmp = 2^f
    ShiftLeft(ibuf, ibuf, static_cast<int32_t>(23), count);
    Adds(ibuf, ibuf, static_cast<int32_t>(0x3F800000), count);
    Mul(dst, tmp, ibuf.ReinterpretCast<float>(), count); // 2^f * 2^n
}
```

修复后（Dekker 双乘 + CHI/CLO + 移位拼指数；常数均为 CPU 端实测得到的 `CHIh/CHIl` 拆分）：

```cpp
// Software fp32 exp(x) = 2^(x*log2e), target <1-2 ulp:
//   * x clamped to [-87, 88]
//   * range reduction with a Dekker two-product so the *product* rounding
//     error of x*log2e is recovered (plain fp32 y = x*log2e loses up to
//     ~46 ulp at |x|~80: verified on CPU, mean 12.7 ulp)
//   * 2^f, f in [-0.5,0.5], degree-7 Taylor/Horner
//   * 2^n via integer exponent assembly (shift+add; int32 And/Or is broken
//     on 3002, shifts are the sanctioned path)
__aicore__ inline void ExpF32(const LocalTensor<float>& dst, const LocalTensor<float>& src,
                              const LocalTensor<float>& t1, const LocalTensor<float>& t2,
                              const LocalTensor<float>& t3, const LocalTensor<float>& t4,
                              const LocalTensor<float>& t5, const LocalTensor<int32_t>& ibuf,
                              uint32_t count)
{
    Mins(dst, src, 88.0f, count);
    Maxs(dst, dst, -87.0f, count);                       // x
    Muls(t1, dst, 1.4426950216293335f, count);           // p = x*log2e_hi
    Cast(ibuf, t1, RoundMode::CAST_RINT, count);         // n = rint(p)
    Cast(t2, ibuf, RoundMode::CAST_NONE, count);         // nf
    Sub(t5, t1, t2, count);                              // p - nf
    // Dekker split of x: t2 = ah, t3 = al
    Muls(t2, dst, 4097.0f, count);
    Sub(t3, t2, dst, count);
    Sub(t2, t2, t3, count);                              // ah
    Sub(t3, dst, t2, count);                             // al
    Muls(dst, dst, 1.925963033500011e-08f, count);       // x*log2e_lo
    // err = ((ah*bh - p) + ah*bl + al*bh) + al*bl
    Muls(t4, t2, 1.44287109375f, count);                 // ah*CHIh
    Sub(t4, t4, t1, count);
    Muls(t1, t2, -0.0001760721206665039f, count);        // ah*CHIl
    Add(t4, t4, t1, count);
    Muls(t1, t3, 1.44287109375f, count);                 // al*CHIh
    Add(t4, t4, t1, count);
    Muls(t1, t3, -0.0001760721206665039f, count);        // al*CHIl
    Add(t4, t4, t1, count);
    Add(t4, t4, dst, count);                             // + x*log2e_lo
    Add(t4, t4, t5, count);                              // f = y - n
    // 2^f，7 阶 Horner
    Muls(t1, t4, 1.525273380405984e-05f, count);         // c7
    Adds(t1, t1, 1.5403530393381606e-04f, count);
    Mul(t1, t4, t1, count);
    Adds(t1, t1, 1.3333558146428443e-03f, count);
    Mul(t1, t4, t1, count);
    Adds(t1, t1, 9.618129107628477e-03f, count);
    Mul(t1, t4, t1, count);
    Adds(t1, t1, 5.550410866482158e-02f, count);
    Mul(t1, t4, t1, count);
    Adds(t1, t1, 2.402265069591007e-01f, count);
    Mul(t1, t4, t1, count);
    Adds(t1, t1, 6.931471805599453e-01f, count);
    Mul(t1, t4, t1, count);
    Adds(t1, t1, 1.0f, count);                           // tmp = 2^f
    ShiftLeft(ibuf, ibuf, static_cast<int32_t>(23), count);
    Adds(ibuf, ibuf, static_cast<int32_t>(0x3F800000), count);
    Mul(dst, t1, ibuf.ReinterpretCast<float>(), count);  // 2^f * 2^n
}
```

## 设计决策

- 参数规约到 `[-87, 88]`：`2^88` 已在 fp32 上限内、`2^-87` 仍为正规约数；更远的饱和区与 `torch.exp` 的 0/inf 只差 <1e-30 相对，经行 scale 除法后不可见。超出范围直接 clamp，避免指数位拼接回绕。
- 指数拼接用 `ShiftLeft + Adds`，不用 int32 的 `And/Or`（dav_m300 上该族不可用）。
- 多项式保留 7 阶 Taylor/Horner：单独误差 1.55 ulp，已经低于乘积残差；没有为了 <1 ulp 再换 minimax 系数（收益小于 1 ulp，成本是重新验证）。
- 为压 UB，实际 kernel 把 `t4` 复用为 int32 指数缓冲的 float 视图、`t3` 在 gate 激活算完后复用 up 缓冲；算法不变（见 UB 预算卡）。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002），UB 用户 253952B。
- CANN：8.5.1；bisheng，C++17。
- CPU 对照：torch 2.9.0+cpu，`torch.exp` / double 参考。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 普通 fp32 规约：2,000,001 点扫描，max 65.0 ulp、mean 14.4 ulp，与 `torch.exp` 逐位相等 11.9%。来源平台：310b；证据等级：tool_observed。
- 仅 CHI/CLO 系数拆分：max 46.0 ulp、mean 12.7 ulp，与 `torch.exp` 逐位相等 7.7%。来源平台：310b；证据等级：tool_observed。
- 多项式单独对 `2^f`：max 1.55 ulp。来源平台：310b；证据等级：tool_observed。
- Dekker 双乘版本：max 2.00 ulp、mean 0.14 ulp（对精确参考）；与 `torch.exp` 逐位相等 92.4%、max 2.8 ulp、mean 0.11 ulp。来源平台：310b；证据等级：tool_observed。
- 修复后设备侧最终全量：int8 聚合失配比例 0.997302、max|Δ|=1。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 仍不是 glibc `expf` 的逐位复刻（92.4% 逐位相等）；残余的 ±1 int8 翻转属于 ulp 级，不能靠本方案承诺 0 误差。
- 该实现的误差与输入幅值强相关：`|x|` 越大，乘积残差修正带来的绝对精度收益越明显；小 `|x|` 时本来就接近正确舍入。
- 若平台支持 `Exp2`/`Pow` 或可用 int32 位运算，可简化指数拼接；dav_m300 的可用面不同，不能直接套用。
- 未决项：没有与设备侧 `vexp` 的实测 ulp 做同表对比（vexp 精度是从“只有单条指令”与翻转行为推断），设备侧只验证了最终 int8 聚合。

## 坏实践

- 把“多项式阶数不够”当作 exp 精度瓶颈，反复加高阶项；真正的大头是 `x*log2e` 的 fp32 乘积舍入。
- 只拆系数（CHI/CLO）就认为完成了双精度规约，忽略乘积本身的残差。

