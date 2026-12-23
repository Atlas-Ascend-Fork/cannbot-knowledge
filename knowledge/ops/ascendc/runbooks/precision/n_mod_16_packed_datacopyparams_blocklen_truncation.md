---
type: "Runbook"
title: "310b V4 打包路线：宽度边界、三平面循环与四平面缓存"
description: "310b fp32→fp16 三平面打包路线综合：SplitPackBEx 的 N%16 步长截断与 cw 非 NB 倍数丢尾 tile、kc×plane 双层循环折叠导致只算 hi·hi，以及 L1 四平面缓存（Nd2Nz 6→4、耗时比 0.915–0.986×）。"
tags: [task.debugging, task.optimization, topic.precision, topic.data_movement.data_copy, topic.tiling, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# 310b V4 打包路线：宽度边界、三平面循环与四平面缓存

## 现象

在 Ascend310B1（dav-m300）上把分组矩阵乘的 fp32→fp16 打包路线条件从 `K % 16 == 0 && N % 16 == 0` 放宽为只保留 `K % 16 == 0`（认为 B 平面已零填充到 NB tile 宽、尾列由 cube 只读 `ceil16(na)` 列、Fixpipe 只写真列），首测一个 `N % 16 == 0` 的实际形状（N=1168）通过（`PASS mr=0.999967`），但真正 `N % 16 != 0` 的 3D 形状 `t3d:3,512,1024,1048` **全错**：

```
t3d:3,512,1024,1048: FAIL mr=0.000357 bad=1609154/1609728 max_abs_err=9.400e+02
```

同一份网格里 `t3d:3,512,1024,12528: PASS mr=0.999968 bad=612/19243008`、`off:600,2048,2072,4: PASS mr=0.999920`，只有尾列不是 16 倍数的形状坏掉。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

在 Ascend310B1（dav-m300）上的 2_GroupedMatmul 打包路线（`2_GroupedMatmul/kernel/gmm_kernel.h` 的 `SplitPackBEx`，fp32→fp16 hi/lo 平面按 NB tile 打包）在把 cube 平面循环修复后，单 chunk 形状通过，但两个 `N < NB=128` 的用例始终全错（复现：`dev_check multi:"t3d:3,144,48,40;ct11"`）：

```
t3d:3,144,48,40: FAIL mr=0.000000 bad=17280/17280 max_abs_err=1.181e+02
```

以及 `ct11`（N=64，同样 `< NB`）。隔离探针 `pack_test.py` 却一度报告 `pack B mismatching 0` / `packB_ok=True`，造成误导——探针用 `at::full(NaN)` 初始化参考/设备缓冲并带 NaN 豁免，未写入的区域保持 NaN 但比较时被当成“无差异”。该 bug 的失效域是 `cw` 不是 NB 整数倍：除 `N<NB` 外，凡 Np 非 NB 倍数（如 N=264→Np=272、N=1048→Np=1056、N=1168）也会丢最后一个部分 tile；只有 Np 为 NB 整数倍的宽形状（如 N=512、N=1024）才整块写满。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

在 Ascend310B1（dav-m300）上为分组矩阵乘写「fp32 按 tile 打包成 fp16 hi/lo 三个平面，cube 用硬件 Nd2Nz 读」的打包路线。设备端打包器 + 分组 cube 第一次上板后，dev 网格出现两类失败：

- 部分错（`mr≈0.81`）：`t3d:4,256,64,128: FAIL mr=0.816193 bad=24092/131072 max_abs_err=5.443e-02`、`t3d:6,1024,256,512` 等；
- 全错（`mr≈0`）：`t3d:3,144,48,40: FAIL mr=0.000000 bad=17280/17280 max_abs_err=1.181e+02`（这一条属于同一网格里的另一独立根因——SplitPackBEx 窄 N tile 零写入，见本卡〈现象〉补充案例「B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除」；本补充案例只追部分错的平面循环丢失）。

隔离探针（`pack_test.py` 的 stage2：用**宿主机按参考布局打包好的完美平面**直接喂 cube）也复现 `matched=0.819153`，且串行化变体（每步前后 `PIPE_ALL`）结果相同 `matched=0.819153`，排除事件/流水问题；设备打包平面与宿主机平面结果一致（说明打包器在这几个形状上一致，问题在 cube 的计算本体）。误差结构诊断给出：

```
err-structure: norm(err)/norm(g)=2.906e-04  norm(miss)/norm(g)=2.906e-04  corr(err,+miss)=+1.0000
```

其中 `miss = hi·hi − gold`，即误差向量与「只算 hi·hi」的偏差完全同向（相关系数 +1.0000）。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

2_GroupedMatmul 的三维打包路线（v4 的 `GmmV4` packed 分支，KC=256，覆盖 Case 1/2/7/12/18/21/24/37/42 等）在 cube 侧每个 (m-tile, n-tile, k-chunk) 里按三平面 Mmad 顺序 hi·hi → hi·lo → lo·hi 各做一次 Nd2Nz，共 6 次 Nd2Nz/tile（b_hi 与 a_hi 各被读两次），L1 流量 384 KB/tile，是三维打包族相对老路线的主要搬运开销之一（画像：mte2 55–62%、mac 23–30%；Case 12 的 mte2 62%）。Stage 6G 给 packed 分支加了「L1 四平面缓存」并在最终采样里验证：

- 9 个打包契约例相对旧实现全部变快 1.4–8.5%（耗时比 0.915–0.986×），无回归；
- 之前一次抽样的打包例异常回归（Case 37 等）回到正常带内；
- dev packed 10 例（含 KC=256/64、nkc=1/4、N%16 0/≠0、M 尾 300、NT 5/8、2D 均匀/非均匀 offsets、尾行）10/10 PASS，误差与旧实现逐位同。

## 适用场景

- 工程形态：torch raw-launch cube kernel（`dav-m300`，单核），fp32→fp16 hi/lo 平面按 tile 打包（`SplitPackBEx`）后用硬件 Nd2Nz 进 L1。
- API 路径：`BMM::SplitPiece`（向量 Cast/Sub 拆 hi/lo）+ `DataCopy(hp, hc, DataCopyParams{blockCount, blockLen, srcStride, dstStride})`（UB→UB 行复制）+ `DataCopyPad` GM→UB。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（所有用 `DataCopyParams` 做 32 B 块单位行复制的 N 尾打包/搬运路径）。
- 路线优先级：`recommended_fastpath`（N=Ceil16 宽度读入 + 对齐 stride；对齐形状逐字节等价）。
- 不适用/未验证场景：N 为非 16 倍数且不经过 `Ceil16` 宽度路径的其它打包器；`nb` 不是 16 倍数的 tile 宽度未验证；(Np - N) * sizeof(float) > 32 的尾列（如 `N%16=4`、N=1044）不适用本配方（回退或 UB 内补零）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 工程形态：torch raw-launch cube kernel（`dav-m300`，单核）；fp32→fp16 hi/lo 平面按 NB tile 打包（`SplitPackBEx`），块宽按整 NB tile 分段（`c0..c0+cw`）。
- API 路径：`DataCopyPad` UB→GM 的 2D 行复制（`DataCopyExtParams{blockCount=rows, blockLen=NB*2, srcStride=..., dstStride=0}`）+ `DataCopy(hp, hc, DataCopyParams{...})` 压缩行到 `[rows][cw]`。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（所有按 NB tile 分段写 packed 平面、且块宽 `cw` 可能不是 NB 整数倍的打包器）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证场景：`cw` 不是 16 的倍数的分段未验证（本实现 `CW = NBP < 1280 ? NBP : 1280`，恒为 NB 倍数；`cw = min(CW, Np - c0)`）；探针使用 NaN 初始化的比较方式需避免（见坏实践）。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 工程形态：torch raw-launch cube kernel（`dav-m300`，单核）；fp32→fp16 hi/lo 三平面（`NPL=3`）打包路线，`GmmPack` 读 packed 平面 [klen][na] 做 Nd2Nz。
- API 路径：AscendC `DataCopy(..., Nd2NzParams)`、`LoadData`、`Mmad(cL0, aL0, bL0, MmadParams)`（累加到同一 L0C tile）、`Fixpipe`；循环变量 `seq` 用于 L1 双缓冲槽位轮转。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（所有把 N 平面乘积累加进同一 L0C 的 cube 路径）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证场景：只做单平面（NPL=1）的路线不涉及；`serial` 诊断开关只在该 kernel 保留。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- 工程形态：kernel 直调 raw launch，单 AI 核；三维/2D 分组 fp32 矩阵乘的打包路线（B 与 A 已 host 预打包为连续 fp16 高/低平面）。
- API 路径：`DataCopy(L1, GM, Nd2NzParams)`、`LoadData2DParams`、`Mmad`、`Fixpipe<float,float,CFG_ROW_MAJOR>`、`MTE2_MTE1`/`MTE1_MTE2` 令牌（`evPkRdy[2]`/`evPkFree[2]`）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 的 v4 packed 分支；同构分块打包 GEMM 可参考）。
- 路线优先级：`recommended_fastpath`（packed 分支默认启用；所有 packed 契约例均收益）。
- 明确不适用 / 未验证场景：plain 非打包分支（不走该四平面缓存）；N%16≠0 的 packed 仍按既有 Np16 规则；多核；非三维/2D 形状。相关路线：[环形引擎快路径卡](../performance/ring_engine_pack_first_tilekcfast_fast_path.md)（环形族）与 [tiny 快路径卡](../performance/tiny_shape_gmm_tiny_np_ab_stream_k3_mad.md)（小形状专用）。

## 根因

`SplitPackBEx` 把 fp32 slab 读进 UB 后，用 `DataCopyParams` 把 `SplitPiece` 产出的 `hc/lc` 行复制到 `hp/lp`（每行宽 `NBP = NT*NB`，`NB=128`）：

简写示意（逐字原文见下方完整代码）：

```cpp
DataCopy(hp, hc, DataCopyParams{rv, N*2/32, 0, (NBP-N)*2/32});
DataCopy(lp, lc, DataCopyParams{rv, N*2/32, 0, (NBP-N)*2/32});
```

`DataCopyParams` 的 `blockLen`/`srcStride`/`dstStride` 单位是 **32 B 块**（此处每元素 2 B，所以一行 `N` 个 half = `N*2/32 = N/16` 块）。这两个字段是整数块数，要求 `N ≡ 0 (mod 16)`；当 `N % 16 != 0` 时，`N*2/32` 不是整数（或被整除截断），`(NBP-N)*2/32` 也被截断：N=1048 时 `NT = ceil(Ceil16(1048)/128) = 9, NBP = 1152`，`(NBP - N) = 104`，`104 * 2 / 32 = 6.5` 被整数截成 `6` 块（= 192 B）而不是 208 B，于是每一行都少走 16 B，后续行整体错位，打包平面全坏。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

`SplitPackBEx` 对每块宽度 `cw`（本块覆盖的列范围 `[c0, c0+cw)`）按 NB-tile 逐块写回 packed 平面，循环写成：

```cpp
for (int32_t tg = c0 / NB; tg < (c0 + cw) / NB; ++tg) { ... }
```

当 `cw` 不是 NB 的整数倍时，上界 `(c0 + cw) / NB` 向下取整会丢掉最后一个部分 tile。两个临界形态：①`cw < NB`（例：N=40 → `Np = Ceil16(40) = 48`，NT=1、CW=NBP=128、`c0=0, cw=min(CW, Np)=48`，上界 `(0 + 48) / 128 = 0`），循环一次都不执行，整块 B 平面 tile 从未写入 GM（残留初始化/未定义值）；`N=64`（ct11，Np=64）同理。②`cw > NB` 但非整倍数（例：N=264 → `Np=272`、NT=3、CW=384、`cw=min(384, 272)=272`，上界 `(0+272)/128=2`，只写 tg=0,1，丢尾 tile tg=2）；N=1048/1168 等 Np 非 NB 倍数同理。只有 Np 为 NB 整数倍的宽形状才写满全部 tile。

同时，把 `hp/lp` 暂存按 `[rv][cw]` 紧凑写回时，原 `DataCopy` 的 `dstStride=0`，没有把行补齐到 `CW` halves（节距）；改为按 NB tile 写回时源行距应为 `(CW - NB) * 2 / 32` 个 32 B 块、暂存行用 `dstStride = (CW - cw) * 2 / 32` 个 32 B 块补齐到 `CW` 节距，否则最后一个（部分）tile 的源偏移会错位。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

三平面 fp32 精度策略要求每个 k-chunk 对三个平面各做一次 Nd2Nz + LoadData + Mmad（`p = 0,1,2` 分别对应 `A_hi·B_hi`、`A_hi·B_lo`、`A_lo·B_hi`），全部累加进同一个 L0C tile。转录 v36 的 `BmmRaw` 时，把它的双层循环

```cpp
for (kc = 0; kc < chunks; ++kc)
    for (p = 0; p < 3; ++p) { ... aPl[p] ... bPl[p] ... Mmad ... }
```

错压成单层 `for (kc ...)`，并用 `seq % 3` 去选 `aPl[...]`/`bPl[...]` 的平面索引。于是每个 k-chunk 只处理 1 个平面（`kc=0` 时只算 `hi·hi`）；当 `chunks == 1` 时，C 恰好等于 `a_hi·b_hi`。fp16 舍入误差的典型相对量级为 `2^-11 ≈ 4.88e-4`，而 hi·hi 近似与 fp32 结果的相对偏差正好在几个 `1e-4` 量级（本例 `norm(err)/norm(g) = 2.906e-4`，与 `norm(hi·hi − gold)/norm(g)` 完全相等，`corr = +1.0000`）。多 chunk 时每次 k-chunk 仍然只算 1 个平面，因此 `mr≈0.82`（丢失 lo 平面的修正量级约 `1e-1` 的一部分）。这也解释了「串行化变体结果不变」——不是同步问题。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- 旧顺序 hi·hi → hi·lo → lo·hi 每次 mad 前要 Nd2Nz 两个平面：`a_hi` 在第 0、1 次各读一遍，`b_hi` 在第 0、2 次各读一遍 → 每 tile 6 次 Nd2Nz（每次 64 KB）共 384 KB。
- 四平面缓存一次把 `aHi/aLo/bHi/bLo`（4 个 64 KB 平面）装入 L1 的两个槽（每槽 2 平面，L1 `aL1_/bL1_` 各扩到 4×MB×KC / 4×NB×KC halves = 256 KB/256 KB at MB=NB=128、KC=256），后续三次 mad 从 L1 重读，不再回 GM/L2 做 Nd2Nz → 6→4 次 Nd2Nz、384→256 KB/tile（少 128 KB，−33%）；数值路径（hi·hi、hi·lo、lo·hi 的顺序）不变，预期逐位相同。
- 顺序保持：L0A 在 p0→p1 之间保留 aHi（aHi 在 L0A 原地），p2 再载 aLo；bHi/bLo 从 L1 载 L0B；用 `M_MTE1`/`MTE1_M` 令牌保持每次 mad 与下一次 LoadData 的串行，不破坏累加顺序。L1 两槽用 `evPkFree[q]`（MTE1_MTE2，p2 最后一次 LoadData 后 Set）与下一块 `evPkRdy[q]`（MTE2_MTE1，4 次 Nd2Nz 后 Set）交替。

## 判别方法

1. 对齐与非对齐形状对照：`N % 16 == 0` 用相同路径通过、`N % 16 != 0` 全错 ⇒ 查 32 B 块为单位的所有 stride/blockLen 表达式是否要求 N 为 16 的倍数。
2. 看 `DataCopyParams` 公式：凡是 `N*2/32`、`(NBP-N)*2/32` 这类把 half 数除以 16 的字段，在 `N%16!=0` 时必然截断。
3. 先用一个 `N=1048` 的 solo dev 用例复现（`mr=0.000357`），改完后再跑同一个 solo（`mr=0.999968`）与对齐回归。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

1. 用「cw 是 NB 整数倍」与「非整倍数」的形状做对照（含 N<NB 与 Np 非 NB 倍数）：只有非整倍数全错 ⇒ 优先检查按 NB 分段的循环边界是否向下取整丢掉尾 tile。
2. 不要用 NaN 初始化 + NaN 豁免的比较来验收打包器探针——未写入区域会被豁免掩盖；改用 0 初始化并逐 chunk 对比（或校验每个 tile 的指纹/命中位置）。
3. 检查所有 `x / NB`、`(x + y) / NB` 形式的循环/分块计数；凡可能不是 NB 倍数的宽度，上界必须用 `(x + NB - 1) / NB`。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

1. 在**完美数据**上隔离：用宿主机打包好的参考平面直接喂 cube 探针（stage2），若仍复现同样 `matched`，问题在 cube 本体而非打包器/流水。
2. 算误差结构：`norm(err)/norm(g)` 与几种假设误差（漏一个 lo 项、只算 hi·hi）的比值对比，并算 `corr(err, ±miss)`；本例 `corr(err, +miss)=+1.0000`、`norm(err)/norm(g)` 与 `norm(hi·hi−gold)/norm(g)` 同为 `2.906e-04`，直接断定 C = a_hi·b_hi。
3. 检查平面循环：确认每个 k-chunk 内是否真的遍历了 `p = 0,1,2` 三个平面（不要被 `seq % 3` 这种“看起来在用平面号”的写法迷惑，`seq` 用于双缓冲槽位而不是平面）。

## 解决配方

把 fp32 slab 的读入宽度与 UB 内行复制全部改成 `Np = Ceil16(N)`：GM→UB 用 `DataCopyPad` 的 `rightPadding` 补零到 `Np`，`SplitPiece` 在 `rv * Np` 上做，UB→UB 复制的 `blockLen` 用 `Np * 2 / 32`、`dstStride` 用 `(NBP - Np) * 2 / 32`（全部整数）。

**前提**：`DataCopyPad` 的 `rightPadding` 必须满足 `(Np - N) * sizeof(float) <= 32`（`Np - N <= 8` 个 float，dav-m300 实测安全上界 ≤8 个元素，见 [dav-m300 DMA 参数边界卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）。N=1048（`N%16=8`，`Np=1056`，补 8 个 float=32 B）走本配方并通过；N=1044（`N%16=4`，`Np=1056`，补 12 个 float=48 B）超过上限，会在 `DataCopyPad` 触发 MTE illegal，不得走本配方——应回退 plain 路线，或改为只读 `N` 列后在 UB 内清零 `[N, Np)`（`SplitPiece` 仍按 `rv * Np` 处理）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

1. tile 写循环上界改为向上取整：`tg < (c0 + cw + NB - 1) / NB`；
2. `hp/lp` 暂存行按 `CW` 节距补零：`DataCopy(hp, hc, DataCopyParams{rv, cw*2/32, 0, (CW-cw)*2/32})`（`lp` 同）；
3. 每个 tile 的 `DataCopyPad` 源行距改用 `(CW - NB) * 2 / 32`（恒 ≥0）。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

恢复嵌套的两层循环（`for kc { for p }`），Nd2Nz 与 Mmad 使用 `p` 选平面；保持 `seq` 槽位计数与 `l1Set2/mmSet` 令牌逻辑不变。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

1. 把 packed 分支的 L1 缓冲扩成 `4 * MB * KC`（A）与 `4 * NB * KC`（B）halves（默认 MB=NB=128、KC=256 → 各 256 KB）；plain 分支继续用前两个平面（q * MB*KC）。
2. 新增 `evPkRdy[2]`（MTE2_MTE1）与 `evPkFree[2]`（MTE1_MTE2）及 `pkSet[2]`、`pkStep` 状态。
3. 在 packed 分支的每个 kc 循环里：
   - 选 `q = pkStep & 1`；若 `pkSet[q]` 先 `WaitFlag<MTE1_MTE2>(evPkFree[q])`；
   - 对 `aHi/aLo`（源为打包 A 平面，`srcDValue=KC`）与 `bHi/bLo`（源为打包 B 平面，`srcDValue=NB`）各一次 Nd2Nz 进 `aL1s[q*2*MB*KC + ...]`、`bL1s[q*2*NB*KC + ...]`；
   - `Set/Wait MTE2_MTE1(evPkRdy[q])`；随后 p0（aHi·bHi）→ p1（aHi·bLo，aHi 留在 L0A）→ p2（aLo·bHi），数值顺序不变；
   - p2 的最后一次 LoadData 后 `SetFlag<MTE1_MTE2>(evPkFree[q]); pkSet[q] = true; ++pkStep;`。
4. 用 dev packed 10 例与边界 5 例（`off:896,1792,192,5`、`offu:896,1792,192,5,7`、`t3d:2,256,1024,1160`、`t3d:2,256,1280,512`、`t3d:2,512,64,1048`）回归，再跑 msprof asc-only 9 例 / 正式抽样。

## 设计决策

- 选择「按 `Np = Ceil16(N)` 填充宽读入再计算」而不是对每个 `DataCopy` 做尾部特判：所有 stride 变成整数倍，`N%16==0` 时 `Np == N`，对既有对齐形状**逐字节等价**（代码注释与原注释一致说明），不引入回归面。
- `DataCopyPad` 的 `rightPadding` 在 GM→UB 方向单位是元素（fp32 4 B），`{true, 0, Np-N, 0.0f}` 补零；UB 内部行距由 `DataCopyPad` 自动取 `roundup32(blockLen + padding)`，正好等于 `Np*4` 字节的整行。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 用向上取整上界 + 暂存行按 `CW` 节距补零，而不是在 host 侧拒绝 `N < NB` 的形状：窄 N 形状（N=40/64）是合同的一部分，打包路径必须支持；且 `CW = CT*NB` 是 NB 整数倍，`(CW-NB)`/`cw*2/32` 全部是 32 B 块整数。
- `dataCopyPad(hiGm[hb+dst], hp[gg], ...)` 的 `gg = tg*NB - c0` 作为列内偏移，源行距 `CW-NB` 保证第 `tg` 个 tile 的列从暂存行内正确位置取。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 恢复 v36 的 `for kc { for p }` 结构，而不是改单层循环用 `kc*3+p` 之类的算式：两层的 `seq` 计数（L1 双缓冲槽位 `q = seq & 1`）与 `l1Set2/mmSet` 令牌逻辑保持不变，最小改动、不重排事件序列。
- 保留 `serial` 诊断开关（每步 `PIPE_ALL`）供后续隔离事件/数据流问题。
- 备选路线（被否决/未走）：把三平面乘积拼成单次大 K 的 Mmad（K=3K）——需要 L0A/L0B 容量与布局改造，本阶段优先恢复正确性。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- **为什么四平面缓存而不是把所有平面常驻 L1**：L1 总容量 1 MB 级，KC=256、MB=NB=128 时一个槽两平面已 256 KB/侧；双缓冲两槽用满空间。缓存一整个 (m,n,kc) 块的四平面能把 6 次读降为 4 次且不破坏累加顺序。
- **为什么保持 hi·hi、hi·lo、lo·hi 顺序**：与旧 v4 逐位一致的数值行为，减少精度门风险；代价是 aHi 要在 L0A 存留到 p1、bHi 在 p2 重载（L0A/L0B 单平面缓冲），LoadData 次数不变但 Nd2Nz 减少。
- **为什么 plain 分支不动**：plain 路线已有各自的 L1 双缓冲/环逻辑；仅 packed 分支重复读同一操作数两次。
- **被放弃的**：让 A 的 3 平面直接常驻 L1（另见小形状 3 平面 A L1 失败实验，见 [tiny 快路径卡](../performance/tiny_shape_gmm_tiny_np_ab_stream_k3_mad.md) 与 [K3 重复 L1 布局负结果卡](../performance/tiny_shape_gmm_tiny_np_ab_stream_k3_mad.md)，因为 Nd2Nz 读流量 +50% 抵消 LoadData 节省）；把 bHi 也常驻 L0B（L0B 空间不够 3 平面）。

## 系统信息

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；UB 253,952 B。
- 相关文件：`kernel/gmm_kernel_v4.h`（`SplitPackBEx`、`BMM::SplitPiece`）、`kernel/gmm_entries.cpp`（入口 `gmm_v4_f32` 的打包条件）、`dev_check.py`（打包网格用例）。
- 复现/验证工具：`dev_check multi:"t3d:3,512,1024,1048;..."`（solo `N=1048`）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；UB 253,952 B。
- 相关文件：`kernel/gmm_kernel.h`（`SplitPackBG`/`SplitPackBEx` 的 per-tile 写循环）、`kernel/gmm_entries.cpp`（`gmm_f32_pk` / `gmm_f32_pk64` / `gmm_v4_f32` 入口）、`pack_test.py`、`dev_check.py`。
- 复现/验证工具：`dev_check multi:"t3d:3,144,48,40;ct11;..."`、`pack_test.py`。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；L0A/L0B 64 KB，L0C 128 KB，UB 253,952 B。
- 相关文件：`kernel/gmm_kernel.h`（`GmmPack` 的 `for kc { for p }`、`aPl[3]/bPl[3]`）、`kernel/gmm_entries.cpp`（打包入口 `gmm_f32_pk` / `gmm_f32_pk64`）、`pack_test.py`（宿主机/设备平面隔离探针）。
- 复现/验证工具：`pack_test.py`（stage1 packer 对宿主机参考布局 / stage2 宿主机平面跑 cube / stage3 全设备路线）、`dev_check`。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件（工作区 `2_GroupedMatmul_e`）：`kernel/gmm_kernel_v4.h`（`GmmV4` packed 分支）、`gmm_entries.cpp`、`torch_binding.cpp`；驱动 `v4_bundle.sh`、`pack_compare.py`、`final_bundle_b.sh`。
- 证据：`perf/asc_v4pack.json`（9 例 asc-only msprof）、`perf/s6ge2.json`（14 例正式抽样）、构建哈希 `152146f8…`。

## 完整代码

缓冲大小改为按 `Np` 申请（旧）：

```cpp
    pipe.InitBuffer(ubX_, R * N * 4);
    pipe.InitBuffer(ubT_, R * N * 4);
    pipe.InitBuffer(ubHc_, R * N * 2);
    pipe.InitBuffer(ubLc_, R * N * 2);
    pipe.InitBuffer(ubHp_, R * NBP * 2);
    pipe.InitBuffer(ubLp_, R * NBP * 2);
```

改为：

```cpp
    pipe.InitBuffer(ubX_, R * Np * 4);
    pipe.InitBuffer(ubT_, R * Np * 4);
    pipe.InitBuffer(ubHc_, R * Np * 2);
    pipe.InitBuffer(ubLc_, R * Np * 2);
    pipe.InitBuffer(ubHp_, R * NBP * 2);
    pipe.InitBuffer(ubLp_, R * NBP * 2);
```

读入/拆分/行复制块改为（旧）：

```cpp
                if (rv > 0) {
                    DataCopyPad(x, xGm[xb + (static_cast<int64_t>(k0) + r0) * N],
                                DataCopyExtParams{static_cast<uint16_t>(rv), static_cast<uint32_t>(N * 4), 0, 0, 0},
                                DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
                    PipeBarrier<PIPE_ALL>();
                    BMM::SplitPiece(x, t, hc, lc, rv * N);
                    DataCopy(hp, hc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(N * 2 / 32), 0,
                                                    static_cast<uint16_t>((NBP - N) * 2 / 32)});
                    DataCopy(lp, lc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(N * 2 / 32), 0,
                                                    static_cast<uint16_t>((NBP - N) * 2 / 32)});
                    PipeBarrier<PIPE_ALL>();
                }
```

改为（新）：

```cpp
                if (rv > 0) {
                    DataCopyPad(x, xGm[xb + (static_cast<int64_t>(k0) + r0) * N],
                                DataCopyExtParams{static_cast<uint16_t>(rv), static_cast<uint32_t>(N * 4), 0, 0, 0},
                                DataCopyPadExtParams<float>{true, 0, static_cast<uint8_t>(Np - N), 0.0f});
                    PipeBarrier<PIPE_ALL>();
                    BMM::SplitPiece(x, t, hc, lc, rv * Np);
                    DataCopy(hp, hc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(Np * 2 / 32), 0,
                                                    static_cast<uint16_t>((NBP - Np) * 2 / 32)});
                    DataCopy(lp, lc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(Np * 2 / 32), 0,
                                                    static_cast<uint16_t>((NBP - Np) * 2 / 32)});
                    PipeBarrier<PIPE_ALL>();
                }
```

注：`DataCopyPadExtParams<float>{true, 0, static_cast<uint8_t>(Np - N), 0.0f}` 同样受 `(Np - N) * sizeof(float) <= 32` 约束：N=1048（pad=8 float=32 B）走此路径；N=1044（pad=12 float=48 B）不适用，须回退 plain 路线或改为 UB 内补零。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

修复前（verbatim）：

```cpp
                        GmmSplitPiece(x, t, hc, lc, rv * cw);
                        // compact [rv][cw] -> [rows][cw] fp16 (cw multiple of 16: block units exact)
                        DataCopy(hp, hc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(cw * 2 / 32), 0, 0});
                        DataCopy(lp, lc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(cw * 2 / 32), 0, 0});
                        PipeBarrier<PIPE_ALL>();
                    }
                    // one 2D UB -> GM copy per n-tile of this block: rows r0..r0+rows, NB columns,
                    // source gap cw - NB (32 B units), destination contiguous in the packed tile
                    for (int32_t tg = c0 / NB; tg < (c0 + cw) / NB; ++tg) {
                        const int32_t gg = tg * NB - c0;   // column of the tile inside the staged block
                        const int64_t dst = (static_cast<int64_t>(kc) * NT + tg) * KC * NB + static_cast<int64_t>(r0) * NB;
                        DataCopyPad(hiGm[hb + dst], hp[gg],
                                    DataCopyExtParams{static_cast<uint16_t>(rows), static_cast<uint32_t>(NB * 2),
                                                      static_cast<uint32_t>((cw - NB) * 2 / 32), 0, 0});
                        DataCopyPad(loGm[hb + dst], lp[gg],
                                    DataCopyExtParams{static_cast<uint16_t>(rows), static_cast<uint32_t>(NB * 2),
                                                      static_cast<uint32_t>((cw - NB) * 2 / 32), 0, 0});
                    }
                    PipeBarrier<PIPE_ALL>();
```

修复后（verbatim）：

```cpp
                        GmmSplitPiece(x, t, hc, lc, rv * cw);
                        // compact [rv][cw] -> [rows][CW] fp16 (rows padded to the CW pitch with zeros; cw and CW
                        // are multiples of 16: block units exact)
                        DataCopy(hp, hc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(cw * 2 / 32), 0,
                                                        static_cast<uint16_t>((CW - cw) * 2 / 32)});
                        DataCopy(lp, lc, DataCopyParams{static_cast<uint16_t>(rv), static_cast<uint16_t>(cw * 2 / 32), 0,
                                                        static_cast<uint16_t>((CW - cw) * 2 / 32)});
                        PipeBarrier<PIPE_ALL>();
                    }
                    // one 2D UB -> GM copy per n-tile of this block: rows r0..r0+rows, NB columns,
                    // source gap CW - NB (32 B units), destination contiguous in the packed tile
                    for (int32_t tg = c0 / NB; tg < (c0 + cw + NB - 1) / NB; ++tg) {
                        const int32_t gg = tg * NB - c0;   // column of the tile inside the staged block
                        const int64_t dst = (static_cast<int64_t>(kc) * NT + tg) * KC * NB + static_cast<int64_t>(r0) * NB;
                        DataCopyPad(hiGm[hb + dst], hp[gg],
                                    DataCopyExtParams{static_cast<uint16_t>(rows), static_cast<uint32_t>(NB * 2),
                                                      static_cast<uint32_t>((CW - NB) * 2 / 32), 0, 0});
                        DataCopyPad(loGm[hb + dst], lp[gg],
                                    DataCopyExtParams{static_cast<uint16_t>(rows), static_cast<uint32_t>(NB * 2),
                                                      static_cast<uint32_t>((CW - NB) * 2 / 32), 0, 0});
                    }
                    PipeBarrier<PIPE_ALL>();
```

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

修复前（verbatim，单层循环 + `seq % 3` 选平面）：

```cpp
                        for (int32_t kc = 0; kc < chunks; ++kc) {
                            const int32_t k0 = kc * KC;
                            const int32_t klen = GMMin(KC, sa.Kp - k0);
                            const int32_t k1n = klen / C0;
                            const int64_t aOff = static_cast<int64_t>(k0) * rowsP + static_cast<int64_t>(rowPBase + m0) * KC;
                            const int64_t bOff = bGBase + static_cast<int64_t>(k0) * NT * NB
                                               + static_cast<int64_t>(n0 / NB) * KC * NB;
                            const int32_t q = seq & 1;
                            LocalTensor<half> aL1 = aL1s[q * MB * KC];
                            LocalTensor<half> bL1 = bL1s[q * NB * KC];
                            if (sa.serial) {
                                PipeBarrier<PIPE_ALL>();   // diagnostic: fully serialise the plane steps
                            }
                            // the strips (MTE3) of step n-1 have long released the UB tiles -> no UB tokens here.
                            if (l1Set2[q]) {
                                WaitFlag<HardEvent::MTE1_MTE2>(evL1f2[q]);   // Nd2Nz (MTE2) may overwrite L1[q]
                                l1Set2[q] = false;
                            }
                            // A tile [ma][klen] of the packed plane (row pitch KC) -> L1 [klen/16][MB][16]
                            DataCopy(aL1, aPl[seq % 3][aOff],
                                     Nd2NzParams(1, static_cast<uint16_t>(ma), static_cast<uint16_t>(klen), 0,
                                                 static_cast<uint16_t>(KC), static_cast<uint16_t>(MB), 1, 0));
                            // B tile [klen][na] of the packed plane (row pitch NB) -> L1 [na/16][klen][16]
                            DataCopy(bL1, bPl[seq % 3][bOff],
                                     Nd2NzParams(1, static_cast<uint16_t>(klen), static_cast<uint16_t>(na), 0,
                                                 static_cast<uint16_t>(NB), static_cast<uint16_t>(klen), 1, 0));
                            SetFlag<HardEvent::MTE2_MTE1>(evNz[q]);
                            WaitFlag<HardEvent::MTE2_MTE1>(evNz[q]);
                            // L0 single-buffered: the next LoadData waits for the previous mad to finish reading it
                            if (mmSet) {
                                WaitFlag<HardEvent::M_MTE1>(evMM1);
                            }
                            mmSet = true;
                            for (int32_t gg = 0; gg < ng; ++gg) {
                                LoadData(bL0[gg * 16 * C0], bL1[gg * klen * C0],
                                         LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0,
                                                          static_cast<uint16_t>(ng - 1), true, 0));
                            }
                            for (int32_t i = 0; i < mGroups; ++i) {
                                LoadData(aL0[i * k1n * 16 * C0], aL1[i * 16 * C0],
                                         LoadData2DParams(0, static_cast<uint8_t>(k1n),
                                                          static_cast<uint16_t>(MB / 16), 0, 0, false, 0));
                            }
                            SetFlag<HardEvent::MTE1_MTE2>(evL1f2[q]);
                            l1Set2[q] = true;
                            SetFlag<HardEvent::MTE1_M>(evAM);
                            SetFlag<HardEvent::MTE1_M>(evBM);
                            WaitFlag<HardEvent::MTE1_M>(evAM);
                            WaitFlag<HardEvent::MTE1_M>(evBM);
                            MmadParams mpA(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * 16),
                                           static_cast<uint16_t>(klen), 0, 0, seq == 0);
                            Mmad(cL0, aL0, bL0, mpA);
                            // no PipeBarrier<PIPE_M>: the M_MTE1 token orders the next LoadData (v34 fact)
                            SetFlag<HardEvent::M_MTE1>(evMM1);
                            if (sa.serial) {
                                PipeBarrier<PIPE_ALL>();
                            }
                            ++seq;
                        }
```

修复后（verbatim，恢复双层循环）：

```cpp
                        for (int32_t kc = 0; kc < chunks; ++kc) {
                          for (int32_t p = 0; p < 3; ++p) {
                            const int32_t k0 = kc * KC;
                            const int32_t klen = GMMin(KC, sa.Kp - k0);
                            const int32_t k1n = klen / C0;
                            const int64_t aOff = static_cast<int64_t>(k0) * rowsP + static_cast<int64_t>(rowPBase + m0) * KC;
                            const int64_t bOff = bGBase + static_cast<int64_t>(k0) * NT * NB
                                               + static_cast<int64_t>(n0 / NB) * KC * NB;
                            const int32_t q = seq & 1;
                            LocalTensor<half> aL1 = aL1s[q * MB * KC];
                            LocalTensor<half> bL1 = bL1s[q * NB * KC];
                            if (sa.serial) {
                                PipeBarrier<PIPE_ALL>();   // diagnostic: fully serialise the plane steps
                            }
                            // the strips (MTE3) of step n-1 have long released the UB tiles -> no UB tokens here.
                            if (l1Set2[q]) {
                                WaitFlag<HardEvent::MTE1_MTE2>(evL1f2[q]);   // Nd2Nz (MTE2) may overwrite L1[q]
                                l1Set2[q] = false;
                            }
                            // A tile [ma][klen] of the packed plane (row pitch KC) -> L1 [klen/16][MB][16]
                            DataCopy(aL1, aPl[p][aOff],
                                     Nd2NzParams(1, static_cast<uint16_t>(ma), static_cast<uint16_t>(klen), 0,
                                                 static_cast<uint16_t>(KC), static_cast<uint16_t>(MB), 1, 0));
                            // B tile [klen][na] of the packed plane (row pitch NB) -> L1 [na/16][klen][16]
                            DataCopy(bL1, bPl[p][bOff],
                                     Nd2NzParams(1, static_cast<uint16_t>(klen), static_cast<uint16_t>(na), 0,
                                                 static_cast<uint16_t>(NB), static_cast<uint16_t>(klen), 1, 0));
                            SetFlag<HardEvent::MTE2_MTE1>(evNz[q]);
                            WaitFlag<HardEvent::MTE2_MTE1>(evNz[q]);
                            // L0 single-buffered: the next LoadData waits for the previous mad to finish reading it
                            if (mmSet) {
                                WaitFlag<HardEvent::M_MTE1>(evMM1);
                            }
                            mmSet = true;
                            for (int32_t gg = 0; gg < ng; ++gg) {
                                LoadData(bL0[gg * 16 * C0], bL1[gg * klen * C0],
                                         LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0,
                                                          static_cast<uint16_t>(ng - 1), true, 0));
                            }
                            for (int32_t i = 0; i < mGroups; ++i) {
                                LoadData(aL0[i * k1n * 16 * C0], aL1[i * 16 * C0],
                                         LoadData2DParams(0, static_cast<uint8_t>(k1n),
                                                          static_cast<uint16_t>(MB / 16), 0, 0, false, 0));
                            }
                            SetFlag<HardEvent::MTE1_MTE2>(evL1f2[q]);
                            l1Set2[q] = true;
                            SetFlag<HardEvent::MTE1_M>(evAM);
                            SetFlag<HardEvent::MTE1_M>(evBM);
                            WaitFlag<HardEvent::MTE1_M>(evAM);
                            WaitFlag<HardEvent::MTE1_M>(evBM);
                            MmadParams mpA(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * 16),
                                           static_cast<uint16_t>(klen), 0, 0, seq == 0);
                            Mmad(cL0, aL0, bL0, mpA);
                            // no PipeBarrier<PIPE_M>: the M_MTE1 token orders the next LoadData (v34 fact)
                            SetFlag<HardEvent::M_MTE1>(evMM1);
                            if (sa.serial) {
                                PipeBarrier<PIPE_ALL>();
                            }
                            ++seq;
                          }  // p
                        }
```

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

补丁要点（verbatim，`gmm_kernel_v4.h` 的 packed 分支）：

```cpp
        // 2 L1 sets x (hi + lo) planes each for the packed route's cached-operand path (aL1 256 KB, bL1 256 KB
        // at MB=NB=128, KC=256); the plain route keeps using the first two planes (q * MB*KC / q * NB*KC).
        pipe.InitBuffer(aL1_, 4 * MB * KC * sizeof(half));
        pipe.InitBuffer(bL1_, 4 * NB * KC * sizeof(half));
```

```cpp
        TEventID evFM = pipe.AllocEventID<HardEvent::FIX_M>();
        TEventID evPkRdy[2];
        evPkRdy[0] = pipe.AllocEventID<HardEvent::MTE2_MTE1>();
        evPkRdy[1] = pipe.AllocEventID<HardEvent::MTE2_MTE1>();
        TEventID evPkFree[2];
        evPkFree[0] = pipe.AllocEventID<HardEvent::MTE1_MTE2>();
        evPkFree[1] = pipe.AllocEventID<HardEvent::MTE1_MTE2>();
        bool pkSet[2] = {false, false};
        int32_t pkStep = 0;
        bool fixSet = false;
```

```cpp
                    if (sa.packed && sa.nzOK) {
                      // Packed route with L1 operand-plane cache: load the four distinct planes of this
                      // (m-tile, n-tile, k-chunk) ONCE per chunk (4 Nd2Nz = 256 KB instead of 6 Nd2Nz = 384 KB:
                      // a_hi / b_hi were previously Nd2Nz-read twice), into one of two L1 sets (q = step & 1).
                      // Cube order stays hi*hi, hi*lo, lo*hi: a_hi stays in L0A from p0 to p1, b_hi is reloaded
                      // for p2 (L0A/L0B are single-plane buffers at MB/NB=128, KC=256). Tokens: evPkRdy (MTE2_MTE1)
                      // set after the 4 Nd2Nz and waited before the first LoadData; evPkFree (MTE1_MTE2) set after
                      // p2's last LoadData and waited before the next Nd2Nz into the same set.
                      for (int32_t kc = 0; kc < chunks; ++kc) {
                        const int32_t q = pkStep & 1;
                        const int32_t k0 = kc * KC;
                        const int32_t klen = BMM::BMMin(KC, SK - k0);
                        const int32_t k1n = klen / C0;
                        const int32_t kw = k1n * C0;
                        const int32_t nq = ng * C0;
                        const int64_t aOff = aBase + static_cast<int64_t>(k0) * MpG +
                                             static_cast<int64_t>(m0) * KC;
                        const int64_t bOff = bBase + static_cast<int64_t>(k0) * sa.NT * NB +
                                             static_cast<int64_t>(n0 / NB) * KC * NB;
                        LocalTensor<half> aHiL1 = aL1s[q * 2 * MB * KC];
                        LocalTensor<half> aLoL1 = aL1s[q * 2 * MB * KC + MB * KC];
                        LocalTensor<half> bHiL1 = bL1s[q * 2 * NB * KC];
                        LocalTensor<half> bLoL1 = bL1s[q * 2 * NB * KC + NB * KC];
                        if (pkSet[q]) {
                            WaitFlag<HardEvent::MTE1_MTE2>(evPkFree[q]);
                            pkSet[q] = false;
                        }
                        DataCopy(aHiL1, aPl[0][aOff],
                                 Nd2NzParams(1, static_cast<uint16_t>(ma), static_cast<uint16_t>(kw), 0,
                                             static_cast<uint16_t>(KC), static_cast<uint16_t>(MB), 1, 0));
                        DataCopy(aLoL1, aPl[2][aOff],
                                 Nd2NzParams(1, static_cast<uint16_t>(ma), static_cast<uint16_t>(kw), 0,
                                             static_cast<uint16_t>(KC), static_cast<uint16_t>(MB), 1, 0));
                        DataCopy(bHiL1, bPl[0][bOff],
                                 Nd2NzParams(1, static_cast<uint16_t>(kw), static_cast<uint16_t>(nq), 0,
                                             static_cast<uint16_t>(NB), static_cast<uint16_t>(kw), 1, 0));
                        DataCopy(bLoL1, bPl[1][bOff],
                                 Nd2NzParams(1, static_cast<uint16_t>(kw), static_cast<uint16_t>(nq), 0,
                                             static_cast<uint16_t>(NB), static_cast<uint16_t>(kw), 1, 0));
                        SetFlag<HardEvent::MTE2_MTE1>(evPkRdy[q]);
                        WaitFlag<HardEvent::MTE2_MTE1>(evPkRdy[q]);
```

## 性能影响

纯正确性修复；`N%16==0` 的形状与修复前逐字节等价，无性能变化。放宽后 `N%16≠0` 的 3D 大 N 形状可用打包路线（在同一会话的正式抽样中，该族相对旧 plain 路线有收益；参照：`gmm_v4` plain 路线；来源平台：310b）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

纯正确性修复；窄 N 形状从不可用变为可用（在后续轮次这些形状走打包/自适应路线）。对 `N ≥ NB` 的形状，`(c0+cw+NB-1)/NB` 与原整除上界相同（cw 为 NB 倍数），不改变它们的代码路径与耗时。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

纯正确性修复；三平面循环恢复后，相对「单平面（只算 hi·hi）」的错误实现 N× 指令（3 次 Nd2Nz/Mmad 而不是 1 次）回到设计代价。整个打包路线的抽样相对上一版 v2 融合路线约 1.1x（14 例抽样合成；参照：v2 `gmm_f32_fs` 路线；来源平台：310b）。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- msprof asc-only 9 个 packed 契约例（同一旧 .so 对照）：新实现对旧实现耗时比 0.915–0.986×（1.4–8.5% 更快），无任何例变慢；最大收益 Case 18（0.915×）与 Case 42（0.941×）（参照：同一旧 .so 实现；来源平台：310b）。
- 最终 14 例正式抽样（含 5 个 p64 例）：打包族 9 例 asc 对 full6f 旧值均在 0.90–0.98× 内（无 >8% 回归；参照：full6f 旧实现；来源平台：310b）。
- 流量账：6→4 次 Nd2Nz/tile、384→256 KB/tile（−33%）；剩余瓶颈在前置拆分与标量开销（收益小于 33% 流量上限）。

## 预防

- 用 `DataCopyParams`（32 B 块单位）做行复制前，确认行宽（元素数 × 元素字节 / 32）为整数；不满足时先把数据补到 32 B 对齐宽度。
- 放宽任何 `% 16 == 0`/`% 8 == 0` 形状条件时，必须补一个「真正不满足旧约束」的最小形状用例（本例 N=1048），不能只测恰好对齐的 N=1168。
- 把 `DataCopyExtParams`（字节单位）与 `DataCopyParams`（32 B 块单位）的字段单位写进注释，避免混用。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 所有按 tile 对齐的分段循环上界用 ceil 除法，不要用整除；特别是外部形状可能小于一个 tile 时。
- 探针用 0 初值并逐 chunk 比较 / 校验指纹；禁止 NaN 豁免（会把「未写入」当成「无差异」）。
- 对每个打包器改动至少覆盖 N < NB、N 非 16 倍数、多 chunk 三类形状。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 从已有模板类转录嵌套循环时逐层核对循环边界与索引含义：`seq`（双缓冲槽位轮转）与「平面号 p」是两个不同变量，不能互相替代。
- 任何三平面/hi-lo 拆分的实现都要做「完美数据 + 误差结构」隔离：用 `corr(err, hi·hi−gold)` 一类的诊断在无盘点多轮的情况下一枪定位。
- 探针要按 stage 隔离（打包器 / 宿主机平面 / 全设备），一次确认问题在哪一层。

## 验证信号

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `dev_check` 的实测输出。

- 修复前：`t3d:3,512,1024,1048: FAIL mr=0.000357 bad=1609154/1609728 max_abs_err=9.400e+02`；同网格对齐形状 `t3d:3,512,1024,12528: PASS mr=0.999968`、`off:600,2048,2072,4: PASS mr=0.999920`、`t3d:2,32,64,48: PASS mr=1.000000`、`ct0: PASS mr=1.000000`（来源平台：310b；证据等级：tool_observed）。
- 修复后 solo：`t3d:3,512,1024,1048: PASS mr=0.999968 bad=52/1609728 max_abs_err=4.429e-04 DEV_CHECK_ALL_PASS`（来源平台：310b；证据等级：tool_observed）。
- 修复后回归网格（`s6d8d`）：`t3d:3,512,1024,12528 / t3d:3,512,1024,1168 / ct0 / t3d:3,40,72,56 / t3d:2,32,64,48` 全 PASS，`DEV_CHECK_ALL_PASS`（来源平台：310b；证据等级：tool_observed）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `dev_check` / `pack_test.py` 的实测输出。

- 修复前：`t3d:3,144,48,40: FAIL mr=0.000000 bad=17280/17280 max_abs_err=1.181e+02`；同批 `off:200,80,128,10: PASS mr=1.000000`、`t3d:6,256,256,512: PASS mr=1.000000`；探针输出 `packB_ok=True`（NaN 豁免掩盖）（来源平台：310b；证据等级：tool_observed）。
- 修复后（`v3t11`）：`t3d:3,144,48,40: PASS mr=1.000000 bad=0/17280 max_abs_err=2.316e-05`、`ct11: PASS mr=1.000000 bad=0/9216 max_abs_err=8.382e-05`、`off:200,80,128,10: PASS mr=1.000000 bad=0/25600`、`off:96,64,128,6: PASS`、`t3d:6,256,256,512: PASS mr=1.000000`，`DEV_CHECK_ALL_PASS`（来源平台：310b；证据等级：tool_observed）。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `pack_test.py` / `dev_check` 的实测输出。

- 修复前：`pack_test` 对宿主机打包平面 `matched=0.819153`（串行变体同）；误差结构 `norm(err)/norm(g)=2.906e-04 = norm(miss)/norm(g)`，`corr(err,+miss)=+1.0000`（`miss = hi·hi − gold`）；dev `t3d:4,256,64,128: FAIL mr=0.816193 bad=24092/131072 max_abs_err=5.443e-02`（来源平台：310b；证据等级：tool_observed）。
- 修复后：探针所有 4 个形状（含多组 2D）在宿主机打包平面上 `matched=1.000000`（`cube on HOST-packed planes: matched=1.000000`，`cube on HOST-packed planes (SERIAL): matched=1.000000`）；`err-structure: norm(err)/norm(g)=1.832e-07`（来源平台：310b；证据等级：tool_observed）。
- 修复后设备打包平面在单 chunk 形状上也 `matched=1.000000`；多 chunk 的设备平面仍受另一条打包器错位问题影响（见本卡主文〈现象〉的 `N % 16 != 0` 打包 `blockLen` 截断 与本卡〈验证信号〉补充案例「B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除」）（来源平台：310b；证据等级：tool_observed）。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

以下信号来自 310B 的 `v4_bundle.sh`（dev + msprof asc-only）与 `perf_chunked` 正式抽样。

- dev packed 网格 10 例 `DEV_CHECK_ALL_PASS`，误差与旧实现逐位同（`t3d:2,256,256,512` max 1.044e-04、`t3d:2,256,1024,1168` mr=0.999972 bad=17、`t3d:16,512,64,128` max 4.361e-05，覆盖 KC=256/64、nkc=1/4、N%16 0/≠0、M 尾 300、NT 5/8、2D 均匀/非均匀 offsets、尾行）。（来源平台：310b；证据等级：tool_observed）
- msprof asc-only 9 例（`perf/asc_v4pack.json`）：新/旧耗时比 0.982/0.935/0.956/0.969/0.915/0.978/0.959/0.986/0.941（1–42 中的 1/2/7/12/18/21/24/37/42），全部更快、无回归。（来源平台：310b；证据等级：tool_observed）
- 默认分发回归 12 例 + 5 次逐位 repeat 全 PASS（ALL_BITWISE_SAME=True）；边界 5 例（含 nkc=7、N%16=8、KC=64+N%16=8）全 PASS。（来源平台：310b；证据等级：tool_observed）

## 失效边界

- 本卡覆盖的是 `DataCopyParams` 32 B 块单位导致的行错位；`N` 尾部的 cube 要求（B Nd2Nz 读 `ceil16(na)` 列、Fixpipe 只写 `na` 列）已在该路径成立，但 N 极宽时仍需单独确认打包器 UB 足迹（见 [UB 足迹卡](../runtime/aicore_507015_b_packer_ub_footprint_overflow.md)）；同属 `SplitPackBEx` 的窄 N 零写入问题见本卡〈失效边界〉补充案例「B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除」。
- 未在 `NB` 不是 16 倍数的模板实例上验证。
- 本卡的 `Np = Ceil16(N)` + `rightPadding` 配方要求 `(Np - N) * sizeof(float) <= 32`（dav-m300 float `rightPadding` 安全上界 ≤8 元素，见 [dav-m300 DMA 参数边界卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）：N=1048（`N%16=8`，pad=8 float=32 B）适用并通过；N=1044（`N%16=4`，pad=12 float=48 B）会在 `DataCopyPad` 报 MTE illegal，不适用，须回退 plain 路线或改为只读 `N` 列后在 UB 内清零到 `Np`。
- 未决项：无（N=1048 真 `N%16≠0` 的 solo 用例已闭环）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 本卡只解决「B 打包器在 cw 非 NB 整数倍时丢尾 tile（含 N<NB 的零写入）」；同轮发现的「A 打包器 chunk≥1 写错位（内容整体 −c×16 行，机制未定位）」是独立问题，当时通过 host 端收紧 `nkc==1` 规避，不在本补充案例范围。
- 未在 `cw` 非 16 倍数的分段上验证。同属 `SplitPackBEx` 的另外两个独立根因见本卡主文〈现象〉的 `N % 16 != 0` 打包 `blockLen` 截断 与 [UB 足迹超限卡](../runtime/aicore_507015_b_packer_ub_footprint_overflow.md)。
- 未决项：无（窄 N 两例已闭环）。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 本补充案例只覆盖「平面循环丢失」这一类；设备侧多 chunk A 打包器的行错位（见本卡主文〈现象〉的 `N % 16 != 0` 打包 `blockLen` 截断）、B 打包器 N<NB 的零写入（见本卡〈失效边界〉补充案例「B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除」）是独立根因，均已并入本卡对应案例。
- 只在 3 平面（NPL=3）fp32 路线验证。
- 未决项：无。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- 只对 packed 分支（B/A 已预打包成连续平面）有效；plain 分支不适用。
- L1 预算：四平面双槽在 MB=NB=128、KC=256 下已用 256 KB/侧；更大的 MB/NB/KC 会超 L1 预算，需要缩 tile 或只缓存一侧。
- p2 必须从 L1 重载 bHi，p0→p1 保留 aHi 在 L0A；若 L0A/L0B 多平面缓冲可用可进一步减少 LoadData，但本次开发未做。
- 未验证场景：多核、KC 更大、N%16≠0 + 宽 N 的其他组合之外、非 fp32 路线。
- 未决项：收益小于流量账上限（33%），剩余瓶颈（前置拆分/标量/uB 打包）未在本卡处理；`evPkFree` 在 p2 最后一次 LoadData 后置位，若未来重排 mad 顺序需重新核对令牌边界。

## 坏实践

- 以为「平面已零填充到 NB tile 宽」就足够放宽 `N % 16 == 0`，忽略中间 `DataCopy(hp, hc, DataCopyParams)` 的块单位 stride 隐含的 16 对齐要求。
- 只用一个实际 `N%16==0` 的「非对齐代表例」（N=1168）验证放宽条件，导致真非对齐形状上线即全错。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 分段循环用整除上界，在 `cw` 非 NB 整数倍时丢掉最后一个（部分）tile；当 `N < tile` 时甚至退化为 0 次执行。
- 用 `at::full(NaN)` 初始化设备/参考缓冲并做 NaN 豁免比较，使「从未写入」的区域被判成“mismatch 0”，掩盖了这个 bug 多轮。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 重构时把双层循环「化简」为单层并引入 `seq % 3` 选平面，把状态量（槽位）误当平面索引；这类错误在只有 1 个 k-chunk 的形状上恰好表现为“只算了 hi·hi”，容易被误读为精度策略问题。
- 面对部分错/全错先在事件同步上多轮试错，而未先做宿主机完美数据的隔离与误差结构诊断。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- 保持 6 次 Nd2Nz/tile 的三平面循环：a_hi/b_hi 各被重复读一次，多 128 KB/tile 的 L1 搬运。
- 为了少 LoadData 把 a_hi 复制成 3 平面 L1：Nd2Nz 读流量 +50%，实测更慢。
- 缓存扩展时忘了给 L1 双槽加 `MTE1_MTE2` 归还令牌（`evPkFree`）：下一块 Nd2Nz 会覆盖正在被 LoadData 读的 L1 槽。

## 误诊

- 首测误以为 N=1168 已覆盖 `N%16≠0`（实际 `1168 % 16 == 0`），把路径判断成“放宽可行”；直到换成真正 `%16 != 0` 的 N=1048 才暴露 `blockLen` 截断（`agent_reported` 的“放宽已通”结论被推翻）。

### 补充案例：B 打包器 cw 非 NB 倍数丢尾 tile — 循环上界整除

- 探针一度给出 `pack B mismatching 0` / `packB_ok=True`，让“B 打包器全对、只有 A 打包器错”的结论保持了很久；实际探针的 NaN 豁免掩盖了 B tile 未写入（`agent_reported` 的探针结论不成立）。

### 补充案例：高低位三平面只算了 hi·hi — kc×plane 双层循环被压成单层

- 初始怀疑是「cube 的 Nd2Nz 步未落地（后续步读零）」或打包读回问题（`agent_reported` 的“打包/读回/同步”方向）；宿主机完美平面探针同样 `0.819` 且 `corr=+1.0000`，证明是平面循环本身丢失，不是流水或打包器。

### 补充案例：V4 打包路线 L1 四平面缓存（Nd2Nz 6→4）

- 曾把三维打包族慢主要归因于「B 平面重复读」，但改完四平面缓存收益只有 1.4–8.5%（小于 33% 流量账），画像显示前置拆分/标量掉占比也很大；最终收益以 msprof 实测为准。
