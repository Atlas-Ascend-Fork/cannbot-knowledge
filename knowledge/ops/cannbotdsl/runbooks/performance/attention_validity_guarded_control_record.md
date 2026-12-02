---
type: Runbook
title: Sparse attention 流水的无效拍，怎样减少控制记录初始化与读取开销？
description: 流水控制记录简化须有有效性保护，覆盖填充、排空和空周期；未初始化字段不能进入等价性模型。
tags:
- task.optimization
- topic.attention
status: draft
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round3/implementation-contract-r3_sentinel_guarded_delay_payload.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round3/source-evidence/d03-private-kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round3/compile-diagnosis/ec1a-private-kernel.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round3/compile-diagnosis/proposed-ssa-source.py
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round3/root-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round4/root-functional-main-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round4/root-functional-boundary-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round4/root-qualitative-all9-result-review.json
  role: evidence
created_at: '2026-11-30T11:56:35Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# Sparse attention 流水的无效拍，怎样减少控制记录初始化与读取开销？

## 症状、范围与诊断入口

流水控制记录简化须有有效性保护，覆盖填充、排空和空周期；未初始化字段不能进入等价性模型。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：源码或静态观察；不据此宣称新的设备精度、时延或收益。

## Q / Answer

Q：Sparse attention 流水的无效拍，怎样减少控制记录初始化与读取开销？

Answer：可以学习 FlashMLA 的“先检查有效标志，再读取记录内容”写法，但应把记录协议、生成代码和主核净成本一起验证。固定版本395cb3af的 SystolicArrayItem 初始化只将槽的 kv_block_idx 置为 INVALID，push 写完整记录，ACTIVATE 在有效分支内消费 args。这个源码事实没有单项消融，不能解释整算子的全部性能差距。

DSL 父实现 d03eb146 的私有 ORI-linear 路径有14个 int64 字段、每字段5槽，源/ASC初始化70次赋值；每tick有19次tap读取，其中3次有效标志、16次payload。5个字段在ASC中无读取，写入可能被后端删除，所以这些不是最终ISA计数或可节省周期。候选e289314只初始化5个kv_tile_idx=-1，将payload读取移入有效tick和sentinel分支；14字段完整push、5槽、1/3/4拍消费者、原数学顺序与Tensor/RingBuffer事件保持。不能直接照搬Flash的6槽或数值路径。

安全条件是先写后读且代际不混淆：tick t向(5+t)%5写完整记录；delay d∈{1,3,4}的消费者仅在t>=d且标志有效时读(5+t-d)%5。空metadata行不推进tick，排空仍完整push5次无效记录。必须初始化全部标志槽，payload不得通过scalar_select、分支参数或提前求值逃出guard。无效拍仍可能推进RingBuffer游标，不能把整段事件随意移入有效分支。8,531组抽象序列、968,719个事件相同只能证明模型，不能代替生成代码或硬件验证。

实际编译还受SSA表达影响。首个候选ec1a833的lower Gather使用分支内值、upper使用合流值，自动同步pass报“retained cross-core publication has no consistent counter mapping”。观测到SSA来源差异，未定位native pass唯一根因。修订ef28把payload读取放入独立有效guard并保留默认值，让两处Gather共享合流值；保持自动同步，CPU编译通过。失败commit及诊断记录单独保留，不能将后续成功倒写成首个候选成功。

修订以e289314提交后，实际生成代码核对覆盖动态操作数、别名、控制条件和资源选择。主模板检查1,961个ASC/VF/搬运事件、4,978对功能变量及387个受保护副作用；把发布selector从9改8的负对照能被检测。16种受影响specialization也通过生成代码核对。不能用调用名称和数量相同、或正则扫描命中为零，代替动态资源与同步证明。

Ascend950PR_9579 / DAV3510真机验证中，原9例输出/LSE与d03精确相同，保持8个strict和1个已知失败不恶化。边界44次候选比较的输出/LSE/metadata均精确相同，覆盖40个调用配置、36种tensor内容，另含4次独立构建复验；与原9例合计49配置、53次比较。覆盖BF16/FP16、H1至64的分界、TND/BSND、sink/LSE开关、空行、同地址改输入、多tile与真实FD分段。两次独立构建ASC相同但SO字节不同，两份SO均实际加载验证，不能称二进制相同。VF报告最大VReg为9、VF stack为0，仅限VF；整kernel Scalar spill和最终ISA变化仍unknown。Q0及非目标/回退路径沿用已有源与功能证据，不冒充本轮新增硬件覆盖。

潜在收益来自初始化及fill/drain控制工作；新增代价有guard、默认值、SSA合流、更晚取数、寄存器活跃期与代码布局变化。功能和生成代码证明均不证明提速。主核计时必须包含全部控制成本，metadata单列；正式终选仍以全部原case的合格成对主核数据为准。

固定全9共享卡ABBA的描述性几何加速为0.995454×，两个方向的成对几何比为1.001351×和0.989835×，未取得一致整体收益证据。Q256/K128的中位主核从31.5055降到30.0835μs，两方向均改善；Q1/K640从13.199增到14.2475μs，不能因删掉初始化或提前读取就预测小任务必然改善。三个Q4096场景的比值约0.9988～1.0010×。这些现象尚未消融到具体guard、寄存器或指令成本，不能归因于某一条源码变化。

上述数据每侧仅2个独立进程，36个case窗口中9个观察到外部PID，且都在首个基线进程；其余未观察到外部PID也不证明独占。首次审计错误要求metadata/main TaskID数值连续，保留STOP后用完整378行原始CSV、实际Provider调用和9种唯一输入shape重新建立双射，原样本未重采；续采前有338.412秒间隔。全部36个目标样本保留，metadata单列。它们仅用于定性筛选，不能充当正式收益、确定回归或Flash达标证据。本轮未采用e289，保留d03；若重试此方向，需要新的合法实现或同身份ISA/CFG/净成本证据，不能仅挑Q256/K128或重复采样寻找有利结果。

适用范围：Ascend950PR_9579 / DAV3510、DSL0.8.2及所列版本/配置。来源与SHA见attention-validity-guarded-control-record-v3.sources.json。旧卡版本和引用事件保留；发布更新本身不增加引用次数。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **5 次**（adopted 3 / rejected 1 / background 1），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-validity-guarded-control-record`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round3/implementation-contract-r3_sentinel_guarded_delay_payload.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round3/source-evidence/d03-private-kernel.py)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round3/compile-diagnosis/ec1a-private-kernel.py)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round3/compile-diagnosis/proposed-ssa-source.py)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/analysis/round3/root-review.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round4/root-functional-main-review.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round4/root-functional-boundary-review.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round4/root-qualitative-all9-result-review.json)
