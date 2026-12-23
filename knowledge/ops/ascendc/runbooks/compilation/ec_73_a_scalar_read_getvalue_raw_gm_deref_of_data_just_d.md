---
type: Runbook
title: "DataCopyPad 后标量读：MTE2_V 不够，310P 需全屏障"
description: "DataCopyPad 落到 UB 后，GetValue / 裸 __gm__ 读走标量管；只等 MTE2_V 时标量读仍与 DMA 竞速，可读到垃圾索引并触发越界访问或静默挂死。310P 实测跨管全屏障 PipeBarrier<PIPE_ALL>() 生效；950 历史记录为 HardEvent::MTE2_S（本批未复验）。"
tags: [task.debugging, topic.implementation.synchronization, topic.programming_model.execution_unit.vector, topic.implementation.masking, topic.data_movement.data_copy, topic.data_movement]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/build/ec-73-a-scalar-read-getvalue-raw-gm-deref-of-data-just-d.md
    role: primary
created_at: "2026-07-09T16:00:00Z"
updated_at: '2026-11-18T15:10:34Z'
platforms: ["310p", "950"]
aliases: ["EC-73", "GetValue", "__gm__", "DataCopyPad"]
---
# DataCopyPad 后标量读：MTE2_V 不够，310P 需全屏障

> 原 OKF v1 卡号：**EC-73**。
> 现象分类：runtime/silent_corruption；观测置信度：single_run（单次观测）。
> 触发信号：
> - no compile error. At runtime the kernel reads plausible-looking but WRONG scalar values (e.g. sampling/gather indices) right after a DataCopyPad-to-UB, computes

## 现象

采样/变形注意力类 kernel 里，`DataCopyPad` 把索引/元数据搬入 UB 后立刻用标量读消费：

```cpp
DataCopyPad(idxLocal, idxGm, copyParams, padParams);
SyncFunc<HardEvent::MTE2_V>();      // 只护栏向量管
int64_t k = idxLocal.GetValue(i);   // 标量读仍与 DMA 竞速
```

编译无错误；运行期读到“看似合理但错误”的标量（采样/聚集索引），据此算出越界 GM 偏移，越界读把设备静默挂死（无 fault、无 507035），易被误判为设备已卡死。

## 适用场景

- 工程形态：AscendC kernel 直调；`DataCopyPad` 把索引/元数据搬入 UB 后立刻用标量读消费。
- API 路径：`DataCopyPad` + `GetValue` / `SetValue` / 裸 `__gm__` 指针读；跨管序在 310P 用 `PipeBarrier<PIPE_ALL>()`，950 历史记录用 `HardEvent::MTE2_S`（替代不够的 `MTE2_V`）。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / DAV_2002）+ CANN 9.1.0 独立复现；历史记录为 Ascend950PR + CANN 9.1.T500（本批 310P 迁移会话未复验 950）。
- 适用粒度：`platform_wide`——所有“DMA 落 UB 后标量读”的 kernel 阶段。
- 路线优先级：`recommended_fastpath`（标量消费前建立跨管序：310P 用 `PIPE_ALL`；950 历史路线为 `MTE2_S`）。
- 明确不适用 / 未验证场景：纯向量消费、无标量读的链路不受本卡约束；Ascend910_V220 未复测。

## 根因

`DataCopyPad`/`DataCopy` 的落地在 **MTE2** 管；`GetValue`/`SetValue`/裸 `__gm__` 指针读在**标量（S）管**。`HardEvent::MTE2_V` 只建立 MTE2 → 向量管的顺序，不覆盖标量管，因此标量读仍可与在途 DMA 竞速，读到旧值/垃圾值；据此算出的偏移可能越界，导致设备静默挂死。要让标量读看到已落地的数据，必须在两者之间建立 MTE2 → S 的跨管顺序：950 历史记录用 `HardEvent::MTE2_S`，310P 实测用 `PipeBarrier<PIPE_ALL>()`（`MTE2_S` 在 310P 是否足够未定，见失效边界）。

> 以下英文小节为**旧卡（仅 950 / Ascend950PR_957b + CANN 9.1.T500）历史记录**；310P 上 `MTE2_S` 是否足够未定，实测生效的是 `PipeBarrier<PIPE_ALL>()`（见文末 310P 补充）。旧文中的 "Only MTE2_S orders…" 是 950 条件下的结论，不适用于 310P。

