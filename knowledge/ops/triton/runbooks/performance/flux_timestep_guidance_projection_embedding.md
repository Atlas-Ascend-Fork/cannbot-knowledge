---
type: Runbook
title: FluxTimestepGuidanceProjectionEmbedding 实测优化经验（910B2C）
description: FluxTimestepGuidanceProjectionEmbedding 在 910B2C 上的实测优化轨迹：embed→gemm1+SiLU→SPLIT_DUAL→split-K
  combine 的最优结构与 2.3834x 官方复核实测，BK 统一 256、hi/lo 双段 dot 精度门禁、FUSE_EMB 判死等已封死轴，含逐 kernel
  台账与复刻口径。
tags: [task.optimization, topic.diffusion, topic.tiling]
status: stable
sources: []
created_at: '2026-11-09T08:58:27Z'
updated_at: '2026-11-09T08:58:27Z'
platforms: [a2]
---

# FluxTimestepGuidanceProjectionEmbedding 实测优化经验（910B2C）

> 实现手册（设计约束/算法骨架）见 [diffusion_embedding__flux_timestep_guidance_projection_embedding](../../guides/operator_playbooks/diffusion_embedding__flux_timestep_guidance_projection_embedding.md)；该手册为 910B2 / 60 case 实测（1.4083x），本卡为 910B2C / 43 case（官方复核 2.3834x），口径不同不直接互比。

## 0. 可迁移规则速查（跨算子成立的条件性结论）

| 规则 | 成立前提 | 判据/验证信号 |
|---|---|---|
| 「BK 不变」是精度中立改动的判据 | tile/调度类改动 | BK 变化必然重排 reduction 序 |
| 计时口径：<200us 不用 host 同步、<20us 用 profiler `kernel_details` | 小延迟 kernel | 同步开销淹没被测项 |
| 探针保真：REP 摊销会造出 L2 常驻假象 | 用 REP 摊销的探针 | 结论须由在役 A/B 定 |
| 聚合总耗时比 ≠ 逐 case 比值的几何平均，两者可能反号 | 汇总成绩口径 | 两个口径同时算一遍对照 |
| 跨窗口/跨卡绝对值不可比，只认同窗锚臂比值 | 跨机或跨时段比较 | 同窗 A/A 标定当窗噪声带 |
| 编译诊断可当测量用（UB/PlanMemory 报错直接给预算） | 容量类评估 | 报错 bits 差值即超出量 |

## 1. 最优结构与最终实测

- 本卡合并 7 个有效臂：gene-fusion-default(1023)、mcts-1105、gene-fusion-1105、genetic-round6 追加(1105)、mcts-1105tiny、mcts-1105b、gene-fusion-1105b；另有一个 mcts/operator_experience.md 为空文件（0 行），无内容可合。
- 各臂最终实测（均 verify 43/43）：
  - **官方复核交付值 2.3834x**（1105 批 gene-fusion r16，43/43；另两张卡复核 2.4321/2.4192）。臂内自报最高 2.4311x（113018.3us），按验收口径以官方复核为准。
  - mcts-1105 round 17 单轮重建 **2.3652x**（同窗起点 2.0906x，impl_total 134.8→119.4ms = −11.4%）。
  - mcts-1105tiny round 4 为 2.3907x（与父代逐字节相同，差值 = 跨窗口噪声）。
  - mcts-1105b round 2 为 2.1853x（verify 43/43，geomean +4.70%）。
  - gene-fusion-1105b round 2 为 2.0995x（实现总时长 −1.71%）。
  - gene-fusion-default(1023) round 6 为 2.0556x（早期阶段值，见 §5）。
