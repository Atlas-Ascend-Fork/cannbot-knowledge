---
type: Runbook
title: "raw Mmad BMM 接通 ND2NZ 与 L0C 读出"
description: "Ascend310P3 的 raw Mmad BMM 可按 GM→L1 ND2NZ、L1→L0、FP32 L0C 累加、UB→GM 组织；缓冲区须按 DataCopy 的实际传输单位分配。"
tags: [task.implementation, topic.programming_model.execution_unit.cube, topic.data_movement.layout_transform, topic.precision]
status: stable
sources:
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_3D.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_store/DataCopy_L0CToUB.md
    role: primary
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/type_conversion/Cast.md
    role: constraint
  - resource: https://gitcode.com/cann/asc-devkit/blob/b31f8bdaed16db5f3a14393c0665e0940dcd6f52/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopy_GMAndUB_highdim_split.md
    role: constraint

created_at: "2026-11-04T00:00:00Z"
updated_at: "2026-11-12T09:13:06Z"
platforms: ["310p"]
---

# raw Mmad BMM 接通 ND2NZ 与 L0C 读出

## 适用场景

- 工程形态：AscendC raw-launch BMM，直接使用 `DataCopy`、`LoadData`、`Mmad` 和 TQue，而非高阶 Matmul 模板。
- API 路径：`GM→L1 ND2NZ→L0A/L0B→Mmad(fp32 L0C)→UB→GM`；输入为 FP16，L0C 累加结果为 FP32。
- 验证平台：Ascend310P3，构建和精度记录使用 CANN 9.0.0。适用粒度为下文逐字给出的单 fractal 数据通路；路线为 `safety_fallback`——仅作数据通路参考，连续 K 步 Mmad 必须按最新契约补齐同步并重新验证，不能直接当作已验证 fastpath。
- 不适用于未核对 API 支持范围的其他 SoC、任意物理布局假设，或把本实现的 host 对齐与分块常量当成通用约束的场景。

## 完整实现单元

### GM→L1→L0 操作数装载

每个输出 fractal 的 K step 对 A、B 各调用一次以下 helper。`srcRowLen` 是源 ND 行宽，L1 使用 NZ；`LoadData` 参数和队列配对必须作为同一个实现单元保留。

```cpp
template <typename QL1, typename QL0>
__aicore__ inline void BmmLoadFractalFp16(
    QL1& qL1, QL0& qL0, const GlobalTensor<half>& gm, uint64_t elemOffset, uint16_t srcRowLen)
{
    LocalTensor<half> l1 = qL1.template AllocTensor<half>();
    Nd2NzParams nd2nz;
    nd2nz.ndNum = 1;
    nd2nz.nValue = BMM_FRACTAL;
    nd2nz.dValue = BMM_FRACTAL;
    nd2nz.srcNdMatrixStride = 0;
    nd2nz.srcDValue = srcRowLen;
    nd2nz.dstNzC0Stride = BMM_FRACTAL;
    nd2nz.dstNzNStride = 1;
    nd2nz.dstNzMatrixStride = 0;
    DataCopy(l1, gm[elemOffset], nd2nz);
    qL1.EnQue(l1);

    LocalTensor<half> l1r = qL1.template DeQue<half>();
    LocalTensor<half> l0 = qL0.template AllocTensor<half>();
    uint8_t padList[4] = {0, 0, 0, 0};
    Load3DSetFMatrixCal(1, BMM_FRACTAL, padList);
    LoadData3DParamsV2Pro lp;
    lp.channelSize = BMM_FRACTAL;
    lp.enTranspose = false;
    lp.enSmallK = false;
    lp.filterSizeW = false;
    lp.filterSizeH = false;
    lp.fMatrixCtrl = false;
    lp.extConfig = (uint64_t(0) << 48) | (uint64_t(0) << 32) |
                   (uint64_t(BMM_FRACTAL) << 16) | uint64_t(BMM_FRACTAL);
    lp.filterConfig = 0x10101010101ULL;
    LoadData(l0, l1r, lp);
    qL0.EnQue(l0);
    qL1.FreeTensor(l1r);
}
```

