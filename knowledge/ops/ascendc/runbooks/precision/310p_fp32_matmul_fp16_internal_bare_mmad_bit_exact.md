---
type: "Runbook"
title: "310P fp32 matmul 逐位复现：裸 Mmad"
description: "310P 的 torch fp32 matmul 内部是 fp16 输入 + fp32 累加；纯 fp32/拼接实现会在 fp32 末态门上差 1 ulp。要逐位复现，用裸 Mmad 按同一 Kpad/CO1 布局重算。"
tags: [task.debugging, topic.precision, topic.programming_model.execution_unit.cube]
status: stable
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/a6a99bcf65cdf43202e0e270ea1f9cdc79cf1c23/include/basic_api/kernel_struct_mm.h
    role: header
  - resource: https://gitcode.com/cann/asc-devkit/blob/a6a99bcf65cdf43202e0e270ea1f9cdc79cf1c23/impl/basic_api/dav_m200/kernel_operator_mm_impl.h
    role: implementation
  - resource: https://gitcode.com/cann/asc-devkit/blob/a6a99bcf65cdf43202e0e270ea1f9cdc79cf1c23/include/adv_api/matmul/matmul_intf.h
    role: header
  - resource: https://gitcode.com/cann/asc-devkit/blob/a6a99bcf65cdf43202e0e270ea1f9cdc79cf1c23/include/adv_api/matmul/matmul.h
    role: header
created_at: '2026-11-05T07:33:56Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: ["310p"]
---

# 310P fp32 matmul 逐位复现：裸 Mmad

## 现象

在一个逐时间步顺序递推的反向算子里，`dq/dk` 等逐元素/行归约输出都能过，唯独 `dh0`（fp32 末态，门 `MERE < 2^-13`）在部分 case 上差约 1e-4。把实现改成“更准”的纯 fp32 向量路径没有用——它和 CPU fp64 只差 1e-7，但和 device 上的参考差 1e-4；参考的 matmul 本身不是精确 fp32。

用同一份参考做逐位对照：`n=1` 的 matvec 与 `n=16` 的 matmul 结果**逐位相同**——这只能说明两者走同一条路径，**不能单独区分纯 fp32 与 fp16-internal**（不同 fp32 归约顺序也可能产生相近量级的差异），只能当排查线索。真正区分操作数量化的是**两操作数探针**：A、B 都取非平凡值（避免 1/0），比较 device 结果与 `Q16(A)@Q16(B)`（fp32 累加）模型、纯 fp32 模型。本轨迹的直接对照（K/V=64/48、64/64、24/61、128/112 四组）：device 参考与 `Q16(S_t)@Q16(do)` 逐位相同（`gold-rnd=0.000e+00`、`bitexact=True`），与纯 fp32 因式分解模型差 6.984e-04–2.272e-03；而纯 fp32 的向量实现无论怎么换累加次序（seq/tree/slice8/16/32/lane8/reverse 七种），都与 device 差 1–4 ulp。结论：**参考的 fp32 matmul 是 fp16 输入 + fp32 累加**，要过 fp32 末态门，只能用同一硬件单元复现它的操作数舍入与累加次序。

补充：在另一条 310P（HaloAttention，CANN 9.0.0）轨迹里，把 attention 的 QK/PV 从 VECCALC(UB) 操作数改成 GM/ND 馈送后，功能可跑但精度通过集随 tiling 游走，无法稳定过门；回退 UB/VECCALC 后恢复（见下文「负结果」节）。

## 适用场景

- **工程形态**：AscendC kernel 直调；310P 上移植/生成“参考实现用 torch matmul、输出含 fp32 末态”的算子（顺序递推、状态输出、长链 GEMM）。
- **API 路径**：`Mmad` + `MmadParams` + `LoadData2dParams`/`LoadData` + `DataCopy(L0C→UB, BLOCK_MODE_MATRIX)`；`Cast(CAST_NONE)` 做 fp32→fp16（RNE）。
- **验证过的平台与 CANN 版本**：Ascend310P3（DAV_2002 / dav-m200）+ CANN 9.0.0。
- **适用粒度**：`platform_wide` —— 310P 上任何“参考 matmul 是 fp16-internal、输出按 fp32 紧门比较”的场景。
- **路线优先级**：`recommended_fastpath` —— 先判“参考 matmul 是否 fp16-internal”；是则直接上裸 Mmad，不要在向量路径里试累加次序。若参考是真 fp32（如 CPU fp64/fp32 golden），本路线不适用。
- **路线优先级补充（trace 观测）**：若使用高阶 `MatmulImpl`，操作数路径也有区别——`VECCALC(UB)` 操作数是 `safety_fallback`（本 trace 中与 vendor 累加一致但软件仿真慢）；`GM/ND` 操作数是 `banned`（无法稳定复现 vendor bmm 的 fp32 累加，见负结果节）。
- **负结果适用粒度**：`platform_wide`（该平台 MatmulImpl 操作数路径的数值行为）；只覆盖 golden 逐位对齐 vendor bmm 的 attention 类算子。
- **明确不适用 / 未验证场景**：参考是 CPU 真 fp32、或输出门较松（纯 fp32 已能过）的场景；`Kpad > 128` 的更大状态；非 fp32 输出门；其它代际未验证。

- **batch3 补充（trace 观测）**：三条可执行复现路线并列——裸 Mmad（逐位）、GM-fed 全 K 单次 `IterateAll`（在 `N≤64`/对齐的 Linear 形状上逐位）、2-D `matmul(fp16,fp16,out=fp32)`（逐位；3-D/4-D 的 `out=fp32` 报 `expected dtype Half`）。GM-fed 全 K 的逐位结论不能外推成“GM-fed NN 通用可用”：NN 在 `N>64` 的失败实例见 [MatmulImpl transB=0 预转置 B 路径输出全错](../runtime/matmulimpl_transb0_pretransposed_b_failure.md)。
- **conv 补充**：同一平台事实覆盖 eager fp32 matmul/conv（操作数 fp16 RNE + fp32 累加/输出）；conv 的档位与不可复现边界见 [310P conv eager 参考的 fp16 语义四档](310p_conv_eager_fp16_reference_semantics.md)。

## 根因

310P 的 `torch.matmul`（fp32 输入）在 device 上走 cube，内部把两个操作数先按 **fp16 RNE** 舍入，再做 **fp32 累加**：

```
s = Σ_taps Q16(x) · Q16(w)        # fp32 累加（cube L0C）
out = s                            # 直接写 fp32（本类参考不再舍入）
```

纯 fp32 的向量实现做的是 `Σ x·w`，每个乘积和累加都比参考多保留约 13 位有效位；单步差 ~1 fp32 ulp，但顺序递推会把差异按步数累积，并在 fp16 舍入边界放大，末态 `dh0` 就过不了 `MERE < 2^-13`。软件换累加次序无法复现 cube 的 L0C 累加顺序；唯一可行路径是**用同一硬件单元、同样的 fp16 操作数、同样的 K 分块**重算。

这也是为什么“实现比参考更准”反而失败：精度门绑定的是 device golden，不是数学真值。

注意：“参考是 fp16-internal”不等于“任何 fp16 操作数路径都能复现”。操作数放在 UB/VECCALC 还是 GM/ND、以及 tiling 的 K 分块/ND2NZ 声明，都会改变 fp32 累加顺序；本 trace 的负结果见下节。

### 310P/CANN 9.0.0 补充：F.linear 的 RN-fp16 内部语义（OutlookAttention）

另一条独立的 310P 轨迹（55_OutlookAttention，dav-m200，CANN 9.0.0）用同一进程、同一权重的三组 (M,K,N) 探针确认：vendor 的 fp32 `F.linear` 与「操作数先 RN 舍入到 fp16、再做 fp32 matmul」**逐位相同**（ndiff=0, max=0.0）：

```python
y1 = F.linear(x, w)                                   # vendor fp32 linear
y2 = F.linear(x.half().float(), w.half().float())     # 操作数先 RN 到 fp16，再 fp32 matmul
# M,K,N 512 784 448 -> ndiff 0 max 0.0
# M,K,N 512 768 763 -> ndiff 0 max 0.0
# M,K,N 256 256 256 -> ndiff 0 max 0.0
```