- 最优结构：`embed`（sin/cos 多项式逐行）→ `gemm1+SiLU`（hi/lo 双 dot）→ 尾段 `_dual_gemm` 或 SPLIT_DUAL 拆成的 `_time_gemm`+`_text_gemm` 两个单 acc GEMM → split-K 的 `_combine_kernel`；错对齐或大 Kp 的 W/A 先经 `_pack_kernel` 打成 k-inner `[nchunk,X,256]` 布局。time 的 split-K 部分和下沉到 text epilogue，省一个 combine 斜坡。
- dot 条数是结构性下界：真实 dot 条数 = `2*f1 + 2*f2 + f3`（f1=emb@W1ᵀ, f2=h@W2ᵀ, f3=pp@Weᵀ；只有 h 和 emb 需要 hi/lo 双段，gene-fusion-1105b r1）。按此折算全 43 case 约 **197.6 TF**（21.9 TFLOP / GEMM 110.8ms）。
- 逐 kernel 台账（mcts-1105 r18，全 op 232.39GB / 119.4ms = 1.95 TB/s；gene-fusion-1105b r1 的起点归因 text 30.0% / gemm1 24.6% / time 24.1% / pack 16.1% 同向）：

| kernel | 占比 | 交付率 | 判定 |
|---|---|---|---|
| `_text_gemm_kernel` | 32.8% | 2.41 TB/s | 单 dot，填充带宽上限 |
| `_time_gemm_kernel` | 23.7% | 1.97 TB/s | 2-dot，cube 受限（≈261 TF） |
| `_gemm1_silu_kernel` | 23.0% | 2.06 TB/s | 2-dot，cube 受限（256~271 TF） |
| `_pack_kernel` | 18.3% | 1.14 TB/s | 同体积 `copy_` 的 91%，体积受限 |
| `_embed_kernel` | 1.7% | — | 已双向封口 |

- 设备定档：L2 = 192MB、cube_core=24、vector_core=48、L0C 128KB、UB 192KB、L1(cbuf) 512KB；`torch.matmul` bf16/fp16 **260–320 TF**（M=1024,K=3072,N=12288 达 321 TF）、fp32 约 80–85 TF；流式 `copy_` 1.247 TB/s，`_pack_kernel` 0.95–1.17 TB/s 已贴 HBM 往返天花板。
- GEMM 实测水位：打包路 128x256x256 = **253–256 TF**；未打包路（B>256）128x256x256 = 264.8–277.4 TF（微基准）/ 在役约 249 TF（gene-fusion-1105 r16）。填充比结构常数：hi/lo 路 `(2BM+BN)/(BM·BN)` = 0.0156 B/MAC，单 dot 路 `(BM+BN)/(BM·BN)` = 0.0117，均由 L0C 128KB（`BM·BN ≤ 32768`）钉死；本机聚合操作数填充带宽 ≈ 2.1 TB/s 是共同上限。
- 结构上限：mcts-1105 r19 逐例扫「实测 − max(fill/2.4, MAC/136)」后给 **2.40~2.45x**，target 2.5 不可达。case 31（Kp=108032，`We [6144,108032]`=1.33GB 必须打包，pack 2.56ms 已跑 1.16 TB/s）结构性封顶 **0.54~0.60x**，不要再投入。
- 小 B（B≤32，11 例 + B=128 的 c10）：4-kernel 链（embed→gemm1→dual→combine）是下界，启动地板 **2.5–2.9us/次**、合计 10.4–11.6us；tiny 理论地板 ≈25.1us，交付 27.6–32.8us（mcts-1105tiny r2），tiny 轴封闭。流式带宽 = 活跃核数 × 31–55GB/s，每核 1 task 即满。

## 2. 已实测封死的优化轴（勿重复尝试）

