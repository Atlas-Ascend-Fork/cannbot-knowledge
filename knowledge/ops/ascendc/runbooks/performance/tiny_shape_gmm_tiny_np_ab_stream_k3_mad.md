---
type: "Runbook"
title: "310b 小形状专用 gmm_tiny_np 与两条被否路线"
description: "310b 小形状快路径：A‖B 连续流一次拆分、TPipe-free、Nd2Nz ndNum=2、K≤64 折 K3 单 mad（相对旧分发约 0.31×）；同轮纯向量外积（慢 1.3–39×）与 K3 重复 L1 布局（ev 7/8 例慢 1.03–1.78×）两条路线实测更慢，已否决。"
tags: [task.implementation, task.optimization, task.design, topic.compute.composite, topic.programming_model.execution_unit.cube, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# 310b 小形状专用 gmm_tiny_np 与两条被否路线

## 现象

2_GroupedMatmul 的 8 个小形状契约用例（0/3/4/11/14/47/48/49）在旧分发（gmm_v5 环形判别不过 → gmm_v4 打包/plain）里几乎全部是固定开销：数据量很小（A+B fp32 7 KB–360 KB，C 1.5–64 KB），画像显示 scalar 82%、mac 2%，旧实现走完串行搬运链与多个 PIPE_ALL。这些用例里 K≤64 的有 7 个（0/3/4/14/47/48/49），K=128 的 1 个（11）；现有三平面 fp32 精度路线不能省——CPU 模拟显示单 fp16 平面在 3/11/47/49 上 matched≈0.80 不过门，三平面（AhiBhi+AhiBlo+AloBhi）8 例全 1.0。

专用快路径迭代到最终态后：K≤64 走 `gmm_tiny_np`（TPipe-free、A‖B 连续流 CH=24576 一次拆分、Nd2Nz ndNum=2 合并、K3 单 mad、去 pad 工作区与 pad 补零），K=128（Case 11）走 `gmm_tiny`（GM 平面 + 硬件 Nd2Nz 的 barrier 版）。最终正式采样（两次干净新标签）8 例几何平均耗时约为旧分发的 0.31×（每例快 1.5–5.5×）；8 例中 5 例达到交付目标线（0/3/4/11/14），47/48/49 仍低于（固定标量/同步链已接近微内核的地板，见失效边界）。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

在 Ascend310B1（dav-m300）上优化 8 个小形状（A+B 仅 7 KB–360 KB、C 1.5–64 KB；旧路线单次调用设备时间在几微秒到几十微秒级、scalar 管线占 80%+）。为了同时避开 fp16 hi/lo 拆分、L1/L0 分形搬运的固定开销，写了一个「候选 C」：纯向量 fp32 分组矩阵乘，无 cube、无拆分、无 L1/L0，按行外积累积：

```
out[m][:] = sum_k A[m,k] * B[k,:]   （N 宽 fp32 Axpy，A[m,k] 用 GetValue 标量读）
```

dev 校验三条路线（GM+Nd2Nz、UB→L1 strip、纯向量）都在 8 个契约小形状 + 6 个 dev 形状上全过（`mr=1.000000`，20 次逐位相同，`DEV_TINY_ALL_PASS`）。同一锁会话、同一构建、asc-only 正式口径 msprof 三路线并排测后，纯向量路线**每个用例都慢于 GM+Nd2Nz 路线**，而且差距随规模迅速拉大，因此否决。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

Ascend310B1（dav-m300）的小形状专用快路径把三平面 hi/lo 累加折成单个 `Mmad(k=3K)`（K3 单 mad）：`A' = [Ahi | Ahi | Alo]`（3 个 k 段）、`B' = [Bhi ; Blo ; Bhi]`（3 个 k 段），单 tile 一次 mad 完成 `Ahi·Bhi + Ahi·Blo + Alo·Bhi`，去掉每 tile 2 个 `PipeBarrier<PIPE_M>` 与 2 个 mad。为继续减少 LoadData 指令，又试了「K3 拼接 L1 布局」：A 的 L1 按组放 3 段 `[Ahi][Ahi][Alo]`（每段 `[kBlock][mg][16]`，共 `3*mg*K` halves），B 的 L1 按 nBlock 放 `[3 segments][K][16]`（`dstNzC0Stride=3K`），使 A 每个 mGroup 只需 1 次 LoadData（repeat `3*k1n`）、B 每个 nBlock 只需 1 次 LoadData。

dev 校验全过（`DEV_TINY_ALL_PASS`），但同一锁会话的 asc-only 正式口径 A/B 显示**多数例变慢**：

- ev 路线：8 例中 7 例慢于 s6g6（ct48 约 1.78x、ct3 约 1.21x、ct47 约 1.08x、ct4 约 1.07x、ct0 约 1.06x、ct14 约 1.06x、ct49 约 1.03x），ct11 略快（约 0.95x）；参照：s6g6 3-mad 双平面路线；来源平台：310b。
- gm 路线：4 例变慢（ct3 约 1.19x、ct48 约 1.15x、ct4 约 1.07x、ct47 约 1.05x），3 例略快（ct0 约 0.99x、ct14 约 0.97x、ct49 约 0.96x），ct11 持平（约 1.00x）。
- 原因（实测+算术）：为了把 `Ahi` 在 L1 里重复出现（A 段 `[Ahi][Ahi][Alo]`），Nd2Nz 必须把 hi 多读一遍进 L1，A 平面 Nd2Nz 读流量约 +50%（ct48 多出约 63 KB）；而这次省下的 mte1（LoadData）本来只占每 tile 很小一部分（画像中远小于 mte2 搬运时间），不值得。已回退到 s6g6 的 3-mad 双平面布局。

## 适用场景

- 工程形态：kernel 直调 raw launch，单 AI 核；极小 M/N/K 的 fp32 分组矩阵乘（含 2D offsets 与 3D 无 offsets）。
- API 路径：`DataCopyPad`（GM↔UB）、`Cast(CAST_RINT)/Cast(CAST_NONE)/Sub`、`Duplicate`、`DataCopy`（Nd2Nz，`ndNum=2` 用 `srcNdMatrixStride/dstNzMatrixStride` 合并 hi+lo 两平面）、`LoadData`、`Mmad`（K3 单 mad）、`Fixpipe<float,float,CFG_ROW_MAJOR>`、直接 `LocalTensor(TPosition, offset, size)` 构造（无 TPipe）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 小形状专用快路径；shape guard：fp32、K%16==0、N%16==0、K,N≤128、G≤16、L1 平面 ≤1e6 B、L0C 输出 ≤32768 float）。
- 路线优先级：`recommended_fastpath`（命中 guard 的小形状走 `gmm_tiny_np`/`gmm_tiny`；其余回退 `gmm_auto` → 环形族）。
- 明确不适用 / 未验证场景：K>128 或 N>128、G>16、三平面 fp16 不能满足精度的 dtype、K%16/N%16 不齐；47/48/49 仍未达到交付目标线（本次开发未解决）。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 工程形态：torch raw-launch kernel（`dav-m300`，单核）；小形状分组矩阵乘（K≤128，N≤128，G≤16）的路线选型。
- API 路径：`LocalTensor::GetValue`（UB 标量读）、向量 `Axpy`/`Muls`/`Add`、`DataCopyPad` GM↔UB；`use_tiny_vec` 守卫（UB 字节上界 ≤240000）。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（小形状 fp32 矩阵乘的纯向量路线）。
- 路线优先级：`banned`（小形状采用 GM+Nd2Nz 或 K3 单 mad 的 `gmm_tiny`/`gmm_tiny_np` 路线）。
- 不适用/未验证场景：更大规模（本方案向量算力必然更低，未继续测）；SIMT 路线未在此轮尝试。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 工程形态：torch raw-launch cube kernel（`dav-m300`，单核）；小形状专用路线（K≤64 的 `gmm_tiny`/`gmm_tiny_ev`）；性能尝试与否决。
- API 路径：`DataCopy(..., Nd2NzParams)` 写入 L1 拼接布局（`dstNzC0Stride=3K`、`dstNzMatrixStride`）、`LoadData`（`LoadData2DParams` repeat `3*k1n`）、`Mmad`（k=3K）。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（所有试图用 L1 内重复平铺换 LoadData 指令减少的 cube kernel）。
- 路线优先级：`banned`（保留 3-mad 双平面布局）。
- 不适用/未验证场景：K>64 的小形状（走 `TinyCubeMulti` 3 段 mad，不适用）；更大 M/N 形状未测。

## 根因

- **三平面是精度硬约束**：fp32 输入被拆成 fp16 hi/lo，输出做 `AhiBhi + AhiBlo + AloBhi`（3 个乘积都进同一 fp32 累加）。只保留单 fp16 平面时大数被截断，CPU 模拟 matched≈0.80（3/11/47/49），不过门；三平面后 8 例 matched 全 1.0、最大绝对误差 3e-5–4.4e-4。
- **K3 单 mad**：三个乘积本是同一 K 维上的三个分段。把 `A' = [Ahi | Ahi | Alo]`（3 个 k 段）、`B' = [Bhi ; Blo ; Bhi]`（3 个 k 段）沿 K 拼接，`C = A' @ B' = Ahi·Bhi + Ahi·Blo + Alo·Bhi` 可用**一次** `Mmad(k=3K)` 完成；K≤64 时 3K≤192≤256，单 tile L0A = mgt×3K ≤128×192=24576 halves、L0B = 3K×N ≤24576 halves，均 ≤32768。这样每 tile 去掉 2 个 `PipeBarrier<PIPE_M>` 和 2 次 mad（3 个累加 mad 之间必须加 M 屏障，见 [L0C 冲突卡](../runtime/l0c_back_to_back_mmad_0x26_conflict.md)；单 mad 直接绕开），同步点大减。
- **A‖B 连续流一次拆分**：`hi = [A_hi | B_hi]`、`lo = [A_lo | B_lo]`，`sizeA = rows*K`、`nTot = sizeA + G*K*N`，环工作区 `planeGap = nTot`；拆分按 A‖B 流位置分块（CH=24576 floats），跨 A/B 边界至多 2 次 load，每块向量链后**每个平面只写 1 次**（2 次写/块），不再有 combined/noncombined 两套写入路径；`t` 缓冲用 TSUB=13312 子块残差减法（x 不再被覆盖）。A 尾部非 16 对齐的 overread 落进 B 平面区域、输出行被 Fixpipe `mOut=Mg` 丢弃，所以不需要 pad16 间隙。
- **Nd2Nz 多矩阵合并**：`Nd2NzParams.ndNum=2`，`srcNdMatrixStride`（元素）= 两平面间距（A 或 B 的平面尺寸）、`dstNzMatrixStride`=mg*K 或 K*N，把每组 A 的 hi+lo、B 的 hi+lo 各用 1 次 Nd2Nz 搬入 L1（Nd2Nz 调用数 4G→2G）；`planeGap` 超 65535 时（如 ct11）回退两次单调用。
- **无 TPipe（np 变体）**：不建 TPipe，直接按字节偏移构造 UB/L1/L0 的 `LocalTensor`（UB 布局 `x[CH f32]=98304 B | t[TSUB f32]=53248 B | h/l[CH half]=49152 B×2 | offs=128 B`，总计 249984 B ≤ 253952 B），事件 id 固定 0，`InitSocState()` + 末尾显式 `PipeBarrier<PIPE_ALL>()` 替代析构屏障；相对 TPipe 版在多个例子上稳定快约 6–30%（单次调用固定开销的差值，见 np 对 ev 的配对对照）。
- **零填充删除的论证**：Fixpipe 只写 `mOut=Mg` 行，Mmad 的 mgt-Mg 多余行只影响被丢弃的输出；Nd2Nz 的 nValue=mg 最多读到 rows+15，仍在分配平面内 → combined 路径的 gap `Duplicate`、pad DataCopyPad、zu 零行填充可删。
- **向量拆分同步**：初版用 `MTE2_V/V_MTE3/MTE3_V` 但漏了 `MTE3_MTE2`（V 读完 x 后下一 MTE2 才能覆写 x）；间歇性错值。修法是加 `MTE3_MTE2` 令牌（每 chunk Set、下一 chunk Wait）并保留 V 管线内 3 个 `PipeBarrier<PIPE_V>`；随后 s6g2 也先用 `PIPE_ALL` 版本验证过数据流。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 标量读瓶颈：Axpy 逐元素需要 `A[m,k]`，每次经 `LocalTensor<float>::GetValue` 从 UB 标量读，实测单次标量 UB 读为数十纳秒量级（微基准观测量，来源平台 310b；同战役另一个算子的 amax 探针同量级）。每组的标量读次数为 `Mg*K`，小形状里这成为主要成本，且随 M/K 线性增长。
- 向量算力：N 宽 Axpy 的向量工作量也不小（N=32 到 128 的向量 op 每次数十 ns 级），叠加标量读与每行写回，整体远慢于「一次 Nd2Nz 进 L1 + 3 次 Mmad + Fixpipe」的 cube 路线。
- 没有拆分/搬运固定开销只是理论上省；实测路线对照表直接否定了这个方向：

| 用例 | GM+Nd2Nz 路线（相对） | 纯向量路线（相对） |
|---|---|---|
| ct0 | 1x | 约 1.3x 慢 |
| ct3 | 1x | 约 2.5x 慢 |
| ct4 | 1x | 约 11.5x 慢 |
| ct11 | 1x | 约 25.6x 慢 |
| ct14 | 1x | 约 6.3x 慢 |
| ct47 | 1x | 约 17x 慢 |
| ct48 | 1x | 约 39x 慢 |
| ct49 | 1x | 约 7.2x 慢 |

（表中为同一锁会话 asc-only 正式口径的成对相对比较，参照：同会话 `gmm_tiny` GM 路线；来源平台：310b；原始读数见 manifest。）

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 3 段 L1 布局要求 A 的 hi 平面在 L1 中出现两次（`[Ahi][Ahi][Alo]`），Nd2Nz 读入的源数据量从 2 平面（Ahi+Alo）变为 3 段等价量，A 的读流量约 +50%（实测 ct48 多约 63 KB）。
- mte1（LoadData）在小形状里本来每 tile 只占很小一部分（画像证据），是次要项；用 +50% 的 Nd2Nz 流量（主要搬运项）换 LoadData 指令数减少，净亏；B 侧的 `dstNzC0Stride=3K` 也拉大了 L1 条带跨距，进一步降低搬运效率。
- 该结论与「K3 单 mad 本身有效」不冲突：K3 单 mad 去掉了 2 个 mad 与 2 个 PIPE_M 屏障（收益明显），而 K3L1 的 L1 重复布局只是额外的搬运代价。

## 解决配方

1. 写一个形状 guard（host Python + binding 同条件）：fp32、K%16==0、N%16==0、K,N≤128、G≤16、L1 平面 ≤1e6 B、L0C ≤32768 float；命中时按 K≤64 → `gmm_tiny_np`，K>64 → `gmm_tiny`；其余走 `gmm_auto`。
2. 拆分：A‖B 流按 CH=24576 分块读进 UB x；`Cast(h,x,RINT)` 后按 TSUB=13312 子块做 `Cast(t,h,NONE)→Sub(t,x,t)→Cast(l,t,RINT)`；每块 `V_MTE3` 后每个平面写 1 次；`MTE3_MTE2` 令牌保证下一块读不覆写 x。
3. L1 装载：A 平面与 B 平面各用 `Nd2NzParams(ndNum=2, ...)` 一次搬 hi+lo；nValue=mg=Ceil16(ma)。
4. cube：K≤64 用 `TinyCubeK3`（A'=三段、B'=三段，单 `Mmad(k=3K)`），否则 `TinyCubeMulti`（三 mad，之间 `PipeBarrier<PIPE_M>`）；按 L0A/L0B 32K halves 容量贪心分批，批次内一次 LoadData 与一次 Mmad/Fixpipe。
5. 收尾：Fixpipe 只写 `mOut=ma`；2D 模式 `offsets[-1]` 之后的行用 UB 零逐行写 0；末尾 `PipeBarrier<PIPE_ALL>()`。
6. 用 `dev_tiny_all`（8 契约 + 6 dev，多条路由各 20 次逐位）与 `final_repeat20` 验证确定性，再跑正式采样。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

`kernel/gmm_kernel_tiny_vec.h`（`GMMT::GmmTinyVec`）：每组把 `A_g`（Mg×K）和 `B_g`（K×N）连续读进 UB；对每个输出行 m 用 N 宽 Axpy 累加；最后一次 2D `DataCopyPad` 写回 GM。入口 `gmm_tiny_vec` + binding `use_tiny_vec`（tiny 守卫 + UB 字节上界 `(maxMg*(K+N) + K*N + N)*4 ≤ 240000`）。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

在 `kernel/gmm_kernel_tiny.h` 的 `TinyCubeK3` 之后插入 `TinyCubeK3L1`（A L1 3 段、B L1 3 段，`bPlane3 = 3*K*N`），并在 `GmmTiny`/`GmmTinyEv` 的 K≤64 分支改调它；`gmm_entries.cpp`/`torch_binding.cpp` 的 guard 同步放宽。回退方式：删除 `TinyCubeK3L1` helper、恢复 L1 分配与 K3 3-mad 调用、恢复 guard；源 md5 回到 s6g6 构建状态（`dist/libgmm_npu.so` 恢复为 `7bbc7c04…`）。

## 设计决策

- **为什么专用 tiny kernel 而不是继续优化通用路线**：这些小例里通用路线的固定开销（标量等待、多段 PIPE_ALL、多次事件）占绝对主导；专用 kernel 把「三段拆 + 一次 Nd2Nz 多矩阵 + 单 mad + 单次 Fixpipe」压到最少同步点。
- **为什么 K≤64 用 K3 单 mad、K=128 用 `gmm_tiny`（三 mad）**：K3 要求 3K≤256，K=128 时 3K=384 超 L0A/L0B 容量；K=128（Case 11）用 GM 平面 + Nd2Nz 的 `gmm_tiny` 更快。
- **为什么小形状不是纯向量外积**：纯向量路线实测全线更慢（相对 GM 路线约 1.3–39×，见本卡〈设计决策〉补充案例「小形状纯向量 fp32 外积 — 全线更慢（banned）」），放弃；UB→L1 strip 直写在多数例更慢（1.2–1.9×），放弃；K3 重复 L1 布局（Ahi 复制成 3 段 L1）多 50% Nd2Nz 读流量，实测慢 1.2–1.8×，回退（见本卡〈设计决策〉补充案例「K3 拼接 L1 重复布局 — 多 50% 流量更慢」）；3 平面 A L1 布局同样慢 2–14%（ct14 离群 +53%），回退。
- **为什么去 TPipe**：TPipe prologue + destructor 合计占小例固定开销的显著部分（cycles 分段探针）；直接构造 LocalTensor 省掉这段。
- **为什么保留 `gmm_tiny`（GM barrier 版）**：K=128 用三 mad 版本比 ev/np 版更快（约为 ev/np 版的 0.77×/0.84×；参照：`gmm_tiny_ev` / `gmm_tiny_np` 路线；来源平台：310b）；最终分发按 K 选择。
- **为什么用 `gmm_tiny_ev` 的令牌链而不是 PIPE_ALL**：早期的 PIPE_ALL 版数据流正确但较慢；补齐依赖的令牌版（`MTE2_V`/`V_MTE2`/`V_MTE3`/`MTE3_V`/`MTE3_MTE2`）在多次重复中逐位一致，最终 np 版在此基础上演化。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 该路线被**保留为候选并上板实测后否决**：dev 全过且 20 次逐位相同，说明语义可行；否决依据是同一锁会话三路线并排的正式口径读数，而不是未经验证的推断。
- 对照路线胜出原因：`gmm_tiny`（GM 平面 + 硬件 Nd2Nz + 3-mad / K3 单 mad）把计算交给 cube、向量只做拆分，固定同步链更短；纯向量路线把所有计算压在标量+向量，标量读 `GetValue` 每行 K 次，不划算。
- 备选（后续采用）：小形状最终用 `gmm_tiny_np`（K≤64，去 TPipe、A‖B 连续流、K3 单 mad）与 `gmm_tiny`（K=128，GM barrier 路线），见本卡主文〈设计决策〉的 gmm_tiny_np/gmm_tiny 快路径；K3 重复 L1 布局的另一条被否路线见本卡〈设计决策〉补充案例「K3 拼接 L1 重复布局 — 多 50% 流量更慢」。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 实测后否决并回退，未合入最终树；读数存 `perf/ab_k3l1_s6g7_{tiny,ub,ev}.json` 留档。
- 教训：在搬运受限的小形状里，先看画像里各管线占比（mte1/LoadData 只占很小一部分，mte2 才是大头），再决定优化对象；用增加主要搬运流量的方式减少次要指令，通常净亏。
- 后续方向（已采用）：`gmm_tiny_np`（去 TPipe、A‖B 连续流一次拆分 + 一次拼接矩阵乘、Nd2Nz 多矩阵合并，见本卡主文〈设计决策〉的 gmm_tiny_np/gmm_tiny 快路径）把拆分写回次数和 Nd2Nz 调用数降下来，而不是复制平面；同轮另一条被否路线见本卡〈设计决策〉补充案例「小形状纯向量 fp32 外积 — 全线更慢（banned）」。

## 系统信息

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件（工作区 `2_GroupedMatmul_d`）：`kernel/gmm_kernel_tiny.h`（`TinyCubeMulti`/`TinyCubeK3`/`GmmTiny`）、`gmm_kernel_tiny_ev.h`、`gmm_kernel_tiny_np.h`、`gmm_kernel_tiny_ub.h`、`gmm_kernel_tiny_vec.h`、`gmm_kernel_tiny_probe.h`；`kernel/gmm_entries.cpp`、`torch_binding.cpp`、`model_new_ascendc.py`（`_tiny_route`）。
- 驱动：`dev_tiny_all.py`、`final_repeat20.py`、`probe_cycle.py`、`ab_routes.sh`；补丁 `patches/tiny_fastpath.diff`。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；UB 253,952 B；小形状数据量 A+B 7 KB–360 KB。
- 相关文件：`kernel/gmm_kernel_tiny_vec.h`（候选 C）、`kernel/gmm_entries.cpp`（`gmm_tiny_vec`）、`torch_binding.cpp`（`use_tiny_vec`/`gmm_tiny_vec`）、`dev_tiny_all.py`、`ab_routes.sh`、`perf/ab_vec.json`。
- 对照路线文件：`kernel/gmm_kernel_tiny.h`（GM+Nd2Nz）、`kernel/gmm_kernel_tiny_ub.h`（UB→L1 strip，另一被否决路线）。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；UB 253,952 B。
- 相关文件：`kernel/gmm_kernel_tiny.h`（`TinyCubeK3` / 新增后回退的 `TinyCubeK3L1`）、`kernel/gmm_kernel_tiny_ev.h`、`kernel/gmm_entries.cpp`、`torch_binding.cpp`、`ab_routes.sh`、`perf/ab_k3l1_s6g7_{tiny,ub,ev}.json`。
- 对照构建：s6g6（`7bbc7c04…`，3-mad 双平面 + 事件拆分）、s6g7（K3L1 实验构建 `17611f50…`）。

## 完整代码

K3 单 mad 的三段装载与单次 Mmad/Fixpipe（verbatim，`gmm_kernel_tiny.h` 的 `TinyCubeK3` 节选）：

```cpp
__aicore__ inline void TinyCubeK3(TPipe* pPipe, GlobalTensor<float> cGm,
    int32_t G, int32_t N, int32_t K,
    const int32_t* gStart, const int32_t* gRows, const int32_t* gMg,
    const int64_t* gAOff, const int64_t* gBOff,
    LocalTensor<half> aL1, LocalTensor<half> bL1,
    LocalTensor<half> aL0, LocalTensor<half> bL0, LocalTensor<float> cL0)
{
    const int32_t k1n = K >> 4;
    const int32_t ng = N >> 4;
    const int32_t k3 = 3 * K;
    const int64_t bPlane = static_cast<int64_t>(K) * N;
    TEventID ev1M = pPipe->AllocEventID<HardEvent::MTE1_M>();
    TEventID evMF = pPipe->AllocEventID<HardEvent::M_FIX>();
    TEventID evM1 = pPipe->AllocEventID<HardEvent::M_MTE1>();
    int32_t tG[64], tM0[64], tMa[64], tCOff[64];
    int32_t nT = 0;
    int64_t cRun = 0;
    for (int32_t g = 0; g < G; ++g) {
        const int32_t Mg = gRows[g];
        for (int32_t m0 = 0; m0 < Mg; m0 += 128) {
            const int32_t ma = TMin(128, Mg - m0);
            const int32_t mgt = TCeil16(ma);
            tG[nT] = g;
            tM0[nT] = m0;
            tMa[nT] = ma;
            tCOff[nT] = static_cast<int32_t>(cRun);
            cRun += static_cast<int64_t>(mgt) * N;
            ++nT;
        }
    }
    bool mmPend = false;
    int32_t ti = 0;
    while (ti < nT) {
        int32_t ct[64];
        int32_t bt[64];
        int32_t e = ti;
        int32_t aTot = 0;
        int32_t bTot = 0;
        while (e < nT) {
            const int32_t mgt = TCeil16(tMa[e]);
            const int32_t aNeed = 3 * mgt * K;
            const int32_t bNeed = 3 * static_cast<int32_t>(bPlane);
            if (e > ti && (aTot + aNeed > 32768 || bTot + bNeed > 32768)) {
                break;
            }
            ct[e - ti] = aTot;
            bt[e - ti] = bTot;
            aTot += aNeed;
            bTot += bNeed;
            ++e;
        }
        if (mmPend) {
            WaitFlag<HardEvent::M_MTE1>(evM1);
            mmPend = false;
        }
        for (int32_t q = 0; q < e - ti; ++q) {
            const int32_t idx = ti + q;
            const int32_t g = tG[idx];
            const int32_t m0 = tM0[idx];
            const int32_t ma = tMa[idx];
            const int32_t mgt = TCeil16(ma);
            const int32_t mGroups = mgt >> 4;
            const int32_t mgAll = gMg[g];
            // A' segments: t=0 hi, t=1 hi, t=2 lo
            for (int32_t t = 0; t < 3; ++t) {
                const int32_t pA = (t == 2) ? 1 : 0;
                const int64_t aL1p = gAOff[g] + static_cast<int64_t>(pA) * mgAll * K;
                for (int32_t i = 0; i < mGroups; ++i) {
                    LoadData(aL0[static_cast<uint32_t>(ct[q] + (i * 3 * k1n + t * k1n) * 256)],
                             aL1[static_cast<uint32_t>(aL1p + (m0 / 16 + i) * 256)],
                             LoadData2DParams(0, static_cast<uint8_t>(k1n),
                                              static_cast<uint16_t>(mgAll >> 4), 0, 0, false, 0));
                }
            }
            // B' segments: t=0 hi, t=1 lo, t=2 hi
            for (int32_t t = 0; t < 3; ++t) {
                const int32_t pB = (t == 1) ? 1 : 0;
                const int64_t bL1p = gBOff[g] + static_cast<int64_t>(pB) * bPlane;
                if (ng <= k1n) {
                    for (int32_t gg = 0; gg < ng; ++gg) {
                        LoadData(bL0[static_cast<uint32_t>(bt[q]
                                                           + (t * k1n * ng + gg) * 256)],
                                 bL1[static_cast<uint32_t>(bL1p + gg * K * 16)],
                                 LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0,
                                                  static_cast<uint16_t>(ng - 1), true, 0));
                    }
                } else {
                    for (int32_t j = 0; j < k1n; ++j) {
                        LoadData(bL0[static_cast<uint32_t>(bt[q]
                                                           + ((t * k1n + j) * ng) * 256)],
                                 bL1[static_cast<uint32_t>(bL1p + j * 256)],
                                 LoadData2DParams(0, static_cast<uint8_t>(ng),
                                                  static_cast<uint16_t>(k1n), 0, 0, true, 0));
                    }
                }
            }
        }
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        for (int32_t q = 0; q < e - ti; ++q) {
            const int32_t idx = ti + q;
            const int32_t ma = tMa[idx];
            const int32_t mgt = TCeil16(ma);
            const int32_t cOff = tCOff[idx];
            MmadParams mp(static_cast<uint16_t>(mgt), static_cast<uint16_t>(N),
                          static_cast<uint16_t>(k3), 0, 0, true);
            Mmad(cL0[static_cast<uint32_t>(cOff)], aL0[static_cast<uint32_t>(ct[q])],
                 bL0[static_cast<uint32_t>(bt[q])], mp);
        }
        if (e < nT) {
            SetFlag<HardEvent::M_MTE1>(evM1);
            mmPend = true;
        }
        SetFlag<HardEvent::M_FIX>(evMF);
        WaitFlag<HardEvent::M_FIX>(evMF);
        for (int32_t q = 0; q < e - ti; ++q) {
            const int32_t idx = ti + q;
            const int32_t g = tG[idx];
            const int32_t m0 = tM0[idx];
            const int32_t ma = tMa[idx];
            const int32_t mgt = TCeil16(ma);
            const int32_t cOff = tCOff[idx];
            FixpipeParamsM300 fp(static_cast<uint16_t>(N), static_cast<uint16_t>(ma),
                                 static_cast<uint16_t>(mgt), static_cast<uint32_t>(N), false);
            Fixpipe<float, float, CFG_ROW_MAJOR>(cGm[static_cast<int64_t>(gStart[g] + m0) * N],
                                                 cL0[static_cast<uint32_t>(cOff)], fp);
        }
        ti = e;
    }
}

```

`gmm_tiny_np` 的 A‖B 连续流与 TPipe-free 布局（verbatim，`gmm_kernel_tiny_np.h` 的 `GmmTinyNp::Run` 节选）：

```cpp
__aicore__ inline void GmmTinyNp::Run(const Args& s)
{
    constexpr int32_t CH = 24576;
    constexpr int32_t TSUB = 13312;
    InitSocState();
    const int64_t bPlane = static_cast<int64_t>(s.K) * s.N;
    const int64_t sumMg = (s.mode == 1) ? static_cast<int64_t>(s.G) * TCeil16(s.M3)
                                        : static_cast<int64_t>(s.rows) + 16 * s.G;
    const int64_t l0cFloats = (s.mode == 1)
        ? static_cast<int64_t>(s.G) * TCeil16(s.M3) * s.N
        : (static_cast<int64_t>(s.rows) + 16 * s.G) * s.N;
    const uint32_t aL1Bytes = static_cast<uint32_t>(((4 * sumMg * s.K) + 511) / 512 * 512);
    const uint32_t bL1Bytes = static_cast<uint32_t>(((4 * static_cast<int64_t>(s.G) * s.K * s.N) + 511) / 512 * 512);
    // Direct LocalTensor construction at exact byte offsets (each hardware pool starts at 0); no TPipe
    // object -> no M_MTE1 pre-set waits / destructor barrier (explicit PIPE_ALL below).
    // UB: x[CH f32] | t[TSUB f32] | h[CH half] | l[CH half] | offs[32 i32] = 249984 B.
    constexpr uint32_t UB_XO = 0;
    constexpr uint32_t UB_TO = 98304;    // CH * 4
    constexpr uint32_t UB_HO = 151552;   // UB_TO + TSUB * 4
    constexpr uint32_t UB_LO = 200704;   // UB_HO + CH * 2
    constexpr uint32_t UB_OO = 249856;   // UB_LO + CH * 2
    const uint32_t UB_TOTAL = 249984;
    LocalTensor<uint8_t> ubBase(TPosition::VECCALC, 0, UB_TOTAL);
    LocalTensor<half> aL1(TPosition::A1, 0, static_cast<uint32_t>(aL1Bytes / 2));
    LocalTensor<half> bL1(TPosition::B1, aL1Bytes, static_cast<uint32_t>(bL1Bytes / 2));
    LocalTensor<half> aL0(TPosition::A2, 0, 32768);
    LocalTensor<half> bL0(TPosition::B2, 0, 32768);
    LocalTensor<float> cL0(TPosition::CO1, 0, static_cast<uint32_t>(l0cFloats));

    const int64_t nA = static_cast<int64_t>(s.rows) * s.K;
    const int64_t sizeA = nA;   // stream layout: [A rows][B rows], no pad gap (overread rows discarded)
    const int64_t sizeB = static_cast<int64_t>(s.G) * s.K * s.N;
    const int64_t nTot = sizeA + sizeB;
    const int64_t planeGap = nTot;   // distance (halves) between the hi and lo planes in GM
    // stream-position workspace: hi plane [A rows | B rows], lo plane [A rows | B rows]
    GM_ADDR hiBase = s.wPtr;
    GM_ADDR aHiP = hiBase;
    GM_ADDR bHiP = hiBase + sizeA * 2;
    GM_ADDR loBase = hiBase + nTot * 2;
    GM_ADDR aLoP = loBase;
    GM_ADDR bLoP = loBase + sizeA * 2;
```

拆分循环（verbatim，`GmmTinyNp::Run` 节选）：

```cpp
    // Chunked stream split over A||B: every chunk writes one contiguous slice of each hi/lo plane.
    bool firstChunk = true;
    for (int64_t pos = 0; pos < nTot; pos += CH) {
        const int32_t cnt = static_cast<int32_t>((nTot - pos < CH) ? (nTot - pos) : CH);
        if (!firstChunk) {
            WaitFlag<HardEvent::MTE3_MTE2>(ev32_);
        }
        firstChunk = false;
        if (pos < nA) {
            const int64_t inA = (nA - pos < cnt) ? (nA - pos) : cnt;
            DataCopyPad(x, aGm[pos], DataCopyExtParams{1, static_cast<uint32_t>(inA * 4), 0, 0, 0},
                        DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
            if (inA < cnt) {
                DataCopyPad(x[static_cast<uint32_t>(inA)], bGm[0],
                            DataCopyExtParams{1, static_cast<uint32_t>((cnt - inA) * 4), 0, 0, 0},
                            DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
            }
        } else {
            DataCopyPad(x, bGm[pos - nA], DataCopyExtParams{1, static_cast<uint32_t>(cnt * 4), 0, 0, 0},
                        DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
        }
        SetFlag<HardEvent::MTE2_V>(ev2V_);
        WaitFlag<HardEvent::MTE2_V>(ev2V_);
        Cast(h, x, RoundMode::CAST_RINT, static_cast<uint32_t>(cnt));
        PipeBarrier<PIPE_V>();
        for (int32_t off = 0; off < cnt; off += TSUB) {
            const int32_t sc = ((cnt - off) < TSUB) ? (cnt - off) : TSUB;
            Cast(t, h[static_cast<uint32_t>(off)], RoundMode::CAST_NONE, static_cast<uint32_t>(sc));
            PipeBarrier<PIPE_V>();
            Sub(t, x[static_cast<uint32_t>(off)], t, static_cast<uint32_t>(sc));
            PipeBarrier<PIPE_V>();
            Cast(l[static_cast<uint32_t>(off)], t, RoundMode::CAST_RINT, static_cast<uint32_t>(sc));
            if (off + TSUB < cnt) {
                PipeBarrier<PIPE_V>();
            }
        }
        SetFlag<HardEvent::V_MTE3>(evV3_);
        WaitFlag<HardEvent::V_MTE3>(evV3_);
        DataCopyPad(aHiGm[pos], h, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
        DataCopyPad(aLoGm[pos], l, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
        SetFlag<HardEvent::MTE3_MTE2>(ev32_);
    }
```

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

完整候选实现（verbatim，`kernel/gmm_kernel_tiny_vec.h`；含文件头注释中对标量 `GetValue` 成本约 30 ns/次的微基准估计）：

```cpp
/**
 * gmm_kernel_tiny_vec.h — Stage 6G candidate C: pure-vector fp32 grouped matmul for the tiny shapes
 * (no cube, no hi/lo split, no L1/L0; fp32 Axpy accumulation in UB).
 *
 * Per group: A_g (Mg x K) and B_g (K x N) load contiguous into UB; for each output row m:
 *   out[m][:] = sum_k A[m,k] * B[k,:]   (N-wide fp32 Axpy, scalar A[m,k] via GetValue)
 * then one 2D DataCopyPad writes the Mg rows to GM.
 *
 * Host guard (use_tiny_vec): the tiny guard + (maxMg*(K+N) + K*N + N)*4 <= 240000 bytes of UB.
 * This candidate is measured against the cube routes to decide; the scalar GetValue traffic
 * (Mg*K per group) is expected to bound it on this part (cost per UB scalar read is ~30 ns,
 * 3_MatmulBothTrans amax probe).
 */
#ifndef GMM_KERNEL_TINY_VEC_H
#define GMM_KERNEL_TINY_VEC_H

#include "lib/matmul_intf.h"
#include "kernel_tiling/kernel_tiling.h"
#include "kernel_operator.h"
#include "gmm_kernel_tiny.h"

namespace GMMT {

class GmmTinyVec {
public:
    struct Args {
        int32_t mode = 0;
        int32_t rows = 0;
        int32_t M3 = 0;
        int32_t N = 0;
        int32_t K = 0;
        int32_t G = 0;
        GM_ADDR offsPtr = {};
        GM_ADDR aPtr = {};
        GM_ADDR bPtr = {};
        GM_ADDR cPtr = {};
        GM_ADDR wPtr = {};
    };

    __aicore__ void Run(const Args& s);

private:
    TBuf<TPosition::VECCALC> ubA_;
    TBuf<TPosition::VECCALC> ubB_;
    TBuf<TPosition::VECCALC> ubO_;
    TBuf<TPosition::VECCALC> ubZ_;
    TBuf<TPosition::VECCALC> ubOffs_;
};

__aicore__ inline void GmmTinyVec::Run(const Args& s)
{
    TPipe pipe;
    const int64_t clipRows = (s.mode == 1) ? static_cast<int64_t>(s.M3) : static_cast<int64_t>(s.rows);
    const int64_t aElems = clipRows * s.K;
    const int64_t bElems = static_cast<int64_t>(s.K) * s.N;
    const int64_t oElems = clipRows * s.N;
    pipe.InitBuffer(ubA_, static_cast<uint32_t>(aElems * 4));
    pipe.InitBuffer(ubB_, static_cast<uint32_t>(bElems * 4));
    pipe.InitBuffer(ubO_, static_cast<uint32_t>(oElems * 4));
    pipe.InitBuffer(ubZ_, static_cast<uint32_t>(s.N * 4));
    pipe.InitBuffer(ubOffs_, 128);

    GlobalTensor<float> aGm, bGm, cGm;
    GlobalTensor<int32_t> offsGm;
    aGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(s.aPtr));
    bGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(s.bPtr));
    cGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(s.cPtr));
    offsGm.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(s.offsPtr));

    LocalTensor<float> ubA = ubA_.Get<float>();
    LocalTensor<float> ubB = ubB_.Get<float>();
    LocalTensor<float> ubO = ubO_.Get<float>();
    LocalTensor<float> ubZ = ubZ_.Get<float>();
    LocalTensor<int32_t> offsUb = ubOffs_.Get<int32_t>();

    if (s.mode == 0) {
        DataCopyPad(offsUb, offsGm, DataCopyExtParams{1, static_cast<uint32_t>(s.G * 4), 0, 0, 0},
                    DataCopyPadExtParams<int32_t>{false, 0, 0, 0});
        PipeBarrier<PIPE_ALL>();
    }

    int64_t rowBase = 0;
    for (int32_t g = 0; g < s.G; ++g) {
        const int64_t rowEnd = (s.mode == 0) ? static_cast<int64_t>(offsUb.GetValue(static_cast<uint32_t>(g)))
                                             : static_cast<int64_t>(g + 1) * s.M3;
        const int32_t Mg = static_cast<int32_t>(rowEnd - rowBase);
        const int32_t startRow = static_cast<int32_t>(rowBase);
        rowBase = rowEnd;
        if (Mg <= 0) {
            continue;
        }
        DataCopyPad(ubA, aGm[static_cast<int64_t>(startRow) * s.K],
                    DataCopyExtParams{1, static_cast<uint32_t>(Mg * s.K * 4), 0, 0, 0},
                    DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
        DataCopyPad(ubB, bGm[static_cast<int64_t>(g) * bElems],
                    DataCopyExtParams{1, static_cast<uint32_t>(bElems * 4), 0, 0, 0},
                    DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
        PipeBarrier<PIPE_ALL>();
        Duplicate(ubO, 0.0f, static_cast<uint32_t>(Mg * s.N));
        PipeBarrier<PIPE_V>();
        for (int32_t m = 0; m < Mg; ++m) {
            LocalTensor<float> row = ubO[static_cast<uint32_t>(m * s.N)];
            for (int32_t k = 0; k < s.K; ++k) {
                const float a = ubA.GetValue(static_cast<uint32_t>(m * s.K + k));
                Axpy(row, ubB[static_cast<uint32_t>(k * s.N)], a, s.N);
            }
        }
        PipeBarrier<PIPE_ALL>();
        DataCopyPad(cGm[static_cast<int64_t>(startRow) * s.N], ubO,
                    DataCopyExtParams{static_cast<uint16_t>(Mg), static_cast<uint32_t>(s.N * 4), 0, 0, 0});
        PipeBarrier<PIPE_ALL>();
    }
    if (rowBase < s.rows) {
        Duplicate(ubZ, 0.0f, static_cast<uint32_t>(s.N));
        PipeBarrier<PIPE_ALL>();
        for (int64_t r = rowBase; r < s.rows; ++r) {
            DataCopyPad(cGm[r * s.N], ubZ, DataCopyExtParams{1, static_cast<uint32_t>(s.N * 4), 0, 0, 0});
        }
    }
    PipeBarrier<PIPE_ALL>();
}

}  // namespace GMMT

#endif  // GMM_KERNEL_TINY_VEC_H

```

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

完整尝试实现（verbatim，`kernel/gmm_kernel_tiny.h` 的 `TinyCubeK3L1`，K≤64 的 K3 拼接 L1 单 mad cube）：

```cpp
// K3 single-mad cube for the concatenated L1 layout (K <= 64):
//   A L1 per group: 3 segments [Ahi][Ahi][Alo], each [kBlock][mg][16]  (size 3*mg*K halves)
//   B L1 per group: per nBlock [3 segments][K rows][16]                 (size 3*K*N halves)
// -> A LoadData: ONE call per mGroup (repeat 3*k1n, srcStride mg/16);
//    B LoadData: ONE call per nBlock (repeat 3*k1n, srcStride 1, dstGap ng-1).
__aicore__ inline void TinyCubeK3L1(TPipe* pPipe, GlobalTensor<float> cGm,
    int32_t G, int32_t N, int32_t K,
    const int32_t* gStart, const int32_t* gRows, const int32_t* gMg,
    const int64_t* gAOff, const int64_t* gBOff,
    LocalTensor<half> aL1, LocalTensor<half> bL1,
    LocalTensor<half> aL0, LocalTensor<half> bL0, LocalTensor<float> cL0)
{
    const int32_t k1n = K >> 4;
    const int32_t ng = N >> 4;
    const int32_t k3 = 3 * K;
    const int64_t bPlane3 = 3 * static_cast<int64_t>(K) * N;
    TEventID ev1M = pPipe->AllocEventID<HardEvent::MTE1_M>();
    TEventID evMF = pPipe->AllocEventID<HardEvent::M_FIX>();
    TEventID evM1 = pPipe->AllocEventID<HardEvent::M_MTE1>();
    int32_t tG[64], tM0[64], tMa[64], tCOff[64];
    int32_t nT = 0;
    int64_t cRun = 0;
    for (int32_t g = 0; g < G; ++g) {
        const int32_t Mg = gRows[g];
        for (int32_t m0 = 0; m0 < Mg; m0 += 128) {
            const int32_t ma = TMin(128, Mg - m0);
            const int32_t mgt = TCeil16(ma);
            tG[nT] = g;
            tM0[nT] = m0;
            tMa[nT] = ma;
            tCOff[nT] = static_cast<int32_t>(cRun);
            cRun += static_cast<int64_t>(mgt) * N;
            ++nT;
        }
    }
    bool mmPend = false;
    int32_t ti = 0;
    while (ti < nT) {
        int32_t ct[64];
        int32_t bt[64];
        int32_t e = ti;
        int32_t aTot = 0;
        int32_t bTot = 0;
        while (e < nT) {
            const int32_t mgt = TCeil16(tMa[e]);
            const int32_t aNeed = 3 * mgt * K;
            const int32_t bNeed = static_cast<int32_t>(bPlane3);
            if (e > ti && (aTot + aNeed > 32768 || bTot + bNeed > 32768)) {
                break;
            }
            ct[e - ti] = aTot;
            bt[e - ti] = bTot;
            aTot += aNeed;
            bTot += bNeed;
            ++e;
        }
        if (mmPend) {
            WaitFlag<HardEvent::M_MTE1>(evM1);
            mmPend = false;
        }
        for (int32_t q = 0; q < e - ti; ++q) {
            const int32_t idx = ti + q;
            const int32_t g = tG[idx];
            const int32_t m0 = tM0[idx];
            const int32_t ma = tMa[idx];
            const int32_t mgt = TCeil16(ma);
            const int32_t mGroups = mgt >> 4;
            const int32_t mgAll = gMg[g];
            const int64_t aL1p = gAOff[g];
            const int64_t bL1p = gBOff[g];
            for (int32_t i = 0; i < mGroups; ++i) {
                LoadData(aL0[static_cast<uint32_t>(ct[q] + i * 3 * k1n * 256)],
                         aL1[static_cast<uint32_t>(aL1p + (m0 / 16 + i) * 256)],
                         LoadData2DParams(0, static_cast<uint8_t>(3 * k1n),
                                          static_cast<uint16_t>(mgAll >> 4), 0, 0, false, 0));
            }
            for (int32_t gg = 0; gg < ng; ++gg) {
                LoadData(bL0[static_cast<uint32_t>(bt[q] + gg * 256)],
                         bL1[static_cast<uint32_t>(bL1p + static_cast<int64_t>(gg) * 3 * K * 16)],
                         LoadData2DParams(0, static_cast<uint8_t>(3 * k1n), 1, 0,
                                          static_cast<uint16_t>(ng - 1), true, 0));
            }
        }
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        for (int32_t q = 0; q < e - ti; ++q) {
            const int32_t idx = ti + q;
            const int32_t ma = tMa[idx];
            const int32_t mgt = TCeil16(ma);
            const int32_t cOff = tCOff[idx];
            MmadParams mp(static_cast<uint16_t>(mgt), static_cast<uint16_t>(N),
                          static_cast<uint16_t>(k3), 0, 0, true);
            Mmad(cL0[static_cast<uint32_t>(cOff)], aL0[static_cast<uint32_t>(ct[q])],
                 bL0[static_cast<uint32_t>(bt[q])], mp);
        }
        if (e < nT) {
            SetFlag<HardEvent::M_MTE1>(evM1);
            mmPend = true;
        }
        SetFlag<HardEvent::M_FIX>(evMF);
        WaitFlag<HardEvent::M_FIX>(evMF);
        for (int32_t q = 0; q < e - ti; ++q) {
            const int32_t idx = ti + q;
            const int32_t g = tG[idx];
            const int32_t m0 = tM0[idx];
            const int32_t ma = tMa[idx];
            const int32_t mgt = TCeil16(ma);
            const int32_t cOff = tCOff[idx];
            FixpipeParamsM300 fp(static_cast<uint16_t>(N), static_cast<uint16_t>(ma),
                                 static_cast<uint16_t>(mgt), static_cast<uint32_t>(N), false);
            Fixpipe<float, float, CFG_ROW_MAJOR>(cGm[static_cast<int64_t>(gStart[g] + m0) * N],
                                                 cL0[static_cast<uint32_t>(cOff)], fp);
        }
        ti = e;
    }
}
```

调用侧改动（同一次尝试；`GmmTiny` 的 L1 分配、偏移步进与 K≤64 装载分支 before/after，verbatim；`GmmTinyEv` 见下方对应 before/after）：

修复前（尝试版，`GmmTiny`）：

```cpp
    const int32_t l1Mul = (s.K <= 64) ? 3 : 2;   // K3 concatenated L1 layout uses 3 segments per operand
    const uint32_t aL1Bytes = static_cast<uint32_t>(((2 * l1Mul * sumMg * s.K) + 511) / 512 * 512);
    const uint32_t bL1Bytes = static_cast<uint32_t>(((2 * l1Mul * static_cast<int64_t>(s.G) * s.K * s.N) + 511) / 512 * 512);
    pipe.InitBuffer(ubX_, CH * 4);
```

```cpp
        aCur += l1Mul * static_cast<int64_t>(gMg[g]) * s.K;
        bCur += l1Mul * static_cast<int64_t>(s.K) * s.N;
```

```cpp
        if (s.K <= 64) {
            // K3 concatenated layout: A segments [hi][hi][lo], B per nBlock [hi][lo][hi]
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g])], aHiGm[aRowOff], aP);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + aPlane)], aHiGm[aRowOff], aP);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + 2 * aPlane)], aLoGm[aRowOff], aP);
            const Nd2NzParams bP3(1, static_cast<uint16_t>(s.K), static_cast<uint16_t>(s.N), 0,
                                  static_cast<uint16_t>(s.N), static_cast<uint16_t>(3 * s.K), 1, 0);
            const int64_t tStep = static_cast<int64_t>(s.K) * 16;
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g])], bHiGm[bRowOff], bP3);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + tStep)], bLoGm[bRowOff], bP3);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + 2 * tStep)], bHiGm[bRowOff], bP3);
        } else {
            const Nd2NzParams bP(1, static_cast<uint16_t>(s.K), static_cast<uint16_t>(s.N), 0,
                                 static_cast<uint16_t>(s.N), static_cast<uint16_t>(s.K), 1, 0);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g])], aHiGm[aRowOff], aP);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + aPlane)], aLoGm[aRowOff], aP);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g])], bHiGm[bRowOff], bP);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + bPlane)], bLoGm[bRowOff], bP);
        }
```

回退后（恢复 `TinyCubeK3` 双平面）：

```cpp
    const uint32_t aL1Bytes = static_cast<uint32_t>(((4 * sumMg * s.K) + 511) / 512 * 512);
    const uint32_t bL1Bytes = static_cast<uint32_t>(((4 * static_cast<int64_t>(s.G) * s.K * s.N) + 511) / 512 * 512);
    pipe.InitBuffer(ubX_, CH * 4);
```

```cpp
        aCur += 2 * static_cast<int64_t>(gMg[g]) * s.K;
        bCur += 2 * static_cast<int64_t>(s.K) * s.N;
```

```cpp
        const Nd2NzParams bP(1, static_cast<uint16_t>(s.K), static_cast<uint16_t>(s.N), 0,
                             static_cast<uint16_t>(s.N), static_cast<uint16_t>(s.K), 1, 0);
        DataCopy(aL1[static_cast<uint32_t>(gAOff[g])], aHiGm[aRowOff], aP);
        DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + aPlane)], aLoGm[aRowOff], aP);
        DataCopy(bL1[static_cast<uint32_t>(gBOff[g])], bHiGm[bRowOff], bP);
        DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + bPlane)], bLoGm[bRowOff], bP);
```

`GmmTinyEv` 的同类改动（before/after，verbatim；`bCur` 步进以 `bPlane` 计）：

修复前（尝试版）：

```cpp
    const int32_t l1Mul = (s.K <= 64) ? 3 : 2;
    const uint32_t aL1Bytes = static_cast<uint32_t>(((2 * l1Mul * sumMg * s.K) + 511) / 512 * 512);
    const uint32_t bL1Bytes = static_cast<uint32_t>(((2 * l1Mul * static_cast<int64_t>(s.G) * s.K * s.N) + 511) / 512 * 512);
    pipe.InitBuffer(ubX_, CH * 4);
```

```cpp
        aCur += l1Mul * static_cast<int64_t>(gMg[g]) * s.K;
        bCur += l1Mul * bPlane;
```

```cpp
        if (s.K <= 64) {
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g])], aHiGm[aRowOff], aP);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + aPlane)], aHiGm[aRowOff], aP);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + 2 * aPlane)], aLoGm[aRowOff], aP);
            const Nd2NzParams bP3(1, static_cast<uint16_t>(s.K), static_cast<uint16_t>(s.N), 0,
                                  static_cast<uint16_t>(s.N), static_cast<uint16_t>(3 * s.K), 1, 0);
            const int64_t tStep = static_cast<int64_t>(s.K) * 16;
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g])], bHiGm[bRowOff], bP3);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + tStep)], bLoGm[bRowOff], bP3);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + 2 * tStep)], bHiGm[bRowOff], bP3);
        } else {
            const Nd2NzParams bP(1, static_cast<uint16_t>(s.K), static_cast<uint16_t>(s.N), 0,
                                 static_cast<uint16_t>(s.N), static_cast<uint16_t>(s.K), 1, 0);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g])], aHiGm[aRowOff], aP);
            DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + aPlane)], aLoGm[aRowOff], aP);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g])], bHiGm[bRowOff], bP);
            DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + bPlane)], bLoGm[bRowOff], bP);
        }
```

回退后：

```cpp
    const uint32_t aL1Bytes = static_cast<uint32_t>(((4 * sumMg * s.K) + 511) / 512 * 512);
    const uint32_t bL1Bytes = static_cast<uint32_t>(((4 * static_cast<int64_t>(s.G) * s.K * s.N) + 511) / 512 * 512);
    pipe.InitBuffer(ubX_, CH * 4);
```

```cpp
        aCur += 2 * static_cast<int64_t>(gMg[g]) * s.K;
        bCur += 2 * bPlane;
```

```cpp
        const Nd2NzParams bP(1, static_cast<uint16_t>(s.K), static_cast<uint16_t>(s.N), 0,
                             static_cast<uint16_t>(s.N), static_cast<uint16_t>(s.K), 1, 0);
        DataCopy(aL1[static_cast<uint32_t>(gAOff[g])], aHiGm[aRowOff], aP);
        DataCopy(aL1[static_cast<uint32_t>(gAOff[g] + aPlane)], aLoGm[aRowOff], aP);
        DataCopy(bL1[static_cast<uint32_t>(gBOff[g])], bHiGm[bRowOff], bP);
        DataCopy(bL1[static_cast<uint32_t>(gBOff[g] + bPlane)], bLoGm[bRowOff], bP);
```

`torch_binding.cpp` 的 L1 字节 guard（before/after，verbatim）：

修复前（尝试版）：

```cpp
    // K<=64 uses the K3 concatenated L1 layout (3 segments per operand -> 1.5x the 2-plane bytes)
    const int64_t l1Mul = (s.K <= 64) ? 6 : 4;
    const int64_t l1Bytes = l1Mul * sumMg * s.K + l1Mul * static_cast<int64_t>(s.G) * s.K * s.N;
    if (l1Bytes > 1000000) return false;
```

回退后：

```cpp
    const int64_t l1Bytes = 4 * sumMg * s.K + 4 * static_cast<int64_t>(s.G) * s.K * s.N;
    if (l1Bytes > 1000000) return false;
```

## 性能影响

同一算子内路线对比（板 90，msprof 正式口径或同会话 asc-only 配对；均以旧分发为参照）：

- 8 个小形状整体：最终 `gmm_tiny_np`/`gmm_tiny` 分发相对旧 `gmm_v5/v4` 分发，几何平均耗时为 0.31×（旧/新逐例 1.50–5.45×）；5/8 例达到交付目标线，47/48/49 仍低于目标。
- K3+事件拆分（ev 路线）相对同轮 gm 路线：0/3/14/47/49 为 0.72–0.93×（3/14 约 0.86/0.79×，49 约 0.72×），4/11 略慢（1.02/1.16×）。
- 合并 A+B 拆分 + B LoadData 优化（gm 路线前后对照）：0/3/14/49 为 0.84/0.47/0.52/0.87×。
- TPipe-free np 相对 ev：8 例普遍 0.76–0.90×；`Nd2Nz ndNum=2` 合并后 np 相对上一版在 0/3/14/49 为 0.74–0.87×。
- 被否路线：纯向量 fp32 为 GM 路线的 1.3–39× 耗时；UB→L1 strip 多数例 1.2–1.9×；K3 重复 L1 布局 ct48 为 1.78×、ct3 1.21×；3 平面 A L1 普遍 1.02–1.14×（ct14 离群 +53%）。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

同一算子、同一锁会话、同一构建的 asc-only 正式口径配对：纯向量路线相对 GM+Nd2Nz 路线慢约 1.3x（最小形状）到 39x（最大组数形状）；8 例全部更慢（参照：`gmm_tiny` GM 路线；来源平台：310b）。采用它会让小形状族相对基线全面退步，故 `banned`。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

同一算子、同一锁会话、同一批形状的成对相对对比（参照：s6g6 `gmm_tiny_ev`/`gmm_tiny` 路线；来源平台：310b）：K3L1 在 ev 路线 8 例中 7 例变慢（约 1.03–1.78x，ct11 略快 0.95x）；gm 路线 4 例变慢（约 1.05–1.19x）、3 例略快（约 0.96–0.99x）、ct11 持平；dev 8 例全部通过。

## 预防

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 小形状矩阵乘在 cube 平台上优先用 cube 单元（Mmad）而不是纯向量外积；纯向量路线只在没有 cube 或 N/形状极不规则时考虑，并必须先量标量读次数 × 单次标量读成本。
- 任何候选路线在 dev 通过后必须做同一锁会话的并排 A/B（避免跨会话双峰噪声），再决定采纳。
- 把 `GetValue`（UB 标量读）的调用次数作为成本项写进设计评审：单次为数十纳秒量级（微基准观测量），`Mg*K` 次累积很可观。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 优化前看画像的管线占比：只占小头的 LoadData/mte1 不值得用增加 mte2（Nd2Nz）流量的方式去换。
- L1 内重复平铺平面（同一数据在多处出现）会直接放大 Nd2Nz 读流量，计算净成本时把重复份数算进去。
- 任何实验性布局改动都保留 A/B 读数与源快照，实测变慢就回退并留档。

## 验证信号

以下信号来自 310B 小形状专用 kernel 的 `ab_*.json` 配对采样、`dev_tiny_all`/`final_repeat20` 重复与正式 msprof 采样。

- 确定性：最终 `gmm_tiny_np` 构建上 `final_repeat20`（8 例 ×20 次，生产默认分发）全部 PASS mr=1.000000 且 20 次逐位相同（`FINAL_REPEAT_ALL_PASS`）；`dev_tiny_all` 5 条路线各 (8 契约+6 dev) 两遍通过 `DEV_TINY_ALL_PASS`。（来源平台：310b；证据等级：tool_observed）
- 正式采样（两次干净新标签，8 例）：两次 asc 几何耗时分别约为旧分发（full6f 同 8 例 asc 几何）的 0.31× 与 0.31×；相对旧分发每例耗时 0.18–0.67×（参照：旧 `gmm_v5/v4` 分发）。（来源平台：310b；证据等级：tool_observed）
- K3 单 mad + 事件拆分（ev 路线）相对同轮 gm：ct0/3/4/11/14/47/48/49 的 ev 对 gm 比值为 0.735/0.865/1.02/1.155/0.794/0.929/0.997/0.724。（来源平台：310b；证据等级：tool_observed）
- 被否路线实测（相对同批参照路线）：纯向量 vec 对 gm 为 1.3–39×；UB 路线对 gm 多数例 1.2–1.9×；K3L1 对 s6g6 ev 的 ct48 约 1.78×、ct3 约 1.21×；3 平面 A L1 对 s6g11 np 为 1.02–1.14×（ct14 1.53×）（参照：gm / s6g6 ev / s6g11 np 路线）。（来源平台：310b；证据等级：tool_observed）

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `dev_tiny_all.py` / `ab_routes.sh`（同锁会话 asc-only 正式口径）的实测输出。

- dev 正确性：三条路线（GM=`tiny`、UB→L1 `ub`、纯向量 `vec`）各自对 8 契约例 + 6 dev 例 `mr=1.000000` 且 20 次逐位相同，`DEV_TINY_ALL_PASS`（来源平台：310b；证据等级：tool_observed）。
- 三路线并排正式口径读数（s6g3，同一锁会话）：逐例 vec 相对 GM 约慢 1.3x–39x（8 例全部更慢；参照：`gmm_tiny` GM 路线；来源平台：310b；证据等级：tool_observed）。
- 后续小形状路线选择基于该对照：`gmm_tiny`（GM）与 `gmm_tiny_ub`（UB→L1 strip，同样实测更慢）与 `gmm_tiny_vec` 三者都测过并取舍（来源平台：310b；证据等级：tool_observed）。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `ab_routes.sh` / `dev_tiny_all.py` 的实测输出。

- dev 正确性：K3L1 改动后 `DEV_TINY_ALL_PASS`（5 条路线 8 契约 + 6 dev 例全过）（来源平台：310b；证据等级：tool_observed）。
- 同锁会话 asc-only 正式口径（s6g7 vs s6g6）：ev 路线 8 例中 7 例慢（约 1.03–1.78x；ct48 最重约 1.78x），ct11 略快（约 0.95x）；gm 路线 4 例慢（约 1.05–1.19x）、3 例略快（约 0.96–0.99x）、ct11 持平（参照：s6g6 路线；来源平台：310b；证据等级：tool_observed）。
- 回退后源与 `dist/libgmm_npu.so` 恢复到 s6g6 构建（`7bbc7c04…`，逐位复现）；后续 s6g15 小形状 8 例正式抽样相对 s6g6/旧构建整体改善（5/8 例≥0.6x，47/48/49 仍低于目标线；来源：`perf/s6gi.json`/`s6gj.json`）（来源平台：310b；证据等级：tool_observed）。

## 失效边界

- 47/48/49 的耗时仍高于交付目标线：三平面 fp16 拆分是精度硬约束；固定标量/同步链（init/setup/split/Nd2Nz/K3 cube/Fixpipe/收尾）是地板，47/48 的耗时随组数线性增长（每组要一次 4-op 向量链 + Nd2Nz + LoadData 标量发射）。
- `gmm_tiny_np` 假定 A‖B 的 overread（尾行/尾列）落入已分配工作区且输出行被 Fixpipe mOut 丢弃；若 ma 超过分配行或工作区无尾余量会读到越界/错位。
- 形状 guard 限定 K,N≤128、G≤16、L1 平面 ≤1e6 B、L0C ≤32768 float；超出回退通用路线。
- 微内核存在会话级双峰噪声（同一 .so 在不同 msprof 会话读数可差 ±10–50%），单次 ab 不能作结论，需正式多次采样；最终采用连续两次干净采样。
- 未验证场景：多核；K=128 以下但 N>128；其他 dtype；不同 board。
- 未决项：47/48/49 继续压到交付目标线需要新做法（如免 GM 工作区的 UB→L1 直写，受 NZ 布局/转置代价限制，未验证）；`gmm_tiny_np` 的 UB 布局已用 249984/253952 B（余量 ~4 KB），再增大 chunk 需重新布局。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 只在 8 个小形状（K≤128、N≤128、G≤16、数据 7 KB–360 KB）上验证；更大形状纯向量只会更慢（未逐一测）。
- 未尝试 SIMT 路线；若平台支持 SIMT，向量/标量混合模型不同，结论不可直接外推（未验证）。
- 未决项：无（已上板并逐例量过，明确否决）。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 只在 K≤64 的 tiny 形状实测；K>64 的 ct11 走 `TinyCubeMulti`，未改。
- 只在 `gmm_tiny`/`gmm_tiny_ev` 两条路线上实施并回退；其它路线未复用该布局。
- 未决项：无（已回退并留档）。

## 坏实践

- 小例沿通用路线跑：固定开销主导（scalar 82%、mac 2%），什么都优化不动。
- 只保留单 fp16 平面或两个平面省拆分：精度不过门（matched≈0.80）。
- 三个累加 mad 直接背靠背：必须加 `PipeBarrier<PIPE_M>`；改成 K3 单 mad 直接消掉三次 mad 与两次屏障。
- 向量事件只加 `MTE2_V`/`V_MTE3` 就替代 PIPE_ALL：漏了 `MTE3_MTE2`（V 读完 x 前下一 MTE2 不能覆写 x），表现为间歇性错值（与形状/分配时序相关）。
- 用 K3 重复 L1 布局（Ahi 复制三段）省 LoadData：多 50% Nd2Nz 读流量，实测更慢（见本卡〈坏实践〉补充案例「K3 拼接 L1 重复布局 — 多 50% 流量更慢」）。
- 在小微内核上只测一次 msprof 就下结论：会话级双峰 ±10–50%。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 为了「省掉拆分和分形搬运」把小形状矩阵乘写成纯向量外积，忽略每行 K 次 `GetValue` 标量读与向量算力的成本。
- 只凭「无 cube 固定开销」的直觉选路线，不做同会话并排测量。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 把「单次 LoadData 替代多次」当成必然收益，忽略它要求把 `Ahi` 在 L1 里复制一份、把 Nd2Nz 读流量放大 50%。
- 只看 mte1 指令数减少，不看画像里 mte1 实际只占很小一部分而 mte2 是主项。

## 误诊

- 第一版 `gmm_tiny` 的间歇错误最初被归因为「cube kernel 里向量 V 事件不可靠」（公共任务书里的旧记录）；后续修正为「缺 MTE3_MTE2 令牌」——补上该令牌（并保留 V 管线内 PIPE_V 屏障）后多次重复逐位一致。同期 Stage 6G 环形路线也证明补齐依赖后 V 事件在 cube kernel 可用。
- 曾把 Case 47/48 的 np 变体读数（+30%/+62%）当成真实回退；同会话复测显示是噪声/双峰，正式多次采样下 np 稳定胜出。

### 补充案例：小形状纯向量 fp32 外积 — 全线更慢（banned）

- 设计初期预期纯向量路线「没有拆分开销、固定同步链更短，应该更快」；实测逐例慢 1.3x–39x，假设被并排测量直接推翻（`agent_reported` 的预期不成立）。

### 补充案例：K3 拼接 L1 重复布局 — 多 50% 流量更慢

- 设计时预期「A/B 各一次 LoadData 能省标量发射、小形状更快」；实测每例都更慢，预期被同一锁会话 A/B 否决（`agent_reported` 的收益预期不成立）。
