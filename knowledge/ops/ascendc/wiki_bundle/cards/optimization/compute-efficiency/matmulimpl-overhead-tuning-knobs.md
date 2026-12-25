---
title: Matmul 高阶 API 先消固定开销再调旋钮；多核切 K 先清零 GM 再开 AtomicAdd
summary: MatmulImpl/Matmul 每次调用带 GetTiling 计算、tiling H2D、workspace 清零与分配四类固定开销，小中 shape 下占大头，用 constexpr 静态 tiling、tiling 缓存、empty workspace、串行多 tile 消除；MIX 换纯 Cube 模式或异步 Iterate；多核切 K 前先 Fill 清零 GM 再开 AtomicAdd，且不支持 Bias。
use_when:
  - kernel task_dur 只有几微秒而端到端慢一个量级，host 侧与 Scalar 流水占大头
  - profiling 里 aic_scalar_time 接近 aic_time，流水图上消息通信处理占满 Scalar 流水
  - M 和 N 无法有效切分而 K 很大，准备对 K 轴做多核切分
  - 想开 MDL 模板或放大 base block，不确定 L1/L0 预算与模板前置条件
platforms: [950, a2]
exec_model: [cube]
scope: [host, kernel]
tags: [domain/compute-cube, domain/tiling, mechanism/launch-overhead, technique/reuse-buffer, api/IterateAll, api/ASCENDC_CUBE_ONLY, api/EnableMultiCoreSplitK]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p68_single_aic_gemm_with_constexpr_static_tiling_on.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x35.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p86_matmul_api_transport_efficiency_tun.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p63_iterate_async_interface.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/best_practices/matmul_tuning_cases/matmul_mdl_template.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/best_practices/matmul_tuning_cases/matmul_pure_cube.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/best_practices/matmul_tuning_cases/matmul_multi_core_split_k.md
---

# Matmul 高阶 API 先消固定开销再调旋钮；多核切 K 先清零 GM 再开 AtomicAdd

## 适用条件

- 用 Matmul/MatmulImpl 高阶 API 实现的 matmul 系算子（transA/transB、batch、bias 变体）。固定开销的量化与消除在 Ascend 950（Ascend950DT，CANN 9.1.0）实测；四类固定开销消除与 MIX 异步 Iterate 在 a2 上使用过并通过全量精度。MDL、纯 Cube、多核切 K 的数字来自官方调优案例文档，案例硬件为 24 个 AI 核（每核 1 AIC + 2 AIV）的处理器，本仓未复测。
- 不覆盖 MX-FP8、量化 matmul 的专用 scale-tile 路径；batch 间 shape 不均匀的批处理（应走 IterateBatch）；M/N 超过约 1024、需要多 AIC 输出切分的大矩阵。

## 要点

**先判断瓶颈在哪一侧。** 固定开销主导的信号：输出规模不超过约 4 倍 L0C 时，`MultiCoreMatmulTiling::GetTiling()` 主机计算、TilingHeader 阻塞 H2D 拷贝、workspace 清零 kernel（如 `at::zeros` 触发的设备侧清零）与 workspace 分配这四项每次调用的支出可占运行时绝大部分，profile 表现为 kernel task_dur 只有几微秒、scalar_ratio 偏高。MIX 模式默认从 AIV 侧发起消息、经消息通信框架中转到 AIC 执行，Scalar 流水重：官方案例 aic_time 17.85us 中 aic_scalar_time 15.02us 占 84%。

**MIX 固定开销：换纯 Cube 模式或异步 Iterate。** 只有矩阵计算、没有矢量计算时，在 `#include "lib/matmul_intf.h"` 前定义 `ASCENDC_CUBE_ONLY`，host 侧 SetDim 与启动 numBlocks 用 `GetCoreNumAic()`（MIX 模式取 AIV 数），kernel 入口加 `if (g_coreType == AscendC::AIV) { return; }`。官方案例 Scalar 平均耗时 15.02us 降到 5.17us，aic_time 17.85us 降到 11.21us。融合算子的 Matmul 段仍要 AIV 收尾时改异步：`Iterate<true>` 每次调用都发一条 AIV 到 AIC 的消息，换 `Iterate<false>` 后只首次调用发消息。代价有二：先 `SetWorkspace(workspace)`，workspace 按 singleCoreM×singleCoreN×sizeof(float) 分配；`Iterate<false>` 之后不能依赖同步语义，消费结果前手动加核间同步。

