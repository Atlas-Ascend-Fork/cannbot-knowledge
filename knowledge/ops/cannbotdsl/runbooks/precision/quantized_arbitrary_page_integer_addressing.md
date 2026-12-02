---
type: Runbook
title: 量化 Sparse MLA 的任意页大小怎样使用精确整数向量寻址，并计入完整预处理成本？
description: 任意页大小的整数寻址需验证商余校正、宽偏移与页表；受限形状通过不能外推全部运行时 page size。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/effect-details.csv
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/source-route-effect-stratification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/coordinator-formal-effect-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/cumulative-effect-qualification-v2.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/coordinator-final-acceptance-review.json
  role: evidence
created_at: '2026-11-30T11:56:36Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 量化 Sparse MLA 的任意页大小怎样使用精确整数向量寻址，并计入完整预处理成本？

## 症状、范围与诊断入口

任意页大小的整数寻址需验证商余校正、宽偏移与页表；受限形状通过不能外推全部运行时 page size。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：量化 Sparse MLA 的页大小不是 2 的幂时，怎样把页寻址移到向量预计算，并证明商、余数和数据顺序仍然精确？

Answer：可以对固定的一组输入页大小，在主 kernel 内先计算整数乘数，再用向量乘积的高 32 位和一次条件校正得到精确商、余数。本例在 Ascend950PR_9579 / DAV3510、CANNBotDSL 0.8.2 上实现；本卡已绑定源码、实际编译、功能及全24例正式主核测量；本次整体有净收益，但13例实测变慢，不能推广为所有输入都更快。

令页大小为 `d`，`m = floor(2^32 / d)`。对非负32位索引 `n`，先求 `q0 = high32(n * m)`、`r0 = n - q0*d`；若 `r0 >= d`，同时令 `q=q0+1`、`r=r0-d`，否则保留 `q0,r0`。`d>=2` 时，m能放入uint32。对于 `n>0`，乘数向下取整造成的误差小于1，因此q0只能是真商或少1，单次校正足够；`n=0`须单独说明商余均0，不能把“乘以n后的严格不等式”直接用于0。非负int32约束只限实际参与寻址的有效稀疏列；topk length之外的原始列值不作为有效索引参与寻址，不要求它们非负；padding lane仍按clamp规则计算，正长度时重复最后一个有效索引，长度0关闭active gather；省略length时所有K列有效。Host只校验形状/类型，不读取张量值进行边界校验。证明不扩大或收紧原接口的输入范围，也不使用浮点倒数近似。

新路由先调用原selector；只有原本为off、ORI稀疏宽度≤2048、CMP宽度≤1024、页表列数≤8192、存在非64/128/256页且页大小均在2..1024的输入，才进入 `local_general`。page1、超过容量及原有local/pipe路径保留原路由。K和page大小仍为运行时Dim，编译键保持4个布尔量加addr_mode；没有按case、seed或计时结果选路径。

乘数不是每个token计算，也不是一次launch只计算一次。当前实现每个实际地址组、每个存在的pool，在VF外执行一次整数 `2^32 // d`，仍计入主kernel；ORI始终存在，CMP存在时增加一份，即使该pool有效长度为0，也不能自动把标量准备成本记为0。组不跨batch边界，窄地址最多8行、宽地址最多4行；FD分工可能让边界query在不同core形成不同组，要依据实际metadata核算重复工作。向量阶段执行VMULL高位、VSUB、VCMPGE、VSEL等，保留真实page stride和低/高位进位生成4字节或8字节offset。新12种ABI都实际编译，宽地址生成体还检查VADDC/VADDCS；所审地址VF最高被观察到的V寄存器编号分别为窄8、宽11；这是编号，不是寄存器数量或占用率。局部检查未见新增spill，不能写成整个kernel没有栈或所有生成区域都没有spill。

预计算地址不能顺带改变数值运算顺序。新路径沿用原off的16行整组 `all_pairs_ok` 谓词：整组可配对才排序搬运，否则整组退回稀疏索引顺序；batch_consistency也保持原回退规则，ORI与CMP都如此。不能因为借用了local的地址表，就继承短K local的逐对排序或CMP hint4。本实现两pool的L2 hint仍是off的0/0，payload、inline scale和索引必须一起对应。CPU验证逐位置地址及whole16最终排列，实际out/LSE/metadata继续与接受基线逐元素比较。

