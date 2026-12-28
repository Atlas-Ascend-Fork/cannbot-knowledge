---
title: 950 nd2nz 非对齐 K tail 守卫与 T1 尾块路由
summary: 在 Ascend 950（dav-3510）上调用 asc_copy_gm2l1_nd2nz 时，K 维若未按 dtype.c0（32B/sizeof(T)）对齐，即便先清零 L1 再做 oversized nd2nz 也会越界读入垃圾致 NaN。须按 dtype.c0 动态守卫，T2 入口拒入并路由 T1 局部累加 K_tail。
use_when:
  - 算子含 H=63、H=1023 等 ragged K 用例，清零 L1 后走 oversized nd2nz 仍出现 NaN
  - 跨 FP16/FP32/INT8 写 K 对齐判断时直接硬编码 K % 16，触发越界或错误分支
  - 希望消除 lce_pad_kernel 对大词表权重的全量 GM pad 拷贝开销
platforms: [950]
exec_model: [simd, cube]
scope: [host, kernel]
tags: [domain/data-movement, domain/compute-cube, symptom/wrong-result, mechanism/dma-alignment, mechanism/uninitialized-memory, technique/guard-check, api/asc_copy_gm2l1_nd2nz, api/SetOrgShape]
status: stable
sources:
  - asc-harness@bbe9ca50c5a3b764b2e45fbb16749ebc480cebb4:modules/workflow/operator_dev_opt/templates/dav3510/cards/nd2nz_k_tail.md
---

# 950 nd2nz 非对齐 K tail 守卫与 T1 尾块路由

## 适用条件

- Ascend 950（`dav-3510`, CANN `9.2.0+`）中使用 Cube C API `asc_copy_gm2l1_nd2nz` 将 GM 矩阵搬入 L1，且算子契约包含非 `dtype.c0` 对齐的隐层维度 `K`（如 `K=63`、`K=1023` 等 `edge_k_tail` 场景）。
- 当输入 `K` 恒为 `dtype.c0` 整数倍时，T2 `mix12_l0c2ub` 路径可直接安全执行 `asc_copy_gm2l1_nd2nz`，无需走 T1 尾块回退。

## 要点

**为什么“先清零 L1 再执行 oversized `nd2nz`”必定出错。** `asc_copy_gm2l1_nd2nz` 按 `dtype.c0` 粒度从源 GM 搬运分形块；当 `K` 不是 `dtype.c0` 倍数时，强行把搬运宽度向上取整只会让 DMA 越过当前行尾读到下一行数据或尾部未初始化垃圾，提前清零目标 L1 完全无法阻止 GM 侧越界读取，实测在 `H=63` 与 `H=1023` 上直接产生 NaN。

**按 `dtype.c0` 动态守卫（`K_ALIGN_GUARD`），禁止跨类型硬编码 `% 16`。** 不同数据类型的 32B 分形基准宽度 `c0 = 32 / sizeof(T)` 不同：FP16/BF16 为 `16`，FP32 为 `8`，INT8 为 `32`。统一在 host 与 device 侧通过类型化守卫判定：

```cpp
template <typename T>
constexpr uint32_t CubeC0() { return 32u / sizeof(T); }

template <typename T>
inline bool IsKAligned(uint32_t K) { return (K % CubeC0<T>()) == 0u; }
```

**T2 C API 入口前置拦截，严禁静默落入非法 `nd2nz`。** 在 `mix12_l0c2ub` 等 T2 C API 内核及 host launcher 入口处执行 `K_ALIGN_GUARD`：只要 `K % dtype.c0 != 0`，立即返回 `-1` 拒绝执行 `asc_copy_gm2l1_nd2nz`，避免把越界读拖进计算流水。

**路由至 T1 局部尾块累加，零全量权重 GM pad。** 对非对齐 K 形状分派到 T1 `Matmul<GM,GM,VECIN>` 路径：将 `K` 拆为对齐主段 `K_aligned = floor(K / c0) * c0` 与余数尾段 `K_tail = K - K_aligned`（`< 16`）。Cube 侧通过 `SetOrgShape(M, N, K)` 与 `SetTail(rows, cols, K_aligned)` 直接按原步长 `K` 读取无 pad 的原始 GM 矩阵，AIV 在 UB 收到 `[baseM, baseN]` 分块结果后就地补加 `K_tail` 维度的乘加贡献，彻底免除 `lce_pad_kernel` 复制 GB 级大词表权重的开销。

## 验证与边界

- 构造 `K=63`（FP16/FP32）与 `K=1023`（BF16）强制反例验证双路径：T2 `mix12_l0c2ub` 确定性返回 `-1` 拒入；T1 `ascendc_matmul_vecin` 在 `Ascend950PR_9599`（CANN `9.2.0`）上零 NaN、零全量权重拷贝并通过 FP64 金标误差验收。
- 运行 `capi_sync_audit.py check-sync`，确认 `ragged` 矩阵分支无未守卫 `nd2nz` 告警。
- AIV 就地补加 `K_tail` 仅适用于 `K_tail < c0` 的小尾块开销；若业务在 host 侧已经持有 32B 对齐的填充权重，可直接走对齐路径免去尾块累加。

## 来源与关联

- 来源：nd2nz_k_tail.md（`asc-harness` `modules/workflow/operator_dev_opt/templates/dav3510/cards/`），涵盖 `asc_copy_gm2l1_nd2nz` 非对齐 K 尾块防护、`CubeC0` 动态守卫与 T1 路由实践。
- `asc_copy_gm2l1_nd2nz` 的步长与单位约定见 [C API 步长与间隙单位](capi-stride-gap-units.md)。
- 非对齐 K 尾块的 T1 融合底座做法见 [950 T1 Matmul VECIN 融合归约](../compute/matmul-vecin-k-tail-route.md)。
- 对齐 K 场景的 T2 双缓冲直通协议见 [950 mix12 双缓冲 l0c2ub 同步协议](../sync-and-pipeline/mix12-l0c2ub-double-buffer.md)。
