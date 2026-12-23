---
type: "Runbook"
title: "dav-m200 HardEvent 令牌陷阱：退出未消费与单目的管门控"
description: "dav-m200 上两类 HardEvent 令牌陷阱：kernel 退出留下已 Set 未 Wait 的 token 会污染同核下一 kernel（507014）；WaitFlag 只门控目的管，标量继续发下一块 DMA 覆盖 V 仍在读的 UB。"
tags: [task.debugging, topic.implementation.synchronization, topic.data_movement.data_copy, topic.programming_model.execution_unit.cube, topic.programming_model.execution_unit.vector]
status: stable
sources: []
created_at: '2026-12-02T01:35:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# dav-m200 HardEvent 令牌陷阱：退出未消费与单目的管门控

## 现象

在 Ascend310P3（dav-m200，arch 2002）上以 raw launch（`ACLRT_LAUNCH_KERNEL`，torch 扩展内 `EXEC_KERNEL_CMD` 宏）连续下发两个自研 kernel：K1 = 纯搬运的 prep kernel（8 核，UB 内 `Transpose`/`Gather` + `DataCopy` 写 GM workspace），紧接 K2 = 裸 cube GEMM kernel（`gemm_m200.h` 的 `GemmEntry` 实例，内部用 `AllocEventID` 按 ring slot 管理 `MTE3_V`/`V_MTE3`/`MTE2_V` 等事件）。K1 的 X 单元在发出 Bp tile 的 MTE3 store 后做了 `SetFlag<HardEvent::MTE3_V>(evM3V_)`，但**没有对应的 `WaitFlag`** 就走到单元末尾的 `PipeBarrier<PIPE_ALL>()`。

上板现象（K1 精度校验脚本 `k1v_check.py` 的 e2e 路径，c4 几何 `(N=2, Ci=128, L=256, Co=64, kw=3)` 与同几何 `N=8` 的"dirty"调用）：

（下面引用的 CANN 报错行在原始输出中带一个行尾空格，为满足仓库正文规范已去除，其余逐字。）

```
RuntimeError: npuSynchronizeDevice:../torch_npu/csrc/core/npu/NPUStream.cpp:576 NPU function error: AclrtSynchronizeDeviceWithTimeout, error code is 507014
[Error]: The aicore execution times out.
EZ9999: Inner Error!
       [DFX_INFO]Aicore kernel execute failed, device_id=3, stream_id=12, report_stream_id=12, task_id=3, flip_num=0, fault kernel_name=conv3dv2_v8_gemm_7, fault kernel info ext=none, program id=0, hash=5587089842198683771.
       rtDeviceSynchronizeWithTimeout execution failed, reason=aicore timeout
```

- `fault kernel_name` 指向的是**后一个** kernel（GEMM 实例 cfg 7），而不是留下 token 的 K1；
- `npu-smi` 显示 aicore 100%（挂住的 kernel 自旋），后续每个用例都在约 90 s 后超时；杀掉本方进程树后芯片恢复 `aicore=0`；
- 同一 K1 **单独**跑（`prep_dbg` op 连续 4 次调用，不接 GEMM）全部正常且输出正确；e2e 的 c0（每单元只有 1 个 l-block）也正常，只有多 l-block 的 c4 / N=8 几何挂死。

隔离探针（`hang_probe.py`，每步 60 s 超时，新进程；下为节选，"<-" 箭头为作者标注、非原始输出）：

```
prep-dirty OK in 5.50s
e2e-c0 OK in 5.22s
rc=0 (e2e-c4)
    raise EOFError      <- 60 s 超时被杀
rc=0 (e2e-dirty)
EOFError               <- 60 s 超时被杀
```

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

Ascend310P3（dav-m200）raw launch 的 prep kernel（K1，8 核）中，X 单元按 l-block 双缓冲搬运输入：每个 block 用 `DataCopy`（MTE2）把 x[n] 的一个 16 列块载入 UB 暂存 `s0_`（本块）与 `s1_`（下一块），`SetFlag/WaitFlag<MTE2_V>` 后做一串 `Transpose`（V 管）写入 `t2_` 的交替 slot，再 `SetFlag/WaitFlag<V_MTE3>` 后用 `DataCopy`（MTE3）把 `t2_` 存到 GM；单元末尾 `PipeBarrier<PIPE_ALL>()`。

