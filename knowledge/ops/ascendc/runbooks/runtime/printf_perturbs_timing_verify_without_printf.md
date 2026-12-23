---
type: "Runbook"
title: "PRINTF 扰动时序：去 PRINTF 复验再定论"
description: "kernel 侧 PRINTF 参与编译与执行、扰动指令调度与访存时序：既能掩盖真实竞态（调试构建全对、正式构建失败），也能制造幽灵异常（两打印点间未被写的 UB 值变化）。任何 PRINTF 单源结论必须先排除 binary 缓存未刷新，再以无 PRINTF 复验定论。"
tags: [task.debugging, topic.implementation.synchronization, topic.precision]
status: stable
sources: []
created_at: '2026-09-14T08:44:28Z'
updated_at: '2026-11-18T15:10:34Z'
platforms: ["950", "310p"]
---
# PRINTF 扰动时序：去 PRINTF 复验再定论

## 现象

kernel 侧 `AscendC::PRINTF` 不是无副作用的观测。在 950 + CANN 9.2.0 的两次独立排障中，它向两个相反方向扭曲结论：

**方向一：掩盖真缺陷（调试构建"全对"是假象）。** 融合算子 kernel 为修"权重被覆写"问题，第一版修复把权重加载从循环外挪进 L 循环内（每次迭代 S5 步前 `LoadNormWeight(3, hc)` + `AscendC::PipeBarrier<PIPE_ALL>()`）。随后出现典型 Heisenbug：

- 带 kernel PRINTF 的调试构建（包 CMake 里给 kernel 编译加 `-DDEBUG_KERNEL`）：F1 用例 l=0/l=1/l=2/l=3 全部中间值（statK/invRmsK/nk/nq/gate/vg/statVg/silu/out）与 C++ golden 逐步完全一致；
- 同一份代码、只去掉 PRINTF 的正式构建：6/23 用例通过（前一正式构建为 7/23）——原本通过的 E5_RawGatePos/E6_RawGateNeg 反而失败（分别 48/64、47/64 元素错），此前已失败的 F5/F7/F8 继续失败（分别 46/64、6067/6152、47/64 元素错），F2 转为通过。

同一代码、唯一变量是 kernel 内有没有 PRINTF，结果完全相反。

**方向二：制造幽灵异常（观测通道本身出错）。** 在另一算子 Normal 分支 kernel 精度排障中，按调试惯例在 l=0、hc=0 处插入 PRINTF 打印各阶段中间值：S3（value cast）后打印 `value0=0.009472`，到 S10（BcastMulRowVF）处再打印 `val=-0.031738`。两个打印点之间**没有任何指令写该 buffer**，观测值却变了，貌似 UB 数据被"神秘篡改"。当时第一反应是怀疑连续 `asc_vf_call` 之间存在 V-pipeline 同步缺失，准备全链加 `PipeBarrier` "修复"。

## 适用场景

- 工程形态：aclnn 算子仓 kernel 直调联调，arch35 `asc_vf_call`/`__simd_vf__` + MTE2（DataCopyPad）加载混合的 kernel；依赖 kernel 侧 PRINTF 打印 UB 中间值定位问题。
- API 路径：kernel 侧 `AscendC::PRINTF` 调试宏（`-DDEBUG_KERNEL`）、`AscendC::PipeBarrier<PIPE_ALL>`、`DataCopyPad` GM→UB 加载。
- 验证过的平台与 CANN 版本：950 + CANN 9.2.0。
- 适用粒度：platform_wide——"观测工具扰动被观测量"的判读规则适用于 950 上一切 kernel 侧 PRINTF 调试，与具体算子无关。
- 路线优先级：`recommended_fastpath`（判别/判读协议本身；配套修复为消除竞态源，见解决配方）。banned：据 PRINTF 单源观测直接下同步结论；把调试构建的"全对"当最终结论。
- 明确不适用/未验证场景：PRINTF 观测稳定复现且去掉 PRINTF 后输出确实变化的问题（真实缺陷，本卡判读不适用）；纯计算逻辑错误（PRINTF 不改变结果的缺陷）；指令级扰动机制未定界。`__simd_vf__` 函数体内 PRINTF 语义不兼容致观测假象是另一条独立禁用路线，见 [双 VF 融合输出非预期先排 CopyOut slot 卡](../precision/vf_fusion_output_unexpected_check_copyout_slot_not_printf.md)——区分条件：该卡是"VF 函数内根本不能用 PRINTF"，本卡是"PRINTF 可用但其时序副作用扰动观测"。

