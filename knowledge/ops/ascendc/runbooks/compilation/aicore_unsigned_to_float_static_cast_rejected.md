---
type: Runbook
title: "`__aicore__` functions forbid a direct unsigned-integral→floating `static_cast` — widen through `int32_t` first"
description: "`__aicore__` functions forbid a direct unsigned-integral→floating `static_cast` — widen through `int32_t` first"
tags:
- task.design
- topic.architecture
status: draft
sources: []
created_at: "2026-09-16T00:00:00Z"
updated_at: "2026-12-23T06:12:54Z"
platforms: ["310p", "310b"]
---

> **来源说明（2026-10-15）**：本卡内容来自车队私有实测/推理，暂无可公开复核的原始出处；按社区评审要求降为 draft，待补可复核来源后回升。
>
> **来源说明补充（2026-12-14）**：本 PR 追加的 310B（dav-m300 / CANN 8.5.1）轨迹实证只覆盖该编译规则在 310B 侧的同一现象（见下文「310B（dav-m300）补充实证」）；310P/dav-m200 的三例确认仍为车队私有实测，无公开可复核出处。回升条件（可复核来源）未满足，故 `status` 维持 `draft`。
# `__aicore__` functions forbid a direct unsigned-integral→floating `static_cast` — widen through `int32_t` first

> 关联：同一 EC-193 主题已由既有卡 [ec_193_aicore_functions_forbid_a_direct_unsigned_integr.md](ec_193_aicore_functions_forbid_a_direct_unsigned_integr.md) 收录；本卡不再声明该 alias，仅作补充证据。

## 适用场景

- 适用平台与范围：soc=Ascend310P3（dav-m200，arch 200x）；CANN 9.0.0；以及 soc=Ascend310B1（dav-m300 / DAV_3002）；CANN 8.5.1；op_class=all（任何将 uint32_t 转 float 的 __aicore__ 函数；本卡仅实证 uint32_t→float 路径，uint16_t/uint8_t/bool 未覆盖；规则归因于 __aicore__ 属性本身，可能全 arch 通用，A5 未验证）。
- 验证来源：soc=Ascend310P3（dav-m200）；CANN 9.0.0（deep_norm_grad 310p iter-1 build，2026-08-09；layer_norm_quant、rms_norm_grad 复验见正文）；以及 soc=Ascend310B1（dav-m300 / DAV_3002）；CANN 8.5.1（fused_rope_qk_norm_kv_cache_update 首轮编译报错与补丁后重建，见下文「310B（dav-m300）补充实证」）。

