---
type: "Runbook"
title: raw launch 下 SyncAll(flag) ≈2.5 发射，可见性未证
description: Ascend310P3 raw launch 下 SyncAll(GlobalTensor, LocalTensor, usedCores) 是软件实现（SoftSyncAllImpl，头文件标硬件 SyncAll NOT_SUPPORT）：探针实测 8 核计数器每 launch 各 +1、20 launch × 8 场景无挂死、单次 ≈1.87 us（≈2.5× 发射地板），不依赖宿主每次清零；但按"8 核全读到邻核新数据"的严格判据未通过——标量 GetValue/SetValue 读回路径本身不可靠，可见性需改向量比较后再判。
tags: [task.debugging, topic.implementation.synchronization, topic.programming_model.execution_unit.scalar, topic.data_movement.data_copy]
status: stable
sources: []
created_at: '2026-12-02T01:35:00Z'
updated_at: '2026-12-02T01:35:00Z'
platforms: ["310p"]
---

# raw launch 下 SyncAll(flag) ≈2.5 发射，可见性未证

## 现象

conv1d（Ascend310P3，dav-m200）Stage 6 剩余最大杠杆是"把 prep（K1）与 GEMM（K2）合并为单次 launch"，前提是 raw launch 下能做跨核屏障。查 SDK 头文件：`kernel_operator_sync_impl.h` 在 dav-m200 上 `SyncAllImpl()`（硬件 SyncAll）标注 NOT_SUPPORT，但提供 `SoftSyncAllImpl(__gm__ int32_t* gmWorkspaceAddr, __ubuf__ int32_t* ubWorkspaceAddr, usedCores, ...)`，公开接口为 `SyncAll(const GlobalTensor<int32_t>& gmWorkspace, const LocalTensor<int32_t>& ubWorkspace, int32_t usedCores)`（`kernel_operator_block_sync_intf.h`），经 `__sync_all_stub(usedCores, isAIVOnly)` + GM 旗标实现。

于是写探针 op `conv3dv2_probe_syncall`（blockDim 8，不在前向路径）：每核 `CreateVecIndex` 生成自己那片 256 个 int32（值 = id·1000 + round），`DataCopy` 写到 `buf[id*256]`，（可选）`SyncAll(fl, fUb, usedCores)`，再 `DataCopy` 读邻核片 `buf[(id+1)%cores*256]` 到 UB，逐元素 `GetValue` 比较计数写入 `errs[id]`（标量 `SetValue`）。第一版（v1）跑出 `errs per core=[0, 255, 256, 0, 0, 0, 255, 0]`、`flags[:16]=[0,…]`，据此曾得出"raw launch 下库 SyncAll 不可用"的负结果；主会话指出它与用户 KB 另一工程的"可用"记录冲突，要求按更严判据复测。复测（v2）改了三处：`DataCopy` 改显式 `DataCopyParams{1, 32, 0, 0}`（256 int32 = 32 块）、`SyncAll` 前加 `PipeBarrier<PIPE_ALL>()`、宿主按"每次 launch 前清零旗标"与"仅首次清零"两种方式各跑；每次 launch 的 errs/flags 与 profiler 计时全部落盘到 `runs/conv1d_ko1/b2/syncall_v2/`。

## 适用场景

