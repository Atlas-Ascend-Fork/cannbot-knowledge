---
type: "Runbook"
title: "hi/lo 高低位实现陷阱：UB 偏移单位与交叉项尺度"
description: "hi/lo 双 limb 实现的两类高频错：UB 半字/浮字偏移单位混用致 lo limb 覆盖 hi limb 尾部（指纹只有 hi limb 错）；SQ 交叉项漏乘 2^-15 以 32768 倍进入累加，需在每次 Add 前复标。"
tags: [task.debugging, topic.precision, topic.memory]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# hi/lo 高低位实现陷阱：UB 偏移单位与交叉项尺度

## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上对 WeightedPermuteMLP 做 opt30 屏障瘦身时，为了多拿几块 buffer 做分组载入，同时重写了 `wpmm_meanlim` 的 UB 张量声明。首轮完整 50 例精度结果为 **48 PASS / 2 FAIL**，失败的是两个 C 最大的用例（C=3824 与 C=16384，均 >2048）：

```text
[eco 25] FAIL case[25]: 生态开源精度标准失败: matched_ratio=0.002053 (req>=0.99, ok=False), max_abs_error=1.259e+00 ... 越限 474459/489472
[eco 49] FAIL case[49]: 生态开源精度标准失败: matched_ratio=0.017741 (req>=0.99, ok=False), max_abs_error=1.040e-01 ... 越限 ...
```

但确定性门是 **50/50 bit-exact**——同一输入重复前向完全一致。这一点很关键：它说明不是数据竞争/屏障时序，而是一个确定性的逻辑错误，只是只在大 C 触发。把两次不同构建（恢复/不恢复 `SplitLimbs` 内部屏障）的输出逐元素比较，得到**完全相同**的 matched_ratio 与 max_abs_error，进一步排除了屏障/竞态。

用“逐算子中间张量指纹”（见同批“逐算子张量指纹二分”卡）定位：在每次 `wpmm310p` 调用后对每个张量参数取样（numel/采样 sum/absmax/前 256 值），两个 DSO 各跑同一用例，按调用序找第一个分叉。结果第一个分叉是 meanlim 的第 4 个参数 `aMh`：

```text
mean torch.Size([2, 16384]) equal True
aMh torch.Size([1025, 128, 16]) equal False
aMl torch.Size([1025, 128, 16]) equal True
aMh diff max 1.4461183547973633
differing NZ block-cols: 512 first [128, 129, 130, 131, 132] last [1019, 1020, 1021, 1022, 1023] of 1025
block-col -> real col range:  2048
```

即 `mean` 完全相同、`aMl`（lo limb）完全相同，只有 `aMh`（hi limb）从第 2048 个真实列之后开始不同——hi limb 的尾部被 lo limb 覆盖了。

### 补充案例：SQ hi/lo 交叉项先复标再累加

在调试 ChunkKdaFwdIntra 的 16 块前代换实现时，开发主机上的 CPU 仿真把 SQ 第二轮与精确三角求解对照。原实现对近空帧的误差很小，但非空帧出现明显代数误差；同一仿真把两个 hi/lo 交叉项除以 32768 后，代表性非空帧误差从约 `1.68～11.19` 降至约 `1.08e-4～1.82e-4`。随后检查 NPU kernel，发现 SQ 的 `it==1` 分支直接把 `c3` 加入 `c1/c2`，而同函数 dR 分支已经在对应位置使用 `Muls(..., kLSInv, ...)`。

这不是普通 fp16 ULP 漂移：误差与漏掉的尺度因子一致，并且近空帧会掩盖它。

## 适用场景

- 工程形态：kernel 直调，手工 `TBuf<VECCALC>` carve 出多个不同 dtype 的 UB 区域。
- API 路径：`LocalTensor::operator[]` 下标与 `ReinterpretCast<half>()` 的混用；`SplitLimbs`（fp32→hi/lo fp16）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：`same_operator`（UB 多 dtype 区偏移的单位纪律可归 `operator_family`）。
- 路线优先级：`recommended_fastpath`（按字节地址核算偏移）。
- 明确不适用/未验证场景：纯单一 dtype 的 UB 布局不涉及；使用 `TQue` 分配器的代码由框架管理偏移，不适用；未在 950/A2 验证。