该轨迹的自研 C-in-GM NZ GEMM 在真实子算子的 vProj stage 上与 vendor 的差为 maxabs ~1.9e-6、viol=0，说明操作数语义已对齐，残余差异来自 fp32 K 累加顺序（本 trace 对 baseK/tile 的扫描只作 support 级观察，对应证据卡本次未发布，不宣称已证实）。结论：fp32 精度对齐时，按「RN-fp16 操作数 + fp32 累加」建模，不要试图比参考更精确。

## 负结果：GM/ND 操作数的 MatmulImpl 不保证复现 vendor bmm 累加序（310P 轨迹观测）

以下为 trace_snapshot 的开发轨迹观测，与上文基于 asc-devkit 固定源码的机制结论分开表述；它不改变「参考 matmul 是 fp16-internal」的机制结论，只补充「用哪条 MatmulImpl 操作数路径去复现」的边界。

### 尝试

在 310P（Ascend310P3，CANN 9.0.0）的 HaloAttention 性能优化里（`op_kernel/halo_attention.cpp` 与 `op_host/halo_attention.cpp`），softmax 向量化后 `halo_attn` 仍是瓶颈。剖析发现每个 task 要做两次 `MatmulImpl::IterateAll`，而操作数放在 UB（`TPosition::VECCALC`）时，310P 走的是 UB→L1 的软件仿真路径（既有经验：每次 IterateAll 的软件仿真开销明显高于硬件 ND2NZ 路径）。于是尝试把 attention 的 QK/PV 改成 **GM/ND 馈送**：每个核分配一块 GM scratch，把 q tile、k/v 窗口 chunk、probs chunk 搬进 scratch，MatmulImpl 从 GM 读操作数，理论上走硬件 ND2NZ 快路径。

改造后的 kernel 能编译、能跑、形状与功能路径都对，但精度门给出了一组“会随 tiling 配置游走”的结果：

| 版本/映射 | 通过数 | 典型观测 |
|---|---|---|
| 初版 make_attn_tiling（QK/PV tiling 传反） | 0/4 | 全用例 matched≈0.000，MERE 10~168 |
| 交换 QK/PV tiling + 修 SetOrgShape | 0/2 | 仍全错，MERE 38~80 |
| 补 v staging | 1/4 | 仅 bf16 例过（matched=0.9970、MERE=3.746e-4） |
| 改用旧 `get_tiling`（VECCALC 声明） | 3/4 | fp32/fp16/bf16 三例过；剩一例 viol=136 |
| 纠正 transB 映射（QK=1、PV=0） | 2/4 | 之前失败的 fp32 例过，另两例 viol=443/797 |

同一份数据、同一套 kernel，仅改 tiling 的声明位置/transB 映射，就能让“哪些用例通过”整体换一批；这不是形状越界或同步竞态的表现，而是数值结果在近 tie 处翻转。把输出与 torch bmm 参考逐元素对比：6,127,616 个元素里只有 112 个差异 >1e-3（0.0018%，散布在 15 行），但精度门的 MERE 被近零输出放大到 5.2e-3，超过 fp16 门限。最终该实验整体回退到 UB/VECCALC 版本，回退后 4/4 PASS，随后全量 50/50。

### 尝试代码（可重建）

```cpp
    // Gather one 64-row k/v chunk (pixels j0..j1 of the block window) into the
    // per-core GM scratch, reproducing the golden's rounding points.
    __aicore__ inline void StagePatchChunk(int64_t j0, int64_t j1, int64_t b, int64_t bh,
                                           int64_t bw, int64_t hd, int64_t col0, int64_t gmOff)
    {
        int32_t dstRow = 0;
        int64_t j = j0;
        while (j < j1) {
            const int64_t kh = j / Kk_;
            const int64_t kw = j % Kk_;
            int64_t cnt = Kk_ - kw;
            if (cnt > j1 - j) {
                cnt = j1 - j;
            }
            const int64_t py = bh * block_ + kh;
            const int64_t px = bw * block_ + kw;
            const int64_t src = ((b * hp_ + py) * wp_ + px) * (2 * inner_) + col0;
            DataCopyParams dp;
            dp.blockCount = static_cast<uint16_t>(cnt);
            dp.blockLen = static_cast<uint16_t>(dh_ * sizeof(float) / 32);
            dp.srcStride = static_cast<uint16_t>((2 * inner_ - dh_) * sizeof(float) / 32);
            dp.dstStride = 0;
            DataCopy(stageF_[dstRow * dh_], kvGM_[src], dp);
            dstRow += static_cast<int32_t>(cnt);
            j += cnt;
        }
        Mte2ToV();
        const int32_t rows = static_cast<int32_t>(j1 - j0);
        RoundStage(rows * dh_);
        Cast(half_, stageF_, RoundMode::CAST_NONE, rows * dh_);
        if (rows < 64) {
            Duplicate(half_[rows * dh_], static_cast<half>(0.0f), static_cast<int32_t>((64 - rows) * dh_));
        }
        PipeBarrier<PIPE_ALL>();
        DataCopyParams dp;
        dp.blockCount = static_cast<uint16_t>(64);
        dp.blockLen = static_cast<uint16_t>(dh_ * sizeof(half) / 32);
        dp.srcStride = 0;
        dp.dstStride = 0;
        DataCopy(sGM_[gmOff], half_, dp);
        PipeBarrier<PIPE_ALL>();
    }
```

```cpp
        // ---- QK: per 64-column chunk, GM-fed NT matmul ---------------------
        for (int32_t c = 0; c < nChunks_; ++c) {
            const int64_t j0 = c * 64;
            int64_t j1 = j0 + 64;
            if (j1 > k2_) {
                j1 = k2_;
            }
            StagePatchChunk(j0, j1, b, bh, bw, hd, hd, kOff + c * 64 * dh_);
            const int32_t rows = static_cast<int32_t>(j1 - j0);
            mmQK_.SetOrgShape(static_cast<int32_t>(blk2_), 64, static_cast<int32_t>(dh_));
            mmQK_.SetSingleShape(static_cast<int32_t>(blk2_), 64, static_cast<int32_t>(dh_));
            mmQK_.SetTensorA(sGM_[qOff], false);
            mmQK_.SetTensorB(sGM_[kOff + c * 64 * dh_], true);
            LocalTensor<float> sc = sUb_[c * MAX_BLK2 * 64];
            mmQK_.IterateAll(sc);
            PipeBarrier<PIPE_ALL>();
            if (rows < 64) {
                // vectorised column mask: score * mask + (-1e30 on the slack lanes)
                Duplicate(colMask_, 1.0f, 64);
                Duplicate(colMask_[rows], 0.0f, 64 - rows);
                Duplicate(colBias_, 0.0f, 64);
                Duplicate(colBias_[rows], kMaskVal, 64 - rows);
                PipeBarrier<PIPE_V>();
                ApplyColMask(sc, colMask_, colBias_, static_cast<int32_t>(blk2_));
            }
            if (roundMode_ == 1) {   // golden fp16: the bmm output is fp16
                RoundFp16Chunked(sc, rdH_, static_cast<int32_t>(blk2_ * 64));
            } else if (roundMode_ == 2) {
                RoundBf(sUb_[c * MAX_BLK2 * 64], static_cast<int32_t>(blk2_ * 64));
            }
            PipeBarrier<PIPE_ALL>();
        }
```

