---
type: Runbook
title: 3002 Sin/Cos 被 arch 守卫排除，改用 vendor 同源多项式
description: AscendC Sin/Cos 的 lib/math 头把 __NPU_ARCH__ 白名单限定为不含 3002，dav_m300 无 vec
  sin/cos 实现；在 310B 上用基础 MemBase 向量 API 逐字搬运 CANN 8.5.1 vendor 同源有理逼近实现 sin/cos。
tags:
- task.migration
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T06:52:17Z'
platforms:
- 310b
---

# 3002 Sin/Cos 被 arch 守卫排除，改用 vendor 同源多项式

## 现象

把含 sin/cos 的算子移植到 310B（dav-m300 / DAV_3002）时，`AscendC::Sin` / `AscendC::Cos` 不可用：

- `tikcfw/lib/math/sin.h` 的 arch 守卫为
  `#if (defined(__NPU_ARCH__) && (__NPU_ARCH__ == 2201 || __NPU_ARCH__ == 2002 || __NPU_ARCH__ == 3510 || __NPU_ARCH__ == 5102 || __NPU_ARCH__ == 3003 || __NPU_ARCH__ == 3113))` —— **3002 不在白名单**，include 体内实现被整体跳过，符号在 3002 上解析为空。
- `tikcfw/impl/dav_m300/` 只有 30 个 impl 头（cache/common/data_copy/fixpipe/mm/proposal/reduce/atomic 等），**没有任何 vec sin/cos 实现**；整个 `lib/math` 下 sin/cos 是 Adv API 的高层实现，不是 3002 可用的内核指令。
- 因此直接调用 `Sin()`/`Cos()` 会在 3002 编译期/链接期失败（该 trace 是在写码前读头确认，未真正触发一次失败编译）。

## 适用场景

- 工程形态：AscendC MemBase kernel（torch-extension raw-launch 或等价）。
- 需要在 310B / DAV_3002 上计算 sin/cos（或同类 Adv API 超越函数，如 erf/tanh 同族）。
- 已验证平台：310B / dav-m300 / DAV_3002，CANN 8.5.1；本 trace 同时实测 `Cast<float,float>` 的 `CAST_ROUND`/`CAST_RINT`/`CAST_FLOOR` 在 dav_m300 可用。
- 路线优先级：`recommended_fastpath`（vendor 同源多项式）；不适用：能在 2201/2002 等白名单架构上直接用 `AscendC::Sin/Cos` 的场景。

## 根因

**3002 的 Adv API 超越函数头用架构白名单守卫，白名单不含 3002；且 dav_m300 MemBase 后端没有 sin/cos 向量指令，所以必须在 kernel 内自带一套 sin/cos 数值实现。**

要保证与厂商语义一致，不能随手拟合一个等价多项式，而应从 CANN 自带的 vendor 实现逐字搬运"归约 + π 补偿 + 有理逼近 + 符号"算序与系数。

## 解决配方

在 kernel 内用基础 MemBase 向量 API 实现 `M300SinFp32` / `M300CosFp32`，系数与算序逐字来自 CANN `asc/impl/adv_api/detail/math/{sin,cos}/*_common_impl.h`：