在新的 K1 精度校验器（`k1v_check.py`，直接把 prep 的 workspace 与 CPU 模型对拍）下，c4 几何 `(N=2, Ci=128, L=256, Co=64, kw=3)` 出现**只在进程内第一次调用**错、第二、三次调用逐字节正确的现象：

```
call0: nnz=11907 per(batch,range)={(0, 0): 6141, (0, 1): 0, (1, 0): 0, (1, 1): 5766} k1-with-errors=[0, 1, 2, ..., 23]
call1: nnz=0 per(batch,range)={(0, 0): 0, (0, 1): 0, (1, 0): 0, (1, 1): 0} k1-with-errors=[]
call2: nnz=0 ...
call3: nnz=0 ...
```

进一步把 call0 与模型逐元素比对：第一个错值出现在 (batch 0, range 0, block 0, lane 0)，**读到的值等于 l=16（下一个 block）处应得的值**——即 block 0 的输出区装的是 block 1 的数据；batch 1 的 range 1 同样。e2e 对拍 `matched_official=0.8741`。

## 适用场景

- 工程形态：kernel 直调（raw launch，`extern "C" __global__ __aicore__` 入口 + `ACLRT_LAUNCH_KERNEL`），AscendC CANN 9.0.0，bisheng，`__NPU_ARCH__ == 2002`。
- API 路径：`SetFlag<HardEvent::X>()` / `WaitFlag<HardEvent::X>()`（`MTE3_V`、`V_MTE3`、`MTE2_V`、`V_MTE2` 等定向事件）、`TPipe::FetchEventID` / `AllocEventID`、`PipeBarrier<PIPE_ALL>()`；受影响的是同一 stream 内**连续下发、落在同一核**的两个 kernel。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`（事件 token 是按核的硬件信号量，与算子无关）。
- 路线优先级：`recommended_fastpath`（修法零成本，只是补一个 Wait）。
- 明确不适用 / 未验证场景：A5/A3（arch35/arch22）未验证；硬件层 token 跨 kernel 持久化的确切机制未直接观测（见失效边界）。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

- 工程形态：kernel 直调（raw launch），AscendC CANN 9.0.0，`__NPU_ARCH__ == 2002`。
- API 路径：`DataCopy`（MTE2/MTE3）、`Transpose`/任意 V 管向量算子、`SetFlag/WaitFlag<HardEvent::MTE2_V|V_MTE3|MTE3_V|V_MTE2>`、`PipeBarrier<PIPE_V|PIPE_ALL>`；任何"标量循环里发 DMA → 等待 → 向量算子 → 等待 → store，再进入下一轮 DMA"的双缓冲/多轮流水。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`platform_wide`。
- 路线优先级：`recommended_fastpath`（加一对 V_MTE2 Set/Wait 即可，不损失重叠）。
- 明确不适用 / 未验证场景：A5/A3 未验证；非 raw launch 形态未验证（机制与 launch 方式无关，推断可迁移）。

## 根因

kernel 内 `SetFlag` 置位的事件 token 在 kernel 退出前未被 `WaitFlag` 消费，**硬件事件旗标不在 kernel 边界自动清零**，同核下一个 kernel 用 `AllocEventID` 拿到同一类事件的同一槽位时记账整体错位一格，其 `WaitFlag` 等不到本应配对的 token 而永久等待，设备报 `aicore execution times out`（507014）并把 fault 归到**正在运行的后一个 kernel**。

机制链（按 K2 的事件用法对账）：K2 的 Init 先做 `SetFlag<MTE3_V>(evS3_[0]); WaitFlag<MTE3_V>(evS3_[0]);` 把 staging 槽位置为"空闲"初态；主循环对每个 tile 先 `WaitFlag<MTE3_V>(evS3_[st])`（等上一个使用者把这块 staging 存完）再发 store，存完后 `SetFlag<MTE3_V>(evS3_[st])`。若进入 K2 时该槽位已被 K1 留下的 token 置位，则 Init 的 Wait 消费的是 K1 的残留 token，Init 自己的 Set 变成多出来的一格；此后每一次 Wait 都在消费"上一轮"的 token，累计到某一轮出现 Wait 无 token 可消费即挂死。K1 单独运行时下一个 kernel 也是同样留 token 的 K1，记账错位相互抵消，所以看不出问题；K2 的 Set/Wait 配对方式不同，错位无法抵消。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

`SetFlag<HardEvent::V_MTE3>(ev); WaitFlag<HardEvent::V_MTE3>(ev);` 建立的是 **MTE3 管 → V 管** 的依赖：WaitFlag 指令进入 MTE3 管的指令队列，只阻塞 MTE3 管后续指令（store），**标量管不阻塞**。标量管随即进入下一轮循环，把下一块的 `DataCopy(s0_, …)`（MTE2）发出去；该 DMA 写入的 `s0_/s1_` 正是 V 管 `Transpose` 还在读取的暂存区。`PipeBarrier<PIPE_V>()` 同样只是 V 管内部的屏障，不阻塞标量。于是：

```
block lb : DMA(s0_) → MTE2_V wait → Transpose×c1n（V，读 s0_）→ V_MTE3 set/wait（只门控 MTE3）→ store（MTE3）
block lb+1: 标量立刻发 DMA(s0_)（MTE2）—— 与上一块尚未执行完的 Transpose 竞争 s0_
```

冷启动（进程内第一次调用，V 管相对标量更慢）时 Transpose 读到的是被 DMA 覆盖后的下一块数据，所以"block 0 区装着 block 1 的数据"；热态下 V 管早已读完，竞争不显现。修法：转置之后 `SetFlag<HardEvent::V_MTE2>(evVM2_)`，下一块 `LoadDense` 之前 `WaitFlag<HardEvent::V_MTE2>(evVM2_)`——该 Wait 由 **MTE2 管**执行，只阻塞下一条 DMA，标量与 MTE3 的重叠保持不变；单元末尾若仍有未消费的 V_MTE2 token，补一次 Wait 排空（避免 本卡主文〈根因〉的 HardEvent token 未消费即退出）。

## 判别方法

1. 报错是 `507014` + `The aicore execution times out`（不是 `507015` 异常），且 `fault kernel_name` 是**没有改动的**后一个 kernel；
2. 前一个 kernel 单独运行（只返回 workspace）完全正常，只有 `前一个 → 后一个` 的 e2e 序列挂死；
3. 前一个 kernel 里 grep `SetFlag<` 与 `WaitFlag<` 的数量：按事件 ID 逐个数，存在 Set 多于 Wait 的 ID 即命中；重点检查"为了流水重叠而只 Set 不 Wait"的 store 尾部、以及 `PipeBarrier<PIPE_ALL>()` 之前最后一批 Set。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

1. 错值只在**进程内第一次**调用出现，后续调用逐位正确（冷时序特有）；
2. 错值形态是"某块输出 = 相邻下一块应得的值"（数据被更晚到达的 DMA 覆盖），而不是随机垃圾；
3. 代码里"等 V"只用 `WaitFlag<V_MTE3>` 或 `PipeBarrier<PIPE_V>`，而**下一轮的 MTE2/MTE3 写操作与 V 读的是同一块 UB**；
4. 用 dbg 掩码跳过 store（去掉 MTE3 依赖）仍错、跳过下一块 DMA（只处理一个 block）即正确，即可定位。

## 解决配方

修前（K1 的 X 单元尾部：store 之后只 Set 不 Wait 就进入单元末尾 `PIPE_ALL`）：

```cpp
                SetFlag<HardEvent::MTE3_V>(evM3V_);
            }
        }
        PipeBarrier<PIPE_ALL>();
    }

    // dense l-block lb of x[n] as [Ci][16]
