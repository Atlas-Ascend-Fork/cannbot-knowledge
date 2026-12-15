---
type: "Runbook"
title: 310P 行归约 wrapper 出 1e10 级垃圾值
description: 在重度分配的 kernel 里用 ReduceSum<AR>/WholeReduceSum 多 repeat/PairReduceSum 做 [64,128] 行和，实测输出 1e10 级垃圾；只有手写 fold+adjacent 标量树稳定。
tags: [task.debugging, topic.compute.composite, topic.memory]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceSum.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/reduction_compute/ReduceRepeat.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 310P 行归约 wrapper 出 1e10 级垃圾值

## 现象

在 AscendC kernel 里要把一个 `[64,128]` f32 平面按行求平方和（用于 l2 归一化）。因为目标是与 te 的 `y.norm(2,-1)` 逐位对齐，思路是“用同样的归约原语”，于是逐个尝试了高层与低层的行归约 API。结果：

| 尝试 | 实测（同一 dump 的 `norm sum`） |
|---|---|
| `WholeReduceSum<float>(dst[j*2], src[j*128], 128, 1, 1, 1, 8)`（把 128 当一个 repeat） | `max 0.170`、`neq 1.0`（整行错） |
| `WholeReduceSum(dst[j*16], src, 64, 2, 1, 1, 8)`（两个 64 repeat；`dstRepStride=1` 时第二项在 `dst[j*16+1]`，此处读 `dst[j*16+8]` 属错误读法对照） | `max 2.98e-08`、`neq 0.169`（接近，但不是 te，也不稳） |
| 同上但读 `dst[j*16]+dst[j*16+1]`（按紧凑 4B/项的第二项） | 结果随读法漂移；曾读到未使用槽 → NaN |
| `ReduceSum<float>(dst[j*2], src[j*128], tmp, 128)`（高层 per-row） | 合法但只与 per-row `ReduceSum` 自身一致，仍非 te |
| `ReduceSum<float, Pattern::Reduce::AR, true>(normV, P2, shape{64,128}, true)` | `max 0.4316`、`neq 1.0`（垃圾） |
| 同 AR 但换 `Pattern::Reduce::AR,false` + 显式 tmp / stride-2 目的 / 自建 32KB workspace | `max 2.76e10 ~ 3.37e10`（`norm sum max 27651352576.0`） |
| 直接 counter-mask 序列（`SetVectorMask<COUNTER>` + `BlockReduceSum` 两级） | 崩溃/无效 |
| `PairReduceSum<float>(t2, t2, h, 1, 1, 1, 8)`（逐层相邻对折） | 输出灾难：`case7 o MR=0 max=5.65e10`、`fs max=7.98e10` |

即：在这个 kernel 里，**这些 wrapper 全都不给出可信的目的地布局**。最后只有“手写 fold + 相邻对标量树”稳定，且它恰好也是与 te 逐位对齐的那个树。

## 适用场景

- 工程形态：kernel 直调；`[64,128]`（或相近）f32 平面按行归约。
- API 路径：`WholeReduceSum` / `ReduceSum`（含 `Pattern::Reduce::AR`）/ `BlockReduceSum` / `PairReduceSum` / `SetVectorMask<MaskMode::COUNTER>`。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/m200）+ CANN 9.1.0（`ascendc/include/highlevel_api/impl/reduce/reduce_sum/*`）。
- 适用粒度：`operator_family`（本 kernel 高 UB 占用 + 就地折叠语境下这批 API 的可依赖性问题；UB 很空的简单 kernel 未验证）。
- 路线优先级：`banned`（不要把高层行归约 API 当“与 te 同原语、必逐位对齐”的捷径）。
- 不适用/未验证：A2/A3/950 未验证（未验证，推断可迁移，但 3510 的 `reduce_sum_3510_impl.h` 实现不同）；UB 余量充裕、无 Reserved 区冲突的简单 kernel 里 AR 是否可用未验证。

## 判别方法

每次替换只用**一个** dump 判据：核内 `normV`（或等价的目的平面）与 eager 目标比 `neq`/`max`：

- `neq=1.0` 且 `max` 与量级同阶 → 目的地根本没被写对（读到了别的数据）；
- `max` 突然到 1e10 量级 → 写到/读到了错误的 UB 地址（典型是撞 Reserved 区或越界）；
- `neq≈0.17`、`max≈1 ulp` → 布局对了但归约顺序不是 te（这类最容易误判为“成了”）。

本 trace 的 dump 行（verbatim）：

```text
=== WholeReduceSum 把 128 当一个 repeat
.dbg 200 max 0.1700662076473236 mean 0.029399847611784935 neq 1.0
=== 两个 64-repeat
.dbg 200 max 2.9802322387695312e-08 mean 1.192480780787264e-09 neq 0.1691894
=== ReduceSum<AR>
.dbg 200 max 0.4315702021121979 mean 0.048313505947589874 neq 1.0
=== AR + 显式 tmp（重度分配 kernel）
.norm sum max 27651352576.0 mean 10342048768.0 neq 1.0
.norm sum max 33651869696.0 mean 11195508736.0 neq 1.0
=== PairReduceSum 逐层对折
..case7 o: MR=0.000000 max=5.65144453e+10 bad=7680
case7 fs: MR=0.000000 max=7.97949297e+10 bad=3072
```