```cpp
// ---- vendor 8.5.1 sin/cos 常数（逐字）----
constexpr float SIN_INVPI = 0.3183098733425140380859375f;
constexpr float SIN_PI0   = 3.140625f;
constexpr float SIN_PI1   = 0.0009670257568359375f;
constexpr float SIN_PI2   = 6.2771141529083251953125e-7f;
constexpr float SIN_PI3   = 1.21644916362129151821136474609375e-10f;
constexpr float POLY_R0 = 2.604926501e-6f;
constexpr float POLY_R1 = -0.0001980894471f;
constexpr float POLY_R2 = 0.008333049340f;
constexpr float POLY_R3 = -0.1666665792f;
constexpr float COS_PI0     = 3.140625f;
constexpr float COS_PI1     = 0.0009670257568359375f;
constexpr float COS_PI2     = 6.2771141529083251953125e-7f;
constexpr float COS_PI3     = 1.21644916362129151821136474609375e-10f;
constexpr float COS_PI4     = -1.0290623200529979163359041220560e-13f;
constexpr float COS_PI_DOWN = 1.57079637050628662109375f;
constexpr float COS_RESDOWN = -0.00000004371139000189375f;

__aicore__ inline void M300SinFp32(const LocalTensor<float>& dst, const LocalTensor<float>& src,
                                   const LocalTensor<float>& x0, const LocalTensor<float>& round,
                                   const LocalTensor<float>& kpi, uint32_t n)
{
    // k = round(x * 1/pi)   (CAST_ROUND == round half away from zero, vendor SinRound)
    Muls(round, src, SIN_INVPI, n);
    PipeBarrier<PIPE_V>();
    Cast<float, float>(round, round, RoundMode::CAST_ROUND, n);
    PipeBarrier<PIPE_V>();
    // x0 = x - k*pi0 - k*pi1 - k*pi2 - k*pi3
    Muls(kpi, round, SIN_PI0, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, src, kpi, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, SIN_PI1, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, SIN_PI2, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, SIN_PI3, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    M300PolySign(dst, x0, round, kpi, n, false);
}

__aicore__ inline void M300CosFp32(const LocalTensor<float>& dst, const LocalTensor<float>& src,
                                   const LocalTensor<float>& x0, const LocalTensor<float>& round,
                                   const LocalTensor<float>& kpi, uint32_t n)
{
    // k = round(x/pi + 1/2)  (CAST_RINT == ties to even, vendor CosRound)
    Muls(round, src, SIN_INVPI, n);
    PipeBarrier<PIPE_V>();
    Adds(round, round, 0.5f, n);
    PipeBarrier<PIPE_V>();
    Cast<float, float>(round, round, RoundMode::CAST_RINT, n);
    PipeBarrier<PIPE_V>();
    // x0 = x - k*pi0 - k*pi1 + pi/2 - k*pi2 - k*pi3 - k*pi4 + resdown
    Muls(kpi, round, COS_PI0, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, src, kpi, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, COS_PI1, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    Adds(x0, x0, COS_PI_DOWN, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, COS_PI2, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, COS_PI3, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    Muls(kpi, round, COS_PI4, n);
    PipeBarrier<PIPE_V>();
    Sub(x0, x0, kpi, n);
    PipeBarrier<PIPE_V>();
    Adds(x0, x0, COS_RESDOWN, n);
    PipeBarrier<PIPE_V>();
    M300PolySign(dst, x0, round, kpi, n, true);
}

__aicore__ inline void M300PolySign(const LocalTensor<float>& dst, const LocalTensor<float>& x0,
                                    const LocalTensor<float>& round, const LocalTensor<float>& kpi,
                                    uint32_t n, bool isCos)
{
    // kpi = x0^2
    Mul(kpi, x0, x0, n);
    PipeBarrier<PIPE_V>();
    // dst = floor(k/2)*4 - 2k + 1  (== (-1)^k)
    Muls(dst, round, 0.5f, n);
    PipeBarrier<PIPE_V>();
    Cast<float, float>(dst, dst, RoundMode::CAST_FLOOR, n);
    PipeBarrier<PIPE_V>();
    Muls(dst, dst, 4.0f, n);
    PipeBarrier<PIPE_V>();
    Muls(round, round, -2.0f, n);
    PipeBarrier<PIPE_V>();
    Add(dst, dst, round, n);
    PipeBarrier<PIPE_V>();
    Adds(dst, dst, 1.0f, n);
    PipeBarrier<PIPE_V>();
    // round = P(x0^2) = (((R0*t + R1)*t + R2)*t + R3)*t + 1
    Muls(round, kpi, POLY_R0, n);
    PipeBarrier<PIPE_V>();
    Adds(round, round, POLY_R1, n);
    PipeBarrier<PIPE_V>();
    Mul(round, round, kpi, n);
    PipeBarrier<PIPE_V>();
    Adds(round, round, POLY_R2, n);
    PipeBarrier<PIPE_V>();
    Mul(round, round, kpi, n);
    PipeBarrier<PIPE_V>();
    Adds(round, round, POLY_R3, n);
    PipeBarrier<PIPE_V>();
    Mul(round, round, kpi, n);
    PipeBarrier<PIPE_V>();
    Adds(round, round, 1.0f, n);
    PipeBarrier<PIPE_V>();
    // round = x0 * P
    Mul(round, round, x0, n);
    PipeBarrier<PIPE_V>();
    // dst = round * sign
    Mul(dst, round, dst, n);
    PipeBarrier<PIPE_V>();
    if (isCos) {
        Mins(dst, dst, 1.0f, n);
        PipeBarrier<PIPE_V>();
        Maxs(dst, dst, -1.0f, n);
        PipeBarrier<PIPE_V>();
    }
}
```

