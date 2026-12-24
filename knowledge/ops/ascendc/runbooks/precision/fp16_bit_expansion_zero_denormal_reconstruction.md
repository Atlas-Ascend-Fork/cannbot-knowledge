---
type: Runbook
title: fp16 位式展开无法还原零/denormal
description: ((u&0x7FFF)<<13)+0x38000000 只对 fp16 指数非零的 normal 精确；指数为 0 的零/denormal
  被重建为 2^-15~2^-14 量级小值，误差 ≤6.2e-5，bf16 路径精确。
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

# fp16 位式展开无法还原零/denormal

## 现象

Interleave RoPE kernel 用 32 位字对 + 位式展开把 fp16 行拆成偶/奇两路 fp32。用模式化输入（x=0..63、cos=1、sin=0，期望输出为纯 interleave）验证时，首元素本应为 0，实际得到：

```
out[0:10] : [0.0, -2.0, -4.0, ...]        # cos=1，正常
out[32:42]: [6.103515625e-05, 2.0, 4.0, ...]   # 位置 32 本应接近 0（x[0]=0），e==0 分支重建出 2^-14 量级小值
--- pos x, cos=-1 ---
out[0:10] : [-6.103515625e-05, -2.0, ...]      # 重建出的小值再乘 -1，得到 -2^-14 量级
```

即「值为 0/denormal 的 lane」被还原成约 2^-15~2^-14 的小量；其余 lane 全部正确。按重构公式，精确零（mant=0）对应 2^-15，denormal（mant>0）才向 2^-14 增大；观测打印的 6.103515625e-05 位于该 e==0 重建区间的上端，说明该 lane 不是精确零的 2^-15 端点（具体尾数/展开路径未逐位核对）。bf16 用例没有该现象（逐位一致）。

## 适用场景

- 工程形态：AscendC MemBase kernel，用 uint32 字对位式重建 fp16→fp32（为绕开行内 stride-2 无法用 32B 块 strided MTE 表达的问题）。
- 触发条件：fp16 输入含 0、denormal（|v|<6.1e-5）或任何指数位为 0 的 lane。
- 已验证平台：310B（dav-m300）+ CANN 8.5.1；路线优先级：safety_fallback（容差内近似），bf16 路径 recommended_fastpath（精确）。
- 不适用：要求逐位精确复现 fp16 零/denormal 的契约；bf16 没有该限制。

## 根因

重构公式 `|v|_bits32 = ((u & 0x7FFF) << 13) + 0x38000000` 等价于把 fp16 的 5 位指数按 fp32 的 8 位指数重定基：`0x38000000 = (127-15)<<23`，因此只有当 fp16 指数 e∈[1,30]（normal）时结果才精确。e==0（零与 denormal）时，公式把 `mant<<13` 加到 2^-15 的指数上，得到 2^-15×(1+mant/1024)（约 3.05e-5~6.10e-5）而不是 0 或 mant×2^-24；即指数为 0 的 lane 误差上界约 6.2e-5，符号位仍由 float ±1.0 乘正确恢复。bf16 路径是纯位搬移（`u<<16` 与 `(u>>16)<<16`），对零/denormal/Inf/NaN 都精确。

## 解决配方

实现（fp16 偶 lane）：

```cpp
ShiftLeft(s1u, u, static_cast<uint32_t>(17), n);
ShiftRight(s1u, s1u, static_cast<uint32_t>(17), n);   // == u & 0x7FFF
ShiftLeft(s1u, s1u, static_cast<uint32_t>(13), n);
Adds(s1i, s1i, 0x38000000, n);                        // 仅 normal 精确
ShiftRight(s2u, u, static_cast<uint32_t>(15), n);
ShiftLeft(s2u, s2u, static_cast<uint32_t>(31), n);
Adds(s2i, s2i, 0x3F800000, n);                        // ±1.0f
Mul(dstLo, s1, s2, n);                                // e == 0 时得到 ±(2^-15~2^-14)
```

处理方式（不改公式，按容差接受并记录）：

- 主路径保持位式展开（normal 精确、零/denormal 近似）。
- 精度判据按 fp16 atol=1.95e-3 接受该误差；补充 subnormal 用例显式覆盖。
- 若契约要求零/denormal 逐位一致：对 e==0 的 lane 追加一次 `Mul` 清零（例如用「指数是否为 0」的掩码乘），或改走 `Cast(CAST_NONE)` 逐半行转 fp32（本算子 cos/sin 就是走 Cast，x 仍走位式展开）。

## 设计决策

- x 必须解偶/奇，位式展开是当前唯一低成本手段；cos/sin 不需要解偶/奇，因此走 `Cast(CAST_NONE)` 精确路径，但 **x 自身**的零/denormal 仍走近似。
- 输入分布（normal/uniform）下 fp16 零与 denormal 概率极低，逐元素误差 6.2e-5 远小于 atol；对乘积的放大受 |cos|/|sin| 限制，实测最差 max_abs 3.9e-3 仍低于 0.1 上限。
- bf16 路径保持精确位搬移，不做任何近似。

## 系统信息

- 平台：310B（Ascend310B1 / dav-m300 / DAV_3002）
- 软件栈：torch_npu 2.9.0 + CANN 8.5.1
- 精度判据：fp16 rtol=atol=1.95e-3、matched≥0.99、max_abs≤0.1；bf16 rtol=atol=1.56e-2

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 零值 lane 观测：期望 0 的 lane 输出 3.0517578125e-05（=2^-15），denormal 邻域输出 6.103515625e-05（=2^-14）。来源平台：310b；证据等级：tool_observed
- fp16 补充 subnormal 用例与全量 50 JSON 例通过，fp16 最差 max_abs 0.00390625（<0.1），matched_ratio=1.0；bf16 max_abs=0.0。来源平台：310b；证据等级：tool_observed
- 67/67 精度全过（含 subnormal fp16/bf16 专项）。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：reproduce and trace root cause to mechanism layer 已完成公式层面推导，但未对 Inf/NaN 输入做设备实测（fp16 位式对 Inf/NaN 会给出有界错误值；bf16 精确）。契约输入分布不产生 Inf/NaN，若上游可能产生需另行处理。
- 误差上界 6.2e-5 是单 lane 输入误差；乘加后可放大（受 cos/sin 幅值约束），不能用它直接当作输出误差上界。
- 若换用其它 fp16 位式变体（例如先做指数重整），需重新推导零/denormal 行为。

## 坏实践

- 先假设「位搬移对 fp16 全值域精确」，没有在首轮冒烟里放零/denormal 专项，直到模式化 identity 用例出现 6e-5 才注意到；位式重建必须显式覆盖指数为 0 的 lane。
- 曾计划用「钳位/clamp 到 ±65520」同时处理溢出，混入了与本条无关的溢出语义，后来被拆开单独验证（见 CAST_RINT 饱和条目）。

