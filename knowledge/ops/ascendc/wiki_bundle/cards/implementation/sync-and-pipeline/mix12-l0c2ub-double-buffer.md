---
title: 950 mix12 双缓冲 l0c2ub 同步协议与独立 SRAM 预算
summary: 在 Ascend 950（dav-3510, CANN 9.2.0+）上用 __mix__(1, 2) 与 asc_copy_l0c2ub 实现融合 GEMM+Epilogue 时，核数须动态读取且 AIV=2*AIC，L0A/L0B/L0C 为独立物理 SRAM 不得合并预算，双缓冲槽位须经 MIX12_L0C2UB 协议闭环释放与尾槽 drain。
use_when:
  - 开发融合 GEMM+Epilogue（Linear Cross-Entropy、FlashAttention 等）需走 l0c2ub 直通消除 GM logits spill
  - 静态扫描报 CAPI-SYNC-015/016/017、idle_mix_side_alert 或 DIRECT_L0C2UB_UNVERIFIED
  - 950PR 上 msprof 显示 aiv_fixp2ub_write_bw 为 0，误以为 Fixpipe 直通未生效
platforms: [950]
exec_model: [simd, cube]
scope: [kernel, cross-core]
tags: [domain/synchronization, domain/compute-cube, mechanism/pipe-dependency, mechanism/double-buffer, technique/explicit-sync, api/asc_copy_l0c2ub, api/MIX12_L0C2UB, tool/msprof]
status: stable
sources:
  - asc-harness@bbe9ca50c5a3b764b2e45fbb16749ebc480cebb4:modules/workflow/operator_dev_opt/templates/dav3510/cards/l0c2ub_mix12.md
---

# 950 mix12 双缓冲 l0c2ub 同步协议与独立 SRAM 预算

## 适用条件

- Ascend 950（`dav-3510`, CANN `9.2.0+`）上开发融合 Cube+Vector 算子（如 Linear Cross-Entropy、FlashAttention、chunkwise 投影）并满足 T2 升级条件（`roofline_gap >= 1.30`、GM logits spill `>= 25%` 或 `update+merge >= 15%`）。
- 仅用于具备多核 `(M, N)` 分片的 `__mix__(1, 2)` 生产内核；禁止把单核烟测夹具 `mix_capi_skeleton.asc` 直接当作多核模板使用。
- 输入矩阵含非 `dtype.c0` 对齐的 K 尾块时，不能直接走本路径的 `asc_copy_gm2l1_nd2nz`，须在入口拒入并路由至 T1 尾块方案。

## 要点

**多核分片与动态核比。** 在 `__mix__(1, 2)` 生产内核中统一用 `MIX12_BLOCK_ID()`（`block_idx`）映射 `(m_tile, n_tile)`，在 AIV 侧使用 `MIX12_SUB_BLOCK_ID()`（`asc_get_sub_block_id()`）区分 `AIV0` 与 `AIV1`。运行核数必须通过 `PlatformAscendC` 动态读取，保持 `AIV = 2 * AIC`，严禁在 host 或 kernel 中硬编码 `32` 核。

**三块独立 L0 SRAM 静态预算，不得合并记账。** `dav-3510` 片上容量上限为 `L0A <= 64 KiB`、`L0B <= 64 KiB`、`L0C <= 256 KiB`（生产模板静态 `__cc__ <= 128 KiB`）、`L1 <= 512 KiB`、`UB <= 256 KiB`（SIMD）或 `224 KiB`（SIMT）。`L0A`、`L0B`、`L0C` 属于三块独立物理 SRAM，绝不可拼成一个 `256 KiB` 共享池估算。默认分块建议：FP16/BF16 取 `128x128x64`（`L0C = 64 KiB`），FP32 取 `64x64x64`（`L0C = 16 KiB`）。

**受限 `mix12_sync.h` 双缓冲闭环协议。** 禁止手写裸 `asc_sync_block_arrive` / `asc_sync_block_wait` 绕过审计，统一经受控宏完成 AIC 与双 AIV 握手：

