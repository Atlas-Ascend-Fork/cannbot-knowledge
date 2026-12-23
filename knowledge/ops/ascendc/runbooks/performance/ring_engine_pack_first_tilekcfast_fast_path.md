---
type: "Runbook"
title: "310b 环形引擎设计：pack 提前、TileKcFast、L2 环与拆分下限"
description: "310b 环形路线综合：pack(kc+1) 提前发射 + TileKcFast 两平面快路径、≤4MB L2 环工作区容量边界、fp32→fp16 拆分的向量下限与 __VEC_SCOPE__ 融合，以及 tile-outer 慢路径的 N≤128 守门。"
tags: [task.optimization, task.design, topic.implementation.pipeline, topic.memory, topic.performance.analysis, topic.programming_model.execution_unit.vector]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# 310b 环形引擎设计：pack 提前、TileKcFast、L2 环与拆分下限

## 现象

2_GroupedMatmul 的环形路线把 B 的 fp32 按 k-chunk 拆成 fp16 hi/lo 平面写进小环形工作区，再由 cube 用硬件 Nd2Nz 读回。第一版「全令牌 `GmmRingV2`」在 Case 20 上相对旧 `GmmRing` 已降到 0.61×，但画像显示 mte2 仍占主导，且每个 chunk 的三平面循环要读 B 三次、A 的 staged 条带与 `LoadData` 重复多。两处结构性浪费：

1. one-tile 组里，每个 chunk 先发 pack（fire-and-forget）→ 立刻发 cube(kc) 的 B Nd2Nz，而 B Nd2Nz 要等 `evPk`；MTE2 队列在同一个 kc 的 pack 读之后才排 cube 读，下一块 DRAM 读不能提前填这个等待空洞。
2. 三平面 Mmad（A_hi·B_hi、A_hi·B_lo、A_lo·B_hi）每 chunk 对 B_hi 做两次 Nd2Nz（每次 64 KB）且 A_hi/A_lo 每 chunk 走 staged 条带写 L1 再 `LoadData`，A strip 48 条/chunk、B L2 读 192 KB/chunk、MTE1 LoadData 27 次/chunk。

改法（环形引擎第二轮重构）：先改为「先发下一块 pack(kc+1)，再发 cube(kc)」（跨块排序）；随后引入 `TileKcFast`（所有组 `Mg≤16`、`N≤NB`）：A_hi/A_lo 每 chunk 只 stage 一次进 L1 两槽并一次 LoadData 到 L0A 固定两区；B_hi/B_lo 各一次 Nd2Nz；L0B 持留 B_hi 连做 `mad(A_hi,B_hi); mad(A_lo,B_hi)`，再载 B_lo 做 `mad(A_hi,B_lo)`。宽 N 路径（WideKc）同样改成 A 一次进 L0A、每 n-tile 2 个 B 平面 2 次 LoadData。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

2_GroupedMatmul 的 fp32 路线要把每个操作数拆成 fp16 高/低两个平面。旧做法是先把整张平面写回 GM 再让矩阵乘读三遍，操作数 DRAM 流量约 14 B/元素。优化方向是「按 K 分段拆分，刚写下的平面留在 L2，同一段的矩阵乘紧接着用硬件 Nd2Nz 读回」。为判断工作区能开多大，在 310B 板 90 上用探针 `cube_probe/nd2nz/l2_test.py`（mode 20/21）扫描 0.25–64 MB 工作区（以下为探针带宽观测量）：

- 0.25–4 MB：写约 142–155 GB/s，写完立刻 Nd2Nz 读回约 165–197 GB/s；
- 8 MB：写掉到 73 GB/s，写完立刻读回约 26 GB/s，比冷读（43–48 GB/s）还慢；
- 16–64 MB：写完立刻读回 33→43 GB/s，逐渐接近冷读。

拿到该规律后，环形拆分的实际算子把环默认设为 1 MB，后续实测 1 MB 环稳优于 2 MB 环。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

2_GroupedMatmul 的 fp32→fp16 hi/lo 拆分（`Cast(RINT) → Cast(NONE) → Sub → Cast(RINT)`，中间夹 4 个 `PipeBarrier<PIPE_V>`）在环形引擎里是每个 k-chunk 的前置阶段。旧画像看到 mte2 占 80% 时判断是搬运受限，但把拆分改成令牌化（不再被 `PIPE_ALL` 串行）并继续优化 MTE2 后，Case 20 的耗时不再随 MTE2 优化下降。为了分清是 V 还是 MTE2 受限，在 UB 驻留的 8192 元素上做了只含向量指令的微基准 `p_vloop`：

- mode 0（真实拆分序列：4 个 op + 3 个 PIPE_V 屏障）：1380.2 ns / 8192 el = 0.1685 ns/el；
- mode 1（4 次 Cast f32→f16）：0.5519 ns/el；mode 2（4 次 Cast f16→f32）：0.5696 ns/el；mode 3（4 次 Sub f32）：0.3196 ns/el；mode 4（仅 4 次 PIPE_V 屏障）：0.0120 ns/el ≈ 屏障只占 mode 0 的约 7%。

结论：真实拆分被 4 个向量计算 op 的硬件吞吐限制（约 0.161–0.1685 ns/el），不是 MTE2 受限。随后把 4 个高层 API 调用换成 `__VEC_SCOPE__` 手写的 `VecSplitFused`（vlds 一次、hi 留寄存器、vsts 两次），去掉 UB 中间缓冲 `t` 的往返和逐 op 边界，拆分独立吞吐与生产 Case 20 耗时均略有改善。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

2_GroupedMatmul 的环形路线 v5 在第一版实现里允许 `N<=640`，多 tile 组（一个组的 N>NB=128，或 M>MB）走 `tile-outer` 路径：每个 `(tile, kc)` 都把 B 重新打包一次（`PackSlab` 内联在 tile 循环里）。第一次正式 20 例抽样（板 90）出现守门违规：环族 8 个单 tile-N 例（20/23/31/34/45/46/22/39）全部提速，但 Case 19（N=512）、35（N=336）、41（N=512）比 v4 明显变慢：

（抽样输出的形状字段与 v5/v4 耗时比；绝对分数列按正文契约省略）：

```
case  19 2D rows=  176 K=   3808 N=  512 G= 48 rows/G=    3 multiTile=False  ratio(v5/v4)=0.60
case  28 2D rows=  376 K=   3800 N=  336 G= 48 rows/G=    7 multiTile=False  ratio(v5/v4)=1.02
case  32 2D rows=  296 K=   2992 N=  264 G= 40 rows/G=    7 multiTile=False  ratio(v5/v4)=0.99
case  35 2D rows=  376 K=   7088 N=  336 G= 48 rows/G=    7 multiTile=False  ratio(v5/v4)=0.71
case  41 2D rows=  176 K=   5232 N=  512 G= 48 rows/G=    3 multiTile=False  ratio(v5/v4)=0.62
```

（v5/v4 耗时比 → 19/35/41 耗时约为 v4 的 1.67×/1.40×/1.60×，即加速比下降 40%/29%/38%；参照：v4 整平面路线；来源平台：310b。）

## 适用场景

