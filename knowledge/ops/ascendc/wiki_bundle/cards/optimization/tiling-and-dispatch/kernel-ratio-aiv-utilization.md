---
title: 纯向量 kernel 声明 AIV_ONLY 消除空转 AIC；950 上 MIX_AIC_1_1 只启用一半 AIV
summary: 直编工程不声明 task type 的 __global__ __aicore__ 入口会编成 MIX，产物出现 _mix_aic/_mix_aiv 两份 meta，纯向量算子多派发一整波空转 AIC。入口首行加 KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY)。950 上 MIX_AIC_1_1 强制 1:1，blockNum 上限 28，一半 AIV 空闲；占满 AIV 用 AIV_ONLY 或 MIX_AIC_1_2。
use_when:
  - 性能低于预期，检查编译产物发现同一 kernel 符号带 _mix_aic 和 _mix_aiv 两份 meta
  - 950 上做带宽压测，blockNum 调到 28 后纯读带宽仍远低于 HBM 或 L2 规格
  - kernel 只用 Max、Cast、DataCopy 这类向量与搬运 API，没有任何 Cube 或 Fixpipe 代码
  - 模板算子有多个 __global__ 入口，加了声明的入口变快，其余入口没有变化
platforms: [a2, 950]
exec_model: [simd]
scope: [kernel]
tags: [domain/kernel-launch, domain/tiling, symptom/perf-regression, mechanism/launch-overhead, mechanism/core-imbalance, technique/ab-compare, api/KERNEL_TASK_TYPE_DEFAULT, api/KERNEL_TYPE_AIV_ONLY, api/KERNEL_TYPE_AIC_ONLY, api/KERNEL_TYPE_MIX_AIC_1_1, api/KERNEL_TYPE_MIX_AIC_1_2]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x75.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/mix_aic_1_1_underutilizes_aiv_on_1_to_2_topology.md
---

# 纯向量 kernel 声明 AIV_ONLY 消除空转 AIC；950 上 MIX_AIC_1_1 只启用一半 AIV

## 适用条件

- 用 `<<<blockDim, nullptr, stream>>>` 直编（bisheng 编译）的 AscendC 工程，kernel 是纯向量/MTE 形态（逐元素、广播、cvt、纯向量归约，只用 Max、Cast、Brcb、Duplicate、DataCopy 这类 API，无 mmad/Fixpipe/L1，无 `g_coreType` 分支）。不声明 task type 被编成 MIX 的行为在 Ascend 910B（a2）上实测确认。
- 950 的核配比与 MIX_AIC_1_1 只启用一半 AIV 的结论在 Ascend950PR（NpuArch=3510，CANN 9.1.0）上实测确认。
- 不适用：真正含 Cube 计算的 kernel（方向相反，应声明 `KERNEL_TYPE_AIC_ONLY`）；用 `REGIST_MATMUL_OBJ`/KFC 框架注册的 kernel（task type 由框架决定）。`KERNEL_TYPE_MIX_AIC_1_2` 能否占满 AIV 达到带宽饱和只有推断，未实测。

## 要点

**先看编译产物里有没有两份 meta。** 未声明 task type 的入口会被编成 MIX，同一 kernel 符号在产物中同时存在 `*_mix_aic` 与 `*_mix_aiv` 两份 meta 和两份机器码。kernel 里确实没有 Cube 代码而产物里有这两份 meta，即命中本问题：每次 launch 多派发一整波空转的 AIC block，AIV 那一半也被 MIX 派发调度拖住。修好后产物只剩一份 meta，无 `_mix_*` 后缀。

**纯向量入口首行加一行声明。**

```cpp
__global__ __aicore__ void my_kernel(...) {
    KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY);
    ...
}
```

- 宏定义在 AscendC 的 `kernel_utils_macros.h`。
- 模板算子的每个 `__global__` 入口都要加；漏掉的入口仍走 MIX。
- `GetBlockIdx()` 仍是向量核上的 0 到 blockDim-1，tiling、分块、UB 布局全部不动，收益纯粹来自派发开销消除。每个 block 有固定派发成本，收益与 block 数近似成正比；launch 主导的小 shape 相对收益最大，带宽主导的大 shape 收益占比下降。
- 纯标量 UB 读写算子不能套 `KERNEL_TYPE_AIC_ONLY`（会精度失败），套 `KERNEL_TYPE_AIV_ONLY` 同样安全。

