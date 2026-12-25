---
title: 含 NaN 输入时 ReduceMax(calIndex) 返回无效索引：argmax 输出 0 或 2^32
summary: argmax 对齐 torch 语义（NaN 视为最大值、首个 NaN 胜出）时有两个叠加缺陷：ReduceMax(calIndex=true) 遇 NaN chunk 返回的索引位模式是 0xFFFFFFFF，标量合并里 NaN > x 恒 false 又把 NaN 丢掉。表现为输出 0 或 4294967296。位判 NaN、chunk 内标量扫描恢复首个 NaN 索引并改合并语义。
use_when:
  - argmax 用例输入含 NaN（special=nan），期望首个 NaN 的索引，实际输出 0
  - 只修了标量合并之后输出变成 4294967296，也就是 2^32
  - kernel 里用 ReduceMax(dst, src, tmp, count, true) 逐 chunk 求最大值加索引
  - 浮点合并写成 if (chunkMax > globalMax)，NaN 输入的用例单独失败
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/precision, symptom/wrong-result, symptom/precision-mismatch, mechanism/nan-propagation, technique/guard-check, api/ReduceMax, api/GetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/argmax_nan_calindex_invalid_index.md
---

# 含 NaN 输入时 ReduceMax(calIndex) 返回无效索引：argmax 输出 0 或 2^32

## 适用条件

- kernel 用 `ReduceMax(dst, src, sharedTmp, count, true)`（calIndex 通道，dst[0] 为 max、dst[1] 为索引位模式）实现 argmax 或带索引归约，且要求 torch.argmax 的 NaN 语义：NaN 大于 +inf，首个 NaN 胜出。不要求 NaN 语义的归约不受本卡影响。
- 950（arch3510）上实测，CANN 9.1.0。calIndex 对 NaN chunk 的索引行为属于该平台向量归约指令的语义，同平台所有用 calIndex 的 kernel 适用；其他架构未验证。
- 只覆盖 Cast 到 float 之后的 fp32 通道；fp16、bf16 原生 NaN 通道不覆盖。NaN 与 +inf 共存时"首个 NaN 优先于首个 +inf"未构造用例验证。

## 要点

**判别：两种错误输出对应两个缺陷。** 只处理其一，错误只是换一种形态：

| 输出 | 缺的修复 |
| --- | --- |
| 0（全局初始值） | 标量合并 `chunkMax > globalMax`：IEEE 754 下 NaN 参与比较恒 false，NaN chunk 永远不更新 globalMax 和 globalIdx |
| 4294967296（2^32） | 合并已放行 NaN，但 ReduceMax 返回的索引位模式是 0xFFFFFFFF；float(0xFFFFFFFF) 就近舍入为 2^32（2^32 邻域 ULP=512）再 Cast 成 int64 |

ReduceMax 对 NaN 的传播本身正确：chunk 含 NaN 时 dst[0] 是 NaN，无效的是 dst[1] 的索引。实测用例：输入 [1000] fp32，位置 333 起 NaN，期望 333，修复前实际 0，只修合并后实际 4294967296。

**处理：位判 NaN、chunk 内标量扫描、NaN 优先合并。** 位判不依赖编译器对 fast-math 的假设，比 `v != v` 稳：

```cpp
static __aicore__ inline bool IsNanFp32(float v) {
    const uint32_t* p = reinterpret_cast<const uint32_t*>(&v);
    uint32_t bits = *p;
    return ((bits & 0x7F800000u) == 0x7F800000u) && ((bits & 0x007FFFFFu) != 0u);
}
```

chunk 结果为 NaN 时，扫描本 chunk 输入恢复首个 NaN 的索引；合并按 torch.argmax 语义改写。NaN 是罕见路径，标量 GetValue 扫描只在这一分支触发，无 NaN 的 chunk 完全不受影响：

```cpp
bool chunkIsNan = IsNanFp32(chunkMax);
if (chunkIsNan) {
    uint32_t firstNan = 0;
    bool found = false;
    for (uint32_t i = 0; i < chunkLen; i++) {
        if (IsNanFp32(inData.GetValue(i))) { firstNan = i; found = true; break; }
    }
    chunkArgIdx = found ? firstNan : 0;
}
bool globalIsNan = IsNanFp32(globalMax);
bool update = (!globalIsNan) && (chunkIsNan || chunkMax > globalMax);
if (update) { globalMax = chunkMax; globalIdx = chunkStart + chunkArgIdx; }
```

多 chunk 正确性：NaN 在后面的 chunk 时，前面的有限最大值已设好，`chunkIsNan && !globalIsNan` 仍会更新；globalMax 一旦是 NaN 就不再更新，保住首个 NaN。输出侧 globalIdx 已是真实索引，不需要改。

**否决过的替代路线。** NaN 预处理成 +inf 再归约（Compare(EQ, x, x) 生成 mask 加 Select）：Select 标量模式要预留 8K UB 临时空间且签名不带 sharedTmpBuffer，UB 预算不可控，且 NaN 与 +inf 共存时首个 +inf 可能抢先，语义错。两阶段 ReduceMax（构造索引数组再归约一次）：复杂度高，收益只在 NaN 密集的热路径，而 NaN 输入本身罕见。

## 验证与边界

- 修复后 NaN 用例 bitwise-equal 通过（输出 333），同套件其余 same、inf、普通值用例保持通过，UT 回归无失败。
- dst[1] 位模式为 0xFFFFFFFF 是经输出值反推的机制结论（4294967296 恰为 float(0xFFFFFFFF) 舍入再 Cast 的值），未对 dst[1] 做逐位打印的直接验证；复现时可先逐位确认。该行为只在 DAV_3510、CANN 9.1.0 实测，其他架构按同族指令推断，未验证。
- 标量扫描在输入大面积 NaN 时每个 chunk 都会扫满，开销线性放大，未做性能评估。
- 输出出现 4294967296 这类"哨兵值舍入"特征时，优先怀疑某个 uint32 通道被 0xFFFFFFFF 污染；这里 Cast 链本身正确，问题在喂进来的值。
- "ReduceMax 会忽略 NaN、返回最大有限值"的假设与实测矛盾：NaN 传进了 max，丢在合并比较上。

## 来源与关联

- 来源：argmax_nan_calindex_invalid_index.md（`ops/ascendc/runbooks/precision/`），支持两缺陷判别链、IsNanFp32 位判、标量扫描配方与被否决的替代路线。
- 浮点比较与三目选择里 NaN 方向的一般规则见 [NaN 在 max、min 与保护分支里的传播](../../precision/special-values/nan-propagation-max-min.md)；带索引归约的 RegBase 写法见 [950 RegBase 的 datablock 归约与带索引的 ReduceMax](../../implementation/compute/regbase-datablock-reduce-calindex.md)；2^32 舍入链涉及的 Cast 舍入模式见 [Cast 的舍入模式与半值处理](../../precision/conversion-and-rounding/cast-rounding-rint-round.md)。