## 判别方法

对"PRINTF 一开结果就变"或"PRINTF 观测到不可能的中间状态"，按以下顺序判别，**先排除替代解释再下时序 Heisenbug 结论**：

1. **排除 binary 缓存未刷新（必做前置）**：确认对比的两次构建都真正重编并安装了 kernel（看构建日志/产物时间戳），必要时清理 kernel binary 缓存后复跑。kernel 源内的 PRINTF 增删属 device 侧源码改动，正常会改变 binary hash 触发重编；host 侧改动不进 hash、缓存复用旧 binary 的坑见 [kernel 源码改动未生效因 binary 缓存卡](../compilation/kernel_binary_cache_printf_hash_toggle.md)。本例两版结果实质不同（6/23 vs 调试构建逐项一致），本身证明跑的是两个不同 binary，排除缓存复用解释。
2. **开关宏双跑（判"掩盖真缺陷"）**：保持代码完全不变，仅切换 kernel 编译宏跑同一用例集——正式构建一次、`-DDEBUG_KERNEL`（带 PRINTF）一次，逐用例对比。
3. **基线 vs 最小干预对照（判"制造幽灵异常"）**：
   - 基线：去掉全部 PRINTF，重编译重跑，记录逐用例结果（含 mismatch 计数）；
   - 干预：保持无 PRINTF，按怀疑方向做最小干预（本例：在全部 `asc_vf_call` 与 `DataCopyPad` 之间插 `AscendC::PipeBarrier<PIPE_ALL>()`），重编译重跑；
   - 对照：逐用例比较。**完全一致 → 观测异常是 PRINTF 自身引入的扰动，不是真实数据流缺陷**；不一致 → 才认作真实缺陷继续追。
4. **原始观测**：方向一本例为非调试 6/23（E5 48/64、E6 47/64、F5 46/64 错）vs 调试构建 F1 全部中间值与 golden 逐项一致；方向二本例为无 PRINTF 基线与全链 PipeBarrier 干预逐项完全一致（数值见验证信号）。
5. **解释**：PRINTF 的执行延迟改变了 MTE2 搬运与 VF 计算的流水时序——若它掩盖了"加载尚未完成即被使用"的竞态，调试构建就会假性全对（方向一）；若它扰动的正是"打印点之间未被写过的 UB 值"的观测，就会产生宿主调试器里不可能出现的"幽灵改值"（方向二）。两种情形都不要相信带 PRINTF 的结论。

PRINTF 宏本身的用法（命名空间限定、无需单独 include）与逐段禁用二分定位见 [kernel 侧打印定位崩溃卡](kernel_printf_ascendc_macro_ascendc_dump_bisect.md)——选用条件：需要埋点缩小故障段时先用它，收结论前再回到本卡的无 PRINTF 复验。

## 根因

（机制层归因，由双跑/对照证据支持、未做指令级定界）kernel 侧 `AscendC::PRINTF` 参与 kernel 编译与执行，会改变指令调度/寄存器与访存时序：

- 方向一：循环内新增的 MTE2 权重加载与后续 VF 使用之间存在流水线竞态，PRINTF 的执行延迟恰好掩盖了该竞态；即使加载后紧跟 `PipeBarrier<PIPE_ALL>` 也未消除失败。
- 方向二：对"打印点之间未被指令写过的 UB 值"的观测被 PRINTF 自身扰动；无 PRINTF 版本中该"值变化"不复现为任何输出差异（基线与全链 PipeBarrier 干预逐项一致），证明 VF 链本身不存在同步缺陷，异常只存在于带 PRINTF 的观测通道里。

扰动到硬件层的具体机制（寄存器压力/调度差异/打印通路访存冲突）未追。