收益必须覆盖完整新增成本：页表、稀疏索引、长度的GM→UB staging，标量乘数准备、VF地址算术、offset工作区MTE3写回、主gather重读和排序判断、各流水同步，以及FD带来的重复组。预处理输入UB为163904字节、输出49152字节，峰值213056字节；后续主环UB244864字节是barrier后rewind的另一个生命周期，不能把两者简单相加，也不能只看峰值便忽略producer/consumer ownership。两AIV分别写读交错的32列，`vec_sync_all()` 后才回收预处理存储，保持sync id。

地址GM工作区按 `(总query行数 + Cube核数) × (pad128(ORI K) + hasCMP*pad128(CMP K)) × offset字节数` 分配，其中两个pool分别补齐128列，offset为4或8字节；额外core行用于分核边界副本。分配容量不等于实际HBM流量，也不能把valid token数、padding后重复最后有效地址的请求数、unique物理token数混成同一个下界。metadata生产耗时单列；主核读取metadata和所有上述地址准备仍在主核计时内。

本次功能矩阵53项为46严格通过和7已证原始失败未恶化；其中新增24边界有22严格通过、2项在相同输入的原始a095实测中也失败，三方out/LSE/metadata相同。两次严格批次的FAIL/STOP原件保留，只给精确输入单独conditional资格，不能称误差已修好。18项Native ABI/路由执行检查使用8个已有数学输入族，10严格、8属于同一已证失败族，不能相加成18个新数学case。目标Native48键的实际发布、隔离导入、require加载及新增12个ABI都必须闭合；只在JIT里成功不足以完成公开集成。

正式全24例使用同卡runtime3/physical7、固定六个独立进程ABBAAB，每例每侧3个进程样本，每个样本20次预热后取1次target。全部3024个main和3024个metadata调用与原始任务序列对应，144个target占用窗通过；144条case观察不是144个独立进程。计时只取main行，包含预处理，metadata单列；占用窗可以比计时区间更宽。所有正负样本均保留，median_v1没有抖动删除或按耗时重试。fresh c6dd→9ce的全24几何加速比为1.023949×，11快/13慢。

两项新general-page用例分别为FP8 page17：9.688→8.479μs（1.142588×），FP8+FP4 page17：18.070→11.014μs（1.640639×），两例几何加速比1.369151×。这些是包含全部地址准备的主核净效果，不是单条整数除法的孤立收益。

对其余22例，逐例核验六个实际进程的import、生成记录、完整kwargs（只排除output_path）、Provider调用、实际SO归档及r-xp maps，确认所选旧local模块9f682…、ASC、编译属性和加载SO均相同。公共wrapper由868c81…变为126617…，并新增general模块，因此不能说整个源码闭包完全不变。这22例为9快/13慢、几何加速比0.997260×；是相同主核二进制下的实测变化，不能归因新增general整数除法，也没有独立证据把变化定位成某一种调度或频率原因。固定进程内case顺序共享缓存、分配器和频率历史。

全部24例中位数和3样本范围如下，单位μs；完整三值、metadata分项和逐例源码/ASC/kwargs/SO对照随本卡证据表提供。