- 工程形态：kernel 直调 raw launch，单 AI 核；fp32×fp32 分组矩阵乘的裸 cube 管线。
- API 路径：`SplitF32Tok`（拆分器）、`DataCopyPad`（UB→GM）、`DataCopy(L1, GM, Nd2NzParams)`、`LoadData`、`Mmad`、`Fixpipe<float,float,CFG_ROW_MAJOR>`、持久 `SetFlag/WaitFlag` 令牌（`evPk`/`evSlotF`/`evL1f2`/`evL1f`/`evMM1`/`evFIX`）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 环形路线；裸 cube 分组 GEMM 同族）。
- 路线优先级：`recommended_fastpath`（环形族生产路线；`TileKcFast` 需配合 `PipeBarrier<PIPE_M>`，见 [L0C 背靠背 Mmad 冲突卡](../runtime/l0c_back_to_back_mmad_0x26_conflict.md)）。
- 明确不适用 / 未验证场景：多 tile 组（`Mg>MB` 或 `N>NB` 的旧路径仍走 tile-outer 慢路径，后被守门排除）；多核；其他 dtype；`TileKcFast` 只在 `mg=16` 的单 m-group 快路径成立。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 工程形态：kernel 直调 raw launch，单 AI 核（dav-m300）；「向量拆分写平面 → cube Nd2Nz 读回」同核流水。
- API 路径：GM 工作区 + `DataCopy(UB→GM)` / `DataCopy(L1, GM, Nd2NzParams)`；探针用核内 `GetSystemCycle()` 计时（ticks，5 次取最小）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`operator_family`（凡在单核上「拆分/重排写小工作区、随后矩阵乘读回」的 fp32/打包 kernel）。
- 路线优先级：`recommended_fastpath`（≤1–2 MB 环形工作区是首选；超过 4 MB 应判为负收益）。
- 明确不适用 / 未验证场景：多核并发（本次开发为单核）；工作区同时被大量输入/输出流争用时需按真实 kernel 重测；其他芯片形态（未验证，推断可迁移）。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 工程形态：kernel 直调 raw launch，单 AI 核；fp32→fp16 hi/lo 拆分（3 个 Cast + 1 个 Sub）。
- API 路径：高层 `Cast`/`Sub`+`PipeBarrier<PIPE_V>`；`__VEC_SCOPE__` 内 `plt_b32`/`vlds`/`vcvt`/`vsub`/`vsts`（`PART_EVEN`、`PK_B32`、`MODE_ZEROING`）；微基准探针 `p_vloop`（核内 UB 驻留）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 的拆分器；同构 fp32 hi/lo 拆分 kernel 可复用测量方法）。
- 路线优先级：`recommended_fastpath`（`__VEC_SCOPE__` 融合；高层 API 版本作为可读性回退）。
- 明确不适用 / 未验证场景：其他 dtype 拆分（bf16、int）；多核；`__VEC_SCOPE__` 内更复杂控制流；`VecSplitFused` 未在独立纯向量入口（只在本内核内）做大规模网格验证之外的场景。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

- 工程形态：kernel 直调 raw launch，单 AI 核；按 K 分段拆分写环、cube 读环的分组 GEMM。
- API 路径：host 发行守门 `ringOK`（`N%16==0 && N<=128 && K%16==0 && K>=2048 && ...`）；kernel 内 one-tile 路径 vs 多 tile 路径的分支。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 环形路线发行守门）。
- 路线优先级：`banned`（`N>128` 走旧 tile-outer 重打包路径；该形状留在 v4；后来宽 N 由独立 tile 模式接管）。
- 明确不适用 / 未验证场景：宽 N tile 模式（`mode==0 && !skinny`；`TilePackTok` + `N>128` + `N%8==0` + `N≤1664` + `rows≤32·G`；并需 `K>=256`、`rows·N>1024`）另见 [宽 N 守卫卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)（实际 dispatch guard 见该卡）；此处只判 tile-outer 重打包。

## 根因

- 旧时序下每个 kc 的 MTE2 队列是「pack(kc) 的 DRAM 读 → pack(kc) 的 MTE3 写 → cube(kc) 的 B Nd2Nz」，其中 B Nd2Nz 必须等 `evPk`（pack 的 MTE3 写完），等待期间 MTE2 没有别的活可干；把 pack(kc+1) 的 DRAM 读提前到 cube(kc) 命令之前发射，由于 MTE2 按程序顺序执行，下一块的 DRAM 读会先填进队列，等 `evPk` 就绪后 cube(kc) 的 Nd2Nz 紧接着执行，空洞消失。
- 三平面顺序在 L0B 里重复读 B_hi：原顺序 hi·hi、hi·lo、lo·hi 每 chunk 对 B 做 3 次 Nd2Nz（b_hi 两次、b_lo 一次）→ 192 KB/chunk。`TileKcFast` 改成 hi·hi、lo·hi、hi·lo：B_hi 只 Nd2Nz 一次并驻留 L0B 完成两次 mad，B_lo 再 Nd2Nz 一次 → 128 KB/chunk（少 64 KB）；A_hi/A_lo 每 chunk 各一次 Nd2Nz 进 L1（A strip 48→32 条/chunk），再各一次 LoadData 进 L0A 固定区；MTE1 LoadData 27→19 次/chunk。
- 代价：mad1 与 mad2 在同一个 L0C tile 上背靠背累加（中间没有 MTE1 LoadData 自然隔开），需要显式 `PipeBarrier<PIPE_M>`，否则短 Mmad（k=16 尾块）会触发 aicore 0x26 L0C read/write conflict（单独成卡：[L0C 背靠背 Mmad 冲突卡](../runtime/l0c_back_to_back_mmad_0x26_conflict.md)）。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- L2 容量在 4 MB 到 8 MB 之间：4 MB 工作区的写被 L2 吸收（写不需要等写回，约 150 GB/s = DRAM 写带宽级的 2–3 倍），随即读命中 L2（约 165–197 GB/s）；8 MB 超出容量后，写下来的脏行在写完立刻读时被挤出/互相拖影，读回 26 GB/s 比冷读 43–48 GB/s 还差。
- 算术对照：64 KB tile 在 L2 命中时读回带宽约 165–197 GB/s，冷读约 43–48 GB/s；4 MB 命中相对冷读约 3.5–4× 加速；8 MB 时写完立刻读带宽仅 25.8 GB/s，比冷读 42.6 GB/s 还慢约 1.65×（等效每 tile 读回时间 2.54/1.38=1.84×）。
- 真实流程中 fp32 输入读和 C 写也过 L2，留给环的更少，所以环应取 1–2 MB 而非贴着 4 MB。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 拆分每元素要做 4 个向量 op：`Cast(f32→f16, RINT)`、`Cast(f16→f32, NONE)`、`Sub(f32)`、`Cast(f32→f16, RINT)`。
- 实测 mode 0 的 1380.2 ns / 8192 元素 = 0.1685 ns/el；换算成每元素周期（按 ~1.55 GHz）：0.1685 ns × 1.55e9 = 0.261 cycles/el，即每周期约 3.83 元素；对 4 个 op，若每周期处理 16 元素则理论值为 4/16 = 0.25 cycles/el → 0.25/1.55e9 = 0.1613 ns/el，与实测 0.1685 基本一致（约 4% 为屏障/边界开销）。mode 4 显示 4 个屏障仅 0.0120 ns/el，占 mode 0 的 7.1%。
- 该类算子 Case 20 总元素 = B 82.1M + A 5.1M = 87.2M；按 0.1615 ns/el 算下限为 87.2M × 0.1615 ns/el 的 V 时间，与旧引擎的实测耗时吻合（误差约 1% 以内）→ 该时点内核受 V 管线限制；高层 API 的逐 op 边界与 `t` 的 UB 往返带来约 3–7% 额外开销，融合后可收回。
- `VecSplitFused` 的指令序列与高层序列等价：`vcvt(vh, vx, preg, ROUND_R, RS_ENABLE, PART_EVEN)`（hi 进偶数 16-bit lane）→ `vcvt(vhf, vh, preg, PART_EVEN)`（f32(hi)）→ `vsub(vr, vx, vhf, preg, MODE_ZEROING)`（残差）→ `vcvt(vl, vr, preg, ROUND_R, RS_ENABLE, PART_EVEN)` → `vsts(vh, h, ...)`/`vsts(vl, l, ...)`；中间 f32(hi) 留在向量寄存器，不经 UB 的 `t`。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

旧环形引擎把 L0C tile 当作跨 kc 累加的容器：对单 tile 组（`Mg≤MB && N≤NB`）用 kc-outer 循环，每个 kc 的 B 只 pack 一次、L0C 跨 kc 存活、最后一块 Fixpipe；对多 tile 组则为正确性改成 tile-outer：外层枚举 `(m0, n0)` tile，内层再按 `kc` 循环，于是**每个 tile 的每个 kc 都重新 `PackSlab`/重读重拆 B**。对 N>128（多个 n-tile）而组内行数很少（rows/G=3–7）的薄组，同一份 B 被重复打包 N/NB 遍，且每遍都要新环槽与包同步；相对于 v4 的「整张 B 只预拆一次」反而更慢（耗时 1.4–1.67 倍）。

判据：回归三例（19/35/41）均为 `N>NB` 的多 n-tile 薄组；但同为 `N>NB` 的 28（N=336，K=3800）/32（N=264，K=2992）基本持平（1.02/0.99），而同样 N=336 的 35（K=7088）回归到 0.71——重打包次数随 n-tile 数与 k-chunk 数增长，K 越长回归越明显。提速的环族全是 N=128（单 n-tile）。因此 `N<=128` 是排除所有多 n-tile 慢路径的保守守门，而不是由 28/32 支持的充分必要判据。