- 工程形态：kernel 直调（raw launch，`ACLRT_LAUNCH_KERNEL`），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`，纯 AIV（向量）多核 kernel，需要跨核屏障（合并两个 kernel、分片归并等）。
- API 路径：`SyncAll(GlobalTensor<int32_t>, LocalTensor<int32_t>, usedCores)` / `SoftSyncAllImpl`；探针用到的 `CreateVecIndex`、`DataCopy`（GM↔UB）、`GetValue`/`SetValue`（标量）、`PipeBarrier<PIPE_ALL>`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（库函数行为）。
- 路线优先级：`safety_fallback`——库 `SyncAll(flag)` 可作跨核屏障的兜底，但单次代价与省下的一次发射相当，合并 launch 净收益≈0；要靠合并拿收益需更便宜的自研轻量屏障（GM 计数 + MTE2 轮询）。fallback 声明：仅当没有自研屏障且必须跨核同步时使用，接受每次 ≈1.9 us。
- 明确不适用 / 未验证场景：数据可见性未按严格判据证实（见验证信号与失效边界）；MIX（cube+vector）kernel 不在本卡范围（另有 SyncAll 死锁卡）；arch35/arch22 未验证。

## 判别方法

1. 需要"raw launch 下能否跨核同步"的事实：不要从一次探针的负结果下结论，先核对探针的读回路径——标量 `GetValue` 逐元素比较 + 标量 `SetValue` 写回在 dav-m200 上本身不可靠（见 [DataCopyPad 后标量读](../compilation/ec_73_a_scalar_read_getvalue_raw_gm_deref_of_data_just_d.md)、[多核标量 GM 写丢失](../compilation/pb_124_on_dav_m200_multi_core_scalar_gm_stores_are_sile.md)）；改用向量比较（`Sub`/`Compare` int32）+ `DataCopy` 写回再判可见性。
2. 可用的客观信号：旗标区计数器——`SyncAll(flag)` 的软件实现每次调用让每个参与核的计数器槽位 +1，8 核 launch 后 `flags` 的 8 个槽位应为 `[1,0,…]×8`，8 轮 → 8，仅首次清零后 20 次 launch → 20、160 轮 → 160；计数器不随 launch 清零也不挂死。
3. 开销用 profiler Task_Duration 中位数差分：`+1 次 SyncAll` = mode(1 sync, 1 round) − mode(0 sync, 1 round)；`8 轮摊薄` = (mode(3: 8 sync) − mode(0)) / 8。

## 根因

本卡为诊断结论，不涉及单一缺陷根因。机制：`SyncAll(flag)` 在 dav-m200 是软件实现——各核在 GM 旗标区累加计数、轮询直到全部参与核到位；因此（a）它不依赖硬件 SyncAll 指令，（b）每次调用有固定成本（本机 ≈1.9 us，含 PIPE_ALL 与计数器 MTE2 轮询），（c）"数据可见性"应由硬件的流一致性保证，但本探针用标量路径读回无法证实。

## 设计决策

- 为何用计数器做"可用性"判据：它是 `SyncAll` 自身的 GM 副作用，不经过可疑的标量读路径；计数器按头文件语义正确累加，证明软件屏障在 raw launch 下被调用并返回。
- 为何不用"errs 全零"做判据：无同步基线（mode 0）与有同步（mode 1/3/5/7）的 errs 同样是每核 255/2040，说明读回路径本身坏了（与 SyncAll 无关），errs 不能区分可见与不可见。
- 对"合并单 launch"的含义：省一次发射（≈1.5 us 量级）却付 ≈1.9 us 的库屏障，净收益≈0；合并仍是最大剩余杠杆，但需自研轻量屏障。

## 系统信息

- 平台：Ascend310P3（dav-m200，`__DAV_M200_VEC__`），CANN 9.0.0（`/usr/local/Ascend/cann-9.0.0/aarch64-linux/asc`），bisheng；torch_npu 2.x raw launch 扩展。
- 相关 SDK 文件：`impl/basic_api/dav_m200/kernel_operator_sync_impl.h`（`SoftSyncAllImpl` 第 51 行起、`SyncAllImpl` 第 110 行起）、`include/basic_api/kernel_operator_block_sync_intf.h`（`SyncAll(const GlobalTensor<int32_t>&…` 第 76 行）、`DEFAULT_BLK_NUM = 8`。
- 探针：`conv3dv2_probe_syncall(Tensor buf, Tensor(a!) flags, Tensor(a!) errs, int mode, int usedCores, int rounds)`，`buf int32[8×256]`、`flags int32[64]`（宿主清零）、`errs int32[8]`；mode &1 = 写读之间 SyncAll，mode &2 = 重复 rounds 次，mode &4 = SyncAll 前做 ≈0.6 us 向量工作。
- 产物：`stage6_opt/runs/conv1d_ko1/b2/syncall_v2/{S0..S5b}_raw.json`（每次 launch 的 errs/flags）、`correctness_summary.json`、`timing.json`、`prof/`。

## 完整代码

探针 kernel（v1 版本，verbatim；v2 差异见其后）：

```cpp
__aicore__ inline void SyncAllProbeImpl(GM_ADDR buf, GM_ADDR flags, GM_ADDR errs, int32_t mode, int32_t usedCores, int32_t rounds)
{
    TPipe pipe;
    TBuf<TPosition::VECCALC> fBuf, sBuf;
    pipe.InitBuffer(fBuf, 64 * 4 + 32);            // SoftSyncAll UB workspace: ONE_BLK_FLOAT_NUM(8) * totalBlocks(8) int32
    pipe.InitBuffer(sBuf, 256 * 4 + 32);
    LocalTensor<int32_t> fUb = fBuf.Get<int32_t>();
    LocalTensor<int32_t> st = sBuf.Get<int32_t>();
    GlobalTensor<int32_t> gm, fl, er;
    gm.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(buf));
    fl.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(flags));
    er.SetGlobalBuffer(reinterpret_cast<__gm__ int32_t*>(errs));
    const int32_t id = static_cast<int32_t>(GetBlockIdx()), cores = static_cast<int32_t>(GetBlockNum());
    event_t evVM3 = static_cast<event_t>(pipe.FetchEventID(HardEvent::V_MTE3));
    event_t evM3V = static_cast<event_t>(pipe.FetchEventID(HardEvent::MTE3_V));
    event_t evM2S = static_cast<event_t>(pipe.FetchEventID(HardEvent::MTE2_S));
    event_t evSM3 = static_cast<event_t>(pipe.FetchEventID(HardEvent::S_MTE3));
    int32_t errTotal = 0;
    for (int32_t rd = 0; rd < rounds; ++rd) {
        CreateVecIndex(st, id * 1000 + rd, static_cast<uint32_t>(256));                 // own slice values
        PipeBarrier<PIPE_V>();
        SetFlag<HardEvent::V_MTE3>(evVM3); WaitFlag<HardEvent::V_MTE3>(evVM3);
        DataCopy(gm[id * 256], st, 32);                                                 // 256 int32 = 32 blocks
        SetFlag<HardEvent::MTE3_V>(evM3V); WaitFlag<HardEvent::MTE3_V>(evM3V);
        if ((mode & 1) != 0) { PipeBarrier<PIPE_ALL>(); SyncAll(fl, fUb, usedCores); }
        const int32_t src = (id + 1 + (mode & 1 ? 0 : 0)) % cores;
        DataCopy(st, gm[src * 256], 32);
        SetFlag<HardEvent::MTE2_S>(evM2S); WaitFlag<HardEvent::MTE2_S>(evM2S);
        for (int32_t j = 0; j < 256; ++j) { if (st.GetValue(j) != src * 1000 + rd) { ++errTotal; } }
        if ((mode & 2) == 0) { break; }
    }
    er.SetValue(id, errTotal);
    SetFlag<HardEvent::S_MTE3>(evSM3); WaitFlag<HardEvent::S_MTE3>(evSM3);
    PipeBarrier<PIPE_ALL>();
}
```

v2 改动（verbatim 片段）：

```cpp
    const DataCopyParams slice{1, 32, 0, 0};       // 256 int32 = 32 blocks
