---
type: Runbook
title: GroupedMatmulSwigluQuant 实测优化经验（910B2C）
description: GroupedMatmulSwigluQuant 在 910B2C 上的实测优化轨迹：两 kernel 分解 + 三条 dispatch
  路径为最优结构，K1 tile 面的 rate 定律与 (BM,BN) 不变量、BK=256 内点、num_stages 死旋钮、融合编译级不可行等已封死轴，含逐
  case 实测数字与复刻口径。
tags: [task.optimization, topic.mixture_of_experts, topic.tiling]
status: stable
sources: []
created_at: '2026-11-09T08:58:27Z'
updated_at: '2026-12-09T01:52:49Z'
platforms: [a2]
---

# GroupedMatmulSwigluQuant 实测优化经验（910B2C）

> 实现手册（设计约束/算法骨架）见 [matrix_compute__groupedmatmulswigluquant](../../guides/operator_playbooks/matrix_compute__groupedmatmulswigluquant.md)；该手册的 1.3202x 基准与「上限 1.3995」结论已被本卡 1.9744x 实测取代。

适用范围：60 个 case，`x=[M,K]` int8、`weight=[E,K,N]` int8、`H=N/2 ∈ [128,2048]`，全部 `K%256==0` 且 `N%256==0`（gene-fusion-1105 / mcts-1105 r22；masking 分支在本 case 集上零覆盖）。环境口径：CANN 8.5.1 / triton 3.2.0 / torch_npu 2.9.0 / Ascend 910B2C；num_aicore=24、num_vectorcore=48；UB 192KB（1,572,864 bits）、L0C 128KB（int32 acc ⇒ `BM·BN ≤ 32768`）、cbuf 512KB（4,194,304 bits）。

## 0. 可迁移规则速查（跨算子成立的条件性结论）

| 规则 | 成立前提 | 判据/验证信号 |
|---|---|---|
| acc tile 乘积由 L0C 容量钉死（`BM·BN·4B ≤ 128KB`） | int32 累加、910B2C | 越界是 `PlanMemory Failed`，不是变慢 |
| 权重流受限时 `T ∝ mt·K·N/rate(BN)`，与 tile 切法无关 | 带宽受限的 grouped GEMM | 逐 case 时间对 (BM,BN) 平面平坦 |
| epilogue 融合可行性 = 跨 k 循环保活的中间量能否装进 UB | 融合候选评估 | 保活量 > UB 即编译级不可行，不用试 |
| 编译诊断可当测量用（报错直接给预算 bits 数） | PlanMemory/UB 溢出 | 报错 bits 差值即超出的量 |
| 判 <1% 改动必须同进程交错 paired A/B | 一切微调评估 | A/A 噪声 ±0.2% 起步 |
| 跨窗口/跨卡绝对值不可比，只认同窗锚臂比值 | 跨机或跨时段比较 | 同窗 A/A 标定当窗噪声带 |
| 聚合总耗时比 ≠ 逐 case 比值的几何平均，两者可能反号 | 汇总成绩口径 | 两个口径同时算一遍对照 |
| 小 case 先扣 per-launch 固定成本再谈优化 | M≤200 类小 case | 固定成本 / case 时长占比 |
| 等价改动可用编译缓存 + npubin sha256 判等价（零设备成本） | 只改非代码路径 | sha256 相同即等价 |

## 1. 最优结构与最终实测

