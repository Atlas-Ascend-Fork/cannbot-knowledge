---
title: 310P MatmulImpl 三条使用约束：未 Init 挂死、transB=0 输出全错、多次 IterateAll 竞态
summary: 310P 上 MatmulImpl 有三条实测约束：成员未执行 Init 会在 kernel 退出路径挂死；transB=0 的 GM 非转置 B 路径在 N 跨 tile 时整表输出错误；同一实例每核多次 IterateAll 且换 A 指针复用 workspace 会产生系统性错误与跨运行非确定，PipeBarrier 无法消除。
use_when:
  - torch.npu.synchronize 挂死 exit 124，plog 无 aicore 错误，设备跑 trivial 算子正常
  - 同一份权重只切 transB 路径：transB=1 全过，transB=0 matched=0 整表全错
  - 无 mask 用例全错、带 mask 用例反而通过，误差是信号级而非 1 ulp
  - 失败集随运行漂移、单例复跑通过，PipeBarrier 与 at::zeros 都不能消除
platforms: [310p]
exec_model: [cube]
scope: [kernel, host]
tags: [domain/compute-cube, symptom/hang, symptom/wrong-result, symptom/nondeterministic, mechanism/buffer-reuse, mechanism/platform-capability, technique/ab-compare, technique/probe, api/MatmulImpl, api/IterateAll, api/SetTensorB, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/matmulimpl_member_must_be_initialized.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/matmulimpl_transb0_pretransposed_b_failure.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/matmulimpl_multi_iterateall_per_core_systematic_error.md
---

# 310P MatmulImpl 三条使用约束：未 Init 挂死、transB=0 输出全错、多次 IterateAll 竞态

## 适用条件

- kernel 直调里使用 `MatmulImpl<...>`（GM ND 操作数）的算子，覆盖对象生命周期、B 转置路径与 IterateAll 调度三类问题。
- 全部结论在 Ascend310P3（dav-m200）、CANN 9.0.0 上实测，来自三个独立的算子实验（HaloAttention 探针、OutlookAttention、FusedInferAttentionScore）。其他 SoC 与 CANN 版本未验证，机制推断不外推。
- 不覆盖高阶 `Matmul` API 加 REGIST_MATMUL_OBJ 的路线（契约另卡），不覆盖 bf16 操作数被按 fp16 误读的 dtype 问题。

## 要点

**先按故障指纹分流。**

| 观测 | 结论 |
| --- | --- |
| 流同步挂死 exit 124，plog 无任何 aicore timeout/exception，设备仍健康 | 某个 MatmulImpl 成员未 Init，挂在退出路径 |
| 整表全错（matched=0），换回 transB=1 同权重全过 | transB=0 的 GM 非转置 B 路径不可用 |
| N 不超过 tile 宽时对、N 跨多个 tile 时错，信号级误差 | 同上，NN 路径与固定 tiling 不自洽 |
| 失败集随运行漂移、单例复跑通过、坏的是整行 | 每核多次 IterateAll 的 workspace 复用竞态 |

**约束一：每个 MatmulImpl 成员都必须 Init。** MatmulImpl 构造后并不完好，需要 `Init(&tiling, pipe)` 加 `SetLocalWorkspace`。Init 之前的提前 return 会让成员带着未初始化状态进入 kernel 退出路径，设备侧挂起：实测只分配 buffer 不 Init、做 tiling 拷贝回读但不 Init 两个分支都挂死在 `torch.npu.synchronize()`（exit 124），完整 Init 分支正常；挂死时 plog 无 aicore 错误，设备还能跑 trivial 算子。判别上不要往 tiling 数值或设备损坏方向查。规则：条件分支只能跳过 `IterateAll`，不能跳过 `Init`；kernel 有多个 MatmulImpl 成员时每个都要 Init，即使本 shape 用不到（实测两个对象都 Init 后共存正常）。review 检查 `grep MatmulImpl` 与 `.Init(` 数量一致。

**约束二：GM 非转置 B（transB=0）路径在 N 跨 tile 时整表错。** 两个独立实例。其一，权重 host 预转置成 [K,N] 后用 `MatmulType<GM, ND, half, false>` 加 `SetTensorB(wGM_[0], false)`，stress 整表全错（matched=0.0000）；同一份预转置权重、同一 gather，只切回 transB=1 即 4/4 通过，排除布局与数据问题。其二，GM-fed NN 形式（B 为原生 [K,N]）在固定 `SetFixSplit(64,64,64)` tiling 下：合成 GEMM 探针对拍 torch.bmm，NT 全对（maxdiff 1e-05 量级），NN 只在 N 不超过 64 时对，N=200 时 maxdiff 6.49e+01、N=96 时 5.15e+01。修 B 列偏移（`n0` 而非 `n0*bPitch`）、确认 `SetTensorB` 第二参传 false、`SetOrgShape` 用真实 N 作行距，都修不好，说明是库级限制；机制候选是 ND2NZ 按 tiling orgN 计算 B 行 stride 而 per-tile 指针只加 n0 列偏移，未追到库源码。

处置：交付路径用 NT 形式。数学等价改写 `out = probs · V = probs · (V^T)^T`，把 V 在 host 侧转置成 [d, s2]（一次 transpose+contiguous），A 与输出保持原布局，复用已验证的 transB=1 通路；实测该 case 总耗时降到改造前约 0.66 倍，20 例 geomean 提升约 16%，精度 50/50。若必须 NN，把 N 限制在 tile 内或大 N 分块多次 launch。预防：任何预转置省 ND2NZ 的想法先在独立最小 GEMM 上用 identity 权重逐位验证再接入；`MatmulType`、host `SetBType`、`SetTensorB(isTrans)` 三处必须成对一致。"无 mask 全错、带 mask 反而通过"是 B 布局错误的指纹，带 mask 用例走 uniform mean 路径没有真正跑 GEMM，不能当正确性证据。

**约束三：每核多次 IterateAll 换 A 指针复用 workspace 会竞态。** 单次 launch 内让每个核 grid-stride 循环多个 M-tile、每次 `IterateAll` 换 `xGM_[m0*K]`，叠加把 tiling 从 64x64 加宽到 bm/bn=128：13 个 case 中 9 例系统性错误（matched 0.2 到 0.98，viol 到 98 万）；只回退调度组合的对照变体在同一批 case 恢复。更细的定位显示这是 workspace 复用竞态：MatmulImpl 内部有一块 ND2NZ 与 K 链用的 workspace（`SetLocalWorkspace` 绑定），下一次 IterateAll 可能在上一轮转换未完成时复用同一块，部分行读到半成品。证据链：逐段对拍找到第一个非确定阶段（vProj，max 2.789、nz 640）；`IterateAll` 后加 `PipeBarrier<PIPE_ALL>` 仍有 nz 640；输出改 `at::zeros` 仍有 nz 768，说明写入了错误值而非留洞；改为 host 侧按 128 行切片、每次 launch 只做一次 IterateAll 后 run 间差异归零。注意 host 切片是拿 launch 换正确性（实测 153 次单核 launch 占单轮总耗时约 64%），是正确性兜底而非性能解。

**该约束有成立的条件，不能一刀切。** 另一算子的任务表方案同样单 launch 内每核多次 IterateAll 并复用同一实例，但保持固定 64 tile、`SetOrgShape` 用全 shape、子块只切 mr/nt，全量 50/50（1 例 1 到 2 ulp）。被判不可用的组合是"加宽 tiling + per-tile 换 A 指针 + 复用 workspace"，两个变量未做单变量隔离。复用结论前先在目标 kernel 上做同样的 A/B；跨 case 竞态必须用全量加重复运行验证，失败集漂移加单例通过是竞态指纹。切片行数需 16 对齐（实测 mt=285 非 16 倍数时 cube 的 M 粒度越界写，改 128 后正常）。

## 验证与边界

- 约束一：310P、CANN 9.0.0。dbg 分阶段探针（4/5 挂、3 正常）单变量锁定 Init 缺失；挂死发生在退出路径的哪个等待点（MatmulImpl 析构、TPipe 析构或退出屏障）未追到指令级。"只 Init 多个成员中的一个"是否与完全不 Init 同行为未验证。
- 约束二：310P、CANN 9.0.0。transB=0 失败的机制候选未证实；该路径在非 310P 平台可能可用，本卡不否定 API 本身，只记录本平台本实现的失败。NT 路径的合成 GEMM 与 torch.bmm maxdiff=0（多组 M/N/K）。NT 要求 B 可表示为 [N,K] 行主序。
- 约束三：310P、CANN 9.0.0。加宽 tiling 与多次 IterateAll 两因素未单独隔离，禁用判定针对组合；最终全量 47/50，残余一例仍有间歇性 4096 元素差异且来源未定位，不能宣称该算子完全确定。竞态修复后单 launch 多核是否可行未验证。
- 性能数字（0.66 倍、16% geomean）来自单次采样；msprof 逐 kernel 聚合用于定位 launch 地板。

## 来源与关联

- 来源：matmulimpl_member_must_be_initialized.md（`ops/ascendc/runbooks/runtime/`），支持未 Init 挂死的现象、判别与 Init 规则。
- 来源：matmulimpl_transb0_pretransposed_b_failure.md（`ops/ascendc/runbooks/runtime/`），支持 transB=0 两个实例、探针矩阵与 NT 改写。
- 来源：matmulimpl_multi_iterateall_per_core_systematic_error.md（`ops/ascendc/runbooks/performance/`），支持 IterateAll 竞态的指纹、消融与 host 切片兜底。
- host 侧 MatmulApiTiling 的配套约束见 [MatmulApiTiling host 配方坑](../host-and-tiling/err-507015-matmulapitiling-host.md)。
- MatmulImpl 固定开销与调优旋钮见 [MatmulImpl 开销与旋钮](../../optimization/compute-efficiency/matmulimpl-overhead-tuning-knobs.md)。
- 竞态指纹与确定性度量口径见 [确定性与位级等价的度量](../../precision/verification/determinism-bitwise-equivalence.md)。
