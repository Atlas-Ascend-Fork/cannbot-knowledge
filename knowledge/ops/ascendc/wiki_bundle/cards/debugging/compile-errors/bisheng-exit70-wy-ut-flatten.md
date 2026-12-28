---
title: 950 bisheng exit70 ICE 规避与 mix12 WY/UT 四段扁平化
summary: 在 Ascend 950（dav-3510, CANN 9.2.0）上编译复杂 __mix__(1, 2) 内核遇到 bisheng exit-70 内部错误（ICE）时，须把深层模板压平为固定 BK=32 四阶段结构，展平一维 __cbuf__，禁用设备端标量 bfloat16_t 强转，并将静态 __cc__ 严控在 128 KiB 内。
use_when:
  - 编译复杂 KDA/GLA chunkwise WY/UT 递推或大模板核函数时 bisheng 报 exit-70 ICE
  - 设备端写 static_cast<float>(bfloat16_t) 报 not support bf16 type cast 导致退出码 70
  - 二维 __cbuf__ 数组下标解引用编译失败，或静态 __cc__ 超过 128 KiB 拖垮后端
platforms: [950]
exec_model: [simd, cube]
scope: [kernel, toolchain]
tags: [domain/build, domain/compute-cube, symptom/compile-error, mechanism/compile-support, mechanism/ub-capacity, technique/bisect, api/asc_copy_ub2l1, api/MIX12_L0C2UB, tool/bisheng]
status: stable
sources:
  - asc-harness@bbe9ca50c5a3b764b2e45fbb16749ebc480cebb4:modules/workflow/operator_dev_opt/templates/dav3510/cards/bisheng_exit70_ice.md
---

# 950 bisheng exit70 ICE 规避与 mix12 WY/UT 四段扁平化

## 适用条件

- Ascend 950（`dav-3510`, CANN `9.2.0`）上使用 `bisheng --npu-arch=dav-3510 -O2 -std=c++17 -x asc` 编译复杂 Cube+Vector `__mix__(1, 2)` 内核（如 KDA/GLA chunkwise WY/UT 递推、深层嵌套模板或高片上内存占用内核），遇到编译器非零 `exit-70`（`exit70`）内部错误（ICE）或静态 `__cc__` 超限时适用。
- 普通语法错误、缺头文件或链接器缺库不属此类 ICE，应先按常规编译日志修复。

## 要点

**压平深层模板，拆分为固定 `BK=32` 的 4 个扁平阶段。** 禁止在单个巨型模板实例里直接构造完整 `128x128` 矩阵求逆或深层递归展开。参照 `mix12_wy_ut.asc` 将递推核函数压平为 4 个固定结构阶段：
1. Stage 1（AIC Cube）：以固定 `BK=32` 分 4 块读取 L1 乒乓状态 `S`，执行 `asc_mmad` 后经 `MIX12_L0C2UB` 直送 UB；
2. Stage 2（AIV）：以固定 32 行分块执行前代求解 `(I + tril(A)) * W = V - proj`；
3. Stage 3（AIV）：以 `32x64`（`DUAL_DST_SPLIT_N`）tile 更新输出 `O` 与下一状态 `S_next`；
4. Stage 4（AIV → L1）：通过 `asc_copy_ub2l1` 将 `S_next` 写回一维展平的乒乓数组 `__cbuf__ float s_l1[2 * kStateElems]`（规避二维 `__cbuf__` 下标解引用编译报错），并在 AIC 侧执行 `MIX12_AIC_WAIT_RELEASE(tok)` 后同时发出 `PIPE_FIX -> PIPE_MTE2` 与 `PIPE_FIX -> PIPE_MTE1` 同步，防止跨 head 的 `PIPE_MTE2` 提前覆写 `s_l1`。

**禁用设备端标量 BF16 强转，改用位转换或向量 Cast。** CANN `9.2.0` 设备端直接写标量 `static_cast<float>(bfloat16_t)` 会触发 `bisheng exit-70: not support bf16 type cast`。标量场景应改为无符号位操作（取 `uint16_t` 左移 16 位重构 `uint32_t` 再按位转 `float`），批量转换优先走向量 `Cast` 指令。

**前端静态拦截独立 SRAM 超限（`static __cc__ <= 128 KiB`）。** 将 `2 x 128 KiB` 静态 L0C 拖到后端极易诱发 `exit-70` ICE。应在编译前期通过 `DAV3510_STATIC_ASSERT_SRAM`（`CAPI-STATIC-SRAM`）强制约束 `static __cc__ <= 128 KiB`，在前端即暴露超预算问题。

**二分定位与熔断上限。** 遇到同一 `exit-70` 错误指纹时，先以 `-O0` 或最小阶段拆段二分定位触发点；同一指纹最多只允许 1 轮最小化调试与 2 轮结构改写，避免无界试错空耗预算。

## 验证与边界

- 在 `Ascend950PR_9599`（CANN `9.2.0`）上用 `bisheng --npu-arch=dav-3510 -O2 -std=c++17 -x asc` 编译 `mix12_wy_ut.asc`，确认零 `exit-70` ICE 并通过多核（8 heads x 4 chunks）输出 `O` 与终态 `S_final` 精度校验。
- 运行 `capi_sync_audit.py check-sync`，确认 24/24 场景 `pass` 且片上占用 `L1 = 144 KiB <= 512 KiB`、`L0C = 16 KiB <= 128 KiB`、`UB = 86 KiB <= 224 KiB`。
- 后续 CANN 工具链升级后若放开了设备端标量 `bfloat16_t` 强转，仍建议保留一维展平 `__cbuf__` 与静态 SRAM 断言以维持跨版本稳定编译。

## 来源与关联

- 来源：bisheng_exit70_ice.md（`asc-harness` `modules/workflow/operator_dev_opt/templates/dav3510/cards/`），涵盖 `bisheng exit-70` ICE 规避、WY/UT 四段拆解与静态 SRAM 门禁。
- 设备端低精度标量强转的通用替代做法见 [低精度标量类型转换报错](low-prec-scalar-cast.md)。
- 其他 `bisheng` 目标与格式不匹配问题见 [bisheng 目标执行格式不匹配](bisheng-exec-format-mismatch.md)。
- `__mix__(1, 2)` 双缓冲 `MIX12_L0C2UB` 同步闭环规范见 [950 mix12 双缓冲 l0c2ub 同步协议](../../implementation/sync-and-pipeline/mix12-l0c2ub-double-buffer.md)。
