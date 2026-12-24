---
type: Runbook
title: "chunk-loop CROSS-ROW UB write-after-read hazard — 手工复用裸 TBuf/静态 UB 缓冲路径下，grid-stride ROW 复用共享 per-tile 缓冲需在 ROW 边界加 `V→MTE2` 栅栏（AscendC 仅自动定序 MTE2→V）"
description: "手工复用裸 TBuf/静态 UB 缓冲路径下，chunk-loop 的 grid-stride ROW 复用共享 per-tile 缓冲时，需在 ROW 边界加 V→MTE2 栅栏（AscendC 仅自动定序 MTE2→V）；TQue 队列复用同步是另一条路径。"
tags: [task.debugging, topic.implementation.synchronization, topic.implementation.pipeline, topic.programming_model.execution_model.simt, topic.implementation.masking, topic.data_movement.data_copy]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/build/pb-49-chunk-loop-cross-row-ub-write-after-read-hazard-a.md
    role: primary
created_at: "2026-07-09T16:00:00Z"
updated_at: "2026-12-23T06:12:54Z"
platforms: ["950", "310b"]
aliases: ["PB-49"]
---

# chunk-loop CROSS-ROW UB write-after-read hazard — 手工复用裸 TBuf/静态 UB 缓冲路径下，grid-stride ROW 复用共享 per-tile 缓冲需在 ROW 边界加 `V→MTE2` 栅栏（AscendC 仅自动定序 MTE2→V）

> 原 OKF v1 卡号：**PB-49**。
> 现象分类：build_failure；观测置信度：single_run（单次观测）。
> 触发信号：
> - a kernel processing multiple rows per block via a grid-stride row loop, reusing the SAME UB working buffers each row, produces wrong output for some rows — dist

## 适用场景

- 适用技术与问题域：AscendC 编译/构建问题（现象分类：build_failure）。
- 适用平台：Ascend 950 系列；310B（Ascend310B1 / dav-m300，CANN 8.5.1，见下文补充实证）；本卡为单次观测沉淀（single_run），按卡内声明范围消费。

<!-- applies_to_backend: all -->
`applies_to: soc=Ascend950PR_957b; cann=9.1.T500; bisheng=AIV; soc=Ascend310B1 (dav-m300/DAV_3002); cann=8.5.1; op_class=all (any SIMD/AIV kernel on the manual-reuse bare-TBuf / static-UB-buffer path that reuses a shared UB buffer across MTE2/V pipes in a grid-stride row loop or tiling/Init reload loop)`
`verified_on: soc=Ascend950PR_957b; cann=9.1.T500; soc=Ascend310B1 (dav-m300/DAV_3002); cann=8.5.1 (bias/qs 复用 scratch 缺 V_MTE2 同步, tool_observed)`
`unverified_on: soc=Ascend910_V220 (A2/A3 — same MTE2→V-only auto-sync model expected, no cross-arch witness)`

