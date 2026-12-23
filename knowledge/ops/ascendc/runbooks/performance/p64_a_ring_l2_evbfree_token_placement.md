---
type: "Runbook"
title: "310b 三维 K≤64 族：p64 A 环、evBFree 与大足迹双 L0C"
description: "310b 三维 K≤64 大 M 族路线：A 按 256 行段经 L2 环（A 流量 14→4 B/el）、B 每组装一次并修复 evBFree 过早置位；大足迹下 Fixpipe C 慢写（约 56→24 GB/s）的 p64d 双缓冲 L0C 遮写与诊断探针。"
tags: [task.implementation, task.optimization, task.design, topic.memory, topic.implementation.synchronization, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# 310b 三维 K≤64 族：p64 A 环、evBFree 与大足迹双 L0C

## 现象

2_GroupedMatmul 里三维、K≤64 的大 M 族（Case 5/15/16/29/40：G=16，M=44032–124640，K=64，N=128）在旧 v4 打包路线下每元素 A 的 DRAM 流量约 14 B：现场拆分时读 fp32 4 B、写 hi/lo 平面 4 B、cube 再把三平面各读一遍 6 B，且 B 在每个 m-tile 上重读。开发新路线 `gmm_p64`（`GmmP64<MB=256, NB=128>`）：

- B：每组一次 `BMM::SplitF32Run` 拆 hi/lo，组首用 Nd2Nz 把 B_hi/B_lo 装入 L1 与 L0B（bHi 常驻 L0B，bLo 在 tile 内重用）。
- A：按组、按 MB=256 行 m-tile，producer 用向量把 fp32 A 拆 hi/lo 写入环形工作区的一个槽（`[hi aPlane][lo aPlane]`），consumer 立刻用硬件 Nd2Nz 从热点 L2 环读进 L1 双缓冲槽、LoadData → L0A、3 次 Mmad 累加进同一 L0C，Fixpipe 直写 C。
- B 的 L1 缓冲用 `evBFree` 令牌归还。

首测构建在单组任意 M 上全对，但**凡 G>1 即部分错**：

（开发复现现场输出；角色锚点与原始事件见验证信号与重建记录）

```text
t3d:1,72,64,128: PASS mr=1.000000 bad=0/9216 max_abs_err=2.205e-05
t3d:2,130,64,128: FAIL mr=0.901322 bad=3284/33280 max_abs_err=5.008e-02
t3d:4,256,64,128: FAIL mr=0.856567 bad=18800/131072 max_abs_err=5.930e-02
```

误差量级约 4–6e-2，与丢一个 lo 项一致。定位：每组首 B 的 LoadData 之后才设 `evBFree` 的旧位置，让下一组的 B Nd2Nz 抢在上一组最后一 tile 的 bLo 重载之前覆盖 bL1。把 `evBFree` 移到每组最后一个 tile 的 bLo LoadData 之后后，15/15 dev PASS，msprof 5 例相对旧路线 0.46–0.75×（参照：旧 v4 打包路线；来源平台：310b；A 的 DRAM 流量 14→4 B/el）。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

在 2_GroupedMatmul 的 `gmm_p64`（三维 K≤64 大 M 族，MB=256 单 L0C）开发中，Case 5/15/16/29 的每 tile 成本正常，但同族更大的 Case 40（G=16，M=124640，K=64，N=128，A≈510 MB、C≈1021 MB，A+C≈1.53 GB）每 tile 耗时约为快档的 1.5×，相对旧路线仅 0.748×（其余四例 0.46–0.47×；参照：快档 / 旧 v4 路线；来源平台：310b）。缩放探针显示不是形状缩放：

- G=16×M=92000（A+C≈1.13 GB）快档；G=16×M=95000（≈1.17 GB）快档；G=16×M=98000（≈1.20 GB）慢档；
- **先分配并一直占住 300 MB NPU dummy 再跑同一 92000 形状**，立刻从快档掉到慢档（诊断事件计时比约 1.55×；来源平台：310b）。说明慢/快档由进程同时占用的 NPU 显存总量决定，阈值位于 16×95000（1.167 GB 快）与 16×98000（1.204 GB 慢）之间，约 1.18 GB（约 1.10 GiB；随板态漂移）。

慢档里各 pipe 每 tile 的 mac/mte2/mte1 耗时与快档几乎相同，唯独总时长每 tile 约多出 50% 且不在已计入的 pipe 列中。

## 适用场景

- 工程形态：kernel 直调 raw launch，单 AI 核；三维（无 offsets）或 2D 的分组 fp32 矩阵乘，K≤64、大 M、N≤128。
- API 路径：`BMM::SplitF32Run`（B 拆分）、`DataCopyPad`（A fp32 读/环写）、`Cast/Sub`（A hi/lo 拆分）、`DataCopy(L1, GM, Nd2NzParams)`（环→L1、B→L1）、`LoadData`、`Mmad`、`Fixpipe<float,float,CFG_ROW_MAJOR>`、`SetFlag/WaitFlag<HardEvent::{MTE2_V,V_MTE3,MTE3_MTE2,MTE2_MTE1,MTE1_MTE2,MTE1_M,M_MTE1,M_FIX,FIX_M}>`。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 的 `gmm_p64`/`gmm_p64d` 路线；K≤64 大 M 三维族）。
- 路线优先级：`recommended_fastpath`（`M3>=1024 && K%16==0 && K<=64 && N%16==0 && N<=128` 三维形状；后续默认 p64d，见本卡〈适用场景〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）。
- 明确不适用 / 未验证场景：K>64（走 v4 打包/环形）、N>128（宽 N）、小 M（Case 47/48/49 留在 tiny/通用）、多核、其他 dtype。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

- 工程形态：kernel 直调 raw launch，单 AI 核；大输出（数百 MB 到 GB 级 fp32 C）的 cube kernel，Fixpipe 直写 GM。
- API 路径：`Fixpipe<float, float, CFG_ROW_MAJOR>(cGm[cOff], cL0, fp)` 写 C；`Mmad` 累加到 L0C；诊断用 tb 级 stage-mask 开关（跳过指令但保留令牌）与微探针（`p_cwr`/`p_rw`/`shape_probe`）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`operator_family`（dav-m300 上大足迹 + 大 C 输出的裸 cube kernel）。
- 路线优先级：`safety_fallback`（fallback 声明：大足迹形状默认走 MB=128 双缓冲 L0C `gmm_p64d` 作为安全回退；`p64` MB=256 单 L0C 在大足迹下被慢写挡住；小足迹形状两者均可。p64d 相对 direct 在快档约 +7% 耗时、在慢档约 −17%，但跨板态稳定；见本卡主文〈适用场景〉的 p64 A 环路线）。
- 明确不适用 / 未验证场景：小足迹（<~1.1 GB）下直接单 L0C 更快或持平；多核；C 不写 GM（写 UB/小缓冲）；其他芯片代际。

## 根因

1. **A 流量账**：旧 v4 打包：A fp32 读 4 B/el（拆分）→ 写 hi/lo 平面 4 B/el → cube 把三平面各读一遍 6 B/el = 14 B/el，全部经 DRAM。`gmm_p64`：A fp32 从 DRAM 读一次 4 B/el；hi/lo 写进 ≤512 KB（MB×K×2×2 = 256×64×2×2 = 64 KB/槽 × 8 槽）的环，Nd2Nz 读回命中 L2（探针带宽观测量 ~165–197 GB/s，来源平台 310b），不再往返 DRAM → A 的 DRAM 读 4 B/el，约为旧路线 14→4 B/el（−71%）。B 整组只读一次（2×K×N fp32 ≈ 32 KB）并在 L0B 常驻 bHi，不再每 m-tile 重读。
2. **BFree 令牌位置 bug**：`evBFree`（MTE1_MTE2：B 的 L1 槽可以被下一组 B Nd2Nz 覆写）原来在每组**首 tile** 的 B LoadData 后 Set；但 `mad2` 每个 tile 都要从 bL1 重载 bLo（`bL1s[bPlane + gg*K*C0]`），最后几个 tile 还在读 bL1 时下一组的 B Nd2Nz（MTE2）已经把它覆盖 → 多组时尾个 tile 的 lo 项错，误差量级与 lo 项吻合（4–6e-2）。修法：把 `SetFlag<MTE1_MTE2>(evBFree)` 移到每组**最后一个 tile**（`m0 + MB >= M`）的 bLo LoadData 之后。

## 判别方法

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

1. **触发**：同形状在不同进程/不同 footprint 下每 tile 耗时呈两档（快/慢差约 1.5–1.6×），通常是大 A + 大 C 的三维形状（以下事件计时与带宽均为诊断探针观测量，来源平台 310b）。
2. **阶段掩码分解**：给 kernel 加调试位（跳过某类指令但保留所有 Set/Wait 令牌），跑 `base` 与 `noFix`（跳过 Fixpipe）：
   - 快档（16×44032）：base 16.97 → noFix 10.58；
   - 慢档（16×100000）：base 56.67 → **noFix 23.83**；noMad/noA/noV/noRW/noRd/noLd/wfirst/slots=1 均不能解释慢档。
   - 结论：慢档多出的成本几乎全部来自 Fixpipe 路径：noFix = base − Fixpipe 边际成本；快档边际 2.33（按 128 KB/tile→约 56 GB/s），慢档 **5.26（约 24 GB/s）**，约 2.26× 慢。
3. **FIXPIPE 目的地址探针（c0）**：把 Fixpipe 恒写到 `cGm[0]`（热地址、同一 128 KB）对照：
   - 慢档：base 56.77、c0 23.97、noFix 23.93（c0 ≈ noFix）；快档：base 16.06、c0 10.58、noFix 10.51。
   - 解释：Fixpipe 指令本身/热缓存目的小地址几乎零成本，慢档成本全在**写真实 C 地址的 GM store**；同形状厂商 `torch.bmm` 仍能跑约 39 GB/s（它不慢）。
4. **裸写吞吐探针（cwrite_probe / p_cwr，6256 tiles = 819 MB 写）**：MTE3（UB→GM）45.0 GB/s、Fixpipe（L0C→GM）46.2 GB/s；dummy 410 MB 前后几乎不变（44.8/45.4）→ 单独的写引擎不受 footprint 影响。
5. **读写混合探针（p_rw，6256 tiles：读 410 MB + 写 819 MB）**：
   - mode0 只读 46.0 GB/s；mode1 Fixpipe 写 26.1 GB/s；mode2–5（混合/批量/MTE3 写）27–28 GB/s；dummy 410 MB 前后无差异（26.0 GB/s）。
   - 与 cwrite（dst 先分配时 46.2 GB/s）对照：**同一个 Fixpipe 写 128 KB/tile，dst 在大占位之后分配时只有 26 GB/s，先分配时 46 GB/s** → 慢写来自 C 的分配顺序/页映射（大概率 4KB 页/翻译开销），而不是读写混合本身。
6. **解释**：Case 40 的 A 先分配、C 在 A 之后分配，进程足迹跨过阈值 → C 慢写；`torch.bmm` 在同一慢形状仍 39 GB/s（不同访存/写策略，未查明）。

## 解决配方

1. 新增 `kernel/gmm_kernel_p64.h`（`GMMP64::GmmP64<256,128>`）；host binding 在 `gmm_v4` 内分发三维 `K%16==0 && K<=64 && N%16==0 && N<=128 && M3>=1024` 的形状到 `gmm_p64_f32`（后续又加 `gmm_p64d_f32`，见本卡〈解决配方〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）。
2. B：组首 `SplitF32Run` 一次；Nd2Nz 把 bHi/bLo 装入 `bL1s[0]`/`bL1s[bPlane]`；LoadData 进 L0B（`bHi` 在 `bL0[0..bPlane)`，`bLo` 在 `bL0[bPlane..2*bPlane)`）；`evBFree` 在每组最后一个 tile 的 bLo LoadData 之后 Set。
3. A producer：按 MB=256 行 m-tile；`DataCopyPad(x, aGm[aOffTile], {ma, K*4, 0, 0, 0})`；`ma<mg` 时 `Duplicate(x[ma*K], 0, (mg-ma)*K)`；`Cast(h,x,RINT)→Cast(t,h,NONE)→Sub(t,x,t)→Cast(l,t,RINT)`；写环槽 hi/lo（`[mg][K]` halves/plane，行距 K）；令牌 `MTE2_V evRD`、`V_MTE3 evWR`、`MTE3_MTE2 evXFree`（UB x 可复用）与 `evRing`（环可读）。
4. A consumer：等 `evRing` → Nd2Nz 环槽 hi/lo 进 L1 双缓冲 q（`Nd2NzParams(1, mg, K, 0, K, MB, 1, 0)`）→ `LoadData` → 3 mad（hi·hi、hi·lo、lo·hi，中间以 `M_MTE1`/LoadData 隔开）→ Fixpipe（`mOut=ma, srcStride=mg, dstStride=N`）。
5. 同步纪律：每类 Set/Wait 严格交替，launch 末尾统一 drain 所有挂起令牌（含 `evBFree`/`evL1Free`/`evFixM`）。
6. dev 网格覆盖 G=1/2/4/16、M 16 倍数与非倍数（17/40/72/130/257/513）、多 m-tile 尾 tile 1 行、K=32/48/64、N=16/64/96/128，各例两遍比对。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

1. **诊断时**：用 stage-mask + c0 + cwrite/rw 三步把「慢」锁定到「写真实 C 的 GM store + 进程 footprint/分配顺序」，不要停在「mte2 慢 / mac 慢」的笼统判断。
2. **缓解（双缓冲 L0C，`gmm_p64d`）**：把 MB 从 256 改为 128，L0C 分成 2×64 KB 缓冲（`cb = tileIdx & 1`），每缓冲一套 `FIX_M` 令牌 `evFixM[2]`：
   - 每个 tile 的 Fixpipe 只需在 t+2 复用同缓冲前完成；下一 tile 的 producer/mad 可以和 Fixpipe 并行，打破单 L0C 的「base = noFix + Fixpipe 边际」串行；
   - 预算：64 KB X + 32 KB x/t + 32 KB hl 等（UB 约 96 KB），L0C 128 KB 不变。
3. **分发**：小足迹形状单 L0C 理论更快，但板态慢写档阈值会漂移（16×95000 在 10:39 快、11:09 慢；16×62320 的 direct 耗时跨会话涨到约 35.0/22.6≈1.55×）：静态 footprint 阈值不稳，最终把 p64 形状默认改成 `gmm_p64d`（MB=128 双 L0C）；仅 `GMM_P64_V2=0` 时回退 direct。
4. **验证**：对 5 例跑 dev（含尾 M 与多组）、msprof asc-only 与逐位 repeat；确认 p64d 在所有板态下 5 例均稳定优于旧路线。

## 设计决策

- **为什么 A 走环而不是整张预拆**：整张 A 预拆会让 180–510 MB 的 A 平面全部过 DRAM（14 B/el）；按 256 行段写小环让平面停留在 L2，只保留 fp32 读一遍（4 B/el）。环大小 8×64 KB=512 KB，远小于 4 MB L2 上限。
- **为什么 B 常驻 L0B（bHi）与 L1（bLo）**：B 很小（32 KB/组），每 tile 重读会平白增加 L2/MTE 压力；bHi 在整个组的 m-tile 循环中留 L0B，bLo 作为 mad 之间的 LoadData 载体（同时把三次累加隔开）。
- **为什么 MB=256**：L0C=256×128 fp32=128 KB 恰好用满单 L0C tile；tile 数少、每 tile 的固定开销摊薄（对慢 C 写大足迹形状，后续改 p64d MB=128 双 L0C，见本卡〈设计决策〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）。
- **被放弃的**：A 整张预拆（14 B/el）；把 A 平面按 K 分段（K=64 只 1 chunk，无可分）；B 每 m-tile 重读（原 v4 行为）。
- **BFree 修复的取舍**：把 `evBFree` 挪到最后 tile 的 bLo LoadData 后只改变令牌位置、不改流量与数值，多组 dev 立刻全过。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

- **为什么用双缓冲 L0C 而不是换写出口**：试过 Fixpipe→UB→MTE3 写 C（`GmmP64Ub`），数据流 dev 6/6 PASS，但同 shape 下 ub 相对 direct 耗时约 1.33× 与 1.13×（参照：direct 单 L0C 路线；来源平台：310b），更慢，不采纳；裸写探针吞吐两者同为约 45 GB/s，慢不慢不取决于写引擎。
- **为什么 MB=128 双 L0C 而不是其他 tile**：双 64 KB L0C 是 L0C 128 KB 下的自然切分；tile 数翻倍的小代价在慢档被隐藏收益覆盖，快档略慢（+7%）但可接受。
- **为什么默认 p64d 而不是按 footprint 阈值动态选**：阈值随板上其它进程/显存占用漂移，按静态阈值分的 direct 路线会让 Case 15/16 在某些板态掉速；p64d 在快/慢档都≥旧路线。
- **被放弃的**：`GmmP64Ub`（MTE3 出口）；按 footprint 静态阈值只对 Case 40 用 p64d；slots/环深度/W-first 调整（实测无变化）。

## 系统信息

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件（工作区 `2_GroupedMatmul_e`）：`kernel/gmm_kernel_p64.h`、`kernel/gmm_kernel_p64d.h`（见本卡〈系统信息〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）、`kernel/gmm_entries.cpp`、`torch_binding.cpp`、`dev_check.py`；驱动 `shape_probe.py`、`time_probe.py`、`final_bundle_*.sh`；`perf/asc1.json`、`perf/asc_final5.json`、`perf/s6ge1.json`。
- 关键 shape：`t3d:2,130,64,128`、`t3d:4,256,64,128`（多组失败/修复用例）；契约 5 例 G=16，M=44032/62320/62552/50504/124640，K=64，N=128。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件（工作区 `2_GroupedMatmul_e`）：`kernel/gmm_kernel_p64.h`、`kernel/gmm_kernel_p64d.h`、`kernel/gmm_kernel_p64ub.h`（否决）、`kernel/gmm_entries.cpp`（`p_cwr`/`p_rw` 探针）、`shape_probe.py`（`DUMMY_MB`/`PROBE_VARIANTS`）、`cwrite_probe.py`、`rw_probe.py`、`torch_binding.cpp`（footprint 选择→p64d 默认）。
- 证据：`evidence/shape_s6g2_*`、`evidence/pipe_*`、`perf/asc1.json`、`perf/asc_v2.json`、`perf/asc_final5.json`、`perf/s6ge1.json`、`perf/s6ge2.json`。

## 完整代码

路线头注释（verbatim，`gmm_kernel_p64.h`）：

```cpp
 *   - For each m-tile of MB rows (MB = 256, so L0C = 256 x 128 fp32 = 128 KB):
 *       producer (vector side): fp32 A tile ma x K -> UB x -> hi/lo split -> UB h/l -> MTE3 write into the
 *         next ring slot (ND [mg][K] halves per plane, zero-padded to Ceil16(ma) rows in UB);
 *       consumer (cube side): hardware Nd2Nz reads the slot's hi/lo planes from the ring into L1
 *         ([K/16][MB][16] each), LoadData -> L0A, 3 Mmads into one L0C tile (aHi*bHi + aHi*bLo + aLo*bHi,
 *         the same accumulation order as GmmV4), Fixpipe fp32 direct to C.
 *   - Token software pipeline (all cross-pipe ordering by hardware events; every event id is Set and Waited
 *     strictly in alternation and drained at the end):
 *       MTE2_V  evRD   : A fp32 tile read landed in UB x before V splits it
 *       V_MTE3  evWR   : split done (UB h/l) before MTE3 writes the ring slot
 *       MTE3_MTE2 evXFree : ring write done before the NEXT tile's A fp32 read overwrites UB x (also
 *                           transitively orders V's read of x and MTE3's read of h/l: V finished before the
 *                           ring write, the write before the next read)
 *       MTE3_MTE2 evRing  : ring write done before this tile's Nd2Nz reads the slot
 *       MTE2_MTE1 evL1Rdy[2] / MTE1_MTE2 evL1Free[2] : L1 double buffer (2 slots) land / free tokens
 *       MTE2_MTE1 evBNz / MTE1_MTE2 evBFree : B L1 slot land / free (per group)
 *       MTE1_M evL0Rdy / M_MTE1 evMM1 : L0 load -> mad ordering (also serializes the three accumulating
 *                           mads; back-to-back accumulating Mmads on one L0C tile race on this chip)
 *       M_FIX evMFix / FIX_M evFixM : mad3 -> Fixpipe and Fixpipe -> next tile's mad1 (cross-tile overlap)
```

A 环 producer/consumer 主循环（verbatim，`GmmP64::Run` 节选）：

```cpp
                // ---------------- producer: A fp32 tile -> UB -> hi/lo -> ring slot ----------------
                if (xFreeSet) {
                    WaitFlag<HardEvent::MTE3_MTE2>(evXFree);
                    xFreeSet = false;
                }
                DataCopyPad(x, aGm[aOffTile],
                            DataCopyExtParams{static_cast<uint16_t>(ma), static_cast<uint32_t>(K * 4), 0, 0, 0},
                            DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
                SetFlag<HardEvent::MTE2_V>(evRD);
                WaitFlag<HardEvent::MTE2_V>(evRD);
                if (ma < mg) {
                    Duplicate(x[ma * K], 0.0f, (mg - ma) * K);
                    PipeBarrier<PIPE_V>();
                }
                const int32_t cnt = mg * K;
                Cast(h, x, RoundMode::CAST_RINT, cnt);
                PipeBarrier<PIPE_V>();
                Cast(t, h, RoundMode::CAST_NONE, cnt);   // m300: f16 -> f32 is CAST_NONE only
                PipeBarrier<PIPE_V>();
                Sub(t, x, t, cnt);
                PipeBarrier<PIPE_V>();
                Cast(l, t, RoundMode::CAST_RINT, cnt);
                SetFlag<HardEvent::V_MTE3>(evWR);
                WaitFlag<HardEvent::V_MTE3>(evWR);
                const int32_t slot = tileIdx % s.slots;
                const int64_t hiOff = static_cast<int64_t>(slot) * 2 * aPlane;
                const int64_t loOff = hiOff + aPlane;
                DataCopyPad(ringGm[hiOff], h,
                            DataCopyExtParams{1, static_cast<uint32_t>(mg * K * 2), 0, 0, 0});
                DataCopyPad(ringGm[loOff], l,
                            DataCopyExtParams{1, static_cast<uint32_t>(mg * K * 2), 0, 0, 0});
                SetFlag<HardEvent::MTE3_MTE2>(evXFree);
                xFreeSet = true;
                SetFlag<HardEvent::MTE3_MTE2>(evRing);

                // ---------------- consumer: ring -> L1 (Nd2Nz) -> L0A/L0B -> 3 Mmad -> Fixpipe ----------------
                WaitFlag<HardEvent::MTE3_MTE2>(evRing);
                const int32_t q = tileIdx & 1;
                if (l1Set[q]) {
                    WaitFlag<HardEvent::MTE1_MTE2>(evL1Free[q]);
                    l1Set[q] = false;
                }
                LocalTensor<half> aHiL1 = aL1s[q * aL1Slot];
                LocalTensor<half> aLoL1 = aL1s[q * aL1Slot + aPlane];
                DataCopy(aHiL1, ringGm[hiOff],
                         Nd2NzParams(1, static_cast<uint16_t>(mg), static_cast<uint16_t>(K), 0,
                                     static_cast<uint16_t>(K), static_cast<uint16_t>(MB), 1, 0));
                DataCopy(aLoL1, ringGm[loOff],
                         Nd2NzParams(1, static_cast<uint16_t>(mg), static_cast<uint16_t>(K), 0,
                                     static_cast<uint16_t>(K), static_cast<uint16_t>(MB), 1, 0));
                SetFlag<HardEvent::MTE2_MTE1>(evL1Rdy[q]);
                WaitFlag<HardEvent::MTE2_MTE1>(evL1Rdy[q]);
```

BFree 令牌位置修复（verbatim，`gmm_kernel_p64.h` 的两处 Edit）：

修复前（每组首的 B LoadData 后立刻归还 bL1）：

```cpp
            for (int32_t gg = 0; gg < NG; ++gg) {
                LoadData(bL0[gg * 16 * C0], bL1s[gg * K * C0],
                         LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0, static_cast<uint16_t>(NG - 1), true, 0));
                LoadData(bL0[bPlane + gg * 16 * C0], bL1s[bPlane + gg * K * C0],
                         LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0, static_cast<uint16_t>(NG - 1), true, 0));
            }
            SetFlag<HardEvent::MTE1_MTE2>(evBFree);
            bL1Set = true;
            SetFlag<HardEvent::MTE1_M>(evL0Rdy);
            WaitFlag<HardEvent::MTE1_M>(evL0Rdy);
```

修复后（每组最后一个 tile 的 bLo LoadData 之后才归还）：

```cpp
                for (int32_t gg = 0; gg < NG; ++gg) {
                    LoadData(bL0[bPlane + gg * 16 * C0], bL1s[bPlane + gg * K * C0],
                             LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0,
                                              static_cast<uint16_t>(NG - 1), true, 0));
                }
                // bL1 is read by every tile's bLo reload: the B L1 buffer is free only after the LAST tile's
                // reload of the group (releasing it at the group-start LoadData let the next group's B Nd2Nz
                // overwrite bL1 while the last tile was still loading bLo from it — multi-group dev failures).
                if (m0 + MB >= M) {
                    SetFlag<HardEvent::MTE1_MTE2>(evBFree);
                    bL1Set = true;
                }
                SetFlag<HardEvent::MTE1_M>(evL0Rdy);
```

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

footprint/dummy 探针（verbatim，`shape_probe.py` 节选）：

```python
    model = ModelNew()
    dummy = None
    if os.environ.get("DUMMY_MB"):
        mb = int(os.environ["DUMMY_MB"])
        dummy = torch.empty((mb * 1024 * 1024 // 4,), dtype=torch.float32).uniform_(-1, 1).to("npu")
        torch.npu.synchronize()
        print(f"dummy {mb} MB allocated", flush=True)
```

双缓冲 L0C kernel 头注释（verbatim，`gmm_kernel_p64d.h`）：

```cpp
/**
 * gmm_kernel_p64d.h — Stage 6G variant: p64 ring route with MB = 128 and DOUBLE-BUFFERED L0C
 * (2 x 128x128 fp32 = 128 KB) so tile t's Fixpipe to GM overlaps tile t+1's Mmad (and the producer).
 *
 * The direct p64 kernel (MB = 256, one L0C tile) serializes each tile's Fixpipe behind mad3 and the next
 * tile's mad1 behind that Fixpipe (FIX_M).  Board masks (2026-12-21) show the Fixpipe GM store is on the
 * critical path: base = noFix + Fixpipe marginal in both the small-footprint (2.33 us/tile) and large-
 * footprint (5.26 us/tile) regimes.  With two L0C buffers and two FIX_M tokens the Fixpipe of tile t only
 * has to finish before tile t+2 reuses buffer t&1, so the next tile's mads can run concurrently with it.
 *
 * UB budget: x 32 KB + t 32 KB + hl 32 KB = 96 KB (single-buffered, half the MB=256 buffers).
 * Ring slot: [2][128][K] halves; aPlane = 128*K. Host sizes the workspace for MB = 128.
 */
#ifndef GMM_KERNEL_P64D_H
#define GMM_KERNEL_P64D_H
```

双缓冲选择与 Fixpipe 令牌子（verbatim，`GmmP64D::Run` 节选）：

```cpp
                const int32_t cb = tileIdx & 1;
                LocalTensor<float> cL0 = cL0s[cb * cTile];
```

```cpp
                if (fixSet[cb]) {
                    WaitFlag<HardEvent::FIX_M>(evFixM[cb]);
                    fixSet[cb] = false;
                }
```

```cpp
                SetFlag<HardEvent::M_FIX>(evMFix);
                WaitFlag<HardEvent::M_FIX>(evMFix);
                if (!(s.dbg & 1)) {
                    const int64_t cDst = (s.dbg & 128) ? 0 : cOff;
                    FixpipeParamsM300 fp(static_cast<uint16_t>(N), static_cast<uint16_t>(ma),
                                         static_cast<uint16_t>(mg), static_cast<uint32_t>(N), false);
                    Fixpipe<float, float, CFG_ROW_MAJOR>(cGm[cDst], cL0, fp);
                }
                SetFlag<HardEvent::FIX_M>(evFixM[cb]);
                fixSet[cb] = true;
                ++tileIdx;
```

## 性能影响

相对旧 v4 打包路线（`full6f` 的 asc 读数；本族 5 例）：

- Case 5/15/16/29/40 的 asc 耗时比（新/旧）约 0.469/0.474/0.463/0.461/0.748（约快 1.34–2.16×；参照：旧 v4 打包路线；来源平台：310b；Case 40 大足迹后由 p64d 进一步压低，见本卡〈性能影响〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）。
- 流量：A 的 DRAM 读 14→4 B/el（−71%）；B 每组读一次（32 KB）而非每 m-tile 重读；环 512 KB 驻留 L2。
- 代价：A 的向量拆分与 nd2nz 流水仍占 5 例总时长的大头（画像 mac 只是小头）；Case 40 受进程足迹慢写档影响（见本卡〈性能影响〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

同一算子/同 shape 成对对照（板 90）：

- 慢档 vs 快档（诊断事件计时，参照：快档 16×92000 形状）：同一 16×92000 形状加 300 MB dummy 后事件耗时约 1.55×；纯形状 16×98000/16×100000 对 16×92000 约 1.60×/1.64×（来源平台：310b）。Fixpipe 边际探针带宽观测量：快档约 56 GB/s、慢档约 24 GB/s（边际耗时比约 2.26×）。
- 裸写与混合探针带宽观测量（来源平台：310b）：MTE3 45.0 GB/s、Fixpipe 46.2 GB/s（dummy 前后 44.8/45.4 不变）；混合 p_rw：只读 46.0、Fixpipe 写 26.1、读写混合 27–28 GB/s（dummy 前后不变）。
- p64d vs direct（同进程事件计时，MB128 双 L0C 对 MB256 单 L0C，参照：direct 单 L0C 路线；来源平台：310b）：16×44032 约 1.07×（+7.2%），16×100000 约 0.83×（−16.7%），16×124640 约 0.82×（−17.7%）。
- msprof asc-only 5 例（V2 相对 direct 耗时比）约 1.08/1.27/1.30/1.03/0.854（参照：direct 单 L0C 路线；来源平台：310b）。
- 默认 p64d 相对旧 v4 打包路线，本族 5 例 asc 耗时为 0.48–0.64×（参照：旧 v4 打包路线；来源平台：310b）。

## 验证信号

以下信号来自 310B 上 `gmm_p64` 的 dev 网格、msprof asc-only 采样与 `final_bundle` 回归。

- BFree 修复前：单组任意 M 全 PASS，G>1 失败——`t3d:2,130,64,128` FAIL mr=0.901322 max_abs_err=5.008e-02、`t3d:4,256,64,128` FAIL mr=0.856567 max_abs_err=5.930e-02。（来源平台：310b；证据等级：tool_observed）
- 修复后（一进程 15 例）：15/15 PASS mr=1.000000（`t3d:2,40`、`2,72`、`2,130`、`4,256`、`16,257`、`1,72`、`2,513`、`16,512`、`3,17,48,64`、`2,130,48,96`、`4,256,32,128`、`1,16,32,16`、`2,384,64,16`、`2,384,64,64`、`8,32,32,64`），`DEV_CHECK_ALL_PASS`；`t3d:16,512,64,128` max_abs_err=4.361e-05 与旧路线读数逐位同。（来源平台：310b；证据等级：tool_observed）
- msprof asc-only 5 例（`perf/asc1.json`，修复后构建）：相对 full6f 旧 v4 路线的 asc 耗时比值为 0.46–0.75（逐例约 0.469/0.474/0.463/0.461/0.748；参照：旧 v4 打包路线）。（来源平台：310b；证据等级：tool_observed）
- BFree 修复后多代构建 dev 网格与 5 次逐位 repeat（direct/p64d/默认）全部 PASS 且 ALL_BITWISE_SAME=True。（来源平台：310b；证据等级：tool_observed）

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

以下信号来自 310B 的 `shape_probe`、掩码/热地址/裸写/混合读写探针与 msprof 采样。

- 阶段掩码诊断事件计时观测量（16×44032 快 / 16×100000 慢）：base 16.97/56.67 → noFix 10.58/23.83；noMad/noA/noV/noRW/noRd/noLd 与 wfirst/slots=1 均无解释力。（来源平台：310b；证据等级：tool_observed）
- 热地址 c0：慢档 base 56.77 / c0 23.97 / noFix 23.93；快档 base 16.06 / c0 10.58 / noFix 10.51；同慢档 `torch.bmm` 31.18（约 39 GB/s 有效）。（来源平台：310b；证据等级：tool_observed）
- 裸写 `p_cwr`：MTE3 45.0 GB/s、Fixpipe 46.2 GB/s（alone）；加 410/900 MB dummy 44.8/45.4 与 44.5/45.6。（来源平台：310b；证据等级：tool_observed）
- `p_rw`：mode0 46.0 GB/s、mode1 26.1 GB/s、mode2–5 27–28 GB/s（alone 与 dummy410 基本一致）；与 `p_cwr` 的 46.2 GB/s 对比显示 dst 分配顺序/footprint 决定写速。（来源平台：310b；证据等级：tool_observed）
- 阈值与 dummy（诊断事件计时观测量）：16×92000 34.14（快，evs 稳定）、16×95000 34.52、16×98000 54.46、16×100000 56.04；dummy 300 MB 后 16×92000 52.78。（来源平台：310b；证据等级：tool_observed）
- p64d 计时：16×100000 −16.7%、16×124640 −17.7%、16×44032 +7.2%；msprof V2 5 例（Case 40 相对 direct 0.854×，15/16 约 1.27–1.30×）；`final_bundle_a` 13+13 例 dev 全 PASS；最终默认 p64d 下 5 例相对旧 v4 路线 0.48–0.64×。（来源平台：310b；证据等级：tool_observed）

## 失效边界

- 路线限定 `mode==1 && !skinny && K%16==0 && K<=64 && N%16==0 && N<=128 && M3>=1024`；2D 与 K>64 走其他路线。
- 环槽复用依赖 MTE2 顺序与 `evXFree` 链（ring 深度≥2）；若改动队列顺序需要重新证明槽不被覆盖。
- 大足迹（A+C > 约 1.1–1.2 GB）下 Fixpipe C 写入掉速约一半（56→24 GB/s），MB=256 单 L0C 会把它挡在关键路径上；本卡 Case 40 仍慢，需 p64d（见本卡〈失效边界〉补充案例「大足迹 C 慢写诊断与双缓冲 L0C 遮写」）。
- 未验证场景：多核；G>16；N>128；K 非 16 倍数；非三维形状。
- 未决项：`gmm_p64` 的 A 拆分仍是逐 op 高层 Cast/Sub（未融合 `__VEC_SCOPE__`），后续是否融合未在本路线验证。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

- 只在 dav-m300 单核、cann 8.5.1、大足迹（A+C 数百 MB–GB）直写 GM 的场景验证；小足迹形状直接单 L0C 更快或持平。
- 慢写阈值随板上其它进程/显存占用漂移（同一 16×95000 跨会话从快档变慢档；direct 在 16×62320 上跨会话也变慢），不能用静态 footprint 阈值切路线。
- Fixpipe→UB→MTE3 出口未证明更好；裸写两者同速，换出口反而多加一级阶段。
- 未验证场景：多核；C 写 UB/小缓冲；其他 dtype；小于 128 行的 C 写模式。
- 未决项（优先项）：**复现并追根因到机制层**——当前只把慢写定位到「C 在 A 之后分配、进程足迹过阈值时的 Fixpipe GM store 从约 46 掉到约 26 GB/s」，推测为 4KB 页映射/地址翻译开销，但未在硬件/驱动层证明；此外 `torch.bmm` 同慢形状仍能 39 GB/s 的写策略差异未查明。
- 未决项：阈值漂移的触发条件（其他进程的显存/页表占用）没有可重复的定量模型；双缓冲 L0C 只把慢写藏起来，没有消除慢写本身。

## 坏实践

- 把 `evBFree` 放在每组首的 B LoadData 之后：每组还有多个 m-tile 要重载 bLo，下一组的 B Nd2Nz 会覆盖仍在读的 bL1，多组时尾 tile 丢 lo 项（mr≈0.90、误差 4–6e-2）。
- A 整张预拆再乘（14 B/el）或 B 每 m-tile 重读：在大 M 三维族把流量放大数倍。
- 把 B 的 bLo 也常驻 L0B 而不重载：L0B 放不下三平面（bHi+2×bLo）或失去 mad 间隔；现有做法用 bLo 重载兼作三次累加的间隔（配合 M 令牌）。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

- 看到大形状慢就用「mte2/mac 列占比」下结论：慢档的额外时间不在已计入的 pipe 列里，必须用 stage-mask/noFix 分解。
- 按静态 footprint 阈值只在 Case 40 上选 p64d：板态漂移会让 Case 15/16 掉速。
- 认为换写出口（Fixpipe→UB→MTE3）能解决慢写：裸写吞吐两者相同，实测更慢。
- 把 dummy 占位实验当成「页映射」的充分证明：它只证明 footprint 相关，机制仍未定。

## 误诊

- BFree 修复前看到 G>1 失败、误差量与「丢一个 lo 项」一致，先怀疑拆分数值/padding；逐例 dev（单组任意 M 全过、G=2 起失败）把范围缩到组间状态，最终读码定位到 bL1 提前释放的令牌位置。

### 补充案例：大足迹 C 慢写诊断与双缓冲 L0C 遮写

- 最初以为「慢档只是因为进程 footprint 大」，于是做了裸写探针 p_cwr；结果裸写在有无 dummy 下都是约 45 GB/s，否定了「单纯 footprint 让写引擎变慢」，随后用 p_rw 混合探针把变量缩到「C 缓冲的分配顺序/位置」与读写交互。
- 曾把 `wfirst`（先分配 W 再分配 C）与环槽数（slots=1/2/4/8/16）当嫌疑，实测无变化；A 读合并单 block 与环写合并也无收益。
