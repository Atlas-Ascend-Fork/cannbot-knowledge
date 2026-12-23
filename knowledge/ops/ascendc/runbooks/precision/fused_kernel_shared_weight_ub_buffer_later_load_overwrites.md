---
type: "Runbook"
title: "共享权重buffer被覆写致l≥1误用wc"
description: "融合kernel多权重共用一个UB buffer，循环内后加载的权重覆写先加载的，l≥1迭代用错权重致近100% bitwise不一致；判别信号是首迭代对、后续全错且逐元素比值恒等于两权重之比；修复为专用w1Buf_循环外一次性预加载。"
tags: [task.debugging, topic.compute.normalization, topic.memory]
status: stable
sources: []
created_at: '2026-09-14T08:44:28Z'
updated_at: '2026-11-18T15:13:09Z'
platforms: ["950", "310p"]
---

# 共享权重buffer被覆写致l≥1误用wc

## 现象

在一个 7 步融合算子（RMSNorm → 点积门控 → 广播乘 → 因果空洞深度卷积 → SiLU 残差，bf16 输入、fp32 内部计算、bitwise_equal 精度标准）的 Ascend C kernel（arch35，asc_vf_call/__simd_vf__ 行函数风格）联调中：ACLNN ST 23 用例只通过 7 个，其中大 shape 用例 M1/M3/M5/D3 近 100% 元素 bitwise 不一致（8388608/8388608 全错），F1 小用例 38/64 元素错。kernel 可正常运行、无任何报错——静默算错。

用 kernel 侧 PRINTF（DEBUG_KERNEL 宏）逐步 dump 中间量、与测试侧 C++ golden 参考实现的 DEBUG_GOLDEN 打印逐行对比，二分定界后发现特征性形态：

- F1 用例 l=0（首个 L 迭代）：statK/invRmsK/nk/gate/silu/out 全部中间值与 golden 一致；
- 从 l=1 起 normed_keys 开始错：kernel `nk[0]=0.018705` vs golden `nk[0]=0.020696`，而同一行的 `statK=0.020881` 完全一致——说明 keys 数据和统计量都对，是"归一化乘的权重"错了；
- 逐元素比值恒定：`0.018705/0.020696 = 0.9038`，恰好等于 `wc[0]/w1[0] = 0.06299888/0.06970517 = 0.9038`——S5 步读到的不是 norm1_weight(w1) 而是 conv_norm_weight(wc)。

## 适用场景

- 工程形态：aclnn 算子仓（operators/\<pkg>/op_kernel/arch35）Kernel 直调 ST 联调，多权重融合 kernel。
- API 路径：AscendC `TBuf<TPosition::VECCALC>` + `DataCopyPad`（GM→UB 权重加载）+ `asc_vf_call<VF>`（__simd_vf__ 行函数）。
- 验证过的平台与 CANN 版本：950（arch35/DAV）+ CANN 9.2.0；新增 phase alias 补充验证于 Ascend310P3 + CANN 9.0.0。
- 适用粒度：operator_family——任何"L 循环内多步复用同一块共享 UB 权重 buffer"的融合 kernel。
- 路线优先级：recommended_fastpath（专用 buffer 循环外预加载）。
- 明确不适用/未验证场景：权重只在循环外使用一次的 kernel；循环内每迭代确实要换权重的场景（需另行设计加载-使用同步，本卡方案不覆盖）；其他平台未验证；310P 仅覆盖新增补充中的 phase alias 路径。

## 根因

norm1_weight(w1) 只在 ProcessOneBhc 开头加载一次到共享的 `wBuf_`，但 L 循环体内的后续步骤（S7 加载 w2、S12 加载 wc）复用同一 `wBuf_` 并覆写其内容，导致 l≥1 迭代里 S5 读到的是 wc 而不是 w1。

单句归因：多个权重张量共用一个 UB buffer，循环内后加载者覆写先加载者。

与库内『写入破坏后续读取』族卡的区分：[FP16 half 就地覆写 x1 破坏 y_second 读依赖](fp16_half_x1_y_second.md) 与 [Abs 原地取绝对值后量化丢符号致 int8 坍缩](abs_inplace_overwrites_signed_source_before_quant.md) 是同一条指令 dst==src 的逐元素别名；本卡没有任何单条指令读写同址——是多个权重张量共用一个加载 buffer、循环内后加载者覆写先加载者的跨迭代生命周期错配。