```cpp
// 64x64x64 GM-operand tiling for the attention matmuls (C stays in UB).
at::Tensor make_attn_tiling(const at::TensorOptions &options, bool transB)
{
    auto *platform = platform_ascendc::PlatformAscendCManager::GetInstance();
    TORCH_CHECK(platform != nullptr, "PlatformAscendCManager unavailable");
    matmul_tiling::MatmulApiTiling mm(*platform);
    mm.SetAType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
                matmul_tiling::DataType::DT_FLOAT16, false);
    mm.SetBType(matmul_tiling::TPosition::GM, matmul_tiling::CubeFormat::ND,
                matmul_tiling::DataType::DT_FLOAT16, transB);
    mm.SetCType(matmul_tiling::TPosition::VECCALC, matmul_tiling::CubeFormat::ND,
                matmul_tiling::DataType::DT_FLOAT);
    mm.SetBias(false);
    mm.SetOrgShape(64, 64, 64);
    mm.SetShape(64, 64, 64);
    mm.SetBufferSpace(-1, -1, -1);
    mm.SetFixSplit(64, 64, 64);
    AscendC::tiling::TCubeTiling t;
    const int64_t rc = mm.GetTiling(t);
    TORCH_CHECK(rc != -1, "attention matmul tiling computation failed");
    const size_t bytes = sizeof(AscendC::tiling::TCubeTiling);
    TORCH_CHECK(bytes <= 256, "TCubeTiling larger than the 256B staging slot");
    std::vector<uint8_t> host(256, 0);
    std::memcpy(host.data(), &t, bytes);
    auto cpu = at::from_blob(host.data(), {256}, at::TensorOptions().dtype(at::kByte)).clone();
    auto dev = at::empty({256}, options.dtype(at::kByte));
    dev.copy_(cpu);
    return dev;
}
```

### 客观失败与回退

- 各映射下的精度通过数：0/4 → 0/2 → 1/4 → 3/4 → 2/4（详见上表）。
- 最优一版仍有 136 个 max-error cap violation；另两版 443/797。
- 回退方式（逐字命令）：用改动前备份覆盖 kernel 与 host，重建后 4/4 PASS：

```bash
cp /tmp/halo_attention.cpp.bak 310P/L4/50_HaloAttention/op_kernel/halo_attention.cpp
cp /tmp/halo_attention_host.cpp.bak 310P/L4/50_HaloAttention/op_host/halo_attention.cpp
cd 310P/L4/50_HaloAttention/build && make -j32 && cp halo_ext*.so ../halo_kernel/_kernel.so
python3 precision/run_precision.py --device npu:0 --cases 0,2,3,6 --out /tmp/p50_rev.json
```

### 结论与边界

**结论：在 dav_m200 上，GM/ND 操作数的 `MatmulImpl` 无法稳定复现 vendor bmm 的 fp32 累加结果；VECCALC(UB) 操作数才是本项目“逐位=golden”语义的载体。**

证据链：

1. 旧 UB/VECCALC 版本在同一算子上全量 50/50；GM 版本在最优映射下仍有 136~797 个 cap violation。
2. 精度通过集随 tiling 内容变化：用 `make_attn_tiling`（GM 声明、`SetOrgShape(64,64,64)`）时 1/4；换成旧 `get_tiling`（VECCALC 声明、相同 64×64×64 形状）后 3/4；再把 transB 映射纠正后 2/4。形状/功能没变，只有 tiling 的数值字段与 B 布局声明在变。
3. 把输出与 torch bmm 参考对照，差异是稀疏的 112/6,127,616（0.18%），符合“fp32 累加序不同 → 近 tie 的 fp16 舍入翻转”的形态，而不是整块错误。
4. 该结论与同会话的 FIA PV 改造并不矛盾：FIA 的 PV 下游是 fp16 输出 + 容差，且 probs 先 cast 到 fp16，敏感度低，所以 NT GM-fed 能过 50/50；HaloAttention 的 golden 是逐位对齐的 vendor bmm，敏感度高。

底层机制（未追到指令级，属于本卡的未决项）：GM/ND 路径需要 ND2NZ，MatmulImpl 的 K 切分/累加顺序可能由 tiling 的 stepK/stepN 决定；UB/VECCALC 路径虽然慢（软件仿真），但其仿真顺序恰好与 vendor 的 fp32 累加一致。

路径选择：裸 Mmad 是 `recommended_fastpath`；`VECCALC(UB)` 操作数的 `MatmulImpl` 是 `safety_fallback`（本 trace 中与 vendor 累加一致，但软件仿真慢）；`GM/ND` 操作数的 `MatmulImpl` 对逐位复现是 `banned`。

MatmulImpl 的调度侧风险（每核多次 IterateAll）另见 [同一 MatmulImpl 每核多次 IterateAll 致系统性错](../performance/matmulimpl_multi_iterateall_per_core_systematic_error.md)；GM-fed transB=0 的另一失败实例见 [MatmulImpl transB=0 预转置 B 路径输出全错](../runtime/matmulimpl_transb0_pretransposed_b_failure.md)。

## trace 补充：三条可执行复现路线（batch3 合并）

以下为 `trace_snapshot` 模式的补充观测，与上文基于 asc-devkit 固定源码的 `fixed_source` 机制结论（“参考 matmul = fp16 操作数 + fp32 累加”）**分开表述**：机制结论不变，本节回答“用哪条可执行路线复现它”。三条路线并列如下。

### 路线 A：裸 Mmad（逐位，既有路线摘要）

上文「解决配方」的 `CubeDvn` 裸 Mmad 路径在本轨迹中与 device matmul 在 Kpad=64/128、K≤80 的形状上逐位一致（`maxdiff=0`），是三条路线中控制粒度最细的一条（可显式控制 K 分块/舍入/同步）；完整实现见「After：裸 Mmad 逐位复现」。它与下面两条路线的区别是复用粒度：裸 Mmad 直接控制 cube 输入，路线 B 走 GM-fed MatmulImpl，路线 C 走 torch 的 2-D `out=fp32`。

### 路线 B：GM-fed 全 K 单次 `IterateAll`（Linear 形状，N≤64/对齐）

HaloAttention 的 q/k/v Linear 第一版用 VECCALC/ND MatmulImpl：A/B 搬进 UB，K 按 64 分块，每块 `IterateAll` 后把部分和加回 UB。fp32 case 能过，但 fp16 case 卡在 `matched≈0.89`；与 golden 的 vendor Linear 逐元素对比：

```text
q : mine vs golden diff frac 0.0004184335411991924 max ulp diff 128.0000762939453
k : mine vs golden diff frac 0.00038129749009385705
v : mine vs golden diff frac 0.000395078444393425
```

约 0.04% 元素不同、最大差 128 ulp——是累加顺序不同，不是数值精度地板。改成 GM 操作数 + 全 K 单次 `IterateAll` 后：

```text
q : mine vs golden diff frac 0.0 max ulp diff 0.0
k : mine vs golden diff frac 0.0
v : mine vs golden diff frac 0.0
```

kernel（GM 操作数、全 K 单次、按 M tile 分核，verbatim）：

```cpp
// Y[M,N] (fp32) = X[M,K] (fp16) @ W[K,N] (fp16), GM-fed: the cube streams the
// operands through L1, so K is not limited by UB and the whole reduction runs
// in a single L0C pass (bit-compatible with the vendor Linear's accumulation).
class HaloProj {
public:
    __aicore__ inline void Init(GM_ADDR x, GM_ADDR w, GM_ADDR y, GM_ADDR tiling,
                                int64_t M, int64_t N, int64_t K, int64_t mt, TPipe *pipe)
    {
        xGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(x));
        wGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(w));
        yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
        M_ = M; N_ = N; K_ = K; mt_ = mt;
        pipe_ = pipe;
        pipe_->InitBuffer(bNd2Nz_, 8192);
        pipe_->InitBuffer(bTiling_, 256);
        pipe_->InitBuffer(bWs_, 32 * 1024);
        FetchTiling(bTiling_, tiling, &cubeTiling_);
        mm_.SetSubBlockIdx(0);
        mm_.Init(&cubeTiling_, pipe_);
        mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
    }

    __aicore__ inline void Process()
    {
        const int64_t tilesM = (M_ + mt_ - 1) / mt_;
        for (int64_t task = GetBlockIdx(); task < tilesM; task += GetBlockNum()) {
            const int64_t m0 = task * mt_;
            const int32_t mcur = static_cast<int32_t>(M_ - m0 < mt_ ? M_ - m0 : mt_);
            mm_.SetOrgShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetSingleShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetTensorA(xGM_[m0 * K_], false);
            mm_.SetTensorB(wGM_[0], false);
            mm_.IterateAll(yGM_[m0 * N_]);
        }
        mm_.End();
    }
...
};
```