### 补充案例：SQ hi/lo 交叉项先复标再累加

- 工程形态：AscendC torch-extension raw-launch，hi/lo 双 fp16 表示驱动的分块三角求解。
- API 路径：`FireGEMMMK`、`Muls`、`Add`、`PipeBarrier<PIPE_V>`。
- 验证过的平台与 CANN 版本：Ascend310P3，CANN 9.0.0；frontmatter 平台为 `310p`。
- 适用粒度：`operator_family`，限采用相同 `2^-15` hi/lo 尺度和分块 SQ 迭代的实现。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：使用其他 hi/lo 尺度、其他分块迭代代数或未消费低位交叉项的实现；本修复没有单独证明全量精度电池关闭。

## 根因

### 单位通则：`LocalTensor<T>[k]` 的下标是 T 的元素个数

`LocalTensor<T>[k]` 的下标单位是 **T 的元素个数**，不是字节、也不是另一种 dtype 的元素个数。重排声明时把两种不同元素单位的偏移直接“翻译”，会差 2 倍（fp32→half）。

### 本例的几何与重叠条件

设 `CHUNK = 4096`，hi16 起始于某个 float 边界（本例 float 偏移 4096 = half 偏移 0），则：

- 正确几何（原始代码，float 偏移）：`hi16 = acc[2*CHUNK]`，`lo16 = acc[2*CHUNK + CHUNK/2]`。两者相距 `CHUNK/2` 个 **float** = `CHUNK` 个 **half** = 8192 B。
- 错误几何（重排后的代码，half 偏移）：`hi16 = tmpC[CHUNK]`（float 偏移 CHUNK，转 half 后起点 0），`lo16 = hi16[CHUNK/2]`。两者相距 `CHUNK/2` 个 **half** = 2048 个 half = 4096 B —— **正好腰斩**。

`SplitLimbs` 对长度 `n = Ceil16(C)` 写 hi16 与 lo16：

- hi16 占 half 区间 `[0, n)`；
- lo16 占 `[2048, 2048 + n)`；
- 两者重叠条件：`2048 + n > 4096`，即 `n > 2048`。

当 `Ceil16(C) > 2048`（本例 C=3824、C=16384）时，lo limb 的 `Cast` 在 hi limb 之后执行，把 hi16 的尾部 `[2048, n)` 覆盖掉；随后 `StoreRowNz` 把被污染的 hi16 搬出。C≤2048 时 `n ≤ 2048`，两区恰好不重叠，错误完全不可见——这就是“48 例 PASS、只有两个大 C 例 FAIL”的原因。lo limb 自己没被覆盖（写在自己区间的前半），所以 `aMl` 逐位相同；fp32 源也没变，所以 `mean` 相同。这个覆盖是固定的地址覆盖，每次运行都覆盖同样的位置，因此确定性仍 bit-exact。

原始声明的形态（改前 opt29 基线，verbatim）：

```cpp
    LocalTensor<float> acc = ub.Get<float>();
    LocalTensor<float> tmp = acc[wpmmg::CHUNK];
    LocalTensor<half> hi16 = acc[2 * wpmmg::CHUNK].ReinterpretCast<half>();
    LocalTensor<half> lo16 = acc[2 * wpmmg::CHUNK + wpmmg::CHUNK / 2].ReinterpretCast<half>();
```

重写后的 bug 版（verbatim）：

```cpp
    LocalTensor<float> acc = ub.Get<float>();
    LocalTensor<float> tmp = acc[wpmmg::CHUNK];
    LocalTensor<float> tmpB = tmp[wpmmg::CHUNK];
    LocalTensor<float> tmpC = tmpB[wpmmg::CHUNK];
    LocalTensor<half> hi16 = tmpC[wpmmg::CHUNK].ReinterpretCast<half>();
    LocalTensor<half> lo16 = hi16[wpmmg::CHUNK / 2];
```

