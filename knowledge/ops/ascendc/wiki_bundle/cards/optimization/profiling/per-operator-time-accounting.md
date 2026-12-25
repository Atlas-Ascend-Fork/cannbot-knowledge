---
title: 先逐算子拆账再优化：拆账方法、bound 候选集与天花板审计
summary: 墙钟与 kernel 耗时对不上时先逐算子拆账再归因：实测一例"host 标量写"假设被 15% 的实测收益证伪，大头是 host 预处理链引入的元级小算子（GatherElements 4.9x）。理论 bound 只当假设且候选集要含 Scalar（半精度 Cast 链实测 Scalar 主导，理论 MTE3 预测 7/7 落空）；未优化原型不能判架构死刑；投入优化前用空内核、字节底、L2 工作集三探针封顶剩余空间。
use_when:
  - 墙钟比自研 kernel 慢好几倍，差额不知道在 kernel 里还是外面
  - 理论评估预测的 bound 与上板 pipe 占比对不上
  - 想凭一个未优化的原型宣判某条技术路不行
  - 优化几轮后收益越来越小，想知道剩余空间还有多少
platforms: [310p, 950]
exec_model: []
scope: [host, kernel]
tags: [domain/profiling, domain/compute-vector, mechanism/scalar-bound, mechanism/launch-overhead, technique/probe, tool/msprof]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/per_operator_kernel_details_accounting_before_optimizing.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/theory_bound_missing_scalar_pipe_candidate.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_231_unoptimized_prototype_not_architecture_verdict.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x162.md
---

# 先逐算子拆账再优化：拆账方法、bound 候选集与天花板审计

## 适用条件

- 优化方向决策之前用这张卡：墙钟与 kernel 对不上时先拆账、理论 bound 先核验、架构对比先对称优化、投入前先审计天花板。
- 实测平台：310P（dav-m200）加 CANN 9.1.0（拆账反例）、Ascend 950PR 加 CANN 9.0.0-beta.2 与 9.1.T500（bound 落空与架构判决翻转）。天花板审计是方法论，数值须在目标设备重测。
- 不覆盖单 kernel 算子（wall 约等于 kernel、无需拆账）与采集产物字段本身（见[msprof 采集与 CSV 字段](msprof-collection-csv-fields.md)）。

## 要点

**先逐算子拆账，再归因。** 墙钟与 kernel 耗时对不上时，第一步是逐算子拆账而不是按推测结案。取 op 级明细（torch_npu profiler 的 kernel_details.csv，在 ASCEND_PROFILER_OUTPUT 下；msprof 对应 op_summary_*.csv，两个工具同类粒度、不能混列），按 (Name, Accelerator Core) 聚合 Duration 的 sum：

```python
import csv, collections
rows = list(csv.DictReader(open("<...>/ASCEND_PROFILER_OUTPUT/kernel_details.csv")))
agg = collections.defaultdict(lambda: [0, 0.0])
for r in rows:
    agg[(r["Name"], r["Accelerator Core"])][0] += 1
    agg[(r["Name"], r["Accelerator Core"])][1] += float(r["Duration(us)"])
for (n, ac), (c, d) in sorted(agg.items(), key=lambda x: -x[1][1])[:14]:
    print(f"{n[:44]:44s} {ac:6s} n={c:4d} sum={d:9.1f}us avg={d/c:9.1f}us")
```

判读规则（记 Σkernel 为全部条目 Duration 之和，单流串行前提下）：

| 形态 | 差额位置 | 动作 |
| --- | --- | --- |
| wall 远大于 Σkernel | kernel 之外：Python 派发、同步、CPU 循环、H2D | 纯 CPU 循环不产生 kernel 条目，榜单上看不到它，另行计时定位 |
| wall 约等于 Σkernel | 差额就在榜单里 | 看前几名；前几名是框架小算子（Gather、Scatter 等）说明瓶颈是 host 预处理链物化出的 NPU 小算子 |
| 首 iter 异常大 | 冷启动 | warm-up 后再取数 |

实测教训（310P attention-backward）：墙钟约为自研 kernel 的 10 倍，最初归因"host 掩码循环数百万次标量写加 H2D"在数值上恰好吻合；把该循环向量化搬上 NPU 后墙钟只降约 15%，这批标量写只值墙钟的十分之一强。逐算子拆账后真身现形：`GatherElements` 约为自研 kernel 的 4.9 倍、`ScatterElements` 约 1.4 倍，两条元级索引算子合计约 6 倍、约为墙钟的六成，全部来自 host 预处理链。"数值上吻合"不等于因果成立，归因前先拆账。

配套纪律：本地挂钟含 Python 派发，相对 msprof Task_Duration 系统性膨胀（实测约 1.5 倍），挂钟只做同机成对比较；profiler 会把 `scatter_add_` 之类映射成 `ScatterElements`，按名字推断是哪行代码会错，回代码点核对；小用例的 wall 与 kernel 之比由固定开销主导（实测约 26 倍量级）但各项占比不同，最大用例的比例不能外推；报性能附参照路线与平台，不报单边绝对数。

