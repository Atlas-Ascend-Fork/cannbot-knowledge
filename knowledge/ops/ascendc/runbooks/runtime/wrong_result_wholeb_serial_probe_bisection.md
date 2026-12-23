---
type: "Runbook"
title: "错在打包器/读回还是 tile 体 — 双探针二分"
description: "环形路线全错时用两个切换探针（B 改为整张预拆 wholeB、pack 后加 PIPE_ALL 的 barrierSync）把故障圈在 TileKc 体内；并记下绑定分发 sym 下标写错让两探针实际跑同一路线的假阳性坑。"
tags: [task.debugging, topic.implementation.debugging, topic.implementation.synchronization]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T04:06:26Z'
platforms: ["310b"]
---

# 错在打包器/读回还是 tile 体 — 双探针二分

## 现象

在 2_GroupedMatmul（`2_GroupedMatmul/kernel/gmm_kernel_v5.h` 的 `GmmRing`，入口 `gmm_v5_f32` 与 `torch_binding.cpp`，探针驱动 `probe_v5.py`）的 Ascend310B1（dav-m300）环形路线（fp32 按 K 分段拆进环形工作区、cube 从 L2 读回做三平面累加）上，`gmm_v5` 最小复现 `off:88,2176,128,11` 确定性全错（`mr=0.000089`，后为 `mr=0.002486`），而 v4 路线同形状正确。怀疑对象有三个层次：

1. B 的环形打包/读回（`PackSlab` 写环、`evPk` 握手、cube 从环槽 Nd2Nz 读回）；
2. 打包→矩阵乘之间的同步（`evPk`/`PIPE_ALL` 之类旗语顺序）；
3. `TileKc` tile 体本身（Nd2Nz/LoadData/三平面 Mmad/累加/尾段）。

需要一种方法在不读盘、不重建大改的情况下把三者分开。

## 适用场景

- 工程形态：torch raw-launch cube kernel（`dav-m300`，单核）；长流水路线（拆分→环形工作区→Nd2Nz→Mmad），寄存器级/流水级调试。
- API 路径：同一份 kernel 内加布尔开关 + 两个探针入口（`gmm_v5_p1` / `gmm_v5_p2`）与探针驱动（`probe_v5.py`），`dev_check` 的用例构造与判分复用。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（任何把「数据准备阶段」和「计算 tile 体」放在同一 kernel 里的路线）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证场景：多核/跨核流水路线（未验证）；不能改 kernel 源码的闭源算子只能用时间线/交叉实验替代。

## 判别方法

两个探针各自只切换一个变量，其余与生产 `gmm_v5` 完全一致：

- `wholeB`（入口 `gmm_v5_p1`）：B 不走环形打包，而用 v4 的 `SplitF32Run` 把整张 B 预拆成 `bHi/bLo` 平面、`TileKc` 其余不变（`PackSlab` 跳过、`TileKc` 从 `bWholePtr` 取 B 平面）。这样「环形打包/读回」整层被替换成已验证的 v4 平面。
- `barrierSync`（入口 `gmm_v5_p2`）：B 仍走环形打包，但打包后用 `PipeBarrier<PIPE_ALL>` 全屏障代替 `evPk` 旗语（后续改为全 `serial` 无令牌版，每步 `PIPE_ALL`）。这样「令牌/旗语顺序」这一层被排除。

判定表：

| p1 (wholeB) | p2 (barrierSync/serial) | 结论 |
|---|---|---|
| FAIL | FAIL | 错在 `TileKc` 体本身（本轮命中） |
| PASS | FAIL | 错在同步/令牌顺序 |
| FAIL | PASS | 错在环形打包/读回层 |
| PASS | PASS | 错在两条路径共用的其它部分（offsets/尾部） |

本轮的两次真二分输出（修正绑定分发后）：

```
off:88,2176,128,11: FAIL mr=0.002575 bad=11235/11264 max_abs_err=2.912e+02   # p1 wholeB
off:88,2176,128,11: FAIL mr=0.002486 bad=11236/11264 max_abs_err=1.919e+02   # p2 ring+barrier
```