```

修后（每个 Set 在本单元的 `PIPE_ALL` 之前都被 Wait 消费）：

```cpp
                // every token is consumed before the unit's PIPE_ALL: a token left set at kernel exit poisons the next kernel's
                // event accounting on this core (v2 dev DSO 6be9dc6b: prep-only OK, prep -> gemm hung with "aicore execution
                // times out, fault kernel conv3dv2_v8_gemm_7" on c4 while c0 passed; k1v r2b 2026-12-02)
                SetFlag<HardEvent::MTE3_V>(evM3V_); WaitFlag<HardEvent::MTE3_V>(evM3V_);
            }
        }
        PipeBarrier<PIPE_ALL>();
    }

    // dense l-block lb of x[n] as [Ci][16]
```

该 Wait 由 V 管执行（MTE3→V 方向），只把 V 管后续指令门控到 store 完成之后，标量管不阻塞；随后 `PIPE_ALL` 等全部管排空，token 已被消费，kernel 干净退出。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

修前（DoX 循环；`PipeBarrier<PIPE_V>` + V_MTE3 只能约束 MTE3）：

```cpp
        for (int32_t lb = lb0; lb < lb1; ++lb) {
            const int32_t slot = (lb - lb0) & 1;
            if (pend3v_[slot]) { WaitFlag<HardEvent::MTE3_V>(evM3V_[slot]); pend3v_[slot] = false; }   // stores of block lb-2 (same slot) done
            if ((dbg_ & 16) == 0) {
                if (aligned_) {
                    LoadDense(s0_, n, lb);
```

```cpp
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(evVM3_[slot]); WaitFlag<HardEvent::V_MTE3>(evVM3_[slot]);
            if ((dbg_ & 64) == 0) {
```

```cpp
        for (int32_t s = 0; s < 2; ++s) { if (pend3v_[s]) { WaitFlag<HardEvent::MTE3_V>(evM3V_[s]); pend3v_[s] = false; } }
        PipeBarrier<PIPE_ALL>();
    }
```

成员：`event_t evM2V_, evVM3_[3], evM3V_[3];`，事件 ID：`evM2V_ = static_cast<event_t>(pipe->FetchEventID(HardEvent::MTE2_V));`

修后（新增 V_MTE2 事件；下一块 DMA 由 MTE2 管自己等 V；单元末尾排空）：

```cpp
        evM2V_ = static_cast<event_t>(pipe->FetchEventID(HardEvent::MTE2_V));
        evVM2_ = static_cast<event_t>(pipe->FetchEventID(HardEvent::V_MTE2));          // gates the next block's DMA on the previous transposes
```

```cpp
        bool pendVM2 = false;
        for (int32_t lb = lb0; lb < lb1; ++lb) {
            const int32_t slot = (lb - lb0) & 1;
            if (pend3v_[slot]) { WaitFlag<HardEvent::MTE3_V>(evM3V_[slot]); pend3v_[slot] = false; }   // stores of block lb-2 (same slot) done
            if ((dbg_ & 16) == 0) {
                if (aligned_) {
                    // WaitFlag/WaitFlag pairs only gate the *destination* pipe (MTE3 waits V, V waits MTE2): the scalar runs ahead, so the
                    // next block's DMA into s0_/s1_ must itself be gated on the previous block's transposes (V -> MTE2), otherwise a cold V pipe
                    // reads block lb+1 for block lb (first-call-only corruption, k1v 2026-12-02).
                    if (pendVM2) { WaitFlag<HardEvent::V_MTE2>(evVM2_); pendVM2 = false; }
                    LoadDense(s0_, n, lb);
```

```cpp
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(evVM3_[slot]); WaitFlag<HardEvent::V_MTE3>(evVM3_[slot]);
            if (aligned_) { SetFlag<HardEvent::V_MTE2>(evVM2_); pendVM2 = true; }
            if ((dbg_ & 64) == 0) {
```

```cpp
        if (pendVM2) { WaitFlag<HardEvent::V_MTE2>(evVM2_); pendVM2 = false; }
        for (int32_t s = 0; s < 2; ++s) { if (pend3v_[s]) { WaitFlag<HardEvent::MTE3_V>(evM3V_[s]); pend3v_[s] = false; } }
        PipeBarrier<PIPE_ALL>();
    }
```

成员：`event_t evM2V_, evVM2_, evVM3_[3], evM3V_[3];`

## 设计决策

- 选"补 Wait"而不是"去掉 Set"：Set 本身用于 MTE3→V 的槽位复用门控（下一块同 slot 的 Transpose 必须等 store 完成），去掉会引入 UB 读写竞争；补 Wait 保留语义且无额外等待（store 本来就要在单元结束前完成）。
- 另一条路线是每个 ring slot 独立事件 ID 并在末尾统一排空（`pend3v_[slot]` 数组记录待消费 token，单元末尾循环 Wait）——v1 即如此，本轮 v2 为省事把 Wait 删掉才引入问题；两种形式都可，纪律是"退出前 token 计数归零"。
- 修复保留到 Stage 6 结束：其后各轮官方测量（opt_iter_01–05）与最终候选均未再出现该挂死（agent 总结，无单一锚点，不作为验证信号）。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

- 备选 1：把转置后的 `PipeBarrier<PIPE_V>()` 换成 `PipeBarrier<PIPE_ALL>()`——标量会被全部管阻塞，上一块 store 与下一块 DMA 的重叠全部丢失，被放弃。
- 备选 2：下一块 DMA 前 `WaitFlag<MTE3_V>`（等上一块 store 完成）——store 在转置之后，能间接保证转置已读完，但把"下一块 DMA"与"上一块 store"串行化，重叠同样丢失，被放弃。
- 选定：V→MTE2 定向事件——只让 MTE2 管等 V，标量、MTE3 都不受影响；本 arch 的 `HardEvent::V_MTE2` 可用（`gemm_m200.h` 已在用 `evPc_[p] = AllocEventID<HardEvent::V_MTE2>()`）。
- 当前方案属 `recommended_fastpath`。

## 预防

- 把"每个 `SetFlag<HardEvent::E>(id)` 都要在 kernel 退出前有配对的 `WaitFlag<HardEvent::E>(id)`"当作与 `InitBuffer` 大小同级的硬约束，code review 时按事件 ID 对账。
- 为 overlap 而延迟的 Wait，用 `pend[id]=true` 之类的标量记账，在单元末尾 / kernel 末尾统一排空后再 `PipeBarrier<PIPE_ALL>()`。
- 任何"只改前一个 kernel、后一个 kernel 挂死"的故障，先查前一个 kernel 的事件 token 平衡，而不是去读后一个 kernel 的 plog。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

- 写"DMA → 向量 → store"多轮循环时，对每块 UB 暂存列出"谁写、谁读、下一次谁写"；任何"V 读"与"下一次 MTE2/MTE3 写"共享的 buffer，都要用**以写方为目的管**的 WaitFlag（`V_MTE2` / `V_MTE3`）门控，而不是只做 `PIPE_V` 或只门控 store。
- 校验器要在**新进程首调用**与后续调用上分别对拍（`call0..call3`），只看第二次调用会漏掉这类冷时序竞争。

## 验证信号

来源：一次 conv1d（Ascend310P3）Stage 6 优化会话中，K1 v2（dev DSO 6be9dc6b…）的 e2e 挂死排查与修复复测，所有数字取自上板工具输出。

- 挂死复现：k1v e2e（prep→gemm）在 c4 与 N=8 同几何上 12 次 `aicore execution times out`（507014），`fault kernel_name=conv3dv2_v8_gemm_7`；同脚本内 `prep_dbg` 单独 4 次调用全部正确（来源平台：Ascend310P3/dav-m200，CANN 9.0.0；证据等级：tool_observed）
- 隔离探针（每步新进程、60 s 超时）：`prep-dirty OK`、`e2e-c0 OK`、`e2e-c4` 与 `e2e-dirty` 超时被杀（来源平台：Ascend310P3；证据等级：tool_observed）
- 修复后（补 `WaitFlag<MTE3_V>`，dev DSO 1067599d…）：`e2e-c4 OK in 5.55s`、`e2e-dirty OK in 5.32s`、`e2e-c0 OK in 5.37s`，`det_probe4` 连续 4 次 `nnz=0`（来源平台：Ascend310P3；证据等级：tool_observed）
- 修复后完整验证（v2b 构建）：10 个性能例 + 4 个冻结非对齐例 K1 校验 A ok、`Bp[l<Lo] ok`、`Bp[const] ok`、两次调用逐字节相同；非对齐例的 pad 列（l≥Lo）另有修前即存在的错值（另一根因，与挂死无关）；e2e `matched_official=1.0000`（来源平台：Ascend310P3；证据等级：tool_observed）

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

来源：同一次 conv1d（Ascend310P3）Stage 6 会话中 K1 v2 校验器发现的首次调用错值与 V_MTE2 修复复测。

- 修前：`det_probe4`（c4 几何 prep 连续 4 次调用 vs 模型）`call0 nnz=11907`（batch0/range0 6141 + batch1/range1 5766，几乎全部 k1 块），`call1–3 nnz=0`；call0 首个错值 `(0,0,0,0)` 读到的是 l=16 处的期望值；e2e `matched_official=0.8741`（来源平台：Ascend310P3，CANN 9.0.0；证据等级：tool_observed）
- 修后（dev DSO e9c0b629…）：`det_probe4` 4 次调用全部 `nnz=0`；10 个性能例 K1 校验 A ok、对齐例 Bp ok、e2e `matched_official=1.0000`、两次调用逐字节相同（来源平台：Ascend310P3；证据等级：tool_observed）
- 修后完整验证（val_r2）：冻结非对齐 4 例 + 性能 10 例 K1 校验 A ok / `Bp[l<Lo] ok`（非对齐例 pad 列另有修前即存在的错值，另一根因）、冒烟 10/10 两 bias 契约 `off=1.0000`、精度两套判定 32/32、3 次逐位一致（来源平台：Ascend310P3；证据等级：tool_observed）

## 失效边界

- 硬件层"token 跨 kernel 持久化"是按观测推断的最自洽解释（K1 单独跑不挂、K2 先挂、补 Wait 即愈），未用 plog 直接读出事件槽位状态。
- c0（每单元仅 1 个 l-block）在留 token 的情况下 e2e 也通过了，说明错位是否致命取决于后一个 kernel 的 Set/Wait 配对形状；不能据此认为"留 token 有时没事"。
- 推断可迁移：同代际 dav-m200 其它 310P 产品；arch35/arch22 的 HardEvent 实现不同，未验证，推断可迁移。
- 未决项：
  1. **优先项**：用 plog / 设备侧事件槽位读出直接证实"退出时未消费 token 残留到下一 kernel"的硬件机制（当前只有行为级证据）。
  2. 量化验证"多留一个 token 时 K2 记账如何错位到挂死"的最小复现（两个空 kernel：前者只 Set 不 Wait，后者做 N 轮 Set/Wait 对）。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

- "WaitFlag 进入目的管指令队列、不阻塞标量"是按 AscendC HardEvent 语义与本次观测推出的解释；`V_MTE2` 修复后竞争消失是直接证据。
- 非对齐路径（Gather 代替 DMA 载入）中"载入"本身是 V 管指令，与转置同管有序，不需要该门控。
- 推断可迁移：同代际其它 310P 产品；arch35/arch22 未验证，推断可迁移。
- 最终生产 K1（opt_iter_02 v5 起）改为每单元 `PipeBarrier<PIPE_ALL>()` 并重排单元，不再使用 V_MTE2 门控（最终源码已无 `V_MTE2`）；本卡代码为 v2b 版本的逐字恢复，当时验证通过。磁盘现状核对：最终 `conv3d_v2_310p_v8.h`（sha 0b215a9d…）不含该段。
- 未决项：无（根因与修法均已在本 trace 内闭环）。

## 坏实践

- 为了让 store 与下一块计算重叠，在单元末尾留下 `SetFlag` 不 Wait 并直接 `PipeBarrier<PIPE_ALL>()`——本例正是这一改动把 v1（平衡 token）改坏。
- 看到 fault kernel 指向 GEMM 就去二分 GEMM 的 LoadData/Mmad 路径；本次先花了一轮排查 GEMM 的 UB 预算与 batch 折叠，直到"prep 单独 OK、prep→gemm 必挂"的隔离结果才把矛头指回 K1。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

- 用 `PipeBarrier<PIPE_V>()` 当作"转置已完成"的标量侧屏障——它只是 V 管内部屏障。
- 校验器只比较第二次以后的调用，或把"首调用错、后调用对"当作校验器自身的不确定性而忽略。

## 误诊

- 一度怀疑是 K1 的 UB 预算在 N=8 几何下溢出导致 `InitBuffer` 失败、或 workspace 漏写让 GEMM 读到垃圾而"挂"——GEMM 没有数据相关的循环，垃圾数据不会挂死；隔离探针否定了这两条。
- 另一个被否定的假设：K1 留下的 token 让 K2 的首个 Wait "提前通过"只造成数据竞争不造成挂死——实际 K2 挂死，说明错位最终导致某个 Wait 无 token 可等（见根因的对账链）。

### 补充案例：WaitFlag 只门控目的管，下一块 DMA 覆盖 V 仍在读的 UB

- 先怀疑 cost 排序导致两个单元写同一块 Bp（每 (n, lb) 只有一个单元写，排除）；再怀疑 workspace `at::empty` 的 512 B 尾部 slack 让"两次调用逐字节相同"判读为 False（校验器比较范围包含从未写入的 slack，属校验器口径问题，与根因无关，已改为只比 A+Bp 区）。
