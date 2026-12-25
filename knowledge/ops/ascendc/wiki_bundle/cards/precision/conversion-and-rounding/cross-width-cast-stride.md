---
title: arch35 跨位宽 Cast 按较大类型读源：元素错位、越界读垃圾，改走同位宽或位重排
summary: 950PR、CANN 9.1.0 上 Cast 的两个类型位宽不同时，count 按较大类型的字节数读源 buffer，连续两个源元素被当成一个，并越过源 buffer 读进垃圾。bf16 转 float 后 TopK 输出 MERE=nan、MARE=inf，int8、uint8 错值，float 转 int64 得到的是两个 float 位模式的打包。处理是在 arch35 上避开跨位宽 Cast，改走同位宽两步转换或 SetValue 位重排。
use_when:
  - ST 里 bf16 用例报 MERE=nan、MARE=inf，fp16、fp32 用例全部通过
  - uint8 用例期望 255 实际 127，int8 期望 127 实际 84
  - 输出里出现 1e+38 量级的值，而输入落在 [-1, 1]
  - 代码里有 AscendC::Cast<SortT, T>(...) 这类按模板参数转型的调用，sizeof(dst) != sizeof(src)
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/precision, domain/compute-vector, symptom/wrong-result, symptom/precision-mismatch, mechanism/type-punning, technique/guard-check, api/Cast, api/GetValue, api/SetValue, api/Duplicate, api/ReduceMax]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/arch35_cast_cross_width_oob_read.md
---

# arch35 跨位宽 Cast 按较大类型读源：元素错位、越界读垃圾，改走同位宽或位重排

## 适用条件

- Ascend 950PR（DAV_3510，arch35）、CANN 9.1.0 上，`AscendC::Cast<dst_T, src_T>` 的两个类型位宽不同，即 `sizeof(dst_T) != sizeof(src_T)`。三次独立联调复现，TopK、argmax 这类要先做 dtype 转换再排序或选值的算子最直接。
- 同位宽的组合（int32 与 float、int16 与 half）实测不受影响。
- 其他架构没有验证，不能据此认定有同样的行为。

## 要点

**先看失败指纹。** 问题只出现在跨位宽的 Cast 上，编译没有任何报错，fp16、fp32 原生 dtype 的用例全部通过：

| 现象 | 含义 |
| --- | --- |
| bf16 用例 `MERE=nan`、`MARE=inf`，mismatch 过千 | 排序输入混进了 NaN、Inf 量级的垃圾，垃圾里的大值被选为最大值 |
| 取最大 k 全错，取最小 k 多数通过 | 垃圾大值改变最大值的选择，碰巧不影响最小值 |
| bf16 输入在 [-1, 1]，输出出现约 1e+38 | 尾区读进了垃圾 |
| uint8 期望 255 实际 127，int8 期望 127 实际 84 | 反向 Cast 的目标按有符号处理，或者读了错位的数据 |
| argmax 的 int64 输出是巨大的数，16 进制拆开后高低 32 位都是合法的 float 位模式 | Cast 做的是位打包，不是数值转换 |

**机制。** `count` 按较大类型的字节数计算实际读取量（`count * sizeof(larger_type)`），源数据被当成较大类型的数组。`Cast<float, bfloat16_t>` 读 `count*4` 字节而源只有 `count*2` 字节有效，两个连续的 bf16 被当成一个 float；`Cast<half, int8_t>` 读 `count*2` 字节而源只有 `count*1` 字节有效；反向的 `Cast<uint8_t, half>` 把目标按有符号 int8 处理，255 被 clip 成 127。这是从现象归因出来的读取语义，没有指令级证据。

**处理：避开跨位宽 Cast。** 三条实测通过的路：

1. int8、uint8：目标缓冲先 `Duplicate` 清零，再逐元素 SetValue 做符号或零扩展到 int16，然后用同位宽的 `Cast<half, int16_t>`。反向先 `Cast<int16_t, half>`，再逐元素 GetValue 取低字节写回。中间缓冲按 int16 的 2 字节分配，仍按 1 字节分配会越界。
2. bf16：bf16 的位定义就是 float 的高 16 位，用 GetValue、SetValue 逐元素做位重排，前向后向都不经过 Cast API。排序 dtype 保持 bf16 转 float，不转 half，bf16 的指数域与 float 相同，转 half 会把超出范围的值变成 inf。
3. float 索引转 int64：逐元素 `outLocal.SetValue(i, static_cast<int64_t>(idxLocal.GetValue(i)))`。