`applies_to: soc=Ascend950PR_957b; cann=9.1.T500; bisheng=n/a; op_class=all`
`verified_on: soc=Ascend950PR_957b; cann=9.1.T500`
`unverified_on: soc=Ascend910_V220 (A2/A3 — the MTE2→S dependency is general AscendC pipe semantics, but not retested here)`

- **Error pattern**: no compile error. At runtime the kernel reads plausible-looking but WRONG scalar values (e.g. sampling/gather indices) right after a `DataCopyPad`-to-UB, computes an out-of-range GM offset from them, and the OOB read wedges the device (silent hang, no fault). Confounds easily with a wedged-NPU artifact (OL-189) — but the MTE2_S fix is independently required.
- **Root cause**: `DataCopyPad` moves data on the **MTE2** pipe. A subsequent `GetValue`/`SetValue`/raw pointer read runs on the **scalar (S)** pipe. Only `HardEvent::MTE2_S` orders the DMA-completion against the scalar read. Syncing `MTE2_V` (the common reflex for "DMA then VEC compute") guards VEC consumers but NOT the scalar pipe — the scalar read still races the in-flight DMA and observes stale/garbage UB.
- **Fix**:
  ```cpp
  // BEFORE (scalar read races the DMA — garbage index → OOB → hang):
  DataCopyPad(idxLocal, idxGm, copyParams, padParams);
  SyncFunc<HardEvent::MTE2_V>();           // ← guards VEC, NOT the scalar read below
  int64_t k = idxLocal.GetValue(i);        // races MTE2

  // AFTER (scalar read ordered after the DMA):
  DataCopyPad(idxLocal, idxGm, copyParams, padParams);
  event_t ev = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::MTE2_S));
  SetFlag<HardEvent::MTE2_S>(ev);
  WaitFlag<HardEvent::MTE2_S>(ev);
  int64_t k = idxLocal.GetValue(i);        // safe
  ```
- **Evidence**: 一个采样/变形注意力算子 port_a3_to_a5 kw-1 (2026-06-20, A5/Ascend950PR_957b/CANN 9.1.T500): scalar reads of `DataCopyPad`'d sampling indices under MTE2_V-only sync produced garbage indices → OOB GM access → hang; adding the `MTE2_S` Set/Wait fixed it.
- **Other instances (predicted)**: any kernel that DMA-loads index/offset/shape metadata to UB and then reads it scalar-side to drive addressing — gather/scatter, deformable/sampling ops, dynamic-shape tiling readers, variable-length list ops. General rule: a scalar consumer of `DataCopyPad`/`DataCopy`-to-UB data must sync `MTE2_S`, not `MTE2_V`.
- **Related**: EC-13 (`SyncFunc` API form + the `MTE2_S (GM→scalar)` event list), PB-43-class scalar-pipe sync (`SetFlag`/`WaitFlag` vs unsupported `PipeBarrier<PIPE_S>`), OL-189 (wedged-NPU can mask this — verify the fix on a fresh card).

## 310P/CANN 9.1.0 补充（独立复现：MTE2_V 不序标量管，需 PIPE_ALL）

在 Ascend310P3（dav-m200）+ CANN 9.1.0 上独立复现了"拷贝后立刻标量读"的同一类故障，并补出与旧卡结论的条件分支：

- **现象**：`DataCopy` 把一小块元数据搬到 UB 后立即 `GetValue` 取标量；拷贝终态经 D2H 导出核对逐位正确，但标量读到的是 0（有效行数 = 0），后续逐行存储整段被跳过，e2e 输出全零或上一轮残留。
- **`MTE2_V` 不够**：旧卡结论在 310P 上同样成立——`SetFlag/WaitFlag<HardEvent::MTE2_V>` 只建立 MTE2 → V 的序，**不约束标量管**。
- **310P 上实际生效的修法**：在拷贝与标量读之间加 `PipeBarrier<PIPE_ALL>()`（跨管全屏障），读值立即正确。
- **不要被旧注释挡住**：本轨迹早期在代码里留过"310P 禁加 `PIPE_ALL`，加了会异常终止"的注释；事后定位那次异常终止来自"零有效行时的行 -1 越界写"，与屏障无关。屏障只是让原本偶发的问题稳定暴露。

