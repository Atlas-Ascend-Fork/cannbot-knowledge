---
type: Runbook
title: "A5 迁移中核对 V220 Cube 装载的分形坐标"
description: "V220 Cube 移植到 Ascend 950 后点积偏到其他列时，按实际 L1 分形布局，用带坐标输入比较旧 3D helper 与 LoadData2DParamsV2，分别检查完整 tile 和尾块。"
tags: [task.debugging, topic.programming_model.execution_unit.cube, topic.implementation.masking, topic.data_movement, topic.memory, topic.compilation]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/build/ol-197-v220-manual-per-fractal-3d-im2col-cube-operand-loa.md
    role: primary
created_at: "2026-08-30T16:00:00Z"
updated_at: "2026-12-03T04:08:11Z"
platforms: [a3, "950"]
aliases: ["OL-197", "LoadData2DParamsV2"]
---

# A5 迁移中核对 V220 Cube 装载的分形坐标

> 原 OKF v1 卡号：**OL-197**。
> 现象分类：build_failure；观测置信度：single_run（单次观测）。
> 触发信号：
> - applies_to: soc=Ascend950PR; cann=9.0.0; op_class=all; mode=port_a3_to_a5; scope=cube-matmul operand load (L1→L0)

### 源码侧触发信号（generated bare-cube，不只是手写 `*_manual.h`）

本卡原有的触发描述以**手写** `*_manual.h` 为主。实测还有一个同机制但源码长相完全不同的家族：
**TileLang/catlass 生成的 bare-cube kernel**。它同样硬编码 DAV_2201 分形布局，但文件名里没有
`manual`，所以按 `*_manual.h` 找不到。

port_a3 worker 从 A3 源码入手时实际会撞到的 token（下列均在一份真实 A3 源里逐条核过）：

| token | 出现位置（实例） |
|---|---|
| `CATLASS_ARCH` / `-DCATLASS_ARCH=2201` | `CMakeLists.txt`（实例 `:85`）、`op_kernel/*_common.h` 的 `#ifndef`/`#define`（实例 `mbt_common.h:19-20`） |
| `CATLASS_DEVICE` | 生成的 kernel 头文件函数修饰（实例 `mbt_gen_kernel.h:43`） |
| `tl::ascend::gemm_v0` | 生成 kernel 的裸 cube 调用点（实例 `mbt_gen_kernel.h:125`） |
| `tl::ascend::copy_gm_to_l1` | 生成 kernel 的 L1 搬运点（实例 `mbt_gen_kernel.h:111`、`:116`） |
| `BACKEND_HYBM` | 编译定义 |
| vendored `tilelang-ascend` / `3rdparty/catlass` include 路径 | `CMakeLists.txt` |

**为什么补这一段（可复核的检索测量，不是推测）**：在 k=14（消费者真实 k）下对本语料索引实测——

- query `CATLASS_ARCH 2201` ⇒ `cube_manual_mmad_crossgen_001` 与 `OL-197` **两张都不在前 14**；
- query `V220 manual per-fractal Mmad silently wrong on A5 arch35` ⇒
  `cube_manual_mmad_crossgen_001` **rank 1**、`OL-197` **rank 6~7**，**两者均在前 10**。
  （名次随语料状态漂移，所以单报一个名次是欠定的：本次测于语料 `7a2c3f31` 为 6；非作者评审在
  `94f788bb` / `122f066c` 各配置下复现为 7，`ol_240` 占据第 6。前 10 这个结论在三个状态下都成立。）

即这两张卡**按症状词可召回、按源码自带的宏 token 不可召回**。而 port_a3 的第一步恰恰是读
`op_host/`/`op_kernel/` 源码，最自然的检索词就是源码里那个显眼的宏。这不是"没人找得到"——本次
移植的 worker 确实用症状词命中了本卡并据此改了设计——而是**最自然的入口会漏**。补 token 只是
让入口对齐，不改本卡任何结论、范围或动作规则。

## 适用场景

- 适用技术与问题域：AscendC 编译/构建问题（现象分类：build_failure）。
- 适用平台：Atlas A3 系列、Ascend 950 系列；本卡为单次观测沉淀（single_run），按卡内声明范围消费。

