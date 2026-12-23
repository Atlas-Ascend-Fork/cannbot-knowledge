---
type: "Runbook"
title: "dav-m200 小形状固定成本：计时、Init 与 core-fill"
description: "用 dbg 掩码分阶段计时拆出 dav-m200 小 kernel 固定成本（发射地板约 0.7–0.9us、TPipe/InitBuffer/Init 预算），并给出消掉 2KB 类内数组/排序/除法与 host 侧 nSplit core-fill 的实操配方。"
tags: [task.optimization, task.debugging, topic.performance.analysis, topic.programming_model.execution_unit.scalar, topic.tiling]
status: stable
sources: []
created_at: '2026-12-02T01:35:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# dav-m200 小形状固定成本：计时、Init 与 core-fill

## 现象

conv1d（Ascend310P3，dav-m200）在 10 个小形状上以两次 raw launch（prep 8 核 + GEMM 2–8 核）实现，优化到中段后每前向只剩 2–5 us 的 kernel 时间，继续优化前需要回答"每次 launch 的固定成本到底有多少、花在哪"。做法：给两个 kernel 入口加一个 `dbg` 掩码参数（生产传 0），按位在 Init 的各阶段之后提前 `return`：

- K1（prep）：`512` = 空入口（发射地板）、`1024` = +`TPipe` 构造、`2048` = +`InitBuffer`/张量构造、`256` = +`Init` 其余部分后返回、`4096` = +末尾 `PIPE_ALL`、`63/15/31/…` = 单元循环内按阶段跳过；
- K2（GEMM）：`32` = 空入口、`16` = `TPipe`/`Init` 后返回（含 `TPipe` 析构）、`0` = 全量。

用 `torch_npu.profiler`（Level1，`kernel_details.csv`）按掩码顺序各发 4 次、取中位数、相邻掩码相减即得各阶段成本。实测（c0 最小例，profiler 中位数）：

| 阶段 | K1（prep，删成员数组后） | K2（GEMM，精简版 B） |
|---|---|---|
| 发射地板（空入口） | 0.86–0.88 us | 0.64–0.84 us |
| +TPipe 构造 | +0.05–0.10 us | （含在 Init 内） |
| +InitBuffer/张量构造 | +0.15–0.23 us（删 2 KB 成员数组前为 +1.2 us） | 6 个 InitBuffer 共 ≈0.2 us（agent 拆解） |
| +Init 其余 | ≈0.02 us | Init 合计 0.65–0.85 us |
| 全量 | 固定成本 + 流水线（逐几何时延只进 manifest，不入卡） | 同左 |

两次 launch 的结构固定成本（地板 + Init）在小几何里占全量 kernel 时间的过半，是进一步压缩的首要目标（逐几何的全量时延只进 manifest）。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

conv1d（Ascend310P3，dav-m200）的 prep kernel（K1，8 核）把工作切成 X 单元（l-block 区间）与 A 单元（行块），v2 用"代价优先"调度：类成员 `int32_t ord_[256], cost_[256];`，`Process()` 先对每个单元算 `Cost(u)`，插入排序（heaviest first），再按 rank 取 `ord_[rk]`；`DoX` 里用 `ux / ranges_, ux % ranges_` 做整数除法。用 dbg 掩码分阶段计时（掩码 512 = 空入口、1024 = +TPipe、2048 = +InitBuffer/张量构造、256 = +Init 后返回、0 = 全量，profiler Task_Duration 中位数，c0 几何）：

```
（opt_iter_03 前，已改为单 TBuf + 常量事件 ID；full 为源算子单跑时延，略）
STAGES c0 full=<略> | launch floor(512)=0.83 launch+TPipe(1024)=1.01 launch+TPipe+InitBuffer(2048)=2.23 launch+Init(256)=2.26 ...
（删去成员数组 / Cost() / 排序 / 除法之后）
STAGES c0 full=<略> | launch floor(512)=0.88 launch+TPipe(1024)=0.93 launch+TPipe+InitBuffer(2048)=1.12 launch+Init(256)=1.14 Init+finalBarrier(4096)=1.17 ...
```

`InitBuffer`/张量构造阶段从 TPipe 之上的 ≈1.22 us 降到 ≈0.19 us；launch+Init 从 2.26 us 降到 1.14 us，发射地板不变；全量（full）相对降到 ≈0.68×（同平台 c0，逐几何绝对值只进 manifest）；K1 校验 A/Bp[l<Lo] 与冒烟输出逐字节不变。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