## 根因

**根因句：这批行归约 wrapper 在 m200 上的「repeat × partial × workspace」目的地布局不受调用方控制（`VREDUCE_PER_REP_OUTPUT` 分槽、临时槽从 UB 余量/Reserved 区分配），在本 kernel 的高占用 UB 布局下会写错位置或读到未使用槽，因此不可依赖。**

机制分解：

1. `WholeReduceSum` 的一个 repeat 最多覆盖 64 个 f32 车道（向量宽度），把 128 元当一个 repeat 传进去时，后半 64 个元素不是“第二段”，而是被当成步长/掩码问题处理——实测整行归约值都错（`max 0.170 vs 期望 1.0` 量级）。
2. 多 repeat 时 `WholeReduceSum` 的输出按元素紧凑 4B/项、每项紧接（见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)）；`VREDUCE_PER_REP_OUTPUT=2` 属两步 `ReduceSum` 的临时缓冲分槽，勿套到 `WholeReduceSum` 的 dst。
3. `Pattern::Reduce::AR` 的内部临时区从调用方给的 `LocalTensor<uint8_t> tmp` 或框架余量里取；本 kernel 的 UB 已排到 ~236KB，临时区与 Reserved 区/其它缓冲重叠，于是目的平面被写成垃圾（1e10 量级）。
4. `PairReduceSum` 的“相邻对折”语义要求源与目的的行内布局严格匹配（源 `[j*64+2b, j*64+2b+1]` → 目的 `[j*64+b]`），在 `dst==src` 就地折叠 + repeat stride 8 的组合下，实测把整平面写坏。

## 解决配方

**不要修 wrapper，改手写树。** 本 trace 最终采用的形态（`fold(128→64)` + 标量 adjacent-pair 树，verbatim；`T64=64`、`K128=128`）：

```cpp
        // crafted anchor + 64 行实测定案：te sum = fold(128→64) 后相邻对折。
        // 先向量 fold，再用标量 f32 严格复刻 adjacent-pair 树，避免 Reduce API
        // 在 m200 上的 counter/临时槽布局差异。K<128 的零填尾列贡献恒为 0。
        for (int32_t j = 0; j < T64; ++j) {
            Add(t2[j * 64], P2[j * K128], P2[j * K128 + 64], 64);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t h = 32; h >= 1; h /= 2) {
            for (int32_t j = 0; j < T64; ++j) {
                for (int32_t b = 0; b < h; ++b) {
                    t2.SetValue(j * 64 + b,
                                t2.GetValue(j * 64 + 2 * b) +
                                t2.GetValue(j * 64 + 2 * b + 1));
                }
            }
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t j = 0; j < T64; ++j) {
            normV.SetValue(j, t2.GetValue(j * 64));
        }
        PipeBarrier<PIPE_ALL>();
```

标量阶段的代价后来用“位掩码向量 Add”消掉（见 performance 轨的 P94 卡片：每层一次稀疏 lane 的向量 `Add`，加法结合序不变，精度 JSON 与标量版逐字节相同）。

若确实要用 `ReduceSum` 高层 API：必须先做“目的平面 dump 对拍”（不是看编译通过），并把目的缓冲显式给足（含 `VREDUCE_PER_REP_OUTPUT` 的分槽），在**该 kernel 的最终 UB 布局**下验证 `neq=0` 再继续。

## 设计决策

- 为什么不再试更多 wrapper 变体：已经覆盖了 `WholeReduceSum`（1/2/multi repeat）、`ReduceSum`（per-row / AR true/false / 显式 tmp / counter-mask）、`PairReduceSum` 三类，失败模式涵盖“写错位置”“读到未使用槽”“量级爆炸”；继续试的边际收益低，而手写树的正确性可以用“与 CPU 树逐位一致”验证。
- 为什么手写树也要“向量 fold + 标量对折”的混合：fold 是 64 宽的规则向量 `Add`（快），后面 63 层是紧邻对折（标量 `SetValue/GetValue` 会慢，但顺序可精确控制）；先保证对，再用位掩码向量化提速。
- 被放弃的方案：`ReduceSum<AR>` 的 vendor 调用形态（`srcInnerPad=false`）——即使照抄 vendor 的调用，目的平面仍被写成垃圾。
- 路线档位：`banned`（对“用高层行归约 API 直接对齐 te”这条路线）。

## 系统信息

