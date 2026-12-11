---
type: "Runbook"
title: "f32→bf16 位级 RNE 链与 Maxs(-2) 护栏"
description: "dav-m200 无 bf16 Cast，用 int16 位级 RNE 进位链 + Maxs(-2) 下溢护栏 + Gather 解交织实现 f32→bf16，含 NaN 符号。"
tags: [task.implementation, topic.compute.elementwise.type_conversion, topic.precision]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T03:06:41Z'
platforms: [310p]
---
# f32→bf16 位级 RNE 链与 Maxs(-2) 护栏
## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上，SlaFwd 的 bf16 输出路径原本是：kernel 内 Veltkamp 舍入到 f16 → host `.to(dt)`（f16→bf16）→ 发生两次舍入；同时 host 侧还有一次整张量的 f16→bf16 AI_CPU cast（入口画像 case16 的 AI_CPU cast 约占 20.6%）。目标是让 `sla_fuse` 在 UB 内直接产出 bf16 位型，去掉 host cast 和双舍入。

难点：dav-m200 没有 bf16 类型的硬件 Cast，也没有向量 ShiftLeft/ShiftRight；必须用 int16 位级运算复刻 torch 的 bf16 RNE（round-to-nearest-even），并保持特殊值语义（按 bf16 指数全 1 处理 inf/NaN 与符号、次正规/±0；注意 `|x|≥65520→±inf` 是旧 fp16 中间转换路径的溢出阈值，不适用于本卡的 fp32→bf16 直转——65536 在 bf16 中精确表为 `0x4780`，不是 inf）。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel）。
- API 路径：`LocalTensor::ReinterpretCast<int16_t>`、`Gather`（byte-offset 表）、`And/Sub/Muls/Maxs/Mins/Add/Mul`（int16 向量）、`Duplicate`、`CopyOut`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：platform_wide（dav-m200 的 bf16 收窄位级适配）。
- 路线优先级：recommended_fastpath（超大 bf16 输出例的成本边界见性能影响）。
- 不适用/未验证：其它 SoC 的 bf16 Cast 支持未验证（推断可迁移）；非 bf16 dtype 不适用。
- 版本边界（batch3）：本卡主线与新增幂网格实现均为 CANN 9.0.0；9.1.0 的 int16 位级 RNE 链是另一套实现，见 [int16 位级 RNE 链下溢回绕卡](int16_rne_chain_underflow_false_carry.md)。

## 根因

f32→bf16 的语义是「保留高 16 位并做 RNE」。dav-m200 没有该 Cast，只能用整数位运算实现：

1. 取 f32 的高半字 `h = bits[31:16]` 与低半字 `l = bits[15:0]`；
2. RNE 判定：低半字 > 0x8000 进位；低半字 == 0x8000 时看 h 的最低位（偶数不进位）；
3. 对 NaN/Inf 特殊处理：`h` 的指数全 1 时保持/规范化 NaN 符号；
4. 下溢护栏：`Maxs(-2)` 防止指数下溢后的错误进位（L4#20 fav2 的配方）；
5. 用 `Gather` 把交错的 int16 高/低半字解交织成连续的 bf16 payload，再 `CopyOut`。

关键算式（RNE 进位）：设 `l` 为低 16 位无符号值，`lsb = h & 1`。
- `l > 0x8000` → 进位 1；
- `l == 0x8000` → 进位 = `lsb`（偶数不进位）；
- `l < 0x8000` → 进位 0。
实现里用 `t1 = l + 0x8000`（在 int16 域即 `l - 0x8000` 的补码）与 `Maxs(-2)` 护栏、`inc = clamp(t1 - 1 + lsb, ...)` 实现等价逻辑。

## 解决配方

用 int16 位级 RNE 进位链 + `Maxs(-2)` 护栏 + Gather 解交织实现 f32→bf16；`sla_fuse` 的 bf16 分支直出。

## 完整代码

`Bf16Narrower` 类（128 lane 一步，输出直接写进 `hOut`）：

