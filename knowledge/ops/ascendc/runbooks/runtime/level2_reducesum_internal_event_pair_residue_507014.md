---
type: "Runbook"
title: 310P3 前导逐行 ReduceSum 后后继 kernel 间歇 507014，改 ReduceRepeat 后复测通过
description: "310P3 上前导 kernel 逐行调用 Level-2 ReduceSum 后，后继手工事件 kernel 间歇报 507014 aicore timeout；跳过前导核或改用 ReduceRepeat<SUM> 单指令后复测通过。残留令牌/双 set 是待验证假设，未隔离到具体事件 ID。"
tags: [task.debugging, topic.architecture]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceSum.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceRepeat.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-14T11:46:00Z'
platforms: ["310p"]
---

# 310P3 前导逐行 ReduceSum 后后继 kernel 间歇 507014，改 ReduceRepeat 后复测通过

## 现象

FlashAttentionBwd 纯 kernel 迁移里，k0 是一个纯 vector 的预处理核：对每个 (batch,q-head,rb) 单元计算 `dr[r] = Σ_D dy⊙attn_in`，给 k1 的 ds 链用。实现方式是逐行调用 Level-2 `ReduceSum`：

```cpp
        for (int32_t r = 0; r < T64; ++r) {
            ReduceSum(drR[r], dyT[r * Dp], redT, Dp);
        }
```

迁移的初始形态在 5 例冒烟里就出现"某些用例挂死"：用例 1（`cap=50 causal wl=5 wr=0`）报 aicore timeout，plog 里 fault kernel 名是 `op70_fabwd1_310p_1`（后继的 k1），不是 k0。之后用特性二分反复复现，同一二进制同一设备上"时好时坏"：

- 只跑 T1（无 cap、仅 wl 掩码）：通过，三输出 0.00e+00；
- 只跑 T2（仅 cap、无掩码）：**挂**；
- 只跑 T3（causal+wl+wr、无 cap）：**挂**；
- 跑 T4（case1 的完整配置：cap+causal+wl+wr）：**通过**（2.97e-5 级误差）。

配置与挂死不构成单调关系，只呈现约 50% 的间歇性；而同一配置上历史 r1 的 `.so` 连续 4~5 发全部通过（`OLD_SO_OK`）。

## 适用场景

- 工程形态：kernel 直调，多 kernel 串行 launch（k0 → sync → k1）。
- API 路径：AscendC Level-2 归约 `ReduceSum(dst, src, tmp, count)`、Level-0 归约、`ReduceRepeat<ReduceType::SUM>`、`HardEvent`（V_S/S_V、M_S 等）手工事件。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002 / m200）+ CANN 9.1.0。
- 适用粒度：same_operator（本组合：前导 kernel 用 Level-2 归约、后继 kernel 手工事件编排）；其他组合未验证。
- 路线优先级：recommended_fastpath（用 `ReduceRepeat<SUM>` 的 vcadd 单指令形态）。
- 明确不适用/未验证场景：单 kernel 一次性调用（无后继 launch）时不会暴露；A2/A3 上的 flag 池行为未验证。

## 根因

候选机制（部分来自 m200 实现头文件阅读；开关矩阵只证明相关性，未隔离事件 ID）：

1. CANN 9.1.0 的 `ReduceSum(dst, src, tmp, count)` 是 Level-2 形态，实现在 `tikcfw/impl/dav_m200/kernel_operator_vec_reduce_impl.h`（CANN 安装头文件，未纳入 sources）的 `ReduceImpl → ReduceImplNoIndex` 里展开：每一步归约后插 `SetFlag<HardEvent::V_S>` / `WaitFlag<HardEvent::V_S>`（以及 S_V 方向）的事件对。一次 API 调用有 2 对以上。
2. k0 每个单元做 64 次这样的调用；一个单元 64 行 × 多对事件 = 上百对事件，全部落在 k0 的 launch 内。
3. 这些事件对在 API 内部是配平的，但事件/flag 是**设备级硬件资源**。推测：当 k0 与后继 k1（k1 自己用 M_S/MTE3_V/MTE2_MTE1 等固定 id 的手工事件）紧邻 launch 时，残留令牌可能与 k1 的 `SetFlag` 形成"双 set 丢令牌"式的跨 launch 竞争，表现为 k1 在某个 `WaitFlag` 上等不到令牌直到 aicore timeout（507014）。该竞争链未隔离到具体事件类型/ID。
4. 为什么是间歇：竞争取决于 k0/k1 的相对时序；不同 shape/mask 分支改变指令条数，因此二分结果看起来"配置相关"其实是时序相关。

支持性对照：把 k0 的 launch 整个跳过（`OP70_SKIP_K0`）后，同一配置 3/3 全过；历史 r1 的 `.so`（没有 k0 这个前导 launch）5/5 全过。再把 k0 内部的归约换成"单指令、零内部事件对"的形态后，同配置 4/4 + 2/2 全过且输出逐位精确。这些对照同时改变了指令、临时空间访问和时序，不能单独证明残留令牌机制。