conv1d（Ascend310P3，dav-m200，8 个 AIV fuse 核）的 GEMM kernel（`gemm_m200.h::GemmEntry` 实例）按 `(mBlocks, nTiles, tilesPerSplit, units)` 划分 tile，`blockDim = min(units·N, 8)`。主会话核形态硬门时发现：自然任务数 `mBlocks·nTiles·N` 在三个例上 ≥ 8，但计划选出的 `units` 只有 1（c4：M=64 → mBlocks 1，nTiles 4，N 2 → 2 核）、2（c3：N 2 → 4 核）、5（c7：N 1 → 5 核），GEMM kernel 在 8 核卡上只占 2–5 核，不满足"核数打满或登记豁免"的形态约束。修法在 host：`PlanGemm` 选完 cfg/mBlocks/nTiles 后，若 `mBlocks·nTiles·N ≥ 8`，再沿 N 选一个 `nSplit` 使 `units = mBlocks·nSplit` 满足 `units·N ≥ 8`，并取"每核最多 tile 数最小"的 nSplit（平手取小）。kernel 代码零改动。

上板（profiler 冒烟逐例核对 Block Dim，官方 quick 10 例）：c3 `units=4, units·N=8, blockDim=8, maxTiles/core=1`；c4 `units=4, N=2, blockDim=8`；c7 `units=15, blockDim=8, maxTiles/core=2`；任务数 <8 的例（c0/c1/c2/c5/c6/c9）按小形状豁免不变。官方 quick 相对上一轮（同 DSO 路径只改 host 计划）逐例 asc 时延变化（+ 为变慢）：c3 −8.2%、c4 +5.3%、c7 +5.9%；asc 时延几何平均 −2.1%（+ 为变慢）；官方 speedup 几何平均相对 +3.2%（+ 为变好，含参考臂漂移）；逐例绝对 us 与几何平均值只进 manifest。输出与上一轮 `sha_out` 逐例相同（K 累加顺序不变）。

## 适用场景

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，任意需要评估"launch + Init 固定成本 vs 有效工作"的小 kernel。
- API 路径：kernel 入口 `dbg` 参数 + 提前 `return`；`torch.ops.load_library` + `torch_npu.profiler.profile` / `tensorboard_trace_handler` / `kernel_details.csv`；`conv3dv2_v8_fwd_dbg(dbgP, dbgG)` 之类的调试 op（不在生产路径）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0，torch_npu 2.x。
- 适用粒度：`platform_wide`（固定成本是 arch/runtime 级；数字随 CANN/torch_npu 版本变化）。
- 路线优先级：`recommended_fastpath`（测量方法本身零风险，不改生产路径）。
- 明确不适用 / 未验证场景：表中数字是本机微测值，不是通用预期收益；arch35/arch22 未验证；`msprof` 官方 quick 口径与 profiler 中位数口径不同，不可混用。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，向量 kernel，每次 launch 都要重新构造 kernel 对象的小 kernel（固定成本占比高）。
- API 路径：kernel 类成员变量 / 构造函数；`TPipe::InitBuffer`；标量调度（rank → unit 映射）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（慢标量核上对象构造与标量算术的代价是 arch 级）。
- 路线优先级：`recommended_fastpath`（无副作用，输出不变）。
- 明确不适用 / 未验证场景：更大的成员数组/其它 dtype 未量化；arch35/arch22 未验证。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，8 核向量设备上的多核 GEMM/卷积 kernel，host 侧决定 tile 划分与 `blockDim`。
- API 路径：host 侧 `PlanGemm`（tile 计划）→ `EXEC_KERNEL_CMD(conv3dv2_v8_gemm, dimG, …, mBlocks, nTiles, tilesPerSplit, units, …)`；kernel 内 unit→tile 映射按 `tilesPerSplit` 列块切分。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（8 核设备上任何"任务 ≥ 核但划分只用部分核"的 host 计划）。
- 路线优先级：`safety_fallback`——满足形态硬门（核数打满）的做法，性能不是正收益（两例变慢），只在形态门要求核数打满时采用；fallback 声明：接受 c4/c7 各约 +5–6% 的相对代价换取形态合规。
- 明确不适用 / 未验证场景：任务数本身 < 8 的小形状（应登记豁免而不是强行 K 维跨核归并）；A5（16 核以上）未验证。

## 根因

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

kernel 对象在每个核上按 launch 构造，带初始化的类成员数组要在慢标量核上逐元素清零/构造——2 KB（`ord_[256]` + `cost_[256]`，各 1 KB）在本机约 1.1 us，恰好落在 `InitBuffer`/张量构造阶段；`Cost()` + 插入排序 + `ux / ranges_` 整数除法是运行时标量算术，落在单元循环里，对 8 个以内的小例同样按 launch 计费。把它们换成"无状态的交错映射 + 减法循环"后，Init 阶段只剩 TPipe 构造与真正的 `InitBuffer`。

## 判别方法