**理论 bound 只当假设，候选集要含 Scalar。** 用理论估算的 bound 归属指导优化方向前，先上板核验 pipe 占比。判读口径：取 vec/mte2/mte3/scalar 四条 pipe 中占比最高者为实测 bound，四个全部纳入候选，不要只看理论预测的那几项。实测反例（950 上逐元素加归约形态的 7 条 shape）：理论预测 6 条 MTE3、1 条 Vector，上板实测 7/7 不一致：4 条 Vector 主导（fp32 多核，vec_ratio 0.323 到 0.435）、3 条 Scalar 主导（fp16 与 bf16，scalar_ratio 0.308 到 0.531，单核最高 0.531）；理论看好的 MTE3 占比仅 0.116 到 0.215，从未成为最高 pipe，按理论优化写侧搬运会完全落空。机制：fp32 模版无 Cast，半精度路径多出升 fp32 与收窄输出的 Cast 链，scalar_ratio 按 dtype 干净分层（fp32 为 0.211 到 0.237，半精度为 0.308 到 0.531，区间不重叠）；"Cast 开销落在 Scalar pipe"是推断层解释，未做指令级验证。非 warmup run 间占比稳定在正负 2%，去首跑后取最接近稳态中位数的 run 即可代表。理论估算的结论写入文档时标注"未上板核验"，避免被当实测事实引用。

**未优化原型不能判架构死刑。** "这条路不行"的判决只在该路被真正优化过后才有效；两边都优化到 roofline 再比。两个反面教材（950，selective_scan）：backward 上"cooperative-SIMT 最快"只对未优化的 SIMD 成立，SIMD 做批量 Sum 向量化拿到 2.47x 后反超，胜者翻转；forward 上"SIMD 慢 40 倍判 NO-GO"判在一个坏掉的 regbase 原型上（逐元素标量 exp 预处理加精度失败），build-ready 的自然 SIMD 精度正确只是未优化（vec_ratio 0.044），向量化到 0.975 后反超基线。另外 vec_ratio 约 0.99 是向量指令流水饱和，与 FLOP roofline 是两回事，下"已到平台"结论前先算 FLOP roofline gap。vec 0.99 分两种情况：窄操作欠填 lane（如 64 lane 单元跑 N=16），打包到全宽减少指令条数，实测宽 16、32、64 的单条指令同耗时，打包近乎免费；已用满 lane 的真实计算，布局技巧不可削，0.99 就是地板。判别手段：确认 lane 浪费切片是否主导，且打包模型的机器成本（布局转换、广播、scatter、屏障损失的流水重叠）低于 lane 节省；否则换杠杆，比如更省的每行计算或 Cube 卸载。

**投入优化前先做天花板审计。** 用三个低成本探针给剩余空间封顶，三项都接近上限时把预算转向可测性或改数据契约与算法语义，而不是继续微调：

1. 空内核测 launch floor：不做 Init、入口立即 return，同一二进制换不同 block 数测耗时，再单独测 Init 的耗时。小 shape 的 wall 大比例是 launch 固定成本，"小形状带宽低所以空间巨大"的推断不成立；floor 随设备、驱动、CANN 版本变化，必须本机实测。
2. 搬运路径的字节底：对必经的预转换与搬运算"字节数 ÷ 实测带宽"，与峰值比较。接近峰值时剩余空间只在减少被转换的字节上；计算中转换可能因多读原始 dtype 更差；去重是否有用取决于引用率，几乎每页都被引用时去重无效。
3. 工作集对 L2：工作集不大于 L2 预算是复用成立的必要条件而非充分条件，还要看访问顺序与并发核干扰；分块或单头切片让工作集小于 L2 时，复用可能重新出现。

常被高估的项：负载均衡已接近理想时，尾块复制一类改动的收益上限很低；随机 topk 下索引并集的比例可能远高于收支平衡点，先用数据分布估算再决定实现。结论写成"上限估计加依据"，不写"已证明无法优化"。

## 验证与边界

- 拆账反例与占比（4.9x、1.4x、合计约 6 倍约为墙钟六成；标量写只值 15%）：310P 加 CANN 9.1.0 最大用例实测；"搬 NPU 后约 0.25x"由改前 0.21x 除以 0.85 换算得出，非同一 run 的成对实测，只作方向表述。
- 理论 bound 落空与 dtype 分层：950PR 加 CANN 9.0.0-beta.2，单算子 7 条 shape 实测；Cast 开销落 Scalar pipe 是推断，若是地址计算或循环控制主导 Scalar，"减 Cast"的收益推算不成立，但"候选集缺 Scalar"的实测结论不受影响。
- 架构判决翻转与 vec 0.99 两种情况：950 加 CANN 9.1.T500 单次观测；宽 16/32/64 单条同耗时来自 microbench。
- 天花板审计三探针：方法论，未绑定具体 shape，全部数值在目标设备重新测；launch floor 随环境变化，不能套用他人数字。
- 拆账结论依赖用例几何，跨 shape 不外推；profiler 列名随版本变化，换版本先对列。

## 来源与关联

- 来源：per_operator_kernel_details_accounting_before_optimizing.md（`ops/ascendc/runbooks/performance/`），支持拆账方法、判读规则与标量写归因被证伪的反例；theory_bound_missing_scalar_pipe_candidate.md（同目录），支持 bound 候选集缺 Scalar 的实测与 dtype 分层；ol_231_unoptimized_prototype_not_architecture_verdict.md（同目录），支持架构判决前置条件与 vec 0.99 判别；disc_x162.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持天花板审计三探针。
- 挂钟与 kernel 口径的拆解见[计时口径](kernel-only-median-timing.md)。
- pipe 占比读出来之后的瓶颈判别见[流水占比高不代表瓶颈](pipe-ratio-not-bottleneck.md)。
- 收益声称的复核纪律见[A/B 测量纪律](ab-measurement-discipline.md)。
- launch floor 的构成与瘦身手段见[启动与初始化的固定开销](../pipeline/launch-init-overhead.md)。