host 的 tiling 必须按真实 `(M_tile, N, K)` 生成并缓存：

```cpp
// tiling cache keyed by (device, M, N, K, transB)
const at::Tensor &get_tiling(const at::Tensor &ref, int64_t M, int64_t N, int64_t K, int64_t transB)
{
    static std::mutex mtx;
    static std::map<std::tuple<int, int64_t, int64_t, int64_t, int64_t>, at::Tensor> cache;
    const auto key = std::make_tuple(ref.get_device(), M, N, K, transB);
    std::lock_guard<std::mutex> lock(mtx);
    auto it = cache.find(key);
    if (it == cache.end()) {
        it = cache.emplace(key, make_tiling(ref.options(), transB, M, N, K)).first;
    }
    return it->second;
}
```

带 bias 的 out_proj（vendor Linear 的 bias 在 fixpipe 里加 fp32）：

```cpp
// tiling: mm.SetBias(true); mm.SetBiasType(TPosition::GM, CubeFormat::ND, DataType::DT_FLOAT);
mm_.SetOrgShape(mcur, N, K);
mm_.SetSingleShape(mcur, N, K);
mm_.SetTensorA(aGM_[m0 * K], false);
mm_.SetTensorB(wGM_[0], false);
mm_.SetBias(bGM_);          // GlobalTensor<float>
mm_.IterateAll(yGM_[m0 * N]);
```

规则：

1. A/B 都放 GM，C 放 GM fp32，让 cube 经 L1 流式读取、L0C 全 K 累加；
2. 每次 `IterateAll` 的 K 用完整 K；不要为了“省 UB”把 K 切块后在 UB 里加；
3. tiling 按真实 K 生成，M/N 用 tile 的实际上界（如 MT=128, NT=64）；
4. bias 用 GM float，tiling 打开 `SetBias(true)` 并设 `SetBiasType(GM,ND,DT_FLOAT)`。

**边界（必须与上面的成功结论同时读）**：本路线在本 trace 中只在 NN（B 为 `[K,N]`）的 Linear 形状、**N≤64 且对齐**时验证到逐位；`N>tile` 的 GM-fed NN 在 FIA 上整表错误（修 B 偏移/`SetTensorB`/orgN 均无效），见 [MatmulImpl transB=0 预转置 B 路径输出全错](../runtime/matmulimpl_transb0_pretransposed_b_failure.md)。不得据此宣称 GM-fed NN 通用可用；大 N 应改用 NT（B 预转置）或回退 UB-staged。这与上文「负结果：GM/ND 操作数的 MatmulImpl 不保证复现 vendor bmm 累加序」不矛盾：那段针对 attention bmm（大 N、逐位敏感的 fp16 输出、tiling 游走）；本路线是 Linear 形状、N≤64/对齐、下游为宽容差 fp32 输出，二者 shape/敏感度不同，不能互相外推。

### 路线 C：2-D `matmul(fp16, fp16, out=fp32)`（逐位一致；3-D/4-D 报 expected dtype Half）

#52 MUSEAttention / #53 MobileViTAttention 的迁移中，探针验证 `torch.matmul(fp16, fp16, out=fp32)` 的可用性：

```text
2D out=fp32 OK
  maxabs vs fp32 matmul: 0.0
  maxabs vs fp16sim: 5.7220458984375e-06
3D failed: RuntimeError expected dtype Half but got dtype Float
4D out=fp32 failed: RuntimeError expected dtype Half but got dtype Float
```

2-D 的 `out=fp32` 与 golden 的 fp32 matmul **逐位一致**（maxabs=0.0）；带 batch 维（3-D/4-D）时 torch_npu 要求 out 为 fp16，传 fp32 直接报 `expected dtype Half but got dtype Float`。真实算子上，#53 的 qkv 线性层（M=33280、K=384、N=1536）与 golden `F.linear` 逐位一致（`diff maxabs 0.0 meanrel 0.0`）；改用 fp16 输出再 cast 回 fp32 则差 maxabs 9.77e-4。

探针（verbatim）：

```python
# /tmp/s3probe/probe_out32b.py
import torch, torch_npu
torch.manual_seed(0)
a=torch.randn(20,64); b=torch.randn(64,64)
a16=a.half().npu(); b16=b.half().npu(); c32=torch.empty(20,64,dtype=torch.float32).npu()
try:
    torch.matmul(a16,b16,out=c32); torch.npu.synchronize(); print("2D out=fp32 OK")
    ref=torch.matmul(a.npu(),b.npu())
    print("  maxabs vs fp32 matmul:", (c32-ref).abs().max().item())
    sim=torch.matmul(a.half().float(), b.half().float())
    print("  maxabs vs fp16sim:", (c32.cpu()-sim).abs().max().item())
except Exception as e:
    print("2D failed:", type(e).__name__, str(e)[:200])
# 3D batch
q=torch.randn(8,17,64); k=torch.randn(8,64,29)
q16=q.half().npu(); k16=k.half().npu(); o=torch.empty(8,17,29,dtype=torch.float32).npu()
try:
    torch.matmul(q16,k16,out=o); torch.npu.synchronize(); print("3D out=fp32 OK")
    r=torch.matmul(q.npu(),k.npu()); print("  maxabs", (o-r).abs().max().item())
except Exception as e:
    print("3D failed:", type(e).__name__, str(e)[:200])
```

host helper 与调用点（verbatim，来自 #53 host）：

```cpp
at::Tensor mm32(const at::Tensor &a, const at::Tensor &b)
{
    at::Tensor out = at::empty({a.size(0), b.size(1)}, a.options().dtype(at::kFloat));
    at::matmul_out(out, a, b);
    return out;
}

// per-layer qkv / out / ff1 / ff2：
at::Tensor qkv = mm32(a.view({b * p * n, dim}).to(at::kHalf), qkv_w[l]);  // [M, 3*inner]
...
y = y + (mm32(o.to(at::kHalf), out_w[l]) + out_b[l]).view({b, p, n, dim});
f = at::silu(mm32(f.view({b * p * n, dim}).to(at::kHalf), ff1_w[l]) + ff1_b[l]);
y = y + (mm32(f.to(at::kHalf), ff2_w[l]) + ff2_b[l]).view({b, p, n, dim});
```

Python 侧权重预转置/预 cast（verbatim）：

```python
def prep_t(name, t):
    # keyed by object identity + data_ptr; the original tensor is kept
    # alive by the cache entry, so the address cannot be recycled.
    return self._prep(("t", id(t), t.data_ptr()),
                      lambda: t.detach().permute(0, 2, 1).contiguous().to(torch.float16))
```

Q1 探针进一步验证显式 fp16 操作数 + fp32 输出与 fp32 `F.linear` 逐位相同（verbatim，取自 `matmul_semantics_probe.py`）：

```python
# ---- Q1: fp32 matmul vs fp16-in/fp32-out ----
for (M, K, N) in [(26928, 192, 1024), (11968, 512, 192), (748, 16 * 512, 1024)]:
    x32 = (torch.randn(M, K, dtype=torch.float32) * 2).npu()
    w32 = (torch.randn(N, K, dtype=torch.float32) * 0.1).npu()
    y32 = torch.nn.functional.linear(x32, w32)                        # fp32 semantics
    out32 = torch.empty(M, N, dtype=torch.float32, device=dev)
    x16 = x32.half()
    w16 = w32.half()
    torch.matmul(x16, w16.t(), out=out32)                              # fp16 ops, fp32 out
    d = (out32 - y32).abs()
    print(f"Q1 M={M} K={K} N={N}: fp32-vs-fp16/fp32out maxabs={d.max().item():.3e} "
          f"bit_eq={(out32==y32).all().item()}")
```

三组形状均为 `maxabs=0.000e+00 bit_eq=True`。拼接实现的线性 helper（verbatim）：

