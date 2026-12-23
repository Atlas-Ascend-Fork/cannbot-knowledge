---
type: "Runbook"
title: "MatmulApiTiling 选 baseK=128，压 K 到 64"
description: "310P 上 MatmulApiTiling 对深 K 配置实测选 baseK=128（E4 要求≠128），须在 tiling 生成处无条件打印取证；规避路线是把送进 tiling 的 K 压到 64，代价是 fire 数大幅上升。"
tags: [task.debugging, topic.tiling, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---
# MatmulApiTiling 选 baseK=128，压 K 到 64

## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上做一个 raw-launch 的 quant-matmul-reduce-sum 算子。host 用 `matmul_tiling::MatmulApiTiling` 生成 `TCubeTiling`，为了取证，在 tiling 生成处加了无条件打印。首次构建后加载 DSO（仅 schema/smoke 级，不跑精度），stdout 打出：

```text
[qmrs-mm-tiling] l1Size=1048576 staticL1=589824 matmulL1=458752 baseM=128 baseN=64 baseK=128 singleCoreM=128 singleCoreN=64 singleCoreK=1536 depthA1=12 depthB1=12 stepM=1 stepN=1 usedCoreNum=1
[qmrs-mm-tiling] E4 baseK=128 -> fire K cap 64 (KDA precedent; fire count rises, recorded)
[qmrs] B=1 M=32 N=256 K=2048 K16=2048 N64=256 items=4(mT=1 nG=4 nPG=1) cores=4 path=deepK kCap=64
npu.quant_matmul_reduce_sum_310p
callable True
```

`baseK=128` 踩了平台的 E4（fixpipe NZ 输出缺陷要求 KTILE≠128）。而源码里写的 K 是 2048（不是 128）——**tiling 库自己选了 128**，与源码常量无关。

## 适用场景

- 工程形态：torch-extension raw-launch 或 aclnn 工程的 host tiling；kernel 用 `matmul::Matmul` / `REGIST_MATMUL_OBJ` 高阶接口。
- API 路径：`matmul_tiling::MatmulApiTiling`、`TCubeTiling.baseK/baseM/baseN`、`GetTiling`。
- 验证过的平台与 CANN 版本：Ascend310P3（注册平台 `310p`）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（tiling 库行为是平台级）。
- 路线优先级：`safety_fallback`（正确性必须优先；“压 K 到 64”是规避路线，本 trace 只观测到 host 选择了 `kCap=64` 路径，规避后的 tiling 读数**未上板复核**，见失效边界）。
- 明确不适用 / 未验证场景：不适用于非 cube（纯 vector）算子；不适用于已经显式给定 `baseK` 且平台未命中 E4 的配置。

## 判别方法

1. **不要只看源码里的 K 常量**。在 host 的 tiling 生成处**无条件打印** `baseM/baseN/baseK/singleCore*/depthA1/depthB1/step*/usedCoreNum`，每次进程首次建 tiling 打一行。
2. 构建后加载 DSO，做一次最小 smoke 调用（不跑精度），确认日志行出现。
3. 若 `baseK == 128` 且平台 errata 要求 KTILE≠128，直接进入规避：把**送进 tiling 的 K** 压到 64（不是改输出字段），并同步 kernel 的 K 循环步长与 padding。
4. **算清代价再改**：把 K 压到 64 后，

```text
fire 数倍数 = ceil(K / 64) / ceil(K / 1536)
K=2048  : 32 / 2   = 16
K=4096  : 64 / 3   ≈ 21.3
K=11008 : 172 / 8  = 21.5
```

   （1536 是实测的 `singleCoreK`；分母按 tiling 实际值取，不要硬编码。）

## 原始观测与解释

- `baseK=128` + `singleCoreK=1536`：库把一次 fire 的 K 维做成 1536，但 L0 的 KTILE 仍是 128——于是“每个 fire 内部再切 128”，而 E4 要求 KTILE≠128。
- 日志第二行说明规避已生效：host 把送进 tiling 的 K 上限压到 64（`kCap=64`），kernel 的 `path=deepK` 也显示 `kCap=64`。这是 host 代码路径的实测日志，不等于“重跑后 tiling 的 `baseK` 字段已按预期改变”（后者未在本 trace 取证）。

## 解决配方

**before（直接依赖 tiling 库的自动选择）**

```cpp
// host: 直接把 K 原值送进 MatmulApiTiling
matmul_tiling::MatmulApiTiling tiling(platform);
tiling.SetShape(M, N, K);
tiling.GetTiling(td);
```

**after（把 K 压到 64 再送 tiling，并无条件打印取证）**

```cpp
// 1) 无条件打印，进程首次建 tiling 时输出一行
printf("[qmrs-mm-tiling] l1Size=%u staticL1=%u matmulL1=%u baseM=%u baseN=%u baseK=%u "
       "singleCoreM=%u singleCoreN=%u singleCoreK=%u depthA1=%u depthB1=%u "
       "stepM=%u stepN=%u usedCoreNum=%u\n",
       l1Size, staticL1, matmulL1, td.baseM, td.baseN, td.baseK,
       td.singleCoreM, td.singleCoreN, td.singleCoreK, td.depthA1, td.depthB1,
       td.stepM, td.stepN, td.usedCoreNum);

// 2) E4：baseK==128 时把"送进 tiling 的 K"压到 64（不是改 baseK 字段）
const int64_t kCap = (td.baseK == 128) ? 64 : td.singleCoreK;
// 之后按 kCap 逐步推进 K，kernel 侧每步只算 kCap 长
```

（不同工程的 API 细节不同；关键点是**改输入 K，不是改输出字段**，并且要同步 kernel 的 K 循环步长与 padding。）

**代价**：fire 数按上面的公式增长（K=2048 ×16，K=11008 ×21.5）；深 K 场景的 GEMM 会变成 fire 数主导。需要优化时只能在不改回 baseK=128 的前提下做（例如减少每次 fire 的固定成本、合并 launch），不能改回 128。

## 设计决策

- 正确性优先：E4 是 fixpipe 的 NZ 输出缺陷，命中后输出可能错但不报错；先用规避保证正确，再谈性能。
- 选择“压 K”而不是“手动构造 TCubeTiling 把 baseK 写死”：后者绕过 tiling 库的内部约束（L1/L0 队列深度、`depthA1/B1`、`stepKa/Kb`），风险高于收益；本 trace 只在探针里手工设过 `baseK=256` 的实验 tiling，未进产品路径。
- 选择“无条件打印”而不是 debug 开关：tiling 只在首次建时算一次，打印成本可忽略；有日志才能在每次构建后确认有没有回归到 128。
- `safety_fallback`：这条路线是“为了正确性接受大幅性能代价”；成对代价见上（fire 数 ×16–×21.5，参照未压 K 的 tiling）。

## 系统信息

- 平台：Ascend310P3（dav-m200 / NpuArch=2002），CANN 9.0.0。
- 构建：项目 CMake（`SOC_VERSION=Ascend310P3`、`ASCEND_CANN_PACKAGE_PATH=/usr/local/Ascend/cann-9.0.0`、Release），`make -j8` exit 0。
- 相关文件：host tiling 构造处（`BuildMmTiling` 一类函数）、`kernel` 的 GEMM launch 入口、`tx_kernel/DEBUG_STATE.md`；取证命令是“加载 DSO + 一次 smoke 调用”。

## 完整代码

“解决配方”中的 before/after 即完整改动单元（host 函数级）；日志行是逐字输出。本 trace 未包含被修改文件的完整函数文本，故不在此内联整文件（避免凭叙述重写）。

## 性能影响

成对相对代价（参照路线 = 未压 K、让 tiling 维持 baseK=128 的版本；来源平台 310p；证据等级：按 fire 数换算的机制量，不是实测加速比）：fire 数 ×16（K=2048）到 ×21.5（K=11008）。

## 预防

- 310P cube 类算子定 tiling 后，**必须**用探针/日志实际打印 `baseM/baseN/baseK`，不能只看源码里的 K 常量。
- 验证 `baseK != 128` 之后才进入精度阶段；每次构建都复查该日志行。
- 把“K 压到 64”写进 tiling 的输入，并同步 kernel 的 K 循环与 padding。
- 记录 fire 数倍数，提前把性能预期调低；不要在看到深 K 低性能时先怀疑带宽/算力。
- 规避改动后重新打印一次 tiling 字段，确认 `baseK` 的实际读数（本 trace 未做，见失效边界）。

## 验证信号

问题与验证来源：quant-matmul-reduce-sum 的 raw-launch 构建后，用“加载 DSO + smoke 调用”取证 host tiling 的实际选择；同一日志还显示规避路径已生效。

- `[qmrs-mm-tiling] ... baseM=128 baseN=64 baseK=128 singleCoreM=128 singleCoreN=64 singleCoreK=1536 ...`（来源平台：310p；证据等级：tool_observed）。
- `[qmrs-mm-tiling] E4 baseK=128 -> fire K cap 64 (KDA precedent; fire count rises, recorded)`（来源平台：310p；证据等级：tool_observed）。
- `[qmrs] ... path=deepK kCap=64` 与 `npu.quant_matmul_reduce_sum_310p / callable True`（来源平台：310p；证据等级：tool_observed）。
- 日志同时给出 K 与 `singleCoreK=1536`；按 `ceil(K/64)/ceil(K/1536)` 换算 fire 数倍数为 K=2048→16、K=11008→21.5（来源平台：310p；证据等级：tool_observed——两个输入值均取自该日志行）。

## 失效边界

- 只在 310P/CANN 9.0.0 上实测；其他代际的 tiling 选择不同，**不得直接沿用“K 压 64”**。
- **`SetFixSplit` 能否改变 baseK 未在本 trace 上板复核**（`agent_reported`）：子 agent 的探针表报告对本配置调用 `SetFixSplit(-1,-1,64)` 返回 0、复读仍是 `baseK=128`；本 trace 主会话未复现该实验，不要把它当已证结论。
- **压 K 到 64 后的 `baseK=64` 读数未上板复核**（`agent_reported`）：子 agent 的探针表报告在同类 GEMM 上压 K 后 `baseK` 变为 64；本 trace 主 trace 无对应 tool_result，发布前需补一次“压 K 后重新打印 baseK”的取证。
- 因而“压 K 到 64”这条规避路线的实际生效性在本 trace 中**未上板复核**；它只是基于机制推导的 `safety_fallback`，不是已验证配方。
- 未决项（优先）：在主 trace 补一次“压 K 后重新打印 baseK”的 tool 级证据，确认规避在目标工程上确实生效。
- 未决项：深 K 低性能的替代路线（减少 fire 固定成本、合并 launch、raw Mmad + 手动 L0C 累积）未评估。

## 坏实践

- 只看源码 K 常量就认为 baseK 不会是 128。
- 手工构造 `TCubeTiling` 把 `baseK` 写死，绕过库的队列深度/step 约束。
- 命中 E4 后仍把深 K 低性能归因于带宽或算力。
- 把子 agent 报告的“规避后 tiling 字段已改变”当作已验证事实写进交付结论；没有主 trace 的 tool 输出时，规避路线只能算待复核。

## 误诊

- 误诊（agent_reported）：一开始以为“源码 K=2048，baseK 自然是 1536/2048”，日志证明库独立选择了 128。
