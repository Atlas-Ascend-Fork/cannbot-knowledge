---
type: Runbook
title: "DAV_3510 (Ascend 950) 手写同步保留区：TPipe 预置 M_MTE1 {0..2} 致 507015 L0A ECC 与 MIX_AIC_1_2 CrossCore mode=4 {#1, #15} / SyncAll 冲突挂死"
description: "Ascend 950DT (DAV_3510, CANN 9.2.3) AscendC C++ RegBase 算子手写 HardEvent::M_MTE1 或 MIX_AIC_1_2 CrossCore mode=4 同步时，TPipe::Init() 已在 AIC 入口隐式预置 M_MTE1 {0,1,2}，重复预置会双倍累加触发 507015（subErrType 0x4），复用 DataCopy 或 SSBUF/IBSHARE 占用的 flag 会静默挂死；安全区为 M_MTE1 严格 {3..7}。"
tags:
  - task.debugging
  - topic.implementation.synchronization
  - topic.implementation.pipeline
  - topic.programming_model.execution_unit.cube
status: draft
sources: []
created_at: '2026-12-01T01:52:00Z'
updated_at: '2026-12-10T03:51:00Z'
platforms:
  - '950'
aliases:
- SET_FLAG
---

# DAV_3510 (Ascend 950) 手写同步保留区：TPipe 预置 `M_MTE1 {0..2}` 致 `507015` L0A ECC 与 `MIX_AIC_1_2` CrossCore mode=4 `{#1, #15}` / `SyncAll` 冲突挂死

> **来源说明（2026-12-01）**：本卡基于 `Ascend950DT_9582`（`DAV_3510`）、CANN `9.2.3` 实卡排障回执（排障各轮归档提交 `8f5235fed2835c7acef2f00ecd8b290525d5219a`）以及 CANN SDK 头文件 `asc/impl/basic_api/dav_3510/kernel_tpipe_impl_c310.h:97-114` 一手核验整理；因涉及私有实卡原始日志与内部构建树，按治理规范以 `draft` 收录。

## 现象

在 Ascend 950DT（`DAV_3510`，CANN `9.2.3`，`bisheng --npu-arch=dav-3510 -xasc`）上手写 RegBase AscendC C++ 核函数（`KERNEL_TYPE_AIC_ONLY` 或 `KERNEL_TYPE_MIX_AIC_1_2`）并直接使用 `SetFlag/WaitFlag<HardEvent::M_MTE1>` 与 `CrossCoreSetFlag/WaitFlag<4, PIPE_*>` 管理细粒度流水时，编译 0 警告 0 错误，但上板首次执行即出现两类可稳定复现的故障：

1. **硬件异常 `507015`（`errcode: 8` L0A multi-bit ECC，`subErrType: 0x4`）**：核函数实例化 `TPipe pipe;` 后，在循环前手工预置 `SetFlag<HardEvent::M_MTE1>(0)` / `(1)` / `(2)`，首次发射即在 `npuSynchronizeDevice` 报错：
   - `error code is 507015`；
   - `core id is 1, error code = 8 ... errcode:(8) errorStr: A multi-bit ECC error occurs when CUBE reads L0A. See the RAS alarm handling. subErrType: 0x4.`（同时伴随同卡 core 0 `errcode:(0) timeout or trap error`），即便 L0A/L0B 物理偏移与搬运尺寸完全合法且无越界。
2. **静默挂死（无 error code，直至有界超时退出）**：在 `KERNEL_TYPE_MIX_AIC_1_2` 中调用 `GM -> L1` 搬运同时将用户 `CrossCoreSetFlag/WaitFlag<4, PIPE_*>` 分配到 `#1`（AIC 侧对应 `1 + 16 = 17`），或复用 `#15`、或在含 `SyncAll<false>()` 的核中复用 `#11..#14` 时，核函数卡死不返回。

> **与库内相近 `507015` / `TPipe` 故障卡的区分**：
> - `ascend950_bisheng_xasc_et_exec_tpipe_jti_507015` 处理的是 `-c` 抽取未链接 `ET_REL` 导致 `~TPipe()` 跳转表 `JTI0_0 = 0x0` 报 `errcode 259 (scalar instruction abnormal)`；
> - `tpipe_eager_launch_507015_aivec_magic_patch` 处理的是 `ccec` 拆分编译 `AIV_ONLY` 时 CUBE vs AIVEC 加载 magic 不匹配；
> - `catlass_resource_lifetime_l0_conflict` 处理的是函数作用域重复构造两次 `Catlass::Arch::Resource` 破坏事件环境；
> - 本卡针对的是**单个合法 `TPipe` 构造 + 正确链接的 `ET_EXEC` 核函数**中，用户手写 `HardEvent::M_MTE1(0..2)` 直接撞上 `TPipe::Init()` 隐式预置事件，以及 `DAV_3510` `MIX_AIC_1_2` mode-4 跨核保留位冲突。