```python
    @staticmethod
    def _linear(x2d, w, b, w16, b16, fp32_out):
        """x2d: (M,K) contiguous; w: (N,K); b: (N,) or None."""
        if fp32_out:
            out = torch.empty((x2d.shape[0], w.shape[0]), dtype=torch.float32,
                              device=x2d.device)
            xh = x2d if x2d.dtype == torch.float16 else x2d.half()
            torch.matmul(xh, w16.t(), out=out)
            if b is not None:
                out += b
            return out
        if x2d.dtype == torch.float16 and w.dtype != torch.float16:
            # bf16 case: weights live in bf16, compute in fp16 copies
            return F.linear(x2d, w16, b16)
        return F.linear(x2d, w, b)
```

要点：权重预转置 + 预 cast 一次并缓存；激活进入 GEMM 前 reshape 成 2-D；3-D/4-D attention matmul 保留普通 fp32 matmul（内部仍 fp16 操作数、fp32 输出）。bias 不折进 matmul（310P 没有 fp32-out 的带 bias 接口；`out += b` 是 fp32 逐元素加，实测与 golden 一致）。相对代价（来源平台：310p，参照路线：fp32 `F.linear`）：f16→f32out 快 1.1–1.6×，f16→f16out 快约 2.3×，但 fp16 输出与 fp32 门不兼容。#53 的 9-case 子集 1.03× 是相对同一 benchmark 的忠实 compose 标杆的组合口径，包含其他结构差异，单项贡献未隔离。

### 路线 D：eager fp32 matmul/conv = fp16 操作数 + fp32 累加（CPU 参考须同舍入模拟）

另一条 310P 轨迹把 device eager fp32 算子与三种 CPU 参考对比（元组为 max_rel, mean_rel, max_abs），工具输出原文：

```text
matmul fp32 dev vs fp64: (2.0704809184768966, 0.002320162716508951, 0.02887746990008111)
matmul fp32 dev vs fp16-sim: (0.0002861088066433822, 3.795422675817323e-07, 1.1206400813534856e-05)
bmm4d fp32 dev vs fp64: (0.7760498389313696, 0.0014112847344792286, 0.011524162019818762)
bmm4d fp32 dev vs fp16-sim: (0.0007272400315225497, 1.6889089851174692e-07, 2.489658072590828e-06)
conv2d 1x1 fp32 dev vs fp64: (201.68921976030637, 0.007888621263823017, 0.010674771831030938)
conv2d 1x1 fp32 dev vs fp16-sim: (0.7061108069536622, 0.00013076257094944745, 0.0004875295562669635)
conv2d 3x3 fp32 dev vs fp64: (7.071939264876287, 0.002311627202272933, 0.02886514148443986)
conv2d 3x3 fp32 dev vs fp16-sim: (0.0014114129592457426, 4.097588946334532e-07, 2.1091254893690348e-05)
```

benchmark 的 `npubench-precision/v1` 比较器进一步确认：`fp16in/fp32acc-sim` 与 device 同舍入类（dw mid matched=1.0000 maxabs=0.0；bmm matched=0.9994 maxabs=7.63e-6），纯 fp32 模拟则 matched=0.17–0.25、viol 数千。softmax / sigmoid / SiLU / layer_norm / exp / adaptive_avg_pool1d 是精确 fp32（maxabs 1e-7～6.1e-5），不受 fp16 操作数规则影响。

比较器级模拟函数（verbatim，来自 `probe_tol.py`）：

```python
def sim_fp16in_fp32acc(x, w, groups=1, pad=0):
    # CPU float32 accumulation of fp16-rounded operands (different order vs device)
    xh = x.half().float(); wh = w.half().float()
    return torch.nn.functional.conv1d(xh, wh, None, padding=pad, groups=groups)

def cmp(cand, ref, name, dtype=torch.float32):
    ok, m = benchmark_accuracy(cand.float().cpu(), ref.float().cpu(), dtype)
    print(f"{name}: ok={ok} matched={m['matched_ratio']:.4f} maxabs={m['max_abs_diff']:.2e} MERE={m['MERE']:.2e} viol={m['max_error_cap_violation_count']}")
```

由此得到两条 CPU 参考纪律：(1) 参考侧必须用 `x.half().float()` 的 fp16 操作数模拟，纯 fp32 参考会系统性高估候选误差；(2) “同舍入类”不等于逐位一致，不同 K 切分/累加顺序仍可能挂严格 fp32 门（probe 中 linear 31x64x128 matched 0.8841、5x512x512 matched 0.9602）。conv 的具体输出档位（Conv2D/depthwise 输出 fp32；Conv3D/ConvTranspose2d 额外 fp16 输出舍入）与 fp32 1×1 conv 不可复现的边界，见 [310P conv eager 参考的 fp16 语义四档](310p_conv_eager_fp16_reference_semantics.md)。

## 判别方法

1. **直接判操作数量化（首选）**：取两个都非平凡的操作数 A、B（不要用 1/0），在 device 上算 `gold = A @ B`；CPU 侧构造 `rnd = Q16(A) @ Q16(B)`（fp32 累加）与 `fact = 纯 fp32 A @ B`。若 `gold` 与 `rnd` 逐位相同、与 `fact` 差 ~1e-3，则参考是 fp16-internal；若 `gold` 与 `fact` 一致，则不是。`n=1`（matvec）与 `n=16`（matmul）逐位相同只能作为“走同一路径”的辅助线索，不能单独作为判据。
2. **再判输出门**：把纯 fp32 实现与 CPU fp64 比（应 ~1e-7），再与 device golden 比（若差 1e-4 量级且集中在 fp32 末态输出），即为“参考 fp16-internal”的指纹。
3. **最后判是否值得上 cube**：若 fp32 末态门是 `MERE < 2^-13` 这类紧门，向量路径的累加次序试验可以直接跳过；直接做 `C[64,Vpad] = A[64,Kpad] @ B[Kpad,Vpad]` 的裸 Mmad 探针。
4. **复现路径选择**：确认参考是 fp16-internal 后，优先裸 Mmad（可控 K 分块/舍入/同步）；若必须用高阶 `MatmulImpl`，用 `VECCALC(UB)` 操作数并把它当 `safety_fallback`；不要用 `GM/ND` 操作数做逐位复现（通过集随 tiling 游走）。

## 解决配方

### Before：向量折半列归约（数学正确，但累加次序不可复现）

```cpp
                if (!useCube_) {
                    // dv_base chunk = round16(dS) . k  (column fold inside the chunk)
                    Cast(tmp[oc], hChunk, RoundMode::CAST_NONE, m, kpad,
                         UnaryRepeatParams(1, 1, vblocks, static_cast<uint8_t>((m + 15) / 16)));
                    Mul(tmp[oc], tmp[oc], stk, m, kpad,
                        BinaryRepeatParams(1, 1, 0, vblocks, vblocks, 1));
                    for (int32_t j = 1; j <= logK_; ++j) {
                        const int32_t mm = kpad >> j;
                        Add(tmp[oc], tmp[oc], tmp[oc + mm * vpad], m, mm,
                            BinaryRepeatParams(1, 1, 1, vblocks, vblocks, vblocks));
                    }
                    if (c == 0) {
                        Adds(dvb, tmp, 0.0f, vpad);
                    } else {
                        Add(dvb[oc], dvb[oc], tmp[oc], m);
                    }
                }
```

### After：裸 Mmad 逐位复现

