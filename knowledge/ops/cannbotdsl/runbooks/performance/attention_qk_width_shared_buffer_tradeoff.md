---
type: Runbook
title: 扩大 QK 的 K 分块时，怎样核对共享 L0B 布局与预取成本，避免把指令数减少当作提速？
description: QK 分块加宽影响共享 L0B、PV 预取与槽压力；保持数值与所有权后测完整主核，不只按矩阵指令数判断。
tags:
- task.optimization
- topic.attention
status: stable
sources:
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/selection.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/root-final-acceptance-review.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/mechanism-effect-qualification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/candidate-cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/candidate-cumulative-effect-qualification.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/cumulative-effect-summary.json
  role: evidence
- resource: https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/cumulative-effect-qualification.json
  role: evidence
created_at: '2026-11-30T11:56:37Z'
updated_at: '2026-12-01T07:24:46Z'
platforms:
- '950'
---

# 扩大 QK 的 K 分块时，怎样核对共享 L0B 布局与预取成本，避免把指令数减少当作提速？

## 症状、范围与诊断入口

QK 分块加宽影响共享 L0B、PV 预取与槽压力；保持数值与所有权后测完整主核，不只按矩阵指令数判断。 按以下 Q/Answer 核对和处置。适用范围为 Ascend950PR_9579 / DAV_3510、CANN 9.3、CANNBot-DSL 0.8.2；不同环境需重新验证。证据边界：有完整设备测量的历史经验；不等于每项机制的因果收益已证明。

## Q / Answer

Q：扩大 QK 的 K 分块时，怎样核对共享 L0B 布局与预取成本，避免把指令数减少当作提速？

Answer：先分别证明实际地址布局、缓冲复用和完整主核的净收益。Ascend950PR_9579 / DAV_3510、CANNBotDSL 0.8.2 / CANN 9.3 的 Sparse MLA Prefill 私有 N64 路径，本次将 QK 的 8×K64 改为 4×K128，PV 保持 8×N64/K128，同时将共享 L0B 从四个 16 KiB 槽改为两个 32 KiB 槽。每 tile 的两类 MMAD 合计 16→12，减少 25%；FLOPs、数据量及全部指令没有同比减少。更宽分块和更少缓冲槽同时影响发射、预取和等待，需要完整实测。

本轮候选 `869b4e3466d166f612d7e33c2f3f618a7602b4c7` 对接受父 `8a060bbf7289aa39c31a7a58699df2fb7580d7cc`，固定全 9 例、六个真实进程 ABBAAB、每例每侧 3 个 target 样本，几何平均加速比为 0.946621365212×，2 例更快、7 例更慢。现行公开签名检查未通过，候选以 implementation_failed 淘汰，保留 8a；完整固定样本按原 median_v1 计算也无净增益。原始慢样本、范围及已知精度失败均保留。metadata producer 单列，main 内部准备、寻址、同步和计算全部计入。

| Q / KV / K | 8a 中位数 µs | QK128 候选中位数 µs | 父/候选 |
|---|---:|---:|---:|
| 1 / 4096 / 128 | 7.338 | 7.201 | 1.019025× |
| 1 / 4096 / 640 | 13.692 | 12.893 | 1.061972× |
| 64 / 4096 / 128 | 12.637 | 13.194 | 0.957784× |
| 64 / 4096 / 640 | 26.274 | 27.872 | 0.942666× |
| 256 / 4096 / 128 | 30.768 | 31.851 | 0.965998× |
| 256 / 4096 / 640 | 70.461 | 76.945 | 0.915732× |
| 4096 / 4096 / 640 | 936.610 | 1054.437 | 0.888256× |
| 4096 / 8192 / 640 | 939.762 | 1053.970 | 0.891640× |
| 4096 / 32768 / 640 | 939.114 | 1053.240 | 0.891643× |

