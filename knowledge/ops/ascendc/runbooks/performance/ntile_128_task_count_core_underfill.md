---
type: "Runbook"
title: linear N-tile 64→128：任务数减半但小例掉核
description: 把 tiled GEMM 的 N 维 tile 从 64 放到 128（M/K 仍 64、cmatrixInitVal=(kb==0) 保 K 累加序），中例 linear 约 1.30 倍、整轮 device 时间降约 8%，但任务数减半后小例掉到核数以下、相对回退约 26%。
tags: [task.optimization, topic.tiling, topic.parallelism, topic.implementation, topic.data_movement.data_copy]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_store/DataCopy_L0CToUB.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# linear N-tile 64→128：任务数减半但小例掉核

## 现象

310P 纯 kernel 双轴注意力的性能优化已做过三件事（attention 行 max 向量化、natural-B staging、head 预展 QKV 权重），代表集几何平均被逐步抬升但始终没过 1.0x 门，其中 head 预展那一版还相对上一版回退了约 8%。剖析显示中例里 linear 投影是剩余大头（约三分之一），小例更接近一半。

原 tiled Linear 的切法是 M=64 / N=64 / K=64，`tasks = (Mp/64) * (Np/64)`，每个任务内部沿 K 循环 `kbN` 次 `Mmad`。N 方向 64 一档意味着任务数随 N 线性增长，而**每个任务的固定成本**（每槽的跨 pipe set/wait、L0C→UB 的 Fixpipe 读出、bias 加法、写出 `DataCopy`）都要付一遍。

单变量改动：**N-tile 64 → 128**，M 与 K 仍 64，`kb` 循环里保留 `mp.cmatrixInitVal = (kb == 0)`（首个 K tile 覆盖初始化 L0C，后续累加），以确保 K 维累加顺序逐位不变。

## 适用场景

- 工程形态：raw-launch 纯 AscendC kernel（kernel 直调），tiled GEMM 由 `Mmad` + Fixpipe/L0C 读出组成，host 负责把 M/N/K pad 到 tile 倍数并 launch。
- API 路径：`Mmad(mp)`（m/n/k 参数与 `cmatrixInitVal`）、`DataCopy(tD, l0c, DataCopyParams(4, 8, 0, 0), epM)`（L0C→UB 的 `DataCopyEnhancedParams`）、`LoadData2D` 的 `n` 分片、以及带 2D stride 的输出 `DataCopy`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002 / dav-m200），CANN 9.1.0，上板实测。
- 适用粒度：`operator_family`（所有 M/K 固定、沿 N 展开任务的 tiled GEMM / 线性层）。
- 路线优先级：`recommended_fastpath`（中大规模形状）；对任务数会掉到核数以下的**小形状**属 `safety_fallback`（需要按形状选 tile，见「失效边界」）。
- 不适用/未验证：Np 不足 128 的小 N（会强制 pad 到 128，多算零列）；L0C 放不下 `64×128×4B` 的更宽 tile（未验证上限）。

## 解决配方

新增一个独立 kernel 文件 `kernel/op76_linear128_310p.cpp`（保留原 64 版文件用于对照），host 把 N 一律 pad 到 128 并改 launch 目标。

**tile 常量与任务分解**

```cpp
namespace {
constexpr int32_t TM = 64;
constexpr int32_t TN = 128;
constexpr int32_t TK = 64;
constexpr int32_t VCH = 4096;
}  // namespace

extern "C" __global__ __aicore__ void op76_linear128_310p(
    GM_ADDR x16, GM_ADDR w16, GM_ADDR biasF, GM_ADDR addIn, GM_ADDR out,
    int32_t Mp, int32_t Np, int32_t Kp,
    int32_t hasBias, int32_t hasAdd, int32_t outF16) {
    const int32_t core = GetBlockIdx();
    const int32_t nCores = GetBlockNum();
    const int32_t mbN = Mp / TM;
    const int32_t nbN = Np / TN;
    const int32_t kbN = Kp / TK;
    const int32_t tasks = mbN * nbN;
```

**K 累加顺序不变的关键一行（与 64 版相同）**

