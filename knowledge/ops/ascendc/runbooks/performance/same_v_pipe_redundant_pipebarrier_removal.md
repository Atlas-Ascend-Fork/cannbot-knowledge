---
type: "Runbook"
title: "同 V 管依赖链冗余 PipeBarrier 可去除"
description: "V 按发射序执行，Bf16Round 与 rowsum/blockmean 的逐指令/逐行 PipeBarrier<PIPE_V> 属冗余，去除后精度与确定性不变。"
tags: [task.optimization, topic.implementation.synchronization, topic.programming_model]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T02:23:26Z'
platforms: [310p]
---
# 同 V 管依赖链冗余 PipeBarrier 可去除
## 现象

SlaFwd 在 Ascend310P3（dav-m200，CANN 9.0.0）上的基线实现里，很多 V 管算子之间都插了 `PipeBarrier<PIPE_V>()`：

- `Bf16Round`（Veltkamp 舍入）：`Muls` → `PipeBarrier<PIPE_V>` → `Sub` → `PipeBarrier<PIPE_V>` → `Sub` → `PipeBarrier<PIPE_V>`；
- `sla_rowsum` 的 Kahan 补偿链：每行 5 条指令（`Sub/Add/Sub/Sub/Adds`）之间逐指令 `PipeBarrier<PIPE_V>`，行数可达 5e4；
- `sla_blockmean` 的块均值链：同样逐行/逐指令屏障。

这些 kernel 在小/中例是热点（rowsum 在 case0 占 15.2%、case7 占 11.5%）。屏障把 V 管流水打断，成为长轴行 kernel 的固定开销主源。

反例（同一平台、另一条 310P 轨迹，OptimizedFlashAttention 的 `OfaRope`）：原实现 `SinPoly`（Taylor sin/cos）每个算子后、`DoRow` 行尾都插了 `PipeBarrier<PIPE_ALL>`。按「所有 op 都在 V 管道内、天然有序」删除 `SinPoly` 内全屏障、并把 `DoRow` 行尾全屏障换成更窄的 `Mte3ToV()` 后，出现非确定错行：case6（rope+alibi）`impl-vs-compose maxabs=6.520`、64/32768 元素不同且恰好一整行；同一进程重跑错误行从第 1 行变第 7 行、误差 4.77e-07→0.049。恢复原屏障后 6 个代表 case 各 3 次全部 `maxabs=0.000e+00`。这说明「同 V 管依赖链可删屏障」不能无条件外推到所有 V 管序列。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel）。
- API 路径：`PipeBarrier<PIPE_V>`、同 V 管的 `Muls/Sub/Add/Adds/Div` 依赖链。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：platform_wide（dav-m200 的 V 管发射序语义）。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：跨管依赖（V→MTE3/MTE2、V→S）仍需屏障；其它 SoC 的 V 管是否严格按发射序执行未验证（推断可迁移）。
- 补充反例边界（310P/CANN 9.0.0）：`OfaRope` 的 Taylor sin/cos 序列在删除全部 `PIPE_ALL` 后出现非确定错行；该路径的 load-bearing 屏障未隔离，因此「同 V 管 ⇒ 可删全部屏障」被证伪。该反例只推翻整段删除，不推翻本卡已逐项验证过的 Bf16Round/rowsum/blockmean 删除。

## 根因

V 管在 dav-m200 上按**发射顺序**执行指令；同一 V 管内的 RAW/WAW 依赖由硬件按序保证，不需要显式的 `PipeBarrier<PIPE_V>`。原实现的屏障是「防御性」写法：它确实能保证正确性，但在长行循环里把每条指令都串行化，损失了 V 管的流水重叠。

反例说明「V 管按发射序执行」只保证同一 V 管指令之间的顺序，不自动覆盖：同一缓冲被后续 MTE3 复用、标量读回（`GetValue`）、`CAST_RINT` 这类特殊指令序列等边界。在未逐道验证这些边界前，整段删除 `PIPE_ALL` 不成立。