**950 的核配比是 28:56，MIX_AIC_1_1 用不满 AIV。** 950 平台 ini 标明 `cube_core_cnt=28`、`vector_core_cnt=56`（SoC_version=Ascend950PR_9579）。`KERNEL_TYPE_MIX_AIC_1_1` 强制 1 AIC 对 1 AIV，blockNum 上限受 CubeCore 数约束等于 28，只启用 28/56 个 AIV，其余 28 个空闲。把 blockNum 调到 28 后纯读带宽仍不饱和，根因是核没占满，不是数据量也不是 L2 容量。

| 目标 | 选择的 task type | 说明 |
| --- | --- | --- |
| 纯向量算子消除空转 AIC | `KERNEL_TYPE_AIV_ONLY` | 纯向量/MTE kernel 必加 |
| 测 HBM/L2 饱和带宽 | `KERNEL_TYPE_AIV_ONLY` | 56 核全部参与，配 `SetL2CacheHint<CacheRwMode::READ>(CacheMode::CACHE_MODE_DISABLE)` 禁 L2、每 loop 偏移地址避免命中 |
| AIC 与 AIV 协同计算 | `KERNEL_TYPE_MIX_AIC_1_1` | 本身没有错，只是 blockNum 卡在 28，AIV 利用率 50% |
| 既要 AIC 又要占满 56 个 AIV | `KERNEL_TYPE_MIX_AIC_1_2` | 1:2 与 950 配比一致；宏存在已确认，带宽饱和度未实测 |

回退到 `KERNEL_TYPE_AIV_ONLY` 56 核方案后，950 上 HBM 读带宽达到规格。MIX_AIC_1_1 相对 AIV_ONLY 少了一半 AIV 参与搬运，所以不饱和。

**改动后的验证口径。** 性能用同一时间窗的 A/B（正反序至少两轮），按配对绝对时延判断，不用跨 run 比值（并发环境漂移大）；精度跑全量用例逐元素对比，纯向量算子要求逐 bit 一致；task type 改动不改变 tiling/UB 布局，仍建议照常核对 UB/L1/workspace 预算。

## 验证与边界

- 未声明 task type 默认编成 MIX、AIV_ONLY 消除派发开销：a2 平台直编工程实测，改动后产物只剩一份 meta，收益来自派发开销消除。
- 950 核配比（platform ini 的 cube_core_cnt=28、vector_core_cnt=56）与 MIX_AIC_1_1 只启用 28/56 AIV：Ascend950PR、CANN 9.1.0 实测，纯读带宽不饱和与 AIV_ONLY 回退后达标均为实测。
- `KERNEL_TYPE_MIX_AIC_1_2` 可占满 56 AIV 是按配比的推断，带宽饱和度未实测，采用前需独立验证。
- 950 的结论绑定 28:56 配比；a3/c220 的核配比不同，1:1 在那些平台上不构成一半 AIV 空闲的问题。
- `SetL2CacheHint` 在 950/arch35 需带模板参数 `SetL2CacheHint<CacheRwMode::READ>(CacheMode::CACHE_MODE_DISABLE)`，非模板形式搜不到定义。

## 来源与关联

- 来源：disc_x75.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持默认 MIX 编译行为、`KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY)` 写法与适用边界；mix_aic_1_1_underutilizes_aiv_on_1_to_2_topology.md（`ops/ascendc/runbooks/performance/`），支持 950 的 28:56 核配比、MIX_AIC_1_1 一半 AIV 空闲与 AIV_ONLY 回退方案。
- MIX kernel 的 AIC/AIV 角色隔离与 SetBlockDim 见 [MIX kernel 的角色与 block 维度](../../debugging/runtime-faults/err-507046-mix-role-blockdim.md)。
- 让所有核都有活干的分核方法见[激活全部核的切分](activate-all-cores-partitioning.md)。