```cpp
    // dvn via bare Mmad: C[64,Vpad] = k_row @ round16(dS); row 0 is dvn.
    // Bit-exact with the device's own matmul (probe P7 / scripts/probe_mm_bitexact.py).
    __aicore__ inline void CubeDvn(const LocalTensor<float> &ds, const LocalTensor<float> &kR,
                                   const LocalTensor<float> &dvb)
    {
        LocalTensor<half> hTile = hBuf_.Get<half>();
        LocalTensor<half> aUb = aCubeBuf_.Get<half>();
        LocalTensor<half> l1A = l1ACube_.Get<half>();
        LocalTensor<half> l1B = l1BCube_.Get<half>();
        LocalTensor<half> l0A = l0ACube_.Get<half>();
        LocalTensor<half> l0B = l0BCube_.Get<half>();
        LocalTensor<float> co = coCube_.Get<float>();
        const uint16_t n1 = static_cast<uint16_t>(Vpad_ / 16);
        const uint16_t k1 = static_cast<uint16_t>(Kpad_ / 16);
        Cast(hTile, ds, RoundMode::CAST_NONE, Kpad_ * Vpad_);
        Cast(aUb, kR, RoundMode::CAST_NONE, Kpad_);              // row 0 = k (rows >= 1 stay 0)
        Evt<HardEvent::V_MTE3>();
        Evt<HardEvent::MTE1_MTE3>();
        for (uint32_t j = 0; j < k1; ++j) {
            DataCopy(l1A[j * 64 * 16], aUb[j * 16],
                     {64, 1, static_cast<uint16_t>(k1 - 1), 0});
        }
        for (uint32_t j = 0; j < n1; ++j) {
            DataCopy(l1B[j * Kpad_ * 16], hTile[j * 16], {static_cast<uint16_t>(Kpad_), 1,
                     static_cast<uint16_t>(n1 - 1), 0});
        }
        Evt<HardEvent::MTE3_MTE1>();
        Evt<HardEvent::MTE3_V>();   // later vector ops reuse the UB staging tile
        Evt<HardEvent::M_MTE1>();
        LoadData2dParams la(0, k1, 4, 0, 0, false, 0);   // A slice stride = 64*16 halfs = 4 fractals
        for (uint32_t i = 0; i < 4; ++i) {
            LoadData(l0A[i * k1 * 256], l1A[i * 256], la);
        }
        LoadData2dParams lb(0, n1, static_cast<uint8_t>(k1), 0, 0, true, 0);  // B slice stride = Kpad*16 halfs
        for (uint32_t i = 0; i < k1; ++i) {
            LoadData(l0B[i * n1 * 256], l1B[i * 256], lb);
        }
        Evt<HardEvent::MTE1_M>();
        MmadParams mp(64, static_cast<uint16_t>(Vpad_), static_cast<uint16_t>(Kpad_), 0, false, true);
        Mmad(co, l0A, l0B, mp);
        Evt<HardEvent::M_V>();
        DataCopyEnhancedParams enh;
        enh.blockMode = BlockMode::BLOCK_MODE_MATRIX;
        LocalTensor<float> cTmp = tmpBuf_.Get<float>();
        DataCopy(cTmp, co, {n1, 4, 0, 0}, enh);
        PipeBarrier<PIPE_V>();
        for (uint32_t j = 0; j < n1; ++j) {
            Muls(dvb[j * 16], cTmp[j * 64 * 16], 1.0f, static_cast<uint64_t>(16), 1, {1, 1, 1, 2});
        }
        PipeBarrier<PIPE_ALL>();
    }
```

调用点：

```cpp
            if (useCube_) {
                CubeDvn(ds, kR, dvb);
            }
```

### 四个必须正确的细节

1. **形状**：`C[64,Vpad] = A[64,Kpad] @ B[Kpad,Vpad]`，A 第 0 行放 `k`、其余行置零；C 的第 0 行即 `Σ_k k[k]·dS[k,:]`（= `dS^T k`）。`m=64` 固定，`Kpad` 补到 64/128；零行/零列不影响 fp32 和。
2. **`LoadData2dParams` 的 `srcStride`（A/B 两侧不同）**：A 侧 `LoadData2dParams la(0, k1, 4, ...)` 的 `srcStride` 固定 **4 个分形**（A 的 L1 块 = 64×16 half = 512B，即 PM/16=4）；B 侧 `LoadData2dParams lb(0, n1, k1, ...)` 的 `srcStride` 是 **Kpad/16**（B 的 L1 行块高 = Kpad）。两者不能互换；`Kpad=64` 时 A 的 4 与 k1 相等，会掩盖 A 侧误写 `k1` 的 bug。
3. **CO1 读出映射**：`DataCopy(cTmp, co, {n1, 4, 0, 0}, BLOCK_MODE_MATRIX)` 得到的是 `C[mf*16+r, j*16+c] = raw[j][mf][r][c]`；再用 `Muls(dvb[j*16], cTmp[j*64*16], 1.0f, 16, 1, {1,1,1,2})` 抽出第 0 行。
4. **同步链**：UB→L1 前 `V_MTE3` + `MTE1_MTE3`；LoadData 前 `M_MTE1`；Mmad→读出 `M_V`；少一条整片数据全错。末尾 `PipeBarrier<PIPE_ALL>` 给后续向量复用 UB 留边沿。

## 设计决策

- **为什么用裸 `Mmad` 而不是高阶 `MatmulImpl<>`**：不是因为它不可用——`matmul_intf.h:29` 的 `#if 2201/3510/9201` 只门控 KFC include，`matmul.h:51-70` 对所有 arch 定义 `MatmulImpl`；7 号 `conv_standard2d_v4_gemm.cpp:36/56` 就在 2002 上用 `matmul::Matmul` 且 56/56。选裸 `Mmad` 是为了直接控制 K 分块、操作数舍入与同步边沿（本卡需要逐位复现）。
- **补充（trace 观测）**：即使确认参考是 fp16-internal，复现路径也不是任意 fp16 操作数路径都等价——裸 Mmad（可控 K 分块/舍入/同步）是 `recommended_fastpath`；`VECCALC(UB)` 操作数的 `MatmulImpl` 在本 trace 中与 vendor 累加序一致但是 `safety_fallback`（软件仿真慢）；`GM/ND` 操作数的 `MatmulImpl` 为 `banned`（精度通过集随 tiling 游走，无法稳定复现 vendor bmm）。
- **为什么 `m=64` 固定**：`Mmad` 的 M 维 16 分形；用 64 行可以让 A 面板一次装下 4 个 m 分形，C 的读出也按 `nf` 分形对齐；实际只消费第 0 行。
- **为什么 Kpad 取 64/128**：`Kpad` 必须 16 对齐；64 是单块 `k1=4` 的甜点，128 覆盖 K>64 的 case（UB 238 KB < 248 KB，实测可行）。
- **为什么保留向量回退**：`KDA_CUBE_ENABLE` 是 A/B 开关；cube 路径只在需要 fp32 末态逐位复现时启用，向量路径仍用于其它输出与调试。
- **当前方案路线档位**：`recommended_fastpath`（当参考是 fp16-internal 时）。

## 系统信息

- 目标平台：Ascend310P3（DAV_2002 / dav-m200），CANN 9.0.0；kernel 直调。
- 相关文件：`op_kernel/kda_bwd.cpp`（`CubeDvn` 与向量回退）；探针 `scripts/probe_mm_bitexact.py`。
- 实现证据：`asc-devkit/include/basic_api/kernel_struct_mm.h:43-66`（`LoadData2DParams`）、`:425-470`（`MmadParams`）；`impl/basic_api/dav_m200/kernel_operator_mm_impl.h:411`（`MmadCal`）。
- 负结果轨迹文件：`310P/L4/50_HaloAttention/op_kernel/halo_attention.cpp`、`op_host/halo_attention.cpp`（`StagePatchChunk`、`make_attn_tiling`）。

## 完整代码

`CubeDvn` 已在上文逐字内联；向量回退的 `dvb` 折半列归约也逐字内联。两段代码对应开发会话中 `op_kernel/kda_bwd.cpp` 的修复后状态：CubeDvn 的 `k1` 已按 `Kpad_/16` 泛化（覆盖 Kpad=64/128），向量回退的列偏移在同轮修复中改为 `tmp[oc]`。`useCube_` 的判定在开发过程中曾短暂放宽到 `Kpad_<=128`、随后回退，最终以 `KDA_CUBE_ENABLE` 作为开关（不再按 Kpad 限制）。

负结果尝试的完整代码（`StagePatchChunk`、QK GM-fed 循环、`make_attn_tiling` 与回退命令）已逐字内联在上文「负结果」节；它是 `negative_result` 的可重建 attempt，不是推荐实现。

## 性能影响

同一算子内部相对代价（310P，标准 `msprof quick` kernel 级 `Task_Duration`）：