`hi16` 本身地址正确（`tmpC[CHUNK]` 是 float 偏移），但 `lo16 = hi16[CHUNK/2]` 是 **half** 下标，只前进了 `CHUNK/2` 个 half = 原应有间距（`CHUNK` 个 half）的一半。

### 补充案例：SQ hi/lo 交叉项先复标再累加

hi/lo 约定为 `A = Ah + Al·2^-15`、`B = Bh + Bl·2^-15`，所以乘积的两个交叉项必须满足：

```text
Ah @ (Bl·2^-15)^T + (Al·2^-15) @ Bh^T
= (Ah @ Bl^T + Al @ Bh^T) · 2^-15
```

SQ 第二轮漏乘 `2^-15`，等价于把交叉项按正确值的 `32768` 倍加入；残差较小时该错误可低于容差，真实帧残差增大后便暴露。

## 解决配方

**before（错误写法，逐字）**

```cpp
    TPipe pipe;
    TBuf<TPosition::VECCALC> ub;
    pipe.InitBuffer(ub, wpmmg::CHUNK * 4 * sizeof(float) + wpmmg::CHUNK * 2 * sizeof(half));
    LocalTensor<float> acc = ub.Get<float>();
    LocalTensor<float> tmp = acc[wpmmg::CHUNK];
    LocalTensor<float> tmpB = tmp[wpmmg::CHUNK];
    LocalTensor<float> tmpC = tmpB[wpmmg::CHUNK];
    LocalTensor<half> hi16 = tmpC[wpmmg::CHUNK].ReinterpretCast<half>();
    LocalTensor<half> lo16 = hi16[wpmmg::CHUNK / 2];
```

**after（修复，逐字）**

```cpp
    LocalTensor<half> hi16 = tmpC[wpmmg::CHUNK].ReinterpretCast<half>();
    /* lo16 starts CHUNK *halves* after hi16 = CHUNK/2 floats = the original
     * acc[2*CHUNK + CHUNK/2] offset.  Using hi16[CHUNK/2] here would overlap
     * hi16 for Ceil16(C) > 2048 and corrupt the hi limb (caught by
     * opt_iter_30 precision cases 25/49, C=3824/16384). */
    LocalTensor<half> lo16 = hi16[wpmmg::CHUNK];
```

同一轮改动还把 `SplitLimbs` 的四个 V→V 屏障去掉、只留一个收尾屏障，并把 meanlim 的三条平面载入合并到一个 MTE2→V 门之前（那部分是性能收益来源，见 [屏障分类卡](../performance/dependency_classified_pipe_all_elision.md)）。两件事必须分开验证：**屏障瘦身本身是正确的**（修好偏移后，无屏障版 `SplitLimbs` 在大 C 上重新验证通过），错误只来自声明重排。

撤销中途“为修复精度而恢复的 SplitLimbs 内部屏障”，回到无链内屏障版本（该屏障不是根因）：

```cpp
/* fp32 (n%8==0) -> hi/lo fp16 limbs. Clobbers x32.
 * V is in-order on dav-m200, so the four-step chain needs no intra-chain
 * barrier; one closing barrier publishes hi16/lo16 to MTE3 (same discipline
 * as GeluErf).  (The opt_iter_30 C>=2048 precision failure was NOT this: it
 * was meanlim's hi16/lo16 overlap, see the device-side note there.) */
__aicore__ inline void SplitLimbs(LocalTensor<float> x32, LocalTensor<float> tmp32,
                                  LocalTensor<half> hi16, LocalTensor<half> lo16,
                                  int32_t n)
{
    Cast(hi16, x32, RoundMode::CAST_NONE, n);
    Cast(tmp32, hi16, RoundMode::CAST_NONE, n);
    Sub(x32, x32, tmp32, n);
    Cast(lo16, x32, RoundMode::CAST_NONE, n);
    PipeBarrier<PIPE_ALL>();
}
```

