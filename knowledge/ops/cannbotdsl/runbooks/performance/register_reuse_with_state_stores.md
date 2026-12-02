---
type: Runbook
title: 同一份中间数据反复读取：复用数据并保护归约状态
description: 向量计算重复读取中间数据时，检查寄存器复用、状态布局和活跃期；分别保留 SFA 与 Attention 的版本及归因边界。
tags:
- task.optimization
- topic.memory
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round1/implementation-contract-round1_score_resident_softmax.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round1/codegen-evidence.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round1/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/implementation/round1/all-measurements.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/run/analysis/round1/cursor-probe/evidence-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/mechanism-effect-qualification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/candidate-cumulative-effect-qualification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/root-final-acceptance-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/cumulative-effect-qualification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round9/implementation-contract-r9_softmax_single_pass_register_state.json
  role: evidence
created_at: '2026-11-26T10:00:29Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 同一份中间数据反复读取：复用数据并保护归约状态

## 症状与触发条件

向量计算分成多遍处理同一份输入，重复访问 UB，并重复加载归约结果。先从源码或生成物确认重复读取的是同一份未改变的数据，再判断能否合并计算；仅有访存慢或带宽低的现象还不足以选用本方法。

同一个向量函数（VF）先逐行读取 FP32 score 求 max，再逐行读取同一 score 计算 exp、sum 和 P，产生重复 UB 读取。两段使用相同行序，score 在中间不被修改，且第二段能紧接第一段执行时，可以在同一 VF 内保留 score。跨 VF、生产者可能覆盖 score、或新增活跃值无法承受时，不满足前提。

## 快速检查与诊断路径

1. 从生成物核对同一 VF 是否存在两次相同 score load；确认两段行序一致且中间没有覆盖。
2. 先比较双游标、顺序游标和无游标状态写探针；采用已通过的状态写表达后再合并行循环。
3. 保持原数值 checker、状态生命周期及完整调用对照，按结果决定保留或回两遍实现。

## 处置方法

把“遍历所有行求 max → 遍历所有行算 exp/sum/P”改为“每行只加载一次 → 求该行 max → 复用寄存器算该行 exp/sum/P”。保持行序、归约树、scale、exp、P 的 RN 舍入与 NZ 写入位置。

SFA 的四个 full-rest softmax 路径中，N=256 保留四个 FP32 score 向量，N=128 保留两个。每行 max 和 sum 仍各写两份，位置为 `2*row`、`2*row+1`，分别调用两次 `rr.vstore_first`；局部 state view 偏移为常数 0。循环后保留 `rr.vmem_bar("vst_vld")`，再按原表达式计算 old-state rescale 和 sum 合并。不能因为 score 已在寄存器中就删除状态依赖。

这里的关键修复是状态写表达：直接将两套 StoreUnalign 游标放进融合行循环，在 32/64 行探针中均失败；顺序游标控制和 scalar 修复均逐位通过。最终候选采用四次无游标 lane store。该观测只否定本次双游标写模式，未定位为硬件缺陷，也不否定所有 StoreUnalign 用法。

## 历史验证结果

历史设备为 Ascend950DT_9582 / DAV_3510，CANN 9.2.0、CANNBot-DSL 0.8.0；对应 R1，`4582b3a995e3f3189f2ad9d48e83c45028ff992d → 0a1d25ca8b25aa007c372bb7a15d371ffeaa80d5`。

| 观察项 | 结果 | 可以得出的结论 |
|---|---|---|
| 生成代码 | 一次行循环，score load 数减半，省去 max 再次广播读取 | 重复读取确实消除 |
| 冻结父基准 / 候选，完整 19 例 | 1.132975×，按原 median_v1 规则保留 | 是历史选中结果 |
| 同期父控制 / 候选，完整 19 例 | 0.997855× | 未建立整体源码净收益 |
| 同期改变 12 例 / 未改 7 例 | 0.995332× / 1.002196× | 不能把 13.30% 全归因于本方法 |
| case5 三对 | 候选均慢约 3–4% | 迁移时必须保留该反例 |