```cpp
constexpr int32_t kRneChunk = 128;

/* f32 -> bf16 (torch RNE), 128 lanes per step, output written straight into hOut. */
class Bf16Narrower {
public:
    __aicore__ inline void Init(TPipe *pipe)
    {
        pipe->InitBuffer(bL_, kRneChunk * sizeof(int16_t));
        pipe->InitBuffer(bTmp_, 16 * kRneChunk * sizeof(int16_t));
        pipe->InitBuffer(bConst_, 3 * kRneChunk * sizeof(int16_t));
        pipe->InitBuffer(bOnes_, kRneChunk * sizeof(int16_t));
        pipe->InitBuffer(bOff_, 2 * kRneChunk * sizeof(uint32_t));
        l_ = bL_.Get<int16_t>();
        tmp_ = bTmp_.Get<int16_t>();
        const16_ = bConst_.Get<int16_t>();
        ones_ = bOnes_.Get<int16_t>();
        LocalTensor<int32_t> all = bOff_.Get<int32_t>();
        LocalTensor<int32_t> hi = all;
        LocalTensor<int32_t> lo = all[kRneChunk];
        CreateVecIndex(hi, static_cast<int32_t>(0), static_cast<uint32_t>(kRneChunk));
        Muls(hi, hi, static_cast<int32_t>(4), kRneChunk);   // 4i   = low half-word
        Adds(lo, hi, static_cast<int32_t>(2), kRneChunk);   // 4i+2 = high half-word
        offH_ = lo.ReinterpretCast<uint32_t>();
        offL_ = hi.ReinterpretCast<uint32_t>();
        c7F80_ = const16_;
        c007F_ = const16_[kRneChunk];
        c8000_ = const16_[2 * kRneChunk];
        Duplicate(ones_, static_cast<int16_t>(1), kRneChunk);
        Duplicate(c7F80_, static_cast<int16_t>(0x7F80), kRneChunk);
        Duplicate(c007F_, static_cast<int16_t>(0x007F), kRneChunk);
        Duplicate(c8000_, static_cast<int16_t>(0x8000), kRneChunk);
        PipeBarrier<PIPE_V>();
    }

    /* Convert `lanes` (a multiple of 16, <= 128) f32 elements starting at element `off`
     * of f32t; the rounded bf16 payloads are packed into hOut[0, lanes).  The caller must
     * zero-pad the f32 tile to a 128-lane boundary (the gather reads whole chunks). */
    __aicore__ inline void Run(const LocalTensor<float> &f32t, int32_t off, int32_t lanes,
                               const LocalTensor<int16_t> &hOut)
    {
        LocalTensor<int16_t> src16 = f32t.ReinterpretCast<int16_t>();
        const uint32_t base = static_cast<uint32_t>(off) * sizeof(float);
        const uint32_t uc = static_cast<uint32_t>(kRneChunk);
        Gather(hOut, src16, offH_, base, uc);
        Gather(l_, src16, offL_, base, uc);
        PipeBarrier<PIPE_V>();
        {
            LocalTensor<int16_t> exp = tmp_[4 * kRneChunk];
            LocalTensor<int16_t> dd = tmp_[5 * kRneChunk];
            LocalTensor<int16_t> nd = tmp_[6 * kRneChunk];
            LocalTensor<int16_t> mz = tmp_[7 * kRneChunk];
            LocalTensor<int16_t> mh = tmp_[8 * kRneChunk];
            LocalTensor<int16_t> lz = tmp_[9 * kRneChunk];
            LocalTensor<int16_t> eq = tmp_[10 * kRneChunk];
            LocalTensor<int16_t> hm = tmp_[11 * kRneChunk];
            LocalTensor<int16_t> nm = tmp_[12 * kRneChunk];
            LocalTensor<int16_t> can = tmp_[13 * kRneChunk];
            LocalTensor<int16_t> del = tmp_[14 * kRneChunk];
            And(exp, hOut, c7F80_, uc);
            Sub(dd, exp, c7F80_, uc);
            Muls(nd, dd, static_cast<int16_t>(-1), uc);
            Maxs(mz, dd, static_cast<int16_t>(0), uc);
            Maxs(nd, nd, static_cast<int16_t>(0), uc);
            Add(mz, mz, nd, uc);
            Mins(mz, mz, static_cast<int16_t>(1), uc);
            Muls(mz, mz, static_cast<int16_t>(-1), uc);
            Adds(eq, mz, static_cast<int16_t>(1), uc);
            And(mh, hOut, c007F_, uc);
            Maxs(lz, l_, static_cast<int16_t>(0), uc);
            Muls(nd, l_, static_cast<int16_t>(-1), uc);
            Maxs(nd, nd, static_cast<int16_t>(0), uc);
            Add(lz, lz, nd, uc);
            Add(mh, mh, lz, uc);
            Mins(hm, mh, static_cast<int16_t>(1), uc);
            Mul(nm, eq, hm, uc);
            And(can, hOut, c8000_, uc);
            Adds(can, can, static_cast<int16_t>(0x7FC0), uc);
            Sub(del, can, hOut, uc);
            Mul(del, del, nm, uc);
            Add(hOut, hOut, del, uc);
            Mul(del, l_, nm, uc);
            Sub(l_, l_, del, uc);
            PipeBarrier<PIPE_V>();
        }
        {
            LocalTensor<int16_t> lsb = tmp_;
            LocalTensor<int16_t> t1 = tmp_[kRneChunk];
            LocalTensor<int16_t> t3 = tmp_[2 * kRneChunk];
            LocalTensor<int16_t> inc = tmp_[3 * kRneChunk];
            And(lsb, hOut, ones_, uc);
            Adds(t1, l_, static_cast<int16_t>(0x8000), uc);
            Maxs(t1, t1, static_cast<int16_t>(-2), uc);
            Sub(t3, lsb, ones_, uc);
            Add(t3, t1, t3, uc);
            Maxs(inc, t3, static_cast<int16_t>(-1), uc);
            Mins(inc, inc, static_cast<int16_t>(1), uc);
            Adds(inc, inc, static_cast<int16_t>(1), uc);
            Mins(inc, inc, static_cast<int16_t>(1), uc);
            Add(hOut, hOut, inc, uc);
            PipeBarrier<PIPE_V>();
        }
    }

private:
    TBuf<TPosition::VECCALC> bL_, bTmp_, bConst_, bOnes_, bOff_;
    LocalTensor<int16_t> l_, tmp_, const16_, ones_, c7F80_, c007F_, c8000_;
    LocalTensor<uint32_t> offH_, offL_;
};
```