```cpp
            mp.cmatrixInitVal = (kb == 0);
            Mmad(l0c, l0a, l0b, mp);
            SetFlag<HardEvent::M_S>(evMS);
            WaitFlag<HardEvent::M_S>(evMS);
        }
```

**L0C 读出改成"两个 64 列半幅"**（`epM` 的矩阵模式一次写 32 KB 足迹，128 列要分两趟；dst 必须留出足够空间）

```cpp
        const int64_t outBase = static_cast<int64_t>(mb) * TM * Np + nb * TN;
        for (int32_t c0 = 0; c0 < TN; c0 += 64) {
            DataCopy(tD, l0c[c0 * TM], DataCopyParams(4, 8, 0, 0), epM);
            SetFlag<HardEvent::MTE3_V>(ev3V);
            WaitFlag<HardEvent::MTE3_V>(ev3V);
            for (int32_t n16 = 0; n16 < 4; ++n16) {
                for (int32_t m16 = 0; m16 < 4; ++m16) {
                    DataCopy(oF[(m16 * 16) * TN + c0 + n16 * 16],
                             tD[1024 * n16 + 256 * m16],
                             DataCopyParams(16, 2, 0, (TN - 16) / 8));
                }
            }
            SetFlag<HardEvent::V_MTE3>(evZa);
            WaitFlag<HardEvent::V_MTE3>(evZa);
            SetFlag<HardEvent::MTE3_V>(ev3V);
            WaitFlag<HardEvent::MTE3_V>(ev3V);
        }
```

**输出/addIn 的 2D stride 跟着 tile 宽改写（f16 `/16`、f32 `/8`，`Np` 已按 128 对齐）**

```cpp
        if (hasAdd) {
            if (outF16) {
                DataCopy(aH, gmAddH[outBase],
                         DataCopyParams(TM, TN * 2 / 32,
                                        static_cast<uint16_t>((Np - TN) / 16), 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
                Cast<float, half>(aF, aH, RoundMode::CAST_NONE, TM * TN);
            } else {
                DataCopy(aF, gmAddF[outBase],
                         DataCopyParams(TM, TN * 4 / 32,
                                        static_cast<uint16_t>((Np - TN) / 8), 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
            }
            for (int32_t off = 0; off < TM * TN; off += VCH) {
                Add(oF[off], oF[off], aF[off], VCH);
            }
        }
```

**host 侧（同一因果单元）**

```cpp
int64_t round128(int64_t x) {
    return (x + 127) / 128 * 128;
}
```
```cpp
    const int64_t Mp = round64(M), Cp = round128(C), Ip = round64(inner);
    const int64_t NQKV = 3 * inner, NQKVp = round128(NQKV);
```
```cpp
    const int64_t tasks = (Mp / 64) * (Np / 128);
```
```cpp
    const uint32_t ret = aclrtlaunch_op76_linear128_310p(
```
并在 CMake 的 `ascendc_library(kernels STATIC ...)` 里把源文件换成 `kernel/op76_linear128_310p.cpp`。

## 设计决策

- 为什么只放 N、不动 M/K：K 维 tile 决定 `Mmad` 的累加顺序，动它就会改数值轨迹（本迁移要求与 eager 逐位贴合）；M 维放大则抬 L0C 与 UB 需求。放 N 对累加顺序零影响——这是"性能改动但精度逐点不变"的前提。
- 为什么保留 `cmatrixInitVal = (kb == 0)`：tile 变大后 L0C 里是 `64×128` 累加器，若首 tile 不清零就会把上一任务的残值累进来（在 64 版里靠这一行保证正确，128 版必须照抄）。
- 为什么 L0C 读出分两趟：`DataCopy(..., epM)` 的矩阵模式一次固定写 32 KB 足迹（与 tile 宽无关），128 列必须按 64 列两趟搬，并且 dst 缓冲要按 2 倍足迹预留，否则会覆盖相邻 buffer。
- 为什么不去动 bias 加法（仍逐行 `Add`）：bias 是 `[TN]` 行广播，改宽后行数不变（仍 TM 行），收益小、风险（行广播形态）大。
- 已知代价：任务数按 `(Mp/64)*(Np/128)` 最多减半，**小形状会掉到核数以下**（本例小 case 的 Block Num 从 8 变成 6，8 已被核数截断），单核固定成本摊不开，所以小例回退。