1. 小 kernel 的 full 时间 − 空入口时间 < 1–2 us 时，优化有效工作的收益有限，先量固定成本；
2. 相邻掩码差分：若 `+InitBuffer` 与 `+TPipe` 的差值远大于 `InitBuffer` 个数应有的代价（每个 ≈0.03 us 量级），查 kernel 类成员数组/构造函数（见本卡〈判别方法〉补充案例「kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度」）；
3. 掩码跳过某段时必须保持事件 token 平衡，否则末尾 `PIPE_ALL` 挂死会把"跳过"变成"超时"（见 [自写 LoadData→L0B+Mmad 0x26](../runtime/m200_handwritten_loaddata_l0b_mmad_0x26_raw_launch.md) 的坏实践）。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

1. 用掩码分阶段计时：`launch+TPipe+InitBuffer` 与 `launch+TPipe` 的差值就是"张量构造/InitBuffer"阶段；若该差值远大于 `InitBuffer` 的数量应有的代价（本机 6 个 `InitBuffer` 约 0.2 us 量级），查 kernel 类的成员数组与带初始化的成员；
2. 把成员数组临时删成局部/去掉排序后再测同一掩码：差值回落即命中；
3. 单元循环里有 `/`、`%` 且除数是运行时变量，且每个单元只做几次，就是调度开销。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

1. profiler `kernel_details.csv` 的 Block Dim 列逐例核对：自然任务数 `mBlocks·nTiles·N ≥ 8` 却 Block Dim < 8 → 计划没填满；
2. 在 host 用 `g++` 单独编译 `PlanGemm` 做 10 例的离线对账（本例 `/tmp/plantest.cpp`），打印 `cfg/mBlocks/nTiles/tilesPer/units·N/blockDim/maxTiles_per_core`，与 profiler 对照一致后再上板；
3. 任何改动计划（不改 kernel）的优化，必须以上一轮输出的 `sha_out` 逐例相同作为正确性门。

## 解决配方

已验证的 K2 分阶段计时脚本（verbatim，`gemm_stages.py`；K1 的 `prep_stages.py` 同法，掩码集不同）：

```python
#!/usr/bin/env python3
"""K2 (conv3dv2_v8_gemm) stage timing via conv3dv2_v8_fwd_dbg(dbgP=0, dbgG): masks 0 full | 16 launch+Init(+TPipe dtor) | 32 launch floor.
usage: gemm_stages.py <out_dir> <cases>"""
import sys, os, glob, csv, statistics, json, torch, torch_npu
sys.dont_write_bytecode = True
OUT, CASES = sys.argv[1], [int(c) for c in sys.argv[2].split(",")]
os.makedirs(OUT, exist_ok=True)
WS = "/home/<user>/cannbot/plugins-community/ascendc-port-orchestrator/workspace/rework_native_free"
dso = sorted(glob.glob(os.path.join(WS, "conv1d", "tx_kernel", "build_dev", "conv3dv2_310p_ext*.so")))[0]
torch.ops.load_library(dso)
import hashlib; print("DSO", hashlib.sha256(open(dso, "rb").read()).hexdigest()[:16], flush=True)
T = torch_npu.profiler
exp = T._ExperimentalConfig(export_type=T.ExportType.Text, profiler_level=T.ProfilerLevel.Level1, aic_metrics=T.AiCMetrics.PipeUtilization, l2_cache=False, msprof_tx=False, op_attr=False, data_simplification=False, record_op_args=False, gc_detect_threshold=None)
MASKS = [0, 16, 32]
CASES_ALL = [(1,16,16,16,1),(2,16,32,32,3),(4,32,64,64,3),(2,64,128,32,3),(2,128,256,64,3),(1,32,50,32,7),(2,16,16,32,15),(1,80,144,80,3),(2,32,32,256,1),(5,16,40,64,3)]
op = torch.ops.npu.conv3dv2_v8_fwd_dbg
res = {}
for idx in CASES:
    n, ci, L, co, kw = CASES_ALL[idx]
    g = torch.Generator().manual_seed(20261014 + idx)
    x = torch.empty(n, ci, 1, 1, L, dtype=torch.float32).uniform_(-3, 3, generator=g).half().npu()
    w = torch.empty(co, ci, 1, 1, kw, dtype=torch.float32).uniform_(-3, 3, generator=g).half().npu()
    b = torch.empty(co, dtype=torch.float32).uniform_(-1, 1, generator=g).half().npu()
    calls = [(m, m) for m in MASKS for _ in range(4)]
    pdir = os.path.join(OUT, f"c{idx}"); os.makedirs(pdir, exist_ok=True)
    for m in MASKS: op(x, w, b, 0, m)
    torch.npu.synchronize()
    with T.profile(activities=[T.ProfilerActivity.CPU, T.ProfilerActivity.NPU], schedule=T.schedule(wait=0, warmup=1, active=1, repeat=1),
                   on_trace_ready=T.tensorboard_trace_handler(pdir), record_shapes=False, profile_memory=False, with_stack=False, with_modules=False, experimental_config=exp) as prof:
        for step in range(2):
            for m, _ in calls: op(x, w, b, 0, m)
            torch.npu.synchronize(); prof.step()
    kd = sorted(glob.glob(os.path.join(pdir, "**", "kernel_details*.csv"), recursive=True)); rows = []
    if kd:
        with open(kd[0], errors="replace") as f: rows = [r for r in csv.DictReader(f) if "v8_gemm" in (r.get("Name") or "")]
    per = {m: [] for m in MASKS}
    if len(rows) == len(calls):
        for (m, _), r in zip(calls, rows): per[m].append(float(r["Duration(us)"]))
    med = {m: (statistics.median(v) if v else None) for m, v in per.items()}
    res[idx] = {"shape": [n, ci, L, co, kw], "median_us_by_mask": med}
    f = med.get(0); i = med.get(16); lf = med.get(32)
    print(f"GEMMSTAGES c{idx} {(n,ci,L,co,kw)} full={f} init_only(16)={i} floor(32)={lf} | init={None if (f is None or i is None) else round(f-i,2)} pipeline={None if (f is None or i is None) else round(f-i,2)} rows={len(rows)}", flush=True)
json.dump(res, open(os.path.join(OUT, "gemm_stages.json"), "w"), indent=1)
print("GEMM_STAGES_DONE", flush=True)
```