修复后 3 例快检全 PASS，最大用例的 `max_abs_error` 与 opt29 完全一致；完整门 50/50 PASS + 50/50 bit-exact。

### 补充案例：SQ hi/lo 交叉项先复标再累加

四处 SQ 交叉项都必须在 GEMM 后与 `Add` 前执行：

```cpp
Muls(c3, c3, kLSInv, 256);
PipeBarrier<PIPE_V>();
```

修前、修后的完整四处执行单元如下。修后来自同一份实际源码快照；开发注释未纳入代码块，所有执行语句均按原顺序逐字保留。

**Before：**

```cpp
                if (it == 1) {
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tA, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tBh2, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Add(c1, c1, c3, 256);
                    PipeBarrier<PIPE_V>();
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tAh2, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tB, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Add(c1, c1, c3, 256);
                    PipeBarrier<PIPE_V>();
                }
                {
                    LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                    CopyUbToL1(aL, tB, 1024);
                    LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                    CopyUbToL1(bL, tA, 1024);
                    FireGEMMMK(64, 64, 16, aL, false, bL, true, c2);
                    aL1Que.FreeTensor(aL);
                    bL1Que.FreeTensor(bL);
                }
                if (it == 1) {
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tB, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tAh2, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Add(c2, c2, c3, 256);
                    PipeBarrier<PIPE_V>();
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tBh2, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tA, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Add(c2, c2, c3, 256);
                    PipeBarrier<PIPE_V>();
                }
```

**After：**

```cpp
                if (it == 1) {
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tA, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tBh2, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Muls(c3, c3, kLSInv, 256);
                    PipeBarrier<PIPE_V>();
                    Add(c1, c1, c3, 256);
                    PipeBarrier<PIPE_V>();
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tAh2, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tB, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Muls(c3, c3, kLSInv, 256);
                    PipeBarrier<PIPE_V>();
                    Add(c1, c1, c3, 256);
                    PipeBarrier<PIPE_V>();
                }
                {
                    LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                    CopyUbToL1(aL, tB, 1024);
                    LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                    CopyUbToL1(bL, tA, 1024);
                    FireGEMMMK(64, 64, 16, aL, false, bL, true, c2);
                    aL1Que.FreeTensor(aL);
                    bL1Que.FreeTensor(bL);
                }
                if (it == 1) {
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tB, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tAh2, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Muls(c3, c3, kLSInv, 256);
                    PipeBarrier<PIPE_V>();
                    Add(c2, c2, c3, 256);
                    PipeBarrier<PIPE_V>();
                    {
                        LocalTensor<half> aL = aL1Que.AllocTensor<half>();
                        CopyUbToL1(aL, tBh2, 1024);
                        LocalTensor<half> bL = bL1Que.AllocTensor<half>();
                        CopyUbToL1(bL, tA, 1024);
                        FireGEMMMK(64, 64, 16, aL, false, bL, true, c3);
                        aL1Que.FreeTensor(aL);
                        bL1Que.FreeTensor(bL);
                    }
                    Muls(c3, c3, kLSInv, 256);
                    PipeBarrier<PIPE_V>();
                    Add(c2, c2, c3, 256);
                    PipeBarrier<PIPE_V>();
                }
```

## 设计决策

