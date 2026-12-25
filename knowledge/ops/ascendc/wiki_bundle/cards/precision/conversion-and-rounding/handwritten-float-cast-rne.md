---
title: 手写 fp32 到 fp16/bf16 位级转换：错误指纹判别与 RNE 写法
summary: half、bfloat16_t 无标量转换运算符时手写位级转换，错法各有指纹：约半数编码偏 1 ulp 是把截断 LSB 当进位；可精确表示值全部翻倍是正规数路径误加隐含位；mare 稳定 0.373 是次正规阈值漏 exp102；MARE 恒约 0.5 是读方向基指数错；bf16 是 fp32 高 16 位 RNE，取低 16 位则 MERE 约 0.15。全编码探针定位最可靠。
use_when:
  - 黑盒精度失败 mare 稳定在 0.373 或 0.5 附近，且跨运行逐位不变
  - 手写 FloatToHalf 或 FloatToBf16 后，可精确表示的值 0.5、1、0.25 往返翻倍
  - 用例失败约一半编码偏 1 ulp，期望 0.004001617 实际 0.004005432
  - fp16 最小编码 0x0001 往返变成 16.0 这类 2 的幂垃圾值
platforms: [950]
exec_model: []
scope: [kernel, host]
tags: [domain/precision, domain/compute-vector, symptom/precision-mismatch, symptom/test-false-pass, mechanism/rounding-mode, mechanism/type-punning, technique/bit-exact-compare, api/FloatToHalf, api/astype]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/handwritten_float_cast_rne_roundbit_bias.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/floattohalf_subnormal_threshold_exp102.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/bf16_host_conversion_low_16bits.md
---

# 手写 fp32 到 fp16/bf16 位级转换：错误指纹判别与 RNE 写法

## 适用条件

- 因 half、bfloat16_t 不支持标量 static_cast 而手写位级转换的 kernel，或 host 侧、UT 里复刻转换逻辑的场景。使用 AscendC::Cast 向量 API 或硬件转换指令的路径不适用，其舍入语义由 API 保证。
- 实测在 Ascend 950（Ascend950PR）上，CANN 9.1.0 与 9.2.0 各有闭环；读方向的位型对照在宿主机 x86_64 上按 IEEE 754 事实复现，平台无关。golden 口径为 numpy astype（round-to-nearest-even）。
- 只覆盖 RNE 语义与 fp16 的次正规区间；bf16 指数域与 fp32 相同，没有次正规边界问题；其他舍入模式（RTZ 等）的边界要重新推导。

## 要点

**先按指纹定性，再改代码。**

| 失败指纹 | 根因 |
| --- | --- |
| 约一半编码偏 1 ulp（期望 0.004001617、实际 0.004005432，diff 约 0.00095） | 进位位取了截断尾数的 LSB，丢弃位信息没参与判断 |
| 可精确表示值全部翻倍（0.5 到 1、1 到 2、0.25 到 0.5） | 正规数路径误加隐含位（mantissa 或 0x800000 后再移位） |
| 最小次正规 0x0001 往返变成 16.0 这类 2 的幂 | 次正规移位公式写成 113−exp，应为 126−exp |
| mare 稳定 0.373451828956604，跨运行逐位不变 | 次正规阈值写成 exp>=103，漏掉 [2^-25, 2^-24) |
| MARE 恒约 0.499，往返值减半（0x0060 变 0x0030） | 读方向非规格化基指数写成 127-15-e，应为 127-14-e |
| MERE 约 0.15，数值近乎随机（host 造数） | BF16 取了 fp32 位型的低 16 位，应为高 16 位 |

mare 稳定等于某个特征比值、且跨运行逐位不变，是确定性舍入边界分歧的指纹；失败位置随数据漂移则优先怀疑编码角落（次正规区间），而不是同步或缓存。

**fp32 到 fp16 的正确分支。** 正规数路径不加隐含位，23 位 fraction 直接右移 13 位；次正规路径才补隐含位并按 126−exp 移位：

```cpp
} else if (exp >= 102) {                  // 次正规：fp32 biased exponent 102..112
    int shift = static_cast<int>(126 - exp);
    uint32_t m = mant | 0x800000u;        // 仅次正规路径补隐含位
    uint32_t tm = m >> shift;
    uint32_t dropped = m & ((1u << shift) - 1u);
    uint32_t halfway = 1u << (shift - 1);
    if (dropped > halfway || (dropped == halfway && (tm & 1u))) { tm++; }
    h = static_cast<uint16_t>((sign << 15) | tm);   // tm 进位到 0x400 自然落成最小正规
}
// 正规数路径（exp >= 113）：
//   tm = mant >> 13; dropped = mant & 0x1FFF; halfway = 0x1000;
//   dropped > halfway 或 (相等且 tm 奇) 才 tm++；tm 超 0x3FF 时 tm=0、he++；he>=31 输出 Inf
```