- **单段 dot（省 hi/lo）**：设备全量 verify fp32 出 0.832、fp16 出 0.923、bf16 出 0.920（判据 ≥0.99，gene-fusion-1105b r1）；mcts-1105tiny r4 复测 bf16 c21 0.923 / c29 0.922 / fp32 c13 0.284；1023 臂 r1 同结论（23/43，matched_ratio 0.9136~0.9314）。根因是近零输出只剩 atol（fp32 1.53e-5）而量化误差是绝对量（~1.6e-3），任何相对精度方案都救不了。**dot 条数是结构性下界。**
- **FUSE_EMB（把 sin/cos 内联进 gemm1）**：tiny case 35→**1553–1613us（+45x）**（mcts-1105b r1）；12.6→211.8us（17x，gene-fusion-1105 r5）；12.5→119–128us 三档配置一致（mcts-1105tiny r1）。根因是 `_sincos_poly` 在 `[BM,BK]` 2D tile 上退化为 ~0.02 elem/cycle 标量路径且每个 n-block 重算整条 sincos（gene-fusion-1105 r18），**UB 溢出不是原因**。已 4 次失败，永久封死。
- **embed 行维二维化 `[RPB,BLK]`**：case12 embed 39.8→273us、case31 105→794us（+586%，mcts-1105b r3）；mcts-1105 r14 同结论（c16 84.5→790.4us，RPB=8/16 直接 MLIR 编译失败）；mcts-1105tiny r4 复测 4-7×。**只有 chunk 变宽有效。**
- **K≥65536 不打包裸读**：raw 行主序 dot 在 K=182784 只有 **2.1–5.3 TF**（packed 15–29 TF，mcts-1105b r1）；c18 text 313.3→4319.2us、c34 整案 3438.6→**133949.8us**（mcts-1105tiny r3）。只打包 W、A 裸读同样塌（c24 1453.9→5314.6us）。打包不可省。
- **省掉 A 侧打包**：`_text_gemm` 填充交付率 2.40→**1.32 TB/s**，整机 −3.08%（mcts-1105 r18）；即使行距已 512B 对齐也不行（G103：c29 text 1206.9→1709.0us，+41.6%，因 A 面板按 n-block 重读 24 次）。**凡 A 侧重读次数 ≥4，打包一律划算。**
- **pack tile 轴**：TN/TK 无单调门控（收益符号由 (R,K) 二维决定，第 4 次同向结论，G088）；TK=4096 全形状 MLIR 编译失败；TN=32 UB 溢出；去掩码快路无效且破正确性（c24 直接失败）；按「尾块浪费最小」选 TK 档在 7 个真实形状无一胜出——pack 的定价项是「读长度」。**pack 是体积受限，tile/BK/网格都不要再碰。**
- **按 UB 容量估算缩 GEMM tile**：四向全负（gemm1 BM1 128 +38%、BKP1 64、tail BKT 128 +31%、BKT 512 +6%、dual BM3 128 +34%，mcts-1105b r3）；2-dot 路 BN=256 时把 BK 回落 128 同样反向（六例一致 +13~19%，整机 +2.24%，mcts-1105 r19）。**不要再用静态 UB 账推 tile/BK。**
- **dual 收 BM/BN 凑 L0C**：(256,128) 双 acc 收 BM 到 128 → +32~34%（1122→1503us，mcts-1105 r9）；G072 按 `2*BM3*BN3*4B ≤ 128KB` 压到 128x128 → dual +34.4%。**正解是拆成两个单 acc GEMM（−16~18%）。**
- **num_stages**：GEMM 与 pack 上 2/3/4 全部中性（gene-fusion-1105 r9 三组交错 A/B、r10 pack 六形状）；默认 2 已开 auto-multi-buffer；`num_stages=1` 关多缓冲 −27%（c36 4182→5761us）。**在 ns≥2 前提下**是死旋钮，不要再花设备时间；ns=1 是另一回事（关多缓冲，大负收益）。
- **case 25 零余量（B=1416, D2=4256, I=42840, O=4256；fp32 上限 1.0e-2 贴在 max|diff| 上）**：gemm1 与 time 同时改 fp32 累加顺序 → 4/6026496 元素 1.0007e-2 越限（verify 42/43，mcts-1105 r5）；c25 time 路 SPLITK=2（−8.97%）同理被精度封锁。守卫：`dt_b2==fp32 and dt_be==fp32 and IP>32768` 保留 baseline 顺序。
- **小 B（B≤32）**：SPLITK 降 1 省 combine → dual 10.8→24.8us（13.0→23.1us，+72~86%，gene-fusion-1105 r2）；BN 收窄凑波次（12→24 task）→ +21~26%（该 kernel 由每任务固定开销主导）；转置形换位用于 `_dual_gemm` 无效（14.5 vs 13.8us）；拆 M/N 提任务数 +22~44%；split-K 部分和折进 dual 重算 18 次 +12.4us。这一段是局部最优。
- **GPM 抬上限**：`_group_m` 的 `min(8,…)` 抬到 16 在 4 个受影响 case 全反亏（c25 gemm1 +20.6%、c36 time +11.4%）；GPM 最优点是散点（c16 要 3、c36 要 8、c25 要 2、c26 要 1），**不要规则化改写**。
- **「只加 split-K 不改 BN」是零命中**：真正的杠杆是 BN 128→256（填充字节 −33%）+ S=2（占空比补回 1.00）联合（mcts-1105 r20）。任何「加 split」提案必须先回答「它和哪个 BN 一起上」。
- **L2 类无条件改动**：无条件收 K-slab（G085：`_text_combine` 聚合 +61.4%）；L2 slab 记账只在工作集确实超 L2 时成立，且目标工作集是 **L2/2 不是 L2**（G086）；「512B 对齐就免打包」错（见 A 侧条目）。
- **host `forward()` 里的 Python `for`/`while`**：AST 预检查 `no_forbidden_torch_ops` 直接判死，并连带 `output_from_kernel` 判 False；候选用列表字面量 + 条件表达式（`xcands = [a] + ([b] if cond else [])`），求「≥B 的最小 2 的幂」用 `(max(2, B) - 1).bit_length()` 这类分支算术。
- **融合/合并类**：合并 dual 两条 K 循环（−0.1%，且 BM=256 时 PlanMemory Failed）；多张量 pack 融合（pack 已在 HBM 天花板）；中间张量再融合（h 对最大 case 只占 2~4%、emb 1.8%，边际收益极小）；小 shape 全融合 `_small_all_kernel`（`h_all` 需 [BM,3072] fp32，BM=16 即 196KB > UB 192KB，结构性不可行，4 次失败）。
- **tile 单轴扰动**：中 B gemm1 BM=256（+28%）；`BM3*BN3>16384` 强制收窄（误伤 c11/14/15/21 既有最优）；L0C 面积守恒换位 BM 128→64/BN 256→512（c38 +36.5%）；time 路照抄 gemm1 的 BM/BN 交换（c30 +13.8%）；`BM=192` 是坏档（c30 +3.4%）；text 路 BM 128→64/BN 256→512（c38 +36.5%）。
- **kernel 内结构**：hi/lo 拆两个独立 L0C 累加器（+21%，依赖链不是瓶颈）；n-inner 免 trans 打包（恒定慢 1.5-2.6%，`tl.trans` 被折进载入不占 UB）；`_embed_kernel` RPB>1（+11~101%，逐行标量 timestep load 是串行链）；embed 逐行标量 load 改向量 select+reduce（c20 +11.9% 等全面退步）。
- **数值/形状红线**：BK 非 2 的幂（BK=192 时 c36 −46%/c25 −48%；384/768 抛 aicore exception `Illegal instruction … unaligned UUB addresses`）；K-slab 只在 tall-K（`Kp ≥ 7*(B+O)`）成立，同量级时 16/26/30/36/39 全部反亏 +0.4~+1.6%。
- **硬顶（越界是编译失败，不是性能问题）**：
  - `BN×BK×2B ≤ 512KB`（L1/cbuf；BN=512+BK=768 需 835KB，报 `cbuf overflow`）。
  - acc `BM·BN·4B ≤ 128KB`（L0C；BM=256/BN=256 acc 256KB 编译失败）。
  - `pack BK == 该路 kernel 的 BK`，两处必须同改（G041 忘同步 → 只覆盖一半 K，c23/26/33/36/39 matched_ratio 掉到 0.0006）。