```cpp
// before：只有 MTE2_V，标量读可能先于拷贝落地
DataCopy(metaUb, gmMeta[base], DataCopyParams(8, 1, 0, 0));
SetFlag<HardEvent::MTE2_V>(evM2);
WaitFlag<HardEvent::MTE2_V>(evM2);
int32_t len = metaUb.GetValue(7);      // 可能读到 0 / 旧值

// after：跨管全屏障
DataCopy(metaUb, gmMeta[base], DataCopyParams(8, 1, 0, 0));
SetFlag<HardEvent::MTE2_V>(evM2);
WaitFlag<HardEvent::MTE2_V>(evM2);
PipeBarrier<PIPE_ALL>();
int32_t len = metaUb.GetValue(7);      // 已有序
```

## 验证信号

- 310P/CANN 9.1.0：加 `PIPE_ALL` 前，探针看到拷贝终态逐位正确，而业务按"有效行数 = 0"走、e2e 全零/残留；加后同一 unit 读到 `len = 64`、存储循环进入，输出不再全零（来源平台：310P；证据等级：tool_observed）。
- 同一份代码只把 `MTE2_V` 换成 `MTE2_S`（在"拷贝不落地"未修的前提下）症状不变——该实验被混淆，不能作为 `MTE2_S` 无效的证据（来源平台：310P；证据等级：tool_observed）。
- 该改动与"整块拷贝 + 大缓冲池"同批生效后，全量精度用例全部通过且重编后复验仍全部通过（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- **`MTE2_S` 在 310P 是否足够未定**：本次尝试与"拷贝不落地"故障混淆；要下结论必须重做干净 A/B（前提是拷贝已确认落地）。
- "标量读早"目前是行为级推断（终态正确 + 业务按 0 走），没有指令级取证（如反汇编确认标量读先于 MTE2 完成发射）。
- `PIPE_ALL` 每个 unit 排空一次流水线；unit 数很多时的成本未量化，本轨迹只在 unit 入口用一次。
- 只覆盖"拷贝 → 标量读"方向；"标量写 → 拷贝"需要另一类事件/屏障，未覆盖。
- 其它代际未验证；与"DataCopy 不落地"故障必须先用探针区分，否则会混成同一类。

## 坏实践

- 用 `MTE2_V` 事件对当"标量可见"的保证。
- 只 dump 终态做验证（终态永远是对的，必须留"读的那一刻"的值）。
- 看到旧注释写"某屏障导致异常终止"就照单全收，不核对那条结论出自哪个故障语境。

## 误诊

- 误诊：把"加 `PIPE_ALL` 后 kernel 异常终止"归罪于屏障（agent_reported）；实际是零有效行时的行 -1 越界写，屏障只是让问题稳定暴露。
- 误诊：换 `MTE2_S` 没修好，就判定"`MTE2_S` 在 310P 无效"（agent_reported）；当时首个拦路虎是拷贝不落地。
- 误诊：终态字段全对，就认为"数据没问题、是业务逻辑错"（agent_reported）；这是读序问题的典型错觉。

<!-- 迁移自 porter kb/target/ascendc/（EC-73，convert_family_to_okf.py，M1，整档忠实搬运）。confidence/severity/reproduce_count 未升格。 -->

---

## 本 trace 增量：MTE2_V后首个GetValue陈旧，补全栅栏

### 适用场景
- 工程形态：dav-m200 向量核中 GM→UB DataCopy 后读取标量并用于 Adds。
- API 路径：`SetFlag/WaitFlag<MTE2_V>`、`PipeBarrier<PIPE_ALL>`、`LocalTensor.GetValue`。
- 验证过的平台与 CANN 版本：本增量为 Ascend310P3（dav-m200 / NpuArch 2002）+ CANN 9.0.0；frontmatter 同时保留旧卡已验证的 950。
- 适用粒度：`platform_wide`。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：其他事件类、不同编译器版本和批量标量读未验证。

### 现象
在 kw-split cube kernel 内把 bias 从 GM 搬到 UB 后，按输出通道读取 `biasUb.GetValue(co)` 并执行 Adds。 bias 整体开启时，第一次标量读对应的一组元素没有加上 bias；交换循环顺序后，缺失模式跟随“第一次 GetValue”移动，而不是跟随某个输出通道。