- toolchain：CANN 9.1.0；310P 头文件线索按本地 CANN 安装实际（`ascendc/include/highlevel_api/impl/reduce/reduce_sum/`）；`reduce_sum_3510_impl.h` 属 3510 实现，只作跨代对照，不是 310P 线索。
- 文件：`kernel/op29_fused_recurrent_kda.cpp`（`l2normTile`）、会话内临时脚本（未随卡入库，目的平面 dump）、会话内临时脚本（未随卡入库，CPU 树形对照）。
- UB 布局：该 kernel 总占用约 236KB（`P2/t2/stg32/vn/misc` 等），这正是 AR 临时区冲突的背景。

## 完整代码

失败实现的代表形态（verbatim 摘取，用于对照；不要照抄）：

```cpp
        uint32_t normShape[2] = {T64, K128};
        ReduceSum<float, Pattern::Reduce::AR, true>(normV, P2, normShape, true);
        PipeBarrier<PIPE_ALL>();
```

```cpp
        for (int32_t j = 0; j < T64; ++j) {
            WholeReduceSum<float>(t2[j * 4], P2[j * K128], 64, 1, 1, 1, 8);
            WholeReduceSum<float>(t2[j * 4 + 2], P2[j * K128 + 64], 64, 1, 1, 1, 8);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t j = 0; j < T64; ++j) {
            normV.SetValue(j, t2.GetValue(j * 4) + t2.GetValue(j * 4 + 2));
        }
```

```cpp
        for (int32_t j = 0; j < T64; ++j) {
            Add(t2[j * 64], P2[j * K128], P2[j * K128 + 64], 64);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t h = 64; h >= 2; h /= 2) {
            for (int32_t j = 0; j < T64; ++j) {
                PairReduceSum<float>(t2[j * 64], t2[j * 64], h, 1, 1, 1, 8);
            }
            PipeBarrier<PIPE_ALL>();
        }
```

可用形态见上方“解决配方”。

## 验证信号

310P3 / CANN 9.1.0 上，把核内 `normV`（或临时目的平面）dump 出来与 eager 目标比：

- `WholeReduceSum` 把 128 当一个 repeat：`max 0.17007`、`neq 1.0`（来源平台：310p；证据等级：tool_observed）。
- 两个 64-repeat：`max 2.980e-08`、`neq 0.16919`——仍不是目标（来源平台：310p；证据等级：tool_observed）。
- `ReduceSum<AR,true>`：`max 0.43157`、`neq 1.0`（来源平台：310p；证据等级：tool_observed）。
- AR + 显式 tmp / stride 变体：`norm sum max 27651352576.0` 与 `33651869696.0`，`neq 1.0`（1e10 级垃圾）（来源平台：310p；证据等级：tool_observed）。
- `PairReduceSum`：`case7 o MR=0.000000 max=5.651e10 bad=7680`、`fs max=7.979e10 bad=3072`（来源平台：310p；证据等级：tool_observed）。
- 改手写 fold+adjacent 树后：`sum_neq=0.0 / sqrt_neq=0.0`（0/64 差异），全量 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 结论绑定“该 kernel 的高 UB 占用（~236KB）+ 就地折叠”的组合；在 UB 很空的简单 kernel 里 AR/`ReduceSum` 可能可用（未验证）。
- 只在 310P3/CANN 9.1.0 实测；3510（`reduce_sum_3510_impl.h`）实现不同，不能直接套用（未验证，推断可迁移但需重测）。
- 手写标量树在 `T64=64`、`K128=128` 下性能可接受（后来被位掩码向量化）；更大平面（如 `[128,512]`）的标量树代价会显著上升。
- 未决项（优先）：把“wrapper 在该 kernel 布局下具体撞到哪块 UB / 哪个 Reserved 区”定位到地址级（本 trace 只到“量级爆炸 + 换 tmp 位置后变化”的层面）。
- 已收敛：`WholeReduceSum` 多 repeat 为紧凑 4B/项（见 [pb_183](../compilation/pb_183_dav_m200_wholereducemax_dstrepstride_unit_is_a_p.md)）；`VREDUCE_PER_REP_OUTPUT=2` 属两步 `ReduceSum` 的临时缓冲分槽，与 `WholeReduceSum` dst 无关。

## 坏实践

- 认为“用和 te 同一个 API 就会逐位一致”：同 API 不等于同布局，`neq=0.169` 的那次就是“布局对但顺序不对”的假成功。
- 在 kernel 已经占满 UB 的情况下给 `ReduceSum` 只留 16KB 临时区：实测越界（`explicit-temporary pattern overran the 16 KB buffer`），换 32KB 仍被写成垃圾。
- 读到 NaN 就以为是 kernel 算错：本 trace 的 NaN 来自读未使用 partial 槽。
- 用 `PairReduceSum` 就地折叠（dst==src）追求“零额外缓冲”：直接把平面写坏，输出 1e10 级。

## 误诊

- 曾认为 `WholeReduceSum` 的两次 64-repeat 版本“已经可用”（因为它与 per-row `ReduceSum` 结果相同，`neq` 只有 0.169、`max` 1 ulp）（agent_reported）；两者一致只说明它们共享同一条硬件归约路径，并不代表与 te 一致。
