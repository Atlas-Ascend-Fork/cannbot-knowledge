---
type: "Runbook"
title: "topk 向量化 rank-count 在 m200 不收敛"
description: "逐元素 topk 改向量 rank-count 时，f32→s32 CAST_NONE 静默不转换、float 张量 Select 不可编译、ReduceSum 切片不可观测，两次探针失败后回退。"
tags: [task.debugging, topic.compute.ordering, topic.implementation.api_layer.basic_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# topk 向量化 rank-count 在 m200 不收敛
## 现象

SlaFwd 的 `sla_topk` 原本是逐元素标量实现：对每个 j 用 `v.GetValue(j)` 比较、`out.SetValue(j)` 写回，热循环含大量 `GetValue/SetValue` 与同步。入口画像显示 `sla_topk` 在 case40 占 kernel 时间 28.3%、case46 10.3%，是清理「热循环标量环」和提性能的主要目标之一。

尝试把它改成「向量化 rank-count」：对每个 j 用向量比较统计 `rank_j = #{i: v_i > v_j} + #{i<j: v_i == v_j}`，再用前缀和 + Scatter 升序发射 lut。设计上热循环零 `GetValue/SetValue`（每行只保留 1 个 nvalid 标量）。实现编译通过后，等价性探针连续失败：

- `lut` 输出出现 float 位型（`1116864512 = 0x42920000 = 73.0f`、`1065353216 = 1.0f`），而不是 int 索引；
- nk=16 的小例 `got=[0,0,0,0]`（应为 `[2,6,13,14]`）；
- 两次修复（CAST_RINT、8-slot 32B 对齐 + Gather 压实）后仍失败；
- 按「同一实现缺陷连续 2 次不收敛即回退」纪律回退，回退后全量重建二进制与 R3 逐位一致（`51d48a4b`）。

## 适用场景

- 工程形态：kernel 直调（Ascend C 基础 API）。
- API 路径：`Compare`/`Compares`/`Select`、`ReduceSum`（Level-2）、`CreateVecIndex`、`Cast(float→int32)`、`Scatter`、`Gather`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 的 topk 向量化）；API 约束可迁移到同类 rank-count/散射实现。
- 路线优先级：banned（该实现路线）。
- 不适用/未验证：AscendC TopK 高阶 API 路线（本 trace 未实测，仅做过可行性调研）；小 nk/无平局的简化场景未单独验证成功。

## 根因（API 行为实证）

两次探针失败定位到多个 dav-m200 基础 API 的行为与预期不符：

1. **`Cast(float→int32)` 不支持 `CAST_NONE`**。头文件 `kernel_operator_vec_vconv_impl.h` 的 f32→s32 分支只接受 `CAST_RINT/FLOOR/CEIL/ROUND/TRUNC`；`CAST_NONE` 走 `ASCENDC_ASSERT(false, ...)`，release 构建下 assert 被编掉 → **完全不转换**，目标 buffer 保持未初始化（探针里因此出现 float 位型）。改用 `CAST_RINT` 后编译/运行通过，但探针仍失败（还有别的问题）。
2. **float 张量-张量 `Select`（vsel）不可编译**。构建报 `dav_m200/kernel_operator_vec_cmpsel_impl.h:418/442: error: the 1st parameter maybe need a type '__ubuf__ half *'`；`vsel` 的 tensor-tensor 模式在本平台只支持 half/float 的某些组合，float/int32 的 Select 不可用。改用 float 算术混合 `maskF*(real-dummy)+dummy` 绕过。
3. **`ReduceSum` 的 dst 切片不可观测**。`ReduceSum(rankF[j], t1, work, NP)` 的 rank 没有落到 `rankF[j]`；换成 32B 对齐的 `rankSlots[j*8]` 再用 Gather 压实，仍得不到可观测的 rank。结合 `CreateVecIndex` 首块用标量 `SetValue` + S_V 标志的实现，怀疑标量存储/向量标志交互导致 ramp/散射源未按预期进入 Scatter。
4. **`CreateVecIndex`（int32）首块用标量 `SetValue`**：`CreateVecIndexOneBlk` 对前 8 个元素逐个 `dst.SetValue(i, ...)`，再 `SetFlag/WaitFlag<S_V>`；在本内核语境下未观察到 int32 ramp 进入 Scatter 源（也可能是 rank 从未写入导致后续全错）。

## 尝试实现（完整 kernel，供重建）

```cpp
extern "C" __global__ __aicore__ void sla_topk(
    GM_ADDR vGm, GM_ADDR idxGm, GM_ADDR lutGm, GM_ADDR nvGm, int64_t rows, int64_t nk,
    int64_t nkp, int64_t k, int64_t kp, int64_t dtypeMode, int64_t len, int64_t blkk)
{
    GlobalTensor<float> gV;
    GlobalTensor<int32_t> gLut;
    GlobalTensor<int32_t> gNv;
    gV.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(vGm));
    gLut.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t *>(lutGm));
    gNv.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t *>(nvGm), 1 << 20);

    TPipe pipe;
    TBuf<TPosition::VECCALC> bNv;
    TBuf<TPosition::VECCALC> bV;
    TBuf<TPosition::VECCALC> bT1;
    TBuf<TPosition::VECCALC> bT2;
    TBuf<TPosition::VECCALC> bT3;
    TBuf<TPosition::VECCALC> bVbj;
    TBuf<TPosition::VECCALC> bOne;
    TBuf<TPosition::VECCALC> bMask;
    TBuf<TPosition::VECCALC> bRank;
    TBuf<TPosition::VECCALC> bScanA;
    TBuf<TPosition::VECCALC> bScanB;
    TBuf<TPosition::VECCALC> bJF;
    TBuf<TPosition::VECCALC> bOffsD;
    TBuf<TPosition::VECCALC> bOffsR;
    TBuf<TPosition::VECCALC> bJIdx;
    TBuf<TPosition::VECCALC> bTabZ;
    TBuf<TPosition::VECCALC> bWork;
    TBuf<TPosition::VECCALC> bLut;
    TBuf<TPosition::VECCALC> bH;
    const int32_t NK = static_cast<int32_t>(nk);
    const int32_t NKP = static_cast<int32_t>(nkp);            // 8-multiple row stride
    const int32_t KP = static_cast<int32_t>(kp);              // 8-multiple lut row stride
    // Level-2 reductions are only reliable on whole 64-lane repeats (dav-m200 errata):
    // work on a 64-multiple padded width and keep the pad lanes neutral.
    const int32_t NPI = (NKP + 63) / 64 * 64;
    const uint32_t NP = static_cast<uint32_t>(NPI);
    const uint32_t nb = static_cast<uint32_t>(NPI * sizeof(float));
    pipe.InitBuffer(bV, nb);
    pipe.InitBuffer(bT1, nb);
    pipe.InitBuffer(bT2, nb);
    pipe.InitBuffer(bT3, nb);
    pipe.InitBuffer(bVbj, nb);
    pipe.InitBuffer(bOne, nb);
    pipe.InitBuffer(bMask, NP / 8 + 64);
    pipe.InitBuffer(bRank, nb);
    pipe.InitBuffer(bScanA, nb);
    pipe.InitBuffer(bScanB, nb);
    pipe.InitBuffer(bJF, nb);
    pipe.InitBuffer(bOffsD, static_cast<uint32_t>(NPI) * sizeof(int32_t));
    pipe.InitBuffer(bOffsR, static_cast<uint32_t>(NPI) * sizeof(int32_t));
    pipe.InitBuffer(bJIdx, static_cast<uint32_t>(NPI) * sizeof(int32_t));
    pipe.InitBuffer(bTabZ, static_cast<uint32_t>(NPI) * sizeof(uint32_t));
    pipe.InitBuffer(bWork, 1024);
    pipe.InitBuffer(bLut, static_cast<uint32_t>(KP + NPI) * sizeof(int32_t));
    pipe.InitBuffer(bH, NP * sizeof(half));
    pipe.InitBuffer(bNv, 8 * sizeof(int32_t));
    LocalTensor<float> v = bV.Get<float>();
    LocalTensor<float> t1 = bT1.Get<float>();
    LocalTensor<float> t2 = bT2.Get<float>();
    LocalTensor<float> t3 = bT3.Get<float>();
    LocalTensor<float> vbj = bVbj.Get<float>();
    LocalTensor<float> one = bOne.Get<float>();
    LocalTensor<uint8_t> mask = bMask.Get<uint8_t>();
    LocalTensor<float> rankF = bRank.Get<float>();
    LocalTensor<float> scanA = bScanA.Get<float>();
    LocalTensor<float> scanB = bScanB.Get<float>();
    LocalTensor<float> jf = bJF.Get<float>();
    LocalTensor<int32_t> offsD = bOffsD.Get<int32_t>();
    LocalTensor<int32_t> offsR = bOffsR.Get<int32_t>();
    LocalTensor<int32_t> jidxI = bJIdx.Get<int32_t>();
    LocalTensor<uint32_t> tabZ = bTabZ.Get<uint32_t>();
    LocalTensor<float> work = bWork.Get<float>();
    LocalTensor<int32_t> lutI = bLut.Get<int32_t>();
    LocalTensor<half> htmp = bH.Get<half>();
    LocalTensor<int32_t> nvT = bNv.Get<int32_t>();

    Duplicate(one, 1.0f, NPI);
    Duplicate(tabZ, static_cast<uint32_t>(0), NPI);
    CreateVecIndex(jf, 0.0f, NP);
    CreateVecIndex(jidxI, static_cast<int32_t>(0), NP);
    // unique dummy scatter slots for non-selected lanes: (KP + i) * 4 bytes
    Adds(offsD, jidxI, static_cast<int32_t>(KP), NPI);
    Muls(offsD, offsD, static_cast<int32_t>(4), NPI);
    // padding lanes (j >= NK) must never be selected
    Duplicate(rankF, 3.0e38f, NPI);
    PipeBarrier<PIPE_V>();

    const float kf = static_cast<float>(k);
    const float blkkf = static_cast<float>(blkk);
    const float lenf = static_cast<float>(len);
    const int64_t step = static_cast<int64_t>(GetBlockNum());
    for (int64_t r = static_cast<int64_t>(GetBlockIdx()); r < rows; r += step) {
        CopyIn(v, gV, r * NKP, NKP);
        if (NPI > NKP) {
            Duplicate(v[NKP], -3.0e38f, NPI - NKP);
        }
        PipeBarrier<PIPE_ALL>();
        // golden: `pooled = (...).to(dtype)` then `topk(pooled.float())` — one rounding
        if (dtypeMode != 0) {
            Bf16Round(v, t1, NPI);
        } else {
            Cast(htmp, v, RoundMode::CAST_NONE, NPI);
            PipeBarrier<PIPE_V>();
            Cast(v, htmp, RoundMode::CAST_NONE, NPI);
        }
        PipeBarrier<PIPE_V>();
        // rank_j = #{i: v_i > v_j} + #{i<j: v_i == v_j}.  The value scalar v_j is
        // broadcast with a vector Gather (zero offset table + base j*4), so the hot loop
        // contains no GetValue/SetValue and no per-j pipe sync; the reduced rank lands
        // directly in rankF[j] through the reduce destination slice.
        for (int32_t j = 0; j < NK; ++j) {
            const uint32_t base = static_cast<uint32_t>(j) * sizeof(float);
            Gather(vbj, v, tabZ, base, NP);
            Compare(mask, v, vbj, CMPMODE::GT, NP);
            Select(t1, mask, one, 0.0f, SELMODE::VSEL_TENSOR_SCALAR_MODE, NP);
            Compare(mask, v, vbj, CMPMODE::EQ, NP);
            Select(t2, mask, one, 0.0f, SELMODE::VSEL_TENSOR_SCALAR_MODE, NP);
            Compares(mask, jf, static_cast<float>(j), CMPMODE::LT, NP);
            Select(t3, mask, one, 0.0f, SELMODE::VSEL_TENSOR_SCALAR_MODE, NP);
            Mul(t2, t2, t3, NP);
            Add(t1, t1, t2, NP);
            ReduceSum(rankF[j], t1, work, NP);
        }
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        // selection + ascending emission, fully vectorized: mask = rank < k, prefix =
        // inclusive scan(mask), lut[prefix-1] = j via a byte-offset Scatter.
        Compare(mask, rankF, kf, CMPMODE::LT, NP);
        Select(scanA, mask, one, 0.0f, SELMODE::VSEL_TENSOR_SCALAR_MODE, NP);
        for (int32_t sh = 1; sh < NPI; sh <<= 1) {
            Duplicate(scanB, 0.0f, sh);
            Add(scanB[sh], scanA, scanA[sh], NPI - sh);
            LocalTensor<float> sw = scanA;
            scanA = scanB;
            scanB = sw;
        }
        Muls(t2, scanA, 4.0f, NP);           // (prefix-1)*4, exact integers in fp32
        Adds(t2, t2, -4.0f, NP);
        Cast(offsR, t2, RoundMode::CAST_NONE, NP);
        Select(offsR, mask, offsR, offsD, SELMODE::VSEL_TENSOR_TENSOR_MODE, NP);
        Scatter(lutI, jidxI, offsR.ReinterpretCast<uint32_t>(), 0u, NP);
        // nvalid = sum_j clamp(len - lut_j*blkk, 0, blkk) over the selected blocks
        Muls(t1, jf, -blkkf, NP);
        Adds(t1, t1, lenf, NP);
        Maxs(t1, t1, 0.0f, NP);
        Mins(t1, t1, blkkf, NP);
        Select(t1, mask, t1, 0.0f, SELMODE::VSEL_TENSOR_SCALAR_MODE, NP);
        ReduceSum(t2, t1, work, NP);
        SetFlag<HardEvent::V_S>(0);
        WaitFlag<HardEvent::V_S>(0);
        const int32_t nvSum = static_cast<int32_t>(t2.GetValue(0));
        Duplicate(nvT, nvSum, 8);
        SetFlag<HardEvent::V_MTE3>(0);
        WaitFlag<HardEvent::V_MTE3>(0);
        CopyOut(gLut, lutI, r * KP, KP);
        CopyOut(gNv, nvT, r * 8, 8);
        PipeBarrier<PIPE_ALL>();
    }
}
```

两次修复记录：
- 第一次：`Cast(offsR, t2, RoundMode::CAST_RINT, NP)`（f32→s32 的 CAST_NONE 不支持）；
- 第二次：rank 落 32B 对齐 slot（`ReduceSum(rankSlots[j*8], ...)` + `Gather` 压实）并改用 float 算术混合绕过 tensor-tensor Select。

两次探针仍失败后回退：从 R3 快照恢复 `sla_kernels.cpp`/`sla_softmax.cpp`/`sla_host.cpp`/`ops.h`/`register.cpp`，`rm -rf build && bash build.sh` 得到二进制 `51d48a4b...`，与 R3 门禁二进制逐位一致；R3 的精度 50/50、确定性 5/5 继续有效。

## 设计决策

- 选 rank-count 而不是 AscendC TopK 高阶 API：TopK API 需要 host tiling + stack buffer 集成，时间盒内风险高；rank-count 理论上只依赖基础向量 API。
- 设计上把热循环做成零 GetValue/SetValue（每行 1 个 nvalid 控制标量），试图同时满足性能与形态门。
- 回退决策遵循「同一实现缺陷连续 2 次不收敛即回退」纪律，避免沉没成本。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200），8 AIV。
- 相关文件：`op_kernel/sla_kernels.cpp`（`sla_topk`）、`op_host/sla_host.cpp`（`sla_topk_probe`）、`perf/101_SlaFwd/opt_iter_04/topk_equiv_probe.py`。
- 探针语义：`rank_j = #{i: v_i > v_j} + #{i<j: v_i == v_j}`；`lut = [j ascending: rank_j < k]`（与旧逐元素实现/golden 的 stable topk 一致）。

## 预防

- 在 dav-m200 上用 `Cast(float→int32)` 必须显式给 `CAST_RINT/TRUNC/FLOOR/...`；`CAST_NONE` 在 release 下会静默不转换（assert 被编掉）。
- 不要假设 float 的 tensor-tensor `Select` 可用：先用一个最小 kernel 编译验证 dtype/模式组合。
- `ReduceSum` 的 dst 切片/对齐行为要用最小 dump 验证，不要假定 `rankF[j]` 一定可写。
- 对 rank-count 这种多阶段依赖（Compare→Select→ReduceSum→Scatter），先做逐阶段 dump 探针，再写完整 kernel。

## 验证信号

- 等价性探针两次失败：`lut` 出现 float 位型（`1116864512=0x42920000=73.0f`、`1065353216=1.0f`）；nk=16 小例 `got=[0,0,0,0]` vs `ref=[2,6,13,14]`；随机/ties/all-equal/k-sweep/大 nk 全部 FAIL（来源平台：310p；证据等级：tool_observed）。
- 构建实证：`Compare(mask, rankF, kf, ...)` 标量/张量重载不匹配；float 张量-张量 Select 报 `vsel ... need '__ubuf__ half *'`（来源平台：310p；证据等级：tool_observed）。
- 头文件实证：f32→s32 的 `CAST_NONE` 分支是 `ASCENDC_ASSERT(false, ...)`；`CreateVecIndexOneBlk` 用逐元素 `SetValue` + S_V（来源平台：310p；证据等级：tool_observed）。
- 回退后全量重建二进制 `51d48a4b26f8016f0d8f2960584dc67fcfec987f75bd97513a8ee8a452a33244`，与 R3 门禁二进制逐位一致；恢复后 smoke 3 例通过（maxabs 7.8e-3/1.6e-2/7.8e-3）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0；其它 SoC 的 Cast/Select/reduce 行为未验证（不推断可迁移）。
- 本卡否定的是「Compare/Select/ReduceSum/Scatter 的向量 rank-count」这条具体实现路线，不否定 AscendC TopK 高阶 API（未实测）。
- 未验证场景：小 nk、无平局、单行等简化输入——探针的 all-equal/ties/k-sweep 都失败，说明不是简单边界问题。
- 未决项（优先）：用逐阶段 dump（rank buffer、prefix scan、offsets、scatter dst）定位 rank 未落位的确切原因；若继续该路线，先证明 `ReduceSum` 切片可写、`CreateVecIndex` ramp 能进入 Scatter 源。

## 坏实践

- 用 `CAST_NONE` 做 f32→s32：release 下静默不转换，buffer 保持垃圾。
- 用 float tensor-tensor `Select` 做 mask 选择：在 dav-m200 上不可编译。
- 把「编译通过」当成「API 行为符合预期」：本卡的多个 API 都是编译过但运行期不按预期工作。
- 在未验证基础 API 的情况下一次性写完整个多阶段 kernel，导致失败后难以二分定位。

## 误诊

- 最初以为 `lut` 的 float 位型是「Scatter 的 src 传错」，实际是 `Cast(CAST_NONE)` 没有执行转换，导致 offsets 是未初始化 UB 数据。
- 后来以为改成 CAST_RINT 就能修好，实际还有 Select/ReduceSum 的行为问题。
