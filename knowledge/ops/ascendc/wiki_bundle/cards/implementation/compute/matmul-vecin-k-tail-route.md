---
title: 950 T1 Matmul VECIN 融合归约与零拷贝 K tail 路线
summary: 在 Ascend 950（dav-3510, CANN 9.2.0+）上实现融合 GEMM 归约或 chunk 递推算子且存在非对齐 K 尾块时，用 T1 MultiCoreMatmulTiling 与 Matmul<GM,GM,VECIN> 将 Cube 输出直送 UB 融合计算，并用 SetOrgShape 加 UB 局部累加 K_tail 消除全量权重 pad。
use_when:
  - 算子属于 fused_gemm_reduction 或 chunk_recurrence 且含 H=63/H=1023 等非对齐 K 用例
  - 需要低风险多核初版底座，避免中间 [M, N] logits 落回 GM 导致带宽瓶颈
  - 需要明确从 T1 Matmul VECIN 量化升级到 T2 mix12_l0c2ub 的门槛条件
platforms: [950]
exec_model: [simd, cube]
scope: [host, kernel]
tags: [domain/compute-cube, domain/tiling, mechanism/bandwidth-bound, mechanism/dma-alignment, technique/keep-resident, api/MultiCoreMatmulTiling, api/SetOrgShape, api/ENABLE_CV_COMM_VIA_SSBUF, tool/bisheng]
status: stable
sources:
  - asc-harness@bbe9ca50c5a3b764b2e45fbb16749ebc480cebb4:modules/workflow/operator_dev_opt/templates/dav3510/cards/matmul_vecin_t1.md
---

# 950 T1 Matmul VECIN 融合归约与零拷贝 K tail 路线

## 适用条件

- Ascend 950（`dav-3510`, CANN `9.2.0+`）上开发融合矩阵乘与向量归约（`fused_gemm_reduction`，如 Linear Cross-Entropy）或分块递推（`chunk_recurrence`）算子，尤其契约包含非对齐 K 尾块（`tail_case_ratio > 0`）时适用。
- 既可作为多核初版低风险底座，也可作为 T2 `__mix__(1, 2)` C API 内核在 `K % dtype.c0 != 0` 场景下的零全量拷贝路由目标。

## 要点

**Cube 输出直送 UB（`VECIN`），彻底消除 `[M, N]` logits 写回 GM。** Host 侧采用 `matmul_tiling::MultiCoreMatmulTiling` 计算多核切分，核数通过 `PlatformAscendCManager::GetInstance()->GetCoreNumAiv()` 动态读取（禁止硬编码）；Device 侧声明 `Matmul<MatmulType<GM,ND,T>, MatmulType<GM,ND,T,true>, MatmulType<VECIN,ND,float>>`，使 Cube 分块结果直接进入 UB 执行在线 softmax/cross-entropy 等融合归约，省去巨量 GM workspace 分配与往返带宽。

**无全量权重 GM pad 的非对齐 `K` 尾块处理。** 当隐层维度 `K` 不是 `c0 = 32 / sizeof(T)` 的整数倍时，按 `K_aligned = floor(K / c0) * c0` 拆分主段与余数尾段 `K_tail = K - K_aligned`（`< 16`）：
1. Cube 侧通过 `SetOrgShape(M, N, K)` 声明原始物理步长 `K`，再用 `SetTail(rows, cols, K_aligned)` 只计算对齐主段，直接读取原始无 pad GM 矩阵；
2. AIV 在 UB 收到 `[baseM, baseN]` 分块结果后，原地补加最后 `K_tail` 列的乘加贡献，消除 `lce_pad_kernel` 全量复制大词表权重带来的 GB 级显存拷贝与时延开销。

**编译与链接契约。** 使用 `bisheng --npu-arch=dav-3510 --asc-aicore-lang -O3 -DENABLE_CV_COMM_VIA_SSBUF=true` 编译，并确保链接 `-lascendcl -lplatform -lregister -ltiling_api -lruntime`；缺少 `-DENABLE_CV_COMM_VIA_SSBUF=true` 会导致片上直通退化为隐式 GM 中转。

**量化升级至 T2 的判据。** 先在 T1 底座上让全量用例 100% 精度通过；随后在同一设备与同一口径下成对测量，仅当满足 `roofline_gap >= 1.30` 或 `update+merge >= 15%` 时，才对 `K % c0 == 0` 的对齐形状升级至 T2 `mix12_l0c2ub`，同时保留 T1 作为非对齐 K 尾块的零拷贝兜底分支。

## 验证与边界

- 在 `Ascend950PR_9599`（CANN `9.2.0`）上验证 `ascendc_matmul_vecin` 覆盖 FP16/BF16/FP32 对齐 K 及 `K=63`、`K=1023` 非对齐 K 用例，均在多核切分下零全量权重拷贝并通过 FP64 金标误差验收。
- 若构建系统无法链接 `tiling_api`，需按自管 host 编译目标显式补齐链接库；高阶 `Matmul` 封装在极小矩阵下存在固定 scalar 调度开销，小 shape 性能分析需结合 `msprof` 实测判定是否值得切 T2。

## 来源与关联

- 来源：matmul_vecin_t1.md（`asc-harness` `modules/workflow/operator_dev_opt/templates/dav3510/cards/`），涵盖 `MultiCoreMatmulTiling`、`Matmul<GM,GM,VECIN>` 零拷贝尾块累加与编译链接参数。
- Host 侧链接 `MultiCoreMatmulTiling` 与 `TCubeTiling` 的构建边界见 [Cube 限制 tiling 链接](cube-restricted-tiling-link.md)。
- 非对齐 K 尾块的 `nd2nz` 守卫规则见 [950 nd2nz 非对齐 K tail 守卫](../data-movement/nd2nz-unaligned-k-tail-guard.md)。
- 对齐形状升级至 T2 的双缓冲直通规范见 [950 mix12 双缓冲 l0c2ub 同步协议](../sync-and-pipeline/mix12-l0c2ub-double-buffer.md)。
