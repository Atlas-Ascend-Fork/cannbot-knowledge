---
type: Runbook
title: VF stack和argument stack均为0，能认定整个融合kernel没有新增栈或spill吗？
description: scalar frame 审计绑定完整编译规格、X29/X30 和真实访存区间；VF stack=0 不代表全核零 spill，也不直接证明提速。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/implementation-contract-r12_ordinary_inplace_final_inverse.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round13/source-5797e9c/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/machine-review/review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/machine-review/review-v2.md
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/root-machine-first4-review.json
  role: evidence
created_at: '2026-11-30T11:56:37Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# VF stack和argument stack均为0，能认定整个融合kernel没有新增栈或spill吗？

## 症状、范围与诊断入口

scalar frame 审计绑定完整编译规格、X29/X30 和真实访存区间；VF stack=0 不代表全核零 spill，也不直接证明提速。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：编译日志显示 VF stack 和 argument stack 都为 0，能认定整个融合 kernel 没有新增栈或 spill 吗？

Answer：不能。先核对资源报告覆盖的函数和地址空间，再检查实际 AIV 主函数的序言、标量访存与参数打包。R12 的四个真实候选构建的 VF 资源日志均报告 stack=0，源代码与生成 ASC 的全部 UB/L1/L0 根也没有新增；但是完整反汇编显示，在相同 X29 anchor 下，H1/H3/H32 的直接标量访存包络各扩大 8B。只有 VF 日志或 Buffer 清单不足以证明整个 kernel 的资源增量为零。

Q：怎样从实际产物记录这项差异？

Answer：绑定源 commit、原编译选项、对象文件与 SO，再保留完整 AIV 指令。核对 anchor 初始化是否一致，用 X30 相对 X29 的偏移和每条 LD_IO/ST_IO/STI_IO 的访问宽度计算相对字节区间，同时记录派生地址、参数传递和静态访存点。不要只统计某几个 VF 或丢掉编译器合并的函数。本例接受版 8bbe026 与候选 955feaf 的四份同规格产物得到以下半开区间：

| 实际规格 | 原版→候选直接标量访存包络 | 包络变化 | 静态直接访存点 |
|---|---|---:|---:|
| H64/BF16/sink1/LSE1 | [-1144,0)→[-1136,0) | -8B | 428→398 |
| H1/FP16/sink1/LSE1 | [-1232,0)→[-1240,0) | +8B | 441→445 |
| H3/BF16/sink1/LSE1 | [-1136,0)→[-1144,0) | +8B | 423→399 |
| H32/BF16/sink0/LSE0 | [-1120,0)→[-1128,0) | +8B | 391→388 |

Q：同样是 H64，验证一个 sink/LSE 组合后可以放行其他组合吗？

Answer：不能。编译期开关会改变生成代码；同一个 head 数不能保证各特化的资源增量一致。R13 把倒数复用限定为 H64 ordinary，仍在两个开关组合出现扩张。以下均为 single/linear，基线都是已接受的 8bbe026，候选都是 5797e9c；无 sink 基线另行真实构建，其他基线复用同规格历史产物：

| H64 规格 | 接受基线→候选直接标量访存包络 | 包络变化 | 静态直接访存点 |
|---|---|---:|---:|
| BF16/sink1/LSE1 | [-1144,0)→[-1136,0) | -8B | 428→398 |
| FP16/sink1/LSE1 | [-1144,0)→[-1136,0) | -8B | 428→398 |
| BF16/sink1/LSE0 | [-1128,0)→[-1136,0) | +8B | 397→394 |
| BF16/sink0/LSE1 | [-1136,0)→[-1144,0) | +8B | 414→407 |

四组的 X29 前导锚定完全相同；每侧 36 处 X30 派生地址也已逐一检查，物理地址集合保持。两个失败规格的直接访存点虽然减少，使用范围仍扩大，因此“静态指令更少”不能替代资源符合性或耗时验收。当前证据没有确定具体是哪项编译器优化造成这 8B 差异。

Q：怎样把这个发现用于下一次实现？

Answer：把 dtype、head、sink、LSE、batch layout 等完整编译规格绑定到同规格基线，并检查 producer 与 consumer 使用相同的编译期选择条件。若要只优化已观察未扩张的家族、其余路径回用原计算，先确认这些属性能以 constexpr 传递，再在新一轮冻结源码范围和验证库存。源码条件更窄并不保证编译器恢复旧布局，仍需检查新的完整 AIC/AIV、参数、根和所有权。R13 未执行的 BSND/TND 等规格没有通过资源门禁，不能由 single 结果外推；上板精度和完整主 kernel 性能依然需要实测。

