---
type: Runbook
title: "Ascend 950 GQA 门控零除法错位、S/dP 早释胜单 VF 融合与死代码事件号错位排障"
description: "基于 Ascend 950（dav-c310 / arch35）32 核 msopprof、对称 ABBA 与字节级 ELF 对照实测，给出四项准则：用移位掩码替代 AIC 64 位整除取模（AIC_DIV 降级、aic_scalar 下降）并把互质 dQ 错位门控于 tG > 1U；单 __simd_vf__ 融合虽压 aiv_vec 与 aiv_scalar 但丢失 Mode-4 半槽早释重叠而端到端更慢；bisheng 在内联函数含 early return 之后不可达的重复 SetCrossCore 时会扰动 DCE 前 TPipe 事件号分配导致 MTE3_V 死锁，须用预处理宏分支替代运行时提前返回。"
tags:
  - task.optimization
  - topic.performance.analysis
  - topic.implementation.pipeline
  - topic.programming_model.execution_model.simd
  - topic.memory
status: draft
sources: []
created_at: "2026-11-27T18:05:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- "0x21600B"
---

# Ascend 950 GQA 门控零除法错位、S/dP 早释胜单 VF 融合与死代码事件号错位排障

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`，`32` AIC + `64` AIV 子核独占，`1650 MHz`）、CANN 9.2；实测覆盖 MXFP8 `FlashAttentionGrad`（`D = 128`，`1×16×32768×128` 因果 MHA、`1×5×32760×128` 非因果 MHA、`1×16×4096×128` 因果 MHA 及 `1×8/2×4096×128` GQA）。
>
> **来源说明（2026-11-27）**：`dav_c310` 精确操作码反汇编、字节级 ELF 段差分、4 场景 `P256 > 464.0f` 对抗有限性门禁、`float64` 全量归约 + `64` 行多头 `CPU FP64` 对照、`80-Hot` 纯核 / `40-Hot` `SBH` 对称 `ABBA` 与 32 核 `msopprof` 均来自物理卡独占实测；按治理规范以 `draft` 收录。

## 适用场景

1. **统一 `1:1` MHA 与多对一 GQA 的全局原子写回布局**：消除固定开启互质错位步距在 `tG == 1` 上带来的工作区跨度膨胀与 AIC 64 位整数除法开销，用单一内核同时取得 MHA 与 GQA 最优吞吐。
2. **权衡“跨两个 `__simd_vf__` 提前释放跨核半槽信用”与“合并为单次 `__simd_vf__` 消除调用/栅栏开销”**：当两个相邻矢量微核之间既有 UB 读写依赖又有 `AIC <-> AIV` 半槽早释机会时，定量判断单核融合与跨核重叠的净胜负，以及 `Phase 0` 预计算行标量的序列长度/头数拐点。
3. **排查 `AIC` 与 `SIMD_VF` 机器码逐字节相同却在 `AIV` 侧必现硬件同步挂死，或反汇编误报寄存器溢出**：定位 `bisheng` 内联控制流死代码对 `TPipe` 事件号分配的隐式扰动、`__simd_vf__` 标量入参上限，以及 `SIMD:VSSTB` 与 `SIMD:VSST` 的精确区分。

## 一、`tG > 1U` 门控 + 零除法移位寻址：统一 MHA 与 GQA 性能前沿

无条件启用 `0x21600 B`（`34,176` float = `267 × 512 B`，按 `512 B` 扇区计每 `qp` 走 `267` 个扇区，而 `gcd(267, 32) == 1`，`32` 为 L2 切片数）`dqAccGlobal` 互质步距存在两项隐性成本：
1. 在 `1:1` MHA（`tG = N_q / N_{kv} == 1`）下，不同核负责不同 `(b, n_{kv}, k2)` 块，本身不存在多查询头汇聚同一 KV 头的剧烈 L2 切片锁步，但 `0x21600 B` 步距使 Phase 0 清零与 Phase 2 `FP32 -> BF16` 扫写跨度增加 `+4.3%`。
2. 若 AIC 侧直接复用 Phase 0/2 的通用 64 行块辅助函数（含 `blk64 / blocks64PerHead` 与 `%`），每轮 `qpStep` 会额外发射 **`2` 条 64 位整数除法/取模指令**（`AIC SCALAR_DIV_REM` 由 `12` 增至 `14`），使 `32K` 因果与 `32760` 非因果的 `aic_scalar_time` 分别膨胀 `+125.6 us` 与 `+78.1 us`。
   ⚠️ **口径**：这是**单因子**读数——基线为同一内核仅把 `S2DqQpOff` 换成通用 64 行块辅助函数，其余配置不变；指标是 `aic_scalar_time`，**不是**总 kernel 或 SBH 端到端时间。

**统一解法**：仅当 `tG > 1U`（GQA）时开启 `useDqSwizzle` 与 `132 KiB` `myDk1Acc` 奇页错位；同时在 AIC 主循环中直接使用已知 `(bn, qBlk)` 的**零除法移位掩码偏移函数**：

```cpp
// AIC 主循环已知 (bn, qBlk)，用移位与按位与替代 64 位 '/' 和 '%'（AIC_DIV: 14 -> 12）：
__aicore__ inline uint64_t S2DqQpOff(
    const uint32_t bn, const uint32_t qBlk, const uint32_t s1Pad128,
    const uint64_t dqHeadFloats, const uint64_t dqQpPitchFloats, const bool useDqSwizzle)
{
    if (!useDqSwizzle) { // tG == 1U MHA：保持 100% 连续 128 KiB 块布局
        return ((uint64_t)bn * s1Pad128 + qBlk * 128U) * 128ULL;
    }
    return (uint64_t)bn * dqHeadFloats +
           static_cast<uint64_t>(qBlk >> 1U) * dqQpPitchFloats +
           static_cast<uint64_t>(qBlk & 1U) * 16384ULL;
}
```

- **实测净收益**：`aic_scalar_time` 立即回落 **`-78.0 us`（`32K` 因果）与 `-52.0 us`（`32760` 非因果）**；
  ⚠️ **口径**：这是上述**统一解法整包**（`useDqSwizzle` + `132 KiB` `myDk1Acc` 奇页错位 + 零除法移位掩码）相对主线的净收益，**与上一节 `+125.6/+78.1 us` 的单因子膨胀不同臂**，两者量级不可直接相减；同节后续的 `-0.0748 ms`（`32K` 因果，**`SBH` 端到端**）与 `-0.0536 ms`（`32760` 非因果，**纯核**）是另两个指标，与 `aic_scalar_time` 不可混比。单一内核在全部 4 类形状上同时夺冠（`32K` 因果 `SBH` 较主线快 **`-0.0748 ms`** / `PMU -53.0 us`，`32760` 非因果纯核快 **`-0.0536 ms`** / `PMU -93.1 us`，`4K` 因果与 `4K GQA` 全胜且 GQA 三路梯度与主线 **`0-ULP` 逐位一致**）。

## 二、跨核半槽早释（`SPLIT_SDP`）与单次 `__simd_vf__` 全融合及 `Phase 0 lseMod` 的定量胜负

将单瓦片 `VF #1`（强制含 `4× Mins(x, 448.0f)`）+ `LocalMemBar<MemType::VEC_STORE, MemType::VEC_LOAD>()` + `VF2_REGPACK` 融合为单个 `<= 10` 参数的 `__simd_vf__` 微核（通过基址指针折叠 `dpDsPtr = sPtr + 8192`、`dNegPtr = lsePtr + 256`、`kvScalePtr = sqScalePtr + 64` 并将三阶段置于独立 `{ ... }` 词法作用域，`vf_r232 = 0 B`，零溢出），与双 `VF` + `Mode-4 {14, 11}` 半槽早释对照如下：