## 3. 仍成立的写法模式

- **单 acc ⇒ BM=128×BN=256**：`BM·BN·4B ≤ 128KB`（L0C 恰好顶满），bytes/MAC 0.0313→0.0234。未打包 MLP GEMM (256,128,128)→(128,256,256) 实测 **−13~−19%**（c16 −18.3%、c31 −17.4%、c30 −19.5%、c33 −17.2%、c28 −17.5%，mcts-1105 r11），是 2-dot（hi/lo）路的普适规则，不分打包与否。
- **BN=256 的路径统一 BK=256（G066，gene-fusion-1105 r11，更晚且更全，以此为准）**：在役 20 个覆盖 case `_time_gemm` 30680→26620us（**−13.23%**）、`_gemm1_silu` −9.85%、`_text_gemm` −3.05%，verify 43/43。注意 mcts-1105 r8/r9/r11 曾记「单 dot 打包 text 路保持 BK=128」——与 G066 冲突，以 gene-fusion-1105 为准；`BN·BK=65536` 是双侧内点，BK=512 反亏（c25 text +40.9%、c38 +59.8%）、BK=128 也反亏（c25 text +16.4%）。**收益归因于 BN·BK 组合这个「操作数 tile 面积」，别把 BN 与 BK 分开记功**（G026/G070 的单轴证否都是半根轴）。
- **2-dot（hi/lo）路 BK 128→256 稳定 −17~−20%**（time 与 gemm1 打包路，四次复现，mcts-1105 r9）：c16 time 2064→1690us、c36 gemm1 4590→3794us、c25 time 5183→4335us。机制：一个 W tile 被两个 dot 复用，加长 K 链摊薄 A 侧填充与逐迭代税。
- **SPLIT_DUAL（双 acc 超 L0C 就拆结构）**：判据 `_aligned_full and not _any_pack and (IP+Kp) >= 24576`；case 11/14/15/21 改走两个单 acc GEMM（938 vs 1122us），GEMM 合计 4238.6→3338.3us（−21.2%）、整 case −11.1~−13.9%（G071）。**判据不是「算力够不够重」，而是「两条 K 链是否被一个 task 循环串起来」。**
- **(BN, SPLITK) 联合定价，绝不分开判**：`cost = (填充字节 + 部分和往返) / 波次占空比`，占空比 = `tasks / (ceil(tasks/核数) * 核数)`，并带「占空比相对 S=1 抬高 ≥0.10」兜底（顺手挡住 c25/c26/c36/c39 的 0.94~0.96）。c27/c35 text 1509.7→1114.0us（−26.2%，153→203 TF）；c12/17/22/37 time −21.6~−23.0%。
- **部分和下沉 text epilogue**：time split 时写 fp32 `[S,B,O]`（不加 bias、不做 dtype 舍入），text 在本来就要读 t2 的那一处求和 + bias + 按 b1 dtype round，逐舍入点语义不变。反向约束：text 自己 split 时不能用（它是链尾，必须走 `_text_combine_kernel`），host 侧 `allow_split = (SPLITKX == 1)`；两边都想 split 时保留收益大的那条（time −28% vs text −13%）。
- **GPM 规则**：单 dot text 路 `GPMx = min(8, NBMs)`（c38 −6.13%、c40 −6.26%，整机 −3.70%/−3.85%）；2-dot 路 A 面板 L2 驻留预算单列 **112MB**（单 dot 段仍 128MB；c25 `_time_gemm` 5506→4965us，−9.8%）。GPM 只改 tile→program 归属，K 累加顺序逐位不变，**零精度风险**。
- **小 B gemm1 操作数换位** `hᵀ = W1 @ embᵀ`：权重直接以 `[BM=128, BK]` 作 A 操作数，K 循环内零 `tl.trans`，epilogue 一次 `tl.trans(acc)` 还原；gemm1 15→11~12us（−20~27%，三次以上独立复现）。门槛 `pow2(B) ≥ 8`（即 5≤B≤64；B=2/3/4 反向 +7~13%），启用条件 `not pack_w1 and B<=64 and D2P%256==0 and I%256==0`。
- **小 B gemm1 epilogue 出核 `_silu_hilo_kernel`（B≤128）**：逐元素 epilogue 会把 gemm1 从 `AI_CORE` 翻成 `MIX_AIC`（7.52 vs 13.64us）；出核后 gemm1 只落 fp32 累加值，15.7→8.2us、整例 −15%；**B≥256 反而 +2.5%**（fp32 中转张量往返吃掉收益）。
- **embed chunk 宽度取「刚好覆盖的最小 2 次幂」**：`BLK = 1 << max(9, min(11, (D2P - HALF - 1).bit_length()))`（mcts-1105b r3；G099 记 clamp 512..4096、RPB 上限 16→8），实测 `_embed_kernel` 聚合 −11.0%（G034）/−17.6%（G099）。D2=768 必须留 BLK=512（1024 有 640 lane 空转，c13/c18/c19/c24/c34/c41 各 +6~9us）。该 kernel 是 op 发射受限（每行 nblk 份 ~25 条向量 op），「chunk 数最少且刚好覆盖」才是正确目标。
- **单 m-block 窄形态特化（B≤BM 的 GEMM 通用）**：门四条缺一不可——`NBM==1`、`IP==I`（gemm1）或 `O%BN==0`（dual）、未打包且 `K%BK==0`、`grid == ntask`（dual 为 `ntask*SPLITK`）。删掉死分支结构后 gemm1 12.6→10.7us（B≤32）/ 18.7→16.0us（B=128），输出逐位相等，三次独立复现，稳定 +1.3~1.6% geomean。
- **pack 细节（三条都带实测）**：
  - 行补齐按消费端 tile：A 侧消费者 m-block 恒 128 ⇒ `RP=ceil(B,128)`（c18 pack −7.1%、c24 −5.2%、c34 −4.2%）；W 侧 load 无掩码，RP 必须覆盖消费端 n-tile 256，取 128 会越界读。
  - G064 pack 只物化消费者会读的行（`[RR, RP)` 永远读不到）：c18 −8.78% / c19 −9.70% / c24 −6.64% / c34 −4.83%，零数值风险。
  - G049 尾块 TK 门控：`K < 8192 且 ceil(K,1024)-K < ceil(K,2048)-K` 时 TK 2048→1024，(42840,4256) 743.6→680.7us（−8.5%）。