⇒ p1（B 用 v4 整张预拆平面）也 FAIL、p2（全屏障）也 FAIL，说明错在 `TileKc` 体本身，与环形打包/读回无关。随后用绕过绑定 guard 的 p1/p2 探针做零构建 K 二分（K=256/512 1–2 chunk 全 PASS；K=1792/2176 7–8+ chunk 出错；p1 K=1792 出现组 0–3 对、组 4–10 全错，且同 .so 多例进程里与单独跑签名不同）把注意力引向同步/令牌与尾段，最终由读码发现 `chunksM = K / KC` 整除丢尾（见 [chunksM 尾块卡](../precision/chunksm_division_drops_k_tail_chunk.md)）与后来另一处 `doFix` 重复块。

## 解决配方

在 kernel 的 `Args` 里加两个开关并新增两个入口；开关默认关，不影响生产路径。以下为各段 verbatim 代码（`kernel/gmm_kernel_v5.h`、`kernel/gmm_entries.cpp`、`torch_binding.cpp`、`probe_v5.py`）。

1. `Args` 增加 `bWholePtr`/`wholeB`/`barrierSync`（`gmm_kernel_v5.h`）：

```cpp
        GM_ADDR ringPtr = {};   // ring base
        int32_t slots = 16;     // ring depth S (host sizes: S * 2 * KC * N halves)
        // probes (6d bisect): wholeB = B planes are pre-split plain planes (bWholePtr = bHi, bLo follows
        // nB halves later), TileKc reads them instead of the ring and PackSlab is skipped;
        // barrierSync = replace the evPk flag handshake with a full PIPE_ALL barrier after the pack.
        GM_ADDR bWholePtr = {};
        bool wholeB = false;
        bool barrierSync = false;
    };
```

2. `Run` 里设置 `bWholeM` 与整张 B 平面张量：

```cpp
        ringGmM.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(sa.ringPtr));
        bWholeM = sa.wholeB;
        if (bWholeM) {
            bWholeGmM.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(sa.bWholePtr));
        }
```

3. `Run` 的 dispatch 按 `bWholeM` 计算 hi/lo 偏移（`wholeB` 时跳过 `PackSlab` 直接从预拆平面取数）：

```cpp
            const int64_t nBhalves = bGmBaseM + static_cast<int64_t>(sa.K) * sa.N;  // lo plane origin delta
            if (oneTile) {
                // single tile per group: pack(kc) once, the tile consumes it, L0C accumulates across kc
                for (int32_t kc = 0; kc < chunksM; ++kc) {
                    int64_t hiOff, loOff;
                    if (bWholeM) {
                        hiOff = bGmBaseM + static_cast<int64_t>(kc) * KC * sa.N;
                        loOff = nBhalves + hiOff;
                    } else {
                        hiOff = PackSlab(kc);
                        loOff = hiOff + static_cast<int64_t>(KC) * sa.N;
                    }
                    TileKc(0, 0, kc, hiOff, loOff, kc + 1 >= chunksM);
                }
            } else {
                // multi-tile group: the L0C tile must own its whole k accumulation, so tiles run outer
                // and each (tile, kc) re-packs the slab (slow path; not the target family)
                for (int32_t m0 = 0; m0 < SMv; m0 += MB) {
                    for (int32_t n0 = 0; n0 < SNv; n0 += NB) {
                        for (int32_t kc = 0; kc < chunksM; ++kc) {
                            int64_t hiOff, loOff;
                            if (bWholeM) {
                                hiOff = bGmBaseM + static_cast<int64_t>(kc) * KC * sa.N;
                                loOff = nBhalves + hiOff;
                            } else {
                                hiOff = PackSlab(kc);
                                loOff = hiOff + static_cast<int64_t>(KC) * sa.N;
                            }
                            TileKc(m0, n0, kc, hiOff, loOff, true);
                        }
                    }
                }
            }
```

4. `PackSlab` 支持 `barrierSync`（用全 `PIPE_ALL` 替代 `evPk` 旗语）：

```cpp
            if (sa.barrierSync) {
                PipeBarrier<PIPE_ALL>();
            } else {
                // fire-and-forget: the consumer waits evPk before its first B Nd2Nz, so the tile's
                // A-side MTE2/MTE3 work already issues while the pack's writes drain (MTE3->MTE2 is
                // the only cross-pipe hazard; same-pipe ops are in order). Set is safe: the last
                // pack piece ends in a PIPE_ALL barrier and the x stage buffer is only reused after
                // this wait has passed.
                SetFlag<HardEvent::MTE3_MTE2>(evPkM);
            }
            return so;
```

