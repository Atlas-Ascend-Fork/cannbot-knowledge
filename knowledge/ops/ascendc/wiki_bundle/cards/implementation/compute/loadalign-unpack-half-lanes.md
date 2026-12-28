---
title: 950 asc_loadalign_unpack half 64-lane 宽度与 mask 约束
summary: 在 Ascend 950（dav-3510, CANN 9.2.0+）SIMD C API 中用 asc_loadalign_unpack 将 half 解包升至 32-bit 槽位时，256B 向量寄存器每拍仅容纳 64 个元素而非 128 个，必须以 64 步长配合 asc_update_mask_b32，严禁误配 asc_update_mask_b16。
use_when:
  - SIMD VF 中调 loadalign unpack 处理 half 转 FP32，在非 64 倍数尾部出现越界或数值污染
  - 静态扫描触发 CAPI-STATIC-UNPACK-HALF（unpack_half_ok == false）阻断
  - 按普通 FP16 128-lane 习惯给 asc_loadalign_unpack(half) 配了 asc_update_mask_b16
platforms: [950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/compute-vector, domain/data-movement, symptom/wrong-result, mechanism/repeat-mask, mechanism/dma-alignment, technique/guard-check, api/asc_loadalign_unpack, api/asc_update_mask_b32, api/asc_update_mask_b16]
status: stable
sources:
  - asc-harness@bbe9ca50c5a3b764b2e45fbb16749ebc480cebb4:modules/workflow/operator_dev_opt/templates/dav3510/cards/loadalign_unpack_half.md
---

# 950 asc_loadalign_unpack half 64-lane 宽度与 mask 约束

## 适用条件

- Ascend 950（`dav-3510`, CANN `9.2.0+`）SIMD C API 向量函数（`__simd_vf__` 或 `__VEC_SCOPE__`）中，调用 `asc_loadalign_unpack` 将 UB 中的 `half`（FP16）元素解包加载到 32-bit 寄存器槽位做 FP32 提升计算时适用。
- 普通不解包的打包 FP16 向量指令（如直接 16-bit 域计算）保持 128-lane 宽度，不受本条 64-lane 解包上限约束。

## 要点

**硬件位宽决定了每次解包最多 64 个 `half` 元素。** `dav-3510` 单条向量寄存器物理宽度为 `256B`。虽然打包存储 16-bit `half` 时可放 `256B / 2B = 128` 个元素，但 `asc_loadalign_unpack` 会把每个 `half` 展开占据一个完整的 32-bit 槽位，因此每拍寄存器实际只能容纳 `256B / 4B = 64` 个元素。若按 128-lane 步进，后半段数据会丢失或写穿相邻槽位。

**循环步长与 mask 接口必须成对匹配 32-bit 槽位。** 正确写法是以 `64` 为元素步长推进，并用 `asc_update_mask_b32(remain)` 生成 64-lane 有效掩码，同时源 UB 指针每拍偏移 `64` 个 `half`（即 `128B`）：

```cpp
constexpr int32_t kUnpackHalfLanes = 64;
for (int32_t offset = 0; offset < count; offset += kUnpackHalfLanes) {
    int32_t remain = count - offset;
    int32_t valid = remain < kUnpackHalfLanes ? remain : kUnpackHalfLanes;
    auto mask = asc_update_mask_b32(valid);
    // asc_loadalign_unpack(dst_f32_reg, ub_half_ptr + offset, mask, ...);
}
```

严禁对 `asc_loadalign_unpack(half)` 搭配 `asc_update_mask_b16`（128-lane），也严禁将单次 `remain` 或字面量宽度设为 `> 64`。编写自定义 unpack 辅助封装时，应显式以 `valid_half_lanes <= 64` 做静态或断言约束，防止调用方误传 `128`。

**静态门禁自动拦截。** 静态审计工具 `capi_sync_audit.py scan --mode gate` 已内置确定性规则 `CAPI-STATIC-UNPACK-HALF`：一旦检测到 `asc_loadalign_unpack(half)` 宽度超过 64 或与 `asc_update_mask_b16` 混用，立即输出 `static_checks.unpack_half_ok == false` 并阻断上板。

## 验证与边界

- 用 `capi_sync_audit.py scan --mode gate` 扫描候选核函数，确认未触发 `CAPI-STATIC-UNPACK-HALF` 且 `static_checks.unpack_half_ok == true`。
- 在 `Ascend950PR_9599`（CANN `9.2.0`）上针对边界长度 `count in {1, 63, 64, 65, 129}` 构造带前后护栏（guard）的数值与越界用例，确认无尾元素污染、零精度偏差。
- 本约束专指 16-bit 到 32-bit 的解包装载；若算子可直接留在打包 FP16 域完成计算（无须升 FP32），可优先评估打包 128-lane 路径以翻倍向量吞吐。

## 来源与关联

- 来源：loadalign_unpack_half.md（`asc-harness` `modules/workflow/operator_dev_opt/templates/dav3510/cards/`），涵盖 `dav-3510` 256B 向量寄存器 64-lane 解包上限、`asc_update_mask_b32` 搭配与静态门禁规则。
- VF 内连续非对齐访存与尾块掩码组织见 [VF 连续非对齐装载与存储](../data-movement/vf-continuous-unaligned-load-store.md)。
- 寄存器驻留计算链写法见 [RegTensor 驻留计算链](regtensor-resident-compute-chains.md)。