### 根因
`SetFlag/WaitFlag<MTE2_V>` 覆盖了 MTE2 到 V 管的方向，但本次首个 S 管标量读仍取得旧 UB 内容。循环换序实验证明失效点是“第一次 GetValue”，不是 bias 张量、通道索引或 Adds 公式。

### 解决配方
修前 `RunTask`（事件链恢复）：

```cpp
__aicore__ inline void RunTask(int64_t task)
    {
        // task = (coTile, n, lTile); C'[co, l] tile [NT, MT] per (n, lTile).
        const int64_t tasksPerN = lTiles;
        const int64_t coTile = task / (N * tasksPerN);
        const int64_t rem = task - coTile * N * tasksPerN;
        const int64_t np = rem / tasksPerN;
        const int64_t lIdx = rem - np * tasksPerN;
        const int64_t co0 = coTile * V7_NT;
        const int64_t coRows = (Co - co0) < V7_NT ? (Co - co0) : V7_NT;
        const int64_t m0 = lIdx * V7_MT;   // l offset within this n

        Duplicate(acc, 0.0f, static_cast<int32_t>(V7_NT * V7_MT));

        LocalTensor<half> aL1 = aL1Que.AllocTensor<half>();
        LocalTensor<half> bL1 = bL1Que.AllocTensor<half>();

        // kw outer trips; per trip the ci contraction runs in E4-safe chunks.
        // Every chunk: B = x^T window [len(ci) rows, MT(l) cols] at
        // (np*Ci + k0, m0 + tw); A = filter window [NT(co), len(ci)] at
        // (co0, tw*Ci + k0). L0C products accumulate in fp32 UB across ALL
        // (tw, k0) chunks of the task.
        for (int64_t tw = 0; tw < kw; ++tw) {
            for (int64_t k0 = 0; k0 < Ci;) {
                const int64_t len = NextKLen(Ci - k0);
                LoadNd2Nz(bL1, xGm, np * Ci + k0, m0 + tw, len, V7_MT, xStride, len);
                LoadNd2Nz(aL1, fGm, co0, tw * Ci + k0, V7_NT, len, Kf, V7_NT);
                SetFlag<HardEvent::MTE2_MTE1>(evM2M1);
                WaitFlag<HardEvent::MTE2_MTE1>(evM2M1);

                mmh->mm.SetOrgShape(static_cast<int32_t>(V7_NT), static_cast<int32_t>(V7_MT),
                                    static_cast<int32_t>(len));
                mmh->mm.SetTail(static_cast<int32_t>(V7_NT), static_cast<int32_t>(V7_MT),
                                static_cast<int32_t>(len));
                mmh->mm.SetTensorA(aL1, false);
                mmh->mm.SetTensorB(bL1, false);   // B tile physically [k, l] = natural B
                mmh->mm.IterateAll(cur);
                mmh->mm.End();
                SetFlag<HardEvent::M_MTE1>(evMMte1);
                WaitFlag<HardEvent::M_MTE1>(evMMte1);

                // FIX-pipe C landing is not covered by PIPE_V on 2002 (no FIX_V).
                PipeBarrier<PIPE_ALL>();
                Add(acc, acc, cur, static_cast<int32_t>(V7_NT * V7_MT));
                PipeBarrier<PIPE_ALL>();

                k0 += len;
            }
        }
        aL1Que.FreeTensor(aL1);
        bL1Que.FreeTensor(bL1);

        // ---- bias: v6-proven fp32 scalar Adds per (f, co) 16-l row.
        // The v1 vector-broadcast form is banned (structurally corrupts acc).
        if (hasBias) {
            DataCopy(biasUb, bGm[co0], static_cast<int32_t>(V7_NT));
            SetFlag<HardEvent::MTE2_V>(evMte2V);
            WaitFlag<HardEvent::MTE2_V>(evMte2V);
            for (int64_t co = 0; co < coRows; ++co) {
                const float bv = biasUb.GetValue(static_cast<uint32_t>(co));
                for (int64_t f = 0; f < V7_MT / 16; ++f) {
                    Adds(acc[f * V7_NT * 16 + co * 16], acc[f * V7_NT * 16 + co * 16], bv,
                         static_cast<int32_t>(16));
                }
            }
            PipeBarrier<PIPE_V>();
        }

        // ---- writeout: CAST_NONE fp16, pitched 16-l blocks.
        // Per f (16-l group): yLocal = [coRows..NT) x 16 halves co-major;
        // one strided MTE3 with dstStride = pitch/16 - 1 (32B units) walks
        // the co rows. Write sets are disjoint across tasks (pitch >= MT);
        // N-tail garbage l-cols land in pitch slack (host narrow hides).
        for (int64_t f = 0; f < V7_MT / 16; ++f) {
            LocalTensor<half> yLocal = yQue.AllocTensor<half>();
            Cast(yLocal, acc[f * V7_NT * 16], RoundMode::CAST_NONE, static_cast<uint64_t>(64),
                 static_cast<uint8_t>(V7_NT * 16 / 64), UnaryRepeatParams{1, 1, 4, 8});
            yQue.EnQue(yLocal);
            yLocal = yQue.DeQue<half>();
            const int64_t dst = (np * Co + co0) * yPitch + m0 + f * 16;
            DataCopy(yGm[dst], yLocal,
                     DataCopyParams{static_cast<uint16_t>(coRows), 1, 0,
                                    static_cast<uint16_t>(yPitch / 16 - 1)});
            yQue.FreeTensor(yLocal);
        }
        PipeBarrier<PIPE_MTE3>();
    }
```