## 解决配方

1. **跨块排序**（完整代码 before/after）：one-tile 循环里先计算并发射下一块 `PackSlab(kc+1, slotNext)`（fire-and-forget，`waitSlotFree` 在槽被 cube 读完时等），再调用 `TileKc(..., kc)`；`slotCur/hiCur/loCur` 前移。multi-tile 慢路径保持内联 pack（后被守门排除）。
2. **快路径判定**：`SMv <= 16 && SNv <= NB`（所有组行数 ≤16、N≤NB=128）时走 `TileKcFast`；其它走通用 `TileKc` / `WideKc`。
3. **TileKcFast 固定顺序**：A_hi/A_lo 一次进 L1 两槽 → 一次 LoadData 到 L0A 两区；B_hi 一次 Nd2Nz → LoadData 到 L0B → `mad(A_hi,B_hi); PipeBarrier<PIPE_M>(); mad(A_lo,B_hi)`；`Wait M_MTE1` 后载 B_lo → `mad(A_hi,B_lo)`；尾 chunk `doFix` 才 Fixpipe。
4. **令牌**：L1 槽按 4 个索引（0=A_hi、1=A_lo、2=B_hi、3=B_lo）归还；`evPkM[slot]` 等 pack 写完；`evSlotFM[slot]` 在 B 两平面 Nd2Nz 后归还环槽；`FIX_M` 跨 tile 重叠；末尾统一 drain。
5. 重新构建并跑网格（39 例两遍）+ `probe_v7time`/`probe_s6e` + 生产入口。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

1. 把「拆分写平面」和「矩阵乘消费该段平面」放在同一个 kernel 里按 K 段交替（不能每段一次 launch：host launch 开销见独立向量 kernel 案例）。
2. 环大小按 2 的幂或可用槽数配置，目标 1–2 MB（例如每槽 `[hi][lo]` 两平面，槽数 = 目标 MB / 单槽字节）；不要超过 4 MB。
3. 每段写完用 MTE3→MTE2 令牌通知消费端；消费完归还槽位（MTE2→MTE3），支持多槽在飞。
4. 用探针在目标芯片上复测工作区大小曲线，勿直接套用别的代际。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

1. **先测下限再改**：写 `p_vloop` 这样只含目标向量 op、数据常驻 UB 的核内循环（2000 次 × 8192 元素），按 mode 分解（真实序列 / 各类单 op×4 / 仅屏障），用 `ns/el` 判断是 V 受限还是搬运受限。不要用小块（32K）做墙钟结论——被宿主/调度噪声主导。
2. **套用公式核查**：`下限 ns/el ≈ op 数 / 每周期元素数 / 频率`；与内核总元素数相乘，对照旧引擎耗时是否吻合。
3. **融合实现**：在 `VecSplitFused` 中用 `__VEC_SCOPE__` 手写循环，`vlds` 一次读 x，hi/lo 各一次 `vsts`；分段长度用 `plt_b32(sreg, POST_UPDATE)` + `(count+63)/64` 处理尾巴。
4. **开关化验证**：`SplitF32Tok::SetFused` 可切换融合/高层，逐字节对照 `p_split_ref` 与 `tok_double`，再上真实网格与采样。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

1. 发行守门 `ringOK` 增加 `N <= 128`（=NB），把多 tile n 的薄组留在 v4：
   - 注释与条件（见完整代码 before/after）。
2. 保留 multi-tile 路径代码供正确性网格用（网格里仍覆盖多 tile 慢路径），但生产发行不进。
3. 补测 19/35/41 确认回到 v4 水平，并让后续宽 N 形状改走专门的 tile 模式（`TilePackTok`）而不是这条重打包路径。
4. 以后凡新增环形形状，先按「tile 数/重打包次数」账面预估，再抽样检查有无 >8% 变慢。

## 设计决策

- **为何把 pack 提前而不是给 B Nd2Nz 加更细的令牌**：MTE2 是顺序队列，pack 的 DRAM 读与 cube 的 Nd2Nz 共用 MTE2；提前发射让 MTE2 自己在等待期干活，不需要新事件。
- **为何 L0B 持留 B_hi**：B_hi 只读一次省 64 KB L2 流量/chunk；代价是重排 mad 顺序（hi·hi、lo·hi、hi·lo）与多一个 `PipeBarrier<PIPE_M>`。数值上仍是同一 L0C tile 上 fp32 累加，只是累加顺序改变（精度仍在契约内）。
- **为何 A 一次进 L0A**：A_hi 与 A_lo 在 L0A 不同区，一次 LoadData 后两次 mad 复用，省 16 次 LoadData/chunk；宽 N 路径同样把 A 每 tile 只 load 一次。
- **被放弃的**：继续用 3 平面三读 B（192 KB/chunk）；把快路径做成独立 kernel（只是同核内分支）；为宽 N 另起一套 load 顺序（改为同一 `TileKcFast`  généralisation 后的宽路径）。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- **为什么 1 MB 环优于 2 MB 环**：板上实测 `slots=16`（2 MB）比 `slots=8`（1 MB）慢约 11%（同算子同 shape 同会话），`slots=4`（0.5 MB）与 1 MB 基本持平 → 默认从 2 MB 调到 1 MB；更小的环减少 L2 占用、给输入/输出流留容量。
- **为什么不做整环常驻大平面**：>4 MB 时写完立刻读反而比冷读慢，且整张平面写/读仍要走 DRAM。
- **被放弃的 6→4 B/elem 备选**：任务书原给的两个方案之一是不做环、把 B 高位平面每 tile 只装一次再三次累加；探针证明 ≤4 MB 环能把刚写平面留在 L2 后，主线选择了环（后续由 TileKcFast 实现了每 chunk 2 个 B 平面读）。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- **为什么不直接继续优化 MTE2**：`p_vloop` 证明 87.2M 元素的 V 时间与旧引擎总耗时吻合；继续砍 MTE2 对总耗时无效，必须先确认 V 管线。
- **为什么选 `__VEC_SCOPE__` 而不是继续用高层 Cast/Sub**：高层版本每 op 有自己的边界与 UB `t` 往返；融合版把 f32(hi) 留在寄存器、只保留必要的 2 次 store，探针实测拆分吞吐 38.9 vs 38.4 GB/s（+1.3%，融合自身收益）；生产 Case 20 读数约 0.96×（非单变量，量级参考；来源平台：310b）。收益不大但确定、实现自包含。
- **为什么保留 `useFused_` 开关**：便于与参考逐字节对照以及在非对齐/调试时回退；默认开。
- **被放弃的**：只去掉 `PipeBarrier<PIPE_V>`（屏障只占 0.012 ns/el，去掉几乎无收益且破坏语义）；把数据分更多小块（增加边界开销）。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