**EC-193** — `__aicore__` functions forbid a direct unsigned-integral→floating `static_cast` ("cast between floating and unsigned integer variable is not allowed in aicore function"); widen through `int32_t` first (`static_cast<float>(static_cast<int32_t>(u))`). COMPILE rejection of a plain C++ cast in device code — DISTINCT from PB-26 (the AscendC `Cast()` primitive's runtime dtype-pair silent-garbage table). Likely general aicore (the `__aicore__` attribute is on every arch), evidenced on dav-m200 and 310B. Anchor: 内部路径（不公开）workspace/deep_norm_grad/kernel/deep_norm_grad_kernel.h:43, 9/9 T1. Cross-ref [PB-26](pb_26_ascendc_tanh_fp32_primitive_bimodal_precision_floo.md), [OL-18](../precision/ol_18_every_code_change_must_be_followed_by_both_precisi.md), [EC-191](duplicate_int8_no_dav_m200_overload.md)/91. backend=ascendc.

- Former A5Ops ID: `EC-193`
- Fusion disposition: `additive_new`

`applies_to: soc=Ascend310P3 (dav-m200, arch 200x); soc=Ascend310B1 (dav-m300/DAV_3002); cann=9.0.0 / 8.5.1; bisheng=n/a (aicore front-end rule); op_class=all (any __aicore__ function that converts a uint32_t to float; uint16_t/uint8_t/bool not covered)`
`applies_to_backend: ascendc`
`verified_on: soc=Ascend310P3 (dav-m200); cann=9.0.0 (deep_norm_grad 310p iter-1 build, 2026-08-09); soc=Ascend310B1 (dav-m300/DAV_3002); cann=8.5.1 (fused_rope_qk_norm_kv_cache_update 首轮编译报错与补丁后重建, tool_observed)`
`unverified_on: soc=Ascend950PR (A5, arch 351x) — the rule is attributed to the aicore function attribute (present on every AscendC device function on every arch), so it is LIKELY general, not dav-m200-specific; re-confirm on a 351x kernel that needs a uint→float widening. Do not assume it is 220x-only. Other integer widths/signedness are NOT covered: int64_t→float (the 310B kernel's position-encoding path uses a two-step int64→int32→float cast; an int64→float compile rejection was not separately verified in this trace), uint16_t, uint8_t, bool, and float→integral conversions are not verified in this trace (only uint32_t→float rejection and the signed int32→float intermediate path are evidenced).`

- **Category**: build / compile
- **Loaded by**: Generator/Worker when an `__aicore__` function converts an unsigned integer (loop bound, element count, dimension read as `uint32_t`) to `float` for reciprocal/scale math.
- **Symptom**: a line like `1.0f / static_cast<float>(D_)` where `D_` is `uint32_t` fails to compile with `error: cast between floating and unsigned integer variable is not allowed in aicore function`. The compiler rejects unsigned-integral→float directly; what this trace verifies is the signed `int32_t` intermediate step (`int32_t`→`float` compiles; on 310B the position-encoding path avoids `int64→float` via a two-step `int64→int32→float`, but an `int64→float` compile rejection was not separately verified in this trace). float→integral and other width/signedness combinations were not compile-verified in this trace. (Distinct from PB-26, which is about the AscendC `Cast()` *primitive*'s dtype-pair table producing SILENT garbage for `uint8→float` at RUNTIME — this EC is a COMPILE rejection of a plain C++ `static_cast` in device code.)
- **Mechanism**: the bisheng/CCE aicore front-end disallows the unsigned-integral↔floating conversion in `__aicore__`-attributed functions. It is a codegen-rule restriction on the device-function attribute, not a header gap or a runtime primitive.
- **Fix**: cast through a signed `int32_t` intermediate: `static_cast<float>(static_cast<int32_t>(u))`. Safe when the unsigned value is in `INT32_MAX` range (element counts / dimensions always are; for true-uint32 magnitudes see the project int64 rule OL-18 — widen the intermediate instead of truncating).
- **Correct pattern** (anchor, 内部路径（不公开）workspace/deep_norm_grad/kernel/deep_norm_grad_kernel.h:43 — `D_` is `uint32_t`, the inverse-count needs `float`):
  ```cpp
  // D_ is uint32_t (loop/dim bound). Direct static_cast<float>(D_) is rejected.
  invD_ = 1.0f / static_cast<float>(static_cast<int32_t>(D_));
  ```
- **Evidence**: deep_norm_grad 310p port (2026-08-09, Ascend310P3/dav-m200, CANN 9.0.0, port_a3_to_a5) — iter-1 build rejected `static_cast<float>(uint32_t)`; the int32-intermediate fix is in the shipped kernel, which builds clean (object `auto_gen_deep_norm_grad_kernels.cpp.o` produced) and reports 9/9 T1 PASS. Recorded in `workspace/deep_norm_grad/failures_ledger.md` iter 1. Device provenance UNVERIFIED (`hardware/target/ascend310p.md` `device.runtime: NOT_RUN`) — but this is a COMPILE claim (build-host phenomenon), confirmed by the produced `.o`, NOT a device-runtime claim, so the provenance flag does not block it.
- **2nd-op confirmation + alternative mitigation (layer_norm_quant 310p, 2026-08-09, Ascend310P3/dav-m200, CANN 9.0.0, port_a3_to_a5)**: hit the identical `cast between floating and unsigned integer variable is not allowed in aicore function` rejection for `1.0f / numCol` where `numCol` is `uint32_t`. Took a DIFFERENT mitigation than the int32-widen above — computed `aveNum = 1.0f / numCol` **on the host (`pybind11.cpp`)** and passed it into the kernel via the packed params buffer, avoiding the in-kernel unsigned→float cast entirely. Both mitigations are valid; the choice is a **decision rule** — int32-widen keeps the math in-kernel (preferred when the value is a simple dim/loop bound); host-side precompute is preferable when the scalar feeds a long in-kernel chain and you want it computed once in host fp64 precision. Confirms the rule on a 2nd dav-m200 op after deep_norm_grad. Anchor: `workspace/layer_norm_quant/kernel/pybind11.cpp` (host `aveNum` precompute → params buffer) → `workspace/layer_norm_quant/kernel/layer_norm_quant_kernel.h` (consumes `aveNum`, no in-kernel reciprocal). **Compile-fact** (build-host), confirmed by the produced `.o`; not a device-runtime claim.
- **3rd-op confirmation (rms_norm_grad 310p, 2026-08-09, Ascend310P3/dav-m200, CANN 9.0.0, port_a3_to_a5)**: hit the identical unsigned→float rejection computing the RMSNorm mean-scaling `avg_factor` — `1.0f / static_cast<float>(static_cast<int32_t>(N_))` where `N_` is `uint32_t` (内部路径（不公开）workspace/rms_norm_grad/kernel/rms_norm_grad_kernel.h:47). This is the same int32-widen mitigation as deep_norm_grad (the **decision-rule** choice above — value is a plain dim bound, so in-kernel int32-widen is preferred over layer_norm_quant's host-precompute). Confirms the rule on a 3rd dav-m200 op. Anchor: 内部路径（不公开）workspace/rms_norm_grad/kernel/rms_norm_grad_kernel.h:44-47 (`N_ = static_cast<uint32_t>(N)` then the int32-intermediate reciprocal). **Compile-fact** (build-host), confirmed by the produced `.o`; not a device-runtime claim — holds regardless of the branch's `device.runtime: NOT_RUN` flag.
- **Cross-ref**: PB-26 (AscendC `Cast()` primitive dtype-pair table — the RUNTIME silent-garbage sibling; distinct mechanism), OL-18 (int64/int32 value-range rule — when the int32 intermediate could overflow, widen instead), EC-191/EC-192 (companion dav-m200 compile facts). backend=ascendc.

## 310B (dav-m300) 补充实证 — aicore 禁止 uint32→float 显式 cast

### 现象

310B（dav-m300 / DAV_3002）上首次编译手写 kernel，bisheng 在 `uint32_t→float` 处直接报错并中止：

```
kernel/fused_rope_qk_norm_kv_cache_update_kernel.cpp:289:60: error:
cast between floating and unsigned integer variable is not allowed in aicore function
        Duplicate(hh_buf_.Get<float>(), static_cast<float>(D_), 8);
                                                           ^
```

位置编码走 `int64→int32→float` 规避（本 trace 未单独触发 `int64→float` 编译报错）。`D_` 是 `uint32_t`，`static_cast<float>(D_)` 在普通 C++ 合法，但在 aicore 函数里被硬禁；原因是要把 fp32 的均值除法 `Div(ms, red, hh, 8)` 里的 `1/D` 准备成向量。

### 适用场景

- 工程形态：MemBase AscendC kernel，任何在核内用标量常量做 `float(uint32)` / `float(int64)` 转换的场景（归一化系数、步长、索引比例等）。
- API 路径：aicore（`__aicore__`）标量表达式类型系统。
- 验证平台：Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1。
- 粒度：kernel 内标量算术 + host 传参。
- 路线优先级：`recommended_fastpath`（host 预计算 `1/D` 作为 kernel 标量参数；int64→int32→float 两步转换）。

### 根因

aicore 函数的标量类型系统不允许“无符号整型 ↔ 浮点”的显式 cast（`int64→float` 是否同样被拒未在本 trace 单独验证；310B kernel 的位置编码用 `int64→int32→float` 两步规避），所以 `static_cast<float>(uint32)` 在核内是编译错误。把“除以 D”改写成“乘以 host 传来的 1/D”可以在核内完全不出现该转换；位置编码则走有符号 `int64→int32→float` 两步（位置值远在 int32 范围内）。

### 解决配方

改前（核内显式 cast，触发报错）：

```cpp
// Init
uint32_t D; float eps;
// LoadConsts
Duplicate(hh_buf_.Get<float>(), static_cast<float>(D_), 8);   // E: cast between floating and unsigned
// Phase1 per-row
Div(ms, red, hh, 8);                                          // mean = sum / D
// ComputeCosSin
int64_t pv = posid_g_.GetValue(...);
Muls(freq[rr * HALF_], invf, static_cast<float>(pv), HALF_);  // int64->float not reliable
```

改后（host 传 `inv_d`，核内乘法；int64 走 int32）：

```cpp
// Init signature + member
__aicore__ inline void Init(..., uint32_t D, float eps, float inv_d) {
    ...
    inv_d_ = inv_d;           // 1.0f / (float)D computed on host
}
float inv_d_ = 1.0f;   // overwritten by the host-provided 1/D at Init

// LoadConsts: remove the Duplicate(hh, ...) entirely
Duplicate(one_buf_.Get<float>(), 1.0f, 8);

// Phase1 per-row: replace Div by Muls with the host scalar
Muls(ms, red, inv_d_, 8);    // mean = sum * (1/D)

// ComputeCosSin: signed two-step
int64_t pv = posid_g_.GetValue(...);
int32_t pi = static_cast<int32_t>(pv);
float pf = static_cast<float>(pi);
Muls(freq[rr * HALF_], invf, pf, HALF_);
```

host 侧（`torch_binding.cpp`）：

```cpp
const float inv_d = 1.0f / static_cast<float>(D_u);
ACLRT_LAUNCH_KERNEL(...)(..., eps_f, inv_d);
```

### 设计决策

- 用“乘法替代除法”而不是在核内构造 `1/D`：既避开 cast，也少一条除法指令。
- 位置编码用 `int64→int32→float`，因为位置值远低于 int32 上限；若未来位置值可能超过 int32，需要重新设计该转换。
- host 端把 `inv_d` 作为普通 kernel 标量参数，不引入额外 GM tensor。

### 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）
- 工具链：CANN 8.5.1 bisheng，`--cce-aicore-lang` raw-launch 工程
- 失败/修复轮次：首轮编译 `Error 1`，补丁后第二轮 `EXIT=0`

### 验证信号

- 首轮编译输出出现 `cast between floating and unsigned integer variable is not allowed in aicore function` —— 来源平台：310b；证据等级：tool_observed。
- 补丁后重建 `[build_and_install] PASS(build-only ...)`、`EXIT=0`，并产出 `dist/libfused_rope_qk_norm_kv_cache_update_npu.so` —— 来源平台：310b；证据等级：tool_observed。

### 失效边界

- 已验证的是 uint32→float 编译被拒，以及有符号 `int32→float` 中间步可用；310B kernel 的位置编码用 `int64→int32→float` 两步规避（`int64→float` 编译报错未在本 trace 单独验证）；uint16_t、uint8_t、bool 与 float→integral 等其它整型宽度/有符号性组合未覆盖。
- 依赖 host 传入 `inv_d`；若 head_dim 在运行期变化，host 必须按实际 D 计算，不能写死。
- 未决项：未单独构造“只改 cast”的最小复现，cast 限制的完整边界（例如 bool/uint8）本 trace 未覆盖。

### 坏实践

- 在核内写 `float dv = D_;` 试图用隐式转换绕过：隐式转换同样触发该限制。