### K 维累加

首个 K step 用 `cmatrixInitVal` 初始化 L0C，后续 step 在同一 L0C tile 上累加。每一步只发 A/B 两条 L1→L0 load，再 DeQue 并执行一次 `Mmad`；该事件包络是本实现的观测，不是硬件 pending 上限。

```cpp
__aicore__ inline void ComputeTile(uint64_t b, uint64_t mi, uint64_t ni, uint64_t kt)
{
    LocalTensor<float> c1 = qCO1_.AllocTensor<float>();
    for (uint64_t kk = 0; kk < kt; ++kk) {
        const uint64_t aOff = b * m16_ * k16_ + mi * BMM_FRACTAL * k16_ + kk * BMM_FRACTAL;
        const uint64_t bOff = b * k16_ * n16_ + kk * BMM_FRACTAL * n16_ + ni * BMM_FRACTAL;
        BmmLoadFractalFp16(qA1_, qA2_, aGM_, aOff, (uint16_t)k16_);
        BmmLoadFractalFp16(qB1_, qB2_, bGM_, bOff, (uint16_t)n16_);
        LocalTensor<half> a2r = qA2_.DeQue<half>();
        LocalTensor<half> b2r = qB2_.DeQue<half>();
        MmadParams mp;
        mp.m = BMM_FRACTAL;
        mp.n = BMM_FRACTAL;
        mp.k = BMM_FRACTAL;
        mp.cmatrixInitVal = (kk == 0);
        Mmad(c1, a2r, b2r, mp);
        qA2_.FreeTensor(a2r);
        qB2_.FreeTensor(b2r);
    }
    qCO1_.EnQue(c1);
    StoreTile(b, mi, ni);
}
```

最新 `Mmad` 契约要求：当 `(m / 16) * (n / 16) < 10` 且连续 K 步复用同一 L0C tile 时，应在相邻 `Mmad` 调用之间插入 `PipeBarrier<PIPE_M>`，确保前次写完成后再执行下一轮读。上述历史片段没有展示该同步，因此它只作为数据通路复核材料，不是可直接复用的完整配方；补入同步后必须重新构建和上板验证。

### L0C→UB→GM

[`DataCopy(L0C→UB)`](../../apis/simd_api/basic_api/cube_compute_isasi/cube_compute_store/data_copy_l0_c_to_ub.md) 的参数表说明：float 在 `BLOCK_MODE_MATRIX` 下 `blockLen` 以 1024B 为单位。因此下列 `blockCount=2, blockLen=1` 实际传输 2048B；目标 UB 队列也按 2048B 分配，而后续只消费保存当前 fractal 所需的元素。

```cpp
__aicore__ inline void StoreTile(uint64_t b, uint64_t mi, uint64_t ni)
{
    LocalTensor<float> c1r = qCO1_.DeQue<float>();
    LocalTensor<float> c2 = qCO2_.AllocTensor<float>();
    DataCopyParams readout;
    readout.blockCount = 2;  // float BLOCK_MODE_MATRIX: two 1024B blocks = 2048B
    readout.blockLen = 1;
    readout.srcStride = 0;
    readout.dstStride = 0;
    DataCopyEnhancedParams enh;
    enh.blockMode = BlockMode::BLOCK_MODE_MATRIX;
    DataCopy(c2, c1r, readout, enh);
    qCO2_.EnQue(c2);
    qCO1_.FreeTensor(c1r);

    LocalTensor<float> c2r = qCO2_.DeQue<float>();
    LocalTensor<half> out = qVECOUT_.AllocTensor<half>();
    Cast(out, c2r, RoundMode::CAST_NONE, BMM_FRACTAL_ELEMS);  // this implementation selects CAST_NONE
    qVECOUT_.EnQue(out);
    qCO2_.FreeTensor(c2r);

    LocalTensor<half> outr = qVECOUT_.DeQue<half>();
    const uint64_t off = b * m16_ * n16_ + mi * BMM_FRACTAL * n16_ + ni * BMM_FRACTAL;
    DataCopyParams store;
    store.blockCount = BMM_FRACTAL;
    store.blockLen = 1;  // 16 fp16 = 32B
    store.srcStride = 0;
    store.dstStride = (uint16_t)((n16_ - BMM_FRACTAL) / BMM_FRACTAL);
    DataCopy(cGM_[off], outr, store);
    qVECOUT_.FreeTensor(outr);
}
```