注：脚本打印行里 `pipeline=` 与 `init=` 是同一表达式（`f-i`），`pipeline=` 标签是脚本 bug，勿引用；流水线 = full − init_only 需自行相减。

kernel 侧的掩码入口（verbatim）：K2 `GemmEntry` 开头 `if ((dbg & 32) != 0) return;                                                 // conv1d-v8 opt_iter_03: stage timing = launch floor`（`TPipe pipe;` 之前）；K1 `Process()` 开头 `if ((dbg_ & (256 | 2048)) != 0) return;` 与 `if ((dbg_ & 4096) != 0) return;`（见类成员数组卡的修后代码）。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

修前（v2，verbatim）：

```cpp
    __aicore__ inline void Process()
    {
        if ((dbg_ & 256) != 0) return;                                           // stage timing: launch + Init only
        const int32_t total = nX_ + nA_;                                          // units [0, nX_) = X, [nX_, total) = A chunks
        for (int32_t u = 0; u < total; ++u) { ord_[u] = u; cost_[u] = Cost(u); }
        for (int32_t i = 1; i < total; ++i) {                                     // insertion sort, heaviest first
            const int32_t cu = cost_[i], uu = ord_[i]; int32_t j = i - 1;
            while (j >= 0 && cost_[j] < cu) { cost_[j + 1] = cost_[j]; ord_[j + 1] = ord_[j]; --j; }
            cost_[j + 1] = cu; ord_[j + 1] = uu;
        }
        for (int32_t rk = core_; rk < total; rk += cores_) {
            const int32_t u = ord_[rk];
            if (u < nX_) DoX(u); else DoA(u - nX_);
        }
        PipeBarrier<PIPE_ALL>();
    }
```

```cpp
    int32_t ord_[256], cost_[256];
```

```cpp
    // rough per-unit cost (element / issue count) for the heaviest-first ordering
    __aicore__ inline int32_t Cost(int32_t u)
    {
        if (u < nX_) {
            const int32_t r = u % ranges_;
            int32_t c = (MinI(lbT_, (r + 1) * lbPer_) - r * lbPer_) * (c1n_ * 8 + kw_ * c1n_ * 16 + 40);
            if (r == 0) c += Lp_ * 16 / 16 + 40;                                         // constant bias block
            if (!aligned_) c += Ci_ * L_ / 16 + Ci_ * 4 + 60;                            // flat staging + table
            return c;
        }
        const int32_t g = u - nX_;
        return (directW_ ? aRows_ * Cp_ : aRows_ * K_) * 2 + aRows_ * 6 + 500;          // rows + table + column
    }
```

```cpp
        const int32_t n = ux / ranges_, r = ux % ranges_;
        const int32_t lb0 = r * lbPer_, nOut = MinI(lbPer_, lbT_ - lb0), R = MinI(R_, nOut + 1);
```

修后（opt_iter_03，verbatim）：

