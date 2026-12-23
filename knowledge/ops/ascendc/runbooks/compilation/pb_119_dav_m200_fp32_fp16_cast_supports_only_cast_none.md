---
type: Runbook
title: "dav-m200 fp32→fp16 Cast 首选 CAST_NONE"
description: "dav-m200 fp32→fp16 Cast 只支持 CAST_NONE/CAST_ODD，其他舍入模式产垃圾或断言（已实证）"
tags: [task.debugging, topic.compute.elementwise.type_conversion, topic.programming_model.execution_unit.vector]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: '2026-11-18T15:10:34Z'
platforms: ["310p"]
aliases: ["PB-119"]
---
# dav-m200 fp32→fp16 Cast supports ONLY CAST_NONE/CAST_ODD — every rounding mode produces garbage/assert (VERIFI

**PB-119** — **dav-m200 fp32→fp16 `Cast` supports ONLY `CAST_NONE`/`CAST_ODD` — every rounding mode produces garbage/assert (VERIFIED 2026-08-13).** `CAST_RINT` garbage in ALL contexts (pure-VEC probe maxdiff 96.4; cube-kernel too); `CAST_ROUND`/`CAST_FLOOR` bit-exact in pure-VEC but garbage in cube-kernel context (maxdiff 538); non-NONE/ODD modes fire `ASCENDC_ASSERT(false)` in `vconv` impl. `CAST_NONE` (`vconv_f322f16`) bit-exact everywhere. Root cause of grouped_matmul Mmad-cube redo all-NaN → fixed with CAST_NONE → 35/35 PASS vs CPU fp64 + 35/35 vs A3 CANN-truth. **Rule: on dav-m200, fp32→fp16 Cast MUST use CAST_NONE.** [`OL-81`](../precision/ol_81_bf16_fp16_cast_default_should_be_cast_rint_not_cas.md)'s blanket CAST_RINT default is dav-m200-scoped by this entry. backend=all. verified 2026-08-13 (310P3 device 1, CANN 9.0.0). Cross-ref [`OL-81`](../precision/ol_81_bf16_fp16_cast_default_should_be_cast_rint_not_cas.md) (CAST_RINT default is dav-m200-scoped), [`PB-118`](pb_118_vec_fp32_arithmetic_muls_adds_works_on_dav_m200.md), [`PB-106`](pb_106_torch_npu_dispatcher_ops_and_a_raw_aclrt_launch.md).

<!-- applies_to_backend: all -->
`applies_to: soc=Ascend310P3 (dav-m200, arch 2002); cann=9.0.0; op_class=any kernel with an fp32→fp16 output Cast`
`verified_on: soc=Ascend310P3 (dav-m200, device 1); cann=9.0.0 — runtime cast probe + cube-kernel probe + grouped_matmul 35/35 PASS`
`unverified_on: soc=Ascend950PR, Ascend910 (arch35/351x & 220x support the rounding modes — this is dav-m200-specific)`

**PROVEN (2026-08-13)**: `Cast(LocalTensor<half>, LocalTensor<float>, RoundMode, count)` (fp32→fp16) on dav-m200:
- `CAST_NONE` (`vconv_f322f16`) — **WORKS, bit-exact everywhere** (pure-VEC AND cube-kernel context).
- `CAST_ODD` (`vconv_f322f16o`) — works (per header + upstream 220x mirror).
- `CAST_RINT` — **broken in ALL contexts** (pure-VEC probe: garbage, maxdiff 96.4; cube-kernel: garbage). ⚠ This directly CONTRADICTS OL-81's blanket "use CAST_RINT for fp16" default when porting to dav-m200.
- `CAST_ROUND` / `CAST_FLOOR` — bit-exact in a **pure-VEC** kernel, but **garbage in a cube-kernel context** (mixed probe2: maxdiff 538, 0% match). Consequence: you cannot rely on any rounding mode inside a kernel that also runs Mmad/LoadData — only CAST_NONE is safe.
- Manifestation is **silent garbage / NaN, NOT a clean error** — `CastIntrinsicsImpl` in `dav_m200/kernel_operator_vec_vconv_impl.h` (~lines 210–245) fires `ASCENDC_ASSERT(false)` for non-NONE/ODD modes, and at runtime the destination is left garbage/uninitialized (observed wrong finite values + NaN).

**Why this is a trap**: OL-81's "CAST_RINT not CAST_ROUND (IEEE RNE)" guidance is correct for arch35/351x and 220x, but WRONG for dav_m200/2002 float→half. On dav-m200 the hardware-native path is `vconv_f322f16` = CAST_NONE. Upstream CANN kernels confirm this: `#if __CCE_AICORE__ == 200` branches select CAST_NONE for fp32→fp16 output casts (pows, mse_loss_v2, ge_glu_grad_v2 — all previously noted in OL-81 as "upstream-fidelity" choices, now explained: the hardware REJECTS the rounding modes).