- 现行最优结构：两 kernel 分解（K1 `_gmm_dequant_kernel` persistent grouped GEMM + K2 `_swiglu_dquant`（1-D，H>768）/`_swiglu_dquant2d`（2-D，H≤768）量化）+ 三条 dispatch 路径（WIDE BM=64/BN=512、STD BM=128/BN=256、H∈{128,256} 单 kernel 全融合）。所有被测替代组合都持平或更差（mcts-1105b r1）。
- 成本结构（各窗口一致）：K1 占 80.9%~84.9%（`aic_mte2` 0.70-0.82，装载管道受限），K2 占 15%~19%（`aiv_vec` 0.74-0.84，向量链受限），fused 仅 case49/c60 命中（mcts-1105b r1 / mcts-1105tail r8 / 1106mzy-best r2）。
- 最终实测：**独立审计交付值 1.9744x**（1106 批 r37，60/60，窗口 C；impl 5.6533ms）。臂内自锚读数（gen-21 1.98988 → gen-32 2.0322）按验收口径不作准——该批次三次独立审计均未复现自锚的 2.0+，自锚口径系统性高估约 3~4%。注意与早期臂的上界结论冲突：gene-fusion-1105 论证「两段式分解 geomean 上限约 1.9x」、mcts-1105 论证「≈1.94x 仍是上界、2.0x 物理不可达」；1106 系臂靠新增 split-K（G115）等机制越过旧上界，**以 1106mzy-d3 为准**，但跨窗口绝对值不可直接比（见 §4）。
- 早期里程碑（同源重建链，逐位一致）：起点 1.5622x → K2 栈重建 1.6714x（K2 −15.6%，mcts-1105 r11）→ K1 4 块在飞源码级流水 1.8596x（e2e +8.74%，mcts-1105fused r5）→ device 侧波次安全选点 1.7712x（+2.68%，mcts-1105tail r14）→ mt-invariant 下移 1.7655x（+1.00%，1105tail r15）。
- K1 有效流率分档（rate 定律，判一切 tile 提案先查这条）：权重流带宽 **0.32 TB/s @ BN=128 / 0.75-1.06 @ BN=256 / 1.14-1.43 @ BN=512**（mcts-1105 r3/r18、1106mzy-d3 G182/G191 复核；BN=128 实测只有 BN=256 的 0.383/0.415）注意 case38（BM=128/BN=256）实测 0.56 TB/s 落在该区间下界之外，属短 K/特定 E 的例外，按区间估算 K1 时先把 case 归组。
- K1 时间账：`K1 ≈ mt·K·N / rate(BN)`，`mt = Σ_e ceil(R_e/BM)`（R_e 为 expert e 的真实行数）。case38 实测：BM=64/BN=512 读 470MB @ ~1.11-1.36 TB/s 与 BM=128/BN=256 读 235MB @ ~0.56 TB/s 打平（409.62 vs 408.14us）——流量减半被带宽减半精确抵消，这就是「K1 tile 面平坦」的物理原因。
- 宽档（BM=64/BN=512）门：`avg_m <= 128 且 E·K·N >= 200MB`；wbytes 是使能条件不是代理量——<200MB 时 `rate(512)/rate(256) ≈ 1.0`，扩展方向 7/7 全负（c13 0.9006、c59 0.8680）；整体关掉宽档 4 例 K1 掉到 0.758（c4 0.653/c26 0.628/c39 0.807/c38 0.964）。**现网守卫不要再动**（mcts-1105 r18/r20）。
- 物理上界（两 kernel 分解内）：K2 全免费 → geomean 2.6555x；权重只读一遍 @1.06 TB/s → 4.83x。**5.0x 高于该分解的物理上界**（mcts-1105b r1）。
- 重权重 case（c37 0.865 / c38 0.762 / c7 0.940 / c1 0.968 / c39 0.970 / c25 0.996）是 geomean 的唯一剩余杠杆，而它们只剩「少搬字节」，字节被 L0C 钉死（mcts-1105 r17）。
- pipe 画像基线（判「还有没有气」用）：K1 `aic_mac` 0.26-0.53 / `aic_mte2` 0.70-0.82 / `aic_mte1` 0.32-0.44 / `aic_scalar` 0.17-0.47；K2 `aiv_vec` 0.74-0.84 / `aiv_mte2` 0.06-0.09 / `aiv_mte3` 0.13-0.20（mcts-1105 r4 / 1105tail r6）。
- K2 逐 case 占比 3.7%~34.8%（中位 22.4%），H=1024 组（25 例）约 22% 是最大单一可打击面，H=2048 组（9 例）只占 8.1%（1105tail r8）。
- int8 cube 天花板实测 298-301 TOPS（c1/c7/c25；分母不要用 510）；dot 峰值随 BM：128→352 TOPS、64→248、32≈120、16≈65（1105tail r1 / 1023-default Physics）。

## 2. 已实测封死的优化轴（勿重复尝试）

K1 tile / 流量轴（5+ 次独立复现，累计 21+ 组配置实测）：