- **Severity**: HIGH — silent, timing-dependent wrong output in a kernel that compiles and runs. The single-row path PASSES; only the multi-row-per-block (rows = B·D > nblk) case corrupts.
- **Symptom**: a kernel processing multiple rows per block via a grid-stride row loop, reusing the SAME UB working buffers each row, produces wrong output for some rows — distinctively, **only the LAST row per block is correct** (it has no successor to clobber its in-flight writes). The corruption WIDENS with the per-row working-set size (state width N): masked at small N (the buffers drain within pipeline time), grows to ~2/3 of rows wrong at larger N.
- **Root cause**: in the manual-reuse bare-TBuf / static-UB-buffer path, the prior row's last V-pipe writes to the shared UB buffers are still in flight when the next row's first MTE2 reload (e.g. an `Af`/`B`/`C` `DataCopy`) issues. On that path, AscendC auto-inserts only the `MTE2→V` dependency (reload-then-compute), NEVER the reverse `V→MTE2` (compute-then-next-reload) across the loop boundary → the next row's reload races the prior row's compute. TQue queue-buffer reuse via `AllocTensor`/`FreeTensor` is a separate path with its own reuse synchronization (see [PB-47](pb_47_chunk_loop_ub_write_after_read_hazard_a_per_tile_b.md)); explicit fences are still required whenever the manual-reuse path is used. A `PipeBarrier<PIPE_V>` does NOT help (it orders V-vs-V, not V-vs-MTE2).
- **Fix (minimal)**: ONE `SetFlag/WaitFlag<HardEvent::V_MTE2>` at the row-loop top for `r>0` — NOT a heavy `PipeBarrier<PIPE_ALL>` (which also works but is a superset). Orders the prior row's V writes before this row's first MTE2 reload.
- **Distinct from PB-47/PB-48**: PB-47 = chunk-loop cross-iteration UB reload→consume (the hazard sits at the iteration boundary, distinct from PB-48's SIMT GM). PB-48 = SIMT GM cross-iteration coherency (different memory space + no-fence remedy). PB-49 = grid-stride row loop's same-class cross-boundary variant, differing only in outer-loop semantics (chunk vs grid-stride row); both use a boundary `V→MTE2` fence.
- **Status**: architectural, 手工复用裸 TBuf/静态 UB 缓冲路径下（该路径 AscendC auto-sync 只覆盖 MTE2→V；TQue 队列复用同步是另一条路径，见 PB-47）。
- **Evidence**: selective_scan fwd-SIMD (2026-06-24, A5/Ascend950PR_957b/CANN 9.1.T500, PR #50). Pristine kernel: N=32 rows=114 → 76/114 wrong (only last-row-per-block correct); N=16 rows=114 → 13/114 wrong (reaches N=16 too, timing-fragile); one `V_MTE2` row-boundary fence → N∈{16,32,64} rows>56 all 0-wrong, customer N=16 B8/D192/L5000 0/1536, perf-neutral (+0.4%). NOTE: at L=5000 large-CH the customer shape did NOT manifest the hazard (latent — confirmed correct pre-fix); the leak only bit small-L (≲256) multi-row.
- **Detection heuristic**: any SIMD/AIV kernel with a grid-stride ROW loop reusing shared UB buffers, where multi-row-per-block output is wrong but single-row is correct AND only the last row per block survives → add a `V→MTE2` fence at the row-loop top.
- **Cross-reference**: PB-47 (cross-iteration chunk-loop sibling), PB-48 (SIMT GM sibling), EC-77 (the carry-fold RAW fence in the same op), OL-253 (N-adaptive chunk in the same op).

<!-- 迁移自 porter kb/target/ascendc/（PB-49，convert_family_to_okf.py，M1，整档忠实搬运）。confidence/severity/reproduce_count 未升格。 -->

## 310B (dav-m300) 补充实证 — bias/qs 复用 scratch 缺 V->MTE2 同步

### 现象

11_DequantSwigluQuant 在 310B 上跑补充契约用例时，带 bias 的路径出现系统性错误：

- 动态量化 + bias：512 个 int8 元素里 192 个错，最大 |Δ|=77，且每行 scale 也不相等；
- 静态量化 + bias + offset：512 个里 56 个错，最大 |Δ|=255；
- 同数据的动态无 bias 只有 2 个 ±1、静态无 bias 为 0 个、scale 全部逐位一致。

也就是说：offset 路径正常，唯一变量是 bias。错误不是 ulp 级，而是整段偏置值被换成了别的数据。

kernel 在 Init 阶段用**同一个** `scratch`（int32 TBuf）依次装载 bias 的 gate 半与 up 半：

```cpp
if (hasBias_) {
    DataCopy(scratch, biasG_[gateOff_], H_);
    SyncMte2ToV();
    Cast(bgBuf_.Get<float>(), scratch, RoundMode::CAST_NONE, H_);
    DataCopy(scratch, biasG_[upOff_], H_);
    SyncMte2ToV();
    Cast(buBuf_.Get<float>(), scratch, RoundMode::CAST_NONE, H_);
}
```

### 适用场景

- 工程形态：kernel Init/前处理阶段用裸 `TBuf<QuePosition::VECCALC>` 做“装载 → 类型转换 → 再装载”的复用。
- API 路径：`DataCopy`(MTE2) → `Cast`(V) → 再次 `DataCopy`(MTE2) 写同一 TBuf。
- 已验证平台：310B（Ascend310B1）+ CANN 8.5.1。
- 粒度：Init 中的 bias 两半装载与 fp16/bf16 quant_scale 的逐行 tiling 循环（同型）。
- 路线优先级：recommended_fastpath（显式加 `V_MTE2`；或改用独立 TQue）。

### 根因

裸 TBuf 没有队列语义，不同 pipe 的访问之间必须显式建依赖。第一条 `Cast` 是 V 指令，它要读 `scratch`；紧接着第二条 `DataCopy`（MTE2）写同一个 `scratch`。`SyncMte2ToV()` 只保证“写 scratch 的 MTE2 完成后再做 V”，并不保证“读 scratch 的 V 完成后再让 MTE2 覆盖”。缺少 V→MTE2 方向同步时，第二次装载可能在 Cast 读完之前就覆盖了 scratch，于是 `bg`/`bu` 拿到的是半新半旧甚至下一半的数据。fp16/bf16 quant_scale 的逐行 tiling 循环是同一模式（`DataCopy→SyncMte2ToV→Cast`，下一轮再 `DataCopy`），也带同样风险。

### 解决配方

修复前（Init bias 段，qs 非 fp32 分支同型）：

```cpp
if (hasBias_) {
    DataCopy(scratch, biasG_[gateOff_], H_);
    SyncMte2ToV();
    Cast(bgBuf_.Get<float>(), scratch, RoundMode::CAST_NONE, H_);
    DataCopy(scratch, biasG_[upOff_], H_);
    SyncMte2ToV();
    Cast(buBuf_.Get<float>(), scratch, RoundMode::CAST_NONE, H_);
}
```

修复后：

```cpp
__aicore__ inline void SyncVToMte2()
{
    TEventID ev = pipe_.FetchEventID(HardEvent::V_MTE2);
    SetFlag<HardEvent::V_MTE2>(ev);
    WaitFlag<HardEvent::V_MTE2>(ev);
}

if (hasBias_) {
    DataCopy(scratch, biasG_[gateOff_], H_);
    SyncMte2ToV();
    Cast(bgBuf_.Get<float>(), scratch, RoundMode::CAST_NONE, H_);
    SyncVToMte2();       // Cast(V) must finish reading scratch before reload
    DataCopy(scratch, biasG_[upOff_], H_);
    SyncMte2ToV();
    Cast(buBuf_.Get<float>(), scratch, RoundMode::CAST_NONE, H_);
}
```

fp16/bf16 quant_scale tiling 循环在每次 `Cast` 之后、下一轮 `DataCopy` 之前补同一个 `SyncVToMte2()`。

### 设计决策

- 选择显式 `V_MTE2` 而不是给每类临时量开专用 TQue：本算子 UB 预算已经很紧（每行 45 个 N 级缓冲），再加队列会抬高占用；显式同步只增加一个 event id。
- 同步只加在“同一 TBuf 跨 pipe 复用”的位置，不对所有指令无差别插旗，避免把 V 流水拖成串行。
- 保留注释说明方向（V 读完才能被 MTE2 覆盖），防止后续维护者把同步删成“看起来重复”。

### 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002），UB 用户 253952B。
- CANN：8.5.1；bisheng，C++17。
- 形态：torch-extension raw-launch，单 kernel。

### 验证信号

- 修复前隔离实验（同一组随机输入，仅切换分支）：动态无 bias 2/512 个 ±1；“动态+bias” 192/512、max|Δ|=77、scale 不相等；静态+offset 0/512；静态+bias+offset 56/512、max|Δ|=255。来源平台：310b；证据等级：tool_observed。
- 修复前完整用例集：两个 static+bias 用例分别 97/512（max|Δ|=172）与 82/512（max|Δ|=78），int8 聚合 max|Δ|=172。来源平台：310b；证据等级：tool_observed。
- 修复后完整用例集（按测试侧 fp32 `quant_scale` 契约，已含 A 项 static+bias 修复）：两个 static+bias 用例均为 0 mismatch；69 例中 68 例通过，int8 聚合 max|Δ| 从 172 降到 1。唯一失败 json-24 的 matched=0.9856，根因是测试侧把 ref 的 fp32 `quant_scale` 变体当成契约（原始 JSON 契约为 fp16），并非本同步修复的缺陷（REPORT.md §10.3、§11.1）。来源平台：310b；证据等级：tool_observed。
- 按原始 JSON 的 fp16 `quant_scale` 契约重铸后全量 69/69 通过（`evidence/pytest_r9b.log` 末行 `69 passed`）；int8 聚合**匹配**比例 0.997302（失配 121,428 / 45,007,232 元素），全例 max|Δ|=1，scale 69/69 通过（REPORT.md §11.4）。来源平台：310b；证据等级：tool_observed。

### 失效边界

- 该竞态是“同一 TBuf 被不同 pipe 先后访问”的通用风险，任何 `DataCopy`/`Cast`/`Duplicate` 交叉复用都可能命中；本卡只覆盖 Init 的 bias 与 qs 两处，ProcessChunk 内的复用需要按同样方法逐处核对。
- 竞态的可见性依赖数据大小与调度，小 H 用例可能“侥幸通过”；验证必须用大 H、多行、带 bias 的用例，不能只用小用例。
- **`FetchEventID` 的 ID 复用风险（本配方与原 kernel 一致，未改 `AllocEventID`）**：仓内 [FetchEventID API 卡](../../apis/simd_api/basic_api/resource_management/t_pipe/fetch_event_id.md) 明确警告——相同流水连续调用 `SetFlag/WaitFlag` 且两次 ID 都由 `FetchEventID` 取得时，因 ID 相同可能出现程序卡死等未定义行为，推荐改用 `AllocEventID`；[SetFlag/WaitFlag 卡](../../apis/simd_api/basic_api/sync_control/intra_core_sync/set_flag_wait_flag_isasi.md) 也注明“相同流水、相同 eventID 下连续使用 SetFlag 会引发未定义行为”。本卡选择保留原 kernel 的 `FetchEventID` 写法、未改成 `AllocEventID/ReleaseEventID`，因此该风险适用。本例未触发（本 trace 69/69 运行、无卡死）只是本 trace 的观测，不是 API 保证：卡内内联的同步辅助函数只覆盖 `HardEvent::V_MTE2`（`SyncMte2ToV()` 在卡内只有调用、无定义）；原始 kernel（310B 迁移 trace 的 `dequant_swiglu_quant_kernel.cpp`）另有 `MTE2_V`、`V_S`、`S_V`、`S_MTE3`、`MTE3_S` 各自独立封装的同步辅助函数（本卡未内联这些定义）。观测与调度层面的线索：各方向的 `SetFlag` 与其配对 `WaitFlag` 均紧邻放置，且每个方向使用独立的 HardEvent；在本算子的数据依赖与调度下，下一轮 `SetFlag` 之前目标流水已推进到对应 `WaitFlag` 并消费置位，trace 中未出现同一 ID 上两个未消费的 `SetFlag`。这是对本 trace 的观测结论，不是 API 保证：一旦把 `SetFlag`/`WaitFlag` 拆开（例如一处置位、多轮后再等待）、在同一 HardEvent 上并发叠放，或改变调度，必须改用 `AllocEventID`/`ReleaseEventID` 或为每处同步分配独立 ID。
- 未决项：未在其它 dtype（fp32 bias）路径上复测；bias 契约里是 int32，本次只验证了 int32 bias。

### 坏实践

- 把裸 TBuf 当队列用：`DataCopy` 写、`Cast` 读、再 `DataCopy` 写，只按“代码顺序”假设安全，而没有按 pipe 方向建依赖。
- 只加“写→读”方向的 `Mte2ToV`，漏掉“读→写”方向的 `VToMte2`；同步语义必须按方向分别建。