**消四类固定支出。** workspace 用 `at::zeros` 改 `at::empty` 前必须逐区域审计 kernel 写满该段再全量精度验证（MatmulImpl 只读 init state，参考路径默认零化但非必需）；per-shape tiling 缓存键取 (M, N, K, dtype)，GetTiling 结果是纯 shape 函数，与输入 data_ptr 无关；workspace 跨调用复用；kernel 内串行多 tile 遍历 `for (tile = blockIdx; tile < totalBlock; tile += blockDim)`，每 tile 设 SetSingleShape 后 IterateAll，`End()` 移出循环只调一次，同时修掉 totalBlock 大于 blockDim 时的漏算并让全部核忙碌。

**把 shape 无关的 tiling 字段搬进编译期。** 单 AIC 小矩阵（M/N 不超过约 512）上，约 25 个 shape 无关字段用 constexpr 的 `MatmulApiStaticTiling` 固定后，Matmul 库的 tiling 拷贝逻辑对每个非 -1 字段少一次 GM 读；`TCubeTiling` 只剩 M/N/Ka/Kb/singleCore* 放栈上，host 侧 200 字节（50 个 int32）的 tiling H2D（约 5 到 10 µs）一起省掉。构造约束：模板参数必须是 `MatmulApiStaticTiling`，直接配 CFG_NORM 不行；工厂函数要 `__aicore__ inline constexpr`，模板函数内的局部 constexpr 要 `static constexpr`。实测 BatchMatmul：运行时 tiling 64×64 改为该形态，asc 中位 0.033ms 降到 0.015ms，task_dur 4.34µs 降到 2.67µs，scalar_ratio 0.92 降到 0.51。这套形态按构造确定输出：单 AIC、无 SetAtomicAdd、`IterateAll` 同步加 `End()`。

**调优旋钮按瓶颈选。** 模板分三档：Norm 启动开销小、MTE1 可提前启动，大 shape 下 MTE2 循环搬运次数多、带宽利用率低；MDL 一次 MTE2 搬多个基本块进 L1（A1/B1），带宽利用率高、MTE1 复用 A1/B1 缓存，代价是 MTE2 头开销大、MTE1 启动晚。官方案例（M=128、N=30720、K=1024 fp16，baseM=128/baseN=256/baseK=64，stepKa=stepKb=4，depthA1=depthB1=8）：MTE2 耗时占比 92% 以上、aic_time 83.68us，切 MDL 后 53.4us，MTE2 平均 75.64us 降到 46.24us，单个基本块的 16 次 MMAD 从 10.899us 降到 5.198us。判据是大 shape、MTE2 搬运次数多、MTE1 等 MTE2 同步等待长；小 shape 头开销吃掉收益，回退 Norm。其余旋钮：NBuffer33（3×3 错开搬运）与 Preload（间隙预取）按模板支持情况选；放大 base block 抬计算访存比；UnitFlag 提供细粒度 MMAD-FIXPIPE 同步；K 轴错峰访问缓解多核 GM 冲突。错误组合会退化，大 block、MDL、Preload 依赖更大 L1/L0 预算。

**L1 预算先算再改字段。** depthA1/depthB1 的静态占用按 `baseM×baseK×depthA1×sizeof(T)`（A 侧）与 `baseK×baseN×depthB1×sizeof(T)`（B 侧）计。上面那组 baseM=baseN=128、depth=8 的配置在 fp16（baseK=128）与 fp32（baseK=64）下都是每操作数 262144B，两侧合计 524288B，正好占满 950 的 L1（Ascend950DT 平台配置 l1_size=524288，CANN 9.1.0）。成立前提是 isBias=0 且 kernel 里没有其他占 L1 的缓冲；开 bias、抬 baseM、加深 stepKa/stepKb 或加任何 L1 常驻缓冲都会溢出。两点修正：depth 是否计入分配与 CubeInBuffer 的编译期变体有关，global_buffer 变体线性乘 depth，n_buffer 变体按 Ceil(singleCoreK/baseK) 定、depth 不进尺寸，双缓冲族 depth 只选队列深浅；这组配置落在哪个变体未核对，100% 应读作跨变体最坏情况。MDL 形态下 `MatmulShapeTiling::DepthCheck`（2201/3002/3003/3113/3510 编入断言，CFG_NORM 不走）要求 depthA1 是 stepM×stepKa 的倍数且商不超过 2，stepM=stepKa=1 时 depthA1 上限 2，depth=8 违反；是否触发取决于构建是否开 ASCENDC_ASSERT。