修后 `RunTask`，在标量读循环前加入 `PipeBarrier<PIPE_ALL>`：

```cpp
__aicore__ inline void RunTask(int64_t task)
    {
        // task = (coTile, n, lTile); C'[co, l] tile [NT, MT] per (n, lTile).
        const int64_t tasksPerN = lTiles;
        const int64_t coTile = task / (N * tasksPerN);
        const int64_t rem = task - coTile * N * tasksPerN;
        const int64_t np = rem / tasksPerN;
        const int64_t lIdx = rem - np * tasksPerN;
        const int64_t co0 = coTile * V7_NT;
        const int64_t coRows = (Co - co0) < V7_NT ? (Co - co0) : V7_NT;
        const int64_t m0 = lIdx * V7_MT;   // l offset within this n

        Duplicate(acc, 0.0f, static_cast<int32_t>(V7_NT * V7_MT));

        LocalTensor<half> aL1 = aL1Que.AllocTensor<half>();
        LocalTensor<half> bL1 = bL1Que.AllocTensor<half>();

        // kw outer trips; per trip the ci contraction runs in E4-safe chunks.
        // Every chunk: B = x^T window [len(ci) rows, MT(l) cols] at
        // (np*Ci + k0, m0 + tw); A = filter window [NT(co), len(ci)] at
        // (co0, tw*Ci + k0). L0C products accumulate in fp32 UB across ALL
        // (tw, k0) chunks of the task.
        for (int64_t tw = 0; tw < kw; ++tw) {
            for (int64_t k0 = 0; k0 < Ci;) {
                const int64_t len = NextKLen(Ci - k0);
                LoadNd2Nz(bL1, xGm, np * Ci + k0, m0 + tw, len, V7_MT, xStride, len);
                LoadNd2Nz(aL1, fGm, co0, tw * Ci + k0, V7_NT, len, Kf, V7_NT);
                SetFlag<HardEvent::MTE2_MTE1>(evM2M1);
                WaitFlag<HardEvent::MTE2_MTE1>(evM2M1);

                mmh->mm.SetOrgShape(static_cast<int32_t>(V7_NT), static_cast<int32_t>(V7_MT),
                                    static_cast<int32_t>(len));
                mmh->mm.SetTail(static_cast<int32_t>(V7_NT), static_cast<int32_t>(V7_MT),
                                static_cast<int32_t>(len));
                mmh->mm.SetTensorA(aL1, false);
                mmh->mm.SetTensorB(bL1, false);   // B tile physically [k, l] = natural B
                mmh->mm.IterateAll(cur);
                mmh->mm.End();
                SetFlag<HardEvent::M_MTE1>(evMMte1);
                WaitFlag<HardEvent::M_MTE1>(evMMte1);

                // FIX-pipe C landing is not covered by PIPE_V on 2002 (no FIX_V).
                PipeBarrier<PIPE_ALL>();
                Add(acc, acc, cur, static_cast<int32_t>(V7_NT * V7_MT));
                PipeBarrier<PIPE_ALL>();

                k0 += len;
            }
        }
        aL1Que.FreeTensor(aL1);
        bL1Que.FreeTensor(bL1);

        // ---- bias: v6-proven fp32 scalar Adds per (f, co) 16-l row.
        // The v1 vector-broadcast form is banned (structurally corrupts acc).
        if (hasBias) {
            DataCopy(biasUb, bGm[co0], static_cast<int32_t>(V7_NT));
            SetFlag<HardEvent::MTE2_V>(evMte2V);
            WaitFlag<HardEvent::MTE2_V>(evMte2V);
            // First scalar (S-pipe) read of an MTE2-landed UB region can
            // return stale on m200 — hard-fence before the GetValue loop.
            PipeBarrier<PIPE_ALL>();
            for (int64_t co = 0; co < coRows; ++co) {
                const float bv = biasUb.GetValue(static_cast<uint32_t>(co));
                for (int64_t f = 0; f < V7_MT / 16; ++f) {
                    Adds(acc[f * V7_NT * 16 + co * 16], acc[f * V7_NT * 16 + co * 16], bv,
                         static_cast<int32_t>(16));
                }
            }
            PipeBarrier<PIPE_V>();
        }

        // ---- writeout: CAST_NONE fp16, pitched 16-l blocks.
        // Per f (16-l group): yLocal = [coRows..NT) x 16 halves co-major;
        // one strided MTE3 with dstStride = pitch/16 - 1 (32B units) walks
        // the co rows. Write sets are disjoint across tasks (pitch >= MT);
        // N-tail garbage l-cols land in pitch slack (host narrow hides).
        for (int64_t f = 0; f < V7_MT / 16; ++f) {
            LocalTensor<half> yLocal = yQue.AllocTensor<half>();
            Cast(yLocal, acc[f * V7_NT * 16], RoundMode::CAST_NONE, static_cast<uint64_t>(64),
                 static_cast<uint8_t>(V7_NT * 16 / 64), UnaryRepeatParams{1, 1, 4, 8});
            yQue.EnQue(yLocal);
            yLocal = yQue.DeQue<half>();
            const int64_t dst = (np * Co + co0) * yPitch + m0 + f * 16;
            DataCopy(yGm[dst], yLocal,
                     DataCopyParams{static_cast<uint16_t>(coRows), 1, 0,
                                    static_cast<uint16_t>(yPitch / 16 - 1)});
            yQue.FreeTensor(yLocal);
        }
        PipeBarrier<PIPE_MTE3>();
    }
```