`sla_fuse` 的 bf16 直出分支（fp16 分支保留硬件 Cast）：

```cpp
            CopyIn2D(a, gS, (g * osRows + r0) * D, rt, D, 0);
            CopyIn2D(b, gL, (g * rows + r0) * D, rt, D, 0);
            PipeBarrier<PIPE_ALL>();
            Add(a, a, b, rt * D);
            if (dtypeMode != 0) {
                const int32_t n = rt * D;
                const int32_t pad = (n + kRneChunk - 1) / kRneChunk * kRneChunk;
                if (pad > n) {
                    Duplicate(a16[2 * n], static_cast<int16_t>(0), 2 * (pad - n));
                    PipeBarrier<PIPE_V>();
                }
                for (int32_t off = 0; off < n; off += kRneChunk) {
                    const int32_t lanes = (n - off > kRneChunk) ? kRneChunk : (n - off);
                    nar.Run(a, off, lanes, o16[off]);
                }
                PipeBarrier<PIPE_ALL>();
                CopyOut(gD16, o16, (g * rows + r0) * D, n);
            } else {
                Cast(h, a, RoundMode::CAST_NONE, rt * D);
                PipeBarrier<PIPE_ALL>();
                CopyOut(gO, h, (g * rows + r0) * D, rt * D);
            }
            PipeBarrier<PIPE_ALL>();
```

host 侧输出直接分配 bf16，去掉 `.to(dt)`：