完整三次 main 和 metadata 样本见 [原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。三个长 Q case 中位耗时增加约 12.15%–12.58%，不能据此单独确认是 PV 预取、QK 发射或 Scalar spill 导致。原分析的净收益和耗时区间为 unknown/null；`prediction_missed` 只表示本次未取得净增益，不表示存在过“耗时减少 25%”的预测。该组合失败不证明所有 K128 方案无益，也不支持只保留两个变快 case 的事后路由。

Q：为什么功能和测量都完成，仍不能宣称最终符合性通过？

Answer：原 get_nz_column_tile 是未装饰、非下划线的顶层Python函数，本轮为它增加了可选宽度参数。冻结范围明确允许内部helper调整，但现行通用guard将此类签名均按公开接口保护，因此最终gate真实失败。仓内五个直接调用均位于两个@jit方法，公开operator入口未改变；这些局部调用事实不等于任意下游Python导入范围的完整证明。原failed gate和STOP保持，未应用实验分类器、未放宽共享规则，也未把失败改写为PASS。后续实现应在冻结方案前明确公开符号边界，或保留原签名并另设私有helper；不能事后替换已测源码。本轮保存的是可追溯的测量负结果及符合性失败，不是通过全部验收的候选。

Q：两个 half 各有 16 KiB，为什么不能按两个连续的 16 KiB 区间拼接？

Answer：地址由物理 stride 决定。QK root 逻辑 128×128，物理 `(8,8,16,16)`、元素 stride `(2048,256,16,1)`，每元素 2 字节。两个 64×128 view 继承 stride，字节起点为 0/2048；每个 4096 字节 plane 各占 2048 字节，在八个 plane 内交错覆盖 32768 字节。只检查 shape 或总字节数会漏掉错误视图；需要整数地址覆盖证明，再核对实际生成指针、拷贝和消费窗口。

共享 root 变大后，PV 仍使用自己的 NZ stride1024 和每 root 前16KiB，不能继承 QK stride2048。原 `_L0B_SLOTS=4` 还控制 PV 的 `d_tile % 4`；新增 `_L0B_RING_DEPTH=2` 只控制分配，不能直接修改原常量的其他用途。QK wide384 为三片 K128，tail128 为一片；同一 FP32 C，只有首片初始化。PV 的 P/A 数据保持到第八次读取，16次 V half 搬运及8次 FIX不变。

Q：共享缓冲的锁配对平衡，是否足以证明可以安全复用？

Answer：还要关联实际 root、mutex ID、字节窗口、代次与完整分支。两个 B half 都完成后才消费，最后一次 M 使用后 release，再允许下一轮 MTE1 覆盖；PV A 必须活到 fragment7。检查 prime、循环内 QK/PV、跨 query 与 drain 的全部路径及回边，不能直接用逻辑 tile 奇偶替代实际槽状态。有限 CPU trace 只重放同步控制事件，不模拟异步硬件或数值运算；异步依赖论证还需要真实 lock/unlock 完成语义和生成代码。保留同 pipe 的不重叠 half 写，并不等于增加了 pipe barrier。

本轮实际20次候选构建覆盖19种专化，审查了物理 roots、外层 guards、全部非目标 AIV/VF、资源和二进制窗口。H64 L0A/L0B各64KiB，L0C163840B、L1524288B，UB259584B加2048B框架预留后仅余512B；不能盲目增加环深度。二进制保留28个静态展开 M 窗口、14个A load和56个B load；这不是一次 launch 的动态次数。部分compute字的工具解码存在歧义，动态Scalar spill成本未知，未宣称整核零spill。

Q：功能和测量证据有哪些适用边界？

Answer：固定功能共56个数学配置、60次候选比较，含4次独立第二构建重复、真实超过4GiB地址、H1/FP16零活跃head子块，以及全部四种sink/LSE组合。host empty/zerohead helper检查另计；false-LSE保持原空输出结构合同。原9例为8 strict PASS和1个Q1/K640既有失败逐字节不恶化，没有更换oracle或放宽容差。固定输入的一致性不能证明任意输入下K64/K128分组逐位相同。第二份H64 SO容器字节不同，但ASC、编译参数及8867条反汇编指令行一致；实际加载该SO的4次功能检查仍完整执行，没有猜测容器差异成因。

正式原CSV共2268行（1134main、1134metadata），54个target来自6个进程，不是54个独立进程；case共享进程内固定顺序和运行历史。slot04记录的realtime-minus-monotonic跨度602007975ns原样保留，未当作kernel耗时、删样或重采依据；原协议不用host realtime转换分配device记录，实际Task/Stream/调用和加载身份映射通过核验，不宣称绝对跨时钟对齐精度。

候选对历史Flash×0.99目标为0/9，同轮fresh8a为3/9；8a在R7接受时是2/9。相同源码的重测变化不是R8优化收益，候选的0/9也不能套给保留版本。Flash是历史速度锚点，本轮没有新鲜配对Flash数据。候选与原版a095的直接累计评估独立保存；拒绝后沿用父版本原累计文件，不能连乘各轮收益或用父self-comparison替代候选测量。

知识适用范围是上述实际实现、平台和合同。`profile_verified` 表示证据可追溯，包含负结果，不表示该策略加速或机制因果已证明。完整证据、源码版本及SHA见 [原始记录与定位索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json)。发布卡片不增加实际决策引用次数。

## 复核与引用记录

计时采用对应原始记录的口径；后期主核实验排除 metadata producer，保留主核内部准备、计算、控制与同步。完整集合的退化、原始精度失败及未完成设备验证不得删除。源码、静态指令、容量与端到端耗时分别判定，不以其中一项替代其余证据。

本主题历史决策引用 **1 次**（adopted 1 / rejected 0 / background 0），截至本批导出。检索、阅读和本次整理均不增加计数。原 ID 为 `attention-qk-width-shared-buffer-tradeoff`；详细事件与旧版 SHA 见仓库批次日志和引用审计文件。

直接来源为固定提交的语料原始记录；[完整记录索引](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/record-map.json) 和 [归一化说明](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/provenance.json) 区分原始与发布 SHA。原 SDK、SO 和张量输入不随包分发，离线一致性检查不等于重新上板。

- [证据 1](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/selection.json)
- [证据 2](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/root-final-acceptance-review.json)
- [证据 3](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/effect-summary.json)
- [证据 4](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/mechanism-effect-qualification.json)
- [证据 5](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/candidate-cumulative-effect-summary.json)
- [证据 6](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/candidate-cumulative-effect-qualification.json)
- [证据 7](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/cumulative-effect-summary.json)
- [证据 8](https://gitcode.com/hanrui22/corpus/blob/29dd3d2930e12a696346af1af4f5abc6191a71c9/ops-perf-optimize-corpus/attention%E4%B8%8EFlashMLA%E6%80%A7%E8%83%BD%E4%BC%98%E5%8C%96%E6%95%85%E4%BA%8B/optimization_records/run/attention-kernel-comparison-20261123/implementation/round8/cumulative-effect-qualification.json)
