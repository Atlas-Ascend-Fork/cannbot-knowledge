---
title: 短行归约两式：950 RegBase 的 datablock 分段归约与带首达索引的 ReduceMax
summary: fp32 短行逐行 softmax 的每行跨 lane Reduce 链（约 15 条指令、12 级串行依赖）在 950 上换成 RegBase 的 datablock 分段归约原语，8 行一个 256B 寄存器一次产出统计量，但结果压缩在 lanes 0-7，必须经 32B scratch 往返广播回填。argmax 类输出用 ReduceMax 的 calIndex=true 一条调用同时给出最值与首达索引，索引是位模式，要 reinterpret 读。
use_when:
  - softmax 主循环行宽只有 3 到 8，热路径是 Muls、Max、ReduceMax、Duplicate、Exp、ReduceSum 串成长链
  - per-row argmax 手写 ReduceMax 加 Compares/Select 定位链，每 tile 两次标量回读
  - vcgmax/vcgadd 结果按块内复制消费，精度垃圾级失败
  - 裸 TBuf 加 DataCopyPad 后立即 ReduceMax，读到了预填的 -inf
platforms: [a3, 950]
exec_model: [simd, regbase]
scope: [kernel]
tags: [domain/compute-vector, domain/compute-regbase, mechanism/register-residency, mechanism/repeat-mask, api/ReduceMax, api/ReduceMin, api/GetValue, api/DataCopyPad, api/LocalMemBar, api/ReduceMaxWithDataBlock, api/ReduceSumWithDataBlock]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/short_row_datablock_segmented_reduce.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/reducemax_calindex_first_idx_slot.md
---

# 短行归约两式：950 RegBase 的 datablock 分段归约与带首达索引的 ReduceMax

## 适用条件

- 前半张卡：950 RegBase（`__simd_vf__`）的 datablock 分段归约，行主序、fp32、行 pad 后恰为一个 32B datablock（rowLen 不超过 8）、行边界与 datablock 边界重合、行数极多的逐行 softmax 类主循环。ascend950、CANN 9.1.0 实测。
- 后半张卡：SIMD 整张量归约 API 的 calIndex 形态，per-row argmax、argmin、max-with-index、top-1，一行可整段或分两段装入 UB。910B3（A3）实测。
- 分段归约不适用：行跨多个 datablock 或行长超过 64；fp16 与 bf16 短行未验证，精度论证不可从 fp32 旁推；行非行主序连续或每 tile 无法保持单条连续 DataCopyPad；区域内并发存在多条独立跨 lane Reduce 链；要求与 Reduce 树逐位一致。calIndex 不适用：非首达语义（末达、任意并列）、half 输出索引超过 65535。

## 要点

**短行逐行归约是链长问题。** fp32 行宽不超过 8 时，每行的跨 lane Reduce 链加 Duplicate 广播约 15 条向量指令、12 级串行依赖，实测每行每核 59 到 72ns，远高于访存下界，wall 由链长乘行数决定；数百万行的场景这就是主体。它与多行交错、私有化一类做法是不同的杠杆：那些做法在缺陷域内绕行，这个原语直接把链的结构消掉。

**改法：datablock 分段归约。** CANN 9.1.0 的 Reg API 提供 `Reg::ReduceMaxWithDataBlock` 与 `Reg::ReduceSumWithDataBlock`（dav 实现即 vcgmax 与 vcgadd，datablock=32B），另有 Reg::ReduceDataBlock 与 PairReduceElem，3510、3003、3113 三套 arch 实现均有定义，与已在用的 Reg::ReduceMax、Reg::ReduceSum 同一编译分派路径。一个 256B 寄存器装 8 行 fp32，按 32B datablock 分段做 max 与 sum，一次产出全部 8 行的统计量，主链变成 LoadAlign、Muls、vcgmax、Sub、Exp、vcgadd、Div、Mul、Mul、StoreAlign，全程零跨 lane Reduce 链、零 Duplicate 广播。

**核心语义：结果压缩在 lanes 0-7，不做块内复制。** vcg 结果每 32B 块压缩成一个标量、落在 lanes 0-7。按块内复制消费得到垃圾级输出（首轮实测 18/20 失败）。正确消费是把统计量广播回行块：masked 8-lane store 加 `LocalMemBar` 加 DIST_E2B_B32 load 的 32B scratch 往返，每 8 行 2 次往返（2 次 membar）；该消费方式与 CANN 自带 reg-base softmax 实现同构。放大使用前先用单次探针确认块内布局。

