---
type: Guide
title: 自适应容量分块与多行缓冲预算
description: 补齐按不同 dtype、固定预留、索引区和同时存活状态计算行数的具体方法。
tags:
- task.design
- topic.tiling
- topic.memory
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P2_adaptive_tiling.md
  role: primary
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P3_small_d_optimization.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/cards/P8_ub_memory_mgmt.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/playbooks/P2_adaptive_tiling.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/playbooks/P3_small_d_optimization.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/playbooks/P8_ub_memory_partitioning.md
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/preconditions/P2.yaml
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/preconditions/P3.yaml
  role: supporting
- resource: https://gitcode.com/cann/cannbot-skills/blob/502e3ed33f1440aa01bdc5a5bd396e4bf539c9ea/plugins-community/ops-perf-evolution/skills/evolution-strategies/references/preconditions/P8.yaml
  role: supporting
- resource: https://github.com/grandolantow/operator-shape-derivation/blob/a7893e5a0bc2712c0f60c5242ecc0e9480347bfc/skills/ascend-op-workflow/references/tiling/ar-merge-row.md
  role: supporting
created_at: '2026-09-11T01:38:31Z'
updated_at: '2026-11-28T01:13:56Z'
platforms: []
---

# 自适应容量分块与多行缓冲预算

自适应 Tiling 先确定目标执行模式的实际可用 UB，再减去固定区、API scratch、索引/统计状态和其他常驻区。每行占用按各存活 Tensor 的真实行跨度、dtype、缓冲份数逐项求和；可容纳行数为 `floor((UB-fixed)/bytes_per_row)`，减法前验证 fixed<=UB，且 bytes_per_row>0。包含非线性 scratch 或分配粒度时，还需对候选行数计算真实分配量。

来源 CalMaxFormerNum 的具体组织是 `available=ubSize-reserved-idxAlignNum*4*3`，再按 `gradAlignNum*4*useGradNum` 除出完整行数。它报告 reserved=20KiB、3 份索引、FP32 useGradNum=3/FP16=4；这些是样例缓冲模型，不是所有平台固定预留。最后乘 gradAlignNum 得到的是对齐元素容量，不能把它仍称为行数。

多行小 D 的核心是一次搬入多个连续行，减少短 DMA 的发起开销和逐行控制。若每行 D=8 个 FP32 元素，行占 32 字节，一个 256 字节向量容纳 8 行，公式应为 `vector_bytes/(D*sizeof(T))`，不能把 256 字节直接除以 D。独立行归约还要保留每行的 max/sum，不能把合并批次当作一条长归约。

大 TBuf 划分多个区间时，应统一先计算字节偏移，再转换为各 LocalTensor 的元素索引。源例 x/x2 使用 T 视图而 fp32/out 使用 float 视图，offset 数字递增不证明物理区间不重叠或不越界。用不同 dtype 的相同 numBuffers 系数估计全部区间会漏算。rowsPerUB=0 代表当前一行不适配，强行改为 1 会越界，应切行内维或选择另一实现。

双缓冲只对增加了实际物理份数的区间乘 2；TBuf scratch、常驻数据不必一并翻倍。生命周期不重叠的状态可在最后消费者完成后共享同一物理区；不同偏移的同时存活区只是分区，并不会自动减少总容量。把中间状态搬到 GM 可减 UB，但增加 workspace、搬运与完成交接。

块尺寸与核数需要分别考虑。以 `ceil(total_bytes/min_bytes)` 估计核数并不能保证尾核至少 min_bytes；如 257 字节、min_bytes=256，会得到两个块但尾部很小。小输入应避免零 blockDim/division，AIC/AIV 数按实际执行类型区分。二维候选按宽高比估计后，还要取整、对齐并检查真实资源与尾块。

源文 195584 字节 SingleN、192/256/512KiB 容量、50%/80%占用分档、D<=32/512、最少 64KiB 缓冲等只是不同材料的示例或策略阈值，且平台表互有冲突；不能当硬件合同。32 字节对齐也不充分消除 bank conflict，后者取决于并发访问模式。索引预计算的成本与收益应计入同一预算，而不只计算 Cast。

验证容量下界、仅一行能容纳、混合 dtype、奇数 D、多行尾批、不同 buffer 数和模式分发。较大 tile 不必然最佳，自适应也不强制排除静态特化；比较完整运算的时间、实际内存峰值及每行数值结果。

源例还包含自适应池化的一维窗口：输出位置d对应输入起点 floor(d*Din/Dout)、终点 ceil((d+1)*Din/Dout)，终点为开区间。可在shape、轴与分块映射不变时预计算并复用，需保证Dout>0和乘法整数范围；多维分别计算各轴。索引buffer的数量/位宽/生命期须计入UB，不能只按避免除法估算净收益。

## AR Merge-row 的调度与尾组

同核批处理适用于归约轴连续、单行较短且独立行较多的场景。每行要有自己的统计状态和输出位置。设 `M` 为行数、`R` 为每行有效元素数、`b` 为每批行数、`a` 为字节对齐。若输入按行填充、每行输出一个标量且成组紧凑存放，输入行距为 `I=align_up(R*e_in,a)`，一份组输入占 `b*I`，一份组输出占 `O(b)=align_up(b*e_out,a)`。若输出也逐行填充，按其物理跨度重算。以下只讨论 `M,R,b>0`，空形状沿原合同处理。两类槽位分别乘实际份数，再加每行状态、API scratch 和固定预留。

| 行的分配方式 | 计算关系 |
|---|---|
| 先组行，再分给核 | `Q=ceil_div(M,b)`。行组 `g` 从 `g*b` 开始，处理 `min(b,M-g*b)` 行。`Q` 是可分发组数，实际启用核数和每核组数取决于调度。 |
| 先给核分行，再在核内组行 | 若用等跨度划分，`L=ceil_div(M,P)`，核 `c` 从 `c*L` 开始，有效行数 `n_c=max(0,min(L,M-c*L))`。先判断 `c*L<M`，避免无符号减法下溢。每核循环 `ceil_div(n_c,b)` 次，每次按该核剩余行数取尾组。`P>0` 为启动核数。商余数均分时用该核的实际起点和行数。 |

合成算例 `M=8192,R=128,a=32`，输入和标量输出均为 FP16，各两槽。每行状态 32 B，scratch 512 B，预留 1024 B，`U=100000 B`。峰值为 `2*b*256 + 32*b + 2*align_up(2*b,32) + 512 + 1024`。179 行占 99,680 B，180 行占 100,224 B。容量上限是 179 行。

选 `b=96` 只用 54,144 B。全局分发得到 86 组、尾组 32 行。若先给 40 个核按等跨度分行，`L=205`，末核 197 行，末组为 5 行，前 39 个核各有 13 行的尾组。把全局 32 行用于末核会访问越界。若 `M=9,P=8`，该等跨度划分只有 5 个非空核，空核跳过数据访问。

验证全覆盖、输出唯一写者、输入实际行距和尾部有效计数。短行合并摊薄搬运与控制开销，可能同时降低全局分组的并行度。行较宽或独立行较少时，比较较小的行组、单行全载及实际需要的分载。把每行状态、重排、同步和写回计入完整时延。