原功能集合为 19 例原 checker PASS，另 1 例保持原 host 拒绝。

## 成本、边界与回退

新增每行四次标量 lane store，并延长 score 和 old state 活跃期。代表编译记录 N256 使用 7–9 个向量寄存器，N128 使用 5–7 个；未增加显式 UB/L1/L0 容量，但没有全程序 spill、occupancy 或指令缓存收益证明。具体抵消成本及 case5 变慢根因仍未知。

迁移时先独立复核两份状态布局及写入原语，再回归 first/nonfirst、sink、尾行、多次连续调用和原数值标准；确认实际生成物不再重复加载。出现状态不等价、资源压力或完整调用持续退化，回原两遍实现。重复采相同代码的快样本不能填补归因缺口。

## 复核口径与适用范围

历史实测仅覆盖 Ascend950DT_9582 / DAV_3510、CANN 9.2.0、CANNBot-DSL 0.8.0。时间为一次公开调用关联的全部 MIX kernel TaskDuration 之和，排除 Python、dlopen、JIT 和分配。每 case 三个独立进程结果取中位数，全 19 例按 `exp(mean(log(baseline_us/candidate_us)))` 聚合；每轮 114 条正式记录全部保留，没有抖动过滤。warmup/replay 不增加独立样本数。

冻结父基准与同期重新测量的父控制分别报告，后者用于归因参考；三进程观测不构成精确因果倍率或统计显著性保证。原函数、seed、FP64 golden、native 对照和 RelativeErrorChecker 保持，FP16 容差为 `2^-10`、BF16 为 `2^-7`。功能库存为 19 条原 checker PASS 加 case20 原 host ValueError（N1=4/N2=2/D64），拒绝项没有 kernel 或性能时间。新算子、shape、设备或工具链按本卡条件重新验证。

## 证据定位