| 方案（`1650 MHz`，均含 `4× Mins(x, 448.0f)`） | `AIV VFCALL` 站点数 | `32K` 因果 `aiv_vec / aiv_sc (us)` | `32K` 因果 `aic_t (us)` / `SBH (ms)` | `32760` 非因果 `aiv_vec / aiv_sc (us)` | `32760` 非因果 `aic_t (us)` / `SBH (ms)` |
|---|---:|---:|---:|---:|---:|
| **主线基线（双 VF，合并释放）** | `221` | `14,404.6 / 2,850.3` | `17,324.8 / 18.7794` | `8,874.6 / 1,757.2` | `10,652.2 / 11.1900` |
| **双 VF + `SPLIT_SDP` + `tG>1` 错位（通用最优）** | `178` | `14,413.4 / 2,675.7` | **`17,271.8 / 18.7046`** | `8,878.8 / 1,645.6` | **`10,559.1`** / `11.1420` |
| **单 VF 融合（`R26=0`，合并释放）** | **`170`** | **`14,297.5` (`-107`) / `2,462.5` (`-388`)** | `17,302.8 / 18.7458` | **`8,813.0` (`-62`) / `1,513.0` (`-244`)** | `10,624.2 / 11.1510` |
| **单 VF 融合 + `Phase 0 lseMod`（低头非对齐伴随）** | `183` | **`14,192.4` (`-212`) / `2,298.1` (`-552`)** | `17,335.3 / 18.8017` | **`8,755.6` (`-119`) / `1,407.5` (`-350`)** | **`10,547.1 / 11.1297`** |