**Impact**: grouped_matmul Mmad-cube redo was ALL-NaN because the epilogue used `CAST_RINT`; switching to `CAST_NONE` gave **35/35 PASS** vs CPU fp64 AND A3 CANN-truth (K=512 cases 0.67/0.76 → 0.031). Every dav-m200 kernel with an fp32→fp16 output cast MUST use CAST_NONE.

**Rule for dav-m200**: fp32→fp16 Cast → `RoundMode::CAST_NONE` (or CAST_ODD). Never CAST_RINT/ROUND/FLOOR/CEIL/TRUNC. For fp16→fp32 Cast, CAST_NONE works (asymmetric support verified: half→fp32 CAST_NONE bit-exact).

**Evidence**: (1) cast probe `/tmp/cube_probe_ws/kernel/cast_probe_kernels.cpp` (pure-VEC, 4 round modes, CAST_RINT garbage vs NONE/ROUND/FLOOR bit-exact); (2) mixed probe2 `/tmp/cube_probe_ws/kernel/mixed_probe2_round_kernels.cpp` (cube-kernel context: raw A@B fp32 bit-exact, A@B+bias fp32 bit-exact, fp16 cast garbage); (3) grouped_matmul worker 3-kernel isolation (cube-only bit-exact, add-only bit-exact, cast-only garbage) + 35/35 PASS on CAST_NONE. All on 310P3 device 1, CANN 9.0.0, 2026-08-13.

**Cross-ref**: [`OL-81`](../precision/ol_81_bf16_fp16_cast_default_should_be_cast_rint_not_cas.md) (the CAST_RINT default — dav-m200-scoped by this entry), [`PB-118`](pb_118_vec_fp32_arithmetic_muls_adds_works_on_dav_m200.md) (`Cast<float,half>` ✅ row requires CAST_NONE), [`PB-106`](pb_106_torch_npu_dispatcher_ops_and_a_raw_aclrt_launch.md) (older dav-m200 refutation chain), CAND-M200-... (dav-m200 platform catalog).
**Cross-ref**: [`PB-22`](pb_22_mte2_datacopy_on_v220_cann_9_0_0_has_32_byte_8_fp3.md) (the 220x 32B-alignment sibling — same width class, different symptom/SoC), [`PB-106`](pb_106_torch_npu_dispatcher_ops_and_a_raw_aclrt_launch.md) (the host-staging race this mitigation does NOT trigger, with the stream-ordering distinction), OL-181 (host-side allocation padding for the 220x elementwise-alignment sibling). backend=ascendc.

---

## 现象

在 Ascend310P3 上，SoftMax 和搬运问题修复后，Router 的 ID 已严格正确，但全部 fp16 value 叶仍失败。工具输出显示不同输入用例读出完全相同的 value 序列，符合目的 UB 未被写入而不是普通舍入误差。对应代码使用 count 形 `Cast(selectedOut, selected, RoundMode::CAST_RINT, count)`，编译和启动均正常。

## 适用场景

- 工程形态：AscendC kernel 直调的 fp32→fp16 输出收缩。
- API 路径：count 形 `Cast`、`CAST_RINT`、`LocalTensor<half>`、`ReinterpretCast<uint16_t>`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`；同类 count 形 fp32→fp16 可先按本卡探针排查。
- 路线优先级：`safety_fallback`：手写 RNE 仅用于本 trace 已观测到 count 形 `CAST_RINT` 不写回的 SDK/AIC 路径；原卡 `CAST_NONE` 首选结论保持不变，本 fallback 不取代它。
- 不适用/未验证场景：repeat 形 Cast、其它 dtype 方向、其它 CANN 版本；未验证，需独立探针。

## 根因

该 m200 SDK 的 count 形 fp32→fp16 `CAST_RINT` 在此 AIC 构建路径没有写回目的 tensor；旧的 UB 内容因此被当作输出。跨用例重复 stale 序列是区别于真实数值漂移的关键指纹。

## 解决配方

修复前的完整输出转换条件块：

```cpp
        const int32_t outCount = rows * k_;
        if constexpr (IsBF16Storage<T>::value) {
            for (int32_t i = 0; i < outCount; ++i) {
                union {
                    uint32_t u;
                    float f;
                } bits;
                bits.f = selected.GetValue(i);
                const uint32_t upper = bits.u >> 16;
                bits.u += 0x7fffu + (upper & 1u);
                selectedOut.SetValue(i, static_cast<uint16_t>(bits.u >> 16));
            }
        } else if constexpr (sizeof(T) != sizeof(float)) {
            Cast(selectedOut, selected, RoundMode::CAST_RINT, (outCount + 7) & ~7);
        } else {
            DataCopy(selectedOut, selected, (outCount + 7) & ~7);
        }
        PipeBarrier<PIPE_ALL>();