bf16 到 float 的位重排：

```cpp
for (int64_t i = 0; i < inner_; i++) {
    bfloat16_t val = srcValueOrig.GetValue(static_cast<uint32_t>(i));
    union { uint16_t u16; bfloat16_t b; } bf16Cvt;
    bf16Cvt.b = val;
    union { uint32_t u32; float f; } floatCvt;
    floatCvt.u32 = static_cast<uint32_t>(bf16Cvt.u16) << 16;
    srcValueSort.SetValue(static_cast<uint32_t>(i), floatCvt.f);
}
PipeBarrier<PIPE_ALL>();
```

**无效的替代，不要重复。** `DataCopyPad<half>` 原始字节搬运加 `ReinterpretCast`，元素偏移按 half 计会读错地址。用 Cast 做 int8 到 int16 的扩展步，扩展步本身跨位宽，同样出错。同位宽的 `Cast<half, bfloat16_t>` 在这个环境下 bf16 用例仍然全部失败，原因没有定位。idx 的 `Cast<int64_t, int32_t>` 换成标量循环会破坏 idx 的正确性（通过数 34 降到 24），这一处保持 Cast，配合扩缓冲和零初始化。

**定位手段。** `AscendC::printf` 在 ST Real 下看不到输出时，用两步短路差分。探针一跳过 TopK，把 Cast 之后的前 k 个元素直接转回原 dtype 写到输出；输出恰为输入的前 k 个原值，说明 Cast 在头部正确。探针二对 Cast 之后的整段做 ReduceMax 再写回：int8 全范围的最大值应为 127、实测 24，bf16 输入 [-1, 1] 实测最大值 1.17e+38，说明垃圾集中在尾区。诊断分支用完必须移除，留在 kernel 里会让 Cast 用例按设计失败。

## 验证与边界

- 修复前的 ST Real：61 个用例通过 35、失败 15、跳过 11；bf16 用例 `MERE=nan, MARE=inf, mismatch=1021/2560`。
- int8、uint8 的两步转换加缓冲扩容落地后 44 通过、11 失败，边界用例（-128、127、0、255）逐元素精确一致。bf16 位重排落地后 51 通过、4 失败，bf16 的 7 个用例全部通过。终态回归 ST 50/50、UT 53/53。
- argmax 一侧：`Cast<int64_t, float>` 改成 SetValue 后 ST 从 22/101 升到 75/101，批量路径改成标量循环后最终 101/101。只实测了 float 到 int64 方向与 count 等于 1、对齐的大 count 两档；标量替代假设索引值在 float 的精确整数范围（小于 2 的 24 次方）内。
- 结论限定在 950PR 加 CANN 9.1.0。CANN 后续版本是否修复没有验证，升级后要用回向量 Cast，先用单测复验位模式。
- Mock 模式不能暴露这个问题，它是硬件 Cast 行为的差异，Mock 下 Cast 语义正确。
- 逐元素 SetValue 是标量路径，性能代价没有量化；热点路径先测同位宽 Cast 能否使用。
- 排查顺序上，看到 MERE=nan、MARE=inf 先查 dtype 转换路径，不要先去查测试数据或容差。给 padding 逐元素清零后重新上板，结果与修复前逐位相同，可以排除“padding 未初始化”。只改 kernel 的 dtype 路径而不改 tiling 里的 dtype 尺寸表，kPad 与 UB 规划会和 kernel 对不上。

## 来源与关联

- 来源：arch35_cast_cross_width_oob_read.md（`ops/ascendc/runbooks/precision/`），支持失败指纹、读取语义、三条修复路线、短路差分探针与全部实测数字。
- Cast 舍入模式与饱和的常规行为见 [Cast 舍入模式按方向选](cast-rounding-rint-round.md)。
- 手写位级转换的写法与错误指纹见 [手写 fp32 到 fp16/bf16 位级转换](handwritten-float-cast-rne.md)。
- 设备侧 bf16、fp16 标量的类型限制见 [设备侧 bf16/fp16 标量](../../debugging/compile-errors/low-prec-scalar-cast.md)。
