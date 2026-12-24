---
type: Runbook
title: f32->s8 不在注册表，走 f16 中转
description: dav_m300 没有 fp32->int8 的 Cast 注册；先 fp32->f16(CAST_RINT) 再 f16->s8(CAST_RINT)，在
  [-128,127] 内逐位等价于 torch.round。
tags:
- task.lookup
- topic.data_movement
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-21T11:41:06Z'
platforms:
- 310b
---

# f32->s8 不在注册表，走 f16 中转

## 现象

11_DequantSwigluQuant 需要把量化后的 fp32 值按 `torch.round` 的语义（round-to-nearest-even，银行家舍入）变成 int8。对 dav_m300 的 Cast 注册表做定向 grep（模式显式包含 `F32_TO_S8`、`S32_TO_S8`）后，只得到以下匹配：

- `F32→S32` 且 `CAST_RINT`：有（`REGISTER_CAST_ONLY_ROUND(... VCVT_F32_TO_S32 ...)`）；
- `F32→F16`、`F16→F32`、`S32→F32`：有；
- `F32→S8`、`S32→S8`：在该次定向 grep 的输出里没有出现。

因此按“fp32 不能一步到 int8”处理，改走 `fp32→f16→s8`。需要说明：`F16→S8` 具体注册行本次没有直接打印出来（是据 S8 目标只有 f16 路径的推理），但该两跳链在设备侧编译并运行通过（见验证信号）。

## 适用场景

- 工程形态：量化算子的最后一步 clamp + round 到 int8。
- API 路径：`Cast(dst, src, RoundMode::CAST_RINT, count)` 的 dtype 组合；dav_m300 impl 的 `REGISTER_CAST_*` 注册表。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：单条类型转换链。
- 路线优先级：recommended_fastpath（fp32→f16→s8 两跳）。

## 根因

dav_m300 的向量 cast 实现按 (src,dst,roundMode) 注册，没有 f32→s8 这一项；但 f32→f16 的 `CAST_RINT` 与 f16→s8 的 `CAST_RINT` 都存在。由于前一步已经 `clamp` 到 `[-128,127]`，所有值都是 f16 能精确表示的整数（f16 对 |x|≤2048 的整数精确），因此：

```text
q = round_even(clamp(x, -128, 127))
  = Cast_s8(Cast_f16_rint(clamp(x,-128,127)), CAST_RINT)
```

两跳不引入任何额外舍入误差：第一次 RINT 把 fp32 舍入到整数（此时已是精确 f16 整数），第二次 RINT 对整数是恒等。于是结果与 `torch.round` 的银行家舍入逐位一致。

## 解决配方

kernel 中的实现（`of` 已 clamp 到 [-128,127]）：

```cpp
LocalTensor<half> hbuf = scratch_.Get<int32_t>().ReinterpretCast<half>();
LocalTensor<int8_t> qo = outQ_.AllocTensor<int8_t>();

Cast(hbuf, of, RoundMode::CAST_RINT, N);   // f32 -> f16，[-128,127] 内精确
Cast(qo, hbuf, RoundMode::CAST_RINT, N);   // f16 -> s8
outQ_.EnQue(qo);
```

对应的 clamp（必须在 cast 之前）：

```cpp
Maxs(of, of, -128.0f, N);
Mins(of, of, 127.0f, N);
Cast(hbuf, of, RoundMode::CAST_RINT, N);
Cast(qo, hbuf, RoundMode::CAST_RINT, N);
```

## 设计决策

- 不做“f32→s32→s8”的两跳：s32→s8 也没有注册，且 s32 中间态会浪费一个 N 级 int32 缓冲；f16 中转复用已有的 scratch。
- 依赖 `clamp` 先于 cast：既保证 f16 能精确表示整数，也避免 NaN/Inf 进入 RINT。
- `CAST_RINT` 与 `torch.round` 都是银行家舍入；专门构造 ±0.5 ties 用例验证，而不是只用随机数据。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002）。
- CANN：8.5.1；bisheng，C++17。
- dtype 面：int32/fp32/fp16/bf16 输入，int8 输出。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- Cast 注册表定向 grep（模式含 `F32_TO_S8`/`S32_TO_S8`）：输出只有 `F16_TO_F32`、`BF16_TO_F32`、`F32_TO_F16`、`F32_TO_S32`、`S32_TO_F32` 五行，没有 `F32→S8`/`S32→S8` 行。来源平台：310b；证据等级：tool_observed。
- 全部 `REGISTER_CAST` 宏清单只展示了宏定义（LV2/BIT/COUNTER 与 round-mode 组合），未逐条列出 f16→s8 注册行。来源平台：310b；证据等级：tool_observed。
- 两跳 cast 版本在设备侧编译、加载并通过 ties 用例运行，说明 `fp32→f16(CAST_RINT)→s8(CAST_RINT)` 这条路径可用。来源平台：310b；证据等级：tool_observed。
- ties 用例构造：向量含 126 个 `.5` 值，`v=[127,-127,0.5,-1.5,2.5,-3.5,4.5,-5.5,6.5,-7.5]`，期望银行家舍入 `torch.round(0.5/-0.5/1.5/-1.5/2.5/-2.5)=[0,-0,2,-2,2,-2]`。来源平台：310b；证据等级：tool_observed。
- 含 ±0.5 ties（scale=1 与 scale=2、正负两侧）的用例在设备侧通过，q 与 CPU golden 一致；修复前的失败列表中不含 ties 用例。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 该两跳只在“cast 前已 clamp 到 f16 精确整数可表示范围”时逐位正确；若把范围放宽到 |x|>2048，f16 无法精确表示所有整数，两跳会丢低位。
- clamp 必须在 cast 之前；第一跳 fp32→f16 的 `CAST_RINT` 在 dav_m300（310B / CANN 8.5.1）上经探针验证为饱和语义（NaN→0、±Inf/溢出→±dtype max），见 [cast_rint 饱和语义卡](dav_m300_cast_rint_saturating_ieee_fixup.md)；本算子靠前置 `Maxs(-128)`/`Mins(127)` clamp 规避 NaN/Inf 与溢出。
- 未决项：f16→s8 一跳的 NaN/Inf 与边界值（-128/127）饱和行为本 trace 未单独验证；本算子先 clamp 再 cast，未触发饱和。

## 坏实践

- 假设“Cast 支持任意 src/dst 组合”，不查 `REGISTER_CAST_*` 注册表就写 `f32→s8`。
- 用随机均匀数据验证 round 语义，漏掉 ±0.5 ties；银行家舍入必须专门构造 tie 用例。