- **为什么是守门而不是优化多 tile 路径**：多 tile 组在 kc-outer 结构下 L0C 累加会被其他 tile 打断，要么把所有 tile 的 L0C 同时驻留（L0C 只有 128 KB，放不下多个 128×128 fp32 tile），要么每 tile 重读重拆 B；后者在单核 + 小 L2 环的约束下结构性慢。宽 N 的真正的解法是「每个 n-tile 当作窄问题」的 tile 模式（每 chunk 只拆一次 B、连续平面），而非 tile-outer。
- **为什么用纯形状 `N<=128` 而不是按 rows/G 判**：19/35/41 与 28/32 都是 `N>NB` 且 rows/G≤7 的薄组，仅靠 rows/G 分不开；`N<=NB` 等价于单 n-tile 家族，能确定性排除多 n-tile 的重打包慢路径，代价是放过少数可能不吃亏的多 n-tile 薄组（如 28/32），但避免 19/35/41 这类回归。后来的宽 N tile 模式再把 `mode==0 && !skinny` 且 `128<N<=1664`、`N%8==0`、`rows<=32·G`（另有 `K>=256`、`rows·N>1024`）等条件的形状纳入（见 [宽 N 守卫卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）。
- **被放弃的**：把多 tile 组改成跨 tile 共享同一 kc 的 B 槽（需要多 L0C 或 partial-C 累加，单核复杂度高）；把 N 限制在 128 但放行 K 任意（K>=2048 仍保留）。

## 系统信息

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件：`2_GroupedMatmul/kernel/gmm_kernel_v5.h`（`GmmRingV2`：`Run`/`TileKc`/`TileKcFast`/`WideKc`/`PackSlab`）、`kernel/gmm_entries.cpp`、`torch_binding.cpp`；驱动 `probe_v7time.py`、`probe_s6e.py`、`run_grid_s6g.sh`。
- 构建证据：`dist`、`evidence/s6g_grid_gmm_v7_p{1,2}.log`。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 探针：`cube_probe/nd2nz/l2_test.py`（mode 20 写后立即读、mode 21 中间冲 64 MB），`cube_probe/nd2nz/kernel/ndz_kernel.h` 增加 mode 20/21 计时分支；原始表 `evidence/l2ring_20261217.table`、结论文档 `L2_FACTS.md`。
- 后续使用者：`2_GroupedMatmul/kernel/gmm_kernel_v5.h` 的 `GmmRing` 环形工作区、`gmm_kernel_p64.h` 的 A 平面环（512 KB）。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 探针：`2_GroupedMatmul/kernel/gmm_entries.cpp` 的 `p_vloop` 入口、`probe_vloop.py`（x 为 host `.to("npu")` 生成，8192 元素 × 2000 次）。
- 实现：`2_GroupedMatmul/kernel/gmm_kernel_v5.h` 的 `SplitF32Tok::VecSplitFused` 与 `useFused_` 分支；对照入口 `p_split`（`BMM::SplitF32Run`）。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件：`2_GroupedMatmul/torch_binding.cpp`（`gmm_v5` 的 `ringOK` 守门与注释）、`2_GroupedMatmul/kernel/gmm_kernel_v5.h`（`GmmRing::Run` 的 oneTile/else 分支）、`msprof_runner/perf_chunked.py`（20 例抽样）。
- 证据：`perf/s6e11.json`（环族 8 例 + 19/28/32/35/41 等）、`perf/s6e12.json`（19/35/41 复测）。

## 完整代码

跨块排序前（verbatim，`GmmRingV2::Run` 一 tile 循环）与后（先发下一块 pack）：

改前（`GmmRingV2::Run` 一 tile 循环，verbatim；先 `PackSlab(0)` → `for kc: TileKc(kc)`，再 `PackSlab(kc+1)`）：

```cpp
                for (int32_t kc = 0; kc < chunksM; ++kc) {
                    TileKc(0, 0, kc, hiOff, loOff, slot, kc + 1 >= chunksM, kc == 0);
                    if (kc + 1 < chunksM) {
                        slot = NextSlot();
                        if (sa.wholeB) {
                            hiOff = bGmBaseM + static_cast<int64_t>(kc + 1) * KC * sa.N;
                            loOff = nBhalves + hiOff;
                        } else {
                            hiOff = PackSlab(kc + 1, slot);
                            loOff = hiOff + static_cast<int64_t>(KC) * sa.N;
                        }
                    }
                }
```

改后（`GmmRingV2::Run`，verbatim；先算并发射下一块 `PackSlab`，再发当前块 `TileKc`）：

```cpp
                int32_t slotCur = NextSlot();
                int64_t hiCur, loCur;
                if (sa.wholeB) {
                    hiCur = bGmBaseM;
                    loCur = nBhalves + hiCur;
                } else {
                    hiCur = PackSlab(0, slotCur);
                    loCur = hiCur + static_cast<int64_t>(KC) * sa.N;
                }
                for (int32_t kc = 0; kc < chunksM; ++kc) {
                    // Issue the NEXT slab's pack BEFORE this cube's commands: MTE2 is in-order, so the
                    // next pack's DRAM reads fill the gap while this cube's first B Nd2Nz waits for the
                    // previous pack's MTE3 ring writes (evPk); the cube's own reads follow in MTE2 order
                    // and find evPk already set.
                    int32_t slotNext = slotCur;
                    int64_t hiNext = hiCur, loNext = loCur;
                    if (kc + 1 < chunksM) {
                        slotNext = NextSlot();
                        if (sa.wholeB) {
                            hiNext = bGmBaseM + static_cast<int64_t>(kc + 1) * KC * sa.N;
                            loNext = nBhalves + hiNext;
                        } else {
                            hiNext = PackSlab(kc + 1, slotNext);
                            loNext = hiNext + static_cast<int64_t>(KC) * sa.N;
                        }
                    }
                    TileKc(0, 0, kc, hiCur, loCur, slotCur, kc + 1 >= chunksM, kc == 0);
                    slotCur = slotNext;
                    hiCur = hiNext;
                    loCur = loNext;
                }
```

`TileKcFast`（verbatim，完整函数；含 A 一次进 L0A、B 两平面、L0B 持留 B_hi 的三 mad 顺序；此版 mad1/mad2 之间尚无 `PipeBarrier<PIPE_M>`，见 [L0C 冲突卡](../runtime/l0c_back_to_back_mmad_0x26_conflict.md)）：

```cpp
    __aicore__ inline void TileKcFast(int32_t kc, int64_t hiOff, int64_t loOff, int32_t slot,
                                      bool doFix, bool initKc)
    {
        const int32_t ma = SMv;   // <= 16
        const int32_t mg = 16;
        const int32_t na = SNv;   // <= NB
        const int32_t ng = BMM::BMMCeil16(na) / 16;
        if (fixSetM) {
            WaitFlag<HardEvent::FIX_M>(evFMM);
            fixSetM = false;
        }
        const bool aNz = (ma % C0 == 0) && (sa.K <= 65535) && (sa.K % 16 == 0);
        const int32_t k0 = kc * KC;
        const int32_t klen = BMM::BMMin(KC, sa.K - k0);
        const int32_t k1n = (klen + C0 - 1) / C0;
        const int32_t kw = k1n * C0;
        const int32_t kpad = kw - klen;
        const int32_t aOff = k1n * 16 * C0;   // halves between A_hi and A_lo in L0A
        if (mmSet) {
            WaitFlag<HardEvent::M_MTE1>(evMM1M);   // previous mad done with L0A / L0B
            mmSet = false;
        }
        for (int32_t ai = 0; ai < 4; ++ai) {
            if (l1Set2[ai]) {
                WaitFlag<HardEvent::MTE1_MTE2>(evL1f2M[ai]);
                l1Set2[ai] = false;
            }
            if (l1Set[ai]) {
                WaitFlag<HardEvent::MTE1_MTE3>(evL1fM[ai]);
                l1Set[ai] = false;
            }
        }
        // ---- A_hi, A_lo into L1 slots 0/1 ----
        if (aNz) {
            DataCopy(aL1sM[0], aPlM[0][aBaseM + k0],
                     Nd2NzParams(1, static_cast<uint16_t>(ma), static_cast<uint16_t>(kw), 0,
                                 static_cast<uint16_t>(sa.K), static_cast<uint16_t>(MB), 1, 0));
            DataCopy(aL1sM[MB * KC], aPlM[2][aBaseM + k0],
                     Nd2NzParams(1, static_cast<uint16_t>(ma), static_cast<uint16_t>(kw), 0,
                                 static_cast<uint16_t>(sa.K), static_cast<uint16_t>(MB), 1, 0));
            SetFlag<HardEvent::MTE2_MTE1>(evNzM[0]);
            WaitFlag<HardEvent::MTE2_MTE1>(evNzM[0]);
        } else {
            for (int32_t ap = 0; ap < 2; ++ap) {
                GlobalTensor<half> aGm = aPlM[ap == 0 ? 0 : 2];
                if (ubSet) {
                    WaitFlag<HardEvent::MTE3_MTE2>(evUbFM);
                    ubSet = false;
                }
                DataCopyPad(ubAtM, aGm[aBaseM + k0],
                            DataCopyExtParams{static_cast<uint16_t>(ma),
                                              static_cast<uint32_t>(klen * sizeof(half)),
                                              static_cast<uint32_t>((static_cast<int64_t>(sa.K) - klen) * sizeof(half)),
                                              0, 0},
                            DataCopyPadExtParams<half>{kpad > 0, 0, static_cast<uint8_t>(kpad),
                                                       static_cast<half>(0)});
                SetFlag<HardEvent::MTE2_MTE3>(evA23M);
                WaitFlag<HardEvent::MTE2_MTE3>(evA23M);
                LocalTensor<half> aL1 = aL1sM[ap * MB * KC];
                for (int32_t j = 0; j < k1n; ++j) {
                    DataCopy(aL1[j * MB * C0], ubAtM[j * C0],
                             DataCopyParams{static_cast<uint16_t>(ma), 1,
                                            static_cast<uint16_t>(k1n - 1), 0});
                }
                SetFlag<HardEvent::MTE3_MTE2>(evUbFM);
                ubSet = true;
            }
            SetFlag<HardEvent::MTE3_MTE1>(evA31M);
            WaitFlag<HardEvent::MTE3_MTE1>(evA31M);
        }
        // ---- B_hi, B_lo into bL1[0], bL1[1] (one Nd2Nz each) ----
        if (!sa.wholeB) {
            WaitFlag<HardEvent::MTE3_MTE2>(evPkM[slot]);
        }
        GlobalTensor<half> bG = sa.wholeB ? bWholeGmM : ringGmM;
        DataCopy(bL1sM[0], bG[hiOff], Nd2NzParams(1, static_cast<uint16_t>(kw),
                                                 static_cast<uint16_t>(ng * C0), 0,
                                                 static_cast<uint16_t>(sa.N),
                                                 static_cast<uint16_t>(kw), 1, 0));
        DataCopy(bL1sM[NB * KC], bG[loOff], Nd2NzParams(1, static_cast<uint16_t>(kw),
                                                        static_cast<uint16_t>(ng * C0), 0,
                                                        static_cast<uint16_t>(sa.N),
                                                        static_cast<uint16_t>(kw), 1, 0));
        if (!sa.wholeB) {
            SetFlag<HardEvent::MTE2_MTE3>(evSlotFM[slot]);
            pendingSlotF[slot] = true;
        }
        SetFlag<HardEvent::MTE2_MTE1>(evNzM[1]);
        WaitFlag<HardEvent::MTE2_MTE1>(evNzM[1]);
        // ---- A into L0A; free A L1 slots 0/1 ----
        LoadData(aL0M[0], aL1sM[0], LoadData2DParams(0, static_cast<uint8_t>(k1n),
                                                     static_cast<uint16_t>(MB / 16), 0, 0, false, 0));
        LoadData(aL0M[aOff], aL1sM[MB * KC], LoadData2DParams(0, static_cast<uint8_t>(k1n),
                                                             static_cast<uint16_t>(MB / 16), 0, 0, false, 0));
        for (int32_t ai = 0; ai < 2; ++ai) {
            SetFlag<HardEvent::MTE1_MTE2>(evL1f2M[ai]);
            l1Set2[ai] = true;
            SetFlag<HardEvent::MTE1_MTE3>(evL1fM[ai]);
            l1Set[ai] = true;
        }
        // ---- B_hi -> L0B; mad(A_hi, B_hi); mad(A_lo, B_hi) ----
        for (int32_t gg = 0; gg < ng; ++gg) {
            LoadData(bL0M[gg * 16 * C0], bL1sM[gg * kw * C0],
                     LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0,
                                      static_cast<uint16_t>(ng - 1), true, 0));
        }
        SetFlag<HardEvent::MTE1_MTE2>(evL1f2M[2]);
        l1Set2[2] = true;
        SetFlag<HardEvent::MTE1_MTE3>(evL1fM[2]);
        l1Set[2] = true;
        SetFlag<HardEvent::MTE1_M>(evAMM);
        WaitFlag<HardEvent::MTE1_M>(evAMM);
        MmadParams mp1(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                       static_cast<uint16_t>(k1n * C0), 0, 0, initKc);
        Mmad(cL0M, aL0M[0], bL0M, mp1);
        MmadParams mp2(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                       static_cast<uint16_t>(k1n * C0), 0, 0, false);
        Mmad(cL0M, aL0M[aOff], bL0M, mp2);
        SetFlag<HardEvent::M_MTE1>(evMM1M);
        WaitFlag<HardEvent::M_MTE1>(evMM1M);   // both mads done reading L0B
        // ---- B_lo -> L0B; mad(A_hi, B_lo) ----
        for (int32_t gg = 0; gg < ng; ++gg) {
            LoadData(bL0M[gg * 16 * C0], bL1sM[NB * KC + gg * kw * C0],
                     LoadData2DParams(0, static_cast<uint8_t>(k1n), 1, 0,
                                      static_cast<uint16_t>(ng - 1), true, 0));
        }
        SetFlag<HardEvent::MTE1_MTE2>(evL1f2M[3]);
        l1Set2[3] = true;
        SetFlag<HardEvent::MTE1_MTE3>(evL1fM[3]);
        l1Set[3] = true;
        SetFlag<HardEvent::MTE1_M>(evAMM);
        WaitFlag<HardEvent::MTE1_M>(evAMM);
        MmadParams mp3(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                       static_cast<uint16_t>(k1n * C0), 0, 0, false);
        Mmad(cL0M, aL0M[0], bL0M, mp3);
        SetFlag<HardEvent::M_MTE1>(evMM1M);
        mmSet = true;
        if (doFix) {
            SetFlag<HardEvent::M_FIX>(evMFM);
            WaitFlag<HardEvent::M_FIX>(evMFM);
            FixpipeParamsM300 fp(static_cast<uint16_t>(na), static_cast<uint16_t>(ma),
                                 static_cast<uint16_t>(mg), static_cast<uint32_t>(sa.N), false);
            Fixpipe<float, float, CFG_ROW_MAJOR>(cGmM[cBaseM], cL0M, fp);
            SetFlag<HardEvent::FIX_M>(evFMM);
            fixSetM = true;
        }
    }


```

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

探针驱动（verbatim，`cube_probe/nd2nz/l2_test.py` 的测量函数与扫描循环）：

```python
def run(ws, flush_tiles, reps=5):
    best = None
    for _ in range(reps):
        out = torch.ops.npu.ndz_run(A, B, CYC, ws, 21 if flush_tiles else 20, 0, PA, [flush_tiles, 0, FLUSH_BASE, 0, 0])
        torch.npu.synchronize()
        c = CYC.cpu().numpy().astype(np.int64)
        del out
        for i in range(1, 4):
            while c[i] < c[i - 1]:
                c[i] += 1 << 32
        t = (int(c[1] - c[0]), int(c[2] - c[1]), int(c[3] - c[2]))
        if best is None or t[2] < best[2]:
            best = t
    return best


run(8, 0, reps=2)            # warm-up
run(8, FLUSH_TILES, reps=1)
sizes = [int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else "4,16,32,64,128,192,256,384,512,768,1024").split(",")]
print("tiles    MB   write us/t  GB/s | flush us/t  GB/s | read-back us/t  GB/s  (mode 20: right after the write)")
for ws in sizes:
    w, _, r0 = run(ws, 0)
    w2, f, r1 = run(ws, FLUSH_TILES)
    gbps = lambda us: 65536 / (us * 1e-6) / 1e9  # noqa: E731
    u = lambda t: t / ws / TICKS_PER_US  # noqa: E731
    print(f"{ws:5d} {ws * 64 / 1024:6.1f}   {u(w):8.3f} {gbps(u(w)):6.1f} | {f / FLUSH_TILES / TICKS_PER_US:8.3f} "
          f"{gbps(f / FLUSH_TILES / TICKS_PER_US):6.1f} | {u(r0):8.3f} {gbps(u(r0)):6.1f}   after flush: {u(r1):7.3f} {gbps(u(r1)):6.1f}")
```

核内探针的计时块（verbatim，`ndz_kernel.h` mode 20/21，写 N 个 64 KB tile 后紧接着逐个 Nd2Nz 读回；mode 21 前先冲 FLUSH_TILES）：

```cpp
        for (int32_t it = 0; it < iters; ++it) {
            DataCopy(aGm[static_cast<int64_t>(it) * chunk], ub, chunk);
        }
        PipeBarrier<PIPE_ALL>();
        cycGm.SetValue(0, static_cast<uint32_t>(cyc0));
        cycGm.SetValue(1, static_cast<uint32_t>(GetSystemCycle()));
        for (int32_t f = 0; f < pb.n; ++f) {
            DataCopy(aL1s[(f & 1) * MB * KC], aGm[flushBase + static_cast<int64_t>(f) * chunk], MkNz(pa));
            SetFlag<HardEvent::MTE2_MTE1>(evM21[0]);
            WaitFlag<HardEvent::MTE2_MTE1>(evM21[0]);
        }
        PipeBarrier<PIPE_ALL>();
        cycGm.SetValue(2, static_cast<uint32_t>(GetSystemCycle()));
        for (int32_t it = 0; it < iters; ++it) {
            DataCopy(aL1s[(it & 1) * MB * KC], aGm[static_cast<int64_t>(it) * chunk], MkNz(pa));
            SetFlag<HardEvent::MTE2_MTE1>(evM21[0]);
            WaitFlag<HardEvent::MTE2_MTE1>(evM21[0]);
        }
        PipeBarrier<PIPE_ALL>();
        cycGm.SetValue(3, static_cast<uint32_t>(GetSystemCycle()));
        return;
```

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

向量微基准（verbatim，`gmm_entries.cpp` 的 `p_vloop`）：

```cpp
// p_vloop: vector-only micro-benchmark (CH=8192 elements per iteration on UB-resident buffers).
// mode 0 = the real split sequence (4 ops + 3 PIPE_V barriers), 1 = 4x Cast f32->f16,
// 2 = 4x Cast f16->f32, 3 = 4x Sub f32, 4 = 4x PipeBarrier<PIPE_V> only.
extern "C" __global__ __aicore__ void p_vloop(GM_ADDR x, GM_ADDR hi, GM_ADDR lo, int64_t iters, int64_t mode)
{
    constexpr int32_t CH = 8192;
    TPipe pipe;
    TBuf<TPosition::VECCALC> bx, bt, bh, bl;
    pipe.InitBuffer(bx, CH * 4);
    pipe.InitBuffer(bt, CH * 4);
    pipe.InitBuffer(bh, CH * 2);
    pipe.InitBuffer(bl, CH * 2);
    GlobalTensor<float> xGm;
    xGm.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(x));
    LocalTensor<float> xf = bx.Get<float>();
    LocalTensor<float> tf = bt.Get<float>();
    LocalTensor<half> hf = bh.Get<half>();
    LocalTensor<half> lf = bl.Get<half>();
    DataCopyPad(xf, xGm[0], DataCopyExtParams{1, CH * 4, 0, 0, 0},
                DataCopyPadExtParams<float>{false, 0, 0, 0.0f});
    PipeBarrier<PIPE_ALL>();
    for (int64_t it = 0; it < iters; ++it) {
        if (mode == 0) {
            Cast(hf, xf, RoundMode::CAST_RINT, CH);
            PipeBarrier<PIPE_V>();
            Cast(tf, hf, RoundMode::CAST_NONE, CH);
            PipeBarrier<PIPE_V>();
            Sub(tf, xf, tf, CH);
            PipeBarrier<PIPE_V>();
            Cast(lf, tf, RoundMode::CAST_RINT, CH);
            PipeBarrier<PIPE_V>();
        } else if (mode == 1) {
            Cast(hf, xf, RoundMode::CAST_RINT, CH);
            Cast(hf, xf, RoundMode::CAST_RINT, CH);
            Cast(hf, xf, RoundMode::CAST_RINT, CH);
            Cast(hf, xf, RoundMode::CAST_RINT, CH);
            PipeBarrier<PIPE_V>();
        } else if (mode == 2) {
            Cast(tf, hf, RoundMode::CAST_NONE, CH);
            Cast(tf, hf, RoundMode::CAST_NONE, CH);
            Cast(tf, hf, RoundMode::CAST_NONE, CH);
            Cast(tf, hf, RoundMode::CAST_NONE, CH);
            PipeBarrier<PIPE_V>();
        } else if (mode == 3) {
            Sub(tf, xf, tf, CH);
            Sub(tf, xf, tf, CH);
            Sub(tf, xf, tf, CH);
            Sub(tf, xf, tf, CH);
            PipeBarrier<PIPE_V>();
        } else {
            PipeBarrier<PIPE_V>();
            PipeBarrier<PIPE_V>();
            PipeBarrier<PIPE_V>();
            PipeBarrier<PIPE_V>();
        }
    }
    PipeBarrier<PIPE_ALL>();
    GlobalTensor<half> hiGm, loGm;
    hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(hi));
    loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(lo));
    DataCopyPad(hiGm[0], hf, DataCopyExtParams{1, CH * 2, 0, 0, 0});
    DataCopyPad(loGm[0], lf, DataCopyExtParams{1, CH * 2, 0, 0, 0});
    PipeBarrier<PIPE_ALL>();
}
```

融合拆分（verbatim，`gmm_kernel_v5.h`）：

```cpp
    // Fused fp32 -> fp16 hi/lo split for one UB-resident block: one vector load, one store per plane and
    // the intermediate f32(hi) stays in a register (no UB round trips to t, no per-op PIPE_V barriers).
    // Same instruction sequence as Cast(f32->f16, RINT) + Cast(f16->f32, NONE) + Sub + Cast(f32->f16, RINT):
    //   vcvt(vh, vx, preg, ROUND_R, RS_ENABLE, PART_EVEN)   // hi in even 16-bit lanes
    //   vcvt(vhf, vh, preg, PART_EVEN)                      // f32(hi)
    //   vsub(vr, vx, vhf, preg, MODE_ZEROING)
    //   vcvt(vl, vr, preg, ROUND_R, RS_ENABLE, PART_EVEN)
    //   vsts(vh, h, i*64, PK_B32, preg); vsts(vl, l, i*64, PK_B32, preg)
    __aicore__ inline void VecSplitFused(LocalTensor<float>& x, LocalTensor<half>& h,
                                         LocalTensor<half>& l, int32_t count)
    {
        __ubuf__ float* xp = reinterpret_cast<__ubuf__ float*>(x.GetPhyAddr());
        __ubuf__ half* hp = reinterpret_cast<__ubuf__ half*>(h.GetPhyAddr());
        __ubuf__ half* lp = reinterpret_cast<__ubuf__ half*>(l.GetPhyAddr());
        __VEC_SCOPE__
        {
            vector_f32 vx;
            vector_f32 vhf;
            vector_f32 vr;
            vector_f16 vh;
            vector_f16 vl;
            uint32_t sreg = static_cast<uint32_t>(count);
            vector_bool preg;
            uint32_t step = 64;
            const uint16_t repeatTime = static_cast<uint16_t>((count + 63) / 64);
            for (uint16_t i = 0; i < repeatTime; ++i) {
                preg = plt_b32(sreg, POST_UPDATE);
                vlds(vx, xp, i * step, NORM);
                vcvt(vh, vx, preg, ROUND_R, RS_ENABLE, PART_EVEN);
                vcvt(vhf, vh, preg, PART_EVEN);
                vsub(vr, vx, vhf, preg, MODE_ZEROING);
                vcvt(vl, vr, preg, ROUND_R, RS_ENABLE, PART_EVEN);
                vsts(vh, hp, i * step, PK_B32, preg);
                vsts(vl, lp, i * step, PK_B32, preg);
            }
        }
    }
```

调用处的开关（verbatim）：

```cpp
            if (useFused_) {
                VecSplitFused(x_[q], h_[q], l_[q], cnt);
            } else {
                Cast(h_[q], x_[q], RoundMode::CAST_RINT, cnt);
                PipeBarrier<PIPE_V>();
                Cast(t_, h_[q], RoundMode::CAST_NONE, cnt);
                PipeBarrier<PIPE_V>();
                Sub(t_, x_[q], t_, cnt);
                PipeBarrier<PIPE_V>();
                Cast(l_[q], t_, RoundMode::CAST_RINT, cnt);
            }
```

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

发行守门（verbatim，`torch_binding.cpp` 注释与条件）：

```cpp
// ---- Stage 6d: v5 ring route. Guard (gmm_kernel_v5.h scope): 2D, N%16==0, N<=128 (=NB: the ring wins
// only the SINGLE-tile-N family; N>128 runs the tile-outer per-(tile,kc) re-pack slow path and measured
// 0.60-0.71x of v4 on contract cases 19/35/41, board 17:4x — those shapes stay on gmm_v4),
// K%16==0, K>=2048, non-skinny, non-tiny. Anything else falls back to gmm_v4 unchanged.
// Ring = 1 MB (board-measured optimum, see ring_slots below). GMM_RING_SLOTS overrides the ring depth
// (slot count; the workspace is sized from the same value).
```

```cpp
    const bool ringOK = (s.mode == 0 && !skinny && s.N % 16 == 0 && s.N <= 128 && s.K % 16 == 0 &&
                         s.K >= 2048 && static_cast<int64_t>(s.rows) * s.N > 1024);
```

```cpp
    const bool ringOK = (s.mode == 0 && !skinny && s.N % 16 == 0 && s.N <= 128 && s.K % 16 == 0 &&
```

慢路径分支（verbatim，旧 `GmmRing::Run` 的 multi-tile 分支）：

```cpp
            } else {
                // multi-tile group: the L0C tile must own its whole k accumulation, so tiles run outer
                // and each (tile, kc) re-packs the slab (slow path; not the target family)
                for (int32_t m0 = 0; m0 < SMv; m0 += MB) {
                    for (int32_t n0 = 0; n0 < SNv; n0 += NB) {
                        for (int32_t kc = 0; kc < chunksM; ++kc) {
                            int64_t hiOff, loOff;
                            if (bWholeM) {
                                hiOff = bGmBaseM + static_cast<int64_t>(kc) * KC * sa.N;
                                loOff = nBhalves + hiOff;
                            } else {
                                hiOff = PackSlab(kc);
                                loOff = hiOff + static_cast<int64_t>(KC) * sa.N;
                            }
                            TileKc(m0, n0, kc, hiOff, loOff, true);
                        }
                    }
                }
            }
```

## 性能影响

同一算子同 shape（Case 20）成对墙钟，板 90（各轮相对值配参照路线；来源平台：310b）：

- 排序前第一版全令牌 `GmmRingV2` 同进程相对旧 `GmmRing` 约 0.61×、相对 `gmm_v4` 约 0.48×。
- 跨块排序（pack 提前）相对排序前第一版约 0.875×；同进程与已含排序的 `gmm_v5` 基本持平（约 1.00×），相对 `gmm_v4` 约 0.42×（参照：排序前第一版 / 同版 `gmm_v5` / `gmm_v4` 整平面路线；`wholeB` 对照组仅用于二分，约为排序前第一版的 2.09×）。
- 叠加 `TileKcFast` 相对排序前第一版约 0.839×、相对排序后版本约 0.96×；同进程相对 `gmm_v5` 约 0.99×，相对 `gmm_v4` 约 0.40×（参照：排序前第一版 / 排序后版本 / 同版 `gmm_v5` / `gmm_v4` 整平面路线）。
- 流量账：B 的 L2 Nd2Nz 读 192→128 KB/chunk（−33%）；A strip 48→32 条/chunk；MTE1 LoadData 27→19 次/chunk。
- 后续宽 N 墙钟（5 例）相对 `gmm_v4` 分别约 0.34×/0.38×/0.35×/0.36×/0.51×（参照：`gmm_v4` 整平面路线；来源平台：310b；见 [wide N 守卫卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 同算子两条环大小路线（板 90，同 shape Case 20，同会话墙钟）：1 MB 环相对 2 MB 环约 0.90×，0.5 MB 与 1 MB 基本持平；相对 v4 整平面路线约 0.77×（参照：2 MB 环 / v4 整平面路线；来源平台：310b）。
- 微基准探针带宽观测量：≤4 MB 工作区写 142–155 GB/s、写完立刻读 165–197 GB/s；8 MB 写 73 GB/s、读回 26 GB/s；冷读 43–48 GB/s（来源平台：310b）。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 同算子拆分器（n=8M）两条路线探针观测量：融合 `tok_fused` 38.9 GB/s vs 未融合 `tok_double` 38.4 GB/s（1.013×，0.206 vs 0.209 ns/el；来源平台：310b）。
- 生产 `gmm_v5` 在 Case 20：融合后的读数相对融合前（高层 Cast/Sub 版本）墙钟约 0.96×（约 −4%；非单变量估计——两测量之间还合并了 `PipeBarrier<PIPE_M>` 等其它改动与代码布局变化，只作量级参考，不作融合精确收益；参照：融合前高层 Cast/Sub 版本；来源平台：310b）。
- 向量下限（`p_vloop` 微基准观测量，来源平台 310b）：4-op 拆分实测 0.1685 ns/el；屏障成本 0.0120 ns/el（约 7%）；单 op 分解 mode1/2/3 分别为 0.5519/0.5696/0.3196 ns/el（各 4 次 op）。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

同批 20 例抽样（板 90，同一构建；v5/v4 为相对旧 v4 的加速比比值，耗时比为其倒数，表中已给出换算；参照：旧 v4 路线）：

- 单 tile-N 环族 8 例：相对 v4 提速，加速比比值 1.03–1.65（耗时 0.61–0.97×）。
- 被排除的三例：Case 19/35/41 的比值 0.60/0.71/0.62（耗时约 1.67×/1.40×/1.60×，慢 29–40% 加速比）。
- 守门修复后三例：相对 v4 的比值 1.01/1.00/1.01（耗时基本 1:1，回到 v4 水平）。

## 预防

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 环形工作区配置后先在目标板上扫 0.25–64 MB 曲线；不要把环开到 ≥4 MB。
- 把输入 fp32 读和 C 写也计入 L2 竞争：留余量，实战取 1–2 MB（最终默认 1 MB）。
- 「写完立刻读」的负收益要当心：超过 L2 容量时比冷读更慢，不是持平。
- 探针输入一律 host 生成再 `.to(device)`，避免 `torch.randn(device=...)` 触发 te_fusion 子进程。

## 验证信号

以下信号来自 310B 环形引擎开发网格、`probe_v7time.py`/`probe_s6e.py` 与 msprof 采样。

- 排序后最小复现与 ct20 PASS：`off:88,2176,128,11` mr=0.999822、`off:44,2560,128,11` mr=1.000000，`PROBE_ALL_PASS`；`ct20` mr=1.000000；排序后版本 gmm_v7（slots=2/4/7 三档差异在约 0.5% 内）相对排序前第一版约 0.875×；同进程 `gmm_v5` 已切到同一排序、两者基本持平（约 1.00×）（参照：排序前第一版 / 同版 `gmm_v5` 路线）。（来源平台：310b；证据等级：tool_observed）
- `TileKcFast` 后同 shape 墙钟 gmm_v7 相对排序前第一版约 0.839×、相对排序后版本约 0.96×；同进程相对 `gmm_v5` 约 0.99×；相对 `gmm_v4` 约 0.40×（参照：排序前第一版 / 排序后版本 / 同版 `gmm_v5` / `gmm_v4` 整平面路线）。（来源平台：310b；证据等级：tool_observed）
- 8 个 dev spec（含 K 尾 2056/6888、宽 N=640/512、旧 TileKc、多 tile）全 PASS；生产入口 `gmm_v5` 的 ct25/ct26/ct10/ct13 全 PASS（mr 0.999645/1.000000/1.000000/0.999911）。（来源平台：310b；证据等级：tool_observed）
- 环形 39 例网格两遍 PASS、无数值 diff（最终构建上两遍 40 行 PASS）。（来源平台：310b；证据等级：tool_observed）

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

以下信号来自 310B 的 L2 驻留探针（板 90，mode 20/21，64 KB tile，`GetSystemCycle` 5 次取最小）与环形路线实测。

- 工作区 0.25/1/2/4 MB：写 142.1/152.0/147.8/154.6 GB/s，写完立刻读回 164.5/190.9/196.5/188.6 GB/s；冲刷后冷读 43.0–47.2 GB/s。（来源平台：310b；证据等级：tool_observed）
- 工作区 8 MB：写 73.4 GB/s，写完立刻读回 25.8 GB/s，比冷读 42.6 GB/s 慢约 1.84 倍；16/64 MB 读回 33.4/42.7 GB/s 逐步接近冷读。（来源平台：310b；证据等级：tool_observed）
- 同 shape Case 20 环形路线：1 MB 环相对 2 MB 环墙钟约 0.90×，0.5 MB 环与 1 MB 持平，相对 v4 整平面路线约 0.77×（参照：2 MB 环 / v4 整平面路线）。（来源平台：310b；证据等级：tool_observed）
- 环形引擎 v2 在 Case 20 上 slots=7 相对 slots=2 的墙钟约 1.037×（槽更多/环更大略慢；参照：slots=2 环），为后来把默认环从 2 MB 下调提供旁证。（来源平台：310b；证据等级：tool_observed）

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

以下信号来自 310B 上 `p_vloop` 微基准、`p_split` 逐字节对照与生产网格。

- `p_vloop`（8192 元素 ×2000 次，UB 驻留）：mode 0 真实拆分 1380.2 ns / 8192 el = 0.1685 ns/el；mode 4 仅 4×PIPE_V 98.7 ns / 8192 el = 0.0120 ns/el；mode1/2/3 分别 0.5519/0.5696/0.3196 ns/el。（来源平台：310b；证据等级：tool_observed）
- 同次运行的 39 例网格两遍 PASS（`PASS lines p1: 40 / p2: 40`，无数值 diff）。（来源平台：310b；证据等级：tool_observed）
- 融合拆分 `tok_fused` 在 n=28033/100000/123/1/17 上与 `p_split_ref` 各 20 次逐字节相同；探针吞吐 38.9 GB/s vs tok_double 38.4 GB/s；生产 Case 20 相对融合前（高层 Cast/Sub 版本）墙钟约 0.96×（非单变量，同环境还合并其它改动；融合本身的对照是探针 `tok_fused` 38.9 vs `tok_double` 38.4 GB/s；参照：融合前路线）。（来源平台：310b；证据等级：tool_observed）

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

以下信号来自 310B 的 `perf_chunked` 正式口径抽样（板 90）与守门复测。

- 首轮 20 例抽样：环族 8 例相对 v4 的加速比比值 1.03–1.65；三个守门违规例 Case 19/35/41 的 v5/v4 比值为 0.60/0.71/0.62（耗时约 1.67×/1.40×/1.60×）；形状统计确认三者 N=512/336/512 > NB=128，而环族全部 N=128。（来源平台：310b；证据等级：tool_observed）
- 守门加 `N<=128` 后只复测 19/35/41：相对 v4 的比值 1.01/1.00/1.01（恢复持平）。（来源平台：310b；证据等级：tool_observed）

## 失效边界

- `TileKcFast` 只适用于 `Mg≤16` 且 `N≤NB` 的 one-tile 窄 N 组；`N>128` 需走宽 N tile 模式，否则会掉进 tile-outer 重打包慢路径（见负结果卡）。
- 快路径要求 `mad1` 与 `mad2` 之间加 `PipeBarrier<PIPE_M>`（本卡完整代码节选的版本尚未加，随后修复；不加会在短 Mmad/K 尾触发 aicore 0x26，见 [L0C 冲突卡](../runtime/l0c_back_to_back_mmad_0x26_conflict.md)）。
- `K%16≠0` 的尾块需要 kw=ceil16、ZeroHalo 与 A 右补零（见 [K 尾卡](../precision/chunksm_division_drops_k_tail_chunk.md)）；`K>65535` 或 `ma%16≠0` 的 A 不能走 Nd2Nz，会走 staged 分支。
- 未验证场景：多核、多 tile 组保留的快路径、其他 dtype；`wholeB` 对照组仅用于二分。
- 未决项：`TileKcFast` 的收益随 N/Mg 的边界（何时退出快路径最划算）没有参数化扫描；宽 N 路径与快路径的代码复用仍有两套实现。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 超过 L2 容量（≥8 MB）是负收益：写完立刻读比冷读更慢。
- 本测量是只有工作区一股流量的干净合成；真实 kernel 中 fp32 读、C 写、外部项目流量一起过 L2，留给环的容量更小（实战 1–2 MB）。
- 多核并发或多流场景未验证；L2 容量与争用模型随板态/其他进程变化。
- 未决项：真实 kernel 中环大小与 C 慢写档/外部流量交互的定量模型未建立；最终环大小是实测扫描选取而非容量公式推导。
- 其他芯片代际的 L2 容量与行为未验证，推断可迁移但需重测。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 本卡的 `0.1685 ns/el` 下限只对 fp32→fp16 hi/lo 这一组 4 op 序列、当前板态时钟（约 1.55 GHz）测得；换时钟档位或其他 op 组合需重测。
- `VecSplitFused` 只在 8192/16384 级块长与 K 尾小长度上对照通过；对极端非对齐 count（tail）依赖 `plt_b32` 的 `POST_UPDATE` 与 `(count+63)/64` 循环，超出此范围未测。
- 融合自身收益以探针单变量对照为准（38.9 vs 38.4 GB/s，约 +1.3%）；生产读数约 0.96× 为非单变量量级参考（旧估计 3–7% 未做同构建单变量复测）。若内核主要时间在 MTE2/MTE3 而非 V，收益会被掩盖为 0。
- 未验证场景：多核、其他数据类型、非 UB 驻留的拆分场景。
- 未决项：V 下限在不同块大小（<8192 / >8192）与不同频率档位下的曲线未扫；`__VEC_SCOPE__` 融合对寄存器压力与编译结果的影响未单独分析。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

- 该守门只适用于 `N>128` 时不希望走 tile-outer 重打包；后来宽 N 用独立 tile 模式（`mode==0 && !skinny`；`TilePackTok` + `N%8==0` + `N≤1664` + `rows≤32·G`；`K>=256`、`rows·N>1024`）替代，不能与本卡的旧路径混淆。
- 对于 `N<=128` 但 `M>MB`（多 m-tile）的组，本守门没有单独区分；本次开发的环形契约形状为单 m-tile（或行数≤16），其他形状未验证。
- 负结果只说明「tile-outer 重打包旧路径」被 banned；不否定宽 N 的环形思路（由新 tile 模式实现）。
- 未决项：多 tile 组若将来要用环形，如何避免重打包（多 L0C/partial-C/批同步）未在 310B 上验证。

## 坏实践

- 在 one-tile 循环里把 pack 与当前 kc 的 cube 命令同序发出：MTE2 队列被 `evPk` 等待堵住，下一块 DRAM 读不进来。
- 三平面顺序按 hi·hi、hi·lo、lo·hi 每次都重读 B_hi：多 64 KB L2 读/chunk，L0B/L0A 重复加载。
- 快路径里把 mad1/mad2 直接背靠背放而不加 M 屏障（见 [L0C 冲突卡](../runtime/l0c_back_to_back_mmad_0x26_conflict.md)）。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 把工作区开到 8 MB 以上并指望「写完马上读会命中 L2」：实测 8 MB 读回比冷读还慢。
- 只在干净探针上定容量、不在真实 kernel 上扫：真实流量会挤占 L2。
- 用整张平面写回 DRAM 再读三遍（操作数 14 B/元素）而不利用 ≤4 MB 的 L2 环。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 只看 msprof 的 mte2 占比就把算子判成搬运受限：该时点 V 时间与总耗时吻合，继续优化 MTE2 无收益。
- 用小块（32768 元素）的墙钟来测拆分吞吐：被宿主/调度噪声主导。
- 只去掉 `PipeBarrier<PIPE_V>` 想省时间：屏障仅占 0.0120 ns/el（7%），且破坏 V 管线内顺序。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

- 把 `N<=640` 这种「看起来走得通」的宽守门直接放进生产：多 tile 组悄悄走进 tile-outer 重打包，小 samples 或只看大 shape 时容易漏掉薄组回归。
- 只按「环形新增形状」评估收益而不看哪些形状变慢：本次 8 例提速掩盖了 3 例慢 29–40%。
- 多 tile 组用 kc-outer 结构又想让 L0C 跨 tile 存活：L0C 容不下多 tile，最终只有重打包一条慢路。

## 误诊

- 曾把整体慢归因于「每个 Mmad 后面 `PipeBarrier<PIPE_M>` 挡住标量线程」；后续用画像与对照实验证伪——主要串行来自 staged 搬运和每 chunk 的 B 重复读，去掉屏障本身并不能加速。这里引入 M 屏障只在快路径的背靠背累加间保留。

### 补充案例：L2 容量 4–8MB：环形工作区 ≤4MB 才命中

- 曾有 agent 自己写的 `p_ring` 探针量出「所有工作区每 chunk 的墙钟都与大小无关」：因为每 chunk 串行 Set/Wait 事件对，被单核标量线程的等待往返主导，量不到带宽；干净测量必须核内 `GetSystemCycle` 且流水化。

### 补充案例：fp32 拆分向量下限与 __VEC_SCOPE__ 融合

- 「brief 里的 MTE2 下限」没有计入 V 成本：实际拆分是 4 个向量 op、下限约 0.161–0.1685 ns/el；以 87.2M 元素折算的 V 时间与旧引擎实测吻合，说明当时是向量受限而非 MTE2 受限。这是本次开发修正的假设。

### 补充案例：Tile-outer 逐 tile 重打包慢 29–40%，守门 N≤128

- 抽样早期出现过「19/28/32/35/41 都算薄组，是否都回归」的疑问；逐例对照显示同为 N>NB 的多 n-tile 薄组中只有 19/35/41 回归（0.60/0.71/0.62），28/32 基本持平（1.02/0.99；35 与 28 同为 N=336、rows/G=7，差别在 K=7088 vs 3800 的重打包量）；守门用 N≤NB 保守排除多 n-tile，而非 rows/G 判据。