```cpp
    const auto outopt = (dtypeMode != 0) ? q.options().dtype(at::kBFloat16) : hopt;
    auto out = at::empty({groups * L * D}, outopt);
    LaunchFuse(os, ol, out, groups, qRows, L, D, dtypeMode);
    keep(out);
    return out.view({B, H, L, D});
```

## 设计决策

- 用 int16 lane 的进位链而不是 Veltkamp（`x*65537` 的 fp32 链）：Veltkamp 对 inf/NaN 会算出 NaN（`inf*65537 - inf = NaN`），无法满足特殊值逐位一致；int16 链能显式处理指数全 1 与 NaN 符号。
- 先 `Gather` 出高/低半字再运算，最后 `Gather` 解交织：避免在 f32 视图上做位运算时的类型/对齐问题。
- 每 128 lane 一步，调用方把 f32 tile 补零到 128 边界：保证 `Gather` 整块读取不越界。
- 被放弃的做法：旧路径 Veltkamp → f16 → host cast，存在两次舍入且需要整张量 host 往返。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV，UB 256KB（预留 248KB）。
- 相关文件：`op_kernel/sla_kernels.cpp`（`Bf16Narrower`、`sla_bf16_cvt` mode 2、`sla_fuse`）、`op_host/sla_host.cpp`（输出 bf16 分配）。
- 复现/验证脚本：`perf/101_SlaFwd/opt_iter_02/probe_bf16_cast.py`（mode 2）。

## 预防

- 在 dav-m200 上先查 Cast 支持矩阵：`int32←int16` 不支持、向量 Shift 不支持、bf16 Cast 不支持；位级链只能用 int16/int32 的算术/逻辑指令。
- 对 NaN 必须同时校验「是否 NaN」与「符号位」；`|x|≥65520→±inf` 只适用于旧的 fp16 中间转换路径，fp32→bf16 直转不要用该阈值（65536→`0x4780`；只有接近 bf16 最大有限值的溢出中点才→inf，由 bf16 指数全 1 分支处理）。
- 收窄前先确认目标 tile 已补零到 128 lane 边界。
- 用 `probe` 对特殊值 + 随机原始位型逐位对比，`TOTAL_BAD=0` 才接入。

## 验证信号

- 位级探针 mode 2 在特殊值（inf/-inf/NaN/-NaN/±0/次正规/65504/65280/65520/65536/±1e38/±3.4e38/±1e-40）与 2×65536 随机原始 f32 位型上 `TOTAL_BAD=0`（含 NaN 符号与载荷）；其中 x=65536 的参考位型为 `0x4780`，内核实际输出同为 `0x4780`（与 device torch bf16 逐位一致），说明 TOTAL_BAD=0 走的是直接 bf16 路径而非 fp16 溢出分支（来源平台：310p；证据等级：tool_observed）。
- R2 全量精度 50/50；bf16 例 MERE 5.9e-7…1.2e-5（来源平台：310p；证据等级：tool_observed）。
- R2 profiler：case16 的 `sla_fuse` 占 22.7%、`sla_bf16_cvt` 占 12.3%，均为 AI_CORE；kernel 列表不再出现 bf16 AI_CPU cast 行（来源平台：310p；证据等级：tool_observed）。

增量（CANN 9.0.0 e-7 幂网格实现）：
- 9.0.0 幂网格 helper 独立 probe：`as bf16: frac equal 1.0`，`rel: max 5.779844514108845e-07`（输入 512 个跨数量级随机值，与 `x.bfloat16().float()` 比较）（来源平台：310p；证据等级：tool_observed）。
- 9.0.0 幂网格 bf16 精度 case（`50_HaloAttention` 大 bf16 例）：`matched_ratio 0.9975699315499226`、`MERE 3.3880682894960046e-4`、`max_abs_diff 0.015625`、`max_error_cap_violation_count 0`，通过（来源平台：310p；证据等级：tool_observed）。
- 9.0.0 幂网格 `e-8 -> e-7` 之前，同一 probe 的 bf16 值相等比例只有约 25%，且最大差为 1 个 bf16 ulp；修正后 100%（来源平台：310p；证据等级：tool_observed）。