## 解决配方

判别协议的可执行形态（本例实际执行链）：

```bash
# 正式构建跑基线
cd operators && bash build.sh <pkg>
cd <pkg>/tests/aclnn && bash run.sh 2>&1 | grep -E "^Test |summary"

# 调试构建（kernel 加 -DDEBUG_KERNEL）复跑同一用例
# （在包 CMakeLists 的 kernel 编译选项中追加该宏定义后重新 build.sh）
bash run.sh 2>&1 | grep -E "^Test |summary"
```

方向二的对照干预版（形如：每个 `asc_vf_call` 与 `DataCopyPad` 之间均插 `AscendC::PipeBarrier<PIPE_ALL>()`）：

```cpp
    for(int64_t l=0;l<L_;l++) {
        // S1: CopyIn keys, Cast→fp32
        CopyInRowBf16((b*L_+l)*HC_*D_+hc*D_, 0);
        AscendC::PipeBarrier<PIPE_ALL>();
        asc_vf_call<CastBf16ToF32RowVF>((__ubuf__ float*)bufB1_.Get<float>().GetPhyAddr(),
            (__ubuf__ bfloat16_t*)bufB0_.Get<T>().GetPhyAddr(),(uint16_t)dAlignElems_,dRep_);
        AscendC::PipeBarrier<PIPE_ALL>();
        // S4: stat_k
        asc_vf_call<ReduceSumSqVF>(tmpP,(__ubuf__ float*)bufB1_.Get<float>().GetPhyAddr(),(uint16_t)dAlignElems_,dRep_);
        AscendC::PipeBarrier<PIPE_ALL>();
        ...
```

结果一致 → 判定 PRINTF 扰动，回退干预版本（保留 barrier 无收益），回到无 PRINTF 干净基线继续排障；结果不一致 → 认作真实同步/数据流缺陷，保留 barrier 版本缩小范围。

结构性修复（方向一的修复方向：消除竞态源，而不是依赖 PRINTF 的时序）：删除循环内的 `LoadNormWeight(3, hc); AscendC::PipeBarrier<PIPE_ALL>();`，改为循环外一次性 DataCopyPad 预加载到专用 `w1Buf_`。该修复针对的原始根因（共享权重 buffer 被后加载覆写）完整闭环见 [融合 kernel 共享权重 UB buffer 被后加载覆写卡](../precision/fused_kernel_shared_weight_ub_buffer_later_load_overwrites.md)——选用条件：多份权重共用一个 wBuf_、后一次加载覆写前值时。

```cpp
// Before（循环内每次迭代重载，Heisenbug 源）
// S5: normed_k→B2 (reload norm1_weight — wBuf_ is shared with w2/wc, overwritten each iter)
LoadNormWeight(3, hc);
AscendC::PipeBarrier<PIPE_ALL>();
asc_vf_call<RmsNormRowVF>((__ubuf__ float*)bufB2_.Get<float>().GetPhyAddr(), ...);

// After（循环外一次性预加载专用 buffer，循环内直接使用）
// ProcessOneBhc 开头：
{ AscendC::DataCopyExtParams e; e.blockCount=1; e.blockLen=(uint32_t)(D_*4); e.srcStride=0; e.dstStride=0; e.rsv=0;
  AscendC::DataCopyPadExtParams<float> p; p.isPad=(D_%8!=0); p.leftPadding=0; p.rightPadding=0; p.paddingValue=0;
  AscendC::DataCopyPad(w1Buf_.Get<float>(), gmIn_[3].template ReinterpretCast<float>()[hc*D_], e, p); }
// S5（循环内，无任何加载）：
// S5: normed_k→B2 (w1 in dedicated w1Buf_, never overwritten by w2/wc)
asc_vf_call<RmsNormRowVF>((__ubuf__ float*)bufB2_.Get<float>().GetPhyAddr(),
    (__ubuf__ float*)bufB1_.Get<float>().GetPhyAddr(),invRmsK,
    (__ubuf__ float*)w1Buf_.Get<float>().GetPhyAddr(),(uint16_t)dAlignElems_,dRep_);
```

