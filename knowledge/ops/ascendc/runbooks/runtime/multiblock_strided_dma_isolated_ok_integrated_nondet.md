---
type: "Runbook"
title: "多块跨步 DMA 隔离可用、集成循环即失稳"
description: "跨步 MTE2 载入与跨步 MTE3 写出放进同一循环复用 UB 后重复前向不再 bit-exact；隔离探针各形态稳定，只有缺屏障能复现同一签名，机制未定位。"
tags: [task.debugging, topic.data_movement.data_copy, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---
# 多块跨步 DMA 隔离可用、集成循环即失稳

## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上给 WeightedPermuteMLP 做 Stage-6 优化，先后有三处想把“每个 16 元素块发一条 `DataCopy`”改成“一条 `DataCopyParams{blockCount>1}` 的多块/跨步 DMA”。每次单独看参数都合法，构建也通过，但一进“重复前向”门禁就失败：

1. **NZ 行写回改成一条多块 store**（acast/meanlim/gelu/combine 共用的 `StoreRowNz`）：

```cpp
DataCopy(gm[(int64_t)g0 * mp16 * 16 + rowIdx * 16], src,
         DataCopyParams{static_cast<uint16_t>(nBlocks), 1, 0,
                        static_cast<uint16_t>(2 * mp16 - 2)});
```

   5 例正确性探针（含最大 blockCount 的一例）在第 1 例就报：

```text
[candidate 00] ERROR RuntimeError('case 0: repeated output is not bit-exact')
RuntimeError: case 0: repeated output is not bit-exact
```

2. **combine 16×16 瓦片**（三条跨步平面载入 + 权重广播）。失败后查明主因是 `srcStride=0` 语义（见 [行广播别用逐行 Adds 或 srcStride=0](../precision/row_broadcast_host_materialize_adds_column_constant.md)），不属于本条。

3. **acast 瓦片从 16 列扩到 64 列、再退到 32 列**（一次宽块跨步载入 + 每块一条跨步 store，二者共享同一 UB 区域）。两个宽度都在同一例失败：

```text
[candidate 37] ERROR RuntimeError('case 37: repeated output is not bit-exact')
```

参数按语义逐项核对都正确：载入 `blockCount=16, blockLen=TW/8 datablocks, srcStride=(c-TW)/8, dstStride=0`；写回 `blockCount=16, blockLen=1 datablock, srcStride=(TW-16)/8, dstStride=2*mc16-2`（TW=64 时 8/24/0 与 16/1/6/510；TW=32 时 4/28/0 与 16/1/2/510）。

## 适用场景

- 工程形态：torch-extension raw-launch 的自研 kernel，kernel 内直接使用 `DataCopy` / `DataCopyParams` 与 `PipeBarrier<PIPE_ALL>`。
- API 路径：GM→UB 多块跨步载入（MTE2）、UB→GM 多块跨步写回（MTE3）、`PipeBarrier<PIPE_ALL>`；隔离探针核为 `wpmm_mdprobe`（`mdprobe` op）。
- 验证过的平台与 CANN 版本：Ascend310P3（注册平台 `310p`）+ CANN 9.0.0 + torch_npu 2.9.0.post2.dev20260410。
- 适用粒度：`platform_wide`（结论对象是指令形态与循环结构，不是某个算子）。
- 路线优先级：`banned`（“循环内同时有跨步载入与跨步写出、且二者复用同一 UB 区域”这一组合未经证明，不要直接采用；只用单方向跨步是已验证的安全形态）。
- 明确不适用 / 未验证场景：未验证其他代际；未验证“纯输出侧一次性跨步写回、之后不被读回”的场景（推测风险更低，但本 trace 未测）。

## 尝试（失败的可重建改动）

**尝试 A（多块 store，失败）**：把 `StoreRowNz` 的逐块循环

```cpp
for (int32_t cb = 0; cb < nBlocks; ++cb) {
    DataCopy(gm[(int64_t)(g0 + cb) * mp16 * 16 + rowIdx * 16], src[cb * 16], 16);
}
```

替换为一条 `DataCopyParams{nBlocks, 1, 0, 2*mp16-2}`（见现象中的代码）。构建 exit 0，探针首例即 `repeated output is not bit-exact`，源码与 DSO 一起回滚到上一版（回滚后两者 sha 与已交付版本逐字节一致）。

**尝试 B（宽块跨步载入 + 跨步写回，失败）**：acast 的 c 平面瓦片从 16 列扩到 64 列，后改成 32 列。加宽瓦片的实现（verbatim，`TW = 64/32/16`）如下：

```cpp
    if (c % 16 == 0 && mc >= 16) {
        /* opt_iter_41: widen the tile to TW columns (64/32/16) so one load and
         * one SplitLimbs cover TW/16 NZ blocks; the per-block stores become
         * multi-block copies (16 rows x 1 datablock, srcStride = the gap inside
         * the row-major tile, dstStride = the NZ row pitch).  Form validated in
         * wpmm_mdprobe mode 7. */
        const int32_t TW = (c % 64 == 0) ? 64 : ((c % 32 == 0) ? 32 : 16);
        const int32_t nbT = TW / 16;
        const int32_t nb = c / 16;
        const int32_t groups = mc / 16;
        for (int32_t g = core; g < groups; g += cores) {
            const int32_t m0 = g * 16;
            for (int32_t cb = 0; cb < nb; cb += nbT) {
                DataCopy(x32, gx[(int64_t)m0 * c + (int64_t)cb * 16],
                         DataCopyParams{16, (uint16_t)(TW / 8), (uint16_t)((c - TW) / 8), 0});
                PipeBarrier<PIPE_ALL>();
                wpmmg::SplitLimbs(x32, t32, hi16, lo16, 16 * TW);
                for (int32_t b = 0; b < nbT; ++b) {
                    const int64_t dst = (int64_t)(cb + b) * mc16 * 16 + (int64_t)m0 * 16;
                    DataCopyParams sp{16, 1, (uint16_t)((TW - 16) / 8), (uint16_t)(2 * mc16 - 2)};
                    DataCopy(gCh[dst], hi16[b * 16], sp);
                    DataCopy(gCl[dst], lo16[b * 16], sp);
                }
                PipeBarrier<PIPE_ALL>();
            }
        }
        ...
```

32 列降档实验只把 `TW` 改成 `(c % 32 == 0) ? 32 : 16`，其余相同，仍在同一用例失败；两次都回滚。16 列瓦片版本（单条 256 half 连续 store）通过 50/50 精度 + 50/50 bit-exact，因此本失败只否定 32/64 列加宽与“跨步 load + 跨步 store 同迭代”组合，不否定 16 列路径。

## 隔离探针配方（可复用）

用户提出两个假设：同步没做好 / 初始化没清理。于是写了一个**独立核**（不含任何算子代码），一次只跑一种 DMA 形态：

- 每轮开始先 `Duplicate(buf, 7777.0f, n)` 预填哨兵；
- 只做一种搬运；
- 结束把**整块 UB** dump 到 GM（`[rep][elems]`）；
- 连续跑 `rep=3` 轮，比较轮间是否完全一致；
- 判据有两个：**哪些元素被写过**（不等于哨兵）与**两轮是否逐位一致**。

探针结果（`mdprobe`，来源平台 310p，tool_observed）：

| mode | 形态 | 写入范围 | 两轮一致 |
|---|---|---|---|
| 0 | 多块 GM→UB load + 屏障 | 精确 256 元素 | 是 |
| 1 | 同上但**无屏障** | **0 元素（全哨兵）** | **否，160 处不一致** |
| 2 | 三条并发多块 load | 各段符合预期 | 是 |
| 3 | 多块 UB→GM store | 1024 元素 | 是 |
| 4 | 多块 load + V 运算 | 1024 元素 | 是 |
| 5 | GM→UB `srcStride=0` | 256 元素（但值是连续源，见另一卡） | 是 |
| 7 | 跨步 UB→GM store（fp32，srcStride 6 / dstStride 30） | 1024 | 是（`strided_store_ok: True`） |
| 8 | 宽块跨步 GM→UB load（16 块 × 8 datablocks，srcStride 24） | 1024 | 是 |

结论：**多块/跨步 DMA 的指令形态本身可用；在本 trace 中找到的唯一能复现同一失败签名（读到上一轮残留、两轮不一致）的机制是“缺屏障”。** 但把 combine 瓦片改成“每一步之间都加 `PIPE_ALL`”（最保守）后仍然失败——所以这条代码的失败还有别的成分；而 acast 的两个宽度也失败，且其参数逐项核对正确。因此本条只主张“隔离通过 ≠ 集成安全”的边界，不主张“多块 DMA 不能用”，也不主张已找到集成失败的因果。

## 边界（本条真正主张的东西）

- 指令形态单测通过 ≠ 集成安全。三次集成尝试里，至少两次（多块 store、宽块跨步载入+跨步写出）在隔离探针之外失败，且失败是**确定性门禁**（`repeated output is not bit-exact`）而不是精度误差。
- 已知的安全形态（本 trace 中通过 50/50 精度 + 50/50 bit-exact 的）：**只在一个方向用跨步**——跨步载入 + 连续写回（瓦片载入 + 一次连续 store），或每块一条单块 store；见同 trace 中 acast/restore 的成功改造。
- 危险形态：**同一循环体内既有跨步 MTE2 载入、又有跨步 MTE3 写出，且二者共享同一 UB 区域**。本 trace 的三次失败都落在这个形状附近；但这不是被证明的因果，只是排除法后的剩余假设。
- 未来若要复用多块写回：优先只用在“写 GM 后再也不被读回、且紧接着有 `PIPE_ALL`”的纯输出侧；不要把多块写回直接用在会被后续 GEMM 消费的 NZ 布局上。这是本 trace 给同机另一会话的建议，属未验证推断（`agent_reported`）。

## 设计决策

- 为什么不再继续调这块：每次集成失败要花 20–40 分钟共享卡时间定位（含排队与配对测量），而剩余收益估算只有子集的 3–4%；三次同类失败后按成本/收益停止，把边界记录为技术债。
- 为什么保留探针核：`mdprobe` 与 `scripts/mdprobe_run.py` 被保留为可复用工具（不接入交付 DSO、模型不调用），下次改搬运形态前可先花约 25 秒验证某个具体参数序列。
- 为什么选择“回滚到已验证形态”而不是“继续猜参数”：失败信号是确定性门禁，任何回退错误都会污染已交付结论；源码与 DSO 成对回滚并逐字节核对。
- 为什么把 acast 加宽并进本条而不另立卡：它与多块 store 是同一失败类（隔离形态稳定、集成循环失稳、机制未定位），单独成卡会制造两张平行负结果；本条的主槽是更广的集成边界，acast 只作为实例。

## 系统信息

- 平台：Ascend310P3（dav-m200 / NpuArch=2002），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410；共享设备（需要 120 秒静默守卫与预约账本）。
- 相关文件：`kernel/op_kernel/wpmm_glue.cpp`（`StoreRowNz`、acast 瓦片）、`kernel/op_kernel/wpmm_probe.cpp`（`MdProbe`）、`kernel/op_host/wpmm_host.cpp`、`kernel/register.cpp`、`scripts/mdprobe_run.py`、`scripts/opt*_probe.sh`。
- 探针覆盖：acast 加宽为 6 例（含最大 C）；多块 store 为 5 例；均含最大 blockCount 的代表例。

## 完整代码

隔离探针核 `wpmm_mdprobe` 的完整实现（mode 0–4）如下。`MdProbe::Run` 用哨兵预填、按 mode 只做一种搬运，结束后把整块 UB dump 到 `gDmp`：

```cpp
/* ---------------- mdprobe: multi-block DMA semantics ----------------------
 * Isolated kernel to answer, without any operator code in the way:
 *   mode 0: one multi-block GM->UB load, barrier, dump the whole UB
 *   mode 1: same but WITHOUT the barrier before the dump (sync hypothesis)
 *   mode 2: three concurrent multi-block loads into three UB regions, dump all
 *   mode 3: multi-block UB->GM store from a UB region prefilled with 0.5
 *   mode 4: multi-block load then an immediate V op, dump
 * The UB is prefilled with the sentinel 7777.0 before every mode, so the dump
 * shows exactly which elements the copy actually wrote (stale-data hypothesis)
 * and whether two consecutive iterations agree (race hypothesis).
 * dmp layout: [rep][elems] floats, written at the end of each iteration.
 * -------------------------------------------------------------------------- */
namespace wpmm {

class MdProbe {
public:
    __aicore__ inline void Run(GM_ADDR src, GM_ADDR dst, GM_ADDR dmp, int64_t mode,
                               int64_t nBlocks, int64_t blkFloats, int64_t strideFloats,
                               int64_t elems, int64_t rep, TPipe *pipe)
    {
        const int32_t modeI = (int32_t)mode;
        const int32_t nb = (int32_t)nBlocks;
        const int32_t blk = (int32_t)blkFloats;          // floats per block
        const int32_t st = (int32_t)strideFloats;        // source block stride (floats)
        const int32_t n = (int32_t)elems;
        gS.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(src), 1 << 20);
        gD.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(dst), 1 << 20);
        pipe->InitBuffer(uBuf, (int64_t)n * sizeof(float));
        LocalTensor<float> buf = uBuf.Get<float>();
        LocalTensor<float> buf2 = buf[n / 3];
        LocalTensor<float> buf3 = buf[2 * (n / 3)];
        DataCopyParams p01{(uint16_t)nb, (uint16_t)(blk / 8), 0, (uint16_t)(st / 8)};
        DataCopyParams p10{(uint16_t)nb, (uint16_t)(blk / 8), (uint16_t)(st / 8), 0};
        for (int64_t it = 0; it < rep; ++it) {
            Duplicate(buf, 7777.0f, n);
            PipeBarrier<PIPE_ALL>();
            if (modeI == 0) {
                DataCopy(buf, gS[0], p10);
                PipeBarrier<PIPE_ALL>();
            } else if (modeI == 1) {
                DataCopy(buf, gS[0], p10);          // no barrier on purpose
            } else if (modeI == 2) {
                DataCopy(buf, gS[0], p10);
                DataCopy(buf2, gS[0], p10);
                DataCopy(buf3, gS[0], p10);
                PipeBarrier<PIPE_ALL>();
            } else if (modeI == 3) {
                Duplicate(buf, 0.5f, n);
                PipeBarrier<PIPE_ALL>();
                DataCopy(gD[0], buf, p01);
                PipeBarrier<PIPE_ALL>();
            } else {
                DataCopy(buf, gS[0], p10);
                PipeBarrier<PIPE_ALL>();
                Adds(buf, buf, 1.0f, n);
                PipeBarrier<PIPE_ALL>();
            }
            DataCopy(gDmp[(int64_t)it * n], buf, n);
            PipeBarrier<PIPE_ALL>();
        }
    }
private:
    GlobalTensor<float> gS, gD, gDmp;
    TBuf<TPosition::VECCALC> uBuf;
};

}  // namespace wpmm

extern "C" __global__ __aicore__ void wpmm_mdprobe(GM_ADDR src, GM_ADDR dst, GM_ADDR dmp,
                                                   int64_t mode, int64_t nBlocks,
                                                   int64_t blkFloats, int64_t strideFloats,
                                                   int64_t elems, int64_t rep)
{
    TPipe pipe;
    wpmm::MdProbe body;
    body.Run(src, dst, dmp, mode, nBlocks, blkFloats, strideFloats, elems, rep, &pipe);
}
```

后续追加的 mode 7 / 8（跨步 store 与宽块跨步 load，verbatim）：

```cpp
} else if (modeI == 7) {
    /* strided multi-block UB->GM store: 16 blocks x 1 datablock, the acast
     * 16-column tile write-back form */
    DataCopy(gD[0], buf, DataCopyParams{(uint16_t)nb, 1, 6, 30});
    PipeBarrier<PIPE_ALL>();
} else if (modeI == 8) {
    /* wide-block strided load: 16 blocks x 8 datablocks (64 floats),
     * srcStride 24 datablocks - the acast 64-column tile load */
    DataCopy(buf, gS[0], DataCopyParams{(uint16_t)nb, 8, 24, 0});
    PipeBarrier<PIPE_ALL>();
}
```

mode 7 的驱动判据（逐字）：

```python
extra = {}
if mode == 7:
    # expected: gD[i*(1+30)*8 + j] = buf[i*(1+6)*8 + j], i<16, j<8
    dd = dst.cpu()
    ok = True
    for i in range(16):
        for j in range(8):
            if float(dd[i * 31 * 8 + j]) != float(d[0][i * 7 * 8 + j]):
                ok = False
    extra['strided_store_ok'] = ok
```

## 性能影响

无（本条是负结果，没有可采纳的性能收益）。三次尝试的预期收益分别是：多块 store 减少指令发射数、瓦片化减少 `SplitLimbs`/载入次数、宽瓦片再减半；均因失败未进入性能评测。只有 16 列瓦片路线有正收益（见同批“NZ 16×16 瓦片卡”），本条不重复其数值。

## 预防

- 改搬运形态前，先在隔离核里把**完全相同的参数序列**跑一遍（含哨兵预填、整块 dump、两轮比对），并**同时比对数值**，不只看元素计数。
- 集成后再跑“重复前向 bit-exact”门禁；它是这类错误最便宜、最早的报警器（本例 5 例探针约 25 秒）。
- 一次只改一个方向（载入或写回）；不要把两个方向的多块/跨步改造放进同一轮。
- 失败后把源码与 DSO **成对**回滚，并核 sha 与已交付版本一致，避免残留半套改动污染下一轮。
- 隔离探针通过后仍要保留“集成可能失稳”的假设；不要把单形态通过写成“该形态在算子中安全”。

## 验证信号

问题与验证来源：为 WeightedPermuteMLP 做搬运形态改造时，三次集成尝试在“重复前向 bit-exact”门禁失败；随后用独立核 `mdprobe` 在共享卡上做隔离验证，并逐参数核对失败形态。

- 探针 mode 1（多块 load 无屏障）：`{"mode": 1, "written_elems": 0, "iters_identical": false, "iter1_vs_iter2_mismatch": 160}`（来源平台：310p；证据等级：tool_observed）。
- 探针 mode 0/2/3/4：分别写入 256 / 784 / 1024 / 1024 元素且两轮一致（来源平台：310p；证据等级：tool_observed）。
- 探针 mode 7：`strided_store_ok: True | iters_identical: True | written 1024`（来源平台：310p；证据等级：tool_observed）。
- 探针 mode 8：`written 1024 | runs [[0,1023]] | iters_identical True`（来源平台：310p；证据等级：tool_observed）。
- 集成失败：`case 0: repeated output is not bit-exact`（多块 store 版本）与 `case 37: repeated output is not bit-exact`（acast TW=64 与 TW=32 两个版本）（来源平台：310p；证据等级：tool_observed）。
- 回滚核对：源码与 DSO 成对恢复到已交付版本后 sha 逐字节一致；16 列瓦片基线通过 50/50 精度 + 50/50 bit-exact（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本条的“危险形态”是从三次失败 + 探针排除法得到的**剩余假设**，不是已证实的机制；不要把它当成“多块 DMA 不能用”的普遍结论（探针已证明单形态可用）。
- 未验证的场景：大 blockCount（本例计划过最大 1024，但 probe 在首例就中止，未测到上限）；大 dstStride（510 datablocks）是否触及描述符位宽限制；纯输出侧的一次性跨步写回。
- 16 列瓦片路径本身是已验证可用的；本卡只否定 acast 32/64 列加宽与“循环内双跨步 + 复用同一 UB”的集成组合。其他算子的同类加宽未验证。
- 未验证，推断可迁移：其他使用 VECCALC TBuf 手工同步的 310P 算子；950/A2 的流水顺序语义不同，需重新验证。
- **未决项（优先）：复现并追根因到机制层**——用逐迭代中间 dump 定位“跨步载入 + 跨步写出 + 复用 UB”里到底是哪个地址/时序被破坏；再据此判断是参数、屏障位置还是编译器/硬件限制，在定位前不要重开该组合。
- 未决项：把 `mdprobe` 扩展到“循环内双跨步 + 复用同一 UB”的组合，先把该形态在隔离核里做出来，再谈集成。

## 坏实践

- 把“参数看起来对”当作“形态可用”：`blockCount/blockLen/srcStride/dstStride` 逐项核对正确，但集成后仍失稳。
- 用一次成功的小 shape 证明形态安全：小 shape 可能走不到新路径（例如行数不是 16 的倍数时回退旧路径），看起来“完全正确”。
- 因为隔离探针通过就认为集成一定通过：本 trace 两个方向单独都稳定，组合仍失稳。
- 在失败后只回滚源码、不回滚 DSO，或用重建产物替换已交付 DSO 而不核 sha。
- 在共享卡上连续多次探针仍无机制假设时继续试：应按成本/收益止损，把边界留成技术债。

## 误诊

- “多块 DMA 指令在 m200 上不支持”（agent_reported，被探针否定）。
- “缺屏障是唯一原因”（agent_reported）：探针里确实只有缺屏障复现签名，但把 combine 瓦片改成每一步都加屏障后仍失败，说明还有别的成分。
- “acast 失败是因为 blockLen=8 datablocks 超限”（agent_reported，未验证就被成本/收益叫停；32 列降档同样失败，排除了单一宽度因素）。