## 解决配方

删除同 V 管依赖链上的逐指令/逐行 `PipeBarrier<PIPE_V>`，保留跨管与循环末尾的 `PIPE_ALL`。

## 完整代码（before/after）

### 1) Bf16Round

```cpp
// before
__aicore__ inline void Bf16Round(const LocalTensor<float> &x, const LocalTensor<float> &tmp,
                                 int32_t n)
{
    Muls(tmp, x, 65537.0f, n);
    PipeBarrier<PIPE_V>();
    Sub(x, tmp, x, n);
    PipeBarrier<PIPE_V>();
    Sub(x, tmp, x, n);
    PipeBarrier<PIPE_V>();
}

// after
__aicore__ inline void Bf16Round(const LocalTensor<float> &x, const LocalTensor<float> &tmp,
                                 int32_t n)
{
    Muls(tmp, x, 65537.0f, n);
    Sub(x, tmp, x, n);
    Sub(x, tmp, x, n);
}
```

### 2) sla_rowsum 的 Kahan 链

```cpp
// before
for (int64_t r = 0; r < m; ++r) {
    Sub(yv, row[r * D], comp, D);   // y = x - c
    PipeBarrier<PIPE_V>();
    Add(tv, acc, yv, D);            // t = s + y
    PipeBarrier<PIPE_V>();
    Sub(uv, tv, acc, D);            // u = t - s
    PipeBarrier<PIPE_V>();
    Sub(comp, uv, yv, D);           // c = u - y
    PipeBarrier<PIPE_V>();
    Adds(acc, tv, 0.0f, D);         // s = t
    PipeBarrier<PIPE_V>();
}
PipeBarrier<PIPE_ALL>();

// after
// 5 条指令是 V 管内的依赖链，V 按发射顺序执行；逐行 PipeBarrier 是冗余的
// （原实现每行 5 次 PIPE_V 屏障，是长轴行 kernel 的固定开销主源）。
for (int64_t r = 0; r < m; ++r) {
    Sub(yv, row[r * D], comp, D);   // y = x - c
    Add(tv, acc, yv, D);            // t = s + y
    Sub(uv, tv, acc, D);            // u = t - s
    Sub(comp, uv, yv, D);           // c = u - y
    Adds(acc, tv, 0.0f, D);         // s = t
}
PipeBarrier<PIPE_ALL>();
```

`sla_blockmean` 的块均值链按同样方式去掉逐行 `PipeBarrier<PIPE_V>`，保留循环末尾的 `PIPE_ALL`。

### 3) sla_blockmean：逐行 PIPE_V 删除

before:
```cpp
        for (int64_t r = 0; r < cnt; ++r) {
            const LocalTensor<float> rw = row[r * D];
            if (mode != 0) {
                Sub(tmp, rw, mn, D);
                PipeBarrier<PIPE_V>();
                if (dtypeMode != 0) {
                    Bf16Round(tmp, rw, D);   // rw is dead until the next row
                } else {
                    Cast(h, tmp, RoundMode::CAST_NONE, D);
                    PipeBarrier<PIPE_V>();
                    Cast(tmp, h, RoundMode::CAST_NONE, D);
                }
                PipeBarrier<PIPE_V>();
                Add(acc, acc, tmp, D);
            } else {
                Add(acc, acc, rw, D);
            }
            PipeBarrier<PIPE_V>();
        }
        Muls(acc, acc, 1.0f / static_cast<float>(cnt), D);
        PipeBarrier<PIPE_V>();
        if (dtypeMode != 0) {
            Bf16Round(acc, tmp, D);
        }
        Cast(h, acc, RoundMode::CAST_NONE, D);
        PipeBarrier<PIPE_ALL>();
```
after:
```cpp
        // Per-row chain is V-pipe only; V executes in issue order, so the previous
        // per-row PipeBarrier<PIPE_V> calls were pure overhead (same fix as sla_rowsum).
        for (int64_t r = 0; r < cnt; ++r) {
            const LocalTensor<float> rw = row[r * D];
            if (mode != 0) {
                Sub(tmp, rw, mn, D);
                if (dtypeMode != 0) {
                    Bf16Round(tmp, rw, D);   // rw is dead until the next row
                } else {
                    Cast(h, tmp, RoundMode::CAST_NONE, D);
                    Cast(tmp, h, RoundMode::CAST_NONE, D);
                }
                Add(acc, acc, tmp, D);
            } else {
                Add(acc, acc, rw, D);
            }
        }
        Muls(acc, acc, 1.0f / static_cast<float>(cnt), D);
        if (dtypeMode != 0) {
            Bf16Round(acc, tmp, D);
        }
        Cast(h, acc, RoundMode::CAST_NONE, D);
        PipeBarrier<PIPE_ALL>();
```

