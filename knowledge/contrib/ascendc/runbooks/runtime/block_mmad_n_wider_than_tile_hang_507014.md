---
type: Runbook
title: BlockMmad 单次调用的 N 超过 tile 宽度导致挂死（507014）
description: arch22 上单次 CATLASS BlockMmadTla 调用的 N 不能超过 tile 宽度，否则挂死（stream sync 超时 507014）。MlaEpilogue 的触发参数是 20 AIC 下 GEMM2 每核 256 列、tile N=224；修法是改用 256 宽的 N256 模板，或在 Gemm2FixedPanel 里按 tile 拆分调用。
tags:
- task.debugging
- topic.tiling
- topic.programming_model.execution_unit.cube
- topic.implementation.synchronization
status: stable
sources:
- resource: https://gitcode.com/Ascend/flashinfer-ascend/merge_requests/174
  role: evidence
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm.h
  role: implementation
- resource: https://gitcode.com/Ascend/flashinfer-ascend/blob/33ed4c963910527df4b5a4111a9715e46ef0f405/csrc/kernels/models/deepseek_v4_1/mla_epilogue_a3/op_kernel/arch22/mla_epilogue_gemm_large.h
  role: implementation
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/209
  role: evidence
created_at: '2026-12-24T12:20:00Z'
updated_at: '2026-12-25T07:02:42Z'
platforms:
- a3
---

# BlockMmad 单次调用的 N 超过 tile 宽度导致挂死（507014）

## 适用场景

arch22 MIX kernel 在宽 panel 的 GEMM 上挂死（stream sync 超时 507014），或按核数改 N 分核后调用卡住时使用。

## 症状

宽 panel 的 GEMM 挂死，stream sync 超时 507014。

## 触发条件与最小复现

单次 `BlockMmadTla` 调用的 N 大于 Block 的 L1 tile N。MlaEpilogue 的触发参数：

| 项 | 值 |
| --- | --- |
| GEMM2 输出 N | 5120 |
| 核数 | 20 AIC，每核 5120 / 20 = 256 列 |
| Block 的 tile | `G2Block` 的 `G2L1Shape = Shape<96, 224, 384>`，N=224 |
| 单次调用 | `GemmCoord{mAct, 256, 8192}`，N=256 > 224 |

24 AIC 时每核 208、224 或 96 列，都不超过 tile，24 核的全部档位不会触发。

最小复现思路：在 24 核机器上把 GEMM2 的参与核数改成 20（每核 256 列），仍用 `G2Block` 单次调用。按固定提交的源码注释，这会挂死；原始失败日志没有归档。

## 根因

单次 CATLASS `BlockMmadTla` 调用的 N 不能超过 tile 宽度。`mla_epilogue_gemm.h` 第 84–90 行（固定提交 `33ed4c96`）的注释记录了这条约束和"2201 上超过时会挂死"。

## 修复

两条路，MlaEpilogue 两条都用：

- **更宽的 tile**：256 宽的 `G2BlockN256`（`G2L1ShapeN256 = Shape<96, 256, 256>`，`mla_epilogue_gemm.h` 第 76–81 行）；大模板对应 `G2BlockLargeN256`（`Shape<128, 256, 256>`，`mla_epilogue_gemm_large.h` 第 89–98 行）。K 方向取 256，是因为 L1 要放下两级的 A 与 B。
- **按 tile 拆分调用**：`Gemm2FixedPanel`（`mla_epilogue_gemm.h` 第 91–124 行）在 `curN` 超过 tile N 时按 `kN` 步进循环，每次 `nAct = min(kN, curN - nOff)`，保证单次调用的 N 不超过 tile。

```cpp
if ((curN > kN) && (curN <= kNWide)) {   // 第 101 行：改用 256 宽的 Block，仍是一个 M tile 一次调用
    ...
}
for (uint32_t nOff = 0U; nOff < curN; nOff += kN) {   // 第 117 行：再宽就按 tile 拆成多次调用
    const uint32_t nAct = min(kN, curN - nOff);
    ...
}
```

## 验证信号

- （来源平台：Ascend 910_9382；证据等级：artifact_verified）20 核（每核 256 列）配置完成 21 轮 cold-L2 配对，没有再挂死；该配置因 +4.84 us 被否决，见 Issue #209 的被否决方向表。
- （来源平台：Ascend 910_9382；证据等级：artifact_verified）最终版本在 24 核上：官方数值 7 项、图捕获 10 项通过；2000 轮图重放与普通调用交错（16000 次重放 + 16000 次普通调用）0 不一致。

## 鉴别诊断

同一症状（507014 或卡死）还有其他根因，先按来源排除：

- [standalone-pybind MIX 507014 silent-hang 是 DOUBLE-BOOTSTRAP](../../../../ops/ascendc/runbooks/compilation/pb_53_standalone_pybind_mix_cube_vec_507014_silent_hang.md)
- [a3/220x 多核 MIX 循环双向握手死锁](../../../../ops/ascendc/runbooks/compilation/pb_56_a3_220x_multi_core_blockdim_1_mix_cube_vec_looped.md)
- [a3/arch22 whole-device SyncAll<false>() 需要 1:1](../../../../ops/ascendc/runbooks/compilation/pb_57_a3_arch22_whole_device_syncall_false_mix_cube_vect.md)
- [MatmulImpl 手工 CrossCoreSetFlag/WaitFlag + MIX_AIC_1_2 死锁](../../../../ops/ascendc/runbooks/compilation/pb_34_matmulimpl_with_manual_crosscoresetflag_waitflag_m.md)
- [MIX_AIC_1_2 AIC↔AIV 握手方向不对称](../../../../ops/ascendc/runbooks/compilation/pb_55_mix_aic_1_2_aic_aiv_cross_core_handshake_is_direct.md)
- [F8: HSetFlag+MemoryT::L0B mixed_entry_sequence 507014](../../optimizations/evolution_strategies/failure_patterns/f8_hflag_l0b_coherent_mixed_entry_hang.md)
- [m300 每行 V_S×MTE3 死锁 507014](../../../../ops/ascendc/runbooks/runtime/per_row_vs_mte3_deadlock_507014.md)

## 失效边界

- 证据来自 Atlas A3（arch22）上使用 CATLASS 的 MlaEpilogue。
- 20 核配置是在 24 核 A3 上模拟的，没有在 20 核机器上实测。
- 挂死本身只在固定提交的源码注释里记录，原始失败日志没有随 MR 提交。
- tile 宽度是编译期常量，换 tile 形状要重新核对 L1 / L0B / L0C 容量。

## 相关知识

- [第二次 launch 卡死时排查 event 配平](event_credit_not_balanced_second_launch_hang.md)