- cube 路径的 per-step 成本高于向量折半（多一次 Kpad×Vpad 的 L1/L0 往返与读出），但它把 `dh0` 从“部分 case 不可过”变为逐位一致；
- 相对参考实现仍为正加速（同轮 40 例全部 ≥1×；不在此列绝对加速比）；
- 参照路线：向量折半列归约；来源平台：310P。

负结果路线（GM/ND MatmulImpl）的绝对性能收益未测：改造被回退，未在干净空窗采集，因此本卡不对它给任何性能结论（来源平台：310P；证据等级：tool_observed）。

- 路线 C（batch3 trace，来源平台：310p）：相对 fp32 `F.linear` 参照，f16→f32out 快 1.1–1.6×、f16→f16out 快约 2.3×；fp16 输出会把结果舍入到 fp16，不能用于 fp32 门。
- 路线 B（batch3 trace，来源平台：310p）：GM-fed 全 K 省掉每 K 块的部分和加回与 UB 往返，但本 trace 未采集它与 VECCALC 分块路线的成对性能；不对它给性能结论。

## 预防

- 先判参考 matmul 是否 fp16-internal：用两个非平凡操作数的乘积探针（`gold` vs `Q16(A)@Q16(B)` vs 纯 fp32）；不要只靠 `n=1` 与 `n=16` 逐位相同，后者只是路径线索。
- `Kpad` 必须 16 对齐并补到 64/128；补零行/列不会改变 fp32 和。
- `LoadData2dParams.srcStride` 分 A/B 两侧：A 侧固定 4 个分形，B 侧是 `Kpad/16`；不能统一写成 `k1`。`Kpad=64` 时 A 侧两者相等，必须用 `Kpad=128` 的 case 才能暴露 A 侧误写。
- CO1 读出按 `BLOCK_MODE_MATRIX` 的 `[j][mf][r][c]` 映射，不要按行主序读。
- 四条同步边沿缺一不可；用 `Evt<HardEvent::...>` 显式给边沿，不要靠 `PipeBarrier` 猜。
- 若目标是逐位复现 vendor matmul，不要只验证“形状对/能跑”；用小样本精度门覆盖 multi-chunk/near-tie 形状。
- 把 tiling 当成与数值有关的参数：不同声明直接改变精度通过集；改 tiling 后必须重跑精度。

- 若目标是复现 vendor Linear：先在小样本上比较 `diff frac`/`max ulp`，优先 GM-fed 全 K 单次 `IterateAll`（N≤64/对齐）；大 N 的 NN 不要外推，改用 NT 或回退 UB-staged。
- 2-D `out=fp32` 先判断输出维数：只有 2-D 才用；N-D 保留普通 fp32 matmul，不要传 fp32 `out` 后把 `expected dtype Half` 当成“平台不支持 fp32 matmul”。
- 权重预转置 + 预 cast 一次并缓存，不要在热路径里做 `.t().half()`；不要用 fp16 输出再 cast 当作 fp32 matmul 的等价方案（实测差 ~1e-3）。
- CPU 参考按 `fp16in/fp32acc` 模拟（`x.half().float()` + fp32 累加），不要用纯 fp32 参考裁决 device fp32 输出。

## 验证信号

### 裸 Mmad 路线（既有轨迹）

来源：KdaBwd 310P 战役的同一条开发轨迹（单条轨迹、单次上板；证据等级 `tool_observed`/`artifact_verified`）。实现机制由 asc-devkit 固定提交 `a6a99bcf` 的头文件/impl 独立核对。

- 裸 Mmad 探针与 device 上 `dS.transpose(-2,-1) @ k` 在 **Kpad=64/128 且 K≤80** 的已验证形状上逐位相同（`maxdiff=0`）；K=128/V=100 的裸探针仍 `bit-exact=False`（maxdiff=4.198e+01），修 B 侧 srcStride 后只证明 K=80/Kpad=128 逐位。K=128 的端到端 case 由主内核精度验证，不是裸探针全形状逐位。（来源平台：310P；证据等级：tool_observed）
- 接入主内核后 `dv/dbeta` 逐位一致、`dh0` 逐位一致；KdaBwd 精度 50/50（最差 matched 0.9986 / MERE 1.5e-6）。（来源平台：310P；证据等级：artifact_verified）
- 纯向量 fp32 路径在 `dh0` 上超 `MERE < 2^-13`；七种累加次序（seq/tree/slice8/16/32/lane8/reverse）均与 device 差 1–4 ulp。（来源平台：310P；证据等级：tool_observed）
- 两操作数直接探针（K/V=64/48、64/64、24/61、128/112）：device `g = S_t @ do` 与 `r = Q16(S_t) @ Q16(do)` 四组全部 `gold-rnd=0.000e+00`、`bitexact(g,r)=True`；与纯 fp32 因式分解 `f` 的差为 6.984e-04–2.272e-03（`gold-fact`）。（来源平台：310P；证据等级：tool_observed）

- 310P/CANN 9.0.0 OutlookAttention 轨迹：三组 (M,K,N) 的 vendor fp32 `F.linear` 与 RN-fp16 操作数版 `ndiff=0, max=0.0`；自研 C-in-GM NZ GEMM 在真实 vProj stage 上 vs vendor `maxabs≈1.9e-6`、viol=0（来源平台：310p；证据等级：tool_observed）。

### 负结果补充：GM/ND MatmulImpl（HaloAttention / CANN 9.0.0，本 trace 增补）

- 各映射下的精度通过数：0/4、0/2、1/4、3/4、2/4；最优版仍有 136 个 max-error cap violation，另两版 443/797（来源平台：310p；证据等级：tool_observed）。
- 输出与 torch bmm 参考：6,127,616 个元素中 112 个差异 >1e-3（0.0018%），散布于 15 行（来源平台：310p；证据等级：tool_observed）。
- 回退到 UB/VECCALC 版本后 4/4 PASS，随后全量 50/50（来源平台：310p；证据等级：tool_observed）。

### batch3 trace 补充（三条复现路线）

- 路线 B：VECCALC K=64 分块 vs golden vendor Linear：q `diff frac 0.000418…`、`max ulp 128`；k/v `diff frac ~0.00039`；GM-fed 全 K 后 q/k/v `diff frac 0.0`、`max ulp 0.0`（来源平台：310p；证据等级：tool_observed）。
- 路线 B：out_proj GM-fed + GM fp32 bias 后 fp32 case `matched 0.9996 maxabs 1.490e-07 MERE 7.635e-07`；形状探针 `64 64 512` maxabs 2.289e-05、`128 64 2048` 7.629e-05（来源平台：310p；证据等级：tool_observed）。
- 路线 C：2-D `matmul(fp16,fp16,out=fp32)` vs golden fp32 matmul `maxabs=0.0`；vs fp16 操作数模拟 `maxabs=5.72e-6`；3-D/4-D `RuntimeError: expected dtype Half but got dtype Float`（来源平台：310p；证据等级：tool_observed）。
- 路线 C Q1 三形状（M=26928/K=192/N=1024、M=11968/K=512/N=192、M=748/K=8192/N=1024）：`fp32-vs-fp16/fp32out maxabs=0.000e+00 bit_eq=True`（来源平台：310p；证据等级：tool_observed）。
- 路线 C Q1 相对计时（参照路线：fp32 `F.linear`）：f16→f32out 快 1.1–1.6×；f16→f16out 快约 2.3×（来源平台：310p；证据等级：tool_observed）。
- 路线 C 应用：HaloAttention 35 个 device-golden case 逐位一致、OutlookAttention 50/50、GlobalFilter fp32 例 maxabs ~1e-7（来源平台：310p；证据等级：tool_observed）。
- 路线 C：#53 qkv linear（M=33280,K=384,N=1536）vs golden `F.linear` `maxabs=0.0 meanrel=0.0`；fp16-out 变体 vs golden `maxabs=9.77e-4`；#53 全量 49/49 PASS、全部 maxabs=0.0（来源平台：310p；证据等级：tool_observed）。
- 路线 D：fp32 matmul dev vs fp16 操作数模拟 max rel 2.86e-4、mean 3.80e-7、max abs 1.12e-5；dev vs fp64 max rel 2.07；conv2d 1x1/3x3 dev vs fp16 模拟 mean rel 1.31e-4 / 4.10e-7；纯 fp32 模拟 vs dev matched=0.1738、maxabs=3.01e-2、viol=5453（来源平台：310p；证据等级：tool_observed）。
- 路线 D：depthwise conv1d（无 bias）fp16-in/fp32-acc 模拟 vs dev `matched=1.0000 maxabs=0.0 viol=0`；bmm fp16 模拟 matched=0.9994、maxabs=7.63e-6；softmax/sigmoid/SiLU/layer_norm/exp/adaptive_avg_pool1d 为精确 fp32（maxabs 1e-7～6.1e-5）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- **参考是真 fp32**：若 golden 是 CPU fp64/fp32 真值，本卡的 fp16-internal 复现反而会引入 ~1e-3 误差；不要用。
- **探针退化**：任一操作数为 1/0、或只有单操作数脉冲时，操作数量化与“只量化输出”可能给出相同结果；必须用两个非平凡操作数的乘积探针。
- **输出门较松**：若纯 fp32 已能过门，cube 路径只增加成本，不必上。
- **Kpad > 128**：未验证；UB 预算（Kpad*Vpad*4 × 3 块 + 向量区）可能超 248KB。
- **`nch_ > 1` 的列分块**：本卡的 `CubeDvn` 在 `Vpad>64` 时按 `n1` 分形读出；列分块的累加偏移是另一个已修复的 bug（`tmp` vs `tmp[oc]`），不要与本卡混用。
- **跨代际**：只验证 310P；其它代际的 fp32 matmul 语义不同（未验证，推断不可迁移）。