- **快路闸门按 kernel 真实语义写，不按形状相等写**：gemm1 的 `(128,256,256)` 快路只需 `IP % 256 == 0`（而非 `IP == I`；epilogue 用 `tl.where(nm, hi, 0)` 把尾列显式写 0），c33 gemm1 −17.5%（1280.3→1056.0us）、整机 −6.06%。改完必须用 hostsim 全表 diff 核对半径。
- **「BK 不变」是精度中立改动的判据**（G047）：输出元素只沿 K 累加，BM/BN 只决定哪些输出在同一 tile；time 路 BN 128→256（BKT 保持 256）c25 time 6363.8→5415.6us（−14.9%）且 43/43。需要动 tile 又怕破精度时，先问「BK 变没变」。
- **发射序（gene-fusion-1105 r19）**：A2 打包挪到 time 之后、紧贴 text（仅当 A2 面板 `B*Kp*2 ≤ L2`，面板超 L2 收益归零），`_text_gemm` −1.80%、`_pack` −2.54%；W1 打包上提到 embed 之前（保住 emb_hi/emb_lo 的 L2 热），整 case c25 −29us / c26 −37us。验收用逐位等价（maxabs=0），比 verify 更强。
- **combine（G053/G053b）**：SPLITK 分部和成对 hoist（每轮先把 s/s+1 读进独立 tile 再按原顺序累加，加法顺序不变、逐字节等价）+ `grid < NUM_CORE` 欠占用门控时 CBM/CBN 32/128→16/64；`_combine_kernel` 聚合 68.5→53.4us（−22.04%）。CBN 再收窄到 32 反亏（store 连续段 512B→128B，密度惩罚 > 并行度收益）。
- **dual 路不为波次收窄 BN**：保 BN=128 + split-K 填波次（c20 dual 71.0→46.4us，−35%）；KT gemm1 `BMK` 128→256（门槛 `pow2(B) ≥ 16`）逐 kernel −9~−13%。