### 4) 保留的屏障

- 循环末尾的 `PipeBarrier<PIPE_ALL>()`（保证 V 结果对后续 MTE 可见）；
- 任何跨管边界（`CopyIn`/`CopyOut`/`Gather` 之后被其它管线复用的缓冲）仍按跨管线规则加 `PIPE_ALL`。

### 5) 反例（310P/CANN 9.0.0）：OfaRope 整段删除 PIPE_ALL 后非确定错行

尝试 1：删除 `SinPoly`（Taylor sin/cos）内所有全屏障。

```cpp
    __aicore__ inline void SinPoly(const LocalTensor<float> &dst, const LocalTensor<float> &ang, int32_t n)
    {
        // 所有 op 都在 V 管道内且天然有序（与 Horner 链同款依赖），无需逐 op
        // PIPE_ALL；原实现每个 SinPoly ~15 次全屏障是 rope 行的主要热点。
        Adds(redU_, ang, 0.0f, n);                       // copy the input angle
        Muls(tmpU_, redU_, 0.15915494309189535f, n);     // x / (2pi)
        Cast(i32U_, tmpU_, RoundMode::CAST_RINT, n);     // float->float cast is NOT_SUPPORTED on m200
        Cast(tmp2U_, i32U_, RoundMode::CAST_NONE, n);
        // Cody-Waite: 2pi = 6.28125 + 0.0019353071795864769 (the first product is
        // exact for |k| < 4096, so the cancellation error stays ~1e-8)
        Muls(tmpU_, tmp2U_, 6.28125f, n);
        Sub(redU_, redU_, tmpU_, n);
        Muls(tmpU_, tmp2U_, 0.0019353071795864769f, n);
        Sub(redU_, redU_, tmpU_, n);
        Mul(tmpU_, redU_, redU_, n);                     // x^2
        Muls(dst, tmpU_, -8.2206352466243297e-18f, n);   // -1/19!
        Adds(dst, dst, 2.8114572543455208e-15f, n);      // +1/17!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -7.6471637318198164e-13f, n);     // -1/15!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 1.6059043836821613e-10f, n);      // +1/13!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -2.5052108385441719e-8f, n);      // -1/11!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 2.7557319223985891e-6f, n);       // +1/9!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -1.9841269841269841e-4f, n);      // -1/7!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 8.3333333333333333e-3f, n);       // +1/5!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -1.6666666666666666e-1f, n);      // -1/3!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 1.0f, n);
        Mul(dst, dst, redU_, n);
    }
```

尝试 2：`DoRow` 行尾 `PIPE_ALL` 改为 `Mte3ToV()` 并删除中间屏障。