- 上述 F.linear 等价性只验证了 Ascend310P3 + CANN 9.0.0 + torch_npu；其它平台可能走 fp32 全精度或不同内部路径。该等价性只针对 matmul/linear，softmax/pool/fold 的 fp16-internal 行为需单独验证。

- **负结果边界（GM/ND MatmulImpl）**：本 trace 只覆盖“golden 逐位对齐 vendor bmm”的 attention 类算子；对下游有 fp16 容差、或 probs 先 cast fp16 的 PV（同会话 FIA）GM-fed 可以通过。不覆盖 GM-fed 的绝对性能收益（改造被回退，未在干净空窗测到）；其他 SoC；K/窗口远大于 64 的情形。
- **负结果未决项（优先）**：GM/ND 与 VECCALC 两条 MatmulImpl 路径在 dav_m200 上的确切累加序差异（stepK/ND2NZ/K 分块）未追到指令级；下一步用最小 GM-fed GEMM probe 扫描 tiling 的 stepK/stepN 与 transB，对照 vendor bmm 的逐位输出，把机制追到 tiling 字段层面。

- **路线 B 边界**：GM-fed 全 K 的逐位一致只在 NN Linear 形状、`N≤64` 且对齐时验证；`N>tile` 的 NN 失败（见 transb0 卡）。不得把本卡结论外推为“GM-fed NN 通用可用”；大 N 需 NT 或 UB-staged。
- **路线 C 边界**：`out=fp32` 只对 2-D 输出成立；3-D/4-D 报错；`torch.bmm(..., out=fp32)` 不支持（`ERR01002 OPS invalid type`），batched bmm 需另用操作数升 fp32 或普通 fp32 matmul。预转置权重要求权重在 case 之间稳定；若每次 forward 变化，缓存收益消失。一次孤立的大 shape `out=fp32` 同步错误（并发负载下 `AclrtSynchronizeStream`）不能推断为 size 上限：同会话稍后在更大 M 上逐位成功，更像并发/设备状态 one-off。
- **路线 D 边界**：只对 dav-m200 的 eager fp16-internal 实现成立；“同舍入类”不等于逐位一致（不同 K 切分/累加顺序仍可能挂门）；conv1d depthwise 带 bias 的舍入点仍需单独确认；bf16 不适用（无硬件路径）。未决项（优先）：解释同一 fp16 模拟在不同 shape 上 matched 从 1.0 掉到 0.88。

## 坏实践

- 在向量路径里反复换累加次序，试图“凑”出 device 的 fp32 末态；七种次序都差 1–4 ulp，方向本身就错。
- 因为误读 `matmul_intf.h:29` 的 `#if` 就断言“高阶 Matmul 在 2002 不可用”；该 `#if` 只门控 KFC，通用 `MatmulImpl` 在 `matmul.h` 里对所有 arch 可用。
- 把 `LoadData2dParams.srcStride` 写成 `k1`；`Kpad=64` 时能过，`Kpad=128` 时整片错。
- 只给 `Mmad` 前同步、不给读出前 `M_V`，或漏掉 UB→L1 的 `V_MTE3`+`MTE1_MTE3`；症状是整片数据全错（maxdiff 3e4 级）。
- 只验证“形状对/能跑”就认为 GM-fed 改造成功；对逐位敏感算子必须用小样本精度门先验证，且覆盖 multi-chunk/near-tie 形状。
- 把 tiling 当成与数值无关的“性能参数”；本例中 tiling 的不同声明直接改变精度通过集。
- 在确认参考是 fp16-internal 之后，仍用 GM/ND 路径去“更快地”逼近；通过集随 tiling 游走，无法作为逐位复现路径。

- 用 UB 分块 + 向量加法累加 K，然后声称“与 vendor Linear 一致”；或只比较最终 maxabs、不比较 q/k/v 中间量的 diff frac/ulp。
- 只测 N=64 的 GM-fed NN probe 就认为 NN 可用；把 GM-fed 全 K 的 bit-exact 外推到所有 N/shape。
- 以为 2-D `out=fp32` 的写法可以套到 3-D/4-D；或把 `expected dtype Half` 当成“平台不支持 fp32 matmul”。
- 用纯 fp32 操作数的 CPU 参考去裁决 device fp32 输出，得到 matched 0.17 并误判候选错误。

## 误诊

- 第一轮把 `dh0` 的 1e-4 当成“实现精度不够”，试了 fp64 中间量、Kahan 求和、不同 tile 顺序；实际是参考本身是 fp16-internal，纯 fp32 越准越不匹配。
- 第二轮把 `n=1` 的 matvec 当成特殊 GEMV 路径，想单独优化；逐位对照显示 `n=1` 与 `n=16` 同路径（线索），之后用两操作数探针才确认 fp16-internal。
- 也曾把 `matmul_intf.h` 的 KFC `#if` 误读成“`MatmulImpl` 被 arch 门控”；后来在 7 号 v4 gemm 里看到 `matmul::Matmul` 在 2002 上 56/56，才纠正。
- 负结果轨迹：一开始把精度失败归因于“NN 路径对 N>64 不正确”或“tiling 传反”；修 tiling 交换、修 `SetOrgShape`、补 v staging 后通过数依次变化（0/2→1/4→3/4→2/4），说明单点修补不能消除根因，真正的问题是 GM/ND 路径的累加序与 vendor 不同。
- 负结果轨迹：另一个误判是“输出差异 0.0018% 很小，应该能过”；实际 MERE 按候选值归一化，近零输出会把稀疏差异放大到超门限。

- batch3 轨迹把 q/k/v 的 0.04% 差异误诊为“fp16 精度地板”：换 GM-fed 全 K 后逐位一致；把 `K=128 挂死` 误诊为“K 不能超过 64”：按真实 K 生成 tiling 后 K=512/2048 正常（证据等级：tool_observed）。
- 2-D out=fp32 探针中对照 `torch.matmul(a, b.npu())` 因 CPU/device 混用报错，一度把两件事混在一起认为 out=fp32 失败；重写探针后确认 2-D 可用、4-D 不可用（证据等级：tool_observed）。
- 路线 D 的 linear 探针曾把 `w.t()` 与 `w` 混用，出现 maxabs=124 的灾难性差异；修正后 fp16 模拟 matched=0.9576，探针错误不能当成平台结论（证据等级：tool_observed）。