## 4. 探针与复刻要点

- **hostsim / dispatch_dump**：import 前把 `triton.jit` 换成记录器工厂 + meta tensor 在 CPU 重放 forward，零设备时间得 43 例 kernel 集合 / grid / constexpr 全表；任何 host 判据改动前先跑全表 diff 确认只动预期 case（曾靠它抓出「BM*BN 强制收窄」误伤 4 例）。
- **同进程交错 A/B/A/B profiler**（`probe_ab2.py` / `ab.py`，复用 `run_profiler_with_config` + `parse_operator_latency`）是判 <1% 改动的唯一可信口径；逐 kernel 归因用 `perf_result.json` 的 `implementation.operators` 直接出 A/B 表，不必另采 msprof。
- **计时口径（三条都踩过坑）**：
  - <200us 的 kernel 不能用 host 同步计时（发射开销 ≈80us，10us kernel 读回 82-100us）。
  - <20us 一律用 profiler 的 kernel_details（event 计时会伪造 20% 级「优化」：c36 embed 事件 −21% vs profiler −4.0%；c1 embed 事件 65.6us vs profiler 3.2us）。
  - 回环 launch 计时对 <10us kernel 无效（被 ~30-36us/launch 的 host 发射绑定，所有配置一律 36us）。
- **探针保真**：REP 摊还会制造「W 面板常驻 L2」假象（未打包 W 臂系统性偏快 4.5~11%）；GPM/L2 类结论必须逐臂报保真（|Δ|≤1.5%），打包臂优先；L2 驻留类隔离微基准在役可能反号（G092：隔离 0.926 → 在役 c36 +22.9%），**符号必须由同窗在役 A/B 定**。probe 形状按生产真实维度（`N=O`、`K=IP/D2P` 的补齐值），config 遵守 host 不变量（`PACKA2 ⇒ PACKW2`，否则计时有效数值无效）；block 数用 `cdiv` 不用 `ceil`；aicore 507015 可能是纯瞬态，异常后必须重测再下结论。
- **噪声与判定**：同窗 geomean 噪声带 ±1.2~1.5%（同一份代码 2.3629 vs 2.3286，差异全落在 12 个 ~30us 小 case）；判定小改动用三件套——同窗锚点 + 对照组（未改 case）漂移 + 触碰 kernel 的逐 kernel A/B。geomean 与 impl_total 同时报并解释不一致（纯小 case 收益是 geomean 型，总时延几乎不动）；门控不触发的 case 可当天然对照组。
- **测量卫生（四条纪律）**：
  - 多路并行必须 `flock` 串行 msprof，且锁要覆盖 freeze 步骤（并发会静默丢 op_summary，表现为「无可用加速比数据」但精度仍报通过）。
  - `PROFILER_COLLECT_FAIL` 是暂态，`--max_retries 8` 可恢复，不要当代码问题。
  - 起测前 `npu-smi` + `/proc/<pid>/environ` 核对 `ASCEND_RT_VISIBLE_DEVICES`（进程表会残留已退出 pid）。
  - 测量窗必须独占：全量测量期间不要在同机跑探针或 verify（哪怕在别的卡上，37 个未改 case 漂移 −0.577% 的前科）。