## 判别方法

1. plog 定位责任 kernel：`fault kernel_name=op70_fabwd1_310p_1` 说明超时发生在 k1，但 k1 只在**前导 k0 存在时**挂——把怀疑指向"跨 launch 的硬件状态残留"而不是 k1 的数学。
2. 用 host 级开关做最小矩阵（不给 kernel 加调试分支，避免 codegen 风险）：
   - `OP70_SKIP_K0=1`：跳过 k0 launch；若挂死消失 → k0 的前导 launch 是触发器。
   - `OP70_BIS=<n>`：只关掉 k1 的某个子段（例如 dq 段），用来排除"挂死在 k1 自身某段"。
3. 对归约 API 做源码核对：在 m200 实现里搜 `SetFlag<HardEvent::V_S>` / `WaitFlag`，确认该 API 是否含内部事件对；同时确认是否有"单指令"公共入口（`ReduceRepeat`）。

## 解决配方

**before（k0 逐行 Level-2 ReduceSum；每个单元 64 次 API 调用）**

```cpp
        Mul(dyT, dyT, aiT, T64 * Dp);           // 逐元素积（原位）
        if (!first) {
            WaitFlag<HardEvent::MTE3_V>(e3V);   // 上迭代 drR 读出排空
        }
        for (int32_t r = 0; r < T64; ++r) {
            ReduceSum(drR[r], dyT[r * Dp], redT, Dp);
        }
        SetFlag<HardEvent::V_MTE3>(eV3);
        WaitFlag<HardEvent::V_MTE3>(eV3);
        DataCopy(gmDR[static_cast<int64_t>(u) * T64], drR, cpDr);
        SetFlag<HardEvent::MTE3_V>(e3V);
        SetFlag<HardEvent::V_MTE2>(eVM);
        first = false;
```

**失败的中间尝试（只补齐尾部未配对的 SetFlag，挂死未消失）**

```cpp
        SetFlag<HardEvent::MTE3_V>(e3V);
        SetFlag<HardEvent::V_MTE2>(eVM);
        first = false;
    }
    // [fix-hang] 末迭代的 e3V/eVM 为"下一迭代护栏"而 set——循环结束后必须
    // 配对 wait 清零。当时源码注释推测未配对 SetFlag 跨 launch 残留令牌 /
    // 双 set 丢令牌致 op70_fabwd1 间歇 aicore 超时，但该机制未获证实；
    // 实测对照：SKIP_K0 3/3 过 / 含 k0 ~50% 挂，T2 二分 + r1 bisect-fix
    // 只证明相关性且该修复未消除挂死。
    if (!first) {
        WaitFlag<HardEvent::MTE3_V>(e3V);
        WaitFlag<HardEvent::V_MTE2>(eVM);
    }
    PipeBarrier<PIPE_ALL>();
```

**after（用公共 API `ReduceRepeat<ReduceType::SUM>`：SetMask + vcadd 单指令，dstRepStride 显式，无内部事件对）**

```cpp
        Mul(dyT, dyT, aiT, T64 * Dp);           // 逐元素积（原位）
        if (!first) {
            WaitFlag<HardEvent::MTE3_V>(e3V);   // 上迭代 drR 读出排空
        }
        // [fix-hang2] Level-2 ReduceSum(count) 与 Level-0 repeatTime=1 的
        // m200 展开均含内部 V_S/S_V(S_MTE3) 事件对（×64 行 × 单元数）——
        // 原路径下后继核间歇超时，跳过 k0 或替换归约后复测通过，
        // 事件残留机制未证实（SKIP_K0 3/3 过 / 含 k0 ~50% 挂）。
        // ReduceRepeat<SUM> = SetMask+vcadd 单指令,
        // 零内部事件; dstRepStride 单位=元素（PB-183/7_Sum 律）:
        // mask=64/rep=64/dstRep=1/srcBlk=1/srcRep=8 → drR[v]=第 v 行 64 元和。
        if (Dp == 2 * T64) {   // ND=2: 先折半 128→64（原位升序, dst<src 安全）
            for (int32_t r = 0; r < T64; ++r) {
                Add(dyT[r * T64], dyT[r * Dp], dyT[r * Dp + T64], T64);
            }
        }
        ReduceRepeat<ReduceType::SUM>(drR, dyT, T64, T64, 1, 1, 8);
```

签名（CANN 9.1.0 头文件 `kernel_operator_vec_reduce_intf.h`）：