```cpp
    __aicore__ inline void Process()
    {
        if ((dbg_ & (256 | 2048)) != 0) return;                                   // stage timing: launch + Init (+tensor construction) only
        PipeBarrier<PIPE_ALL>();
        if ((dbg_ & 4096) != 0) return;                                           // stage timing: launch + Init + final barrier (no unit loop)
        const int32_t total = nX_ + nA_;                                          // units [0, nX_) = X, [nX_, total) = A chunks
        const int32_t m = MinI(nX_, nA_);
        for (int32_t rk = core_; rk < total; rk += cores_) {                      // interleaved X/A order (heaviest-first sort removed: scalar time)
            int32_t u;
            if (rk < 2 * m) { u = (rk & 1) ? nX_ + (rk >> 1) : (rk >> 1); }
            else { u = (nX_ > nA_) ? m + (rk - 2 * m) : nX_ + m + (rk - 2 * m); }
            if (u < nX_) DoX(u); else DoA(u - nX_);
        }
        PipeBarrier<PIPE_ALL>();
    }
```

```cpp
        // no runtime integer division on the scalar unit (slow): ux = n*ranges + r by subtraction (ranges <= lbT <= ~1024)
        int32_t n = 0, r = ux;
        while (r >= ranges_) { r -= ranges_; ++n; }
        const int32_t lb0 = r * lbPer_, nOut = MinI(lbPer_, lbT_ - lb0), R = MinI(R_, nOut + 1);
```

并删除 `int32_t ord_[256], cost_[256];` 与 `Cost()`（补丁脚本中以 `s.replace("    int32_t ord_[256], cost_[256];\n","")` 与按注释锚点切片删除）。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

修后（`conv3dv2_v8_sizes.h`，verbatim；核心是末尾的 core-fill override，其余与原 `PlanGemm` 相同，`nBatch` 为新增形参）：

```cpp
inline Plan PlanGemm(int32_t m, int32_t k, int32_t n, int32_t nBatch = 1) {
    // opt_iter_05 (2026-12-02, form gate + perf): when the natural task count mBlocks*nTiles*N >= cores, split along N so that
    // units*N >= cores (every core gets work); the cfg / mBlocks / nTiles choice below is unchanged.  Each tile's K accumulation
    // order is untouched, only which core runs which tile changes (outputs bit-identical, verified vs opt_iter_04 sha_out).
    const int32_t CORES = 8;
    const int32_t np_ = pad16(n), kp = pad16(k);
    Plan best{3, 1, 1, 1, 1}; double bestCost = -1.0;
    for (int ci = 0; ci < 10; ++ci) {
        const int32_t c = CFG_IDS[ci], mb = CFGS[ci][0], nb = CFGS[ci][1], kc = CFGS[ci][2];
        if (static_cast<int64_t>(mb) * kp * 2 + 2LL * nb * kc * 2 > 1024LL * 1024LL) continue;
        const int32_t mBlocks = std::max<int32_t>(1, (m + mb - 1) / mb), nTiles = std::max<int32_t>(1, (np_ + nb - 1) / nb);
        for (int32_t nSplit = 1; nSplit <= nTiles; ++nSplit) {
            const int32_t units = mBlocks * nSplit, waves = (units + CORES - 1) / CORES, tilesPer = (nTiles + nSplit - 1) / nSplit;   // opt04 cost model unchanged (cfg choice must stay bit-identical)
            const double eff = std::min(1.0, double(m) / double(mBlocks * mb)) * std::min(1.0, double(np_) / double(nTiles * nb));
            const double small = mb >= 128 ? 1.0 : (mb == 64 ? 0.75 : (mb == 32 ? 0.55 : 0.4));
            const int32_t chunksPer = (kp + kc - 1) / kc;                        // conv1d-v8: fewer K chunks = fewer fires
            const double cost = double(waves * units * mb * nb * tilesPer * chunksPer) / (eff * small);
            if (bestCost < 0.0 || cost < bestCost - 1e-9) { bestCost = cost; best = Plan{c, mBlocks, nTiles, tilesPer, units}; }
        }
    }
    // core-fill override for tasks >= cores: minimise the max tiles per core (ceil(units*N/8) * tilesPerSplit), ties -> smaller nSplit
    if (best.mBlocks * best.nTiles * nBatch >= CORES) {
        int32_t bestSplit = 0, bestPerCore = 0x7fffffff;
        for (int32_t nSplit = 1; nSplit <= best.nTiles; ++nSplit) {
            const int32_t units = best.mBlocks * nSplit;
            if (units * nBatch < CORES) continue;                                // must fill all cores
            const int32_t tilesPer = (best.nTiles + nSplit - 1) / nSplit;
            const int32_t perCore = ((units * nBatch + CORES - 1) / CORES) * tilesPer;
            if (perCore < bestPerCore) { bestPerCore = perCore; bestSplit = nSplit; }
        }
        if (bestSplit > 0) { best.units = best.mBlocks * bestSplit; best.tilesPerSplit = (best.nTiles + bestSplit - 1) / bestSplit; }
    }
    return best;
}
```