```cpp
// AIC 侧：step >= 2 复用双缓冲 slot = step & 1 前必须等待 AIV 释放
if (step >= 2) { MIX12_AIC_WAIT_RELEASE(prev_tok); }
MIX12_L0C2UB(tok, c_l0, ub_slots[step & 1], plan);
MIX12_AIC_PUBLISH_READY(tok);
// 循环结束后对所有仍在途尾槽执行 drain（MIX12_AIC_WAIT_RELEASE）

// AIV 侧：成对等待与释放
MIX12_AIV_WAIT_READY(tok);
// 在 UB 槽上执行规约/epilogue
MIX12_AIV_RELEASE(tok);
```

若缺失 `step >= 2` 复用等待或尾槽 drain，会出现跨迭代覆盖或核间挂起，触发 `CAPI-SYNC-015` / `CAPI-SYNC-016` / `CAPI-SYNC-017` 阻断规则。

**256B 对齐紧凑归约工作区，杜绝 GM logits spill。** 不把 `[M, N]` 中间 logits 写回 GM，改为按 `stride_m = AlignUp64(M)` 仅写紧凑归约态 `[m, s, tgt, msk]`，保证 `AIV0` 与 `AIV1` 的 MTE3 写回严格落在独立 32B/256B 地址边界内，避免双 AIV 写冲突。

**950PR 上 Fixpipe 直通的 PMU 记账口径。** 在 `Ascend950PR_9599`（CANN `9.2.0`）上 Fixpipe 指标记账在 AIC 侧，因此 `aiv_fixp2ub_write_bw` 与 `aiv_l0c_read_bw` 读数为 `0.0` 属正常现象，不能据此误判直通失效；真正判据是 `aic_fixp2ub_write_bw > 0`、`aic_fixpipe_active_bw > 0`、`aic_l0c_read_bw_cube > 0` 且 `L0C_to_GM_datas = 0`。

## 验证与边界

- 上板前运行 `capi_sync_audit.py check-sync` 覆盖 `steps={0,1,2,3} x blocks={1,2,32} x {aligned, ragged}` 全部 24 组状态，确认 `status == "pass"` 且无 `CAPI-SYNC-015..020`、SRAM 或 `block_idx` 阻断项。
- 在 `Ascend950PR_9599`（CANN `9.2.0`）实机验证多核 FP16/BF16/FP32 精度，并用 `msprof --aic-metrics=MemoryUB` 确认 `aic_fixp2ub_write_bw` 大于 0（实测 FP16 `9.352`、BF16 `13.038`、FP32 `4.491` GB/s/core）；用 `msprof op --replay-mode=kernel --aic-metrics=Memory,MemoryUB,MemoryL0,PipeUtilization` 确认 `aic_fixpipe_active_bw` 达 `307.7–311.5 GB/s`、`aic_l0c_read_bw_cube` 达 `12.29 GB/s`、`aiv_ub_read_bw_gm = NA` 且 `L0C_to_GM_datas = 0`。
- 若业务需要处理 `K % dtype.c0 != 0` 的非对齐矩阵，本模板会返回 `-1` 拒入，须切换到 T1 `Matmul<GM,GM,VECIN>` 路由。

## 来源与关联

- 来源：l0c2ub_mix12.md（`asc-harness` `modules/workflow/operator_dev_opt/templates/dav3510/cards/`），涵盖 `__mix__(1, 2)` 双缓冲 `asc_copy_l0c2ub` 同步协议、独立 SRAM 预算与 950PR 实机 PMU 数据。
- UB 到 L1 反向直通的约束与同步见 [950 上 UB 直通 L1 替代 GM 中转](ub-l1-direct-cv.md)。
- 跨核双缓冲槽位步长与 `unit_flag_mode` 一致性见 [跨核等待积压与槽位一致](inter-core-wait-backlog.md)。
- 非对齐 K 尾块的守卫与 T1 路由见 [950 nd2nz 非对齐 K tail 守卫](../data-movement/nd2nz-unaligned-k-tail-guard.md)。