## 性能影响

- 同一算子内部对比（R2 vs R1，固定 13 例、device 1，来源平台 310p）：小/中 bf16 例改善（case1 −3.2%、case2 −7.6%、case46 −33%）。
- 大 bf16 输出例略退化：case12 +0.7%、case16 +3.9%、case24 +3.1%、case40 +1.2%（相对 R1 路线，来源平台 310p）。原因是收窄链每 128 lane 约 35 条 V 指令 + 2 次 Gather，超大批量输出的成本与 AI_CPU cast 相当；收益集中在 cast 固定税占比高的小/中例。
- 若按本卡路线在大输出例上不划算，可保留 host AI_CPU cast 作为 safety_fallback（必须成对比较 asc，不得只看小例）。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的 Cast/向量指令支持未验证，推断可迁移。
- 128 lane 对齐要求：`lanes` 必须是 16 的倍数、f32 tile 需补零到 128 边界。
- 未验证场景：非有限输入之外的 torch 特殊语义（如 signaling NaN payload 规范化）——本 trace 已验证 NaN 符号与载荷逐位一致。
- 幂网格实现只覆盖有限值；`x=0` 用 `Maxs(a, 1e-30)` 保护，`ln(0)` 不会出现，但 0 会被舍入为 0。Inf/NaN 未验证；若上游可能产生 Inf/NaN，需要额外的 `Compare/Select` 分支。
- 幂网格实现适用于 fp32 输入且需要 bf16 RNE 的场景；fp16 舍入直接用 `Cast(half)` 往返即可，不需要本配方。
- 9.0.0 的 API 可用性结论（And 仅 int16/uint16、Add/Adds 无 uint32、Shift 为 NOT_SUPPORT）不外推到 9.1.0；9.1.0 的位级 RNE 链见 `int16_rne_chain_underflow_false_carry.md`。
- 未决项：无。

## 增量（CANN 9.0.0 备选实现）：无 uint32 位运算时的 e-7 幂网格浮点舍入

### 现象

在 `50_HaloAttention` 的 bf16 路径里，golden 在 fp16/bf16 分支会把 score 矩阵按 bf16 舍入后再做 softmax；自研 kernel 需要在 UB 内把 fp32 值原地舍入到 bf16 网格（RNE，保留 7 个显式尾数位）。第一版按常见做法用 uint32 位技巧：

```cpp
// 期望：t = (bits + 0x7FFF + ((bits >> 16) & 1)) >> 16 << 16
And(...);        // uint32
Adds(...);       // uint32
ShiftRight(...); // uint32
```

构建直接失败：

```text
/usr/local/Ascend/cann-9.0.0/aarch64-linux/asc/impl/basic_api/dav_m200/kernel_operator_vec_binary_impl.h:282:5:
  error: static assertion failed due to requirement 'SupportType<unsigned int, short, unsigned short>()':
  Failed to check dtype in And, current api support dtype combination is src and dst both: int16_t / uint16_t.
/usr/local/Ascend/cann-9.0.0/aarch64-linux/asc/impl/basic_api/dav_m200/kernel_operator_vec_binary_scalar_impl.h:32:5:
  error: static assertion failed due to requirement 'SupportType<unsigned int, half, float, short, int>()':
  Failed to check dtype in Adds, current api support dtype combination is src and dst both: half / float / int16_t / int32_t.
/usr/local/Ascend/cann-9.0.0/aarch64-linux/asc/impl/basic_api/dav_m200/kernel_operator_vec_binary_impl.h:33:5:
  error: static assertion failed due to requirement 'SupportType<unsigned int, half, float, short, int>()':
  Failed to check dtype in Add, current api support dtype combination is src and dst both: half / float / int16_t / int32_t.
```

