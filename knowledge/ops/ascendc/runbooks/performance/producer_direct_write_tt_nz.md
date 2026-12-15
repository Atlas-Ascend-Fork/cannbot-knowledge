---
type: "Runbook"
title: "k1 直写 k2 转置 NZ 分形，删 host 两次 transpose"
description: "k1 用 16x16 块 Transpose 直接把 p/ds 写成 k2 要的 tT-NZ 分形，可删掉 host 两次 eager 转置与一次整机同步。"
tags: [task.optimization, topic.performance.analysis]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_layout_conversion/Transpose.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopy_GMAndUB_continuous.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:50:21Z'
platforms: ["310p"]
---

# k1 直写 k2 转置 NZ 分形，删 host 两次 transpose

## 现象

FlashAttentionBwd 纯 kernel 迁移版在 310P 上已能跑通全量精度，但性能离目标还有距离。keep-prof 的 op_summary 显示，大例每次调用里除 k1（约 67%）之外，第二大类是两次 eager `Transpose20`（合计约 16% 设备时间）——它们对应 host 侧的 `tTn`：把 k1 写出的行主序 p/ds 面转成 k2 的 A 操作数所需的"转置 tile 的 NZ 分形"。此外 host 在每个调用里还有一次 `npuSynchronizeDevice` 等着这两个 eager 转置完成。

如果让 k1 在写 GM 之前就直接把 tile 转置成 NZ 分形，host 的两次转置和那次同步都可以删掉。

## 适用场景

- 工程形态：kernel 直调（k1 生产、k2 消费），host 侧有 eager 中间面变换。
- API 路径：UB 内 `DataCopy`（2D 收紧）+ `Transpose`（16×16 块转置）、`DataCopy` UB→GM 8KB tile、`Transpose` 的块语义。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002 / m200）+ CANN 9.1.0。
- 适用粒度：operator_family（上游 kernel 产出、下游 kernel 以 NZ/分形格式消费的算子族）。
- 路线优先级：recommended_fastpath（在生产者 kernel 内完成布局变换）。
- 明确不适用/未验证场景：k1 本身是瓶颈、再加转置工作量会拖慢总时间时（另一变体里就出现过"直写收益被 k1 增量吃掉"的权衡，见失效边界）；tile 尺寸不是 64×64 的形态未验证。

## 根因（性能机制）

原来的数据流是"k1 行主序写 GM → host eager `view+permute+contiguous` 转成 NZ-of-transposed → k2 plain DMA 读 L1"。其中：

1. eager 转置是一个独立 kernel，每调用两次（p、ds 各一次），在大例上合计约占 16% 设备时间，且完全串行在 k1 与 k2 之间；
2. eager 与 k2 的裸 launch 之间必须有一次整机同步（否则 k2 抢跑读零页），同步本身也把 k1 之后的时间轴切齐，压缩了 k1/k2 的重叠机会；
3. 转置后的数据还要再写一遍 GM（或至少读一遍写一遍），多一次全量往返。

k1 里本来就有完整的 p/ds tile 在 UB 中，用 16×16 块 `Transpose` 直接在 UB 里完成"块内转置 + NZ 分形重排"，再一次性 8KB 写出，就把 1、2、3 全部消掉。分形映射：目标 `[j][n][k] = src[j*16+k][n]`，即先按 16 列一块把 tile 收紧成 16×16 子块，再对每个子块做转置。

## 判别方法

1. op_summary 里出现成对的 `Transpose*` 核、且次数与 host 的 permute 次数一致、时间占比可观（本例两人合计约 16%），同时 host 侧在它之后有一次整机同步 → 候选。
2. 检查生产者 kernel 是否已经在 UB 里持有该 tile 的完整数据（本例 p16h/ds16h 就是）：若是，"在生产端做布局变换"的搬运成本最低。
3. 用 CPU 侧地址映射脚本验证三种分形（natural-Z / transposed-Z / tT-NZ）逐元素一致，再上板。

## 完整代码

**k1：行主序写（调试/回退路径）与直写 tT-NZ（生产路径）并存，用 `wantDbg` 选择**