Q：增加 8B 就代表不安全或性能退化吗？

Answer：不能这样推断。这是观察到的地址使用范围变化，不是 ABI 预留容量的测量，也不证明分配量增加 8B、占用了 UB 保留区或发生越界。R12 和 R13 各有规格不符合事先冻结的“无新增 stack/argument spill”要求，因此分别筛除对应候选；安全性仍需核实实际地址空间和分配边界，净收益仍需实测。H1 的静态访存点增加 4 个，不能直接当作每任务多访存 4 次，更不能换算成微秒。需要结合控制流、动态执行次数及整个主 kernel 的初始化和参数打包成本评估。

Q：发现资源偏差后，优化如何继续？

Answer：保存当前候选及失败约束，先复用真实产物核实 ABI、容量与实际使用边界。若有限增量合法，可在下一轮明确资源预算与新增成本后重新评估原机制；不能悄悄修改本轮约束。没有除法次数收益的 H1 可单独评估编译期回用原计算，但须重新核查生成结果，不能保证编译器恢复旧栈布局。H3/H32 虽增加 8B，仍有除法工作量减少，不能仅凭这 8B 排除其收益潜力。

Q：限定完整编译规格后，怎样证明回退路径恢复了原资源行为？

Answer：比较每个实际规格的完整生成 ASC 与完整机器记录，不能由源码中选择原公式直接推定。R14 候选 e90eab4 仅在 actual H64、sink1、LSE1、single/linear、非 ori_dense 的 ordinary 路径复用倒数，producer 与 consumer 使用同一编译期条件，partial 保留原计算。前两批的五个回退规格已与各自 8bbe026 同规格接受版逐字节 ASC 相等；完整机器函数名、起始 PC、指令 PC、编码、操作码及操作数也相等，比较只排除工具 stdout 的路径头。实际观察如下，区间均为同规格相同 X29 anchor 下的半开字节区间：

| R14 实际规格 | 接受版→候选直接标量访存包络 | 静态直接访存点 | 实际结果 |
|---|---|---:|---|
| H64/BF16/sink1/LSE0/single | [-1128,0)→[-1128,0) | 397→397 | 完整回退一致 |
| H64/BF16/sink0/LSE1/single | [-1136,0)→[-1136,0) | 414→414 | 完整回退一致 |
| H64/BF16/sink0/LSE0/single | [-1120,0)→[-1120,0) | 388→388 | 与本轮新建接受版完整一致 |
| H64/BF16/sink1/LSE1/BSND | [-1240,0)→[-1240,0) | 430→430 | 完整回退一致 |
| H64/BF16/sink1/LSE1/TND | [-1256,0)→[-1256,0) | 410→410 | 完整回退一致 |
| H64/BF16、FP16/sink1/LSE1/single | [-1144,0)→[-1136,0) | 428→398 | 优化路径；BF16 独立重复构建一致 |

这里增加的是编译规格和产物审阅成本，没有据此新增运行时收益结论。BF16 独立重复构建与首批 main 的完整解析机器记录相等，仍不能替代新鲜的 NPU 精度与主 kernel 耗时验证；没有确定是哪项编译器优化导致原先的布局差异。私有 constexpr 的传递方法见[编译族选择卡](../compilation/dsl_private_constexpr_family_routing.md)，本卡记录实际资源与所有权检查。

Q：为什么不能把 single 的 history 数组和派生地址数量写死到 BSND/TND 审计？

Answer：应分别统计 ASC 声明、实际读取的数组及机器派生地址。R14 第二批这四个实际规格的 ASC 均声明 14 个五元素数组，但 single 只有 9 个有实际读取，对应每侧 36 个派生地址原点；BSND/TND 为 11 个有读取的数组、每侧 44 个原点。需检查全部原点、访问宽度、初始化和间接使用上下文，不能截到 36。观察到的 history 地址范围分别为相对同一 X29 的 [原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。历史卡版本及引用哈希在批次审计中保留对应信息，不将缺失旧正文冒充可核验版本。发布、检索与阅读不增加引用次数，仅实际决策登记引用。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **2 次**（adopted 2 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-scalar-frame-audit`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/implementation-contract-r12_ordinary_inplace_final_inverse.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round13/source-5797e9c/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_kernel.py)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round14/source-e90eab4/samples/attention/sparse_flash_mla/sparse_flash_mla_sparse_n64_pair_index_kernel.py)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/machine-review/review.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/machine-review/review-v2.md)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round12/root-machine-first4-review.json)
