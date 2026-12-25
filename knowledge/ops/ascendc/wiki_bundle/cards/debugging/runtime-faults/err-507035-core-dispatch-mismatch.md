---
title: 核数与任务分发失配：多余核越界、per_core 未封顶、路由按运行时核数
summary: "硬件启动核数、tiling 下发核数、实际任务数是三个独立的量，混用有三类后果：任务数少于启动核数时多余核以越界任务号访问 GM 报 507035；UB 预算推导的 per_core 块数未按总块数封顶时静默读越界算错；路由分界按规格核数静态推算与实机不符。kernel 侧核数 API 是 GetBlockNum()。"
use_when:
  - plog 异常登记 core_id=42 而 AIC_INFO blockDim=18，报错核号超过发射数
  - 任务数只有个位数的大 D 用例报 507035，任务数同样小的小 D 用例却全绿
  - 小 shape 静默算错，输出量级像加权求和少了一项，换多种 kernel 写法残差位级不变
  - 按规格 64 核推算的路由分界与实机不符，预期 group 分支的用例实跑落 base
platforms: [950]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/tiling, symptom/device-error, symptom/wrong-result, mechanism/api-difference, technique/guard-check, technique/probe, api/GetBlockNum, api/GetBlockIdx, api/GetCoreNumAiv, tool/plog, error/507035, error/95]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/kernel_getblocknum_not_getblockdim.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/507035_unguarded_extra_cores_oob_dispatch.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_174_per_core_block_num_cap_by_block_num.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/tiling_route_threshold_runtime_getcorenumaiv_not_ini.md
---

# 核数与任务分发失配：多余核越界、per_core 未封顶、路由按运行时核数

## 适用条件

- 手写多核分发的 AIV kernel，或 host tiling 里用核数做切分、路由判定的算子。三类失配的共同前提是"启动核数、tiling 核数、任务数"不被同一来源约束：硬件可能全量启动核，图模式编译的 blockDim 独立于 tiling numCores，运行时 GetCoreNumAiv() 小于平台规格值。
- 全部结论在 Ascend 950 上实测：多余核越界在 Ascend950PR（CANN 9.2.0 主实例、CANN 9.1.0 复验增量）；per_core 封顶来自 arch22 到 arch35 移植的 apply_adam_w_quant（950 上 A/B）；路由分界 28 在 CANN 9.0.0-beta.2 实机测得。a2、a3 的全核启动语义未验证。
- 不覆盖任务数不少于核数时任务内部索引自身的越界，也不覆盖核数内合法核的 tile 超 UB 类崩溃；这些可与多余核越界在同一份 507035 输出里并存，分别修复。

## 要点

**判别对照。**

| 信号 | 成因 |
| --- | --- |
| plog 异常登记的 core_id 超过 AIC_INFO 里的 blockDim（如 core_id=42/43/44 对 blockDim=18） | 多余核在执行越界任务 |
| printf 探针看到远超任务数的 block 在跑主循环（如任务数 4 而 `[AIV Block 28/56]` 在执行） | 同上，事前判别 |
| 小任务用例全绿，任务数小且单任务大的用例 507035 | 多余核越界（小任务时越界地址可能恰落合法映射区，静默通过） |
| 失败集中在小 shape，输出量级像"一项系数被丢掉"（如 absmax 约 0.0099 对参考 1.82），换多种 kernel 写法残差位级不变 | per_core 块数未按总块数封顶，kernel 读到 GM 之外的垃圾 |
| 按规格核数预判的路由与实测不符（预期 group 实跑 base） | 运行时核数小于规格值，分界更紧 |

**kernel 侧核数 API 是 GetBlockNum()。** dav_3510 的 intra-kernel API 面只有 `GetBlockNum()`（返回 int64_t 总核数）与 `GetBlockIdx()`，没有 GetBlockDim 标识符，照搬旧平台写法首轮编译即失败：

```text
error: use of undeclared identifier 'GetBlockDim'; did you mean 'GetBlockNum'?
```

`GetBlockNum()` 返回值需显式收窄到 uint32_t。host 侧取核数用 `platform_ascendc::PlatformAscendC::GetCoreNumAiv()`，两侧勿混。

**多余核入口早退。** 硬件可能无视任务数全量启动核：实测 56 个 AIV block 全部启动而用例任务总数只有 4。均分算式里 `uc=min(tt,bd)` 只保证除法安全，不拦截核号大于等于任务数的核，它们的起始下标必然越界。修法是在 Process() 入口、事件 ID 获取之前加守卫，让多余核在触碰任何 GM 地址前退出：

```cpp
int64_t cid = AscendC::GetBlockIdx();
if (cid >= uc) return;   // uc = min(任务数, blockDim)
```

同一 kernel 文件可能有多个分发入口（模板主体与 Empty 分支），必须逐处加守卫。守卫放入口而不是任务函数内做边界判断：任务函数内判断时多余核仍会执行循环框架与部分访存。限制启动核数使其不超过任务数不可行，核数由框架启动行为决定，kernel 侧只能自查自退。

**分片并行度以 GetBlockNum() 对齐实际网格。** 另一触发形态：kernel 按 tiling 下发的 numCores 切分，而图模式（GEIR）编译实际启动的网格独立决策（启动 6 个 block 而 tiling numCores=1），越界 block 算出越界 GM 偏移，图模式用例全部 RunGraph rc=255 EZ9999（设备侧 aivec error 95 加 MTE error）。修法是把并行度覆盖为运行时事实：