host 调用处（verbatim）：`Conv3DV2V8Host::PlanGemm(g.coPad, g.Kg, g.Lp, iN);   // opt_iter_05: core-fill nSplit when tasks >= 8`。

修前：`PlanGemm(int32_t m, int32_t k, int32_t n)` 无 `nBatch`，代价模型里 `waves = (units * nBatch + CORES - 1) / CORES`、`cost = … * units * nBatch * …`；无 core-fill override（首版把 `nBatch` 也乘进了 cost，会让 cfg 选择变化，第二版恢复 opt04 代价模型，只保留 override——两次补丁均在 trace 内）。

## 设计决策

- 选 profiler `kernel_details` 中位数而不是 `torch.npu.synchronize()` 墙钟：同步墙钟含 host 开销且首调含一次性设备任务，会把地板测高；
- 每个掩码重复 4 次取中位数、各几何单独进程内顺序固定，是为了避开首调冷时序（参考 [WaitFlag 只门控目的管](../runtime/m200_unconsumed_event_token_at_exit_hangs_next_kernel.md) 的首调用效应）；
- 放弃的候选：用 `msprof` 官方 quick 口径拆阶段——需要多次完整采集且口径与 profiler 不同，被放弃。
- 当前方案属 `recommended_fastpath`。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

- 放弃"代价优先"调度的理由：小例每核只有 1–2 个单元，排序收益为零，而 `Cost()` 本身含 `u % ranges_` 等除法；大例的负载均衡由 host 侧的单元划分保证，核内顺序只需 X/A 交错即可把重的 A 单元与轻的 X 单元配对。
- 事件 ID 用常量（`static_cast<event_t>(0)`…）而不是 `AllocEventID`：属同一轮 Init 精简，与 [裸 LocalTensor 破坏 cube GEMM](../runtime/m200_handwritten_loaddata_l0b_mmad_0x26_raw_launch.md) 的二分共同确定"常量 ID + TBuf"是安全组合。
- 当前方案属 `recommended_fastpath`。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

- 为何在 host 而不是 kernel：unit→tile 映射已由 `tilesPerSplit` 参数化，改 kernel 会动 K 累加顺序与事件 ring；host 改动可用 `sha_out` 逐字节对账。
- 为何"每核最多 tile 最小"而不是"units 最大"：`units·N` 超过 8 的整数倍会产生第二波，按 max tiles/core 选最平滑；平手取小 nSplit 少切 A 块。
- 代价（符号约定：asc 时延 + 为变慢，speedup + 为变好）：每核各自装载 A 块（c4 25 条、c7 15 条小 DMA）带来 MTE2 争用，c4/c7 asc 时延 +5.3%/+5.9%，c3 −8.2%；asc 时延几何平均 −2.1%（整体略快）；官方 speedup 几何平均 +3.2%（含参考臂漂移）——是形态合规的 fallback，不是普遍正收益。
- 放弃的候选：K 维跨核归并（改变累加顺序、引入确定性与同步风险，主会话裁决不做）。
- 当前方案属 `safety_fallback`。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.x（`torch_npu.profiler`），bisheng。
- 工具：`runs/conv1d_ko1/b2/gemm_stages.py`（K2）、`prep_stages.py`（K1，掩码 `[0, 63, 15, 31, 11, 75, 14, 142, 61, 7, 256, 512, 1024, 2048, 4096]`）、调试 op `conv3dv2_v8_fwd_dbg(dbgP, dbgG)` / `conv3dv2_v8_prep_dbg(dbg)`；产物 `kernel_details*.csv` 与 `gemm_stages.json`。
- 相关文件：`conv1d/op_kernel/arch20/conv3d_v2_310p_v8.h`（K1 `Process/Init`）、`conv1d/tx_kernel/kernels/gemm_m200.h`（K2 `GemmEntry`）、`conv1d/tx_kernel/op_host/conv3dv2_v8_host.cpp`（生产 `dbg=0`）。

## 完整代码

见"解决配方"中的 `gemm_stages.py`（完整、可直接运行：`python3 gemm_stages.py <out_dir> 0,1,8,4`）。

## 性能影响

本卡是测量方法与预算表，不含算子级加速比；各阶段绝对值为 Ascend310P3 + CANN 9.0.0 的微测值，只用于同平台预算。

## 预防

- 任何"固定成本占主导"的判断都要有空入口掩码实测，不要沿用其它平台/版本的数字；
- 跳过 epilogue/consumer 的掩码要同时跳过对应的 `SetFlag` 或补 `WaitFlag`。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

