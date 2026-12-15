---
type: "Runbook"
title: "NS 双积配对：310P 实测的两种失败排程需统一延后读出"
description: "把两个独立 NS 矩阵积发到不同 L0 槽时，实测两种排程（M0 未决就发 M1、M1 未完成就读 C0）都触发 aicore exception；安全形是两颗都完成后统一读出。机制未隔离，不泛化为平台禁令。"
tags: [task.debugging, topic.compilation, topic.implementation.api_layer.c_api]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T11:46:00Z'
platforms: ["310p"]
---

# NS 双积配对：310P 实测的两种失败排程需统一延后读出

## 现象

在 NystromAttention 的一次反向合并会话里（基座是 s3/出口优化版，平台 310P3 / DAV_2002，CANN 9.1.0），为了削减 NS 迭代里的串行 Cube 段，新增了 `nsProductPair`：把同一个 (b,h) 单元里两组互不依赖的 64×64 NS 矩阵积发到不同的 L0A/L0B/L0C 槽，让第二颗 Mmad 与第一颗的读出/RN8 舍入/NZ 写回重叠。

首次精度冒烟（`tests/test_op75.py --cases 15`）直接崩在设备同步：

```
  [a0] [Error]: The aicore execution is abnormal.
  [a0] EE9999: Inner Error!
  [a0] EE9999[PID: 2924302] ... (EE9999):  rtDeviceSynchronizeWithTimeout
       execution failed, reason=aicore exception
```

后续单例 case14 变成：

```
POISONED: case14: ours aclnn raise: npuSynchronizeDevice:...NPUStream.cpp:714
NPU function error: AclrtSynchronizeDeviceWithTimeout, error code is 507015
[Error]: The aicore execution is abnormal.
```

此时源码状态是：两颗 Mmad 背靠背发射，第一颗 `SetFlag<M_S>(evMS)` 后紧接着发第二颗，然后只等 `evMS` 就读 C0、做 Muls/Cast/nzStrip。

## 适用场景

- 工程形态：kernel 直调（raw-launch），多颗 Mmad 手工排事件。
- API 路径：`Mmad` + `SetFlag/WaitFlag<HardEvent::M_S>` + `LoadData`/`readout64`，L0A/L0B/L0C 多槽。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0。
- 适用粒度：same_operator（本例双槽、两组 64×64 输出）。
- 路线优先级：recommended_fastpath（安全形仍保留双积分槽与非同步 epilogue 合并，只是读出改为统一延后）。
- 明确不适用 / 未验证场景：A2/A3/A5 的 M 流水限制未验证；本例 M1 尚未完成时读取 C0 的排程触发 507015，其他重叠排程及平台能力未验证。

## 根因

本例观察到两种失败排程：

1. 初始形态在 `Mmad(M0)` 尚未完成时就发 `Mmad(M1)`，该排程在本例触发 aicore exception（EE9999）。
2. 按"等 M0 → 发 M1 → 读 C0"重排后仍然崩：这次是 M1 未完成时开始 `readout64(C0)`。本例观察到的现象是 M1 与 C0 读出不能并行，不只是两颗未决 Mmad 不能重叠；平台级机制未定案。
3. 最终安全形：先等 M0 完成，再发 M1，确认 M1 完成后依次读 C0、C1。两次 epilogue 各自保留 `M_S`/`S_MTE3` 对；本卡不声称省掉了哪一组握手。

推导上这不是数值问题：三次失败都发生在精度比对之前（进程被 507015/EE9999 打断），所以与 NS 数学轨迹、舍入点无关；任何"改容差/换 case"都不会让它通过。

## 解决配方

before（初始形态，两颗 Mmad 背靠背、只等第一颗）：

```cpp
        mp64.cmatrixInitVal = true;
        Mmad(l0c[0], l0a[0], l0b[0], mp64);
        SetFlag<HardEvent::M_S>(evMS);

        LoadData(l0a[M64 * KCH], l1Ns[slotA1 * M64 * KCH], pA16);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        LoadData(l0b[128 * KCH], l1Ns[slotX1 * M64 * KCH], pB64);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        mp64.cmatrixInitVal = true;
        Mmad(l0c[M64 * M64], l0a[M64 * KCH], l0b[128 * KCH], mp64);
        SetFlag<HardEvent::M_S>(evMS2);

        WaitFlag<HardEvent::M_S>(evMS);
        SetFlag<HardEvent::S_MTE3>(evS3);
        WaitFlag<HardEvent::S_MTE3>(evS3);
        readout64(l0c[0], nsMem[slotD0 * M64 * M64]);
```

中间尝试（等 M0 后再发 M1，仍崩）：