```

```cpp
        PipeBarrier<PIPE_ALL>();
        if ((mode & 1) != 0) { SyncAll(fl, fUb, usedCores); }
```

计时判据（驱动脚本，verbatim）：

```python
        res["syncall_us_1round"] = round(med[(1, 1)] - med[(0, 1)], 3)
        res["syncall_us_per_call_8rounds"] = round((med[(3, 8)] - med[(0, 8)]) / 8, 3)
        res["syncall_us_with_work"] = round(med[(5, 1)] - med[(4, 1)], 3)
```

## 性能影响

以下为 dav-m200 平台微基准常量（库函数单次开销、发射地板），非算子分数。

- 同一探针内两条路线的相对代价（来源平台：Ascend310P3/dav-m200）：`+1 次 SyncAll` 1.87 us，先做 ≈0.6 us 向量工作再 SyncAll 1.83 us，8 轮摊薄 3.42 us/次；对比同平台发射地板 ≈0.7 us（本会话 K2 空入口实测 0.70–0.87 us），一次 `SyncAll` ≈ 2.5 次发射。
- 无同步的"写片 + 读片"基线 4.2 us 含 256 次标量 `GetValue`，不代表 DMA 本身成本。

## 预防

- 下"库 SyncAll 不可用"结论前，先用计数器把"屏障是否被调用并返回"与"读回路径是否可信"分开验证；探针的标量 `GetValue/SetValue` 路径在 dav-m200 上不能作为读回判据。
- 跨核同步探针每次 launch 的原始 errs/flags 与计时都要落盘（本例 v1 原始输出未落盘，导致负结果无法复核）。

## 验证信号

来源：同一次 conv1d（Ascend310P3）会话末尾的更正性复测 `syncall_v2`（dev DSO，探针 op 不在前向路径）；计数器与计时取自落盘的 `*_raw.json` / `timing.json`。

- 计数器：每次 launch 后 `flags` 8 个槽位为 `[1,0,…]×8`；8 轮 → 8；仅首次清零后 20 次 launch → 20、160 轮 → 160；每次清零与仅首次清零两种方式一致（来源平台：Ascend310P3，CANN 9.0.0；证据等级：artifact_verified）
- 无挂死：8 个场景 × 20 次 launch（1/8 次 SyncAll、有无 ≈0.6 us 向量工作、每次清零/仅首次清零）全部完成，`LANE_EXEC … status CLEAN`（来源平台：Ascend310P3；证据等级：artifact_verified）
- 开销（profiler Task_Duration 中位数）：`syncall_us_1round = 1.868`，`syncall_us_with_work = 1.83`，`syncall_us_per_call_8rounds = 3.42`，`work_us = 0.61`（来源平台：Ascend310P3；证据等级：artifact_verified）
- 可见性严格判据：**未通过**——所有场景（含无同步基线）`all_errs_zero=false`，每核 `errs_last` 为 255（1 轮）/ 2040（8 轮），即标量读回路径本身不可信，errs 无法区分可见/不可见（来源平台：Ascend310P3；证据等级：artifact_verified）
- v1 原始输出（`SYNCALL mode=1 errs per core=[0, 255, 256, 0, 255, 0, 255, 0] flags[:16]=[1,…,1,…]`，per-call 1.19 us）保留在 `v1_raw_console.txt`，只作对照（来源平台：Ascend310P3；证据等级：tool_observed）

## 失效边界

- 结论只覆盖 dav-m200 纯 AIV kernel + raw launch + CANN 9.0.0；MIX kernel、arch35/arch22 未验证。
- 可见性未证：不能据此宣称"SyncAll 后邻核数据可见"；也不能宣称不可见。
- 推断可迁移：同代际其它 310P 产品（库函数同一实现）。
- 未决项：
  1. **优先项**：把读回改为向量比较（`Sub`/`Compare` int32 → `ReduceSum`/`Select` 计数）+ `DataCopy` 写回 `errs`，重跑 8 场景给出可见性判定；同时把每次 launch 的首/末读回值落到独立 json（本例 diag 文本被错误内容覆盖）。
  2. 实现"GM 计数 + MTE2 轮询"的自研轻量屏障并与库 SyncAll 对比开销，决定合并 launch 是否值得。
  3. 核对三参 `DataCopy(dst, src, count)` 在本 SDK 的 count 单位（v1→v2 把 32 改为 `DataCopyParams{1,32,0,0}` 的依据未在本 trace 内查证）。

## 坏实践

- 用标量 `GetValue` 逐元素比较、标量 `SetValue` 写回作为跨核可见性判据（dav-m200 上两者都不可靠，见 ec_73 / pb_124）。
- 探针只打印 `flags[0:16]`（核 0–1 的槽位），据此得出"6/8 核未登记"的截断假象。
- 原始输出不落盘就写负结果进报告（v1）。

## 误诊

- v1 结论"raw launch 下 `SyncAll(GlobalTensor, LocalTensor, usedCores)` 不可用"已被撤回：复测显示计数器机制按头文件语义工作、无挂死；原负结果来自探针读回路径与打印截断（agent 叙述：DataCopy 32 的单位、标量读写不可靠、只打印 16 个 flags——其中单位一条未在本 trace 内查证）。
- 把"计数器 +1"当作"数据可见"的证据：二者无关。
- agent 在复测总结里称"可见的邻核首/末读回值在全部 launch 中无一错误"——该叙述为 agent_reported，对应的 diag/console 原始文本被 transcript 记录覆盖、未正确落盘，本卡不采信为证据。
