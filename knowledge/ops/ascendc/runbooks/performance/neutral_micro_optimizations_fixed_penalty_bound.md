---
type: "Runbook"
title: 事件合批/打包 concat/就地 S 更新三类微优化实测无收益
description: 在已并行的 kernel 上做 MTE2 等待合批、at::cat 打包、S 更新就地写+屏障降级，整轮总耗时变化都在 ±0.5% 内；瓶颈不在这些位置。
tags: [task.optimization, topic.performance.analysis, topic.data_movement]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopy_GMAndUB_continuous.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 事件合批/打包 concat/就地 S 更新三类微优化实测无收益

## 现象

在拿到 chunk-group 双 launch 的收益（相对原单 launch 路线整轮约 1.16 倍，来源平台：310p）之后，继续在 kernel 与 host 上找“低成本高确定性”的微优化，连续做了三个实验，**全部无收益**（整轮 10 例 Asc 总耗时相对不变或略差）：

| 实验 | 做法 | 整轮 10 例 Asc 总耗时（同口径） |
|---|---|---|
| MTE2 事件合批 | 每个 `i` 行三次 `DataCopy`（q/k/gk）共用一个 `WaitFlag`；S_T 与末态的 64 行逐行读也把等待合到每 quarter 一次 | 相对对照 −0.02% |
| 打包 concat | 用一次 `at::cat` 取代 5 次独立 `copy_`，并消除 `v` 的第二遍 D2D | 相对对照 +0.47% |
| S 更新就地写 | 去掉每行 `Add → UB copy`，直接写 `sQ`，把逐行 `PIPE_ALL` 降为 `PIPE_V` | 相对对照 +0.14% |

三个实验都保持了数值逐位不变（精度报告与签名不变），但都没有把整轮几何平均推过 1.0。

## 适用场景

- 工程形态：kernel 直调 + host staging；kernel 已做过任务级并行（chunk-group 双 launch）。
- API 路径：`SetFlag/WaitFlag<MTE2_V>`、`at::cat`、`Muls/Add` 就地写 + `PipeBarrier<PIPE_V>`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/m200）+ CANN 9.1.0。
- 适用粒度：`same_operator`（这些结论在本算子/本平台上成立；同类微优化在别的 kernel 上可能有收益）。
- 路线优先级：`banned`（在本算子当前瓶颈结构下，不要把这些当“临门一脚”）。
- 不适用/未验证：等待真正在关键路径上的 kernel（例如同步点稀疏、搬运占比高的）不适用此结论（未验证）。

## 判别方法

1. **先判断瓶颈类型**：如果整轮时长由“每 launch 固定罚项 + 串行状态链”决定，那么“减少等待次数/减少一次拷贝”这类改动不会动到关键路径。
2. **用整轮总耗时（不是单例最好值）判定**：三个实验的单例有涨有跌（ref 波动），整轮总耗时之差都在 ±0.5% 内，属于中性。
3. **数值必须不动**：三项都是“数据/顺序不变”的改动，验收口径应为“精度报告逐字节不变”（本 trace 的 concat 与事件合批都满足）。

## 根因

**根因句：这三处都不在关键路径上——MTE2 等待已与向量计算重叠、打包拷贝是 host 侧的一次性小头、S 更新的就地写并未消除真正的串行依赖链；整轮时长仍由“首 chunk-unit 固定罚项 + 每 unit 串行 S 递推”主导。**

推导：

- **事件合批**：`DataCopy` 是异步发射，`WaitFlag` 只是在数据就绪前阻塞；把三次等待合成一次只在“等待累计时长 > 计算时长”时才有收益。本 kernel 的向量段足够长，等待已被掩盖，合并只省了 flag 操作（微秒级，10 例总和都看不出）。
- **concat**：5 次 `copy_` 的源都是连续 f32，每次都是整块 DMA；`at::cat` 内部仍要做同样的数据移动，还多一次分段/拼接的调度。差值 +0.47% 属于噪声+调度开销。
- **S 更新就地写**：`Add(dst=sQ 行, P2, prd 行)` 省掉了 `Add→copy` 的一次 UB 内拷贝，但这一步的依赖链（每行 `Mul`+`Add`、跨行顺序）没变；`PIPE_ALL → PIPE_V` 只是放宽了屏障范围，而该循环的瓶颈是串行行数（64 行/quarter），不是屏障类型。

## 解决配方

本卡是**负结果**：三个实验全部回退/不采纳。可复用的“不该做什么”清单：

1. 在“每 launch 固定罚项主导”的 kernel 上，不要用“减少等待次数/减少一次拷贝/就地写”去冲门——整轮总耗时不会动。
2. 判断是否值得做，先做一次整轮总耗时 A/B（同 `.so` 口径），单例差异一律视为噪声。
3. 若目标是过门，应转向“减少每 launch 的固定成本”或“提高并行度”，而不是指令级微调。

被否决实现的关键片段（verbatim，作负例）：

事件合批前（每个 `i` 行三次等待）：

```cpp
                DataCopy(rowq, gmQR[static_cast<int64_t>(i) * K128],
                         DataCopyParams(K128 * 4 / 32, 1, 0, 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
                DataCopy(rowk, gmKR[static_cast<int64_t>(i) * K128],
                         DataCopyParams(K128 * 4 / 32, 1, 0, 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
                DataCopy(rowg, gmGKR[static_cast<int64_t>(i) * K128],
                         DataCopyParams(K128 * 4 / 32, 1, 0, 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
```