```cpp
            // ---- p/ds 落盘（f16 RN16 镜像 GEMM 内部舍入）----
            Cast<half, float>(p16h, pT, RoundMode::CAST_NONE, T64 * T64);
            Cast<half, float>(ds16h, dsT, RoundMode::CAST_NONE, T64 * T64);
            const int64_t tileOff =
                ((static_cast<int64_t>(wh) * C + cb) * R + rb) * T64 * T64;
            if (!wantDbg) {
                // [P143-B6] k1 直接产出 k2 的 tT-NZ，删 host 两次 eager transpose。
                // 目标 [j][n][k] = src[j*16+k][n]；每个 16x16 块先用
                // 2D DataCopy 收紧，再由 Transpose 完成逐位转置。生产 dbg=null
                // 时 hDbg 全旁路，故复用其首 256 half 作打包槽，不增加 UB。
                for (int32_t j = 0; j < 4; ++j) {
                    for (int32_t c = 0; c < 4; ++c) {
                        DataCopy(hDbg, p16h[j * 16 * T64 + c * 16],
                                 DataCopyParams(16, 1, 3, 0));
                        Transpose(anz[j * 1024 + c * 256], hDbg);
                    }
                }
                SetFlag<HardEvent::V_MTE3>(eV3a);
                WaitFlag<HardEvent::V_MTE3>(eV3a);
                DataCopy(gmP[tileOff], anz, cpT8k);
                SetFlag<HardEvent::MTE3_V>(e3V);
                WaitFlag<HardEvent::MTE3_V>(e3V);
                for (int32_t j = 0; j < 4; ++j) {
                    for (int32_t c = 0; c < 4; ++c) {
                        DataCopy(hDbg, ds16h[j * 16 * T64 + c * 16],
                                 DataCopyParams(16, 1, 3, 0));
                        Transpose(anz[j * 1024 + c * 256], hDbg);
                    }
                }
                SetFlag<HardEvent::V_MTE3>(eV3a);
                WaitFlag<HardEvent::V_MTE3>(eV3a);
                DataCopy(gmDS[tileOff], anz, cpT8k);
                SetFlag<HardEvent::MTE3_V>(e3V);
                WaitFlag<HardEvent::MTE3_V>(e3V);
            } else {
                // 调试/转储路径保持旧行主序，host 端同步执行旧 tTn。
                SetFlag<HardEvent::V_MTE3>(eV3a);
                WaitFlag<HardEvent::V_MTE3>(eV3a);
                DataCopy(gmP[(static_cast<int64_t>(wh) * SqP + rb * T64) * SkvP +
                             cb * T64],
                         p16h, DataCopyParams(T64, 4, 0,
                                              static_cast<uint8_t>((SkvP - T64) / 16)));
                DataCopy(gmDS[(static_cast<int64_t>(wh) * SqP + rb * T64) * SkvP +
                              cb * T64],
                         ds16h, DataCopyParams(T64, 4, 0,
                                               static_cast<uint8_t>((SkvP - T64) / 16)));
                SetFlag<HardEvent::MTE3_V>(e3V);
                WaitFlag<HardEvent::MTE3_V>(e3V);
            }
```

**host：生产路径不再做 tTn 与同步；调试路径保留旧 tTn 作为对照/回退**

```cpp
    // ---- [P143-B6] 生产路径 k1 已直写 k2 的 tT-NZ 分形，零 eager transpose、
    //      少一次整机同步；OP70_BIS 调试路径仍写行主序，保留旧 tTn 作对照/回退。
    torch::Tensor pTn;
    torch::Tensor dsTn;
    if (dbgPtr != nullptr) {
        auto tTn = [&](const torch::Tensor& t) {
            return t.view({B, nhq, R, 4, 16, C, 64})
                .permute({0, 1, 5, 2, 3, 6, 4})
                .contiguous();
        };
        pTn = tTn(p16);
        dsTn = tTn(ds16);
        // eager tTn 与 k2 裸 launch 之间必须整机同步。
        c10_npu::npuSynchronizeDevice();
    } else {
        pTn = p16;
        dsTn = ds16;
    }
```

## 设计决策