- **(BM,BN) 面是数学不变量**：`acc = BM·BN·4 ≤ 128KB` 锁死乘积，rate ∝ BN，`T ∝ mt·K·N/rate(BN)` 与切法无关。BM=256/BN=128 四次独立判负（+38%~+74%；case38 402.85→573.85us = +42.4%）；BM=256/BN=512 等 `BM·BN > 32768` 全部 `PlanMemory Failed`（128×512、256×256、192×256、96×512、64×1024 全灭），「双半高 acc 共享权重 tile」同样失败。**在本 case 集（K%256==0 且 N%256==0）内 BN 不得低于 256**——`N%256!=0` 的 4 例走 BN=128 fallback 是实测正确选择（见 §3）（gene-fusion-1105c G202 / 1105tail r10 / 1106mzy-d3 G191 / mcts-1105 r2/r12）。
- **BK 轴两侧封口**：BK=128 +8.8~12.8%（`aic_mac` 0.582→0.474，c7 263.0 vs 203.4us）；BK=512 +2.3~+3.0%（[512,256] int8 = 128KB 压掉双缓冲，`aic_mte2` 0.66-0.81→0.54-0.71；1106mzy-d3 r20 两剂量 K1 geo 1.0232/1.0341）；BK=256 是内点（gene-fusion-1105 / 1106mzy-d1 / d3 r20 G085）。
- **num_stages 全档死旋钮**：ns=2/3/4 逐例 ±0.3%；宽档 ns=3→2 反而 −2.2%（维持 3）；「ns×(BM·BK+BK·BN) 名义超 UB」不等于编不出（编译器自行降档）。手工跨迭代预取结构性不可编译（loop-carried 2D tile）；循环级 `tl.range(num_stages=…)` 同样死（1.0002x）（gene-fusion-1105 G021/G023/G044/G045 / mcts-1105 r18）。
- **tile 序**：m-fast（同 expert m 块连续）+17.6% K1（case37 624.6→734.6us）、宽行分支 m-inner c38 +13.4%；wave 对齐 tile swizzle case37 +14.76%、case38 +16.12%。机理：n-fast 让 24 个并发 program 共享同一 m-tile 的 x（L2 去重 16x）与相邻权重列切片（凑满 512B line）；任何置换都打回来。改 tile 序前先算 `NUM_PROG % NT_N`（mcts-1105 r5 / 1105b r3 / 1105tail r8）。
- **每 tile `group_list` 标量前缀扫描免费**：重复 4 次 Δ=+0.06%；全删只值 −0.45%（8 case × 8 reps）；跨循环标量表外提破坏流水（`aic_mte2` 0.80→0.44-0.70）。向量化/cumsum 版 +49%~+55%（`tl.sum` 插 block sync）。**不要为它重构 kernel**（mcts-1105 r3 / 1106mzy-d3 r22 / gene-fusion-1105 G020）。
- **K1 epilogue 不是杠杆**：删整条两级 dequant 只省 1.3%~2.6%；第二级乘改 fp16 省 0.9%；epilogue scale load 提前零效应；`acc = tl.zeros` 首迭代 peel 免费（编译器已折入）。**「K1→K2 工作量迁移」按价码算**：K2 每行 +1 标量 load 弹性 +13%~29%（x_scale 下沉实测 K1 −0.8~−1.6% 但 K2 +12.9%~+28.6%，净负）（mcts-1105 r10/r15 / mcts-1105b r2 / gene-fusion-1105 G020）。
- **融合进 K1 epilogue（SwiGLU/amax）编译级不可行**：gate 半区跨 k 循环保活需 257.25KB > 192KB UB（`requires 2107392 bits while 1572864`）；双顺序 k-loop 不共享 UB（两趟之和，删光 swh 相位仍需 4,260,352 bits）；gate+up 双 acc 实测 c7 +81.2%/+83.2%；dot 宽度砍半（N 256→128 两条 dot）K1 +131~+158%。三域独立复现，全部封死（mcts-1105fused r2/r3 / 1106mzy-d3 r32 / 1105tail r7）。
- **stream-K / split-K**：旧臂判负（int32 部分和 [BM,BN]=128KB，每 case ≈12MB 额外流量，一阶模型 60 例几何平均 1.0014x；尾波 split 与主 K1 同 kernel 恒 +3.6us/例）。**但 1106mzy-best r2 的 G115（带门控 `_gmm_splitk` + `_splitk_reduce`）实测净正**：翻转集 5 例（43/45/55/57/60），DiD +0.1458 / 净 +19.0us；现网准入经反向验证正确（强关 case45 +9.44%、case57 +4.03%）。WIDE tile 上 split-K 一律负（d3 G134：idx25 280.46 vs 268.26us）。结论：只保留 G115 门控形态，其余 split-K 变体仍封死；reduce 真实代价 `3.91us + 0.358us/MB`。
- **CV 双流水负资产**：拉满核的 kernel runtime 串行化（c7 K1‖K2 310.79 vs 串行 310.27us，完全没重叠）；官方口径是 per-kernel 求和，排队把被压 kernel 记账撑大（K2 76.3→271.1us）（1105tail r5）。
- **单 kernel 全融合扩到 H≥256 之外**：H≥384 三次独立封口（case55 +77.5%、case56 +112.8%；H=512 双 acc 编译失败 2×[64,512]=256KB > 128KB；H=512 chunked 融合 0.645x 六例全负）。1106mzy-best r2 进一步收缩：融合门只留 **H==256**（case49 融合 19.6 vs 拆分 39.2us 好；case60 H=128 融合 16.7 vs 11.6us 差，去掉 H=128 白捡 5.1us）。host 侧用解析代价模型重推派发实测 −2.1%，1105 的守卫链是强局部最优（1106mzy route-3）。
- **胖 tile / 薄 BN 换并行都必亏**：N%256!=0 的 4 例用非 2 幂宽 BN（192/224/320/384/448）全线更慢最高 2.3 倍（per-core 流率随宽度升但 tile 数掉得更快，makespan = `ceil(tiles/24) × 每 tile 时间`）；BM=32 填核 0.66x（1.5~1.9x 变慢）。欠载 case 不是占用率不足，是每-launch 固定底（mcts-1105 r8 / gene-fusion-1105 G052）。
- **cache hint / 对齐断言 / block_ptr 全为零或负**：`cache_modifier=".cs"` 校正后 −0.28%（且进 AutoBlockify 黑名单）；`eviction_policy="evict_last"` 零；`tl.max_contiguous`/`tl.multiple_of` 纯噪声；`tl.make_block_ptr` +1~3% 变慢（mcts-1105 r15 / gene-fusion-1105 G047/G060 / mcts-1105b r1）。

K2 轴：