- **核心调度定律**：
  1. **跨核早释优先于单核调用融合**：由于 `dav-c310` `__simd_vf__` SIMT 体内部不能中途发射宿主 `CrossCoreSetFlag<4, PIPE_V>`，合并 `VF #1 + VF #2` 虽实打实削减了 `-50%` 瓦片 `VF_CALL` 与 `-107 us` `aiv_vec`，却迫使 `pairUb.SetCrossCore<false>()`（`S` 半槽信用）推迟至 `VF #2` 结束后才发出，丢失了每瓦片约 `0.25 us` 的 `AIC Fixpipe(S -> UB) || AIV VF #2` 跨核重叠，导致端到端总耗时反慢 **`+31.0 ~ +65.1 us`**。
  2. **`Phase 0` 预计算 `lseMod = lse - ln(256)` 的几何拐点**：在 `S = 32,760`（非 `256` 整倍数尾块，且仅 `5` 头 = `0.65 MB`）上，`Phase 0` 一次性算好 `lseMod` 配合步首 `PIPE_MTE2` 预取省去了主循环 `16,384` 次 `Adds`、步尾 `PipeBarrier<PIPE_V>()` 及尾块 `Duplicate` 清零，使 `SBH` 达 **`11.1297 ms`（较主线 `-60.3 us`）**；而在 `16` 头 `256` 对齐因果形状（`2.1 MB` `lseMod`）与 `4K` 短序列上，`SyncAll` 前新增的 `Phase 0` 读写遍（`+4 ~ +31 us`）大于已被 AIC 尾部 `dV` Cube 掩盖的主循环收益。此外，即便将 `aiv_vec` 压至 `14,192 / 8,756 us`，只要仍高于 `aic_fixpipe`（`13,867 / 8,600 us`），重开 `dV` 奇偶模拆分仍必退化 `+178.9 ~ +256.6 us`。

## 三、`bisheng` `arch35` 编译器与反汇编排障三则

1. **内联函数中 `early return;` 后残留不可达 `SetCrossCore` 引发 `TPipe` 事件号错位死锁**：
   - **故障现象**：对比两个编译产物，`AIC` 与 `SIMD_VF` 机器码 **`100%` 逐字节完全相同**，仅在 `inline` 辅助函数 `S2RunSingleTileVf` 内用 `#if ... { ... pairUb.SetCrossCore<false>(); return; } #endif` 提前返回（下方未删除原路径末尾现已不可达的第二个 `pairUb.SetCrossCore<false>()`），内核上卡即在首瓦片 `WaitFlag<HardEvent::MTE3_V>` 永久挂死！
   - **根因与铁律**：`bisheng` 的 `BuffersPolicyDB` / `TPipe` 硬件事件分配趟运行在死代码消除（DCE）之前；同一 `WaitCrossCore()` 作用域内出现两个 AST 级 `SetCrossCore` 节点会偏移调用方的 `TEventID` 寄存器分配（实测外层 `SET_FLAG.MTE3.V` 编码由 `0x40a214d4` 突变为 `0x40a21480`），且在开启 `SPLIT_SDP` 时提前 `return` 还极易漏发 `dpFreeId` `{14, 11}` 信用。**必须始终使用 `#if ... #else ... #endif` 在预处理阶段裁掉互斥路径**，严禁在含跨核同步对象的 `inline` 函数中写 `return;` 旁路！