## 设计决策

- 选"开关宏双跑 / 基线 vs 最小干预对照"而不是"相信单次 PRINTF 观测直接改代码"：单源观测无法区分"被观测量异常"与"观测通道异常"，成对对照一次即可证伪。
- 全链 PipeBarrier 只用作**一次性判别探针**而非保留方案：本轮证明其对正确性结果零效果后即知它是噪音；长期保留全链 barrier 会破坏"VF 链中间无 sync"的流水设计（性能代价未量化，不作为结论）。
- 方向一的修复选"消除竞态源"（移出循环、专用 buffer）而不是"靠 PRINTF 或加 barrier 维持掩盖"：结构性修复在任何构建形态下都成立。

## 预防

- kernel 侧 PRINTF 结论入档前必须过"无 PRINTF 复验"：任何只在带 PRINTF 版本中出现的异常（或只在带 PRINTF 版本中消失的失败），先假定是扰动。
- 一次只保留一个观测通道（PRINTF 与 Dump 不同时开），减少扰动叠加。
- 调试结束移除全部 PRINTF 后做终态复跑，确认观测期结论仍成立；PRINTF 在 TTK 评测下只进 plog、且留在紧同步循环里本身会破坏正确性的收尾纪律，见 [AscendC PRINTF 路由卡](ascendc_printf_plog_routing.md)。

## 系统信息

- 硬件/软件：Ascend950PR 单卡，CANN 9.2.0。
- 相关文件：operators/\<pkg>/op_kernel/arch35/bench_harness_engram_gate_fusion_kernel.h（Phase A 循环内 PRINTF 的插入与移除处）（路径按语料脱敏策略泛化）。

## 验证信号

以下信号来自两次独立排障会话的上板实测（同轮构建、逐轮重编运行）。

方向一（掩盖真缺陷，循环内重载权重版代码）：

- 循环内重载版 + 非调试构建：6/23，E5 48/64、E6 47/64、F5 46/64 元素错（来源平台：950；证据等级：tool_observed）。
- 循环内重载版 + 调试构建（PRINTF）：F1 用例 l=0..3 全部中间值与 golden 一致（来源平台：950；证据等级：tool_observed）。
- 改为循环外专用 buffer 预加载后 + 非调试构建：12/23，E5/E6/F5/F8 恢复 PASSED，F1 PASSED（来源平台：950；证据等级：tool_observed）。

方向二（制造幽灵异常）：

- 带 PRINTF 观测到的异常：S3 后 `value0=0.009472`，S10 处 `val=-0.031738`，两打印点间无写入（来源平台：950；证据等级：tool_observed）。
- 无 PRINTF 基线：7/23 通过，F1 38/64 differ、F2 3/8 differ、F6_DecodeL1ConvState PASSED、E3-E7 PASSED（来源平台：950；证据等级：tool_observed）。
- 无 PRINTF + VF 链间全插 `AscendC::PipeBarrier<PIPE_ALL>()`：7/23 通过，F1 38/64 differ、F2 3/8 differ、F6 PASSED、E3-E7 PASSED——与基线逐用例完全一致，同步假设被证伪（来源平台：950；证据等级：tool_observed）。

## 失效边界

- 本卡结论限于"异常只出现在 PRINTF 观测中/只在去掉 PRINTF 后暴露"的情形；若去掉 PRINTF 后输出仍异常，属真实缺陷，本卡判读不适用。
- 方向一证明的是判别方法与修复方向；竞态的指令级机制（哪条加载与哪条使用相竞态、PipeBarrier 为何不够）未定界。"PRINTF 掩盖"在带异步 MTE 搬运与 VF 流水的 kernel 上有普遍参考意义，但掩盖程度因 kernel 结构而异，不能反推"PRINTF 下全对 = 代码正确"。
- PRINTF 具体通过何种机制扰动观测未追到硬件层；不同 CANN 版本的 PRINTF 实现扰动幅度可能不同，本卡验证于 950 + CANN 9.2.0（其他平台未验证，推断可迁移）。
- "全链 PipeBarrier 无性能收益/代价"未量化：本轮只证明其对正确性结果零影响，性能影响未测。