5. `TileKc` 在 `wholeB` 时改读 `bWholeGmM` 且不等待 `evPk`：

```cpp
                GlobalTensor<half> bG = bWholeM ? bWholeGmM : ringGmM;
                const int64_t bOff = (p == 1 ? loOff : hiOff) + n0;
```

```cpp
                if (p == 0 && !bWholeM) {
                    WaitFlag<HardEvent::MTE3_MTE2>(evPkM);   // pack of this kc written -> slot readable
                }
                DataCopy(bL1, bG[bOff], Nd2NzParams(1, static_cast<uint16_t>(kw),
```

6. 两个探针入口（`kernel/gmm_entries.cpp`；p1 在内核入口先 `BMM::SplitF32Run` 整张预拆 A/B）：

```cpp
// ---- Stage 6d probes on the ring route (bisect: tile body vs pack/ring vs sync) ------------------
// p1: B planes pre-split WHOLE (proven v4 packer); cube path identical to gmm_v5_f32 otherwise.
extern "C" __global__ __aicore__ void gmm_v5_p1(GM_ADDR a, GM_ADDR b, GM_ADDR offs, GM_ADDR c, GM_ADDR w,
                                                int32_t mode, int32_t rows, int32_t M3, int32_t N, int32_t K,
                                                int32_t G, int32_t slots)
{
    (void)mode; (void)M3; (void)slots;
    const int64_t nA = static_cast<int64_t>(rows) * K;
    const int64_t nB = static_cast<int64_t>(G) * K * N;
    GM_ADDR aHi = w;
    GM_ADDR aLo = w + nA * 2;
    GM_ADDR bHi = aLo + nA * 2;
    GM_ADDR bLo = bHi + nB * 2;
    BMM::SplitF32Run(a, aHi, aLo, nA);
    BMM::SplitF32Run(b, bHi, bLo, nB);
    GMMV5::GmmRing<128, 128, 256>::Args s;
    s.rows = rows; s.N = N; s.K = K; s.G = G;
    s.offsPtr = offs; s.bPtr = b;
    s.aPtr[0] = aHi; s.aPtr[1] = aHi; s.aPtr[2] = aLo;
    s.bWholePtr = bHi; s.wholeB = true;
    s.ringPtr = bLo;   // unused on wholeB, keep it a valid address
    GMMV5::GmmRing<128, 128, 256>().Run(c, s);
}
// p2: the ring route with a full PIPE_ALL barrier instead of the evPk flag handshake
extern "C" __global__ __aicore__ void gmm_v5_p2(GM_ADDR a, GM_ADDR b, GM_ADDR offs, GM_ADDR c, GM_ADDR w,
                                                int32_t mode, int32_t rows, int32_t M3, int32_t N, int32_t K,
                                                int32_t G, int32_t slots)
{
    (void)mode; (void)M3;
    const int64_t nA = static_cast<int64_t>(rows) * K;
    GM_ADDR aHi = w;
    GM_ADDR aLo = w + nA * 2;
    GM_ADDR ring = aLo + nA * 2;
    BMM::SplitF32Run(a, aHi, aLo, nA);
    GMMV5::GmmRing<128, 128, 256>::Args s;
    s.rows = rows; s.N = N; s.K = K; s.G = G;
    s.offsPtr = offs; s.bPtr = b;
    s.aPtr[0] = aHi; s.aPtr[1] = aHi; s.aPtr[2] = aLo;
    s.ringPtr = ring; s.slots = slots;
    s.barrierSync = true;
    GMMV5::GmmRing<128, 128, 256>().Run(c, s);
}
```

7. host 探针绑定（`torch_binding.cpp`；`gmm_v5_probe` 按 op 名分派 p1/p2，`m.def`/`m.impl` 注册 `gmm_v5_p1`、`gmm_v5_p2`；`aclrtlaunch_gmm_v5_p1/p2` 声明同构）。下面代码块为初次版本，其中 `p1` 判定行仍是修复前的 `sym[8]/sym[9]`，修正为 `sym[7]/sym[8]` 见本节末 before/after：