- kernel 类里不要放大成员数组（>几百字节）或带非平凡初始化的成员；调度状态用按 rank 的闭式映射或减法循环。
- 小 kernel 的调度路径避免运行时 `/`、`%`（除数为变量）；能用位运算/减法循环的优先。
- 用掩码分阶段计时把 Init 与单元循环拆开看，再决定优化哪一段（方法见本卡主文〈解决配方〉的 dbg 掩码分阶段计时）。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

- host 计划改动先用 `g++` 离线跑 10 例对账 `blockDim`，再上板；用 profiler Block Dim 列逐例确认。
- 任何"填满核"的规则都以"任务数 ≥ 核数"为前提；小形状按豁免登记，不要强行拆 K。

## 验证信号

来源：同一次 conv1d（Ascend310P3）opt_iter_03–05 的 K1/K2 分阶段计时，数字取自 profiler `kernel_details.csv` 中位数的工具输出。

- K2 发射地板（掩码 32）：0.701–0.869 us（精简前，c0/c1/c8/c4/c6/c9/c5/c2）；精简版 B 0.636–0.844 us（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- K2 launch+Init（掩码 16）− 地板：精简前 1.38–3.19 us 中 Init 部分 ≈0.8–1.0 us（c0 1.61−0.70=0.91；c4 1.56−0.75=0.81），精简版 B 后 c0 1.47−0.64=0.83、c4 1.42−0.71=0.71（来源平台：Ascend310P3；证据等级：tool_observed）
- K1（删成员数组后，c0/c1/c5/c9/c6/c2）：地板 0.83–0.86，+TPipe 0.93–1.01，+InitBuffer 1.12–1.19，+Init 1.14–1.19 us，+末尾屏障 1.14–1.19 us（来源平台：Ascend310P3；证据等级：tool_observed）
- 删成员数组前（c0）：地板 0.83，+TPipe 1.01，+InitBuffer 2.23，+Init 2.26 us——InitBuffer/构造阶段 ≈1.2 us（来源平台：Ascend310P3；证据等级：tool_observed）

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

来源：同一次 conv1d（Ascend310P3）opt_iter_03 的 K1 精简与分阶段计时（dev DSO，c0 几何，profiler 中位数）。

- 修前（已含单 TBuf + 常量事件 ID）：`launch floor(512)=0.83 launch+TPipe(1024)=1.01 launch+TPipe+InitBuffer(2048)=2.23 launch+Init(256)=2.26`（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 修后：`launch floor(512)=0.88 launch+TPipe(1024)=0.93 launch+TPipe+InitBuffer(2048)=1.12 launch+Init(256)=1.14 Init+finalBarrier(4096)=1.17`；InitBuffer/构造阶段由 TPipe 之上 ≈1.22 us 降到 ≈0.19 us；全量相对上一次测量 ≈0.68×（来源平台：Ascend310P3；证据等级：tool_observed）
- 正确性（验证跑在后续官方迭代 opt_iter_04 的候选构建上，本改动仍在生效）：K1 校验 10 例 A ok；对齐例 Bp ok；c5/c9 的 Bp 在 pad 列（l≥Lo）有修前即存在的错值 `nnz=310/11520`、`2025/15360`（另一根因，改前改后相同），`Bp[l<Lo] ok`（最后一次完整判定为 `Bp[l<Lo] ok | Bp[const] ok`）；两次调用逐字节相同；冒烟 10/10 两 bias 契约 `off=1.0000`；官方 opt_iter_03 精度两套判定 32/32 + 3 次逐位一致，`sha_out` 与上一轮逐例相同（来源平台：Ascend310P3；证据等级：tool_observed）

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

来源：同一次 conv1d（Ascend310P3）opt_iter_05 的 host core-fill 改动、冒烟 Block Dim 核对与官方 quick（与 opt_iter_04 同 DSO 路径、仅 host 计划不同）。

- 计划离线对账（`/tmp/plantest`）：c3 `mBlocks=2 nTiles=2 units=4 units·N=8 blockDim=8 maxTiles/core=1`；c7 `mBlocks=5 nTiles=3 units=15 units·N=15 blockDim=8 maxTiles/core=2`；c4 `units=4, N=2 → blockDim 8`（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 冒烟 10/10：两 bias 契约 `off=1.0000`、`bitwise2=True`、`nf=0`，逐例 Block Dim 与计划一致（来源平台：Ascend310P3；证据等级：tool_observed）
- 官方 quick 逐例相对上一轮的 asc 时延变化（磁盘 `performance.json` 复算；+ 为变慢）：c3 −8.2%、c4 +5.3%、c7 +5.9%，其余 7 例 |Δ| ≤ 10.1%（c0 −10.1% 为豁免例、未受规则影响，属噪声）；asc 时延几何平均 −2.1%（+ 为变慢）；官方 speedup 几何平均相对 +3.2%（+ 为变好，含参考臂漂移）；逐例绝对 us 与几何平均绝对值只进 manifest（来源平台：Ascend310P3；证据等级：artifact_verified）
- 正确性：`sha_out` 与 opt_iter_04 逐例相同（32/32，4 组），精度两套判定 32/32 + 3 次逐位一致（来源平台：Ascend310P3；证据等级：tool_observed）