FA 在 Ascend950PR/CANN 9.0.0 复验。GDN 与后述 950DT 的 GEMM 各按实际构建和物理布局判断。
`verified_on: soc=Ascend950PR; cann=9.0.0`
其他算子的 L1/L0 布局和装载参数需要独立验证。

**Cross-op corroboration (transfer beyond FA)**: GDN `chunk_gated_delta_rule` regbase (A5/V351 arch35, CANN 9.1.T500, 2026-06-16) — the 2D fractal `LoadDataToL0A<MK>` / `LoadDataToL0B<KN>` (`LoadData2DParamsV2`-based) produced correct math at every GDN matmul site (key@key^T, query@key^T, attn@v_beta, and the transpose-A state updates) on A5; 118/122 通过. The tested 2D fractal loads cover the GDN operand layouts in that implementation. Cross-ref OL-224 (the manual-cube tail-K / transpose-A correctness gotchas surfaced by the same GDN cube).

**Principle**. FA 移植保留了原 V220 代码的分形步距假设。受测的逐 M 分形 `LoadData2DParams` 循环和 `LoadData3DParamsV2` helper 在目标 L1→L0 装载中错配坐标。全 1 或单点 one-hot 仍可能通过，用带符号的多坐标输入可以看到错列。以实际构建的 SoC、`--npu-arch`、生成的编译宏和目标 SDK 的重载为准。

**A5 fix**. 原 FA 移植按其 L1/L0 布局，用单次 2D `LoadData2DParamsV2` 装载替换受影响的 A、B helper，并检查同布局的尾块调用。下面是该布局的参数关系。
```cpp
LoadData2DParamsV2 p;
p.mStartPosition = 0; p.kStartPosition = 0;
p.mStep   = ceil(M/16);          // all M-fractals encoded in ONE call
p.kStep   = GetBlockNum<T>(K);   // fp16: ceil(K/16)
p.srcStride = p.mStep;  p.dstStride = p.mStep;
p.ifTranspose = /* A-operand: isLeftTranspose; B-operand: !isRightTranspose */;
LoadData(l0, l1[off], p);        // single call
```
**Load-bearing non-obvious bit — the B-operand NEGATES**: `A-operand ifTranspose = isLeftTranspose` (direct); `B-operand ifTranspose = !isRightTranspose`. For the same FA operand layout, a mathematically non-transposed B (`isRightTranspose=false`) uses LoadData `ifTranspose=TRUE` to arrange its Zn L0B fragment. A hand-roll easily misses this — it was specifically the MM2 (PV) fix that took attn FAIL→8/8.