```cpp
// generic v5 probe runner (bisect flags set in the entry)
at::Tensor gmm_v5_probe(const at::Tensor& A, const at::Tensor& B, const c10::optional<at::Tensor>& offsets,
                        const char* sym) {
    GmmShape s = gmm_shape(A, B, offsets);
    at::Tensor C = at::empty({s.rows, s.N}, s.A.options());
    void* stream = c10_npu::getCurrentNPUStream().stream(true);
    constexpr int32_t KC = 256;
    const int64_t slotBytes = static_cast<int64_t>(2) * KC * s.N * 2;
    int32_t slots = static_cast<int32_t>(2097152 / slotBytes);
    if (slots > 16) slots = 16;
    if (slots < 2) slots = 2;
    const int64_t nA = static_cast<int64_t>(s.rows) * s.K;
    const int64_t nB = static_cast<int64_t>(s.G) * s.K * s.N;
    const bool p1 = (sym[8] == 'p' && sym[9] == '1');
    const int64_t wElems = (p1 ? 2 * (nA + nB) : 2 * nA) + static_cast<int64_t>(slots) * 2 * KC * s.N;
    at::Tensor W = at::empty({wElems}, s.A.options().dtype(at::kHalf));
    uint32_t rc = p1
        ? aclrtlaunch_gmm_v5_p1(kBlockDim, stream, s.A.data_ptr(), s.B.data_ptr(), s.offs.data_ptr(),
                                C.data_ptr(), W.data_ptr(), s.mode, s.rows, s.M3, s.N, s.K, s.G, slots)
        : aclrtlaunch_gmm_v5_p2(kBlockDim, stream, s.A.data_ptr(), s.B.data_ptr(), s.offs.data_ptr(),
                                C.data_ptr(), W.data_ptr(), s.mode, s.rows, s.M3, s.N, s.K, s.G, slots);
    TORCH_CHECK(rc == 0, "gmm_v5_probe: aclrtlaunch failed code=", static_cast<int64_t>(rc));
    return C;
}
at::Tensor gmm_v5_p1(const at::Tensor& A, const at::Tensor& B, const c10::optional<at::Tensor>& offsets) {
    return gmm_v5_probe(A, B, offsets, "gmm_v5_p1");
}
at::Tensor gmm_v5_p2(const at::Tensor& A, const at::Tensor& B, const c10::optional<at::Tensor>& offsets) {
    return gmm_v5_probe(A, B, offsets, "gmm_v5_p2");
}
```

`p1` 标签分发的单变量修正（字符串下标错位，第一次两探针实际都跑 p2；修复前/后）：

```cpp
// 修复前（sym[8]=='p' && sym[9]=='1' 落在数字上，p1 恒 false）
const bool p1 = (sym[8] == 'p' && sym[9] == '1');
```

```cpp
// 修复后
const bool p1 = (sym[7] == 'p' && sym[8] == '1');
```

8. 探针驱动 `probe_v5.py`（复用 `dev_check` 的用例构造与判分）：

```python
"""Stage 6d v5 probe runner: call a registered v5 probe op on dev_check cases (board 90).

usage: python3 probe_v5.py <op> <spec> [<spec>...]      op in {gmm_v5, gmm_v5_p1, gmm_v5_p2}
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch
import torch_npu  # noqa: F401

import dev_check as dc

torch.ops.load_library("dist/libgmm_npu.so")
op = getattr(torch.ops.npu, sys.argv[1])
all_ok = True
for spec in sys.argv[2:]:
    args, golden, tail, label = dc.build_case(spec)
    C = op(*args)
    ok = dc.compare(C, golden, tail, label)
    all_ok = all_ok and ok
    del args, C, golden
    if torch.npu.is_available():
        torch.npu.empty_cache()
print("PROBE_ALL_PASS" if all_ok else "PROBE_SOME_FAIL", flush=True)
```

6e 阶段又把开关扩展为 `serial`/`l1Tok`/`pkTok`/`fixOv`（全串行、逐类加回令牌的网格验证），p2 的语义在后续以 `serial` 全无令牌版为主；本卡聚焦 6d 的双探针二分。

## 设计决策

- 用「开关 + 新入口」而不是临时改源码再改回：同一构建里可以同时跑 p1/p2/生产，减少 2–3 分钟一次的板上构建会话；开关默认关，不影响生产路径。
- 初版 p2 用 `barrierSync`（pack 后一次全 `PIPE_ALL` 替代 `evPk` 旗语）；6e 又把开关扩展为 `serial`（全无令牌、每步 `PIPE_ALL`、L1 单缓冲 q=0），并按 `serial → l1Tok → pkTok → fixOv` 逐类加回令牌做网格验证，本次 39/39 网格逐类通过，最终确认「三个令牌族记账本身没有错」，错误全在两个确定性逻辑 bug。