- **K2 是向量链/发射受限，不是描述符受限**（以后臂结论为准）：`aiv_vec` 0.74-0.84；删 3/7 描述符零收益甚至为负（7→4 K2 +32.41%/+21.52%，合并 q store +4.98%，lookahead 预取 +12.27%）。早期「每行 4 描述符 × 218ns」模型被 1106mzy R6 证伪。K2 1-D 成本模型：`K2 = 4.11us + 0.35us/行/程序 + 0.525ns/(行·元素)`（21% 发射地板 / 36% 逐行搬运 / 43% 向量链）（mcts-1105 r12 / 1106mzy R6）。
- **K2 的 [R,CH] 2-D 形态 UB 律**：`UB ≈ 0.414KB × CH + 6KB × R`（预算 192KB）⇒ CH=384 只 R≤5 可编；**CH=448 编不过**（MLIRCompilationError；H=448 用 CH=224 两块，仍比 CH=256 快 4.7%）；CH=512 一律不行（按 `0.414KB×CH + 6KB×R` 代入 R=2：CH 项 212KB + R 项 12KB = 224KB > 192KB UB）。PlanMemory 报错带精确 bits，两次失败即可二元拟合该律。H>768 的 2-D 单遍/多 chunk 形态六次独立判负（H=1024 三 chunk 0.866x、四 chunk 0.9253x、交错修复后仍 0.8819x）；两遍结构把向量工作量翻倍。2-D 只用于 H≤768（1105tail r12 / gene-fusion-1105 G031/G040/G041 / 1106mzy route-1）。
- **`tl.trans`/`tl.split`/`tl.join` 做 load 合并是病态实现**：reshape+trans+split 合并 gate/up 实测 4129us vs 26.8us（慢 154x，H=1024 运行期 196.6→4330.2us）；`tl.trans([2,BN2])` 慢 124 倍、join 版 150 倍。绝对不要用（mcts-1105b r1 / gene-fusion-1105 r7 / gene-fusion-1105c G101）。
- **K2 num_stages / 掩码消除 / 廉价算术替代全封死**：ns 1-4 逐例相同；恒真 mask 编译器已折叠（B/A 0.998~1.002）；fdiv/exp2/fp16 silu/结合序重写全在 ±1.5% 内或为负；`tl.sigmoid` 无硬件折叠；`tl.fma(sw,qs,0.5)` 无增量（bishengir 已融合 mul+add）；amax 两级 reshape 归约更慢。910B2C 无 SIMT 快速 transcendental 通路（fast_expf/fast_dividef 退化同 IR，rcp_rn 不可编译）（gene-fusion-1105 G015/G022/G032 / 1106mzy R13 G028 / d3 r11）。
- **1-D K2 行块 R>2 全面变慢**（R=4 0.848x、R=8 0.480x；jit 辅助函数版多 chunk 驻留翻负）；`loop_unroll_factor=2` 0.679x。多份驻留必须手工内联且 R=2 封顶。2-D 的 R 不能按 H 一刀切，必须按 `(H,M)` 实测定表（(512,1024) R=16 慢 13.5%、(512,2048) R=16 快 9.0%、H=768 全族 R=16 快 12~27%）（gene-fusion-1105 G019/G070/G066 / 1105tail r11-r13）。
- **K2 逐 op 归因（删一条测一条，定价表）**：行归约（abs+max）占 28%~33.1%、silu（exp+add+div）占 13.7%~17.3%、量化尾段 7.3%、fp16 往返 3.8%；每条 per-block 全宽向量 op ≈42ns ≈ K2 的 1~2%。归约成本不在树形结构上（两级 reshape 归约全部更慢），只剩「少浪费 lane」与「少一遍」两个口（mcts-1105 r5 / gene-fusion-1105 r7/r12/r18）。
- **K2 全行 [R,H] tile（CH=H）与跨行摊薄**：H≥1024 全部 PlanMemory 失败（0.42KB/列 × H）；H=512 持平、H=768/R=4 UB 溢出（2,851,328 vs 1,572,864 bits）；2-D 形态 UB 单价 ≈116 B/列/行，比 1-D 的 ≈29 B/列/行贵 4x（mcts-1105b r2/r3）。
- **发射序交错先数暴露的 per-row 归约屏障数**：≥3 个才值得做（4-chunk 形态 1.2954x），≤1 个必然 no-op（已交付的 2-chunk 1.0018x）；交错是必要不充分（形态本身仍亏 ~11%）（gene-fusion-1105 r9）。
- **per-expert grid striding / 专家外层重排**：expert 拥有 tile 数 < NUM_PROG 时 +21%~+118%（case4 +117.6%）；每 tile 标量扫描不在关键路径（唯一全核喂饱的 case37 恰好中性）。波次律 wall = `Σ_e ceil(t_e/P)` 而非 `ceil(Σ_e t_e/P)`，真实 group_list 的 wave-ratio ∈ [1.00,3.00]（均值 1.61），>1 就别做（mcts-1105c r2 / 1106mzy-d3 r22）。
- **后端编译选项无旋钮**：31 个逐臂编译比 npubin，`auto_blockify_size=2` −45.1%（cube_util 86.6%→46.0%），`enable_auto_vectorize_v2`/`enable_dynamic_cv_pipeline` 直接编译失败（1106mzy-d3 r22）。
- **K1 手工流水之外的结构性手段**：设备侧全局 barrier 单 launch 不存在（本栈无 `tl.sync_block_set/wait/all`）；loop-carried tile 不支持（`strides must not be zero` / 类型不匹配）。宽行双 dot（`w[:,0:256]` 切片喂两个 dot）必然物化成两个 256 列操作数，c38 慢 7.7~8.1%（1106mzy-d6 / mcts-1105fused r4）。
- **loop-carried AIV 寄存器 tile 会被错编**（1023 G026）：K2 strided 行循环里 prologue 载入的 `[BN2]` tile 跨迭代消费，q 在 12-20% 元素上错（偏差最大 128），而同结构 reload 版 4/4 正确。不要用跨迭代携带 tile 的方式给 AIV 循环做软流水。
- **K2 两行体在旧栈上 UB 负收益**（1023 r4）：k_eff=3 时 k2 22.67 vs 21.83us（+3.8%），双份活 tile 的 UB 足迹压过 DMA/向量重叠——该结论后被 M≥512 门控 + 轮转发射的版本取代（见 §3）。
- **K1 oversubscription / grid 放大是 wash**（1023 G023/G034）：k1f=2 全 60 例 1.5513 vs 1.5516；12 组门控格子也全部落在噪声内。`min(num_aicore, ub_tiles)` 已是内点（gene-fusion-1105c G502/G503）。
- **1023 的 24 组 (BM,BN,BK) 角点全测**：24/24 编译且逐位一致，每个角点慢 6-58%（256:128:256 +23-32%、128:256:512 +11-12%、64:512:256 +6-45%、128:128:256 +48-58%、256:128:512 +40-55%）——host 派发早已复现 per-case oracle（1023 G027）。

