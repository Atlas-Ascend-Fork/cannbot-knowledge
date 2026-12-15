---
type: "Runbook"
title: Brcb 整平面广播在 Wp>16（16 位 dtype）失败已退役
description: 用 Brcb 把一条 gate 行展开成 [H,Wp] 后整平面乘，16 位 dtype 在 Wp>16 时出 1e2~6.5e4 错值与 NaN（同 H 但 Wp=16 正常）；补 8KB guard、PipeBarrier、mask 复位三轮同签名失败，该路线判负。
tags: [task.debugging, topic.precision, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_padding/Brcb.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-12T03:28:04Z'
platforms: ["310p"]
---

# Brcb 整平面广播在 Hp=32 且 Wp=32 失败已退役

## 现象

310P 上优化门控输出的"逐行标量广播"：原来每行 `GetValue` 取一个 gate 标量再用 `Muls` 乘整行（H 次标量读 + H 条指令）。改法是用 `Brcb` 把打包好的 gate 行一次展开成 `[H, Wp]` 平面，再做一次整平面 `Mul`；打包用 `Adds(+0)` 把 gate 行复制到 32B 对齐的行缓冲（同 dtype 的 `Cast` 不被 API 白名单接受）。

较小 Hp/Wp 的形状通过，Hp=32 且 Wp=32 的形状立刻崩（同 H 的 case6 `[1,32,17,13]` 因 Wp=16 通过）：

```
case 3 [2,64,17,17]  bf16  err=2.5984e+04 / 2.1169e+00   FAIL
case 4 [2,128,19,17] fp16  err=6.4959e+04                FAIL
case 8                  —                 ours NaN/Inf
```

（同一构建的 `case 0`/`1`/`5`/`6`/`7` 等较小 Hp/Wp 的案例误差与基线完全一致，其中 case6 H=17 但 Wp=16 通过。）

随后按"资源越界"假设补了 8KB 输出 guard（`ahExpB` 容量 +8192）——同一签名失败；再按"V 管边界/mask 未复位"假设在打包→`Brcb`→`Mul` 之间加 `PipeBarrier<PIPE_V>` 并在 `Brcb` 后 `SetMaskNorm()/ResetMask()`——仍是同一签名失败。三轮同签名后该路线退役。

## 适用场景

- 工程形态：kernel 直调；把一行 gate 广播到 `[H, Wp]` 平面后整平面乘。
- API 路径：`Brcb(dst, src, repeatTime, BrcbRepeatParams{dstBlkStride, dstRepStride})`，配合 `Adds(+0)` 做对齐打包、`Mul` 做整平面乘。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：platform_wide（该 API 在 m200 上的这一形态）。
- 路线优先级：**banned**——不要用 `Brcb` 做整平面行广播；需要同一效果时用 kernel 内字节偏移 `Gather` 表（已验证可用）。
- 明确不适用 / 未验证：`Wp ≤ 16`（16 位 dtype；f32 为 8）时该形态工作正常，但这不足以构成可用条件；未验证 A2/A3。

## 尝试（attempt）

把逐行标量广播换成 `Brcb` 整平面展开：

```cpp
        for (int32_t j = 0; j < g; ++j) {
            const int32_t outPlane = j * H * Wp;
            if (isF32) {
                for (int32_t r = 0; r < H; ++r) {
                    LocalTensor<float> xr = xF[delta + static_cast<int64_t>(j) * H * xWs + r * xWs];
                    Mul(outF[outPlane + r * Wp], xr, awF[awDelta + j * awL], W);
                }
                Adds(ahPackF[j * Hp], ahF[ahDelta + j * ahL], 0.0f, Hp);
                Brcb(ahExpF, ahPackF[j * Hp], static_cast<uint8_t>(Hp / 8), {1, 8});
                Mul(outF[outPlane], outF[outPlane], ahExpF, H * Wp);
            } else {
                for (int32_t r = 0; r < H; ++r) {
                    LocalTensor<half> xr = xH[delta + static_cast<int64_t>(j) * H * xWs + r * xWs];
                    Mul(out16[outPlane + r * Wp], xr, aw16t[j * awL], W);
                }
                Cast(ahPackH[j * Hp], ah16t[j * ahL], RoundMode::CAST_NONE, Hp);
                Brcb(ahExpH, ahPackH[j * Hp], static_cast<uint8_t>(Hp / 8), {1, 8});
                Mul(out16[outPlane], out16[outPlane], ahExpH, H * Wp);
            }
        }
```

它要替换掉的对照实现（逐行标量广播，数值一直正确）：

```cpp
        for (int32_t j = 0; j < g; ++j) {
            for (int32_t r = 0; r < H; ++r) {
                const int32_t outRow = (j * H + r) * Wp;
                if (isF32) {
                    const float ahS = ahF[ahDelta + j * ahL + r].GetValue(0);
                    LocalTensor<float> xr = xF[delta + static_cast<int64_t>(j) * H * xWs + r * xWs];
                    Mul(outF[outRow], xr, awF[awDelta + j * awL], W);
                    Muls(outF[outRow], outF[outRow], ahS, W);
                } else {
                    const half ahS = ah16t[j * ahL + r].GetValue(0);
                    LocalTensor<half> xr = xH[delta + static_cast<int64_t>(j) * H * xWs + r * xWs];
                    Mul(out16[outRow], xr, aw16t[j * awL], W);
                    Muls(out16[outRow], out16[outRow], ahS, W);
                }
            }
        }
```

已尝试的补救（均失败，原样记录以便后人不再重复）：
- 输出缓冲加 `8192` 字节 guard：`pipe.InitBuffer(ahExpB, HMAX * WMAX * sizeof(float) + 8192);`
- 打包→`Brcb`→`Mul` 之间插 `PipeBarrier<PIPE_V>()`，`Brcb` 后 `SetMaskNorm(); ResetMask();`

## 观测（observation）

- 该构建（含同 dtype `Cast` 的编译错误修好后）：`case 3` `2.5984e+04`、`case 4` `6.4959e+04`、`case 8` 触发 `ours NaN/Inf` 断言；Wp≤16 案例误差不变（来源平台：310p；证据等级：tool_observed）。
- 8KB guard 版：`case 3` `2.1169e+00`、`case 4` `6.4959e+04`、`case 8` 仍 `NaN/Inf`（来源平台：310p；证据等级：tool_observed）。
- 加 barirer + mask 复位版：与 guard 版**完全相同的三行输出**（`2.1169e+00` / `6.4959e+04` / `NaN`）（来源平台：310p；证据等级：tool_observed）。

三轮同签名是判负的关键信号：错误不随资源预算与同步/mask 改变，说明不是"边界越界"或"竞争"，而是每行目标宽度 `Wp` 超过该 dtype 的 32B-block 元素数（16 位 dtype 为 16，f32 为 8）时按当前 `repeat = Hp/8`、`BrcbRepeatParams{dstBlkStride, dstRepStride}={1, 8}` 参数组合展开的结果与预期不符。本卡失败例均为 16 位 dtype（bf16/fp16）；f32 路径的阈值未单独验证。

## 失效边界

- 判负路线：不要用 `Brcb` 做"一行 → 整平面"的广播；即使小 Wp 通过也不代表可用（本算子 Wp=32 即崩，且该几何在门控形状里常见）。
- 需要的替代方案：kernel 内生成字节偏移 `Gather` 表把 gate 行展开到 padded 输出布局（该方案在本算子多轮验收中一直正确）。
- 未决项（优先）：`Brcb` 在每行目标宽度 `Wp` 超过该 dtype 的 32B-block 元素数（16 位 dtype 为 16，f32 为 8）时失败的确切原因是参数语义（`repeat`/`dstBlkStride`/`dstRepStride` 的组合）还是该平台实现本身的限制，未追到指令级；若要重启这条路线，应先写只含 `Brcb` + 单次 `Mul` 的最小探针，对 `Wp∈{8,16,32,64}` 分别验证，而不是在完整算子里试。

## 预防

- 任何"用单条指令替换逐行循环"的改动，验证集必须包含**跨过参数阈值两侧**的形状（本例阈值是 `Wp` 是否超过 16（16 位 dtype）/8（f32）个元素），不能只跑目标形状。
- 失败后若两轮补救后仍是"完全相同的错误签名"，按纪律退役并用已可用方案替代，不要继续猜参数。

## 验证信号

来源：310P 上池化/输出批处理变体的第三、四轮实验（独立构建与全量精度）。

- 该构建：`case 3` `2.5984e+04`、`case 4` `6.4959e+04`、`case 8` NaN（较小 Hp/Wp 案例仍为基线误差）（来源平台：310p；证据等级：tool_observed）。
- guard 与 mask 两轮补救：错误签名不变（`2.1169e+00` / `6.4959e+04` / NaN）（来源平台：310p；证据等级：tool_observed）。
- 回退到逐行标量广播后，全量 50 例主精度 50/50、确定性 7/7（来源平台：310p；证据等级：tool_observed）。

## 坏实践

- 用 `Brcb` 做“广播”想当然：它的语义是“repeat 次 × 每次 8 个源元素、每元素填一个 32B DataBlock”，与“一行 → H 行”不是一一对应；在源超过一个 32B 块时最容易错（“16 元素 = 32B block”只对 16 位 dtype（fp16/bf16）成立；f32 为 8 元素/32B，其他 dtype 按元素字节数换算）。
- 把 `NaN` 直接归因为"缓冲区越界"就加 guard：本例加 guard 后 NaN 仍在，说明越界假设错误。