```cpp
        DataCopy(xeU_, xeGM_[row * d2_], dp);
        DataCopy(xoU_, xoGM_[row * d2_], dp);
        Mte2ToV();
        Muls(angU_, frqU_, static_cast<float>(i), d2_);
        SinCos(d2_);
        Mul(tmpU_, xeU_, cosU_, d2_);                    // xe*cos
        Mul(tmp2U_, xoU_, sinU_, d2_);                   // xo*sin
        Sub(tmpU_, tmpU_, tmp2U_, d2_);                  // out_e
        Cast(yhU_, tmpU_, RoundMode::CAST_NONE, d2_);
        VToMte3();
        DataCopyParams dph;
        dph.blockCount = 1;
        dph.blockLen = static_cast<uint16_t>(d2_ * sizeof(half) / 32);
        dph.srcStride = 0;
        dph.dstStride = 0;
        DataCopy(yeGM_[row * d2_], yhU_, dph);
        Mte3ToV();                                       // yhU_ reuse below
        Mul(tmpU_, xoU_, cosU_, d2_);                    // xo*cos
        Mul(tmp2U_, xeU_, sinU_, d2_);                   // xe*sin
        Add(tmpU_, tmpU_, tmp2U_, d2_);                  // out_o
        Cast(yhU_, tmpU_, RoundMode::CAST_NONE, d2_);
        VToMte3();
        DataCopy(yoGM_[row * d2_], yhU_, dph);
        Mte3ToV();                                       // next row's Cast writes yhU_
    }
```

回退：恢复 `SinPoly` 原屏障。

```cpp
    __aicore__ inline void SinPoly(const LocalTensor<float> &dst, const LocalTensor<float> &ang, int32_t n)
    {
        Adds(redU_, ang, 0.0f, n);                       // copy the input angle
        PipeBarrier<PIPE_ALL>();
        Muls(tmpU_, redU_, 0.15915494309189535f, n);     // x / (2pi)
        PipeBarrier<PIPE_ALL>();
        Cast(i32U_, tmpU_, RoundMode::CAST_RINT, n);     // float->float cast is NOT_SUPPORTED on m200
        PipeBarrier<PIPE_ALL>();
        Cast(tmp2U_, i32U_, RoundMode::CAST_NONE, n);
        PipeBarrier<PIPE_ALL>();
        // Cody-Waite: 2pi = 6.28125 + 0.0019353071795864769 (the first product is
        // exact for |k| < 4096, so the cancellation error stays ~1e-8)
        Muls(tmpU_, tmp2U_, 6.28125f, n);
        Sub(redU_, redU_, tmpU_, n);
        PipeBarrier<PIPE_ALL>();
        Muls(tmpU_, tmp2U_, 0.0019353071795864769f, n);
        Sub(redU_, redU_, tmpU_, n);
        PipeBarrier<PIPE_ALL>();
        Mul(tmpU_, redU_, redU_, n);                     // x^2
        PipeBarrier<PIPE_ALL>();
        Muls(dst, tmpU_, -8.2206352466243297e-18f, n);   // -1/19!
        Adds(dst, dst, 2.8114572543455208e-15f, n);      // +1/17!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -7.6471637318198164e-13f, n);     // -1/15!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 1.6059043836821613e-10f, n);      // +1/13!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -2.5052108385441719e-8f, n);      // -1/11!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 2.7557319223985891e-6f, n);       // +1/9!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -1.9841269841269841e-4f, n);      // -1/7!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 8.3333333333333333e-3f, n);       // +1/5!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, -1.6666666666666666e-1f, n);      // -1/3!
        Mul(dst, dst, tmpU_, n);
        Adds(dst, dst, 1.0f, n);
        Mul(dst, dst, redU_, n);
        PipeBarrier<PIPE_ALL>();
    }
```

回退：恢复 `DoRow` 原屏障。

