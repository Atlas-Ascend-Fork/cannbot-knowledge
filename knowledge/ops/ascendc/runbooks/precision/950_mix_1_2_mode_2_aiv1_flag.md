---
type: "Runbook"
title: "950 MIX 1:2 核对 mode2 与 mode4 的握手"
description: "Ascend 950 的 1C2V mode2 需两条 AIV 回程。按 GQA 全零案例对照 mode4 双发双收与 AIV1 的 flagId 偏移。"
tags: ["task.debugging", "topic.precision", "topic.implementation.synchronization", "topic.programming_model.execution_unit.cube"]
status: stable
sources: []
created_at: "2026-08-18T08:55:35Z"
updated_at: "2026-12-03T08:47:00Z"
platforms: ["950"]
aliases: ["FIA_SYNC_MODE4"]
---

# 950 MIX 1:2 核对 mode2 与 mode4 的握手

## 现象

在 Ascend 950DT_9582 (SocVersion ASCEND950, NpuArch DAV_3510, CANN 9.0.0, bisheng 编译器) 上开发 GQA (Grouped Query Attention) 算子，kernel 路线选 `__mix__(1, 2)`（1 个 AIC + 2 个 AIV，AIV0/AIV1 做 M-split）。AIC 负责 C1 (Q·K^T) 与 C2 (P·V) 两次 Mmad，AIV0/AIV1 负责 V1 (Scale+CausalMask+SoftmaxFlashV2) 与 V2 (Rescale+Accumulate)。AIC 与 AIV 是独立计算单元，必须通过 CrossCore flag 信号交替协调：

```
AIC:  C1 ──SetFlag──→  AIV: V1 ──SetFlag──→  AIC: C2 ──SetFlag──→  AIV: V2
       ↑ WaitFlag              ↑ WaitFlag
```

最初按 A2/A3 经验使用 `CrossCoreSetFlag<mode=2, ...>(flagId)` 做跨核同步。运行后输出全零：`[FAIL] MERE=1.000000e+00` / `[FAIL] MARE=1.000000e+00` / `[INFO] Max absolute error: 8.574219e-01`，失败点 `output=0.000000` vs `golden=0.857422`；generated_project 早期首跑同样全零，Host 侧 `aclrtSynchronizeStream returned: 507015`。归档同时记录了跨核同步、派发和 LoadData 的排查。旧注释提出了 mode2 路由解释，同配置单变量对照缺失。

## 判别方法

### 触发

本次 GQA 在 950 上以 `__mix__(1,2)` 启动，观测到输出全零或 Host 侧 `aclrtSynchronizeStream` 返回 `507015`。看见这些症状时，分别核对参与者、事件和数据路径。

### 探针

1. 固定目标 SDK、核类型和实际加载产物。逐一列出 AIC、AIV0、AIV1 的 Set/Wait 边、mode、flagId 和 pipe，把每条消息的参与者和生产、消费顺序对齐。
2. 对 mode2 的 1C2V，AIC 一次发布给两个 AIV，AIC 的回程 Wait 需要两个 AIV 各 Set。AIV1 无数据任务时仍应参加对应 Wait/Set。仅按有效行裁剪搬运和计算，保留同步点。
3. 对 mode4，AIC 访问 AIV0 时用裸 flagId、访问 AIV1 时用 flagId+16。AIV 侧仍用裸 flagId。mode2 使用它自己的 0–15 编号。
4. 在全部参与者均执行 Wait/Set 的条件下，分别让两个 AIV、仅 AIV0 或仅 AIV1 拥有有效数据。逐 lane 记录 Wait 前、Wait 后、Set 后、是否写了数据。检查 AIC 是否等到该轮两条回程。对照 GQA 最终 mode4 的 AIC 双发双收结构。[CrossCoreSetFlag](../../apis/simd_api/basic_api/sync_control/inter_core_sync/cross_core_set_flag_isasi.md)

### 观测