## 适用场景

- **语言与接口**：AscendC C++ SIMD/RegBase 核函数（`.asc` / `-xasc`），在已实例化 `TPipe` 的 AIC 或 `MIX_AIC_1_2` 核中手写 `SetFlag<HardEvent::M_MTE1>` / `WaitFlag<HardEvent::M_MTE1>` 及 `CrossCoreSetFlag<4, PIPE>` / `CrossCoreWaitFlag<4, PIPE>`。
- **验证平台与版本**：Ascend 950DT（`Ascend950DT_9582`，`DAV_3510`），CANN `9.2.3`（`TPipe::Init()` 源码对照 `asc/impl/basic_api/dav_3510/kernel_tpipe_impl_c310.h:97-114`），`bisheng` `clang version 15.0.5`。
- **头文件安装位置**：上述 `asc/impl/basic_api/dav_3510/kernel_tpipe_impl_c310.h` 是 CANN 安装根下 `<arch>-linux/asc/impl/basic_api/dav_3510/` 的包内相对路径（该层级在本地 `cann-9.1.0-beta.1` 的 `x86_64-linux` 解包树上逐段核对过）；本卡结论对应的是容器内 CANN `9.2.3`/`aarch64`，其安装根绝对路径未另行核验，升级或换架构后按同一相对路径重核 `Init()` 的预置事件数目。
- **适用粒度**：`platform_wide` —— 所有在 `DAV_3510` 上同时实例化 `TPipe` 并手写原始 `M_MTE1` 或 `MIX_AIC_1_2` mode-4 CrossCore flag 编号的核函数。

## 根因

### 1. `TPipe::Init()` 在 AIC 入口隐式分配并预置 `HardEvent::M_MTE1` `{0, 1, 2}`

核查 CANN SDK 头文件 `asc/impl/basic_api/dav_3510/kernel_tpipe_impl_c310.h:97-114`（`TPipe::TPipe()` 构造时无条件调用 `Init()`）：

```cpp
__aicore__ inline void TPipe::Init()
{
    ResetPool();
    // for matmul macro, set flag M_MTE1 at the begining of operator, and also wait flag at the end.
    // matmul macro only use M_MTE1 event id 0 1 currently.
    if ASCEND_IS_AIC {
        auto enQueEvtID = this->AllocEventID<HardEvent::M_MTE1>();
        ASCENDC_ASSERT((enQueEvtID == 0), { KERNEL_LOG(KERNEL_ERROR, "enQueEvtID should be 0"); });
        SetFlag<HardEvent::M_MTE1>(static_cast<event_t>(enQueEvtID));
        enQueEvtID = this->AllocEventID<HardEvent::M_MTE1>();
        ASCENDC_ASSERT((enQueEvtID == 1), { KERNEL_LOG(KERNEL_ERROR, "enQueEvtID should be 1"); });
        SetFlag<HardEvent::M_MTE1>(static_cast<event_t>(enQueEvtID));
        // For load Bias
        enQueEvtID = this->AllocEventID<HardEvent::M_MTE1>();
        ASCENDC_ASSERT((enQueEvtID == 2), { KERNEL_LOG(KERNEL_ERROR, "enQueEvtID should be 2"); });
        SetFlag<HardEvent::M_MTE1>(static_cast<event_t>(enQueEvtID));
    }
```

- 即便核函数完全未调用高阶 `Matmul` 宏，只要实例化了 `TPipe pipe;`，AIC 入口就已经对 `HardEvent::M_MTE1` 的事件 ID `0`、`1`、`2` 各发射了一次 `SetFlag`（并在 `~TPipe()` / `Destroy()` 末尾对它们做 `WaitFlag`）。
- 若用户代码在循环前再次手工执行 `SetFlag<HardEvent::M_MTE1>(0)` / `(1)` / `(2)`，硬件事件计数器被双重累加为 **`2`**（而非期望的 `1`）。
- 随后第一轮 `WaitFlag<HardEvent::M_MTE1>(0..2)` 消费 `1` 后计数器仍剩 `1`，第二轮 `WaitFlag` 不等上一轮 `Mmad` 读完 `L0A/L0B` 就立刻放行 `MTE1 -> L0A/L0B` 覆盖写，直接诱发 Cube 读 `L0A` 时的硬件读写冲突并上报 **`507015` / `errcode:(8) multi-bit ECC when CUBE reads L0A` / `subErrType: 0x4`**。
- 因 `QUE_MAX_EVENT = 8`，避开 `{0, 1, 2}` 后用户可用的 `M_MTE1` 池恰好剩余 **`{3, 4, 5, 6, 7}`**（5 个独立 ID）。