```cpp
        DataCopy(xeU_, xeGM_[row * d2_], dp);
        DataCopy(xoU_, xoGM_[row * d2_], dp);
        Mte2ToV();
        Muls(angU_, frqU_, static_cast<float>(i), d2_);
        PipeBarrier<PIPE_ALL>();
        SinCos(d2_);
        Mul(tmpU_, xeU_, cosU_, d2_);                    // xe*cos
        Mul(tmp2U_, xoU_, sinU_, d2_);                   // xo*sin
        Sub(tmpU_, tmpU_, tmp2U_, d2_);                  // out_e
        PipeBarrier<PIPE_ALL>();
        Cast(yhU_, tmpU_, RoundMode::CAST_NONE, d2_);
        VToMte3();
        DataCopyParams dph;
        dph.blockCount = 1;
        dph.blockLen = static_cast<uint16_t>(d2_ * sizeof(half) / 32);
        dph.srcStride = 0;
        dph.dstStride = 0;
        DataCopy(yeGM_[row * d2_], yhU_, dph);
        PipeBarrier<PIPE_ALL>();
        Mul(tmpU_, xoU_, cosU_, d2_);                    // xo*cos
        Mul(tmp2U_, xeU_, sinU_, d2_);                   // xe*sin
        Add(tmpU_, tmpU_, tmp2U_, d2_);                  // out_o
        PipeBarrier<PIPE_ALL>();
        Cast(yhU_, tmpU_, RoundMode::CAST_NONE, d2_);
        VToMte3();
        DataCopy(yoGM_[row * d2_], yhU_, dph);
        PipeBarrier<PIPE_ALL>();
    }
```

## 设计决策

- 只删除**同 V 管**的依赖链屏障；跨管边界一个不动。
- Kahan 链是顺序依赖：`y=x-c → t=s+y → u=t-s → c=u-y → s=t`；V 的按序执行保证每条指令看到前一条的结果，删除屏障不改变舍入。
- 用 R1 的全量精度 50/50 + 确定性 5/5 作为语义不变的证据；没有单独为每个 kernel 写数值探针（Kahan 的舍入顺序未变）。
- 删除同 V 管屏障的前提是「该依赖链只涉及 V 管、且缓冲不被其它管线/标量路径复用」；RoPE 反例中 `SinPoly` 的中间缓冲与行尾 `yhU_` 复用、`CAST_RINT`/标量路径交织，整段删除被证伪，具体 load-bearing 屏障未隔离。
- 因此本卡的配方按 kernel/依赖链逐项应用，不允许把「同 V 管」当成整文件删屏障的通行证。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV。
- 相关文件：`op_kernel/sla_kernels.cpp`（`Bf16Round`、`sla_rowsum`、`sla_blockmean`）。
- 复现/验证：`perf/101_SlaFwd/opt_iter_01/`（precision 50/50、determinism、performance）。
- 反例实例：Ascend310P3（dav-m200），CANN 9.0.0，`op_kernel/ofa_attention.cpp`（`OfaRope::SinPoly/DoRow`）；构建 `cd build && source /usr/local/Ascend/cann-9.0.0/set_env.sh && make -j8` 后 `cp build/ofa_ext*.so ofa_kernel/_kernel.so`；校验 `tools/validate_compose.py`（与冻结 golden 逐位一致的 compose 基线对比）。

## 预防

- 加 `PipeBarrier<PIPE_V>` 前先问：这两条指令是否在同一 V 管、是否存在硬件按序保证？同管依赖链通常不需要逐指令屏障。
- 跨管依赖（V↔MTE/S）必须用 `PIPE_ALL` 或事件同步，不能省。
- 删除屏障后必须跑全量精度 + 确定性；Kahan/softmax 这类对舍入敏感的链要重点看。
- 不要把「同 V 管」当成整段删屏障的依据：先按依赖链逐道删除，每次保留其余屏障，并对代表 case 重复 ≥3 次。
- 反例判别：错误只出现在开启 rope 的 case、且错误行位置随运行变化（非确定）时，先回滚屏障而不是继续改算法。

## 验证信号

- 删除 Bf16Round 的 3 个 `PIPE_V`、rowsum/blockmean 的逐行 `PIPE_V` 后，R1 全量精度 50/50、确定性 5/5 bit-exact（来源平台：310p；证据等级：tool_observed）。
- R1 相对入口基线（同算子、同一 13 例、来源平台 310p）asc 改善 +44.2%；小/中例相对入口基线改善 1.4–2.2×（来源平台：310p；证据等级：tool_observed；该 +44.2% 是 R1 组合路线收益，同时含行批处理与同 V 管屏障去除，未单变量拆分，不能单独归因给屏障去除）。
- 形态门复核：rowsum/blockmean 的删屏障未引入新的标量读回（来源平台：310p；证据等级：tool_observed，基于静态代码走查）。