| Case | 路径 | 基线中位数[min,max] | 候选中位数[min,max] | 加速比 | 判定 |
|---|---|---:|---:|---:|---|
| decode_fp8_00_b1_k64_full | 旧主核相同 | 7.752[7.542,8.730] | 7.884[7.755,8.718] | 0.983257 | 慢 |
| decode_fp8_01_b8_k128_full | 旧主核相同 | 8.688[8.220,9.246] | 8.561[8.456,8.829] | 1.014835 | 快 |
| decode_fp8_02_b28_k640_full | 旧主核相同 | 14.514[14.404,14.564] | 14.576[14.307,14.670] | 0.995746 | 慢 |
| decode_fp8_03_b29_k640_full | 旧主核相同 | 21.673[21.585,22.779] | 22.620[21.503,23.188] | 0.958134 | 慢 |
| decode_fp8_04_b64_k640_full | 旧主核相同 | 29.272[29.075,29.835] | 29.675[29.084,30.422] | 0.986420 | 慢 |
| decode_fp8_05_b72_k640_full | 旧主核相同 | 29.842[29.828,29.982] | 29.883[29.535,30.353] | 0.998628 | 慢 |
| decode_fp8_06_b256_k640_full | 旧主核相同 | 81.750[81.399,82.490] | 82.014[82.005,82.358] | 0.996781 | 慢 |
| decode_fp8_07_b8_k2048_full | 旧主核相同 | 23.972[22.979,24.004] | 23.670[23.064,24.409] | 1.012759 | 快 |
| decode_fp8_08_b4_k128_tail | 新general | 9.688[9.514,10.358] | 8.479[8.429,8.521] | 1.142588 | 快 |
| decode_fp8_09_b28_k640_tail | 旧主核相同 | 14.437[14.240,14.639] | 14.588[14.295,14.921] | 0.989649 | 慢 |
| decode_fp8_10_b8_k640_full | 旧主核相同 | 14.837[13.539,14.864] | 13.506[13.446,13.605] | 1.098549 | 快 |
| decode_fp8_11_b8_k128_tail | 旧主核相同 | 9.763[8.744,9.810] | 9.624[9.298,9.687] | 1.014443 | 快 |
| decode_fp8_fp4_00_b1_k64_full | 旧主核相同 | 10.568[10.281,10.722] | 10.255[10.005,10.274] | 1.030522 | 快 |
| decode_fp8_fp4_01_b8_k128_full | 旧主核相同 | 10.882[10.457,11.229] | 10.790[10.773,11.416] | 1.008526 | 快 |
| decode_fp8_fp4_02_b28_k640_full | 旧主核相同 | 17.205[17.042,17.210] | 17.473[17.313,17.538] | 0.984662 | 慢 |
| decode_fp8_fp4_03_b29_k640_full | 旧主核相同 | 25.784[25.411,25.936] | 25.622[25.343,25.832] | 1.006323 | 快 |
| decode_fp8_fp4_04_b64_k640_full | 旧主核相同 | 35.089[34.807,35.406] | 34.925[34.608,35.223] | 1.004696 | 快 |
| decode_fp8_fp4_05_b72_k640_full | 旧主核相同 | 34.338[34.219,34.816] | 34.943[34.541,35.770] | 0.982686 | 慢 |
| decode_fp8_fp4_06_b256_k640_full | 旧主核相同 | 94.135[93.993,94.149] | 94.837[94.042,95.027] | 0.992598 | 慢 |
| decode_fp8_fp4_07_b8_k2048_full | 旧主核相同 | 25.202[24.946,26.394] | 24.960[24.887,26.308] | 1.009696 | 快 |
| decode_fp8_fp4_08_b4_k128_tail | 新general | 18.070[17.839,18.119] | 11.014[10.534,11.328] | 1.640639 | 快 |
| decode_fp8_fp4_09_b28_k640_tail | 旧主核相同 | 16.804[16.778,17.298] | 17.432[16.724,18.536] | 0.963974 | 慢 |
| decode_fp8_fp4_10_b8_k640_full | 旧主核相同 | 15.766[15.428,15.980] | 16.386[16.323,16.915] | 0.962163 | 慢 |
| decode_fp8_fp4_11_b8_k128_ori_zero | 旧主核相同 | 9.415[9.398,9.553] | 9.869[8.962,9.922] | 0.953997 | 慢 |

本轮按完整固定样本净收益选择9ce作为增量候选，协调端独立验收与工作流晋升已完成；仍未达到全部Flash目标。相对历史原a095正式CSV，直接使用同一9ce候选CSV得到累计几何加速比1.755131×（18快/6慢）；两系列是同一已审设备runtime3/physical7、不同时间和进程/cache/frequency上下文，不是新a095/9ce因果配对，也不是各轮加速比连乘。

9/24例达到冻结历史Flash主核×0.99目标，8/24低于此前另采Flash支持性参考×0.99。后者距离R3候选实际采集约16955.380–18996.497秒，不能因为名称含current就称为本轮同时段配对。Flash原output仍未通过DSL oracle，sink-LSE另行归一化，metadata为N/A；该速度参考既不替换golden，也不替换冻结目标。

适用边界为已审硬件、代码、输入及固定24例；其余合法形状仅有对应功能/证明覆盖时不能宣称性能收益。当前Instr/Pipe没有可用trace，未知临界路径、实际HBM流量和独立单指令贡献继续保留；不能借旧a095 Pipe占比或工具超时作因果结论。下一次采用本方法应同时验证有效索引域、whole16排列、每group/pool成本、全量正负样本和实际Native集成。

来源和SHA见 [原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)，完整24行证据表见 [原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。原始草稿、负例、全部6份root原CSV独立复核和最终验收均绑定；发布不增加实际决策引用计数。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 1 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `quantized-arbitrary-page-integer-addressing`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/effect-summary.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/effect-details.csv)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/source-route-effect-stratification.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/coordinator-formal-effect-review.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/cumulative-effect-summary.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/cumulative-effect-qualification-v2.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/quantized-attention-kernel-optimization-20261123/implementation/round3/coordinator-final-acceptance-review.json)