## 判别方法

1. 现象形态："l=0 全对、l≥1 起全错" → 优先怀疑循环体内 buffer 被覆写/复用，而不是公式实现。
2. 逐元素比值探针：对首个出错迭代的出错中间量计算 `kernel值/golden值`，若比值逐元素恒定且等于两个候选权重张量对应元素之比，即可锁定"用错权重"及具体是哪两个权重。
3. 统计量对而归一化输出错（statK 一致、nk 不一致）→ 错在"乘权重"这一步，不在数据搬运和 reduce。

## 解决配方

Before（问题代码形态，S5 使用共享 wBuf_，ProcessOneBhc 开头一次性加载后被循环内 S7/S12 覆写）：

```cpp
// 成员：所有权重共用 wBuf_
AscendC::TBuf<AscendC::TPosition::VECCALC> bufB0_, bufB1_, bufB2_, tmpBuf_, wBuf_, convWBuf_, ...;

// ProcessOneBhc 开头（循环外）加载 w1 一次
LoadNormWeight(3, hc);   // 载入 wBuf_
...
for(int64_t l=0;l<L_;l++) {
    ...
    // S5: normed_k→B2 —— 此处 wBuf_ 已被上一迭代的 S7(w2)/S12(wc) 覆写
    asc_vf_call<RmsNormRowVF>((__ubuf__ float*)bufB2_.Get<float>().GetPhyAddr(),
        (__ubuf__ float*)bufB1_.Get<float>().GetPhyAddr(),invRmsK,
        (__ubuf__ float*)wBuf_.Get<float>().GetPhyAddr(),(uint16_t)dAlignElems_,dRep_);
    ...
}
```

After（专用 w1Buf_，循环外一次性加载，永不被覆写）：

```cpp
// 1) 成员声明：新增专用 w1Buf_
AscendC::TBuf<AscendC::TPosition::VECCALC> bufB0_, bufB1_, bufB2_, tmpBuf_, wBuf_, w1Buf_, convWBuf_, convWTBuf_, lookbackBuf_, convStateBuf_, saveRowBuf_, csOutBuf_;

// 2) Init 中分配
pipe_->InitBuffer(tmpBuf_,256); pipe_->InitBuffer(wBuf_,rb);
pipe_->InitBuffer(w1Buf_,rb);  // dedicated norm1_weight buffer (never overwritten)

// 3) ProcessOneBhc 开头一次性加载 w1（所有 l 迭代共用）
template <typename T, int isEmpty>
__aicore__ inline void BenchHarnessEngramGateFusionKernel<T, isEmpty>::ProcessOneBhc(int64_t b, int64_t hc) {
    // Load norm1_weight into dedicated w1Buf_ (never overwritten, used by all l iterations)
    { AscendC::DataCopyExtParams e; e.blockCount=1; e.blockLen=(uint32_t)(D_*4); e.srcStride=0; e.dstStride=0; e.rsv=0;
      AscendC::DataCopyPadExtParams<float> p; p.isPad=(D_%8!=0); p.leftPadding=0; p.rightPadding=0; p.paddingValue=0;
      AscendC::DataCopyPad(w1Buf_.Get<float>(), gmIn_[3].template ReinterpretCast<float>()[hc*D_], e, p); }
    ...
}

// 4) S5 改用 w1Buf_
// S5: normed_k→B2 (w1 in dedicated w1Buf_, never overwritten by w2/wc)
asc_vf_call<RmsNormRowVF>((__ubuf__ float*)bufB2_.Get<float>().GetPhyAddr(),
    (__ubuf__ float*)bufB1_.Get<float>().GetPhyAddr(),invRmsK,
    (__ubuf__ float*)w1Buf_.Get<float>().GetPhyAddr(),(uint16_t)dAlignElems_,dRep_);
```

## 设计决策

- 为何选专用 buffer：一次 MTE2 加载、循环内零额外加载与同步开销，且从结构上消除"覆写"这一类缺陷。
- 放弃的候选：循环内每次迭代 S5 前重载 w1（`LoadNormWeight(3, hc)` + `PipeBarrier<PIPE_ALL>`）——实测在非调试构建下引入新的时序敏感失败（E5/E6/F5/F8 反而被打破），详见坏实践。
- 相对代价：多占一份 `dAlignElems_*4` 字节（32 对齐）的 UB。本算子 UB 预算内可接受。

