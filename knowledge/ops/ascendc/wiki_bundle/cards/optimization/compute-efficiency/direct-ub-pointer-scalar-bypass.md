---
title: 热点标量循环绕过 GetValue：GetPhyAddr 直访 UB，单次约 18ns 降到 1 到 2ns
summary: 标量管占比高但循环里没有复杂标量算术时，热点常是 LocalTensor 的 GetValue 与 SetValue 每次调用的 API 开销（下标换算、类型转换、边界检查，实测约 18ns）。用 GetPhyAddr 拿裸指针加 __ubuf__ 直接解引用降到 1 到 2ns；同步点、遍历边界与写序语义保持不变。
use_when:
  - msprof 的 scalar 流水排第一，代码里却只有 GetValue 加 SetValue 的循环
  - scatter 命中数十万级，每元素要 GetValue 两次再 SetValue 一次
  - 按 GetValue 耗时反推单次 10 到 20ns，怀疑都花在 API 层
  - 已向量化不了的标量循环，想再榨常数开销
platforms: [a3]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, symptom/perf-regression, mechanism/scalar-bound, api/GetPhyAddr, api/GetValue, api/SetValue, api/ubuf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/direct_ub_pointer_scalar_bypass.md
---

# 热点标量循环绕过 GetValue：GetPhyAddr 直访 UB，单次约 18ns 降到 1 到 2ns

## 适用条件

- SIMD kernel 里无法整体向量化、每元素多次调用 GetValue 与 SetValue 的热点标量循环：scatter 命中的读改写、gather 命中处理、稀疏累加、per-token 标量逻辑等。
- 数据记录于 A3 策略素材：单次 API 开销实测约 18ns，直访约 1 到 2ns；CANN 版本未注明。
- 不覆盖可整体向量化的循环（先向量化，直访指针是最后的常数优化）；不覆盖标量访问次数少的非热点；依赖 LocalTensor 边界保护做防御性编程的场景也不适用。

## 要点

**先确认开销在 API 层。** profiling 显示标量管占比高、循环体本身没有复杂标量算术，或按耗时反推单次 GetValue 约 10 到 20ns，说明瓶颈在 API 调用（下标换算、类型转换、边界检查），UB 访问本身只要 1 到 2ns。热点循环每元素调用至少两次、命中数在数十万以上时收益最大。

**替换写法。**

```cpp
auto addr = reinterpret_cast<__ubuf__ T*>(tensor.GetPhyAddr());
// addr[i] 直接替换 tensor.GetValue(i) 与 tensor.SetValue(i, v)
```

scatter 类命中读改写实测从约 15ns/op 降到约 2ns/op。配合展开可流水化：8 宽一组显式 load、op、store 三段，消除 load-after-load 依赖，让标量 LSU 背靠背工作。命中列表先经向量化过滤压缩成连续段时，按段顺序解引用收益最大。

**四条红线。**

- 地址与视图类型匹配。GetPhyAddr 返回字节地址，按 sizeof(T) 与访问类型解引用；ReinterpretCast 出的 int64、bf16 视图，指针步长必须与视图类型一致，否则越界或错位。
- 同步不变。直访只换掉读写本身，同步点不能省：UB 数据由 MTE2 搬入后仍要 MTE2 到 S 的同步才能读，向量写之后仍要 V 到 S 的同步才能读。
- 边界与对齐。遍历的 count 必须精确，不越界到其他 buffer；staging 行带 padding 缝隙时按行步长（含 pad）索引，不按元素数。
- 随机写顺序。裸指针写 `addr[rel[i]]` 在多个 rel 指向同一位置时可能被编译器重排，须保持与 LocalTensor 相同的逐 lane 顺序语义，用显式 load、op、store 三段或组内重复探测保证。

`__ubuf__` 是 AscendC 扩展；保留可回退结构，改回 LocalTensor 语义功能不变、只是性能下降。

## 验证与边界

- 实测（A3 素材记录，CANN 版本未注明）：单次 GetValue 约 18ns 对直访 1 到 2ns；scatter 命中读改写约 15ns/op 降到 2ns/op。展开流水化的收益与命中率、命中段长度有关，来源未给出独立数字。
- 推断：约 10 倍是常数级量级，实际倍数取决于每元素调用次数与循环体长度。
- 失效条件：循环可整体向量化时先向量化，直访指针不能替代向量路径；需要边界保护语义的场景不适合；count 或步长算错一次就越界到相邻 buffer。

## 来源与关联

- 来源：direct_ub_pointer_scalar_bypass.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_a3/`），支持全部开销数字、替换写法与四条红线。
- 标量读进 UB 后的同步规则见[标量读 GM 的同步规则](../../implementation/sync-and-pipeline/scalar-read-dma-sync.md)。
- 标量退化的分层诊断见 [SIMD 退化为标量的诊断](../profiling/scalar-rmw-latency-diagnosis.md)。
- GM 标量读的批量预载见[标量流水占比最高](scalar-gm-read-preload.md)。