```cpp
template <ReduceType reduceType, typename T, typename U, bool isSetMask = true>
__aicore__ inline void ReduceRepeat(const LocalTensor<T>& dst, const LocalTensor<U>& src, const int32_t mask,
    const int32_t repeatTime, const int32_t dstRepStride, const int32_t srcBlkStride, const int32_t srcRepStride,
    ReduceOrder order = ReduceOrder::ORDER_VALUE_INDEX);
```

m200 实现落在 `WholeReduceSumImpl → vcadd(dstLocal, srcLocal, repeatTime, dstRepStride, srcBlkStride, srcRepStride)`，只有 `SetMask` 与一条 vcadd。

## 设计决策

- 选 `ReduceRepeat<SUM>` 而不是"把 Level-2 调用拆成更多手动同步"：后者只会增加事件对数量，方向相反。
- 选"先折半 128→64 再一次 vcadd"，而不是 repeatTime=2 的形态：在 ND=2（Dp=128）时，两段各 64 元素的行和需要落回同一下标，`dstRepStride=1` 的 vcadd 会把两段写到 `dst[2r]/dst[2r+1]`；先用 `Add` 折半可保持"一次调用 = 一行"的简单映射，且原位升序（`dst<src`）在本例里安全。
- 放弃的候选：Level-0 `ReduceSum(dst,src,tmp,mask,repeatTime,srcRepStride)` 的批量形态——实测它走 `ReduceSumImpl` 的三步全归约，语义不是逐 repeat 输出（见另一张卡）。

## 系统信息

- 平台：Ascend 310P3（DAV_2002 / m200），CANN 9.1.0（`tikcpp/tikcfw` 头文件路径）。
- 工程：`70_FlashAttentionBwd/kernel/op70_fabwd.cpp`（`op70_fabwd0_310p` 即 k0；k1 为 `op70_fabwd1_310p`）。
- 判据工具：host 环境开关 `OP70_SKIP_K0` / `OP70_BIS`、`tests/probe_feat.py`（特性子测，每子测独立进程+超时）、plog（`/root/ascend/log/debug/plog/plog-*.log`）。

## 验证信号

来源：op70 迁移会话的 SKIP_K0 矩阵、k0 v3 复测与全量精度。

- 跳过 k0 的 launch 后，同一 cap-only 配置 3/3 通过（输出 1）；历史 r1 `.so` 在同一配置 5/5 `OLD_SO_OK`（来源平台：310p；证据等级：tool_observed）。
- 改为 `ReduceRepeat<SUM>` 后：用例 0 三输出 `err_fin_max` 全 0.00e+00，且 T2 配置首发通过（`-- T2 x4 --` 后输出 1，含 k0 在飞）（来源平台：310p；证据等级：tool_observed）。
- 该版本之后全量精度电池 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- **机制未完全追到底**：m200 的事件/flag 硬件在跨 launch 时是否真按"type+id"还是仅"id"共享、以及残留令牌究竟与 k1 的哪一个 id 相撞，没有被隔离证实；本卡的因果链止于"Level-2 归约的内部事件对 + 后继 launch = 间歇挂死，去掉内部事件对即消失"。
- 未决项（优先）：复现并追根因到机制层——用最小双 kernel 样例（k0 只做 1 次 Level-2 ReduceSum，k1 只等一个固定事件）在 m200 上定位具体冲突的 flag id 与方向。
- `ReduceRepeat` 在 `--cce-disable-asc-reserved-ubuf` 编译选项下被禁用（头文件里有 `__ASC_USE_RESERVED_UBUF__(3510, ...)` 约束），本工程未使用该选项；该限制在其他编译配置下未验证。
- 未验证场景：A2/A3（DAV_2201）上 Level-2 归约是否也留内部事件对；推断可能不同，未验证。
- 仅适用 `Dp∈{64,128}`：折半分支用 `Dp == 2 * T64` 判定（Dp=64 直接 vcadd、Dp=128 先折半）；更大 Dp 需要按 `off` 循环折半，本卡未覆盖。

## 坏实践

- 在前导 kernel 里逐行调用 Level-2/高层归约 API，却不评估其内部同步对后继 launch 的潜在影响：API 内部"配对正确"不代表可排除跨 launch 的残留风险（本例机制未证实）。
- 只给尾部未配对的 SetFlag 补 wait 不充分：没看 API 内部的展开——事件对的来源在库实现里，不在业务代码里。
- 用"二分配置"下结论"某配置必挂"：间歇性挂死会把时序噪声伪装成配置相关，必须用同一配置多次重复（本例用 4~5 发）再判。

## 误诊

- 曾把挂死归因到 k1 的 dq 段（`OP70_BIS=64` 关掉 dq 段仍挂，才排除）与 k1 的 blockCount=64 写（回退到 validRows 仍挂，才排除）（agent_reported）。
- 其后把根因定为"k0 尾部未配对 SetFlag"，并按此修复；修复后首发仍挂，说明该假设不完整（agent_reported，本卡坏实践已收录）。