## 预防

- 多权重融合 kernel 设计期就为"每个跨迭代使用的权重"分配独立 TBuf，禁止共享复用。
- 评审检查清单：grep 循环体内所有 `LoadNormWeight`/`DataCopyPad(... wBuf_ ...)` 写入点，确认每个读取点的数据在上一次写入后未被覆写。
- 判别口诀：首迭代对、后续迭代错 → 查循环内 buffer 覆写；逐元素比值恒定 → 查权重/系数用错。

## 验证信号

本次验证来自该融合算子 Branch-0 kernel 精度修复链中的一轮修复会话（位于环形 lookback 修复与乘法原位覆盖修复之后）：用 kernel PRINTF 与 golden 双通道 dump 二分定位，代码修复后重跑同一 ACLNN ST 测试集。

- 修复前基线：7/23 用例通过，F1 38/64 元素错，M1/M3/M5/D3 近 100% 不一致（来源平台：950；证据等级：tool_observed）。
- 定界证据：l=0 全部中间值匹配 golden；l=1 起 `nk` 比值 0.9038 = `wc[0]/w1[0]`（来源平台：950；证据等级：tool_observed）。
- 修复后：12/23 用例通过，F1_StandardPrefill / F2_ReduceD1 / F5_K1StateLen0 / F6_DecodeL1ConvState / F8_Dilation1 / E5_RawGatePos / E6_RawGateNeg 转 PASSED，E1/E2 失败元素数从 42/64、38/64 收敛到 16/64（来源平台：950；证据等级：tool_observed）。

以下来自 Ascend310P3 的原始精度输出和两组实际编辑后的连续复测；每个数值只归因于对应覆盖点。

- 初版多输出相对误差约等于或大于 1，且 `det=True`，符合稳定使用错误操作数而非随机竞态（来源平台：310p；证据等级：tool_observed）。
- K/V 与 Q/dO 交错后，dQ 相对误差降至约 `1.58e-5～3.83e-4`，而 dK/dV 仍错，证明只关闭第一组覆盖点（来源平台：310p；证据等级：tool_observed）。
- Pᵀ staging 提前后，代表性非 causal dV 从约 `1.22～1.59` 降至约 `0.16～0.48`，构建错误计数为 0（来源平台：310p；证据等级：tool_observed）。


## 失效边界

- 本卡只闭合"权重用错"这一根因；修复后仍失败的用例属其他根因（大 D 输入 cast 截断、NaN/Inf 注入等），不在本卡范围。
- UB 紧张、权重种类继续增多时，专用 buffer 方案需重新评估容量预算。
- 原专用 buffer 方案仅验证 bf16 输入 + fp32 计算通路、arch35（950）+ CANN 9.2.0；新增 load→stage 交错方案仅验证 310P 补充所述路径，其他平台未验证（推断可迁移）。

**未决项**：

- 本根因已闭环。大 D 用例的剩余失败由 __simd_vf__ 多 rep 截断根因解释，见 [单次 asc_vf_call 大 rep 覆盖截断](simd_vf_multi_rep_truncation_large_d.md)（区分：rep 循环只执行前若干轮是向量调用内部覆盖截断，与本卡跨迭代 buffer 覆写无关）。
- 链式衔接：本卡修前基线（7/23、F1 38/64）与 [VF 乘法原位覆盖源 buffer 致 bitwise 失配](vf_mul_inplace_dst_overwrites_source_bitwise_mismatch.md) 修后状态逐字吻合——该卡修掉乘法原位覆盖后暴露出本卡的权重错用；更早一环是 [卷积环形 lookback 写早于读覆盖历史状态](conv_ring_lookback_write_before_read_overwrites_history.md)。三张卡对应三个不同代码位置、不同机制的独立根因闭环，不合并。
## 坏实践

- 把"多个权重张量轮流加载进同一个 UB buffer"当作省内存的手段，同时循环体内多次读取——覆写顺序与读取顺序稍不匹配即静默算错。
- 第一次修复尝试：把权重加载挪进循环内每次迭代重载（即使加了 `PipeBarrier<PIPE_ALL>`），非调试构建下反而把原本通过的 E5/E6/F5/F8 打挂（6/23）——循环内新增 MTE2 加载会引入时序敏感问题。