## 系统信息

- 平台/工具链：Ascend310P3、CANN 9.1.0、torch_npu 2.10.0.post3；`build.sh` + CMake（`ascendc_library`）。
- 相关文件：`kernel/op76_linear128_310p.cpp`（新增）、`kernel/op76_linear_310p.cpp`（保留的 64 版）、`host/op76_host.cpp`（`round128`/任务数/launch 目标/N pad）、`CMakeLists.txt`（源文件切换）、`tests/test_op76.py`、`tests/test_op76_determinism.py`。
- 代表集口径：`msprof_perf_summary.py --quick`，10 例，warmup=3、repeats=1，按 `Task_Duration` 聚合。

## 验证信号

来源：引入 N-tile=128 的那一轮性能优化，同代表集、同口径的前后对照（来源平台：310p；证据等级：tool_observed）。

- 风险探针 6/6 通过且误差与基线路线逐点一致（case1/4/7/11/36/46）（来源平台：310p；证据等级：tool_observed）。
- 全量 50/50 PASS、附加 mixed 口径 36/50 与基线相同；确定性双跑 bit-exact（来源平台：310p；证据等级：tool_observed）。
- 中例 linear 每调用相对基线（N-tile=64）约 1.30 倍，该例 device 时间相对基线下降约 8.4%（来源平台：310p；成对对比：N-tile 128 路线 vs N-tile 64 路线；证据等级：tool_observed）。
- 小例 linear 每调用相对基线（N-tile=64）回退约 26%（同 shape 前后对照），原因是任务数减半后核占用下降（来源平台：310p；证据等级：tool_observed）。
- 代表集几何平均相对基线提升约 8.9%，首次跨过 1.0x 主门（来源平台：310p；证据等级：tool_observed）。

## 性能影响

中大规模形状：linear 约 1.30 倍、整轮 device 时间约 -8.4%（来源平台：310p，参照 N-tile=64 路线）。小形状：linear 相对回退约 26%（同上参照）。净效果取决于代表集的形状分布——本算子代表集里中例权重更大，所以整轮是净收益并把几何平均推过门。

## 预防

- 放大 tile 前先算任务数：`tasks = (M/tileM)*(N/tileN)` 与核数比，任务数掉到核数以下时必然丢占用，此时应做"按形状选 tile"而不是全局放大。
- 换 tile 宽必须同步改所有 `(Np - TN)/…` 的 stride、`LoadData2D` 的 `n` 分片数、L0C 读出趟数、UB buffer 尺寸（本例 `tDBuf` 按 2× 足迹预留）。
- 逐位保真类迁移里，性能改动要挑"不进入 K 累加顺序"的维度（N 或 M 的 tile 划分），并在改动后跑确定性双跑。

## 失效边界

- 小 N 形状（`NQKVp` 刚过 64 但不到 128）会因 pad 到 128 多算零列，相对收益可能为负（本 trace 未单列这类 case 的读数）。
- 更大的 N-tile（256）未验证：L0C `64×256×4B = 64 KB` 与 UB 足迹会逼近上限；且更少任务会进一步恶化小例。
- 验证平台只有 310P；其他平台的 L0C 容量与 epM 足迹不同，tile 上限需重算（未验证，推断可迁移的是"tile 放大→任务数减少→小例掉核"这一权衡）。
- 未决项：本卡未给出"按形状自动选 64/128"的实现与门限（本 trace 采用全局 128 并接受小例回退），若要真正消除小例回退，需按 `tasks >= nCores` 做双版本分派并验证。

## 坏实践

- 只放大 N-tile 而忘了 `cmatrixInitVal` 的首 tile 清零——残值累加，误差表现为"某些行整体偏移"。
- 换 tile 宽后沿用旧的 `(Np-64)/16` stride 或旧的 `LoadData2D` 分片数。
- 用 L0C 一次搬 128 列（epM 固定 32 KB 足迹，会踩到相邻 buffer）。
- 只看代表集几何平均不分解，把小例的回退当成噪声。
