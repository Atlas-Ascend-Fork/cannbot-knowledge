---
title: int64 向量指令贵约 16 倍且计算 API 缺位：窄化到 int32 或拆高低位比较
summary: Ascend 950 上 b64 向量指令被后端软件分解发射，约 9.7 周期每条而 32 位约 0.6，且除搬运类外没有 vector API 支持 int64。值域可证在 int32 内就窄化后走向量链；需要完整 64 位比较语义时拆 hi、lo 两个 32 位平面按字典序比较；正确性优先时用标量原生大于比较兜底。
use_when:
  - msprof 里 int64 dtype 的 vec 耗时远超数据量比例，向量发射已饱和而元素吞吐很低
  - Compare、Select 或 Max 在 int64 上没有对应重载，编译不过
  - int64 索引循环只能用 GetValue 逐元素做判命中和算地址
  - 写整数归约想 Cast 到 float 再比较，或拆高低位后拿不准该翻转哪一半
platforms: [950, a3]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/compute-vector, symptom/perf-regression, mechanism/integer-width, mechanism/instruction-throughput, technique/vectorize-scalar, api/Cast, api/Compare, api/Max, api/ReduceMax, api/DataCopyPad, api/GetValue, api/DeInterleave]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/vector_api_integer_dtype_gaps_scalar_route.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/numeric_domain_migration.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/wide_int_32bit_plane_lexicographic_compare.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/narrow_dtype_vectorization.md
---

# int64 向量指令贵约 16 倍且计算 API 缺位：窄化到 int32 或拆高低位比较

## 适用条件

- SIMD 向量 kernel 里 int64 数据或索引的性能与实现路线问题：慢在比较、选择、归约，或整条链被迫走标量。判别先查 dtype 支持与指令罚分，再按值域与语义选窄化、拆平面或标量路线。
- 平台与版本：b64 罚分数字、arg_max 拆平面实测与标量路线交付都在 Ascend 950（DAV_3510，CANN 9.1.0）验证；dtype 支持表查自该版本的 A3/950 系列文档口径。窄化到 int32 的策略素材记录于 A3，其中提到 A2 等芯片 int32 向量 128 lanes、int64 向量宽度减半或缺对应原语，该关系按机制理解。
- 不覆盖浮点域迁移；不覆盖 int64 值域超出 int32 且无法分步窄化的场景。罚分是后端行为的具体事实，换硬件或换 CANN 版本需重新标定。

## 要点

**先查 dtype 支持表，别默认有整型重载。** 950（CANN 9.1.0）口径：

| API | 整型支持 |
| --- | --- |
| Sub、Min、Max、Adds、Mins、Maxs | int16、int32，无 int64 |
| Compare | 整型仅 int32，且只支持 CMPMODE::EQ |
| Select | 仅 half、float；掩码 uint8 到 uint64 |
| Abs、Div | 仅 half、float，整型全缺 |
| And | 仅 int16/uint16；int32 须 ReinterpretCast |
| ShiftRight | int16/int32/uint16/uint32，无 int64 |
| DataCopyPad | int64、uint64、double 可搬运 |

结论：除搬运外没有任何 vector 计算类 API 支持 int64_t。归约索引类还有补充缺口：ReduceMax(calIndex=true) 的模板 T 仅 half/float，half 输入索引上限 65535，多最大值返回第一个，索引按 dst 类型位存储、需 reinterpret_cast 读。

**确认罚分是发射分解再动手。** 950 后端把 b64 向量指令均匀软件分解发射，交叉标定实测约 9.7 周期每条，b32 约 0.6 周期每条，16 倍固定罚分；叠加 64 位域每 256B 向量只有 32 lane（32 位域 64 lane），比较类归约的有效吞吐按机制推算约为 32 位的四分之一到八分之一。换域前先用两代实现的指令数变化反推单指令成本是否恒定，排除依赖链或加载瓶颈，否则换域只是换瓶颈。

**路线一：窄化到 int32。** 值域可证在 int32 内的 int64 索引和中间量（索引在正负 axisSize 之间通常满足），先 `Cast(dst32, src64, CAST_NONE)` 无损窄化，判命中、算地址、压缩链整条改跑 int32 向量，lane 数翻倍并解锁 Compare、GatherMask 等原语；最终写回和累加仍用 int64，窄化只用于中间链。三条红线：rel 与 inner 相乘一类中间偏移可能溢出 int32 时分步计算，禁止截断；Cast 产出被标量或后续向量读之前补 V 到 S、V 到 V 同步；padding lane 的窄化与有效 lane 保持一致。混合位宽输入的逐元素整型算子不要统一 widen 到 64 位双字谓词链，host 按 dtype 分派：值域可证的 int8/uint8/int32 走单字 int32 路径（非负域内算术右移等于逻辑右移、有符号 Min/Max 可用、条件选择可写 `b + m*(a-b)`），仅 int64 走双字路径。