**pad 语义与路由。** -inf pad 使 datablock 边界与行边界重合：pad 值 exp 后贡献 0、不夺 max，与 Select(-inf) 掩码语义数值等价，分段归约无需预处理。路由条件收敛为 `if constexpr(float) && rowLen<=8`；余数行（rowCnt%8）、双 datablock 行、长行与 fp16/bf16 行全部保留原路径，段边界与行边界错位即出错。

**argmax 用 calIndex 一条调用。** `ReduceMax`/`ReduceMin` 的 count 形态带 calIndex 参数：true 时 dst 写两个元素，dst[0] 是最值、dst[1] 是首达索引；硬件在 repeat 内与跨 repeat 归并时都保持并列最值取第一个的语义，手写的 ReduceMax 加 GetValue 加 Compares/Select 定位链（每 tile 两次标量回读）整条删掉。float 目的端只要求 8 字节对齐，不同于一般向量 dst 的 32B，多行的 (max, idx) 槽可按 2 元素间距紧凑排列；每行只需一次标量回读：

```cpp
float raw = dst.GetValue(1);
uint32_t idx = *reinterpret_cast<uint32_t*>(&raw);   // half 用 uint16_t
```

idx 是按 dst 数据类型存储的位模式，直接当 float 用是无意义值。

**n 不是 64 的倍数时两段合成。** count 形态要求 256B 对齐（fp32 即 64 元素倍数）；mask 连续模式的语义是每 repeat 前 mask 个元素，n=100 用 mask=36、repeat=2 会跳过 [36,64) 中段。两段合成：full64=n/64 段用 mask=64、repeatTime=full64、srcRepStride=8 归约；尾段在偏移 full64*64（32B 对齐）处 mask=rem、repeatTime=1 单独归约；标量合并用严格大于保首达：`mB > mA ? iB + full64*64 : iA`。

**搬运后必须同步再读。** 2D 批量搬运后必须走 TQue EnQue/DeQue（或等效的 MTE 到 VEC 同步）再向量读：裸 TBuf 加 `DataCopyPad` 后立即 ReduceMax，实测读到预填的 -inf 旧值。首段比较基线用 -inf；padding 参与归约时必须恒为 -inf，且不被后续搬运覆盖。

## 验证与边界

- 实测（ascend950，CANN 9.1.0，softmaxmul__v2）：geomean 155.7506→107.8956us（1.4435x）；fp32 dtype 均值 663.1→220.8us（3.0x），bf16 与 fp16 用例零扰动；两个长尾 case 分别提速 7.1x 与 5.4x；精度 20/20。固定税是每 8 行 2 次 UB 往返加 2 次 membar，行数不足或访存主导时指令削减不转化为耗时收益。
- 实测（910B3，40 AIV，fp32）：[2000,512] 49.2→23.7us；[256,4096] 34.2→23.9us；小 shape 不退化；每 tile 标量回读从 2 次降到至多 3 次。
- 分段求和是另一种结合顺序，要求与 Reduce 树逐位一致时不适用；上述结论只在容差门下成立。
- 区域内重新引入任何跨 lane Reduce 链或 Duplicate 广播会重新触发缺陷域：单个 `__simd_vf__` 区域内两条独立跨 lane Reduce 链共存时，第二条确定性产出垃圾。
- 含 NaN 输入时 calIndex 返回无效索引；half 输出的 idx 上限 65535（uint16 存储位宽）。

## 来源与关联

- 来源：short_row_datablock_segmented_reduce.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持分段归约机制、lanes 0-7 语义、pad 前提、路由条件与 950 全部实测；reducemax_calindex_first_idx_slot.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持 calIndex 语义、两段合成、同步要求与 910B3 实测。
- calIndex 的 NaN 反例见[含 NaN 输入时 ReduceMax(calIndex) 返回无效索引](../../debugging/runtime-faults/argmax-nan-calindex-invalid-index.md)；LocalMemBar 的使用上下文约束见[LocalMemBar 只能在 VF 内使用](../../debugging/runtime-faults/err-507035-localmembar-context.md)；SIMD 侧的整批行归约合批见[多行独立归约合批](multi-row-strided-reduce-repeat.md)；需要 top-k 而非 top-1 时见[硬件排序与 TopK 高阶 API 替代标量排序、逐次选择](hardware-sort-topk-primitives.md)。