- **成本**：verify 全量 43 例 ~2 分钟（缓存热），measure 一窗 5–6 分钟，一次全量 43 case 的 profiler 口径 ~5 分钟；`verify_result_optimized.json` 文件名不能错（否则 benchmark 以 exit 2 拒绝）；10-case 子集与 43-case 偏差 <2% 可用于迭代排序，但只有 3 个低精度出 case，会低估 precision-gate 类改动。
- **复刻栈的顺序**（mcts-1105 r17 验证可一轮重建到 ~2.28x）：tile 规则（§3 前三条）→ KT 换位 + 窄形态 → SPLIT_DUAL 门槛 → GPM/embed/pack 规则 → (BN,SPLITK) 联合 + 部分和下沉；逐 kernel 与历史同向同量级（KT gemm1 14.5→9.2us、gemm1 −18~33%、time −15~18%）。

## 溯源约定

正文中的来源标记含义：`mcts-1105b r1` = 批次-臂（1105_优化L4算子_2 批、mcts 算法、1105b 臂）第 1 轮；
`1106mzy-d3 r32` 同理（1106_mzy_genefusion 批、d3 臂）；`G115`/`G066` 等为该批基因池中的基因编号。
原始报告与逐轮记录在仓外 `run_batch/triton_ascend_output/<批次>/`（REPORT.md / 各臂
operator_experience.md）。本卡引用的批次：1105_优化L4算子、1105_优化L4算子_2、
1106_mzy_genefusion优化L4算子、1023_优化L4算子_autoevolve。文中「同窗 A/B」「噪声带」「上限判定」按同批验收口径执行：同进程同卡现场双测、逐 case 比值取几何平均、跨卡不可比、整机噪声带 ±2~3%、候选间设备时间差 ≤1.3% 视为同档，自锚读数不作准。