### 2. `MIX_AIC_1_2` mode-4 CrossCore flag 保留区间

在 `DAV_3510` 上，`MIX_AIC_1_2` 的 mode-4 跨核计数器虽提供 0..15（AIV0 对应 AIC `0..15`，AIV1 对应 AIC `16..31`），但并非全部空闲：

| 保留 Flag ID（mode-4，AIV 视角 / AIC AIV1 视角） | 占用方（`DAV_3510`） | 冲突后果 |
|---|---|---|
| `1` / `17` | `DataCopy`（`GM -> L1` 内部实现，见 `inter_core_sync/key_features.md` 表 2） | 即使未用 `MatmulImpl`，只要 AIC 调 `GM -> L1` 搬运即与用户 flag `1` 冲突，致静默挂死或同步提前放行 |
| `15` / `31` | `MIX_AIC_1_2` 运行时 / SSBUF `CVSharedParams` / `Matmul IBSHARE` | 计数器串扰或阻塞无法解除 |
| `12, 13` / `28, 29`（及 mode-0/1/2 `11`） | `SyncAll<false>()`（`__mix__(1, 2)`） | 带 `SyncAll` 核若复用 `11..14` 会与全核屏障冲突挂死 |

## 判别方法

1. **报错码快速分流**：出现 `507015` 且 device error info 为 `errcode:(8) A multi-bit ECC error occurs when CUBE reads L0A` + `subErrType: 0x4`，首先 grep 源码中所有 `HardEvent::M_MTE1` 字面量参数：只要同时存在 `TPipe` 且出现 `M_MTE1(0)` / `(1)` / `(2)`，优先按法则 #1 迁移至 `{3..7}` 验证，不要先按硬件 RAS 坏卡或几何越界排查。
2. **源码核查 CrossCore mode-4 编号**：grep 所有 `CrossCoreSetFlag<4` / `CrossCoreWaitFlag<4` 的 `flagId` 常量表达式：
   - 是否触碰 `1`（或 AIC 侧 `17`）或 `15`（或 `31`）；
   - 若核内同时调用 `SyncAll<false>()`，是否触碰 `11..14`；
   - 若核内实例化了高阶 `Matmul` 对象或 `TSCM`，是否落入 `[0, N+17]` 或 `TSCM` 自 `11` 向下分配区间。

## 解决配方

1. **法则 #1（`M_MTE1` 强制安全区 `{3..7}`）**：
   - 在含 `TPipe` 的 `DAV_3510` AIC / `MIX_AIC_1_2` 核中，所有手写 `SetFlag<HardEvent::M_MTE1>(id)` / `WaitFlag<HardEvent::M_MTE1>(id)` 严格限定 `id ∈ {3, 4, 5, 6, 7}`，并在编译期或主机 tiling 校验器中加 `static_assert` 约束（例如 5 个独立事件分别绑定 `bLo32=3, aP0=4, aP1=5, bHi32=6, aHi32=7`）。
2. **法则 #2（CrossCore mode-4 安全区）**：
   - 无 `SyncAll` 且无 `MatmulImpl`/`TSCM` 的手写 RegBase `MIX_AIC_1_2` 核：用户 mode-4 `flagId` 严格限定在 **`{3..14}`**（AIV1 对应 AIC `flagId + 16`，即 `{19..30}`），明确避开 `{1, 15}`。
   - 若同时调用 `SyncAll<false>()`：用户 mode-4 `flagId` 收窄到 **`{0, 2, 3..10}`**（避开 `1`、`11..14`、`15`）。
   - 同步编号与循环前后 `SetFlag/WaitFlag` 必须 1:1 配平，退出前 drain 全部用户预置事件（保留 `TPipe` 自己的 `{0, 1, 2}` 交由 `~TPipe()` drain）。

## 验证信号

以下均来自 Ascend 950DT（`Ascend950DT_9582` 单卡，CANN `9.2.3`）F21 8K 非因果 MLA Backward（`B=1, H=32, S=8192, Dq=192, Dv=128`）同一测试夹具下的实卡正反对照：