事件合批后（共用一次等待；实测无收益）：

```cpp
                // P5/A4: 三个独立 MTE2 写目的互不重叠，共享一次完成等待；
                // 与原三次逐行等待的数值和读取顺序完全相同。
                DataCopy(rowq, gmQR[static_cast<int64_t>(i) * K128],
                         DataCopyParams(K128 * 4 / 32, 1, 0, 0));
                DataCopy(rowk, gmKR[static_cast<int64_t>(i) * K128],
                         DataCopyParams(K128 * 4 / 32, 1, 0, 0));
                DataCopy(rowg, gmGKR[static_cast<int64_t>(i) * K128],
                         DataCopyParams(K128 * 4 / 32, 1, 0, 0));
                SetFlag<HardEvent::MTE2_V>(ev2V);
                WaitFlag<HardEvent::MTE2_V>(ev2V);
```

打包 concat（实测 +0.47%）：

```cpp
    // ---- 5 段 f32 打包单指针: q | k | rawg | dt_bias | A_log ----
    // 所有源均为 contiguous f32；一次 Cat 取代五次独立 D2D copy_，数值不变。
    torch::Tensor f32all = at::cat({
        q32b.reshape({-1}), k32b.reshape({-1}), rg32b.reshape({-1}),
        gb32.reshape({-1}), al32.reshape({-1})}, 0);
```

S 更新就地写（实测 +0.14%）：

```cpp
                    for (int32_t dv = 0; dv < T64; ++dv) {
                        Mul(P2, sQ[dv * T64], gl[kh * T64], T64);
                        // P69: 直接写 sQ，消除 Add→UB copy；行序和操作数不变。
                        Add(sQ[dv * T64], P2, prd[dv * T64], T64);
                        PipeBarrier<PIPE_V>();            // 保护下一轮复用 P2
                    }
                    PipeBarrier<PIPE_ALL>();
```

## 设计决策

- 为什么三项都先做成“可独立回退的单变量”：按“单变量归因”的纪律，每次只改一处、各自保存 `.so` 与 diff，避免收益混淆。
- 为什么最终选择“更低绝对耗时 + 结构更简单”的版本而不是带上这些中性改动：中性改动会增加维护面与回归风险，而收益为零。
- 路线档位：`banned`（在当前瓶颈结构下）。

## 系统信息

- toolchain：CANN 9.1.0，`SOC_VERSION=Ascend310P3`；`msprof_perf_summary.py --quick`（10 例，`Task_Duration`，flock 同设备串行）。
- 文件：`optimization/round1_a/kernel/op29_fused_recurrent_kda.cpp`、`optimization/round1_a/host/op29_host.cpp`。
- 对照基线：P134-only 版本（最优对照，10 例的自定义算子总耗时记为 100%）。

## 完整代码

见上三段（均为完整因果单元）。

## 性能影响

同一算子内部、同口径成对对比（来源平台：310p）：

- 事件合批：整轮自定义算子总耗时相对对照 −0.02%，几何平均差异来自 ref 波动。
- 打包 concat：相对对照 +0.47%。
- S 更新就地写：相对对照 +0.14%。
- 三项均未改变精度（报告与签名不变），也均未把整轮几何平均推过 1.0。

## 验证信号

310P3 / CANN 9.1.0 上的实测：

- 事件合批：整轮自定义算子总耗时相对对照 −0.02%（来源平台：310p；证据等级：tool_observed）。
- 打包 concat：相对对照 +0.47%，回退（来源平台：310p；证据等级：tool_observed）。
- S 更新就地写：相对对照 +0.14%，中性偏慢（来源平台：310p；证据等级：tool_observed）。
- 三项改动下的精度：全量 50 例仍 48/50，`case7/22` 的 matched_ratio 与 max_abs 逐位不变（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在“首 chunk-unit 固定罚项 + 串行 S 递推主导”的本算子上成立；等待/拷贝确实落在关键路径的 kernel 上，这些优化可能有收益（未验证）。
- `PIPE_ALL → PIPE_V` 的降级依赖“同一 `sQ` 行内就地读写”的语义；换成 ping-pong 缓冲需重排屏障。
- 未验证：A2/A3/950 上这三类改动的收益（未验证，推断可迁移的只是“先量整轮总耗时再决定”的方法）。
- 未决项：事件合批在“把三次搬运合成一次大 `DataCopy`”（而不是共用等待）的形态下是否有收益，本 trace 未测。
- 未决项：concat 在 host 侧 `copy_` 次数更多（>5 段）时是否反转，未测。

## 坏实践

- 用单例最好值判断微优化收益：ref 侧波动可达数个百分点，必须看整轮总耗时。
- 在固定罚项主导的 kernel 上继续做指令级微调：本 trace 连续三项都白做。
- 把“数值不变”当成“值得合入”：中性改动也该回退，减少回归面。

## 误诊

- 曾预期“S_T 与末态的 64 行逐行读、每行一次等待”是明显浪费（agent_reported）；合并后总耗时不变，说明这些等待早已被计算掩盖。