- 偏移一律按“字节地址”核算，再换算成当前 `LocalTensor<T>` 的元素单位；不在不同 dtype 的下标之间做“看起来差不多”的换算。
- 为什么用 `hi16[CHUNK]` 而不是改 `InitBuffer` 尺寸：`hi16[CHUNK]`（CHUNK 个 half = CHUNK/2 个 float）与原 `acc[2*CHUNK + CHUNK/2]` 的内存几何完全一致，不需要动 UB 申请总量，也不会改变其它缓冲区的相对位置。
- 为什么新增 tmpB/tmpC 两个 CHUNK float：要把三条输入平面的载入放到同一个 MTE2→V 门之前，就必须有三块互不覆盖的目的地；这类“为省屏障而加缓冲”的改动会移动所有后续张量的偏移，是本次事故的触发条件。
- 为什么不保留“半字下标”写法再改间距：同一份代码里混用两种元素单位的偏移，下一次重排还会再犯；统一用 `hi16[CHUNK]`（即“另一个缓冲区的元素单位”）更接近原语义。
- 保持 `hi16`/`lo16` 各占 `CHUNK` 个 half 的原始几何，不为了省 UB 重新紧凑排布；省下的空间不足以抵消风险。
- 修复时一并撤销错误的屏障恢复，避免把“为了绕过一个误判”留下的额外同步带进最终版本。
- 属 `recommended_fastpath`：修复后 50/50 精度 + 50/50 bit-exact。

### 补充案例：SQ hi/lo 交叉项先复标再累加

采用与同函数 dR 分支一致的 `kLSInv` 复标，而不是调整输入分布或放宽容差。四处调用点必须同步修改；只修 `c1` 或只修 `c2` 会留下另一半错误。本改动是代数正确性修复，没有独立性能收益归因。

## 系统信息

- 平台：Ascend310P3（dav-m200 / NpuArch=2002），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- 构建：`make -C kernel/build -j8`（CMake 预配置 `SOC_VERSION=Ascend310P3`）；构建产物 `wpmm_ext.cpython-311-aarch64-linux-gnu.so`。
- 相关文件：`kernel/op_kernel/wpmm_glue.cpp`（meanlim / SplitLimbs / StoreRowNz）、`scripts/run_candidate100.py`（`--det` 重复前向门禁）、`/tmp/dbg100/dump_summary.py`（张量指纹）。
- 判据来源：全量 50 例精度（eco 标准）+ 50 例 `--det` bit-exact。

### 补充案例：SQ hi/lo 交叉项先复标再累加

- SoC / 架构：Ascend310P3 / dav-m200。
- 修前快照：`tx_kernel/wip/impl_g2_iter53_ct.h`。
- 修后快照：`tx_kernel/wip/impl_g2_iter53_fix.h`。
- 构建记录：`perf_logs/build_iter53_fix.log`。
- 原始开发事件包含 CPU 仿真、四处替换、构建和 NPU 代表性输出复测。

## 完整代码

修复后的 meanlim 快路径（三条平面载入共用一个门、累加顺序保持不变；逐字）：

```cpp
            for (int32_t hw0 = 0; hw0 < hwTot; hw0 += R) {
                const int32_t rr = (hwTot - hw0 < R) ? (hwTot - hw0) : R;
                const uint16_t nb = (uint16_t)rr;
                /* issue all three plane loads before one MTE2->V gate */
                DataCopy(tmp, gCE[rowC0 + (int64_t)hw0 * c],
                         DataCopyParams{nb, blkLen, srcCE, (uint16_t)0});
                DataCopy(tmpB, gHE[rowH0 + (int64_t)hw0 * C8],
                         DataCopyParams{nb, blkLen, srcHW, (uint16_t)0});
                DataCopy(tmpC, gWE[rowH0 + (int64_t)hw0 * C8],
                         DataCopyParams{nb, blkLen, srcHW, (uint16_t)0});
                PipeBarrier<PIPE_ALL>();
                /* accumulation order (C rows, H rows, W rows per group) is
                 * unchanged, so the sum stays bit-identical. */
                for (int32_t r = 0; r < rr; ++r) { Add(acc, acc, tmp[r * nCols], nCols); }
                for (int32_t r = 0; r < rr; ++r) { Add(acc, acc, tmpB[r * nCols], nCols); }
                for (int32_t r = 0; r < rr; ++r) { Add(acc, acc, tmpC[r * nCols], nCols); }
                PipeBarrier<PIPE_ALL>();
            }
```

`SplitLimbs`（屏障瘦身后的单元；逐字）：