**未决项**：

- 优先项：把 PRINTF 扰动追到机制层（对比有无 PRINTF 两版 kernel 的编译产物/调度差异），本卡仅在结果层证伪/证实。
- 方向一竞态的指令级定界（用逐条 MTE 同步原语或指令级 profiling 复现）未做；`PipeBarrier<PIPE_ALL>` 与更细粒度同步原语能否等价替代"移出循环"未验证。
- 全链 PipeBarrier 的性能代价未量化，如有后续性能测试可补成对相对对比。
## 坏实践

- 据单次 PRINTF 观测断言 VF 链同步缺失并全链加 PipeBarrier——无效修复，且会把排障方向带离真因（方向二的真因是 conv 循环 buffer 别名，另卡记录）。
- 把带 PRINTF 版本的中间值当"数据证据"写进分析结论，不标注观测通道已被扰动。
- 在调试构建下继续按数值/公式问题比对中间值——调试构建下根本复现不出失败，定位方向应立即转为"时序/同步"。
- 未确认 binary 确已刷新就把"两次结果不同/相同"归因于代码差异。

## 误诊

- 方向一会话一度怀疑是数值/公式问题而在调试构建下比对中间值——调试构建全对，方向错误；正确动作是切换构建形态复现失败。
- 方向二第一反应"连续 asc_vf_call 之间缺 V 同步、设计文档被推翻"——被无 PRINTF 基线 vs 全链 PipeBarrier 干预的逐项一致对照证伪；异常只在 PRINTF 观测通道里存在。

---

## 本 trace 增量：device printf代码生成触发brief-dump

### 适用场景
- 工程形态：dav-m200 torch-extension 向量 kernel 的 device printf 调试。
- API 路径：`printf` 条件分支、E5-only/Process-skip 二分、`aic_err_brief_dump`。
- 验证过的平台与 CANN 版本：本增量为 Ascend310P3（dav-m200 / NpuArch 2002）+ CANN 9.0.0；frontmatter 同时保留旧卡已验证的 950 + CANN 9.2.0。
- 适用粒度：`platform_wide`。
- 路线优先级：`banned`。
- 明确不适用 / 未验证场景：其他 kernel 模板和其他 CANN 版本未验证；不是主张所有 printf 都必然触发。

### 现象
FFN epilogue 数值已恢复后，每次 launch 仍打印 8 核 DumpHead，并带来明显固定开销。逐步跳过 store、整个 Process、乃至 Init（E5-only）都没有消除；补 workspace 参数也无效。只有从源码中彻底删除条件 printf 后，DumpHead 归零。

### 失败路线
实际调试尝试是在 `RunBlock` 保留 `if (debug > 0) printf(...)`。即使后续把 Process/Init 全跳过，该函数仍进入同一个编译单元。下面是从该尝试形态恢复的完整函数：