阈值 102 的依据：exp=102 对应值域 [2^-25, 2^-24)，numpy 把该区间舍入到最小次正规 2^-24，恰等于 2^-25 的 halfway 值按 round-to-even 落 0；阈值写 103 会把整个区间 flush 成 0，mare 恰为 2^-24/(2^-24+1e-7) 约 0.373。次正规区间共 2048 个编码（含符号），全枚举探针零死角、失败输出直接给出出错编码；随机数据几乎命中不了 0x0001 这类角落，受控复现通过不代表正确。

**fp32 到 bf16：高 16 位加 RNE 偏置。**

```cpp
uint32_t u;  __builtin_memcpy(&u, &f, sizeof(u));
uint32_t lsb     = (u >> 16) & 1u;    // bf16 尾数最低位
uint32_t dropped = u & 0xFFFFu;       // 丢弃的低 16 位
uint32_t halfway = 0x8000u;           // 1 << 15
uint32_t bias = lsb ? halfway : (halfway - 1u);   // tie 时进到偶数
uint16_t h = static_cast<uint16_t>((u + bias) >> 16);
```

偏置方向核验：tie 且 lsb 偶时 0x8000+0x7FFF=0xFFFF 无进位，保持偶数；tie 且 lsb 奇时 0x8000+0x8000=0x10000 进位到偶；丢弃位 0x8001 且 lsb 偶时 0x8001+0x7FFF=0x10000 进位。反向写法（lsb 偶时用 0x8000）会把 tie 进位到奇数。host 侧造 BF16 输入同理：bf16 是 rounded 的高 16 位（`rounded >> 16`），memcpy 取低 16 位喂进去的输入整体错误，MERE 约 0.149，数值近乎随机。

**读方向 fp16 到 fp32。** fp16 非规格化基数是 2^-14（偏置 15 是指数域偏置，不是非规格化基数），规格化后指数为 127-14-e；写成 127-15-e 会使结果减半，往返时 0x0060 变 0x0030，MARE 恒约 0.499。10 万随机位型往返探针（跳过 inf 与 nan）修复前 bad=3146/96889、修复后 0；失败集中在 exp==0 位型（h 高 6 位为 0x000 到 0x03F）。

**golden 也要先核对。** 自建 host golden 若与 kernel 犯同样的次正规错误，两边一致地错，比对假阴性。写完位级转换先与 numpy astype(bfloat16) 对拍，再用 numpy 探针固定三个锚点：最小正规数、最小次正规数、halfway 值的 round-to-even 行为；顺带确认 numpy 不 FTZ（2^-127 乘 4 保留为 2^-125）。

## 验证与边界

- 实测（Ascend950PR）：normal 区间 roundBit 修复后 4 个 fp16 用例（含 -65504 边界值）转 PASS，正向 388 升到 392/399；次正规阈值修复后 mare 从 0.373 归零、全量 399/399；移位公式修复后全编码探针 2050 个编码 0 失配；读方向修复后 10 万位型探针 bad 归零；host 造数修复后 BF16 用例通过。
- 溢出上界（[65504, 65520) 舍到 65504、65520 及以上舍到 Inf）按 RNE 推导核对过，未单独构造探针实测；NaN 载荷语义未验证。
- 结论限 RNE 语义；golden 用截断或其他舍入时边界与阈值要重推导。host 模拟若采用 CAST_ROUND 等与 numpy 不同的舍入，在精确中点上与 golden 不同，逐位断言时注意。
- bf16 无次正规区间，本卡次正规结论只适用 fp16；bf16 的移位常数需按位宽重推导。浮点值恰为 2^-25（halfway）时 round-to-even 落 0，与 numpy 一致；业务若期望"恰好一半也进位"，属 golden 定义问题。

## 来源与关联

- 来源：handwritten_float_cast_rne_roundbit_bias.md、floattohalf_subnormal_threshold_exp102.md、bf16_host_conversion_low_16bits.md（均在 ops/ascendc/runbooks/precision/），分别支持 RNE 进位与偏置方向、次正规阈值与移位公式及三组独立复现、host 造数取位方向。
- Cast 指令的 RoundMode 方向语义见 [Cast 舍入模式按方向选：缩精度 CAST_RINT，扩精度 CAST_NONE，fp32 转 int32 会饱和](cast-rounding-rint-round.md)。
- 半精度计算链的升精度与回退全貌见 [半精度算子的升精度、计算、回退链；哪些向量 API 不支持 bf16](low-prec-chain-fp32.md)。