改用 int32 做位运算也不行：CANN 9.0.0 的 dav-m200 `ShiftLeft/ShiftRight` 是 NOT_SUPPORT 桩，32 位 And 也没有。

### 根因

两个叠加问题：

1. **位技巧不可用（CANN 9.0.0 的 dav-m200 basic_api）**：`And` 的 `SupportType` 只接受 `int16_t / uint16_t`；`Add/Adds` 只接受 `half / float / int16_t / int32_t`，没有 uint32；`ShiftLeft/ShiftRight` 在 m200 是 NOT_SUPPORT 桩。经典“读 float 的 bit pattern、加 0x7FFF 做 RNE、再截断低 16 位”的 bf16 舍入无法照搬。
2. **幂网格的指数要取 e-7 而不是 e-8**：bf16 有 1 个隐式位 + 7 个显式尾数位，binade `[2^e, 2^(e+1))` 内的量化网格是 `2^(e-7)`。第一版用 `e-8`（多保留 1 位）时，实测 `y.bfloat16() == ref.bfloat16()` 只有约 25% 相等，且差值恒为 1 个 bf16 ulp（例如 x=1.9646866：mine=1.9648438，ref=1.9609375，差 0.0039 = bf16 在 2.0 附近的 1 ulp）。改成 `e-7` 后 bf16 值 100% 相等。

### 解决配方

最终实现（节选自 `50_HaloAttention/op_kernel/halo_attention.cpp`，`BF_CHUNK` 为分块大小）：

```cpp
// FP32 -> BF16 -> FP32 (round-to-nearest-even at an 8-bit mantissa).
// dav-m200 has no 32-bit shift/and vector ops (ShiftLeft/ShiftRight are
// NOT_SUPPORT stubs), so the classic bit trick is unavailable.  We round on an
// exact power-of-two grid instead:
//   e = floor(log2|x|)  ->  grid g = 2^(e-7)  ->  round(|x|/g) * g
// (bf16 has 7 explicit mantissa bits; e-8 is one bit too fine and lands 1 ulp off.)
__aicore__ inline void RoundBf16Chunked(const LocalTensor<float> &x,
                                        const LocalTensor<float> &a, const LocalTensor<float> &t1,
                                        const LocalTensor<float> &t2, const LocalTensor<float> &s,
                                        const LocalTensor<float> &q, const LocalTensor<float> &neg,
                                        const LocalTensor<int32_t> &i1, const LocalTensor<int32_t> &i2,
                                        const LocalTensor<uint8_t> &mask, int32_t n)
{
    for (int32_t off = 0; off < n; off += BF_CHUNK) {
        const int32_t m = (n - off < BF_CHUNK) ? (n - off) : BF_CHUNK;
        LocalTensor<float> xc = x[off];
        Abs(a, xc, m);
        Maxs(a, a, 1.0e-30f, m);                        // guard log(0)
        Ln(t1, a, m);
        Muls(t1, t1, 1.4426950408889634f, m);           // log2
        Cast(i1, t1, RoundMode::CAST_FLOOR, m);         // e = floor(log2|x|)
        Cast(t2, i1, RoundMode::CAST_NONE, m);          // e as float
        Adds(t2, t2, -7.0f, m);                         // e - 7 (bf16: 7 explicit mantissa bits)
        Muls(t1, t2, 0.6931471805599453f, m);           // (e-7) * ln2
        Exp(s, t1, m);                                  // g = 2^(e-7)
        Div(q, a, s, m);                                // in [128, 512)
        Cast(i2, q, RoundMode::CAST_RINT, m);           // nearest integer count of g
        Cast(q, i2, RoundMode::CAST_NONE, m);
        Mul(a, q, s, m);                                // rounded magnitude
        CompareScalar(mask, xc, 0.0f, CMPMODE::LT, m);
        Muls(neg, a, -1.0f, m);
        Select(xc, mask, neg, a, SELMODE::VSEL_TENSOR_TENSOR_MODE, m);
    }
}
```

关键点：