2. **`__simd_vf__` 标量入参寄存器阈值**：`dav-c310` `__simd_vf__` 入口桩支持 **`<= 11` 个标量参数**；融合多阶段微核时应将同缓冲区固定偏移指针折叠为单一基址（如 `sDpPairUb`、`lseDUb`、`dstScaleUb512`，实传 `7~10` 个参数）。
3. **反汇编精确区分 `SIMD:VSSTB` 块写与 `SIMD:VSST` 寄存器溢出**：用子串 `"VSST"` 统计 `dav-c310` 反汇编会把无银行冲突的 `StoreAlign<fp8_e4m3fn_t, DATA_BLOCK_COPY, POST_MODE_UPDATE>`（助记符 **`SIMD:VSSTB`**）误判为栈溢出写！审计寄存器溢出必须匹配精确助记符 **`\bSIMD:VSST\b` / `\bSIMD:VSLD\b`** 并联立核对 `DWARF CFA vf_r232 == 0 B`。
4. **超长序列（`>= 6.7e7` 元素）梯度余弦核验必须使用 `float64` 归约**：在 `[1, 16, 32768, 128]`（`67,108,864` 元素）张量上以 `float32` 计算 `dot(x, g) / (||x||_2 * ||g||_2)` 会因累加舍入产生 `1.0197 > 1.0` 的非物理余弦值；验收脚本必须先 `.to(torch.float64)` 再归约。

## 验证信号

- 物理卡独占实测确认：全宏归零分支与主线基线 `g++ -E -P` 零词法差异且 ELF `SHA-256` 逐字节一致；10 个编译分支 `vf_r232 == 0 B` 且 `TRUE_REGISTER_SPILLS_VSST_VSLD == 0`；`40/40` 对抗 `P256 > 464.0f` 断言通过，`148/148` 项 `float64` 余弦严格落在 `[0.9930574, 0.9985171] <= 1.0`；通用最优分支在 4 类形状纯核与 `SBH` 全面领先（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效条件

1. **`SPLIT_SDP` 模式切换时跨核信用配对**：当 `QFAG_S2_R26_SPLIT_SDP == 1` 时，AIV 每消费一个瓦片必须成对发出 `pairUb.SetCrossCore<false>()`（`S` 槽）与 `CrossCoreSetFlag<4, PIPE_V>(dpFreeId)`（`{14, 11}` `dP` 槽），缺一即死锁。
2. **`Phase 0 lseMod` 适用范围**：仅建议在 `tS1` 非 `256` 整倍数且头数较少（如 `N <= 8`）的工作负载按需启用，常规 `16` 头对齐因果训练保持主循环双缓冲加载以省去额外 `Phase 0` 访存遍。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`GQA tG > 1U gated coprime 0x21600B dQ swizzle zero DIV shift mask AIC scalar`、`Single-call fused simd_vf LocalMemBar vs Mode-4 14 11 S dP early release overlap`、`Phase 0 precomputed lseMod lse minus log256 top-of-step PIPE_MTE2 crossover`、`bisheng arch35 inline early return unreachable SetCrossCore TPipe TEventID MTE3_V deadlock`、`SIMD VSSTB DATA_BLOCK_COPY vs SIMD VSST VSLD register spill disambiguation`、`67M element BF16 gradient cosine float64 reduction vs float32 drift above 1.0`

## 相关知识

- 关联候选卡 `vf_reg_gather_pack_sdp_only_phase_boundary_and_mte3_hol_blocking_950`（Ascend 950 VF 寄存器 Gather 广播、S/dP 早释相变拐点与 MTE3 队头阻塞定律）：本卡将其中 `tG > 1U` 错位建议落地为零除法统一最优核，并补齐双 `VF` 早释对比单 `VF` 融合的实测闭环。
- 关联候选卡 `q_stationary_l2_workspace_overflow_mte3_atomic_and_vf_mask32_950`（Ascend 950 Q 驻留四路原子瓶颈、VF 掩码压缩与 E4M3 饱和陷阱）：提供强制 `4× Mins(x, 448.0f)` 防 `0x7F NaN` 红线与 `noinline __simd_vf__` 调用开销对照。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md)：提供 `0x21600 B` 互质错位步距数学推导与 `SIMD_VF < 15,400` 字上限。
- 关联候选卡 `causal_complementary_wave_balance_s1_kv_starvation_and_concat_sbh_quant_950`（Ascend 950 因果互补波次均衡、KV 饥饿 S1 路由与拼接双轴量化）：在本卡 `S2` 通用最优核基础上扩展 `repeatPeriod = nK2 / gcd(nCores, nK2)` 因果互补波次均衡（修复 `8K` 因果 `1.94x` 模偏斜提速 `1.77x`）、`KV` 饥饿 `S1` 分轴路由（`4K GQA 16:2` 提速 `1.47x`）与前向零转置 + 反向 `[Q,dO,K,V]` 单次拼接双轴量化；漏看会导致短中因果与 `16K` CP2 含打包落后 `BF16`。
