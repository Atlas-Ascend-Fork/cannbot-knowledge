---
type: Optimization
title: 'P163: Attention 分阶段 Launch 的 Cube/AIV 分工（QK/PV 上 Cube、softmax 留 AIV、stream 顺序同步）'
description: CV 融合 attention 若用 CrossCore flag 做单核内 AIC/AIV 流水，flag credit 会跨 launch 残留，同进程多次调用出现错乱；把 QK^T/PV 与 softmax 拆成 4 个独立 entry 顺序 launch，QK/PV 走 Cube Mmad、softmax 留 AIV、阶段间只靠同 stream 顺序同步，可获得稳定的 CV 分工。
tags:
- task.optimization
- topic.attention
- topic.programming_model.execution_unit.cube
- topic.programming_model.execution_unit.vector
- topic.implementation.pipeline
status: stable
sources:
- resource: https://gitcode.com/sijiaali/cannbot-knowledge/merge_requests/2
  role: evidence
created_at: '2026-11-05T00:00:00Z'
updated_at: '2026-11-26T01:48:34Z'
platforms:
- a2
---

# P163: Attention 分阶段 Launch 的 Cube/AIV 分工（QK/PV 上 Cube、softmax 留 AIV、stream 顺序同步）

> 证据来源：内部归档的全量 50-case、同设备背对背 A/B（staged vs fused）；本仓不附带该归档，复现前需补齐。卡片文本来源见 sources。

## 核心思想

QK/PV 上 Cube 的判定与配方见 P120；CrossCore flag + PRE_LAUNCH 的单核融合流水
见 P121。本卡只处理第三种情况：**flag 流水在该平台/形态上跨 launch 不可靠时，
如何用分阶段 launch 保住 Cube/AIV 分工**——Cube mmad 的选型与分形搬运不再展开。

改成**按阶段独立 launch**：

1. `qk`（AIC）：`S = Q @ K^T`，Cube Mmad，FIX 输出 fp32 到 workspace；
2. `soft`（AIV）：整行 softmax（scale/bias/pse/mask/sink），P 按输入 dtype 量化；
3. `pv`（AIC）：`O = P @ V`，L0C fp32 累加，FIX 直接按用户 layout 写回；
4. `out`（AIV）：必要的输出后处理（cast / 布局重排）。

阶段之间**不使用任何跨核硬件信号**，同 stream 的顺序即同步。代价是 S/P 要过一趟
GM workspace，收益是去掉跨核 flag 的竞态与空转，并让 QK/PV 拿到 Cube 吞吐。

## 适用场景

- CV 融合 attention，M 不太小（prefill / 中等 q_len），QK/PV 的 MAC 量足以让
  Cube 的 launch 与 workspace 开销回本。
- 需要多 dtype（fp16/bf16/fp32）与多 layout（BSH/SBH/BSND/BNSD）的通用实现：
  Cube Mmad 的 `Nd2Nz` 可以直接按用户 layout 的行步长读，省掉 wrapper 里的
  ATen transpose。
- **优先判断能否用 P121**：如果 CrossCore flag 流水稳定、且 S/P 不需要落 GM，
  P121 的融合流水上限更高；本卡是 flag 不可靠/难以保证跨 launch 一致性时的
  结构化退路。
- 不适用：小 M decode（Cube ring 与多 launch 固定开销压倒计算量，走 P162 的
  纯 AIV 路径）；kv 极大且 S 物化流量已经超过 HBM 带宽预算（staged 的结构性
  下限）。

## 验证证据（实测）

全量 case、同设备背对背、task-time 口径：

| 算子 | 场景 | 全量 case | 设备时长 | geomean（vs PyTorch） |
|---|---|---|---|---|
| 54_OptimizedFlashAttention | BNSD FA + RoPE/ALiBi/PSE/Sink | 50/50（49/50 有效） | fused 9510 → staged 1847 us（**5.15×**）；最终版 1589 us | 0.115 → 0.933 |

- 相对原始融合实现：9510 → 1589 us = 6.0×；精度 50/50 global MERE。
- staged 基线与融合基线是同一会话的全量测量；最终版是在 staged 上继续做
  softmax 列块 256 与 mask 跳过后的读数。

## 代码骨架

```cpp
// === entry 1：qk（AIC）===
extern "C" __global__ __aicore__ void fa_qk(...) {
    KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIC_ONLY);
    // Mmad: bm×bn×ks（如 64×128×64）
    // Nd2Nz srcDValue = 用户 layout 行步长（BSH/SBH/BSND/BNSD 零 ATen 转换）
    // FIX fp32 → wsS
}

// === entry 2：soft（AIV）===
extern "C" __global__ __aicore__ void fa_soft(...) {
    // 整行 softmax：scale×S + bias/pse + mask（fp32 lowest）
    // sink 作为额外一列参与 softmax
    // P = CAST_ROUND(e/l) → wsP（bf16 用 hi/lo 双平面时两个平面都要写）
}

// === entry 3：pv（AIC）===
extern "C" __global__ __aicore__ void fa_pv(...) {
    // Mmad: O = P @ V，L0C fp32 累加
    // FIX F322F16/F322BF16 直接 strided 写回原 layout（零后处理 transpose）
}

// === entry 4：out（AIV）===
extern "C" __global__ __aicore__ void fa_out(...) { /* cast / 布局重排 */ }

// === host：同一 stream 顺序 launch，不插任何跨核 flag ===
EXEC_KERNEL_CMD(fa_qk,   aic, ...);
EXEC_KERNEL_CMD(fa_soft, aiv, ...);
EXEC_KERNEL_CMD(fa_pv,   aic, ...);
EXEC_KERNEL_CMD(fa_out,  aiv, ...);
```

