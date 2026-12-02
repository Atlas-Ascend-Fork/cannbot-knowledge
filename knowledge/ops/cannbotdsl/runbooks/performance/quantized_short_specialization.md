---
type: Runbook
title: 短 K 专用化如何区分容量、静态代码与完整主核收益？
description: 短 K 专门化需区分地址容量、静态函数与主核收益；保护原路由、动态 K/page 及 Native ABI，保留全 24 例结果。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/source-route-effect-stratification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/coordinator-final-acceptance-review-v2.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/coordinator-final-acceptance-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/coordinator-formal-effect-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/candidate-source/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla_dav3510_short.py
  role: evidence
created_at: '2026-11-30T11:56:37Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 短 K 专用化如何区分容量、静态代码与完整主核收益？

## 症状、范围与诊断入口

短 K 专门化需区分地址容量、静态函数与主核收益；保护原路由、动态 K/page 及 Native ABI，保留全 24 例结果。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：短 K 已经跳过长路径，为什么仍可提出独立编译短路径的假设？

Answer：运行时未走到的分支仍可能留在生成代码和机器函数中。独立的短路径可以改变函数体积、编译寻址或寄存器分配，但不能仅凭删掉未执行的分支推导执行时间下降。本候选只在原选择器已经返回 local 且 ORI 索引宽度不大于 256 时转入 local_short；保持 pairwise 搬运、CMP cache hint、反量化、QK/PV/softmax/FD 数值顺序。K 和页大小仍是运行时 Dim，编译键仍是四个布尔值加 addr_mode。目标平台新增 12 个短路径 ABI，原 48 个生成体和完整编译参数保留；非目标平台仍 36 个。

Q：地址预处理的 UB 容量缩小，是否等于全核 UB 峰值或访存量降低？

Answer：不等于。ORI 容量 2048→256 后，预处理输入从 163904→106560 字节，输出从 49152→20480 字节，阶段合计 213056→127040，减少 86016 字节。ORI/CMP 各自 pad128；窄地址八行与宽地址四行都按完整物理输出计容量，两个 AIV 交替负责 32 列 chunk，同一 AIV 相邻块物理列起点相隔 64 列，不能将完整物理输出容量直接减半。预处理在最后消费者和全流水屏障后 rewind，随后主阶段 244864 字节、FD 阶段 196608 字节的生命周期不变，所以全核高水位不降。每个实际输入的 gather 请求、分组、GM workspace、数学工作量未因此减少；地址表也不跨 rewind 保活。

Q：实际编译能证明什么，不能证明什么？

Answer：12 个新 ABI 均在 clean committed candidate 下实际 CANN 编译，并从独立二进制复制件提取完整反汇编。各 ABI 的 AIC 主函数静态指令数保持一致；AIV 整函数静态指令数和 X29/X30 寻址的 load/store 数减少，逐项原始数见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。这些计数包括短 K 不执行的长分支，X29/X30 观测也不是动态 spill 流量或完整栈帧容量证明。地址 VF 的真实指令和内存操作需要单独核对，不能将整函数缩减比例写成地址计算或主核提速比例。静态证据不能给出主核净收益；完整实测正负结果见下文。

Q：如何验证并沉淀这种假设？

Answer：先以精确旧输入对拍、固定新增边界、真实 source/ASC/full kwargs/SO 和 Native require 路由闭合功能，再事前登记 fresh accepted→candidate 全 24 case、每侧三独立 PID 的主核性能对照。metadata 单列，所有地址预处理继续计入主核。最终卡必须同时展示六个实际切换短路径的 case 和十八个保留路径 case 的三样本范围及正负变化，并逐例核对后者实际 ASC/SO 一致性；相同二进制的时间变化不能归因新短路径，也不能在无额外证据时指定为某种调度原因。下文记录完整结果。本例有独立验收与接受记录；本次归档不增加决策引用。

Q：本次完整实测支持什么结论？

Answer：冻结 median_v1 的全24等权几何加速比为 1.013197854897，15 例变快、9 例变慢；06a已通过独立验收和工作流状态登记，保留为下一轮增量基线；尚未完成全部Flash目标或回集成原工程。六个 short case 几何加速比 1.050807365331，十八个 protected case 为 1.000962896582。子组只用于描述，不替代完整集合选择。六个实际 PID 按 ABBAAB，每例每侧三个独立 PID；各进程固定全24顺序共享缓存、分配器和频率上下文。主核包括全部地址预处理；metadata 单列且不计入主核。全部已登记样本、ownership与原始逐调用映射均保留，没有按耗时筛选或择优重试。