## 3. 仍成立的写法模式

- **K1 内层发射序「weight tile first」是承重的**：激活 tile load 提到权重之前 = K1 +17.8%（0/58 例变快）；反向臂 0.8800x。表达式一字未改、只有发射序不同 ⇒ 动 K1 内层顺序先按 −17% 预备。但循环外的两笔小 load（`ws_v`/`xs_v`）提到 k 循环前是免费的（中位 0.9999）——这条律只约束内层每迭代的发射序（mcts-1105 r14/r18 / gene-fusion-1105 G046）。
- **K1 k-loop 源码级 4 块在飞流水是本栈唯一可兑现的流水杠杆**：把 k+BK 块的 `b`/`a` DMA 写在 k 块 `tl.dot` 之前；2x K1 1.0652、4x 再 1.0454，合计 e2e +8.74%（1.7055→1.8596x）。深度由 cbuf 直接给出：每 k 步 `BK·BN+BM·BK`=96KB，4 块 384KB < 512KB；8x 编译失败（`cbuf overflow, requires 6291456 bits while 4194304 bits available`）、5x −3.7%。`NB = K//BK` 必须 host 以 constexpr 传入（`tl.static_range` 端点不能是计算式，`int32[] ... is not a constexpr`）；`NB<8`（K≤1792）门控回原单步循环（mcts-1105fused r5/r6/r7）。
- **K2 tile 宽度取真实值，不要 2 的幂**：1-D `BN2 = max(H,16)`（或 round_up 到 64/128）替代 next_power_of_2，非 2 幂 H 的 12 例总时延 −3.3~−7.8%（H=1152 −20%、H=1280 −18~−21%、H=640 −4%）；2-D 取 `CH=H`（H≤384 单块）/`ceil(H/2,64)`（双块），16 例 K2 1.0997x（H=576 1.443x、H=320 1.285x）。本后端接受非 2 幂 block（arange 幂次检查只在 simt 模式）（mcts-1105b r3 / gene-fusion-1105 G013/G056）。
- **K2 2-D 两遍结构（H≤512）+ 单遍双 chunk（256<H≤768）**：`[R=8, CH=256]` pass1 amax / pass2 量化，H≤512 的 10 例 K2 −37%~−57%（整轮 geomean 1.5817→1.6331）；pass-2 不必重算 silu（pass-1 把 `sw16` 原地写回 `y` 的门半区，K2 本体再 −10~−12%，逐位等价）。UB 内把 block 数压到整波选 R：`t_block ≈ 1.697us + 0.301us×R`，`waves(R)=ceil(ceil(M/R)/48)`，只在严格减少波次时改 R、永不在同波数下缩 R（mcts-1105b r2/r3 / 1106mzy R13 G029 / gene-fusion-1105 G057）。
- **K2 逐行体的两个免费自由度**：①精确 `npair = (hi-lo)//2` + 单行尾体（去白算，PAIR-odd 23 例 K2 +4.76%、整包 +1.17%）；②两条独立依赖链按源码序轮转发射 `s1,s2,sw1,sw2,qs1,qs2,z1,z2,qi1,qi2`（K2 1.019x）。必须配 `lo = min(pid*CHUNK, M)`——`ceil` 分块下末尾程序 `lo>M`，Triton 的 `%` 是 floor-mod，负奇数 `nrow%2==1` 会重算一条已算过的行。两行体只在 M≥512 启用（M<512 净亏 5~9%）（mcts-1105 r9/r12/r19/r21）。
- **K2 算式层（按采纳顺序，全部逐位/verify 60/60）**：删死 clamp（`z = sw·127/amax` 且 `amax = max|sw|` ⇒ `|z|≤127`，K2 −3.3%）；`floor(z+0.5)` 替 `where(z>=0,z+0.5,z-0.5)`（K2 1.0726x）；1-D out_s 按 R=2 攒批块尾一次存（1.0822x）；out_s 单 select 替代互斥 where 相加（1.024x）；tail mask 用 host constexpr 特化（1.034x）。
- **舍入点自由度**：点 3（sw 的 fp16 往返）可松弛——sw 以 fp32 直接进 amax 与量化，1-D K2 1.040x / 2-D 1.053x（误差上界 1 个 fp16 ulp，z 偏移 ≤0.13，离判据 0.5 有 4 倍余量）；**点 1（K1 的 `t1=fp16(acc*ws)`）不可松弛**（out_s matched_ratio 0.9512~0.9844 < 0.99，6/12 精度失败）——out_s=amax/127 直接暴露单元素 amax（gene-fusion-1105 G072 / r19 G007）。
- **op 归属 kernel 迁移**：silu(gate) 搬进 K1 epilogue 只能落 f16 域（f32 域在满 tile 上 `ub overflow 1574912 vs 1572864`，差 256B），且只在 1-D 大 shape（K2 1.1694x，42/42 全改善；2-D 小 shape 净亏 0.9966x）。立项条件：目标 kernel 的 k-loop 足够长、epilogue 已被证明便宜。1-D gate*up 放 fp16 域再省一条全宽 vconv（1.029x）（gene-fusion-1105 G075/G076 / 1106mzy-d6）。
- **量化尾用 `triton.language.extra.cann.libdevice.round`**：K2 总 920.0→899.9us（−2.18%），1-D median −2.22%、42/42 同向。注意老臂 gene-fusion-1105 r7 记 `libdevice.round` 为 None（`triton.language.extra.libdevice` 路径），1106mzy R13 在 `extra.cann` 路径实测可用并交付（tie 规则 half-away，60/60 PASS），以后者为准。价格律：每净删一个 element op ≈ 2% K2-1D ≈ 0.24% device。
- **K1 dispatch 剩余自由度只剩波数**：判据 `waves·(BM+BN)/rate(BN)`；host 只能用「整个不确定带同波桶」夹逼（BM 128→112 命中 13 例 geo 1.0145，12/13 为正）；device 侧波次安全选点（同一 group_list 前缀扫描数各 rung tile 数，取 `ceil(T/24)` 相同的最小 rung）值 +2.68%（1105tail r14）；mt-invariant 下移 +1.00%（r15，但类别本身与中性几乎不可分，±0.23%，勿再单独开一轮）。**bishengir 拒绝奇数 BM**（51..127 全奇数失败、全偶数通过，int32 acc 被挤出 L0C 到 GM workspace）；多 rung 阶梯有代价（4 rung c9 读 1.0157），加 rung 前把共享同一特化的全部 case 纳入 A/B（1105tail r14/r15）。
- **融合路径只留 H==256**（见 §2；旧分档 `BM_F=32 (H≤128) / 64 (H=256)` 以 1106mzy-best r2 的 H 门收缩为准）。fused 的 BM_F 墙钟不是 padded-row 之和：同剂量 64→32 在 case49 +4.41%、case60 −4.22%（反号）；每个 fused tile 都要整流整段 [K,H]×2 权重，墙钟由最慢并发 tile 决定——保持 BM_F=64，除非 tile 数仍在一波内且 padded rows 省 ≥1.25×（1106mzy R20 G086）。
- **小 case 地板**：cube kernel ≈10us 固定开销、vector kernel ≈4us；M≤200 的 case 基本是纯固定开销，任何「kernel 数不变」的改动都拿不到 >5%（mcts-1105b r1）。
- **数值论证纪律**：整数 dot 精确 + epilogue 逐点 ⇒ 任何 tile 形状改动必然逐位一致，先过 `torch.equal(q)`/`torch.equal(out_s)` 双闸再谈速度；量化/舍入链改动按 eco fp32 门禁（out_s `|diff|≤1`、matched_ratio ≥0.99）（mcts-1105 r8 / gene-fusion-1105 G017）。
- **重建纪律**：从 `global_baseline` 重搭时先把已验证的九条 K2/K1 栈恢复（K2 `BN2=max(H,16)` + 连续行块 + 两行轮转体(M≥512) + 精确 npair 尾体 + 删死 clamp + `q` 直接 f32→int8 + `out_s` 随 `qs` 立即发；K1 波数守恒 BM=112 守卫；fused 删死 clamp），一次重建即拿回 K2 −15.6%；再谈新点子（mcts-1105 r11/r17/r22）。
- **dispatch 兜底档**：`N % 256 != 0` 的 4 例（case55/56/57/58，N=384/640/896/1152）走 `BN=128` fallback 是实测正确选择——加宽到 BN=256 只动 +0.3~+1.3%（masked-column 浪费抵消激活项收益）、BN=512 慢 12-36%；但「BN=128 行段税率」不能外推回 N%256==0 的 case（1023 G028 / 1106mzy-best / mcts-1105 r8）。