- 最终 generated_project 源码 `gqa_tiling.h` 留存了排查时的旧机制判断：`mode=2 (兼容 A2/A3) 在 A5 上有 AIV0/AIV1 flagId 偏移差异：AIC SetFlag<2>(8) → 只到 AIV0 (flagId 0-10)，AIV1 永不收到（需 16-26）；AIV1 SetFlag<2>(8) → AIC 在 flagId 16-26 上等待（实际 wait 8 永不触发）`。这段记录保留当时的判断，通用规则以对应 SDK 的 API 合同为准。
- 同源 `gqa_kernel.inc` Process 主循环同步段已切换为 mode=4 + AIC 侧双发/双收（`SetFlag(flagId)` 送 AIV0、`SetFlag(flagId + AIV1_FLAG_OFFSET)` 送 AIV1），AIV 侧用裸 flagId（artifact_verified）。
- MVP 阶段与 generated_project 早期首跑的 `[FAIL] MERE=1.0 / MARE=1.0 / max_abs_err=0.857` 全零、`aclrtSynchronizeStream 507015` 均为 tool_observed 的运行信号。

### 判别

mode2 是 AI Core 内的集合式握手，CANN 开发文档列出 950PR/DT 支持此模式。mode4 提供按 lane 寻址的独立握手。原 GQA 的固定工件记录最终改用 mode4、AIC 双发双收与 AIV1 flag 偏移。原全零还伴随派发和 LoadData 等问题，未隔离同配置 mode2 对照。

## 适用场景

- 工程形态：kernel 直调（ops-direct-invoke），`extern "C" __global__ __mix__(AIC, AIV) void kernel(...)` 直调核函数。
- API 路径：`AscendC::CrossCoreSetFlag<MODE, PIPE>(flagId)` / `AscendC::CrossCoreWaitFlag<MODE, PIPE>(flagId)`（ISASI 跨核同步原语）；配合 `__mix__(1,2)` kernel 类型与 `ASCEND_IS_AIC` / `ASCEND_IS_AIV` 编译期分支宏。
- 验证过的平台与 CANN 版本：Ascend 950DT_9582 / SocVersion ASCEND950 / NpuArch DAV_3510，CANN 9.0.0，bisheng 编译器（`/usr/local/Ascend/cann-9.0.0/bin/bisheng`），构建命令 `--soc=ascend950`。frontmatter `platforms` 严格只填本 trace 内实测的 `950`。
- 适用粒度：本 GQA 实测采用 1C2V。mode2 的集合式握手已在 950DT、CANN 9.1.0 的单轮独立程序中核对。
- 路线优先级：`recommended_fastpath` —— 本例 GQA 最终采用 mode4 + AIV1 flagId+16。其他实现按集合式或独立握手选对应模式。
- 不适用或未验证场景：
  - 对应 API 的 A2/A3 表只列 mode0–2。
  - 单 AIV 配置应按其实际参与者独立核对。
  - mode=4 多核高同步密度下的非确定性行为见 `## 失效边界`，未由本卡解决。

## 验证信号

- operators/gqa MVP 阶段运行输出全零：`[FAIL] MERE=1.000000e+00` / `[FAIL] MARE=1.000000e+00` / `[INFO] Max absolute error: 8.574219e-01`，失败点 `output=0.000000` vs `golden=0.857422`（来源平台：950；证据等级：tool_observed）。该全零为多因混合，没有同配置 mode2 观察隔离具体因素。
- generated_project 早期首跑同样全零（MERE=1.0/MARE=1.0/max_abs_err=0.857），Host 侧 `aclrtSynchronizeStream returned: 507015`（来源平台：950；证据等级：tool_observed）。
- mode=4 + `AIV1_FLAG_OFFSET` 同步结构与 flagId 常量落入最终 generated_project 源码 `gqa_kernel.inc` / `gqa_tiling.h`，机制注释逐字引用 `CrossCoreSetFlag(ISASI).md` 表 2、`2201到3510架构变更.md:60` 与官方示例 `matmul_s4_950/matmul_s4.asc`（来源平台：950；证据等级：artifact_verified）。
- 构建命令固定 `--soc=ascend950`、bisheng 编译器路径、环境检查 0 错误（来源平台：950；证据等级：artifact_verified）。

### mode2 的正常集合式握手

同一 950DT、CANN 9.1.0 可执行文件采用一个 AIC 和两个 AIV，单次发射一轮。AIC 在 FIX 流发布 READY 3，再在 S 流等 RETURN 4；两个 AIV 都在 S 流等 READY，在 MTE3 流发布 RETURN。每个核使用独占记录区。只有数据槽的写入取决于当前 lane 是否有数据，记录及同步点始终执行。