**路线二：拆 hi、lo 两个 32 位平面按字典序比较。** 需要完整 64 位比较语义（带位置最值、计数）且归约轴远长于向量宽度时适用。小端序下把 int64[N] 重解释为 int32[2N]，lo 在低地址；两次 256B 载入加解交织得到 hi、lo 两个 64 lane 平面：

```
loU = lo ^ 0x80000000                       // 只翻低字，翻完按有符号比较即无符号序
take = (hi > hiRun) | (hi == hiRun & loU >= loURun)
```

hi 用原码有符号比较：正数 hi 非负、负数 hi 不超过 -1，天然保序，不翻转；把翻转误放在 hi 上会让混合符号行的索引整体错。跨 lane 定案必须按同一字典序：先锁高字并列的 lane，再在这些 lane 内取低字极值，分别取两个平面的 MAX 会选出高字较小、低字较大的伪赢家。四个易错点：解交织后 mask、位置向量、哨兵常量都按 32 位宽度重建，把按 64 位 lane 摆放的 INT64_MAX 当 32 位读会得到 (0xFFFFFFFF, 0x7FFFFFFF)，其中 0xFFFFFFFF 是 -1，污染 MIN 归约；尾部比较用全 mask 算完再显式 And 上尾 mask，不要依赖比较指令 mask 参数的语义，尾部会读到下一行数据并污染定案；Reg::DeInterleave 的 dst0 为偶 lane 的语义经失败签名分析与精度双证确认过，别按文档想当然；精度集必须含混合符号与并列样本，全零并列用例对翻转位错误不可见。位置仍用 int32。这套改写只保证比较语义等价，不覆盖按位掩码选择、符号位处理一类位精确的 64 位操作。

**路线三：标量原生比较兜底。** 正确性优先、归约轴短、或平台上向量化对齐陷阱多时，DataCopyPad 搬入后 GetValue 循环用 C++ 原生大于比较更新，max 与索引全程 int64、不经 float 中转。一个 arg_max 的 int64 交付路径实测 44 条用例 42 条 bitwise-equal，2 条失败是框架 int64Mode 对极小 shape 跳过自定义 tiling 所致，与 kernel 无关；严格大于才更新的语义天然给出多最大值取首位。选型上两条路线成立条件不同：标量路线是稳妥首选，绕开了向量化路径的 256B 对齐、padding 残留等约束；hi/lo 拆平面是性能路线，同一算子的向量化实现实测 kernel geomean 155.489 降到 97.115us（1.60 倍，最差 case 4.09 倍）。大归约轴性能验收不达标时再引入 hi/lo。

**不要用 float 中转整数比较。** float 尾数 24 位，绝对值超过 2^24 的两个不同 int32 可舍入到同一 float，bitwise 场景必错且只在特定值域触发；索引经 float 存储，超过 2^53 后引入精度损失。

## 验证与边界

- 实测（Ascend 950，DAV_3510，CANN 9.1.0）：b64 约 9.7 对 b32 约 0.6 周期每条由两代实现指令数交叉标定得出；hi/lo 字典序扫描在 arg_max 上精度 20/20、kernel geomean 1.60 倍（期间修正过一次翻转位放错的索引错误）；标量原生比较交付 42/44 bitwise-equal；dtype 支持表逐项查自 API 文档，标量路线三个 dtype 编译并上板验证。
- 推断：有效吞吐四分之一到八分之一是按两次 32 位模拟叠加 lane 数减半的机制推算；窄化策略的 128 lane 数字出自 A3 素材，A2 等其他架构的整型 API 支持未逐项查证。
- 失效条件：64 位 lane 与 32 位吞吐相同的实现上拆平面白忙；int64 值域超 int32 且无法分步时窄化不成立；需要位精确 64 位选择时拆平面不适用；归约轴很短时两级定案的固定开销占主导，应先做多行批处理。
- 换 CANN 版本或硬件后，先重新确认 dtype 支持表与罚分数字再用。

## 来源与关联

- 来源：vector_api_integer_dtype_gaps_scalar_route.md（`ops/ascendc/runbooks/compilation/`），支持 dtype 支持表、标量原生比较交付与 float 中转禁令；wide_int_32bit_plane_lexicographic_compare.md、numeric_domain_migration.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 hi/lo 字典序配方、16 倍罚分与 arg_max 实测；narrow_dtype_vectorization.md（同目录 vec_a3/），支持窄化路线与按 dtype 分派。
- fp16 加宽到 fp32 域的迁移与回退链见[低精度计算链升精度 fp32](../../precision/conversion-and-rounding/low-prec-chain-fp32.md)。
- int64 标量循环里的逐元素读开销与预载见[标量流水占比最高](scalar-gm-read-preload.md)。
