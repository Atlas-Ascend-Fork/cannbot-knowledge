---
type: "Runbook"
title: "同 L0C 背靠背累加 Mmad 需 PipeBarrier<PIPE_M>"
description: "快路径把 mad(A_hi·B_hi) 与 mad(A_lo·B_hi) 相邻发射，K 尾短 Mmad 触发 aicore 0x26 L0C read/write conflict；两 mad 间加 PipeBarrier<PIPE_M> 后全过。"
tags: [task.debugging, task.optimization, topic.implementation.synchronization, topic.programming_model.execution_unit.cube, topic.architecture]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T04:06:26Z'
platforms: ["310b"]
---

# 同 L0C 背靠背累加 Mmad 需 PipeBarrier<PIPE_M>

## 现象

在 2_GroupedMatmul 的环形快路径 `TileKcFast` 中，为了少读一次 B_hi，把三平面顺序从 hi·hi、hi·lo、lo·hi 改成 hi·hi、lo·hi、hi·lo：`Mmad(cL0M, aL0M[0], bL0M, mp1)`（`A_hi·B_hi`）与 `Mmad(cL0M, aL0M[aOff], bL0M, mp2)`（`A_lo·B_hi`）连续写同一个 L0C，中间没有 LoadData，也没有 M 管屏障；随后才 `SetFlag/WaitFlag<M_MTE1>` 等待 M 管读完 L0B 以重载 B_lo（先后次序见 [环形引擎快路径卡](../performance/ring_engine_pack_first_tilekcfast_fast_path.md) 的 `TileKcFast`，即 mad1、mad2、SetFlag、WaitFlag）。新构建在 `ct20` 上 PASS，但 `off:88,2056,128,11`（K=2056，尾块 k=8）触发 aicore 异常：

```
The extend info: errcode:(0x40000, 0, 0) errorStr: L0C read/write conflict(cube read operation or cube write operation). fixp_error0 info: 0x3f89b, fixp_error1 info: 0xc7, fsmId:0, tslot:0, thread:0, ctxid:0, blk:0, sublk:0, subErrType:4.[FUNC:PrintCoreInfo][FILE:device_error_core_proc.cc][LINE:360]
11	       Kernel task happen error, retCode=0x26, [aicore exception].[FUNC:PreCheckTaskErr][FILE:davinci_kernel_task.cc][LINE:1582]
```

同一构建下 ct20 与无 K 尾的形状正常，K=2056 的尾块（短 Mmad）稳定崩。

## 适用场景

- 工程形态：kernel 直调 raw launch，单 AI 核；裸 cube `Mmad` 手动管 L0A/L0B/L0C。
- API 路径：`Mmad(cL0, aL0, bL0, MmadParams(..., cmatrixInitVal))` 将多个乘积累加到同一个 L0C tile；`PipeBarrier<PIPE_M>()`。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`platform_wide`（dav-m300 上凡在同一个 L0C tile 连续发累加 Mmad 的裸 cube kernel）。
- 路线优先级：`recommended_fastpath`（同一 L0C tile 上连续发射累加 Mmad，且没有已验证的依赖能保证前一次 Mmad 对 L0C 的写已完成时，必须加 `PipeBarrier<PIPE_M>`；只有实测依赖链中有显式事件/屏障覆盖前一次 M 管写完成、或写入独立 L0C tile 时才可省略，不能仅凭中间有 LoadData/令牌的位置推断）。
- 明确不适用 / 未验证场景：不累加（每次 `cmatrixInitVal=true` 写不同 L0C tile）的 Mmad 之间未观察到该问题；多核、其他芯片代际未验证。

## 根因