**Coverage caveat (test-shape trap)**: check each affected operand-load site that uses the same layout, including `kRemain>0` / `D%BASE_K≠0` tail paths. Shapes with `D%BASE_K==0` (e.g. D=128, BASE_K=128) leave the tail branch dormant and MASK the residual bug. Test a `D%BASE_K≠0` shape to exercise tail loads. (Caught by main's #253 merge-audit: main-path 6× converted, tail Q-load still V1 i-loop, dormant at D=128.)

**950DT A 侧坐标对照。** 固定输入矩阵、A/B 的 GM→L1 物理布局以及 Fixpipe 参数。用在 M 和 K 各轴独立变化的带符号编码，记录 `A[m,k]`、期望的输出坐标和首次错列。用同一构建只把 A 侧旧 3D helper 换成目标 SDK 的 `LoadData2DParamsV2`。记录 `mStep/kStep/srcStride/dstStride/ifTranspose` 及实际 L1 行距，至少覆盖一个完整 tile、一个 M 或 K 尾块。若 CO1 不可直接读取，使用保持输出布局的 Fixpipe→GM 快照与 CPU 点积预期比较。仅换 A 路径后仍错时，继续查实际 L1 stride、Fixpipe 和 AIV 派发。

这条诊断适用于移植中所保留的 V220 线性或分形假设。符合目标 SDK 对输入布局和参数要求的 LoadData 3D im2col 仍有独立适用场景。

### 用输出列还原 A 的行列坐标

在 Ascend950DT、CANN 9.1.0，固定带符号的 A 和逐列选取一个坐标的 B。A、B 的 GM→L1 搬运、B 的后续装载、FP32 累加和写回参数均相同。为同一进程输入分别构建下面两种选择，先用 2D 跑出参考，再切至 3D，最后从改动版本恢复并重建。

```diff
-constexpr bool use3D = true;
+constexpr bool use3D = false;
```

在此程序中，false 选择 A1→A2 的二维矩阵装载，true 选择历史实现的 1×1 三维图像装载参数。完整 32×32 输出的错值数是 0 → 656 → 0；19×32 尾行是 0 → 240 → 0；单分形对照三次都正确。前两组首个错误 C[1,0] 均应取 A[1,3] 的 −36，却读成 A[0,19] 的 −20。逐列定位可以区分 A 面板次序错误和 B 的列重排。此结论只覆盖本例的 A 面板表示。合法的 im2col 图像装载仍按它本身的输入布局验证。（来源平台：950；证据等级：tool_observed）

**Evidence**: FA `flash_attention_score` port_a3_to_a5 on A5/Ascend950PR (2026-05-29). MM1 QK^T (Q-operand V1 per-fractal i-loop → 2D-V2): `sm_max`/`sm_sum` 8/8 (pre-fix FAIL). MM2 PV (P+V 3D-im2col → 2D-V2, incl. B `ifTranspose=!isRightTranspose`): `attn` 8/8, max_abs=2.4e-4 (pre-fix 0/8 garbage, ~470000×). DS source-derive (direct arch35 CANN read, port_a3-authorized) × independent prototype A5 dump-harness + pass_a, **3 cycles after 4 refuted hypotheses** (rounding / block-permutation / operand-row-offset / i-loop-alone), zero wrong-fix shipped. Complete canonical base = independent prototype `d81db863` (main+tail, all sites 2D-V2); the tail-path conversion independently re-validated the same fix on the `D%BASE_K≠0` path (generality corroboration).

历史整算子对照同时更改了装载、派发和尾块步距，无法将结果单独归因于 A 侧装载；逐阶段的原始坐标输出仍待补。

**Provenance (REFERENCE — folds under the membase-A5-invalid OL, task#5; do not duplicate here)**: cv-agent is an A3/CPU-truth-verified reference, **NOT A5-verified** (F10.A.1: A3 16/16; cv-agent-on-A5 blocked on #53, never ran; membase/V220 tier). Its A3 operand layout assumptions need revalidation when porting these helper calls to A5.

**Cross-ref / dedup (Mode-2, main 2026-05-29)**: (1) **Resolves PR #250** (the "A5 MM1 QK^T cube membase-invalid — fractal addressing, fix-semantics pending #250" scaffold) — OL-197 IS those pending fix-semantics; PR #250 closed superseded-by-OL-197 (its scaffold candidate not promoted — OL-197 is the canonical entry). (2) Validated resolution of the **superseded `LoadData2DParams ifTranspose=true` candidate** (`patterns/unverified/candidates.md` ~L1127 — the historical compile-clean-but-wrong signal that masked this bug). (3) **Complementary** to `CAND-V220-V351-FA-DIFF-1` (V220 monolithic-class vs V351 per-engine block-types — orthogonal *structural* axis; cross-link, NOT merged into this load-form OL) and the `qk_load_form` decision (`fa_class/cv_reference_concrete_params.md`). (4) Companion: **PB-43** (the membase-A5-invalid PHENOMENON — the symptom + detection-trap "build-success ≠ A5-validation"; this OL is the concrete load-form FIX that PB-43 points to). Source-derived from arch35 `LoadDataToL0A`/`LoadDataToL0B` (matmul.h L101-152 / L218-269). Origin draft: DS `2565d7f1`.

**Other instances (predicted)**: any port_a3_to_a5 cube-heavy op lifting V220 manual fractal-loads (BMM / grouped-matmul / other attention variants); independent prototype GQA (cv-agent-derived) IF A5-ported (separate localization per FA-A5≠GQA-A910 guardrail).

## 验证信号

这里比较了固定 A、B 面板与写回参数时，实际设备返回的坐标标签。

- 只切换 A 侧的二维和三维装载，完整块和尾行的错值数分别为 0→656→0、0→240→0。单分形对照三版均正确，九次进程均退出 0。（来源平台：Ascend950DT，CANN 9.1.0；证据等级：tool_observed）

<!-- 迁移自 porter OPERATIONAL_KNOWLEDGE.md OL-197（category=none，convert_ol_to_okf.py --faithful-fallback，B2 整档忠实搬运）。confidence/severity/reproduce_count 未升格。 -->