两条 lane 均有工作、仅 lane0、仅 lane1 的三个进程中，数据槽依次读回 [29,42]、[29,预填]、[预填,42]。三次均读到两个 AIV 各自越过 READY Wait 并完成 RETURN Set 的标记，也都读到 AIC 越过 RETURN Wait 的标记。每次 224 个记录字、预填字及守卫与期望一致，三个进程均退出 0。（来源平台：950；证据等级：tool_observed）


## 修复对照

### 空工作 lane 的回程在哪里完成

在 950DT、CANN 9.1.0 中用三个工作掩码分别让两条 AIV 都计算、仅 AIV0 计算、仅 AIV1 计算。在每条 lane 的独立记录区，记录工作函数返回时是否已等 READY 并发 RETURN，还要记录两个动作实际由哪个函数完成。若业务允许空闲 lane 提早结束计算，先明确谁会接手它在本轮配对中的 Wait 和 Set。

下例的函数返回值供诊断收尾使用。实际设备的三版均由工作或收尾路径完成每条 lane 的一对 Wait/Set。

```diff
- if (idleLane) return false;
  completeReadyWaitAndReturnSet(lane);
  return true;
```

只让 AIV0 计算时，提前返回的版本在工作函数出口少了 AIV1 的回程，随后由诊断收尾补发。修复后在工作函数内已经发齐。只让 AIV1 计算时，欠回程的是 AIV0。两条 lane 都有数据时三版均在工作函数内完成。九次运行均退出 0，每次从设备完整核对 224 个字，AIC 等待均完成。该证据验证空闲 lane 的协议义务和实际执行位置。原 9.0 GQA 的全零、507015 及 mode4 修法仍按其现场记录判断。（来源平台：950；证据等级：tool_observed）

## 坏实践

- 在 mode2 里只让有数据的 AIV 参加，或把 mode4 的 +16 编号直接给 mode2。
- 舍弃失败输入或放宽原比较器会抹掉跨版本对照。固定失败输入和原判据，分别复验同步、派发与 LoadData。
- 把 mode=4 迁移到 A2/A3——mode=4 是 950 专属，A2/A3 无 AIV1 独立计数器空间，迁移会引入新的不兼容。

## 预防

- 在 950 `__mix__(1,2)` 中，按实际协议逐轮检查 mode2 的两个参与者或 mode4 的独立通道。
- 在 kernel 入口 `InitSocState()` 后立即 `PipeBarrier<PIPE_ALL>()`，确保所有 pipe 初始化完成再开始 wait。
- 按实际 SDK 及高阶 API 的生效配置记录 `SyncAll`、`Matmul` 等已占用的 flagId，再为本握手选编号。
- 出现 950 双 AIV mix kernel 全零时，先按事件身份和参与者核对同步，再查数据通路。

## 失效边界

- 上述 9.1.0 的三组正常握手支持空工作 lane 仍然参与同步。原 9.0.0 GQA 的全零和 507015 还缺同次 mode2 的逐 lane 到达、发射状态与数据分段读回。

- A2/A3 (910B) 不得使用 mode=4：mode=4 是 950/Ascend 950PR/950DT 专属；A2/A3 无 AIV1 独立计数器空间。A2/A3 上应继续用 mode=2。本卡知识未在 A2/A3 实测，未验证，推断不可迁移到 A2/A3。
- mode=4 多核高同步密度（`usedCoreNum=32` 且 `tasksPerCore × s2N` 较大）下的非确定性精度失败：单 case 单跑通过、全量批跑偶现 MARE 跳变；单核 (`usedCoreNum=1`) 稳定。该非确定性的根因未追到机制层——8-bit 计数器溢出假设被主会话自身撤回，AIV0/AIV1 UB 共享与 GM 竞争被排除，最终推测为 DAV_3510 硬件层 mode=4 多核高密度并发下的未文档化时序行为。本卡不解决该多核非确定性。
- `--npu-arch=dav-c310` 不被 bisheng 支持（报 "NPU arch is not supported"），CMakeLists 用 `dav-3510` 为正确编译参数。此为独立工具链 gotcha，非本卡根因。