## 失效边界

- 数字绑定 Ascend310P3 + CANN 9.0.0 + 本机 torch_npu 版本；不同 CANN/torch_npu 的 launch 路径成本会变。
- K2 "Init 内 6 个 InitBuffer ≈0.2 us"的细分是 agent 拆解叙述，未单独以工具输出落盘；K1 的 TPipe/InitBuffer 细分有工具输出。
- 推断可迁移：同代际其它 310P 产品（需重测地板）；arch35/arch22 未验证，不推断。
- 未决项：
  1. 把 K2 Init 的细分（TPipe+类构造 / SetGlobalBuffer×3 / 6×InitBuffer / Get-Fetch）以工具输出落盘（本次只在 agent 总结里）。
  2. 测两次 launch 合并后可省的固定成本上限（需自研轻量屏障，见 [SyncAll 诊断](../runtime/m200_syncall_gm_ub_usedcores_raw_launch_cost_and_limits.md)）。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

- 代价是平台与几何相关的微测值（8 核、小例）；成员数组更大或更多核时开销会更大，但未量化。
- 推断可迁移：同代际其它 310P 产品（同一标量核）；arch35/arch22 的标量核更快，未验证。
- 未决项：
  1. **优先项**：把"构造/InitBuffer 阶段 ≈1.1 us"进一步拆成"成员数组清零"与"对象构造其它部分"（例如只保留数组不做初始化、或改成局部数组）给出机制层归因；当前只有"删数组前后"的单点对比。
  2. 量化运行时整数除法的单次代价（本次与排序一起删除，未单独测量）。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

- 数字是同算子内两条路线（2–5 核 vs 8 核）的相对代价，不是通用预期收益；小 A 块 + 多核装载的形状可能变慢。
- 只验证了 8 核 dav-m200；更多核设备未验证，推断可迁移（规则与核数无关，需重测代价）。
- 未决项：
  1. 对 c4/c7 的 +5–6% 定位到机制（每核 A 块小 DMA 争用 vs 每核 tile 数变化），尝试 A 块单条 2D DMA 或共享 A 驻留。
  2. 量化"任务数 <8 的小形状"是否存在比豁免更优的 N 内切分（不引入 K 归并）。

## 坏实践

- 用 `synchronize()` 墙钟或官方 quick 口径代替 profiler 中位数拆阶段。
- 掩码跳过 epilogue 却保留其 `MTE2_V` 的 `SetFlag`（或反之）——末尾 `PIPE_ALL` 挂死，把阶段计时变成超时排查。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

- 用"代价优先排序"处理每核只有一两个单元的小形状——排序与代价函数本身比它省下的时间更贵。
- 把 `ux / ranges_` 这类小整数除法放在每个单元开头。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

- 把 `nBatch` 乘进 cost 模型后让 cfg 选择改变（首版补丁），这会改变 K chunk 与 tile 形状、输出不再逐字节可比——已回退为只加 override。
- 不核对 profiler Block Dim 就宣布"核数已打满"。

## 误诊

- 最初把 K1 Init 的 ≈1.5 us 全部归到 `TPipe`/`InitBuffer`，准备减少 `InitBuffer` 数量；掩码细分显示 `TPipe` ≈0.1、真正的 `InitBuffer` ≈0.2，大头是成员数组构造（见本卡〈误诊〉补充案例「kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度」）。

### 补充案例：kernel 类内 2 KB 成员数组+排序+除法拖慢 Init 与调度

- 最初把 Init 阶段的 ≈1.5 us 归到 `TPipe` 构造与 `InitBuffer` 本身，准备删 `InitBuffer` 数量；分阶段计时显示 `TPipe` 只占 ≈0.1–0.2 us、真正的 `InitBuffer` ≈0.2 us，大头在成员数组。

### 补充案例：host 计划按 nSplit 填满 8 核：kernel 不动、输出逐字节不变

- 主会话早先记录"K2 只用 1–8 核是 GEMM 形状所致（M 小），并非未利用的多核余量"——实际上 N 方向还有可切分的 nTiles，core-fill 后任务 ≥8 的例全部 8 核。