关键可用性事实（本 trace 读头确认）：`kernel_operator_vec_vconv_impl.h` 对 dav_m300 注册了
`REGISTER_CAST_ONLY_ROUND(EQUAL, VCVT_F32_TO_F32, float, float, ...)`，即 f32→f32 的 `CAST_RINT/CAST_ROUND/CAST_FLOOR/CAST_CEIL/CAST_TRUNC` 可用（不支持 `CAST_NONE`），这是 `k = RoundToInt(x/π)` 与 `(-1)^k` 的 `floor(k/2)` 的实现基础。

## 设计决策

- 选择 vendor 同源多项式而不是自行拟合：保证与厂商 `Sin/Cos` 在 2201/2002 上的数值行为同源，误差量级可控（fp32 下 ~1e-7）。
- 归约用补偿 π 拆分（sin 4 项、cos 5 项 + pi/2 偏移 + resdown），这是大角度（|θ| 到 65504）仍保持精度的关键；cos 末段 clamp 到 [-1,1] 以抵消多项式在端点略微越界。
- 与精度卡的联动：本实现单独使用时，fp16/bf16 上不要再把结果回舍入到存储 dtype（见 `[相关卡片](../precision/fp16_sincos_storage_rounding_use_fp64_golden.md)`）。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002），CANN 8.5.1（pinned），编译机 = 设备机（单机）。
- 软件：torch 2.9.0+cpu / torch_npu 2.9.0，python3 3.10.12，pytest 9.0.3。
- 工程形态：torch-extension raw-launch；UB 预算 253952B，kernel 用 TQue 深度 2 + 4 个 TBuf 工作区。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- `tikcfw/lib/math/sin.h` 的 `__NPU_ARCH__` 白名单实测不含 3002；`impl/dav_m300/` 无 sin/cos 实现。来源平台：310b（工具链头文件，CANN 8.5.1/9.0.0 布局核对）；证据等级：tool_observed。
- `kernel_operator_vec_vconv_impl.h` 实测注册 `VCVT_F32_TO_F32` 的 ONLY_ROUND 组合。来源平台：310b；证据等级：tool_observed。
- vendor 同源实现随 kernel 首次远程构建即 0 编译错误、`LOAD_AND_REGISTER_PASS`。来源平台：310b；证据等级：tool_observed。
- 数值验证（fp32，|θ| 到 65504 的大角度压力）：sin 多项式 vs fp64 golden `max_abs` ~1.04e-7–1.28e-7，`max_rel` 1.5e-7–1.8e-6。来源平台：310b；证据等级：tool_observed。
- 整算子全量精度：50/50 JSON + 补充用例共 64/64，整体 `max_abs=3.477e-5`。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 系数与算序取自 CANN 8.5.1 的 `asc/impl/adv_api/detail/math/{sin,cos}/*_common_impl.h`；CANN 版本变更后需重新比对，本 trace 未做跨版本一致性验证。
- fp32 多项式精度上界 ~1e-7，无法与 fp64 真值逐位一致；设备无 fp64。
- 仅验证了 fp32 计算路径；fp16/bf16 输入走 `CAST_NONE` 上转后同用该 fp32 实现，未单独为半精度设计。
- 未决项：reproduce and trace root cause to mechanism layer——未实测白名单**内**、与 3002 邻近代际的 3003/3113 是否真可直接使用 Adv API（守卫已把 3003/3113 列入白名单，但本 trace 只确认了 3002 被排除，未在 3003/3113 上编译验证）。

## 坏实践

- （无；本 trace 未用放宽阈值/改测试规避。）

## 误诊

- 容易误判为"3002 不支持 sin/cos 硬件指令但可用某个基础 API"；实际是 Adv API 头被架构白名单整体排除，且 MemBase 后端无对应实现，只能自备多项式。