## 误诊

- 最初看到 kernel `statK=0.028437` vs golden `0.020096`，误判为"测试 PRNG 差异导致 golden 与 kernel 输入不同"。实际原因是多个用例连续运行时 kernel PRINTF 输出经 host 缓冲后交错乱序，把 minimal_call_path 的输出当成了 F1 的——按数值内容（而非输出顺序）匹配各用例的 DBG 行后，F1 的 statK 与 golden 完全一致。kernel 侧 PRINTF 是缓冲乱序输出的，多用例联跑时必须按内容值匹配。
- 排除输入搬运问题的过程：keys 逐元素值与 golden 一致、statK 一致 → 排除 GM offset/DataCopy 错误，聚焦权重乘法。

## 310P 实测补充：phase alias 必须先 staging 再覆盖

### 现象

在 Ascend310P3 的 SDPA-Backward 中，为把双 pass kernel 压入 UB 预算，实现让 `vHalf=kcHalf`、`doHalf=qHalf`、`dstHalf=ptHalf` 分相位复用。初版精度输出呈现 dQ/dK/dV 多输出大相对误差且 `det=True`，不是随机竞态。

第一处代码先把 K、V 都装载到 UB，再统一 staging；由于 V 与 K 同址，V 的装载覆盖了尚未进入 L1 的 K。改为 K 装载后立即 staging、再装载 V 后，dQ 恢复到约 `1e-5～1e-4`，但 dK/dV 仍错。继续检查第二个 kernel，发现 dSᵀ 的 `Cast(dstHalf)` 也会覆盖尚未 staging 的 Pᵀ；把 Pᵀ staging 提前后，非 causal dV 又明显下降。两处是同一个“覆盖早于持久化”根因。

### 适用场景

- 工程形态：AscendC torch-extension raw-launch，UB 预算内以 phase alias 复用操作数缓冲区。
- API 路径：GM→UB Load、`StageHalfToL1`、`Cast`、`PipeBarrier`，后续由 cube GEMM 消费 L1 操作数。
- 验证过的平台与 CANN 版本：Ascend310P3，CANN 9.0.0；frontmatter 平台为 `310p`。
- 适用粒度：`operator_family`，适用于同一 UB 区域在不同计算相位承载不同逻辑操作数的实现。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：无别名的独立缓冲区；仅同步事件而未调整覆盖顺序的方案；其他平台未验证。

### 根因

共用 UB 的后一输入在前一操作数尚未 staging 到 L1 时就执行 Load 或 Cast，覆盖了前者，导致后续 GEMM 读到被替换的数据。

### 解决配方

**K/V 修前：**先连续装载，再统一 staging。

```cpp
        if (dtypeMode == 1) {
            LoadTileKeysF32(kcHalf, kGm32, kvBase, kRows, D, tmpF32);
            LoadTileKeysF32(vHalf, vGm32, kvBase, kRows, D, tmpF32);
        } else {
            LoadTileKeysHalf(kcHalf, kGm16, kvBase, kRows, D);
            LoadTileKeysHalf(vHalf, vGm16, kvBase, kRows, D);
        }
        StageHalfToL1(kL1, kcHalf, strips * SB_KTILE * 16);
        StageHalfToL1(vL1, vHalf, strips * SB_KTILE * 16);
        PipeBarrier<PIPE_ALL>();
```

**K/V 修后：**每个输入装载后立即持久化，再允许下一输入覆盖。

```cpp
        // load+stage INTERLEAVED: vHalf aliases kcHalf, so K must reach L1 before V loads
        if (dtypeMode == 1) {
            LoadTileKeysF32(kcHalf, kGm32, kvBase, kRows, D, tmpF32);
            StageHalfToL1(kL1, kcHalf, strips * SB_KTILE * 16);
            LoadTileKeysF32(vHalf, vGm32, kvBase, kRows, D, tmpF32);
            StageHalfToL1(vL1, vHalf, strips * SB_KTILE * 16);
        } else {
            LoadTileKeysHalf(kcHalf, kGm16, kvBase, kRows, D);
            StageHalfToL1(kL1, kcHalf, strips * SB_KTILE * 16);
            LoadTileKeysHalf(vHalf, vGm16, kvBase, kRows, D);
            StageHalfToL1(vL1, vHalf, strips * SB_KTILE * 16);
        }
        PipeBarrier<PIPE_ALL>();
```