### 设计决策
在数据装载与首个标量消费之间使用全管栅栏，不继续换循环顺序掩盖时序。该路线为 `recommended_fastpath`；后续若要削栅栏，必须用独立开关做单变量精度和性能对照。

### 系统信息
CANN 9.0.0 / Ascend310P3；文件 `op_kernel/arch20/conv3d_v2_310p_v7.h`，位置在 bias DataCopy 的 MTE2_V 旗语之后。

### 预防
- 把 V 管可见性与 S 管标量读可见性分开审核。
- 用循环换序和复用同一标量来识别“首次读取”效应。
- 修后同时验证 bias 开关与多核确定性。

### 验证信号
来源为同一 kw-split kernel 的循环换序探针和全栅栏修复。
- 修前缺失模式随第一次 GetValue 改变，co-outer 时首组 bias 未生效（来源平台：310p；证据等级：tool_observed）。
- 加 PIPE_ALL 后定向 bias 用例通过（来源平台：310p；证据等级：tool_observed）。
- 同构建 32 项精度、确定性和非有限检查全通过（来源平台：310p；证据等级：tool_observed）。

### 失效边界
本卡不声称所有 MTE2_V 都失效，只覆盖该编译器/装载/首个 S 读组合。未决项：若减少栅栏，需重新确定最小必要事件类。其他平台未验证，推断可迁移。

### 坏实践
把 MTE2_V 当成所有管道读者的统一完成保证，或通过调整循环顺序让错误移到不易检查的位置。

### 误诊
先怀疑 tiling 缓存键缺 hasBias 和 bias 广播覆盖；两者是独立缺陷，修完后首次标量读 stale 才暴露，不能合并成同一根因。