## 关键修改点

1. **拆成 4 个 entry**：`qk`（AIC）、`soft`（AIV）、`pv`（AIC）、`out`（AIV）。
   每个 entry 一个翻译单元/一个 binary；多 MIX entry 塞进一个 binary 会触发
   注册失败（107000），必须拆库。
2. **QK 直读用户 layout**：`Nd2Nz` 的 `srcDValue` 用输入的行步长，BSH/SBH/BSND/BNSD
   零 ATen 转换；tile 取 `bm×bn×ks`（如 64×128×64），FIX 输出 fp32。
3. **softmax 整行物化**：`scale×S + bias/pse`，mask 用 fp32 lowest，sink 作为
   额外一列参与 softmax；P 按 golden 的量化点 cast（fp16 用 `CAST_ROUND`）。
4. **PV 直接 strided 写回**：L0C fp32 累加，FIX 用 strided 写回原 layout，
   省掉后处理 transpose。
5. **阶段边界用 workspace**：`wsS`（fp32/bf16）、`wsP`（按 dtype）、`wsO`。
   同一 stream 顺序执行，不插跨核 flag。
6. **launch 数固定**：4 段/次调用；用 host 侧规划好的 bm/bn/ks 与 blockDim，
   避免每个 shape 重新推导 tiling。

## 常见陷阱

- ❌ **融合版的跨 launch flag credit 残留**：同一个进程里第二次调用开始错乱，
  且单次调用可能完全正常。定位时先看"多次连续调用是否确定性"，不要先怀疑数值。
- ❌ **S 物化的流量下限**：kv 很大时，S 与 P 各过一趟 GM，单次调用可达数百 MB；
  这是 staged 结构的硬上限，不是调参能解决的。
- ❌ **UB 临界超限**：把 buffer 压到 ~195KB 时会出现间歇性 MPU 违规/写丢失，
  表现为"某些 case 偶发失败、重跑又过"。UB 预算收到 ~150KB 后消失。
- ❌ **跨引擎 WAR**：MTE3 写 P 后立刻用 MTE2 读回、或 V 写与 MTE3 读共享 buffer，
  必须插 `V_MTE3` / `PIPE_ALL`，不能只靠 V 内部顺序。
- ❌ **mask 语义**：全 masked 行的 max 是 fp32 lowest（-3.4028e38），不是 -1e38；
  差一点就会在近零输出上出现结构性 MERE 超限。mask 的 dtype/cast 细节见 P118、
  精度舍入见 A5/A8。

## 与相邻策略的关系

- **P120（FA 向量点积 → Cube mmad）**：区别——P120 选计算单元（QK/PV 上 Cube），
  本卡选同步与分阶段结构。关联——本卡复用 P120 的 Nd2Nz 直读、分形搬运与精度链。
- **P121（FA SplitFuse CV 流水）**：区别——P121 用 CrossCore flag + PRE_LAUNCH
  做单核内流水，上限更高但 flag credit 跨 launch 有残留风险；本卡用 4 段独立
  launch + stream 顺序，放弃跨核重叠换确定性。关联——先判定 P121 是否稳定，
  不可用再选本卡；两者是同一问题的两种解。
- **P29（AIC-AIV CrossCore Sync）**：区别——P29 是跨核同步的机制本身；本卡明确
  不使用 CrossCore flag。关联——若选 P121 路线，需要 P29 的握手协议。
- **P145（多 launch 纯 AIV 流水）**：区别——P145 用多 launch 解决同 launch
  GM 写后读的可见性，阶段全是 AIV；本卡把它扩展到 AIC/AIV 混合阶段。关联——
  同一"stream 顺序即 barrier"原则。
- **P143（attention host launch 合并）**：区别——P143 关注 host 侧 launch 合并与
  tiling 缓存；本卡关注阶段划分与同步方式。关联——本卡固定 4 段 launch 后，
  host 侧的 tiling/workspace 可按 P143 缓存。

## 代码搜索关键词

```bash
# 检测融合/跨核 flag 形态（本卡适用信号）
grep -nE "CrossCoreSetFlag|CrossCoreWaitFlag|PRE_LAUNCH|SplitFuse" op_kernel/*.cpp op_kernel/*.h
# 检测是否为单 kernel 全融合（未分阶段）
grep -nE "for.*kv|exp|ReduceSum|Mmad|Matmul" op_kernel/*.cpp | head
# 检测是否已分阶段 launch（已分则不适用）
grep -nE "aclrtlaunch_.*(qk|soft|pv|out)|EXEC_KERNEL_CMD" op_host/*.cpp
```