## 4. 探针与复刻要点

- **逐 case kernel 拆分零成本**：`benchmark.py` 的 `per_shape_results[].implementation.operators`（`_gmm_dequant` = 80.9%、K2 = 19.1% 直接可读）；单 case 探针复用 `run_profiler_with_config + parse_operator_latency`（~10s/case、~2s/case 亦有口径）；注意 probe 的 case 下标 0-based 与 harness 的 1-based `case_idx` 对齐（两个谱系各踩过一次）（mcts-1105b / mcts-1105fused r3/r6）。
- **判改动只认同进程交错 paired A/B**：A/A 噪声 ±0.2%；配对 A/B 自带 +0.5%~+1%「B 更慢」系统偏置（判 ≤1% 先扣掉）；同机并发 benchmark 时全量 geomean 可漂 29%（未改代码同轮两次 1.6212/1.5676）。**跨窗口绝对值一律不可比**（同字节跨窗 1~2.6%，跨 die 1.5%）；参考臂自身漂 ±4%，报数必须绑定窗口锚臂或冻结逐例参考 `benchmark_baseline.json`（mcts-1105b r2 / gene-fusion-1105c / 1105tail r6 / mcts-1105 r16）。
- **对照结构**：只改 K1 的臂自带 K2 负对照列（反之亦然）；对照列位移就是本窗口噪声尺（0.4~0.8% 级）。单 case 读数需 ≥10% 才可信（重 case K1 单次漂 ±10~20%、双 body 二进制抽签 ±8%）；判据 = 多例同向 + 整列聚合 + 未改动列对照。K1 侧 <2% 结论必须 ≥3 次重复 + 括号锚；小 case（13-49us）至少 7 次重复；A/A 安慰剂臂是大 shape 基因的强制配置（B1/A1=0.9254 与安慰剂 A2/A1=0.9347 同量级 ⇒ 位置效应）（mcts-1105 r15/r20 / gene-fusion-1105 G053 / 1105tail r11 / 1106mzy-d6 r6）。
- **反事实 geomean**：K1 逐字未动却漂 1.7% 时，单臂 total/geomean 会给出反向符号——把交付臂的 K2 换进 baseline 臂的 K1 再算 geomean，或用 K1/K2 分列通道裁决（gene-fusion-1105 r16/r18）。
- **profiler 仪器陷阱三连**：`PROFILER_COLLECT_FAIL` 静默丢整个 case（59/60 的 geomean 不能当成绩，看到 `cases=59` 必须重跑）；单 kernel 可被丢成 `0.0us` 而 cases 仍是 60（一例把 geomean 从 ~1.7345 抬到 1.7843）；`parse_operator_latency` 丢行时系统性低估（改用 `Duration(us)` 原始行中位数）。**每次全量后必须逐 case 核对未改动 kernel 的读数与条数**（gene-fusion-1105 r9/r16/r18 / 1105tail r14）。
- **大权重 case 首个 profile run 有冷 L2/时钟爬坡偏差**（c48 同 BM 首测 218us vs 后测 189us，自比 0.867）；探针里「与出厂同 BM」的行必须当自身对照归一，full-forward A/B 先丢一对 warm-up（1105tail r14）。
- **K2 单 kernel 隔离探针会给出反向结论**（反复对同一个 y buffer 计时让 y 常驻 cache，冷读变热读）：4-chunk 单遍化单测 −13.6% 而全量 +7~+12%。K2 改动必须用全量 measure、full-forward A/B 或 ≥8 次连续调用探针裁决（gene-fusion-1105c r2 / 1105tail r16）。
- **复刻 `group_list` 必须用 torch 的 RNG**（`torch.Generator().manual_seed(seed)` + `torch.randint`；benchmark 生成器是 `generate_non_decreasing_sequence(E, M, seed=idx+42)`，随机增量 [1,128) 再缩放），用 Python `random` 段长完全对不上。group_list 是 device-only（host 读不到，`no_host_sync_risk`），host 不可据此 dispatch；台账必须拿 `get_input_groups()` 的真实形状对一遍（mcts-1105b / mcts-1105 r22/r23）。
- **编译诊断可当测量用**：`ub overflow, requires N bits while M bits available` 两次失败即可二元拟合 UB 律（a≈0.414KB/列、b≈6KB/行）；`cbuf overflow` 直接给出深度×几何预算；参数类候选先私有 `TRITON_CACHE_DIR` + `kernel.warmup` 比 npubin sha256（同 IR 直接判 null，零设备成本）；device-free 编译准入扫描（奇数 BM 排查）约 4s/点不占卡（gene-fusion-1105 r7 / 1106mzy-d3 r11 / 1105tail r15）。
- **小 case 固定成本先扣底**：null kernel 1.98us/launch；但本算子 K1 是 mix kernel，小 shape 每-launch 固定底 **6.0~12.0us**（与 k 链无关，`K1 ≈ 7us + 0.75us/次 k-迭代`），占 starved shape K1 的 37~64%——「小 shape 提速 X%」的说法先扣这个底；K2 ≈ 4~5.5us 地板。trivial kernel 探针（0.9~1.0us）不能当 mix kernel 的每-launch 成本（gene-fusion-1105b Notes / mcts-1105 r1 / gene-fusion-1105 r11/r19）。
- **波次量化不可修**：case9 与 case13 shape 完全相同、仅 group_list 分段不同 → tile 数 72 vs 80（3 vs 3.33 波）→ K1 66.2 vs 78.5us；tile 数由设备侧 group_list 决定，host 读不到，无法从 host 平衡（mcts-1105b r2）。
- **K1 字节弹性 ≈0.6**：BM 128→96（同波数、每 tile 字节 −8.3%）实测 K1 只 −4.7%（ci5）/ −0.6%（ci52）；反向 BM 112→128（字节 +4.2%）在 ci22 上反而快 2.0%。判 tile 尺寸只认波数账，字节差最多按 0.6 折（mcts-1105 r23）。
- **全量 60-case 官方 measure ≈16-22 分钟一次**（60 case × framework + impl 各 5 次 profiler）；先用 2-3 个 case 的锁频探针筛，再跑全量；锁频探针绝对值与官方一致（44.2 vs 43.9us），不锁频的单 case 探针幅度不可信（同组 c48/c38/c39 两次 probe 给「−31%/+18%/+35%」与「0%/−3.5%/−2%」）（mcts-1105fused r3/r7）。
- **编译缓存复用**：已编译配置在共享 `TRITON_CACHE_DIR` 下 A/B 只要几秒，新配置约 1-2 min；K1-only / K2-only 探针 + `torch_npu.profiler` 的 `kernel_details.csv` 按 Name 聚合，可在 ~1-2 min/配置内做 tile A/B（mcts-1105b r1）。
- **探针→case 级兑现率**：K1 探针兑现 80-120%、K2 探针兑现 ~50%（且会反向：K1 探针 +5.2% 的 case full-forward A/B 只有 0.998）——探针只做筛选，裁决只认同进程配对 full-forward A/B（1105tail r12/r13）。