## 系统信息

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核。
- 相关文件：`kernel/gmm_kernel_v5.h`（`GmmRing` 的 `Args::wholeB/serial/l1Tok/pkTok/fixOv`、`TileKc`/`PackSlab`）、`kernel/gmm_entries.cpp`（`gmm_v5_p1..p4` 入口）、`torch_binding.cpp`（探针分发）、`probe_v5.py`/`probe_s6e.py`、`dev_check.py`。
- 对比基线：v4 整张预拆平面 + `v4` plain/packed cube。

## 性能影响

探针只用于诊断，不进入生产分发；生产 `gmm_v5` 保持单入口、全令牌路径。

## 预防

- 探针入口的 host 分发必须核对参数下标（本轮曾把 `sym[7]` 写成 `sym[8]`，导致 p1/p2 两个标签实际都跑 p2，第一次输出逐位相同成了假阳性；修正后 p1 才真正执行）。
- 探针标签与实际执行路线对不上时，先打印/断言「实际 op 名与分支」再解读数字。
- 开关必须成对覆盖「单变量」：wholeB 只换 B 的来源、barrierSync/serial 只换同步；不要同时改两处。

## 验证信号

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `probe_v5.py`/`probe_s6e.py` 的实测输出。

- 修正绑定分发后真二分：`p1 (wholeB) FAIL mr=0.002575 bad=11235/11264 max_abs_err=2.912e+02`；`p2 (ring+barrier) FAIL mr=0.002486 bad=11236/11264 max_abs_err=1.919e+02`（来源平台：310b；证据等级：tool_observed）。
- 绕过 guard 的环内 K 二分（修正绑定分发后的 `gmm_v5_p1`/`gmm_v5_p2`）：K=256/512（1–2 chunks）PASS mr=1.000000；K=1792（7 chunks）p1 FAIL `mr=0.546342 bad=5110/11264`；K=2176 生产 v5 FAIL `mr=0.002486`。注意普通 `gmm_v5` 绑定带 K>=2048 guard，K<2048 的 PASS 实际走 v4，不作证据（来源平台：310b；证据等级：tool_observed）。
- 逐级令牌网格（serial → l1Tok → pkTok → 全令牌生产）：每档 34–39 例网格两遍逐行逐位相同、全部 PASS（`PROBE_ALL_PASS`）（来源平台：310b；证据等级：tool_observed）。
- 单组局部失败：p1 K=1792 单独跑 `FAIL mr=0.546342 bad=5110/11264`，逐组 `group 0..3: bad 0/1024`、`group 4..10: bad 1020–1024/1024`；而同 .so 多例进程里 K=1792 为 `mr=0.0026`（来源平台：310b；证据等级：tool_observed）。

## 失效边界

- 该探针法只能三分「打包/同步/tile 体」，对「tile 体内同步 vs 算术」还需再做 K 扫描或 serial 对照；本次 `TileKc` 体内部的 synchronisation 假说最后被证伪，真因是整除丢列（`chunksM`，见 [chunksM 尾块卡](../precision/chunksm_division_drops_k_tail_chunk.md)）与 `doFix` 重复块。
- 探针入口沿用同一 `.so` 的编译单元，代码布局会变化；若结果对构建布局敏感需做重现确认（本例两种正式布局均能复现同一逻辑错误签名）。
- 未决项：无（二分法本轮已给出决定性结论）。

## 坏实践

- 探针标签用字符串下标判断（`sym[8]=='p' && sym[9]=='1'`）而没对齐实际 `gmm_v5_p1` 字符串长度，造成两个标签跑同一路线；输出“逐位相同”被当成“两种假设同结果”。
- 在同一轮里同时改同步结构与数据流（先改令牌又改打包），让每一轮结果的归因变脏。

## 误诊

- 前几轮把不确定性归因于「evPk 旗语首次 Set 语义 / 槽复用缓存行为 / TileKc 全排空指令流差异」（`agent_reported` 假说），直到全 serial 网格 39/39 通过、再对照 p1/p2 与 K 扫描才定位到确定性逻辑 bug（`chunksM` 整除，见 [chunksM 尾块卡](../precision/chunksm_division_drops_k_tail_chunk.md)，与 `doFix` 重复块）。