310P/CANN 9.0.0 RoPE 反例（另一条独立轨迹）：

- 删除屏障后的构建：`rope=True, alibi=True` 3/5 次错，worst `maxabs=6.520`；`rope=True, alibi=False` 5/5 次错，worst `maxabs=6.594`；`rope=False` 两种 alibi 均 0/5 错（来源平台：310p；证据等级：tool_observed）。
- 同一 case 同一进程连续两次运行，错误行位置不同（第 1 行 vs 第 7 行），误差幅度 4.77e-07→0.049，确认非确定（来源平台：310p；证据等级：tool_observed）。
- 恢复原屏障后：case 0/2/3/6/15/20 各 3 次，golden-vs-impl 全部 `maxabs=0.000e+00`（来源平台：310p；证据等级：tool_observed）。

## 性能影响

- 同一算子内部、同一 13 例口径：相对入口基线，R1 的 asc 改善 +44.2%（来源平台 310p；组合路线收益，未单变量拆分）。
- 该改动与行批处理叠加，单独收益未拆出；rowsum/blockmean 在 case0 合计约 22.8%、case7 约 18.8%（R5 画像），屏障去除对其有直接贡献。
- RoPE 反例实例没有可用的性能收益数据：整段删屏障因非确定错行被回退，正确性优先。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的 V 管发射序保证未验证，推断可迁移但需重测。
- 仅适用于同 V 管的纯依赖链；一旦链路中有跨管读写或事件同步，必须保留相应屏障。
- 主路线（同 V 管纯依赖链）未决项：无（删除后精度/确定性全绿；若后续硬件/编译器改变发射序，需要重新验证）；RoPE 反例的优先未决项见下条。
- 反例边界（310P/CANN 9.0.0）：`OfaRope` 的 Taylor sin/cos 序列整段删除 `PIPE_ALL` 会非确定错行；具体 load-bearing 屏障未隔离（`CAST_RINT` 与竞态的因果关系未验证，属 agent_reported 假设）。该路径不适用本卡的删除配方；本卡配方仍只适用于已逐项验证的同 V 管纯依赖链。
- 反例未决项（优先）：用单屏障二分法（每次只恢复一道 `PIPE_ALL`）定位 RoPE 的具体屏障与指令级机制；检查其他 dav-m200 kernel 中 `CAST_RINT` 范围规约序列是否同样要求全屏障。

## 坏实践

- 在每条 V 指令之间都插 `PipeBarrier<PIPE_V>`：把流水完全串行化。
- 为了「保险」保留逐行屏障，而不分析同管依赖：在长行 kernel 上代价很大。
- 删屏障时连带删掉循环末尾的 `PIPE_ALL`：会把 V→MTE 的边界打开。
- 用「同管道操作天然有序」作为删除所有 `PIPE_ALL` 的依据，而不做逐屏障 A/B。
- 用单次 bit-exact 校验判定通过：该竞态是概率性的，第一次校验可能只错一行、也可能刚好不错；必须同一 case 多次重复 + 开关隔离。
- 把行尾 `PIPE_ALL` 换成只覆盖 MTE3 的 `Mte3ToV()` 时，没有验证同一 `yhU_` 缓冲在下一次 `Cast` 前的可见性。

## 误诊

- 曾担心删除 Kahan 链的屏障会改变舍入顺序；实际上 V 按发射序执行，指令顺序未变，舍入结果不变（确定性 5/5 bit-exact 佐证）。
- RoPE 反例中最初判断「所有 op 都在 V 管道内、天然有序」；实际整段删除后非确定错行，说明该序列存在未被 V 管发射序覆盖的边界。