实现入口（仓外）：最终交付件见 `run_batch/triton_ascend_output/1105_优化L4算子/audit/official/` 与批次 REPORT（1105 批 gene-fusion r16，sha 65b38c8c）。

## 5. 失效边界

- **硬件/工具链绑定**：全部数字绑定 910B2C（L2 192MB、24 cube / 48 vector、L0C 128KB、UB 192KB、L1 512KB）与 triton 3.2.0 / bishengir 0.1.0；换卡/换版本先跑 copybench/peakbench 重标定。G077 的 64MB A 面板门槛「是本 suite 唯一的分离点，换算子要重标定」；112MB/160MB 的 L2 预算同理。
- **已推翻的旧结论（勿再引用）**：
  - 「本机 GEMM 天花板 224TF、geomean 上限 2.2951x」（gene-fusion-1105 r8/r10）是 BK=128 的产物，r11 实测 253.4–265.3 TF 推翻（「凡是已贴墙的结论，先问墙是谁定的」）。
  - 「4.2x 模型」（mcts-1105 r1）与「2.9548x 上限」（mcts-1105 r3）已过时，结构上限按 mcts-1105 r19 的 2.40~2.45x 记。
  - 「embed 行维 2D 化预计 2-3x」（mcts-1105b r2）被同臂 r3 推翻；「M<768 打包净亏」（1023 臂 r4）被同臂 r5 修正为「分界 M=384」。
  - 「W 的 1/3 DMA 占空比受限」（mcts-1105 r4）被 r7 证伪（strided 读实测 814-838 GB/s，价格来自依赖链与 `tl.trans`）。
- **1023 臂（gene-fusion-default）的数字**（1.4137x→2.0556x，device 9）是 k-inner 打包结构引入前的早期阶段值，仅作历史对照；其「KC=16384 / (128,256,256) 塌陷档 / k-major」等结论已被 1105 各臂的 `_pack_kernel` 体系吸收或替代。
- **精度边界**：case 25 的零余量 regime（`dt_b2==fp32 and dt_be==fp32 and IP>32768`）下任何 fp32 累加顺序改动都可能翻线；`IP==I` 在 KT kernel 上是必需的（其 epilogue 不写 pad 列 0，免掩码会读到 W 最后一行之外）；任何 SPLITK/SPLITT 改动前先算 `cdiv(NKB,S)*S == NKB`，否则静默读垃圾（c1 maxabs=383）。
- **安全红线**：`pow2(B) > B` 的 store 必须同时掩 m 与 n（只掩 n 会把越界 lane 写进相邻张量，5 个 case |diff| 达 4.9e-2，像逻辑错不像精度错）；改动尾块归属前先放开对应互斥闸门并用 hostsim 全表 diff 验证半径。
- **读数时效**：本机多任务共卡，同一份字节跨窗 geomean 可到 −1.45%、逐例 ±17%、tiny 例 impl 侧 +3~5%；窗口降速会造出假收益（同一份冻结代码 14:00 窗 1.3524x vs 15:06 窗 2.0437x）。凡只影响 1/43 个 case、量级 <3% 的结论，必须用隔离探针或同窗 A/B 复核后才可入池；任何声称 >20% 收益的改动必须同窗 A/B 复测。