- 复用 `hDbg` 的首 256 half 作为 16×16 打包槽：生产路径 `wantDbg=false` 时该缓冲全旁路，因此不新增 UB 预算；这是"调试机制本身不可删除、但可以复用其内存"的折中。
- 每个 16×16 块用 `DataCopyParams(16, 1, 3, 0)` 先"收紧"（16 行、每行 1 个 32B 块、源行距 3 个块 = 跨过 64 half 的整行），再 `Transpose`：这避免了在 UB 里做大范围的 stride 运算。
- 保留调试/回退路径（`wantDbg` 与旧 tTn）：本算子的源码形态对编译器调度敏感，历史上剥掉调试机制会导致 aicore 崩溃；同时回退路径让"直写"的收益可以被 A/B 隔离。
- 被否决的候选：用一个独立的"后处理 transpose kernel"取代 host 的两次 eager 转置（少一次 launch 但多一次整机同步）。在另一个变体里实现了 prep kernel 方向，最终收益是噪声级（见负结果卡）。

## 系统信息

- 平台：Ascend 310P3（DAV_2002 / m200），CANN 9.1.0。
- 工程：`70_FlashAttentionBwd/optimization/round1_b/`，`kernel/op70_fabwd.cpp`、`host/op70_host.cpp`、`kernel/op70_prep.cpp`（另一项）、`CMakeLists.txt`。
- 采集：`msprof_perf_summary.py --quick --output-dir perf/msprof --device 3 --warmup 3 --repeats 1 --impl both`；精度 `tests/test_op70.py --cases ...` 与全量 `50` 例。

## 验证信号

来源：性能进化期间 staging 方向变体（工作目录 round1_b）的冒烟、逐案精度对拍与 quick perf。

- 直写 tT-NZ 后，4 个 legacy-staging 精度例全部通过，且误差与参考完全相同；6 例冒烟（覆盖 f32/f16/bf16、cap/mask、尾块）逐案误差与基线**逐项相等**（如 case12 的 `[0.0001227951725013554, 0.00044867396354675293, 0.0005006790161132812]` 前后一致）（来源平台：310p；证据等级：tool_observed）。
- 仅直写 tT-NZ 的 quick：整轮 10 例几何平均相对同机复现的基线路线（未直写 tT-NZ）提升约 1.15 倍，10/10 valid；单例 Asc 时间下降 7%~26%（大形状多为 17%~26%）（来源平台：310p；证据等级：tool_observed）。
- 加入 prep 后的默认配置：全量精度 50/50 PASS，50 例误差与基线逐案完全一致（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 直写会给 k1 增加每 tile 32 次 16×16 `Transpose` 的向量工作量。在本变体里净收益为正；但在"k1 已是绝对瓶颈、且 host 转置本来就能被 k2 计算掩盖"的形态下，可能得不偿失——另一个迁移变体里 k1 占设备时间约 67%，直写是否仍划算需要按 k1 的增量与转置省下的量逐案算。
- 分形映射只对 64×64 tile、D=128（ND=2）验证；tile 形状变化需要重推 `[j][n][k]` 的块索引。
- 调试路径（`wantDbg` 非空）必须与 host 的旧 tTn 成对启用，否则 k2 会读错布局。
- 未验证场景：A2/A3 的 `Transpose` 16×16 语义；f32 p/ds 不转 f16 的路径（本算子落盘前恒 Cast 成 f16）。

## 坏实践

- 让 host 用 eager `permute+contiguous` 承担下游 kernel 的布局需求：它既贵（两次大核）又强制一次整机同步。
- 为了省一次 launch 而把两次 eager 转置合成一个"后处理 kernel"，却仍然保留同步：收益被同步吃掉（同会话的另一变体实测为噪声级）。
- 在生产者 kernel 里直写时忘了"目标布局是转置 tile 的 NZ"，只做 NZ 重排——那是另一张卡（dq 对、dk/dv 全错）。

## 误诊

- 该变体早期曾考虑"直接复用现有 NZ 缓冲"以满足 k2 的 A 面（agent_reported），在 CPU 地址映射核对后发现现有 NZ 是未转置 tile 的分形，遂改为块转置方案。