```cpp
        LoadData(l0b[128 * KCH], l1Ns[slotX1 * M64 * KCH], pB64);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        // 310P permits delaying C0 readout, but not issuing M1 while M0 is
        // still outstanding.  This is the same ordering as runPairS3.
        WaitFlag<HardEvent::M_S>(evMS);
        SetFlag<HardEvent::S_MTE3>(evS3);
        WaitFlag<HardEvent::S_MTE3>(evS3);
        mp64.cmatrixInitVal = true;
        Mmad(l0c[M64 * M64], l0a[M64 * KCH], l0b[128 * KCH], mp64);
        SetFlag<HardEvent::M_S>(evMS2);

        readout64(l0c[0], nsMem[slotD0 * M64 * M64]);
```

after（安全形，两颗都完成再统一读出；此处只摘关键段，整个 lambda 见下）：

```cpp
        Mmad(l0c[M64 * M64], l0a[M64 * KCH], l0b[128 * KCH], mp64);
        SetFlag<HardEvent::M_S>(evMS2);
        WaitFlag<HardEvent::M_S>(evMS2);
        SetFlag<HardEvent::S_MTE3>(evS3);
        WaitFlag<HardEvent::S_MTE3>(evS3);

        readout64(l0c[0], nsMem[slotD0 * M64 * M64]);
```

并删掉第二次读出前对 `evMS2` 的重复等待（同一个 Set 只允许一个后续 Wait 消费，重复消费会死锁）：

```cpp
        nzStrip(a16, 0, 0, M64, l1Ns[slotD0 * M64 * KCH]);

        readout64(l0c[M64 * M64], nsMem[slotD1 * M64 * M64]);
```

## 设计决策

- 保留"两个独立积分不同 L0A/L0B/L0C 槽"：它避免两颗 Mmad 背靠背落在未决 M0 上，且不改变每个积的操作数、post-scale 与 f16 舍入点；收益未单独归因到某一组握手。
- 放弃"Cube 发射与读出重叠"：中间形的 aicore exception 在本例出现，机制未隔离；收益不足以继续烧调（会话里明确"不继续烧调"）。
- 放弃"事后补 Wait"：只在末尾补 Wait 不能阻止第二颗 Mmad 落在未决 M0 上；等待必须插在发射之前。
- 安全形属于 recommended_fastpath 而非 fallback：它仍是会被采用的最终路径（后续 case14/29/34 精度通过），只是重叠范围缩小。
- 与 [NS 配对双积共享等待触发 AICore 异常](ns_paired_double_product_shared_wait_aicore_abnormal.md) 互链：共享单一等待/背靠背=banned；串行化后统一延后读出=recommended_fastpath。

## 系统信息

- 目标平台：Ascend 310P3 / DAV_2002，CANN 9.1.0，`SOC_VERSION=Ascend310P3`。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（NS 主核、`nsProductPair`/`nsProduct`）、`tests/test_op75.py`、`perf/run_perf.sh`。
- 验证入口：`python3 tests/test_op75.py --cases 14,29,34`。

## 完整代码

修复后的配对函数（verbatim，来自该会话的最终写入；省略其调用点的其他 NS 逻辑）：

```cpp
    // P121-adapted: issue two independent NS products into distinct L0 slots.
    // Both Mmads complete before either readout (310P safety), while their
    // epilogues share the M/S handshake.  Each product keeps its original
    // operands, post-scale and f16 rounding point.
    auto nsProductPair = [&](int32_t slotA0, int32_t slotX0, int32_t slotD0,
                             int32_t slotA1, int32_t slotX1, int32_t slotD1,
                             float postScale0, float postScale1,
                             int64_t fBaseL, int64_t hBaseL) __aicore__ {
        if (!nsUbResident) {
            nsProduct(slotA0, slotX0, slotD0, postScale0, fBaseL, hBaseL);
            nsProduct(slotA1, slotX1, slotD1, postScale1, fBaseL, hBaseL);
            return;
        }
        LoadData(l0a[0], l1Ns[slotA0 * M64 * KCH], pA16);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        LoadData(l0b[0], l1Ns[slotX0 * M64 * KCH], pB64);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        mp64.cmatrixInitVal = true;
        Mmad(l0c[0], l0a[0], l0b[0], mp64);
        SetFlag<HardEvent::M_S>(evMS);

        LoadData(l0a[M64 * KCH], l1Ns[slotA1 * M64 * KCH], pA16);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        LoadData(l0b[128 * KCH], l1Ns[slotX1 * M64 * KCH], pB64);
        SetFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::MTE1_M>(ev1M);
        WaitFlag<HardEvent::M_S>(evMS);          // M0 must retire before M1
        SetFlag<HardEvent::S_MTE3>(evS3);
        WaitFlag<HardEvent::S_MTE3>(evS3);
        mp64.cmatrixInitVal = true;
        Mmad(l0c[M64 * M64], l0a[M64 * KCH], l0b[128 * KCH], mp64);
        SetFlag<HardEvent::M_S>(evMS2);
        WaitFlag<HardEvent::M_S>(evMS2);         // M1 retires; no readout overlap
        SetFlag<HardEvent::S_MTE3>(evS3);
        WaitFlag<HardEvent::S_MTE3>(evS3);

        readout64(l0c[0], nsMem[slotD0 * M64 * M64]);
        if (postScale0 != 1.0f) {
            Muls(nsMem[slotD0 * M64 * M64], nsMem[slotD0 * M64 * M64],
                 postScale0, M64 * M64);
            PipeBarrier<PIPE_V>();
        }
        Cast<half, float>(a16, nsMem[slotD0 * M64 * M64],
                          RoundMode::CAST_NONE, M64 * M64);
        PipeBarrier<PIPE_V>();
        nzStrip(a16, 0, 0, M64, l1Ns[slotD0 * M64 * KCH]);

        readout64(l0c[M64 * M64], nsMem[slotD1 * M64 * M64]);
        if (postScale1 != 1.0f) {
            Muls(nsMem[slotD1 * M64 * M64], nsMem[slotD1 * M64 * M64],
                 postScale1, M64 * M64);
            PipeBarrier<PIPE_V>();
        }
        Cast<half, float>(a16, nsMem[slotD1 * M64 * M64],
                          RoundMode::CAST_NONE, M64 * M64);
        PipeBarrier<PIPE_V>();
        nzStrip(a16, 0, 0, M64, l1Ns[slotD1 * M64 * KCH]);
    };
```

