---
type: "Runbook"
title: "UnaryRepeatParams(0,0,4,16) 的 strided Cast 压缩 FULL P 平面产生 7.6e-2 偏差"
description: "用 UnaryRepeatParams(0,0,4,16) 的 strided Cast 直接把 [64,128] f32 紧致成 [64,64] f16 时，kernel B 的 case9 通过，但 FULL 的 case7 出现 7.595e-02 偏差；该组合 dstBlkStride=0 可能未定义、srcBlkStride=0 复用首块，(1,1,4,16) 对照未复测，最终整体撤回。"
tags: [task.debugging, topic.precision, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/type_conversion/Cast.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/aux_data_structures/UnaryRepeatParams.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T11:46:00Z'
platforms: ["310p"]
---

# UnaryRepeatParams(0,0,4,16) 的 strided Cast 压缩 FULL P 平面产生 7.6e-2 偏差

## 现象

NystromAttention 一次 FULL staging 优化会话里，出口/FULL 的 P 平面是 `[64, 128]` f32，但只取其中 64 列做 f16 RNE 再写 NZ。原路径先 `DataCopy` 把目标 64 列紧致到 `mv`，再 `Cast`：

```cpp
                SetFlag<HardEvent::V_MTE3>(evZa);
                WaitFlag<HardEvent::V_MTE3>(evZa);
                DataCopy(mv[0], pf[kb],
                         DataCopyParams(M64, 8,
                                        static_cast<uint16_t>((nKP - KCH) / 8), 0));
                PipeBarrier<PIPE_ALL>();
                Cast<half, float>(a16, mv, RoundMode::CAST_NONE, M64 * KCH);
```

为了省掉这次 UB→UB 紧致，改成带步长的 `Cast`：

```cpp
        // 参数序: dstBlkStride, srcBlkStride, dstRepStride, srcRepStride。
        // dstBlkStride=0 文档明确可能未定义；srcBlkStride=0 使每次迭代复用
        // 第一个 32B 块（首块仅 8 个 f32），不能描述一行 64 个 f32 的连续读取。
        const UnaryRepeatParams castRows(0, 0, 4, 16);
        for (int32_t kb = 0; kb < nKP; kb += KCH) {
            if (nKP == KCH) {
                PipeBarrier<PIPE_V>();
                Cast<half, float>(a16, pf, RoundMode::CAST_NONE, M64 * KCH);
            } else {
                // 64 rows × 64 columns, src row stride=128 f32 (16 blocks),
                // dst row stride=64 f16 (4 blocks): direct RN16 compaction.
                PipeBarrier<PIPE_V>();
                Cast<half, float>(a16, pf[kb], RoundMode::CAST_NONE, KCH,
                                  M64, castRows);
            }
            PipeBarrier<PIPE_V>();
```

kernel B 的 case9 通过，但 FULL 的 case7 失败：

```
.case   7 q=[1, 7, 71, 64] nl=71 float32
err: 7.595e-02/7.179e-05 gate=1.000e-03 FAIL
```

把 strided Cast 限制到 `validRows == M64` 的整行块、尾块回退原紧致路径后，case7 仍以同一数值失败；最终 FULL 核整体撤回 strided Cast（随后 kernel B 也一并撤回，无残留）。

## 适用场景

- 工程形态：kernel 直调，向量 Cast + NZ 布局。
- API 路径：`Cast<half,float>(dst, src, mode, calCount, repeatTimes, UnaryRepeatParams)`、`DataCopyParams`（紧致）、`UnaryRepeatParams`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0。
- 适用粒度：same_operator（NystromAttention 的 64×128→64×64 紧致）。
- 路线优先级：banned（本参数组合 `(0,0,4,16)`）；`(1,1,4,16)` 对照未验证，不能据此否定所有带 `UnaryRepeatParams` 的 Cast。
- 明确不适用 / 未验证场景：其他 src/dst 步长组合、其他 dtype 的 strided Cast 未验证；不能据此否定所有带 `UnaryRepeatParams` 的 Cast。

## 根因

已确认的事实：

- kernel B 的 case9（Lp=128 多块）用同一 `castRows(0,0,4,16)` 通过；
- FULL 的 case7 失败，误差 7.595e-02，远大于门限与参考误差；
- 把 strided Cast 限制到整行块（`validRows == M64`）后仍失败，说明不是尾块有效行的问题；
- 撤回后 FULL 恢复 PASS。

机制没有定案。首要候选是参数组合本身：`dstBlkStride=0` 文档标注可能未定义，`srcBlkStride=0` 使每次迭代复用第一个 32B 块（首块仅 8 个 f32），不能描述一行 64 个 f32 的连续读取；因此失败不能直接归到 FULL 布局。可排除的点：`pf` 的列偏移与 `kb` 步进（同一表达式在 kernel B 通过）；有效行（整行块也失败）。FULL 的 `pf` 物理布局只是次要假设：若 FULL 的行间还夹着别的 staging（或 `pf` 的基址不是行 0），`srcRepStride=16` 仍可能错位，但该假设未隔离。

## 未验证对照

对当前连续行布局，应先用 `UnaryRepeatParams(1,1,4,16)`（`dstBlkStride=1`、`srcBlkStride=1`、`dstRepStride=4`、`srcRepStride=16`）固定同一输入与 `kb`，与原 `DataCopy`+`Cast` 逐元素比较；未复测前不把该路线判死。

## 解决配方

撤回该参数组合，恢复"先紧致再 Cast"的已验证路径：

```cpp
        for (int32_t kb = 0; kb < nKP; kb += KCH) {
            if (nKP == KCH) {
                PipeBarrier<PIPE_V>();
                Cast<half, float>(a16, pf, RoundMode::CAST_NONE, M64 * KCH);
            } else {
                SetFlag<HardEvent::V_MTE3>(evZa);
                WaitFlag<HardEvent::V_MTE3>(evZa);
                DataCopy(mv[0], pf[kb],
                         DataCopyParams(M64, 8,
                                        static_cast<uint16_t>((nKP - KCH) / 8), 0));
                PipeBarrier<PIPE_ALL>();
                Cast<half, float>(a16, mv, RoundMode::CAST_NONE, M64 * KCH);
            }
            PipeBarrier<PIPE_ALL>();
```

被判负的中间尝试（限制到整行块仍失败）：

```cpp
            } else if (validRows == M64) {
                // Full row block: 64 rows × 64 columns, direct RN16 compaction.
                PipeBarrier<PIPE_V>();
                Cast<half, float>(a16, pf[kb], RoundMode::CAST_NONE, KCH,
                                  M64, castRows);
            } else {
                // Tail rows retain the proven compact staging topology.
                SetFlag<HardEvent::V_MTE3>(evZa);
                WaitFlag<HardEvent::V_MTE3>(evZa);
                DataCopy(mv[0], pf[kb],
                         DataCopyParams(M64, 8,
                                        static_cast<uint16_t>((nKP - KCH) / 8), 0));
                PipeBarrier<PIPE_ALL>();
                Cast<half, float>(a16, mv, RoundMode::CAST_NONE, M64 * KCH);
            }
```

## 设计决策

- 不接受"kernel B 通过就复制到 FULL"：两者的 P 平面来源与物理布局不同，B 的证据不能迁移。
- 不在 FULL 继续调 `UnaryRepeatParams`：参数空间小但失败是确定性数值错，且每次要跑长 case；收益只是省一次 UB→UB 拷贝。
- 最终把 B 的 strided Cast 也撤回：B 的多块路径虽然通过代表例，但为保持"全库无未验证的 strided Cast"的一致性，最终不保留。
- 路线档位：banned。

## 系统信息

- 平台：Ascend 310P3 / DAV_2002，CANN 9.1.0。
- 相关文件：`kernel/op75_full_310p.cpp`、`kernel/op75_nyst_b_310p.cpp`（P 紧致/Cast）、`tests/test_op75.py`。
- 验证入口：`python3 tests/test_op75.py --cases 3,6,7,9,14,29`。

## 性能影响

该改动没有产生可计入的性能数据：FULL 版精度失败，quick 结果作废；撤回后恢复到"紧致 + Cast"，没有额外退化。省掉一次的 UB→UB 拷贝量级很小，不足以支撑继续调试。

## 验证信号

来源：NystromAttention FULL staging 优化会话（310P3 实机）。strided Cast 先在 kernel B、后在 FULL 落地，各跑代表例精度。

- kernel B 的 case9 用 strided Cast 通过（来源平台：310p；证据等级：tool_observed）。
- FULL 的 case7 报 `err: 7.595e-02/7.179e-05 gate=1.000e-03 FAIL`；限制到整行块后仍是同一数值（来源平台：310p；证据等级：tool_observed）。
- 撤回 strided Cast 后 FULL 恢复 PASS；该候选版本最终主精度 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 f32→f16、64 行 × 64 列的紧致场景验证；其他 dtype/行数未验证。
- 失败与 `nKP=128`（多块）强相关；`nKP=64` 的单块路径不走 strided Cast。
- 未验证：`UnaryRepeatParams` 在 dst 侧也用非零步长时的行为。
- 未决项（优先）：复现并追根因到机制层——在 case7 上用同一 `pf` 分别做"紧致+Cast"与"strided Cast"，逐元素比较 a16，确认错位是行距、列偏移还是 `pf` 基址；在定案前不要重试。

## 坏实践

- 用 `UnaryRepeatParams(0,0,4,16)` 时只按"64 行 × 128 列 = 行距 16 个 32B 块"推算，没有核对 `pf` 的实际物理行距。
- 以 kernel B 的代表例通过作为"参数正确"的证据，直接复制到 FULL。
- 失败后先怪尾块有效行，把 strided Cast 限制到整行块：仍失败，白花一轮。

## 误诊

- 会话最初判断"FULL 尾块失败"是有效行/尾块问题，先做 `validRows == M64` 的分派；整行块仍复现偏差，排除了仅由尾块有效行导致的假设。当前只确认 `(0,0,4,16)` 在该 FULL 用例失败，`(1,1,4,16)` 尚未复测（agent_reported 的尾块假设被 tool_observed 的整行块失败否定）。