## 溯源约定

正文中的来源标记含义：`mcts-1105b r1` = 批次-臂（1105_优化L4算子_2 批、mcts 算法、1105b 臂）第 1 轮；
`1106mzy-d3 r32` 同理（1106_mzy_genefusion 批、d3 臂）；`G115`/`G066` 等为该批基因池中的基因编号。
原始报告与逐轮记录在仓外 `run_batch/triton_ascend_output/<批次>/`（REPORT.md / 各臂
operator_experience.md）。本卡引用的批次：1105_优化L4算子、1105_优化L4算子_2、
1106_mzy_genefusion优化L4算子、1023_优化L4算子_autoevolve。文中「同窗 A/B」「噪声带」「上限判定」按同批验收口径执行：同进程同卡现场双测、逐 case 比值取几何平均、跨卡不可比、整机噪声带 ±2~3%、候选间设备时间差 ≤1.3% 视为同档，自锚读数不作准。


实现入口（仓外）：最终交付件 `run_batch/triton_ascend_output/1106_mzy_genefusion优化L4算子/57_GroupedMatmulSwigluQuant_verified_1.9744x_dae81852.py`（sha 前缀 dae81852，1106 批 r37）。

## 5. 失效边界

- **`weight` 形状是 `[E,K,N]`，`N = shape[2]`**；取 `shape[1]` 当 N 会在 58 个 `K≠N` 的 case 上把 H、NT_N、宽档门、BM 规则全部算错（mcts-1105 r23 用父轮自己的 perf.json 证伪过一份这样的台账：58 个 case 全错、BM=112 命中名单都错）。
- **`_gmm_dequant_kernel` 的 `NEED_CMASK` 分支是死代码且不自洽**：`k_ok` 只在 `if NEED_KMASK:` 下定义，`N%BN!=0 且 K%BK==0` 的 shape tracing 期 `NameError('k_ok')`。修法是把定义条件改为 `if NEED_KMASK or NEED_CMASK:`（已验证可编译）；但修复后实测宽 BN 在该类 shape 上都更慢（case57 46.3→56.0、case58 69.2→80.6/115.4、case55 9.7→11.7/14.8us），现有 BN 分派即使在这些 shape 上也是最优。本 case 集全 `N%256==0` 故从未触发（mcts-1105b r1 / 1105tail r6）。
- **融合路径在本 case 集上近乎不可达**：eligibility `H ∈ {128,256}` 只命中 case49/c60；1106mzy-d3 r22 进一步发现 `sk_gain < 0.6` 门使 `_gmm_swiglu_fused_kernel` 实际成死代码（所有 `K%256==0` 且 H∈(128,256) 的 case 返回 0.44-0.78）。别再为 fused 路径写「已交付」——它对 geomean 的贡献恒为 0。
- **host 看不见的量不能单侧界决策**：`Σ_e ceil(R_e/BM)` 只能夹在 `[ceil(M/BM), ceil(M/BM)+E−1]`（下界=各 expert 行恰好连续铺满；上界=每 expert 至多浪费不满一块）；同形不同解（10 例共享 `(M=1024,K=4096,N=2048,E=4)` 但 mt 9 vs 10、3 波 vs 4 波）；「用不确定带的一侧去对另一侧」的括号在 E≥2 时都会主动选错（ci48 做成 2 倍慢）。唯一安全形式：基线整括号落同一波桶 + 候选最坏 tile 数仍塞得进该桶（mcts-1105 r22/r23）。勘误：本区间下界此前误写为 `E·ceil(avg_m/BM)`——该式不是合法下界（反例：行数 `[64,64,64,80]`、`BM=64` 时真实 `Σ ceil(R_e/BM)=5`，旧式给出 `[8,8]` 已不含真实值；配 4 个列 tile、24 核时真实 20 任务一波，旧式会误判两波）。修正后区间更宽、同波桶夹逼更保守，本条及后文实测结论不受影响。
- **双 body / 多 rung 的运行期分支有二进制抽签代价（±8%）**：未选中路径的 case 也会漂（c26 +8.6%、c39 +7.0%）；必须把执行路径相同的 case 单列为对照组。改名/加代码让 jit 函数行号位移也会让 K1 重编译抽签（源码逐字节相同，c8 K1 43.16→50.02us = +16%）——任何加代码的改动都必须重测 K1（mcts-1105 r13/r20 / 1105tail r16）。
- **波次安全的 BM 格点必须逐 group_list 验证**：同一 shape 不同 group_list 的响应会反向（`(1024,4096,2048,4)` 的 c9 T=72 上 BM=96 慢 18%、c13 T=80 上快 3.4%）；「更快但某个 group_list 多一波」= 不可采纳；shape-keyed 条目必须对每个官方 group_list 算 `ceil(mt·NT_N/24)`（1105tail r10/r12/r13）。
- **天花板口径**：早期臂（1105 全系）证明两段式分解 geomean 上限 ≈1.94x、2.0x 不可达；最新独立审计交付值 1.9744x（1106 批 r37）——它含 split-K 门控等新增机制，且跨窗口比较只认同窗锚臂比值。再往上只剩换实现族（Ascend C / aclnn epilogue 融合）或等编译器给 L0C>128KB / 跨 tile 流水 / 便宜的 1-D↔2-D 重排（triton-ascend 3.2.0 无 `tl.sync_block_set/wait/all`，loop-carried tile 不支持）（mcts-1105fused r4/r6 / 1105tail r15）。
- **旧记录被取代项**：1023 的 G014（K2 grid 超订 `min(2*num_vectorcore, 2*M)`，k2 Σ −6.2%/−7.4%）在后续臂的交付里已回落为 `grid = min(48, M)`（1-D）/ `min(48, ceil(M/R))`（2-D），引用旧交付清单时以 1105/1106 系的现网形态为准；1023 的注入式参考口径（`--skip_framework --framework_latency_ms …` 报 1.5276x vs live 1.3343x）只允许路由内排序用，不得对外上报（1023-default / gene-fusion-1105b Notes）。