**多核切 K 的正确性前提。** M、N 相对 K 小无法有效切分时，在 GetTiling 前调 `EnableMultiCoreSplitK(true)` 对 K 轴切分。三条硬约束：C 矩阵结果只支持输出到 Global Memory；kernel 里首次写 C 分片前必须先清零 C 的 GM（`Fill(cGlobal, M*N, 0)`），再以累加方式取结果 `IterateAll(cGlobal, 1)` 开 AtomicAdd，不清零会把 GM 里的无效原始数据累进结果产生精度问题；不支持 Bias 参与矩阵乘。官方案例 M=16、N=16、K=1024 fp16：单核 19.60us（MTE2 平均 13.72us），切 K 到 512 后两核执行 13.70us。K 大时切 K 还能平衡输入与输出带宽。

**单 AIC 小矩阵的收益有边界。** 1.27 倍中位与转置变体 1.36/1.29/1.45 倍的数字都测在单 AIC、小 shape 档（M/N 不超过约 512）。同一方法放到 50 个 case 的全总体上均值 0.53 倍：档外 47 个 case 中位 0.44 倍、最差 0.17 倍（fp16，shape (10616832, 6)），档内只有 3 个 case；跑赢 1.0 倍的 case 全部在档内，且最好的两个 gridDim=1、launch 开销主导。fp32 保住 0.83 倍，fp16/bf16 掉到 0.43/0.44 倍，规模越大掉得越多（小于 1M 元素 0.69 倍，50M 以上 0.41 倍）。引用这类加速比前先核对自己 case 的分布是否在档内；档内样本 3 个，不足以证实或证伪倍数本身。

**别用加 tile 数换大 shape。** 输出规模超过约 4 倍 L0C（compute/MTE2 受限）时保留 GetTiling 的天然对齐 tile，把大 shape 拆成更多 tile 可能因固定开销与 Cube 掩码浪费变慢；目标是在可用核数内最大化 tile 面积。重排候选保持 16 对齐、不低于 baseM/baseN、满足 sm×sn×sizeof(accum) ≤ L0C，stepM/stepN 同步收紧。

## 验证与边界

- 实测：950（Ascend950DT，CANN 9.1.0）上 constexpr 静态 tiling 加栈上 TCubeTiling 的对照数字（asc 中位、task_dur、scalar_ratio），L1 全量 524288B 来自平台配置读取；a2 上四类固定开销消除与 MIX 异步 Iterate 做法通过全量精度后采纳。
- 文档数字：MDL 83.68us 到 53.4us、纯 Cube 15.02us 到 5.17us、切 K 19.60us 到 13.70us 来自官方调优案例，未在本仓复测；换平台先复测再引用。
- 失效条件：workspace 改 empty 前未审计写满与验证精度，会把未零化内存读进结果；`Iterate<false>` 后按同步语义读结果会拿到未完成数据；模板与开关的支持随 CANN 版本变化，组合退化时按 bottleneck 重选；L1 占用按跨变体最坏情况预算，DepthCheck 断言是否触发取决于 ASCENDC_ASSERT；档外大 shape 引用档内加速比会整体变慢。

## 来源与关联

- 来源：p_p68_single_aic_gemm_with_constexpr_static_tiling_on.md（`ops/ascendc/optimizations/`），支持 constexpr 静态 tiling、L1 预算与单 AIC 档位边界；disc_x35.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持四类固定开销与串行多 tile；p86_matmul_api_transport_efficiency_tun.md（`contrib/ascendc/runbooks/performance/`），支持模板三档与旋钮；p63_iterate_async_interface.md（同目录），支持异步 Iterate 的前提；matmul_mdl_template.md、matmul_pure_cube.md、matmul_multi_core_split_k.md（`ops/ascendc/guides/operator_practice/best_practices/matmul_tuning_cases/`），支持三组官方案例数字。
- workspace 免清零的判定与边界见 [会被全部写满的 workspace 用 empty 替代 zeros](../memory-and-cache/avoid-memset-written-workspace.md)。
- 310P 上 MatmulImpl 的用法限制（未 Init 挂死、transB、多次 IterateAll）见 [310P MatmulImpl 用法约束](../../debugging/runtime-faults/matmulimpl-usage-constraints.md)。
- host 侧 MatmulApiTiling 的坑（transB 三处一致、workspace 不足报 507015）见 [host 侧 MatmulApiTiling 的实测坑](../../debugging/host-and-tiling/err-507015-matmulapitiling-host.md)。