```cpp
int64_t numCores = td_->multicore.numCores; if (numCores < 1) numCores = 1;
int64_t launchedBlocks = AscendC::GetBlockNum(); if (launchedBlocks > 0) numCores = launchedBlocks;
```

用覆盖式重切而非单向钳制：所有已启动 block 用同一个 numCores 重切，无论实际网格偏多还是偏少，不相交区间仍完整覆盖全部数据。同一 kernel 的多个分片阶段共享同一并行度来源；helper 内的空区间早退不影响外层 SyncAll 的参与集合，不会挂死。host 侧试图经 TilingParse 写 coreNum 控制图编译 blockDim 的传导实测不可依赖。

**per_core 块数按总块数封顶。** 移植 tiling 时按大 UB 推导的 `per_core_do_block_num = max_ub_size / one_block_size` 不改就带过来，在总工作量小于该值的 shape 上，kernel 以它为每核块数算 `singleSize`，DataCopyIn 越过真实 GM 范围读垃圾或零。实测数字：max_ub_size=256KB、one_block_size 约 4608B 时 per_core_do_block_num 约 57，而某用例 block_num=4，singleSize 算出 14592 字节对 GM 里只有 1024；读到垃圾 absmax 使去量化结果约 0.0099，正确参考约 1.82。十种不同来源生成的 kernel 变体残差位级一致，证明问题在 host tiling 结构里。修法一行封顶：

```cpp
uint64_t per_core_do_block_num = std::min(ub_budget_blocks, block_num);
```

**路由分界按运行时核数，不按规格。** 实机 GetCoreNumAiv() 反推为 56 到 57，小于平台 INI 的 vector_core_cnt=64，`coreNum/2` 型分界随之从 32 收紧到 28。按规格预判会把分界区间的用例归错分支。判据用被验分支为桩、对照分支已实现的不对称：桩分支路由则输出保持预填的哨兵值 FAIL，已实现分支路由则 PASS，跨分界取几个点即可把边界钉死；白盒产物的 dyn_tiling_key、dyn_block_dim 字段可直接给出实际命中。aclrt 运行时查询在该 CANN 版本查不到核数枚举，是死路。路由还可能依赖第二维条件（如 R 超单个 UB chunk 才触发），照抄设计矩阵的 shape 可能一个都不命中目标分支，预期失败的基线里"意外 PASS"的用例通常是被路由到了已实现分支。

## 验证与边界

- 多余核守卫：Ascend950PR、CANN 9.2.0。修复前 23 个 ST 用例中 4 个大 D 加大 L 用例 507035；加守卫后崩溃全消除，16/23 通过（其余失败与本机制无关）。CANN 9.1.0 复验：修前 plog 报 core_id=42/43/44（blockDim=18），修后报错核号全部小于 18，越界核号异常消失。
- GetBlockNum 对齐：独立复现（CANN 9.2.0）。修后正向冒烟 30/30，对照基线 18 条 FAIL 转 PASS；图模式复测仍 8/8 失败（GEIR 编译层另有问题），网格对齐对图模式必要而不充分。
- "小任务用例因越界恰好落入合法 GM 区而未崩"是分析推断：printf 只证明多余核在执行越界任务，未逐地址验证落点。不要据此认为小规模用例结果正确，它们可能已被越界写破坏。
- per_core 封顶：数字来自 apply_adam_w_quant 在 950 上的实测对照（A3 参考正确）。诊断签名之一是"多种 kernel 生成变体残差位级一致"，用于把怀疑点移出 kernel 体。
- 路由分界 28 是单机一次实测，绑定该机运行时核数；不同机器、版本、容器核隔离下必须重测。GetCoreNumAiv() 的精确值是反推区间（56 到 57），未直接观测。
- 守卫只防越界核号，不防 blockDim 内合法核自身的越界访问；同批 507035 输出里曾两个独立缺陷并存，需分别修复分别验证。

## 来源与关联

- 来源：kernel_getblocknum_not_getblockdim.md（`ops/ascendc/runbooks/compilation/`），支持 kernel 侧核数 API 面与空任务早退写法。
- 来源：507035_unguarded_extra_cores_oob_dispatch.md（`ops/ascendc/runbooks/runtime/`），支持多余核越界的判别、守卫与 GetBlockNum 对齐两条修复路线。
- 来源：ol_174_per_core_block_num_cap_by_block_num.md（`ops/ascendc/optimizations/`），支持 per_core 封顶的诊断签名与修法。
- 来源：tiling_route_threshold_runtime_getcorenumaiv_not_ini.md（`ops/ascendc/runbooks/runtime/`），支持运行时核数与路由分界的判别探针。
- 507035 的整体排查见 [507035 向量核异常排查](err-507035-plog-triage.md)；同码另一成因见 [507035 tiling UB 预算失配](err-507035-tiling-ub-budget.md)。
- 让所有核有活干的分核设计见 [分核与全核利用](../../optimization/tiling-and-dispatch/activate-all-cores-partitioning.md)。
- tiling 参数按运行时求值的原则见 [shape 自适应 tiling 参数](../../optimization/tiling-and-dispatch/shape-adaptive-tiling-parameters.md)。