- 用 `Abs + Ln + Muls(log2e)` 求指数，`CAST_FLOOR` 取整，再 `Exp((e-7)*ln2)` 得到精确的 2 的幂网格；
- 用 `Div + CAST_RINT + Mul` 做最近偶数舍入；
- 用 `CompareScalar(x < 0) + Select` 恢复符号（避免另一次 bit 操作）；
- 分块 `BF_CHUNK` 限制 UB 缓冲，且每块独立，不跨块依赖。

### 设计决策

- 选择浮点幂网格而不是“fp32→fp16→bf16 双重舍入”：双重舍入在 fp32 恰好落在两个 bf16 中点附近时会产生不同的 RNE 结果；幂网格直接在 bf16 网格上取整，语义与 Python `torch.Tensor.bfloat16()` 一致。
- 选择 `CAST_FLOOR` 求 e 而不是 `CAST_RINT(v-0.5)`：floor 的语义直接，避免负数/边界上的歧义（这里先取了 Abs，输入非负）。
- 选择 `CompareScalar + Select` 而不是 `Sign`/乘法：m200 的 Select 已在这些算子中反复使用，行为可验证；`Sign` 对 0/次正规数的行为未在 trace 中验证。

### 预防

- 在 m200 上写任何“按 bit 操作 float”的代码前，先查 `basic_api/impl/basic_api/dav_m200` 的 `SupportType`：`And` 只有 int16/uint16，`Add/Adds` 没有 uint32，`Shift` 是 NOT_SUPPORT。
- bf16 舍入的网格指数固定为 `e-7`；写完先用“`y.bfloat16() == ref.bfloat16()` 的比例”验证，而不是只比浮点 `==`（浮点可能差 1e-8 但 bf16 值相同）。
- 对比 bf16 舍入时，测试输入要覆盖多个 binade 和负值；只测 0 附近或单一数量级会漏掉 e-7/e-8 这类 off-by-one-bit。

### 版本边界：9.0.0 与 9.1.0 两套实现按版本并列

CANN 9.0.0 的 dav-m200 上存在两条可用的 bf16 收窄实现，**按版本/实现选择，不得互套**：

| 版本 / 实现 | 做法 | 边界 |
|---|---|---|
| CANN 9.0.0，int16 位级链（本卡主线） | int16 `And/Adds/Sub/Mul/Maxs` + Gather 解交织 + `Maxs(-2)` 下溢护栏 | 依赖 int16 域补码与 `Maxs` 护栏；f32 低半字 `L==0` 时的下溢必须由 `Maxs(-2)` 处理 |
| CANN 9.0.0，e-7 幂网格浮点舍入（本节） | `Ln→CAST_FLOOR→Exp` 构造 `2^(e-7)` 网格，`Div+CAST_RINT+Mul` 做 RNE | 仅覆盖有限值；e-8 会差 1 ulp；无 uint32 And/Shift |
| CANN 9.1.0，int16 位级 RNE 链 | int16 位级进位链（见下链卡） | 9.1.0 的 API 支持矩阵与 9.0.0 不同，**不要把本节 9.0.0 的 `And`/`Adds`/`Shift` 限制外推到 9.1.0** |

9.1.0 的 int16 位级 RNE 链在 `L==0` 时有下溢回绕（`t1=L+0x8000` 在 int16 回绕，`t3` 误判进位），需要 `Maxs(t1, -2)` 钳底——见 [int16 位级 RNE 链下溢回绕卡](int16_rne_chain_underflow_false_carry.md)。该卡与本节是不同 CANN 版本下的独立实现，不互相替代。

## 坏实践

- 用 Veltkamp `x*65537` 处理 inf/NaN：会把 inf 变成 NaN。
- 在 f32→bf16 后再过一次 f16：双重舍入会破坏与 torch 的位级一致性。
- 逐元素标量循环做收窄：慢且触发形态门。

## 误诊

- 曾认为「既然有 f32→f16 的硬件 Cast，就可以 f32→f16→bf16」；实际这是两次舍入，且中间 f16 会溢出/下溢，与 torch 的 bf16 RNE 不一致。
