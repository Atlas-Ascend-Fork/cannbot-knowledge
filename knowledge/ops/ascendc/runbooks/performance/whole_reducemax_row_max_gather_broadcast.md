---
type: "Runbook"
title: 384 次微 Max 换 WholeReduceMax + Gather 广播
description: 注意力 softmax 的行 max 原本逐行做 6 步折半 Max（64 行共 384 次）再 GetValue/Duplicate 广播；改为一次 WholeReduceMax（value 在 dst[2r]）+ 共享偏移表两次 Gather 后，attention kernel 约 1.9 倍，精度逐点不变。
tags: [task.optimization, topic.compute.reduction, topic.precision, topic.attention, topic.implementation.api_layer.high_level_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceRepeat.md
    role: primary
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/scatter_gather/Gather.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 384 次微 Max 换 WholeReduceMax + Gather 广播

## 现象

310P 纯 kernel 的双轴注意力，基线性能门没过（同一 10 例代表集几何平均低于 1.0x）。做 kernel 级剖析，attention kernel 是主项：每条 `kernel_details` 记录中 `scalar_ratio` 为 `0.755–0.757`，`vec_ratio` 0.620–0.622，`mte2_ratio` 0.071–0.073，`mac_ratio` 0.007——**标量占比远高于向量与搬运**。

源码里对应的是 softmax 的行统计段（每个 unit、每个 pass 都执行一次）：

```cpp
            // ---- pass 尾: 行 max 折半 → rm[] → -rm 广播块 ----
            for (int32_t r = 0; r < T64; ++r) {
                LocalTensor<float> rr = rmax[r * T64];
                Max(rr, rr, rr[32], 32);
                Max(rr, rr, rr[16], 16);
                Max(rr, rr, rr[8], 8);
                Max(rr, rr, rr[4], 4);
                Max(rr, rr, rr[2], 2);
                Max(rr, rr, rr[1], 1);
            }
            SetFlag<HardEvent::V_S>(evWs);   // max 树 → 标量 GetValue
            WaitFlag<HardEvent::V_S>(evWs);
            for (int32_t r = 0; r < T64; ++r) {
                rm[r] = rmax.GetValue(r * T64);
                Duplicate(rmT[r * T64], -rm[r], T64);
            }
```

即每 unit 每 pass：64 行 × 6 次极短的 `Max`（count 从 32 递减到 1）= 384 次向量 API 调用，外加一次 V→S 同步、64 次标量 `GetValue`、64 次 `Duplicate`。dav-m200 的每次向量 API 调用都有固定开销，count 越小固定开销占比越高，这与剖析里"标量/控制占比高、向量单元利用率不饱和"的画像一致。

## 适用场景

- 工程形态：raw-launch 纯 AscendC kernel（kernel 直调），kernel 内手写在线 softmax（QK Mmad → 行 max → exp → 行和 → AV Mmad）。
- API 路径：`WholeReduceMax(dst, src, mask, repeatTime, dstRepStride, srcBlkStride, srcRepStride)`（Level-2 行归约）、`Gather(dst, src, offsetTable, srcBaseAddr, count)`（按偏移表广播）、`Muls`、`PipeBarrier<PIPE_V>`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002 / dav-m200），CANN 9.1.0，上板实测。
- 适用粒度：`operator_family`（所有在 `[64,64]`/`[64,128]` 行块上做行 max/行和广播的注意力或归一化 kernel）。
- 路线优先级：`recommended_fastpath`（`WholeReduceMax + Gather` 一次性替掉折半树与标量广播）。
- 不适用/未验证：fp32 行很宽的形态（>128 列）时 `WholeReduceMax` 的 `srcRepStride`/mask 组合需要重新推（本 trace 只验证 64 列宽）；需要 `dstRepStride` 语义与 `WholeReduceSum` 混用的写法（两者单位不同，见「失效边界」）。

## 解决配方

关键点有三个：① 用 `WholeReduceMax` 一次算完 64 行；② 它把每行的 (value, idx) 成对写在 `dst[2r] / dst[2r+1]`，所以 offset 表的步长是"每行 2 个元素 = 8 字节"；③ 用一张 2048 项的偏移表分两批 `Gather` 把行值广播成 `[64,64]` 块，末尾 `Muls(-1)` 直接得到 `-rm`。

**before（逐行 6 步折半 Max + 标量 GetValue + Duplicate）**

```cpp
            // ---- pass 尾: 行 max 折半 → rm[] → -rm 广播块 ----
            for (int32_t r = 0; r < T64; ++r) {
                LocalTensor<float> rr = rmax[r * T64];
                Max(rr, rr, rr[32], 32);
                Max(rr, rr, rr[16], 16);
                Max(rr, rr, rr[8], 8);
                Max(rr, rr, rr[4], 4);
                Max(rr, rr, rr[2], 2);
                Max(rr, rr, rr[1], 1);
            }
            SetFlag<HardEvent::V_S>(evWs);   // max 树 → 标量 GetValue
            WaitFlag<HardEvent::V_S>(evWs);
            for (int32_t r = 0; r < T64; ++r) {
                rm[r] = rmax.GetValue(r * T64);
                Duplicate(rmT[r * T64], -rm[r], T64);
            }
            if (mode == 0) {
```

**after（一次 WholeReduceMax + 两次 Gather + Muls）**

```cpp
            // ---- pass 尾: WholeReduceMax + Gather 广播，消除 384 次微小 Max
            //      与逐行 GetValue/Duplicate。m200 max value 位于 stats[2r]。
            WholeReduceMax(stats, rmax, T64, T64, 1, 1, T64 / 8);
            PipeBarrier<PIPE_V>();
            Gather(rmT, stats, tab, 0, 2048);
            Gather(rmT[2048], stats[T64], tab, 0, 2048);
            Muls(rmT, rmT, -1.0f, T64 * T64);
            if (mode == 0) {
```

配套的脚手架改动（同一因果单元的一部分，缺一不可）：

```cpp
    // kernel 参数新增两张 GM 偏移表
    GM_ADDR q16, GM_ADDR k16, GM_ADDR vt, GM_ADDR outW,
    GM_ADDR maxTabG, GM_ADDR lenTabG,
    int32_t Bf, int32_t nh,
```
```cpp
    GlobalTensor<uint32_t> gmMaxTab, gmLenTab;
    gmMaxTab.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t*>(maxTabG), 2048);
    gmLenTab.SetGlobalBuffer(reinterpret_cast<__gm__ uint32_t*>(lenTabG), 2048);
```
```cpp
    pipe.InitBuffer(tabBuf, 2048 * sizeof(uint32_t));          // 32 行偏移表（两批 Gather）
```
```cpp
    LocalTensor<float> stats = mskTBuf.Get<float>();          // 归约后复用尾掩码空间
    LocalTensor<uint32_t> tab = tabBuf.Get<uint32_t>();
```
```cpp
    Load3DSetFMatrixCal(1, static_cast<uint16_t>(T64), pad0);   // 常量配置一次
    DataCopy(tab, gmMaxTab, 2048);
    SetFlag<HardEvent::MTE2_V>(ev2V);
    WaitFlag<HardEvent::MTE2_V>(ev2V);
```

偏移表在 host 预生成：表项 `k = r*64 + c`（r∈[0,32)，c∈[0,64)）取值 = 该行 value 槽的字节偏移 `8*r`（因为 value 在 `stats[2r]`，f32 → 2r×4B）。两批 `Gather` 共用同一张表，第二批的源基址换成 `stats[T64]`（= `stats[2*32]`）就覆盖 32–63 行。

顺带删掉了 `float rm[T64]` 这个标量数组（它只为旧广播路径存在），并把每槽的 pipe 事件 id 重新编号（新增 `ev2V`/`evV2`/`ev3V` 三个事件，避免与既有 set/wait 对撞）。

## 设计决策

- 为什么用 `WholeReduceMax` 而不是继续"折半树 + 标量广播"：折半树的调用次数与行数、宽度都绑定（64 行 × 6 步），固定开销被放大 384 倍；`WholeReduceMax` 一条指令覆盖 64 行，行数增长不增加调用数。
- 为什么保留 `Muls(-1)` 而不再做第二遍 Neg：max 的用途是 exp 前的减最大值，取负比再开一趟 Neg 少一次调用。
- 为什么偏移表放 GM 再由 kernel 一次性 `DataCopy` 到 UB：表是常量，host 生成一次；若在 kernel 内用 `SetValue` 现造 2048 项，会把刚消灭的标量开销原样搬回来。
- 为什么不顺手把行和倒数也向量化：同一轮试了（`Duplicate(1.0)+Div`），导致三个边界例越精度门，只保留了行 max 这一半（见另一条"Vector Div 求逆"卡）。
- 复用 `stats` 的空间来自尾掩码 buffer（`mskTBuf`）——UB 已被占满，这不是"随手借"，而是"归约发生在掩码使用之后"的生命周期结论；借错顺序会静默破坏掩码。

## 系统信息

- 平台/工具链：Ascend310P3、CANN 9.1.0、torch_npu 2.10.0.post3；`build.sh` + CMake raw-launch。
- 相关文件：`kernel/op76_attn_310p.cpp`（唯一 kernel 改动）、`host/op76_host.cpp`（生成两张 GM 偏移表并作为 kernel 参数传入；偏移表用 `torch.arange` 类常量构造）、`tests/profile_op76.py`（Level1 剖析，warmup=5/active=5）、`tests/test_op76.py`、`tests/test_op76_determinism.py`。
- 剖析口径：`kernel_details.csv` 的 `Duration(us)` 聚合后按 5 次采样求 per-call；`msprof_perf_summary.py --quick` 出代表集几何平均。

## 验证信号

来源：迁移性能优化过程，同二进制前后对照 + 剖析 CSV（来源平台：310p；证据等级：tool_observed）。

- 基线 attention kernel 的剖析画像：`blocks {'8'}`，7 条记录的 `scalar_ratio` 均为 0.755–0.757，`vec_ratio` 0.620–0.622，`mte2_ratio` 0.071–0.073（来源平台：310p；证据等级：tool_observed）。
- attention kernel 每调用耗时：优化后相对基线（逐行折半 Max 形态）在 case4 上约 1.91 倍、在 case7 上约 1.97 倍（来源平台：310p；证据等级：tool_observed；成对对比：WholeReduceMax+Gather 路线 vs 逐行折半 Max 路线）。
- linear kernel 时间基本不变（case4 上差异在个位数百分比内），确认收益来自 attention 侧而非环境漂移（来源平台：310p；证据等级：tool_observed）。
- 全量精度 50/50 PASS、附加 mixed 口径 36/50 与基线一致；确定性 case1/4/36/46 双跑 `bit_exact=True max_diff=0.0`（来源平台：310p；证据等级：tool_observed）。
- 代表集（10 例、warmup=3、repeats=1）几何平均相对基线提升约 14.8%，仍低于 1.0x 主门（来源平台：310p；证据等级：tool_observed）。

## 性能影响

attention kernel 相对原逐行折半 Max 形态约 1.9 倍（来源平台：310p；成对对比：向量归约路线 vs 折半树路线）。整轮层面，因为 host staging 与 linear 占比较高，代表集几何平均只提升了约 15%（同 10 例、同口径的前后对照），所以单点优化必须配合对整轮占比最高的那一段才能过门。

## 预防

- 看到 `scalar_ratio` 高、`vec_ratio` 却没饱和时，先数"热循环里有多少次极短向量调用"，而不是先怀疑搬运。
- 行归约优先用 Level-2 `WholeReduce*`；只有它真的不满足语义（例如需要跨行前缀）时才回退到手工树。
- 记住 dav-m200 上 `WholeReduceMax` 的结果在 `dst[2r]`（value）与 `dst[2r+1]`（idx）成对存放——偏移表 stride 按 2 元素算，写错就会广播到 idx 上（`Muls` 后符号/数值全错）。
- 借用"别的段的 buffer"前，先确认生命周期（本例尾掩码在归约之后才被覆盖）。
- 把偏移表放 host 侧常量 + kernel 一次 `DataCopy`，别在热路径里造表。

## 失效边界

- 只验证了 64 列行宽（`rmax`/`rmT` 均为 `[64,64]`）。行宽 > 128 或非 8 倍数时，`WholeReduceMax` 的 `srcRepStride`（本例 `T64/8`）与偏移表项数需重算（未验证）。
- `WholeReduceMax` 与 `WholeReduceSum` 的 `dstRepStride` 单位不同（一个按 (value,idx) 对、一个按元素），本卡只覆盖 Max 一侧；把同一套 stride 直接套到 Sum 上会错（未验证具体表现）。
- 该单元假定"行数固定 64"，因此两批 Gather 各 32 行；若行数变化，偏移表长度与批数都要跟着改。
- 未验证，推断可迁移：dav_m200 以外的平台若 `WholeReduce*` 的 dst 布局不同（没有 idx 槽），`8*r` 的步长要减半。
- 未决项：本卡未量化"偏移表 `DataCopy`（8 KB/次）"与"省下的 384 次调用"之间的净收益分解，只给了端到端成对对比。

## 坏实践

- 逐行写 6 步折半 `Max` 处理 `[64,64]` 的行 max：调用次数与形状绑定，行数一多就成倍放大。
- 用 `GetValue` 把向量结果搬回标量再 `Duplicate` 广播（热循环标量读）。
- 把归约结果直接当 `dst[r*64]` 用（忽略 `dst[2r]` 的成对布局）。
- 在 kernel 内 `SetValue` 现造偏移表。

## 误诊

- 一开始把整轮慢归因于"host staging 太多"（staging 确实占约四分之一），但剖析显示小例的 attention per-call 时间与 scalar 占比才是首要项（agent_reported 判断，tool_observed 修正）。