```cpp
/* fp32 (n%8==0) -> hi/lo fp16 limbs. Clobbers x32.
 * V is in-order on dav-m200, so the four-step chain needs no intra-chain
 * barrier; one closing barrier publishes hi16/lo16 to MTE3 (same discipline
 * as GeluErf). */
__aicore__ inline void SplitLimbs(LocalTensor<float> x32, LocalTensor<float> tmp32,
                                  LocalTensor<half> hi16, LocalTensor<half> lo16,
                                  int32_t n)
{
    Cast(hi16, x32, RoundMode::CAST_NONE, n);
    Cast(tmp32, hi16, RoundMode::CAST_NONE, n);
    Sub(x32, x32, tmp32, n);
    Cast(lo16, x32, RoundMode::CAST_NONE, n);
    PipeBarrier<PIPE_ALL>();
}
```

### 补充案例：SQ hi/lo 交叉项先复标再累加

完整因果单元已内联于“解决配方”，无外部附件。

## 性能影响

本条是正确性修复，没有独立收益；它所在的屏障瘦身轮（参照路线 = 同一算子瘦身前的逐 op 屏障版本；来源平台 310p）同芯片 10 例配对 geomean 1.0902×、C≤512 1.1553×。修偏移本身不改变性能。

## 预防

- UB 内混合 dtype 时，每个区域的偏移都以字节为单位推导，再换算成该 `LocalTensor<T>` 的元素下标；`float` 偏移与 `half` 下标相差 2 倍。
- 重排 UB 声明时，把每个缓冲区的偏移都写成“**该张量自己的元素单位**×元素数”，并在注释里给出字节地址换算（例如 `hi16 starts at float 4*CHUNK = byte 65536`）。
- 同一份代码里不要混用两种元素单位的偏移写法；要么全用 float 偏移再 `ReinterpretCast`，要么全用 half 偏移并同步改申请量。
- 首轮验证必须包含 `Ceil16(C) > 2048`（更一般地：`n` 超过“两缓冲区间距”）的大 shape；小 shape 会掩盖重叠。
- 精度失败但确定性仍 50/50 bit-exact 时，优先怀疑确定性逻辑错误（越界/覆盖/偏移），而不是竞态。
- 用“逐算子张量指纹”定位而不是只看最终输出：如果 output 错了，先确认是哪个中间张量的哪一段先分叉。
- 任何“为省屏障而加/移缓冲区”的改动，都当作 UB 布局重构来审：重算所有区域的起点、长度、总量。

### 补充案例：SQ hi/lo 交叉项先复标再累加

- 写下 hi/lo 展开式，逐项标记每个 GEMM 输出应携带的尺度，再对照所有 `Add`。
- 对第二轮及后续轮次使用非空帧；近空帧不能作为尺度错误的充分检针。
- 同类交叉项应集中封装复标操作，避免 `c1/c2` 多调用点漏改。

## 验证信号

来源说明：以下为该会话在 Ascend310P3（device 3）上的完整精度门、逐算子指纹与修复后快检。

- 失败：两个大 C 用例分别为 `matched_ratio=0.002053`、`max_abs_error=1.259` 与 `matched_ratio=0.017741`、`max_abs_error=1.040e-01`；两者均越限数十万/数百万元素（来源平台：310p；证据等级：tool_observed）。
- 确定性：同一构建重复前向 50/50 bit-exact；两次不同构建的失败输出数值完全相同（来源平台：310p；证据等级：tool_observed）。
- 指纹：`mean` 与 `aMl` 逐位相同，`aMh` 从第 2048 个真实列之后不同；`aMh diff max=1.446`（来源平台：310p；证据等级：tool_observed）。
- 修复后：3 例快检 PASS（最大用例 max_abs_error 与 opt29 完全一致）；完整门 50/50 PASS + 50/50 bit-exact（来源平台：310p；证据等级：tool_observed）。
- 全量精度门：`PASS=50, FAIL=0, ERROR=0, MISSING_OUTPUT=0`；确定性 50/50 `OK`、50/50 `bit_exact=True`（来源平台：310p；证据等级：tool_observed）。

### 补充案例：SQ hi/lo 交叉项先复标再累加