Q/dO 同样从“Q、dO 全装载后再 staging”改为 Q→stage Q→dO→stage dO。

**Pᵀ/dSᵀ 修前：**`dstHalf` 的 Cast 早于 `ptHalf` staging。

```cpp
        Cast(tmpP32, ptHalf, RoundMode::CAST_NONE, static_cast<int32_t>(sElems));
        Mul(ptNz, tmpP32, ptNz, static_cast<int32_t>(sElems));
        PipeBarrier<PIPE_V>();
        Cast(dstHalf, ptNz, RoundMode::CAST_NONE, static_cast<int32_t>(sElems));
        PipeBarrier<PIPE_V>();

        LocalTensor<half> ptL1 = ptL1Que.AllocTensor<half>();
        LocalTensor<half> dstL1 = dstL1Que.AllocTensor<half>();
        StageHalfToL1(ptL1, ptHalf, sElems);
        StageHalfToL1(dstL1, dstHalf, sElems);
```

**Pᵀ/dSᵀ 修后：**先保存 Pᵀ，再写共享区域。

```cpp
        Cast(tmpP32, ptHalf, RoundMode::CAST_NONE, static_cast<int32_t>(sElems));
        Mul(ptNz, tmpP32, ptNz, static_cast<int32_t>(sElems));
        PipeBarrier<PIPE_V>();

        LocalTensor<half> ptL1 = ptL1Que.AllocTensor<half>();
        LocalTensor<half> dstL1 = dstL1Que.AllocTensor<half>();
        StageHalfToL1(ptL1, ptHalf, sElems);   // P^T halves FIRST (dstHalf aliases this region)
        Cast(dstHalf, ptNz, RoundMode::CAST_NONE, static_cast<int32_t>(sElems));
        PipeBarrier<PIPE_V>();
        StageHalfToL1(dstL1, dstHalf, sElems);
```

### 设计决策

保留 phase alias 以满足 UB 容量，而不是退回独立大缓冲区；代价是必须显式维护“最后使用→staging→可覆盖”的生命周期。仅增加 fence 不能恢复已被覆盖的数据，因此本配方调整操作顺序，而非把它当成同步不足。

### 系统信息

- SoC / 架构：Ascend310P3 / dav-m200。
- 文件：`tx_kernel/op_kernel/arch20/sdpa_bwd_310p.h`。
- 函数：`KernelSdpaDq::ProcessTile`、`KernelSdpaDkdv::ProcessRowTile`。
- 相关 buffer：`kcHalf/vHalf`、`qHalf/doHalf`、`ptHalf/dstHalf` 及对应 L1 区域。

### 完整代码

两处独立覆盖点的修前、修后机制单元均已内联于“解决配方”，无外部附件。

### 预防

- 为每个别名缓冲区写出生命周期表：最后读取者、持久化位置、最早可覆盖点。
- Load→stage 交错应覆盖所有 dtype 分支；不能只修 fp32 或只修 fp16 分支。
- Cast 也算覆盖写入，不能只审计 GM→UB Load。
- 精度回绿一部分输出后继续检查剩余别名点，不能把第一处修复当作全部闭环。

### 失效边界

- 本卡不证明 phase alias 在所有 tiling 下都能装入 UB；容量需要 host 镜像预算另行验证。
- 修后仍有逐 lane 与 causal 的独立错误，不能用本卡宣称全量精度通过。
- 其他平台未验证，推断可迁移的是生命周期审计方法，而不是具体 buffer 地址。
- 未决项：把各类 UB 别名及最后读取点纳入构建期静态检查，避免后续优化重新引入覆盖。

### 坏实践

把 UB 复用理解成“只要不同计算阶段使用就天然安全”，或只添加 `PipeBarrier` 而不调整写入顺序，都会保留覆盖错误。先 load-load、再 stage-stage 与别名直接冲突。

### 误诊

初版 `det=True` 被用来排除数据布局问题是不正确的；确定性使用被覆盖的 K 或 Pᵀ同样会逐位确定地产生错误输出。