上述 SFA 案例引用 [sfa-performance-optimization-task1](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/README.md) 的原始优化记录，固定提交 `83c59b5c98d6459f0d0688e244ebcdc3c728b861`；公开语料提供优化前代码、优化后代码、轨迹和优化记录四类数据。下列路径均相对 task 根目录，可通过[记录索引](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/record-map.json)定位；原文件与归档文件的 SHA、路径和引用归一化见[提取清单](https://gitcode.com/hanrui22/corpus/blob/83c59b5c98d6459f0d0688e244ebcdc3c728b861/ops-perf-optimize-corpus/sfa-performance-optimization-task1/optimization_records/provenance.json)。公开语料可匿名下载，本次已核对所引证据与原固定来源逐字一致；不新增设备采样或验证事件。

- 原始优化记录：`optimization_records/run/analysis/round1/implementation-contract-round1_score_resident_softmax.json` 的 `/required_features`，`optimization_records/run/implementation/round1/codegen-evidence.json` 的 `/representatives`、`/costs`、`/interpretation`。
- 写状态失败与修复：`optimization_records/run/analysis/round1/cursor-probe/evidence-summary.json` 的 `/variants`、`/decision`、`/limit`；正式采集前初始化中止独立保留在 `optimization_records/run/implementation/round1/v4-initialization-abort.json`，未混入性能样本。
- 选择与对照：`optimization_records/run/implementation/round1/selection.json` 的 `/source_attribution`；逐例 CSV、114 条原始测量均在归档记录内。
- 历史源码定位：运行记录 `worktree` 中，R1 的 `csrc/ops/sparse_flash_attention/python/sfa_d512_arch35_r1.py::softmax_rest_full` 等四条路径；本次核对父子源码差异，不新增设备采样。

检索词：softmax 两遍、score 寄存器复用、重复 UB load、归约状态、StoreUnalign、vstore_first、live range。

## Attention 增量案例：packed softmax 状态的寄存器交接

### 症状、范围与诊断入口

如何减少 softmax 中重复的 score 读取和缩放，同时保持原数值链？ 先核对下面列出的路径、输入与编译条件，再按 Q/Answer 中的证据选择处理方法。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

### Q / Answer

Q：如何减少 softmax 中重复的 score 读取和缩放，同时保持原数值链？

Answer：本轮把原先逐 head 的 max 阶段和 exp/sum/P 阶段合并：每个 head 只执行一次 score deinterleave 和两次 scale 乘法，保留偶/奇 max、prior_max 合并、exp_sub、偶/奇 sum、vdup、RN ZERO/ONE cast、B16 pack add 与 P 的原顺序。max/sum 中间状态通过寄存器交接，去掉相应临时落 UB、回读与两处已经没有消费者的 VST_VLD。仍保留原 old_max/old_sum 读取、每 head 的 prior_max 广播，以及最终 max/sum/rescale 写回；不能描述成消除了所有 UB 读写。

Q：如何用寄存器维护每个 head 两个 lane 的 online-softmax 状态？

Answer：用 uint32 varange(0)>>1 形成 [0,0,1,1,...] 的 head 编号。new_max 从 old_max 初始化，raw_sum 从 old_sum 初始化；每轮以 veqs(head_id,uint32(h)) 只选择 lane 2h 与 2h+1，用 vselect 更新两条循环携带的 FP32 向量。结束后，max 仅写 first 2*active_heads 的原 parity 区域；rescale 仍按 exp(old_max-new_max) 计算，sum 仍按原 vmadd(old_sum,rescale,raw_sum) 顺序全宽写回。不能随意把 inactive lane 的初值改成零，也不能重排原数值树。

Q：H2 特化后看不到预期 head loop，应怎样审计生成代码？

Answer：先按实际生成语法审计。本轮 H2 每个 AIV 只有一个 head，编译器把 head loop 折叠：原 max 为直线代码，sum/epilogue 各有一次包装；新 old_sum 到最终 store 在一个一次包装中。只有证明包装的边界精确为 0..<1、步长 1、索引在 body 未使用且没有提前退出后，才可在审计模型中展开，并逐条核对 max/sum/rescale 原指针、旧状态、mask2、head0 的 lane0/1 select 和全宽 epilogue。不能伪造迭代变量去套通用循环 checker，也不能手工修改 ASC 来制造通过。

Q：H1 上半 AIV 的 active_heads=0，可以直接跳过 softmax 吗？

Answer：本轮合同下不可以。H1 的两个 subblock 实际 active_heads 为 [1,0]，max 写 mask 为 [2,0]；零 head 的 head loop 不执行，也没有 P 读写，但仍保留原 first/sink/continuation 初始化、old-state 读取、完整 rescale 与 sum epilogue、外层同步和输出 ACK。奇数 head 的 active/2*active mask 计算可能被编译器提升到 caller，必须沿实际参数数据流核对，不能把这种差异直接删除后宣称外层完全一致。H1 BF16 边界和 FP16 两个实际 case 均已验证。

Q：用寄存器替代 UB 中间状态，需要同时检查哪些成本？

Answer：既看减少的读写/同步，也看新增的循环携带状态、lane compare/select 和寄存器生存期。本轮全部 20 个构建、80 个目标 VF 中，76 个普通 VF 增加 4 个 VReg；H2 的四个 VF 为 8/6/8/6→8/8/8/8，MaskReg 为 4/3/5/5→4/4/5/5。Buffer 分配保持原样，H64 生成分配高水位为259584B。此前按物理256KiB减去2KiB所算的512B，仅是算术差值，不能作为可新增容量：R11发现当前默认8KiB保留与实际C-API路径的关联仍未证明。详见[UB保留区准入卡](attention_ub_reserve_admission.md)；这一资源假设修正不改变本卡R9原始测量或接受身份。编译器报告的 vector stack/argument stack 为 0，不等于标量或动态 spill 成本为零。全 9 例固定实测几何加速比为 1.013046377，4 例提升、5 例退化；逐例证据必须一起保留。

Q：这些方法在什么范围内验证，与 FlashMLA 有什么关系？

Answer：适用于 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBotDSL 0.8.2 的 Sparse MLA 私有 N64 pair-index 路径。方案来自已接受8a源码的重复数据流分析与R9变换；Flash自身也分max和sum阶段，不能把本方案写成照搬Flash的一遍softmax。公开接口、QK 8×K64、PV 8×N64/K128、共享L0B四个16KiB槽、buffer分配、metadata/FD路由及外层所有权保持。

19种专化、20次真实构建覆盖80个目标VF，完整56数学配置/60候选比较通过。原9为8严格通过和1个Q1/K640既有失败精确不恶化；其余边界含H1零活跃head、H2折叠、奇数head、FP16/BF16、TND/BSND、多batch、四种sink/LSE组合、动态长度、FD、同地址输入更新、四次独立第二构建和真实超过4GiB地址。固定输入的一致不证明任意输入逐位相等；原oracle和阈值未改。

Q：实测收益、负结果及选择结论是什么？

Answer：8a060bbf→8bbe026c的全9固定6PID ABBAAB、每例20预热+1target、每侧3个进程样本，按冻结median_v1的几何加速比为1.013046376970×，4快5慢。原符合性、精度、加载与原CSV独立核验通过，8bbe026已保留。全部样本一起参与，不删除退化项或事后按case拼接实现。

| Q / KV / K | 父8a µs | R9 µs | 父/候选 |
|---|---:|---:|---:|
| 1 / 4096 / 128 | 7.047 | 7.351 | 0.958645× |
| 1 / 4096 / 640 | 13.380 | 13.402 | 0.998358× |
| 64 / 4096 / 128 | 12.866 | 12.671 | 1.015389× |
| 64 / 4096 / 640 | 25.680 | 26.033 | 0.986440× |
| 256 / 4096 / 128 | 30.365 | 30.413 | 0.998422× |
| 256 / 4096 / 640 | 69.997 | 69.871 | 1.001803× |
| 4096 / 4096 / 640 | 1022.088 | 925.414 | 1.104466× |
| 4096 / 8192 / 640 | 1018.612 | 925.729 | 1.100335× |
| 4096 / 32768 / 640 | 940.561 | 975.314 | 0.964367× |

全部三次main及metadata样本见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。1134 main与1134 metadata共2268原始行，54条target来自6个进程；不同case共享进程内缓存/分配器/频率历史，不是54个独立进程。metadata producer单列；内部地址准备、metadata读取、控制、数学、同步全部计入主核。

长Q/KV4096与KV8192观察约1.1045×/1.1003×，KV32768约0.9644×；原样保留长Q样本分档和范围。结构减少读写、乘法或屏障，不足以单独解释时延变化；新增select、寄存器生存期、动态spill及重叠损益未分离，不能将退化直接归因VReg增加。

直接用历史原始a095与同一R9候选CSV计算累计为0.993445937539×（5快4慢），尚未体现整体累计提速；它是跨轮历史对账，不是同轮1.013046×，也不能连乘各轮收益。历史Flash参考下3/9耗时更低、2/9达到Flash×0.99；本轮未采新鲜成对Flash，Flash仍不是精度golden。

Q：后续怎样采用这张卡？

Answer：只有原数值树、packed状态布局、inactive lane、实际caller参数和外部所有权都能对应时，才考虑寄存器复用；先核对实际生成SSA、所有物理指针/mask和资源，再做完整影响库存与同协议全case测量。H2一次包装的展开仅属于审计模型，不修改ASC或二进制；普通wrapper未经证明不可丢弃。H1零head不能作为删除初始化、epilogue、ACK或完成同步的理由。新平台/DSL版本须重新核对API和生成行为。进一步实验需要新的范围和证据条件，不重复同版采样挑快。

profile_verified表示源码、功能和完整测量证据可追溯，不表示每个机制的因果收益已证明。来源、版本及SHA见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。本卡把7条阶段草稿合并为一个复用主题；发布与阅读不增加实际决策引用。

### 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **4 次**（adopted 3 / rejected 0 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-softmax-register-state-reuse`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/effect-summary.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/mechanism-effect-qualification.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/candidate-cumulative-effect-qualification.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/root-final-acceptance-review.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/cumulative-effect-summary.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round9/cumulative-effect-qualification.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round9/implementation-contract-r9_softmax_single_pass_register_state.json)