```

修复后的同一完整条件块。注意最终代码使用 `template ReinterpretCast<uint16_t>()`，既避免 half `SetValue` 的模板替换问题，也保留逐元素 RNE、Inf/NaN 和小值 flush 行为：

```cpp
        const int32_t outCount = rows * k_;
        if constexpr (IsBF16Storage<T>::value) {
            for (int32_t i = 0; i < outCount; ++i) {
                union {
                    uint32_t u;
                    float f;
                } bits;
                bits.f = selected.GetValue(i);
                const uint32_t upper = bits.u >> 16;
                bits.u += 0x7fffu + (upper & 1u);
                selectedOut.SetValue(i, static_cast<uint16_t>(bits.u >> 16));
            }
        } else if constexpr (sizeof(T) != sizeof(float)) {
            /* Count-form Cast(fp32 -> fp16) is a silent no-op on this m200 SDK
             * (identical stale output across cases); narrow manually with RNE,
             * mirroring the proven BF16 path. Probability tails below the fp16
             * subnormal floor flush to zero, far inside the eco tolerance. */
            LocalTensor<uint16_t> out16 = selectedOut.template ReinterpretCast<uint16_t>();
            for (int32_t i = 0; i < outCount; ++i) {
                union {
                    uint32_t u;
                    float f;
                } bits;
                bits.f = selected.GetValue(i);
                uint32_t u = bits.u;
                const uint32_t sign = (u >> 16) & 0x8000u;
                const uint32_t e = (u >> 23) & 0xffu;
                if (e == 255u) {
                    out16.SetValue(i, static_cast<uint16_t>(
                        sign | 0x7c00u | ((u & 0x7fffffu) != 0u ? 0x0200u : 0u)));
                    continue;
                }
                u += 0x0fffu + ((u >> 13) & 1u);
                const int32_t t = static_cast<int32_t>((u >> 23) & 0xffu) - 112;
                if (t <= 0) {
                    out16.SetValue(i, static_cast<uint16_t>(sign));
                } else if (t >= 31) {
                    out16.SetValue(i, static_cast<uint16_t>(sign | 0x7c00u));
                } else {
                    out16.SetValue(i, static_cast<uint16_t>(
                        sign | (static_cast<uint32_t>(t) << 10) | ((u >> 13) & 0x3ffu)));
                }
            }
        } else {
            DataCopy(selectedOut, selected, (outCount + 7) & ~7);
        }
        PipeBarrier<PIPE_ALL>();
```

RNE 的关键运算是先加 `0x0fff + ((u >> 13) & 1)`，再取第 13 位起的 10 个尾数位；指数按 fp32 与 fp16 的偏置差换算，并对 Inf/NaN、上溢和小于最小正常值的路径分别处理。

## 设计决策

采用显式位收缩而不是更换测试 dtype 或放宽容差，因为 ID 已证明选择逻辑正确，缺陷只发生在 value 的 fp16 写回。手写实现是该平台上的 `safety_fallback`；本 trace 未做它与一个“可用的硬件 Cast”之间的成对性能测量，因此不虚构相对性能代价。

## 系统信息

- kernel：`kernel/op_kernel/router.cpp` 的输出转换块。
- 构建：dav-m200，CANN 9.0.0。
- 验证：修复前 `records/precision_full_rev5.json` 的工具输出、修复后同 DSO 的全量 eco 与严格 ID 检查。

## 预防

- 对静默不写类缺陷，先比较两个不同输入在同进程中的目的值，检查是否出现输入无关的 stale 序列。
- 位视图属于模板依赖名时使用 `selectedOut.template ReinterpretCast<uint16_t>()`。
- 手写收缩必须覆盖特殊值、指数上下界和 RNE，不可只做位截断。

## 验证信号

修复前，全量工具汇总为 `PASS=32`、`FAIL=18`，失败全部集中在 fp16 value 叶，ID 严格相等全部通过；失败样例还显示跨用例相同 stale 数值（来源平台：310p；证据等级：tool_observed）。

修复并干净构建后，工具汇总为 `PASS=50`、`FAIL=0`，严格 ID 相等也全部通过；候选报告中的 DSO SHA 与当次构建产物一致（来源平台：310p；证据等级：artifact_verified）。

## 失效边界

当前手写路径将 fp16 subnormal 区间 flush 到零，只对本次 eco 精度契约验证充分；需要 subnormal 精确语义的任务不能直接复用。repeat 形 Cast 是否在相同环境可用没有在本根因闭环中作为最终方案验证。未决项：增加覆盖 subnormal、饱和和 NaN 有效载荷的独立位级单元测试。

## 坏实践

- 用 atol 吞掉整叶 stale 输出，或只检查 TopK ID 而忽略 value 叶。
- 用 `static_cast<uint16_t>(float)` 思路代替浮点位级 RNE。
- 忽略 dependent template 的 `template` 关键字，导致修复本身无法构建。

## 误诊

“ID 正确所以 Cast 一定正常”不成立：选择键使用 fp32，value 输出才经过 fp32→fp16 收缩，两条数据路径可以独立成功或失败。