| Case | 路径 | 9ce主核中位数[范围] µs | 06a主核中位数[范围] µs | 加速比 |
|---|---|---:|---:|---:|
| decode_fp8_00_b1_k64_full | short | 7.772 [7.625, 8.207] | 7.683 [7.578, 8.468] | 1.011584 |
| decode_fp8_01_b8_k128_full | short | 8.332 [8.183, 8.539] | 8.041 [7.936, 8.935] | 1.036190 |
| decode_fp8_02_b28_k640_full | protected | 14.477 [13.972, 14.683] | 14.826 [14.492, 15.085] | 0.976460 |
| decode_fp8_03_b29_k640_full | protected | 22.890 [21.331, 23.569] | 22.965 [21.377, 23.138] | 0.996734 |
| decode_fp8_04_b64_k640_full | protected | 29.569 [29.400, 29.657] | 29.743 [28.962, 30.230] | 0.994150 |
| decode_fp8_05_b72_k640_full | protected | 29.880 [29.542, 30.273] | 29.810 [29.770, 30.506] | 1.002348 |
| decode_fp8_06_b256_k640_full | protected | 81.708 [81.272, 82.607] | 82.525 [81.994, 83.005] | 0.990100 |
| decode_fp8_07_b8_k2048_full | protected | 24.053 [23.394, 24.194] | 23.736 [23.499, 24.137] | 1.013355 |
| decode_fp8_08_b4_k128_tail | protected | 8.886 [8.374, 8.943] | 8.558 [8.430, 8.641] | 1.038327 |
| decode_fp8_09_b28_k640_tail | protected | 14.569 [14.312, 14.694] | 14.104 [13.860, 14.907] | 1.032969 |
| decode_fp8_10_b8_k640_full | protected | 13.603 [13.515, 13.631] | 13.587 [13.361, 13.680] | 1.001178 |
| decode_fp8_11_b8_k128_tail | short | 9.614 [9.272, 9.886] | 9.841 [8.852, 10.106] | 0.976933 |
| decode_fp8_fp4_00_b1_k64_full | short | 10.286 [10.087, 11.012] | 9.447 [9.362, 10.104] | 1.088811 |
| decode_fp8_fp4_01_b8_k128_full | short | 10.912 [10.142, 11.105] | 9.882 [9.515, 9.902] | 1.104230 |
| decode_fp8_fp4_02_b28_k640_full | protected | 17.141 [16.649, 17.722] | 17.467 [17.005, 17.479] | 0.981336 |
| decode_fp8_fp4_03_b29_k640_full | protected | 25.360 [25.077, 25.689] | 25.670 [25.618, 25.912] | 0.987924 |
| decode_fp8_fp4_04_b64_k640_full | protected | 34.821 [34.552, 35.077] | 34.630 [34.622, 34.910] | 1.005515 |
| decode_fp8_fp4_05_b72_k640_full | protected | 34.776 [34.589, 34.800] | 34.499 [34.187, 36.019] | 1.008029 |
| decode_fp8_fp4_06_b256_k640_full | protected | 94.424 [94.181, 94.844] | 94.414 [93.885, 95.196] | 1.000106 |
| decode_fp8_fp4_07_b8_k2048_full | protected | 25.455 [25.174, 25.998] | 25.990 [25.401, 26.390] | 0.979415 |
| decode_fp8_fp4_08_b4_k128_tail | protected | 11.101 [10.664, 11.723] | 10.962 [10.541, 11.090] | 1.012680 |
| decode_fp8_fp4_09_b28_k640_tail | protected | 17.288 [16.897, 17.382] | 17.228 [16.625, 17.241] | 1.003483 |
| decode_fp8_fp4_10_b8_k640_full | protected | 17.091 [15.823, 17.102] | 17.168 [16.102, 17.328] | 0.995515 |
| decode_fp8_fp4_11_b8_k128_ori_zero | short | 9.040 [8.942, 9.756] | 8.267 [8.218, 9.544] | 1.093504 |

Q：如何解释保护路径变化和精度负例？

Answer：十八个 protected case 的实际私有主核源、ASC、完整 kwargs（仅重定位 output_path 除外）、编译属性和实际加载 SO 逐例相同，公共路由包装源则不同。这些相同主核的正负时间变化不归因短路径，也没有足够证据指定某种调度或频率原因。全函数静态计数下降同样不证明短路径执行过被删除的长主体，或证明动态 spill/关键路径下降。独立确认的精确输入为：short_k255_cmp1024（a095 local，9ce/06a local/local_short；原checker通过元素比例 99.1912841796875%）、short_bothBT8192（a095 local，9ce/06a local/local_short；原checker通过元素比例 99.09858703613281%）、protected_cmp1025（a095 off，9ce/06a off/off；原checker通过元素比例 99.22332763671875%）、protected_local_k257（a095 off，9ce/06a local/local；原checker通过元素比例 99.22447204589844%）。每个均在 fresh9ce/06a 和单独原a095维持原checker失败，LSE通过且输出/metadata逐元素相同；各原 strict 批次的 FAIL/STOP 均保留，每个输入独立确认原始失败未恶化资格。相关 Native 可选 ABI 使用同一输入逐次实际验证，未换seed、golden或阈值。该负例需随性能知识保留，不能把功能证据status PASS当全部严格精度通过。

Q：何时值得复用或再次验证？

Answer：适用边界是原合法local路径、ORI宽度≤256和实际容量/同步证明成立。复用时必须核对动态K/page、四bool+mode缓存键、完整物理布局与Native打包库存。容量减少、静态函数减少和完整主核时延应分别验证；本轮不能证明更小输出区一定更快或收益跨算子迁移。后续重试需要不同结构或新增可判别证据，不重复同一候选择时采样。

Q：优化前及竞品的比较如何解释？

Answer：直接用原始a095与同一06a候选CSV对账，24例历史累计几何加速比为1.780503029308×，22快2慢；不能连乘各轮收益，也不能视为同轮因果测量。历史Flash速度参考下9/24耗时更低且达到Flash×0.99；Flash不是精度golden。全33例报告同时保留原始、本轮前、当前和Flash列。

全部三次主核和单列metadata样本见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)；6048原始行含3024主核、3024metadata，144条target来自六个独立PID。来源、版本、SHA及接受收据见[原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 1 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-short-specialization`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/source-route-effect-stratification.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/effect-summary.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/coordinator-final-acceptance-review-v2.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/coordinator-final-acceptance-review.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/coordinator-formal-effect-review.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/cumulative-effect-summary.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round4/candidate-source/samples/attention/mixed_quant_sparse_flash_mla/mixed_quant_sparse_flash_mla_dav3510_short.py)