dav-m300 上同一 L0C tile 的背靠背累加 Mmad，如果连续发射且两次累加之间耗时很短（这里尾块 k=8 的短 Mmad，或 k1n=1），硬件会报 L0C read/write conflict（aicore `retCode=0x26`，`fixp_error0=0x3f89b`）。`TileKcFast` 的实际序列是 mad1、mad2 连续写同一 L0C，中间没有 LoadData，也没有 M 管屏障；mad2 之后才 `SetFlag/WaitFlag<M_MTE1>` 等 M 管读完 L0B 以重载 B_lo，这条令牌只约束后续 L0B 重载，不构成两条 Mmad 之间的 L0C 读写顺序保证。修复方式是在 mad1 与 mad2 之间插入 `PipeBarrier<PIPE_M>`，让前一次 Mmad 对 L0C 的读/写完成后再发下一次；官方 Mmad 同步优化说明同样指出连续 Mmad 累加同一 L0C 时应插入该屏障（在矩阵维度小于给定阈值时），见 [Mmad.md 同步优化说明](https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md#L343-L358)。

推导：数学上三项相同（`A_hi·B_hi + A_hi·B_lo + A_lo·B_hi` 对 `A_hi·B_hi + A_lo·B_hi + A_hi·B_lo`），但交叉项 `A_hi·B_lo` 与 `A_lo·B_hi` 的累加次序改变，fp32 舍入结果可能不同（例如标量例 A=1.81、B=2.21：先转 fp32，令 `hi=fp16(x)`、`lo=fp16(x-fp32(hi))`，各步按最近偶数舍入，三项乘积按 fp32 依次相加，原顺序得 `0x408000d3`，交换后得 `0x408000d2`；这只说明浮点重排可能产生末位差异，不代表设备用例实测有误，实测用例满足精度门）。顺序改变同时让 `A_hi·B_hi`（mad1）与 `A_lo·B_hi`（mad2）在 `TileKcFast` 中变为背靠背写入同一 L0C，因此必须在 1 与 2 之间插入 `PipeBarrier<PIPE_M>()`。

## 解决配方

1. 在 `TileKcFast` 的 `Mmad(cL0M, aL0M[0], bL0M, mp1);` 与 `Mmad(cL0M, aL0M[aOff], bL0M, mp2);` 之间插入 `PipeBarrier<PIPE_M>();`（见完整代码 after）。
2. 宽 N 路径 `WideKc` 中同样相邻的两条累加 Mmad（`Mmad(cTile, aL0M[0], bL0M, mp1);` 与 `Mmad(cTile, aL0M[aOff], bL0M, mp2);`）也加同样屏障。
3. 保留原三平面路径中已有的 M 相关令牌（`M_MTE1`）；屏障只插在共享 L0B 的相邻累加对之间，不必每两个 mad 都插。
4. 重新编译，用 K 尾形状（2056/6888）与前缀无尾形状一起跑 dev 网格与生产入口。

## 设计决策

- **为什么选 M 屏障而不是回退三平面顺序**：快路径把 `B_hi` 的 Nd2Nz 读取次数由 2 次降为 1 次（省一份 64 KB），B 总读量由 192 KB/chunk 降到 128 KB/chunk（−33.3%）；M 屏障只影响相邻累加之间的排空，不增加搬运。回退三平面会放弃这部分收益。
- **为什么不在所有 mad 之间都加**：mad2 与 mad3 之间本来隔着 `Wait M_MTE1` + B_lo LoadData + `MTE1_M`，足够把两次累加分开；只加在直接相邻的 mad1/mad2。
- **同模型的其它快路径**：p64 的 `GmmP64` 用三平面顺序，每次 mad 前有 LoadData，共享 B 的两次 mad 之间还有 `M_MTE1`/LoadData 的依赖链（当时实测通过，复用时要按具体 Set/Wait 事件核对前一次写已完成，不能仅凭指令位置推断）；tiny 的 `TinyCubeMulti` 在每 tile 的累加 mad 之间保留 `PipeBarrier<PIPE_M>`，`TinyCubeK3` 用单 mad 绕开该问题。

## 系统信息

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件：`2_GroupedMatmul/kernel/gmm_kernel_v5.h`（`GmmRingV2::TileKcFast` 与 `WideKc`）；探针入口 `probe_s6e.py`、`probe_v7time.py`。
- 失败现场：`probe_s6e.py off:88,2056,128,11`（gmm_v7_f32_15），异常日志见验证信号。

## 完整代码

修复前（verbatim，`TileKcFast` 中相邻的两条累加 Mmad，无 M 屏障；`WideKc` 同构）：

```cpp
        MmadParams mp1(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                       static_cast<uint16_t>(k1n * C0), 0, 0, initKc);
        Mmad(cL0M, aL0M[0], bL0M, mp1);
        MmadParams mp2(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                       static_cast<uint16_t>(k1n * C0), 0, 0, false);
        Mmad(cL0M, aL0M[aOff], bL0M, mp2);
```

修复后（verbatim，两个位置各加一行 `PipeBarrier<PIPE_M>()`）：

```cpp
        Mmad(cL0M, aL0M[0], bL0M, mp1);
        PipeBarrier<PIPE_M>();   // m300: back-to-back L0C-accumulating Mmads need an M-pipe barrier
        MmadParams mp2(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                       static_cast<uint16_t>(k1n * C0), 0, 0, false);
        Mmad(cL0M, aL0M[aOff], bL0M, mp2);
```

```cpp
            Mmad(cTile, aL0M[0], bL0M, mp1);
            PipeBarrier<PIPE_M>();   // m300: back-to-back L0C-accumulating Mmads need an M-pipe barrier
            MmadParams mp2(static_cast<uint16_t>(mg), static_cast<uint16_t>(ng * C0),
                           static_cast<uint16_t>(k1n * C0), 0, 0, false);
            Mmad(cTile, aL0M[aOff], bL0M, mp2);
```

## 性能影响

- M 屏障只串行化同一 L0C 上相邻的两条累加 Mmad；`TileKcFast` 相对不加强屏障前版本在同形状（ct20）的差异在噪声内（未单独测单因素）。主要收益来自 B 平面读取：`B_hi` 的读取次数由 2 次降为 1 次（少读一份 64 KB）；B 总读量由 192 KB/chunk 降到 128 KB/chunk（减少 64 KB，−33.3%），与 [环形引擎快路径卡](../performance/ring_engine_pack_first_tilekcfast_fast_path.md) 一致。
- 修复后 K 尾形状（2056/6888）从崩溃变为 PASS；无尾形状继续 PASS。

## 验证信号

以下信号来自 310B 快路径构建的探针与 dev 网格。

- 失败现场：`off:88,2056,128,11` 报 `retCode=0x26`，`errorStr: L0C read/write conflict(cube read operation or cube write operation). fixp_error0 info: 0x3f89b`；同构建 ct20（无 K 尾）PASS。（来源平台：310b；证据等级：tool_observed）
- 修复后在 8 个形状上 `PROBE_ALL_PASS`（`off:88,2056,128,11` mr=1.000000、`off:44,6888,128,11` mr=0.999645、`offu:88,2056,128,5,3`、`off:88,512,128,11`、`off:88,256,128,1`、`off:520,768,128,2`、`off:88,512,640,11`、`offu:88,2304,640,5,11`），生产入口 ct25/ct26/ct10/ct13 全 PASS（mr 0.999645/1.000000/1.000000/0.999911）。（来源平台：310b；证据等级：tool_observed）

## 失效边界

- 只在 dav-m300 单核裸 cube 上验证；其他代际或高层 `matmul::Matmul` API 未验证。
- 只有实测依赖链能证明前一次 Mmad 对 L0C 的写已完成时才可省略屏障：写入不同 L0C tile（不累加到同一 L0C）无此竞争；或有显式事件/屏障覆盖 M 管写完成且被后一次 Mmad 等待时，按该依赖链核对。中间有 `LoadData`/`MTE1_M` 令牌本身不能单凭位置证明该依赖，需逐条核对事件方向；复用时对照 [Mmad.md 同步优化说明](https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md#L343-L358)（`(m/16)*(n/16) < 10` 时需 `PipeBarrier<PIPE_M>`）。不要无差别每步加屏障（会无谓串行）。
- `cmatrixInitVal=true` 的首次写与新 L0C tile 不构成累加竞争。
- 未决项：该冲突的确切硬件管线时序窗口（k 多小才稳触发、是否与频率/tslot 有关）未做参数化定位；本卡按「背靠背累加加 M 屏障」的保守规则处理。

## 坏实践

- 为省 L2 读把两次累加 Mmad 直接相邻且不加 `PipeBarrier<PIPE_M>`：无尾形状能过，短 Mmad 尾块崩 0x26。
- 把 `WaitFlag<M_MTE1>` 当作两条 Mmad 的 M 管线顺序保证：它只等前一条完成释放 L0，不阻止两条 Mmad 在 M 管线背靠背重叠。
- 每两个 mad 之间一律 `PIPE_ALL`：过度串行，丢流水。

## 误诊

- 最初一段追查中怀疑 L0C 冲突来自令牌（evMM1/evAMM）或 Fixpipe 重叠（FIX_M）；对照实验表明根因就是相邻累加 Mmad 缺 M 屏障，令牌与 Fixpipe 路径不变即可通过。