这里可以按 16×16 row-major 逻辑消费读出的元素，并通过 strided store 写回 ND；没有直接物理布局转储时，不应把它提升为所有 L0C 场景的排他性物理定理。FP32 输出路径保留相同 readout，store 的 `blockLen=2`，目标步长按 FP32 的 32B block 数计算。

## 设计决策

- host 将输入和输出对齐到本实现所需的 fractal 边界，kernel 因而使用完整 fractal load/store；这是该实现的组成部分，不是所有 BMM 的统一 host 对齐定理。
- A/B 使用同一 helper，减少 ND2NZ 与 `LoadData3DParamsV2Pro` 参数漂移。
- L0C 累加和读出分离；UB 缓冲区按 API 的真实传输量，而不是按后续消费元素数分配。
- 保留 TQue 的 EnQue/DeQue/FreeTensor 配对；同时按最新 Mmad 契约补齐连续 K 步所需的 PIPE_M 同步，不把历史 PASS 当成省略同步的授权。

## 预防

- 先固定 kernel、entry、tiling、host 和构建配置的同一候选 binding，再引用精度结果。
- 检查 `Nd2NzParams.srcDValue` 是否使用源行宽，而不是目标 fractal 宽度。
- 对 L0C readout 同时核对数据类型、`blockMode`、长度单位、实际传输字节和 UB 分配。
- 将“代码可按 row-major 消费”与“已直接证明物理布局”分开表述。

## 验证信号

以下来源是最终 kernel、构建 provenance 和 hash 绑定的 npubench 精度报告；本次只读取并复核原始材料，没有新增构建或上板运行。

- 最终报告的 run 为 `492d8a4d861b40588046bf6bf729209a`，binding 为 `282d0c57cc0e8b47f3ae396c5f0833f663abd520209eb245abde190a6adbdec4`；`status=PASS`、`pass_a.status=PASS`、`case_count=51`、`passed_case_count=51`。（来源平台：310p；证据等级：artifact_verified）
- 最终 `verification.json` 的 compiled provenance 与当前 kernel、entry、tiling、host 和 CMake 快照逐项一致，绑定上述完整实现而非单独 helper。（来源平台：310p；证据等级：artifact_verified）
- 报告顶层虽记录 `precision_repeats=3`，逐 case `repeat_fingerprint.repeats=1`；本卡不宣称每例独立实测三次。（来源平台：310p；证据等级：artifact_verified）

## 失效边界

- 本卡不证明 raw Mmad 是唯一 Cube 路线，也不证明高阶 Matmul 在其他构建链上不可用。
- 未对 CAST mode、UB→L1、`PIPE_ALL` 或 pending 事件数量做完整受控负矩阵，不发布“只能”“必然 hang”或“硬件上限”等结论。
- 其他 SoC、数据类型和 fractal 参数未验证，不能仅替换模板参数后沿用本卡结果。
- 连续 K 步 Mmad 的 PIPE_M 同步缺口尚未补验；本卡不承诺原历史片段在当前官方契约下可直接交付。

## 坏实践

- 按后续消费的元素数分配 L0C→UB 目标缓冲区，却忽略 `BLOCK_MODE_MATRIX` 的长度单位。
- 把同一次最终 PASS 拆成 ND2NZ、事件包络、readout 和 store 各自的独立根因证明。
- 用三个 worker/spawn 或同 binding 的多次报告累计“三个独立实现复现”。