- **反例 1（预置 `M_MTE1(0/1/2)`，DSO `7a2940af…`）**：首次发射即触发 `507015`、`core id is 1, error code = 8`（`A multi-bit ECC error occurs when CUBE reads L0A. subErrType: 0x4`）（来源平台：Ascend 950；证据等级：tool_observed）。
- **正例 1（将用户 `M_MTE1` 移至 `{3..7}`，DSO `136c9eae…`）**：仅改事件 ID 后立刻通过全量 `134,217,728` 元素 FP64 混合容差校验（`matched_ratio = 1.0` on `dQ/dK/dV`），W3R5 耗时 `14,058.62 µs`（来源平台：Ascend 950；证据等级：artifact_verified）。
- **反例 2（在 `MIX_AIC_1_2` + `GM->L1` 中使用 CrossCore mode-4 `#1`，DSO `f8ce4258…`）**：在首次精度调用阶段静默挂死无 error code，直至有界守卫触发清理（来源平台：Ascend 950；证据等级：tool_observed）。
- **正例 2（将 CrossCore mode-4 移出 `#1/#15` 至 `{3..12}`，DSO `b5d68ff5…`）**：立即恢复正常返回并全量通过精度校验（`matched_ratio = 1.0` on `dQ/dK/dV`），W3R5 耗时 `10,908.87 µs`；后续沿同一两法则迭代的版本（`10,523.13 µs`）、同法则下最优 `SyncAll` 配置（`8,947.95 µs / 92.443% MFU`）与 `{3..14}` 且不使用 `SyncAll` 的配置（DSO `363d186f…`，`8,923.01 µs / 92.702% MFU`，`3/3` 逐比特精确，`repeat3_exact=True`，归档提交 `8f5235fed2835c7acef2f00ecd8b290525d5219a`）连续零异常、零挂死（来源平台：Ascend 950；证据等级：artifact_verified）。
- **源码机制锚点**：`asc/impl/basic_api/dav_3510/kernel_tpipe_impl_c310.h:97-114` 确认 `TPipe::Init()` 在 `ASCEND_IS_AIC` 下无条件分配并 `SetFlag<HardEvent::M_MTE1>(0/1/2)`（来源平台：Ascend 950；证据等级：tool_observed）。

## 失效边界

- **平台边界**：本卡仅在 **Ascend 950DT（`DAV_3510`）+ CANN `9.2.3` + `bisheng` 15.0.5** 上通过 SDK 源码核验与实卡对照验证。`A2`/`A3`（`DAV_2201`）无 mode-4 且 `TPipe` 行为不同，**严禁直接套用**。
- **高阶 API 共存边界**：若核内同时实例化高阶 `Matmul` 对象或 `TSCM` 队列，安全区间会进一步收缩（`Matmul` 占用 `[0, N+17]`，`TSCM` 自 `11` 向下占用），本卡 `{3..14}` 仅适用于纯手写 RegBase `Mmad` + `DataCopy` + `Fixpipe` 且无 `MatmulImpl`/`TSCM`/`SyncAll` 的核函数。
- **CANN 版本边界**：`TPipe::Init()` 预置 `M_MTE1 {0..2}` 为 CANN `9.1/9.2.3` `kernel_tpipe_impl_c310.h` 实证行为；未来 CANN 版本若调整预置数目需重核该头文件，但手写池避开 `{0..2}` 仍为保守安全基线。
- **单事件计数上限**：mode-4 硬件计数器存在 15 次累积上限，即便避开保留 ID，单边未配对持续 `CrossCoreSetFlag` 超限仍会溢出或死锁。

## 相关卡片

- [事件 id 预算 QUE_MAX_EVENT=8：每 HardEvent 池、每核，超额不报错直接挂死](que_max_event_budget_exhaustion_hangs.md) —— 覆盖 `AllocEventID` 动态分配超池深 `8` 的**容量上限**挂死；漏掉本卡则即使总用户事件 `<= 5`，手写 `M_MTE1(0..2)` 仍会因与 `TPipe::Init()` 预置碰撞触发 `507015` `errcode 8`。
- [950 mix(1,2) mode=2 漏 AIV1 flag 致全零](../precision/950_mix_1_2_mode_2_aiv1_flag.md) —— 覆盖 `mode=2` vs `mode=4` 的**路由模式**缺陷；漏掉本卡则切换到 `mode=4` 后仍会因碰撞 `#1` / `#15` 保留位挂死。
- [bisheng -xasc 误抽取未链接 ET_REL 致 TPipe 析构 JTI0_0 零地址报错 507015 (errcode 259)](../compilation/ascend950_bisheng_xasc_et_exec_tpipe_jti_507015.md) —— 同样是 `DAV_3510` 含 `TPipe` 的 `507015`，但该卡是未链接 `ET_REL` 导致 `errcode 259` 标量异常，本卡是 `M_MTE1 {0..2}` 碰撞导致 `errcode 8` L0A ECC，二者按 `errcode` 立即分流。

**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`507015 errcode 8 L0A ECC M_MTE1`、`TPipe Init SET_FLAG M_MTE1 0 1 2`、`DAV_3510 HardEvent M_MTE1 reserved`、`MIX_AIC_1_2 CrossCore flag 1 hang`、`CrossCoreSetFlag mode 4 flag 1 15 deadlock`、`DataCopy GM to L1 CrossCore flag 1 conflict`、`Ascend 950 手写 SetFlag M_MTE1 507015`、`Ascend 950 MIX kernel 跨核同步卡死`