```cpp
__aicore__ inline void RunBlock(int64_t b)
    {
        const int64_t colBlocks = (nDst + BC - 1) / BC;
        if (debug > 0) {
            printf("[epi] blk=%d b=%d colBlocks=%d r0=%d c0=%d rows=%d cols=%d\n",
                   static_cast<int>(GetBlockIdx()), static_cast<int>(b), static_cast<int>(colBlocks),
                   static_cast<int>((b / colBlocks) * RB), static_cast<int>((b - (b / colBlocks) * colBlocks) * BC),
                   static_cast<int>(m), static_cast<int>(nDst));
        }
        const int64_t r0 = (b / colBlocks) * RB;
        const int64_t c0 = (b - (b / colBlocks) * colBlocks) * BC;
        const int64_t rows = (m - r0) < RB ? (m - r0) : RB;
        const int64_t cols = (nDst - c0) < BC ? (nDst - c0) : BC;
        const int64_t elems = rows * cols;

        if (debug == 6) {
            Duplicate(g16, static_cast<half>(0.5f), static_cast<int32_t>(TILE));
        } else {
            LoadRows(g16, r0, c0, rows, cols);
        }
        Cast(g32, g16, RoundMode::CAST_NONE, static_cast<uint64_t>(64),
             static_cast<uint8_t>(TILE / 64), UnaryRepeatParams{1, 1, 8, 4});   // fp16 -> fp32

        if (hasBias) {
            PipeBarrier<PIPE_ALL>();
            DataCopy(biasT, bGm[c0], static_cast<int32_t>(cols));
            SetFlag<HardEvent::MTE2_V>(evM2V);
            WaitFlag<HardEvent::MTE2_V>(evM2V);
            PipeBarrier<PIPE_ALL>();
            for (int64_t rr = 0; rr < rows; ++rr) {
                Add(g32[rr * BC], g32[rr * BC], biasT, static_cast<int32_t>(cols));
            }
        }

        ApplyAct(elems);

        if (glu) {
            LoadRows(u16, r0, c0 + nDst, rows, cols);
            Cast(u32, u16, RoundMode::CAST_NONE, static_cast<uint64_t>(64),
                 static_cast<uint8_t>(TILE / 64), UnaryRepeatParams{1, 1, 8, 4});
            Mul(g32, g32, u32, static_cast<int32_t>(elems));
        }

        if (debug < 3) {
            LocalTensor<half> o16 = oQue.AllocTensor<half>();
            Cast(o16, g32, RoundMode::CAST_NONE, static_cast<uint64_t>(64),
                 static_cast<uint8_t>(TILE / 64), UnaryRepeatParams{1, 1, 4, 8});   // fp32 -> fp16
            oQue.EnQue(o16);
            o16 = oQue.DeQue<half>();
            // GM WRITE: row gap goes in the DSTSTRIDE slot (ol_415 asymmetry)
            DataCopy(dstGm[r0 * nDst + c0], o16,
                     DataCopyParams{static_cast<uint16_t>(rows), static_cast<uint16_t>(cols / 16),
                                    static_cast<uint16_t>(0), static_cast<uint16_t>((nDst - cols) / 16)});
            oQue.FreeTensor(o16);
            PipeBarrier<PIPE_MTE3>();   // block-boundary MTE3 drain
        }
    }
```

客观 A/B：`debug=3`（跳 store）、`debug=1`（跳 Process）、`debug=9`（连 Init 也跳过）均为 `dumphead=8`；`printf removed: True` 后为 `dumphead=0`，同一数值子集继续通过。

### 根因
在此编译环境中，device printf 的代码生成本身与 `aic_err_brief_dump` 触发相关，运行时是否进入分支不是可靠判据。继续调整执行路径无法消除一个编译期引入的副作用。

### 设计决策
该调试路线判为 `banned`：需要排障时使用 GM dump、输出张量或独立探针，不将条件 printf 留在生产编译单元。不是简单把 debug 设为 0，而是源码删除后重建。

### 系统信息
CANN 9.0.0 / Ascend310P3；`ffn_epi_310p.cpp::RunBlock`。`SetSysWorkspace` 对照未改变 DumpHead，故不是本卡根因。

### 预防
- DumpHead 排查加入“删除 printf 代码本身”的 A/B，不只关闭分支。
- 性能测量前检查编译单元没有遗留 device printf。
- 用独立输出探针替代生产 kernel 内打印。

### 验证信号
来源为同一 epilogue 的逐阶段跳过与 printf 删除实验。
- 跳 store、Process、Init 三种形态均观察到 8 条 DumpHead（来源平台：310p；证据等级：tool_observed）。
- 删除 printf 后 DumpHead=0，数值子集 10/10 通过（来源平台：310p；证据等级：tool_observed）。

### 失效边界
只覆盖此 CANN/编译单元组合，未证明其他 printf 形式同样触发。未决项：若必须使用 printf，需独立最小 kernel 复现并确认编译器机制。其他平台未验证，推断可迁移。

### 坏实践
认为 `if(debug>0)` 不执行就没有 printf 副作用，或把 DumpHead 当成业务 kernel 的正常输出忽略。

### 误诊
曾怀疑 workspace 缺失和 Init 内某个 API；E5-only 仍触发排除了这些运行时路径。