以下来自 Ascend310P3 上实际替换四处代码后的构建与 NPU 复测；CPU 仿真只用于修前代数判别，不冒充上板信号。

- 四处替换后的构建退出码为 0，构建日志错误计数为 0（来源平台：310p；证据等级：tool_observed）。
- 修后一个代表性输出组的 `w/u` 分别为 `1.0000/0.9996`，`kg/Aqk/Akk` 均为 `1.0000`；另有多个代表案的全部输出达到 `1.0000`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 触发阈值是 `Ceil16(C) > 2048`（即 hi16 实际写入超过半个 CHUNK 的 half 数）；C≤2048 时错误不可见。
- 结论只针对“手工 TBuf carve + 多 dtype 下标”的代码；使用 TQue/框架布局的代码不适用。
- 本条针对“同一 UB 内 fp32 与 fp16 区混排”的静态 carve；动态 arena（运行时偏移）场景未在本 trace 复现，需另行核算。
- 不适用于“两个缓冲区本来就不该相邻”的场景——先确认设计意图，再决定修偏移还是改布局。
- 未验证，推断可迁移：任何在 UB 内混排 fp16/fp32 的手工 arena；若元素单位不同（bf16/int8），换算倍数不同；其他代际的 `LocalTensor` 下标单位语义未验证。
- 未决项：无（根因已追到偏移单位层并修复；同族事故可在其他算子上复核）。

### 补充案例：SQ hi/lo 交叉项先复标再累加

- 修后同一输出仍有其他 case 未全绿，说明本卡只关闭 SQ 复标这一类代数错误，不能宣称整个算子精度门已关闭。
- 其他 hi/lo 位宽尺度未验证，推断可迁移时必须重新推导缩放因子。
- 未决项：把该修复与后续 transport 改动分开做全量精度消融，避免把后续闭环全部归于本项。

## 坏实践

- 把 `float` 偏移直接改成 `half` 下标：数值上“看起来是同一个 CHUNK”，实际间距腰斩。
- 把“浮字偏移”直接翻译成“半字下标”（差 2 倍），并且不重算两缓冲区的重叠条件。
- 只跑小 shape 的精度回归：48/50 通过会掩盖只在最大 C 触发的覆盖错误。
- 把“确定性仍 bit-exact”当成“不是逻辑错”：确定性错误也会 bit-exact，必须看中间张量分叉。
- 只看最终输出的 `max_abs_error`，不做中间张量定位；本例最终输出只有两个大 C 例错，容易被当成“边界 shape 的精度问题”。
- 为绕过误判而保留额外屏障：最终修复应撤销这些“为求稳”的改动，避免把成本带进交付。

### 补充案例：SQ hi/lo 交叉项先复标再累加

看到近空帧通过就认定 hi/lo 乘积正确，会漏掉交叉项尺度；直接在高误差 case 上放宽容差则会把本可代数修复的问题变成测试侧放松。

## 误诊

- 首轮把大 C 失败归因为“`SplitLimbs` 的 Cast 链需要链内屏障”（agent_reported）：恢复 4 条屏障后最大的用例看起来通过（grep 时漏看了另一个用例的 FAIL 行），另一个仍失败；随后逐算子指纹证明真正原因是 meanlim 的 `lo16` 覆盖 `hi16`。该屏障恢复已撤销，无屏障版本最终 50/50 通过。
- 曾把“确定性 50/50 bit-exact”当作“不是逻辑错、可能是数据竞争”的依据（agent_reported）；实际上确定性覆盖错误同样 bit-exact。
- 误诊（agent_reported）：怀疑“meanlim 快路径的多行载入越界”或“SplitLimbs 长度 > 4096”，都被容量核对排除。

### 补充案例：SQ hi/lo 交叉项先复标再累加

将该现象归为普通 fp16 累加噪声是误诊：漏掉 `2^-15` 会产生确定性的 32768 倍尺度错误，CPU 仿真中的定点对照可以先于 NPU 大电池排除它。