## 性能影响

同一 device、同一参考臂下，case14 的单例 quick 相对该候选版本基线约快 4%（来源平台：310p；证据等级：tool_observed）。当前无法把该收益单独归因到某一组 M/S 或 S_MTE3 握手，需对照最终版与对照版的事件序列后确认；不要把它当作"配对一定能大幅提速"的预期。

## 预防

- 在本例的双槽多 Mmad 排程中，发第二颗 Mmad 前先 `WaitFlag<M_S>` 等第一颗完成；读出任何 C 槽前先等对应 Mmad 完成。
- 数一遍每个 `SetFlag` 后面有几个 `WaitFlag`：同一事件只允许一个后续 Wait，重复 Wait 会挂死（后续一轮一遍融合正是踩到这里）。
- 先跑 1 个代表例的单例精度，再跑多例；aicore exception 不会给出 case 级信息。

## 验证信号

来源：NystromAttention 反向合并会话（310P3 实机）。最初两次冒烟均以 aicore exception 失败；收紧为统一延后读出后，单例 case14 精度 PASS。

- case15/case14 首次冒烟报 `EE9999 ... reason=aicore exception` 与 `error code is 507015`（来源平台：310p；证据等级：tool_observed）。
- 安全形下 case14 单例精度 PASS，且同库单例 quick 相对基线约快 4%（来源平台：310p；证据等级：tool_observed）。
- 同型事件去重证据（op75 合并链）：`tests/perfphase_r3b.py` 报 `507014` / `aicore timeout`，fault kernel 为 `op75_nyst_a_310p_2`（来源平台：310p；证据等级：tool_observed）。
- 补齐等待并去重后，case14/29/34 主精度 3/3 通过；case29 单例 quick 可产出有效采集（1/50 valid）且不再超时（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 未验证：A2/A3/A5 是否允许 M1 与 C0 读出重叠；不要把本卡的"必须统一读出"外推到其他架构。
- 未验证：L0C 槽位多于两组时的排布；本卡只覆盖两组 64×64 输出。
- 本卡不解决"两颗 Mmad 完全串行导致的吞吐损失"；若需要真正的 Cube 级流水，应先确认平台能力，而不是在未确认能力前直接重叠。
- 未决项（优先）：复现并追根因到机制层——确认 507015 是 M 流水未决、L0C 读冲突还是事件队列耗尽；当前结论由两次失败反证，未从头文件/文档得到确认。

## 坏实践

- "先发两颗、最后统一 Wait"：等待位置错误，第二颗已落在未决 M0 上，末尾补 Wait 无效。
- "等 M0 后立刻发 M1 再读 C0"（M1 未完成时读 C0）：本例观察会 507015；机制未定案。
- 把 aicore exception 当成精度/数据问题去改容差或换 case：崩溃发生在比对前，测试侧改动只会掩盖问题。

## 误诊

- 会话最初怀疑是 L0C 第二槽或 L0B 128 偏移不安全（"Likely L0C slot1 not safe?"），但同样的槽位布局在安全形下通过，说明槽位本身不是根因；真正根因是发射/等待顺序。
