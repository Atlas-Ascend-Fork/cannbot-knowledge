---
type: "Runbook"
title: "MatmulImpl 关 UB 复用需要 4×transLength 工作区"
description: "enableUBReuse=false 的 SetWorkspace 断言要求 ≥4×transLength；310P 上 transLength 可达 397312B，远超 UB，动态放大工作区反而加剧损坏。"
tags: [task.debugging, topic.implementation.api_layer.high_level_api, topic.memory, topic.implementation.synchronization]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# MatmulImpl 关 UB 复用需要 4×transLength 工作区

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，MatmulImpl GM-C 路径偶发丢失单个 64×64 C tile。阅读 CANN 头文件后 agent 形成了一个结构性假设：默认 `enableUBReuse=true` 时 C tile 暂存与 ND2NZ 操作数暂存复用同一块 UB，仅靠 per-C-tile 的 `MTE3_MTE2` 事件保护；把 `enableUBReuse` 关掉就能把两者分开。

于是实现了 A2：

```cpp
__aicore__ constexpr MatmulConfig MakeNoUbReuseCfg()
{
    MatmulConfig c = GetNormalConfig();
    c.enableUBReuse = false;
    return c;
}
constexpr MatmulConfig OL_MM_CFG = MakeNoUbReuseCfg();
```

并按 `transLength` 动态放大 workspace（`4*transLength` 与 C 暂存区取大，再 +4KB 对齐）。构建产物 hash 从 `0c241012…` 变为 `8bd8e0a3…`，说明 config 确实进入了代码。4-case sanity 4/4 PASS，但固定权重 diag_race 反而更糟：

```
=== diag11 ===
run 2 FINAL DIFFERS
run 6 FINAL DIFFERS
run 8 FINAL DIFFERS
corruption events: 3 / 9 runs
=== diag38 ===
run 2 FINAL DIFFERS
run 3 FINAL DIFFERS
corruption events: 2 / 4 runs
```

即 9 次跑出 3 次损坏（此前约 3/35），且损坏区域更大（ndiff 96k、92k，而此前 ~4k）。

后续 A3 给 tiling 加打印，才看到这个 linear 的 `transLength=397312`（约 388KB）。而 CANN 的 `matmul_local_workspace.h` 明确规定：`enableUBReuse=false` 时 `SetWorkspace` 断言 `localBuffer.GetSize() >= 4*transLength`（reuse 开时是 2×）。`4*397312 ≈ 1.59MB`，远超 310P 的 UB 容量；这个“动态放大”的 workspace 根本不可能合法满足，于是 A2 的恶化是预期内的——它不是“UB reuse 理论被证伪”，而是“工作区契约被违反”。

## 适用场景

- 工程形态：kernel 直调 + MatmulImpl（高阶 API）+ `SetLocalWorkspace`。
- API 路径：`MatmulConfig::enableUBReuse`、`MatmulImpl::SetLocalWorkspace`、`matmul_local_workspace.h::SetWorkspace`、`TCubeTiling::transLength`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（所有用 MatmulImpl 且手动管理 workspace 的 310P 算子）。
- 路线优先级：`banned`（在 310P 上通过动态放大 workspace 来关 UB 复用、以此修 C tile 竞态）。
- 明确不适用/未验证：C 不在 UB 的路径（如 C-in-GM C 不在 UB）不需要这块 ND2NZ/C 暂存，结论不适用；其它平台 UB 更大时可能可行。

## 根因

`SetWorkspace` 的约束（trace 中读到的源码）：

```cpp
int32_t totalTransLen = 0;
if constexpr (A_TYPE::format == CubeFormat::ND || B_TYPE::format == CubeFormat::ND ||
              !PhyPosIsUB(C_TYPE::pos)) {
    if constexpr (ToMatmulConfig(MM_CFG).enableUBReuse) {
        totalTransLen = MATMUL_MODULE(MatmulShapeTiling)->GetTiling().GetTransLength() *
                        ENABLE_TRANS_COEFF;
    } else {
        totalTransLen = MATMUL_MODULE(MatmulShapeTiling)->GetTiling().GetTransLength() *
                        UNABLE_TRANS_COEFF;
    }
}
...
ASSERT(localBuffer.GetSize() >= (totalTransLen > biasLen ? totalTransLen : biasLen));
```

以及 `matmul_local_workspace.h` 里的偏移使用：

```cpp
return localWorkspace_[MATMUL_MODULE(MatmulShapeTiling)->GetTiling().GetTransLength()];
...
return localWorkspace_[...GetTransLength() * ENVEC_UBUNREUSE_COEFF + offset];
```

`transLength` 随 tiling 形状变化（本 trace 见过 135168 / 331776 / 397312），在 310P 上完全可能达到数百 KB。`4*transLength` 超出 UB 后，A2 的“更大 workspace”无法成立；如果 `InitBuffer`/断言在 release 构建中被裁掉或截断，API 仍会按 `transLength` 的偏移读写，越界就是必然。

## 尝试实现

```cpp
// op_kernel/outlook_attention.cpp（A2，已回退）
// Matmul config: DISABLE UB reuse.  With the default (enableUBReuse=true) the
// C-tile staging aliases the ND2NZ operand staging and is protected only by a
// per-C-tile MTE3_MTE2 event inside IterateAll; diag_race measured exactly one
// 64x64 C tile corrupted run-to-run (ol_linear), i.e. that handshake early-fires
// on this platform.  With reuse off the API places the C staging at
// 2*transLength and the operand staging at 3*transLength (disjoint), so no
// cross-tile WAR exists at all.
__aicore__ constexpr MatmulConfig MakeNoUbReuseCfg()
{
    MatmulConfig c = GetNormalConfig();
    c.enableUBReuse = false;
    return c;
}
constexpr MatmulConfig OL_MM_CFG = MakeNoUbReuseCfg();

// Workspace bytes required when UB reuse is disabled: SetWorkspace() asserts
// >= 4*transLength, and the C staging lives at [2*transLength, +baseM*baseN*f32).
__aicore__ inline uint32_t OlMatmulWsBytes(const TCubeTiling &t)
{
    const uint32_t trans4 = static_cast<uint32_t>(t.transLength) * 4u;
    const uint32_t co2 = static_cast<uint32_t>(t.transLength) * 2u +
                         static_cast<uint32_t>(t.baseM) * static_cast<uint32_t>(t.baseN) * 4u;
    uint32_t bytes = (trans4 > co2 ? trans4 : co2) + 4096u;
    return (bytes + 1023u) / 1024u * 1024u;
}

// Init 内：
pipe_->InitBuffer(bTiling_, 256);
FetchTiling(bTiling_, tiling, &cubeTiling_);
pipe_->InitBuffer(bWs_, OlMatmulWsBytes(cubeTiling_));   // ← 可能 ~1.6MB
mm_.SetSubBlockIdx(0);
mm_.Init(&cubeTiling_, pipe_);
mm_.SetLocalWorkspace(bWs_.Get<uint8_t>());
```

## 预防

- 用 MatmulImpl 前先打印实际 `transLength`，并核对 workspace 是否满足 `max(2×/4×transLength, baseN×sizeof(bias))`。
- 在 310P 上不要通过“关 UB 复用 + 放大 workspace”来修 C 通路竞态；优先换 C 的数据通路（C-in-GM）。
- 把 `ASCENDC_ASSERT` 在 release 下可能被裁掉这件事当成风险：断言不报错不代表 workspace 够。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上的 A2 构建与 A3 tiling 打印：config 生效（二进制变化），4-case sanity 通过，但固定权重自一致损坏率升高；随后打印出 transLength。

- A2 构建产物 hash 为 `8bd8e0a3be2deffeb1c459a1954773f784ba6174c29dc017ba6bc95a151597db`，与 A1/C2 的 `0c241012…` 不同，证明 `enableUBReuse=false` 配置进入了代码（来源平台：310p；证据等级：artifact_verified）。
- A2 的 diag_race：case11 `corruption events: 3 / 9 runs`、case38 `2 / 4 runs`，比修前（约 3/35）更差且区域更大（来源平台：310p；证据等级：tool_observed）。
- 同一 linear 的 tiling 打印 `transLen=397312`，4× 即约 1.59MB（来源平台：310p；证据等级：tool_observed）。
- 对比：A2 的 4-case sanity 仍是 `SUMMARY 4/4 PASS`，说明“精度快检通过”不能证明这条通路正确（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 上验证；其它平台 UB 更大或 transLength 更小时，关 UB 复用可能可行。
- 本卡不证明“默认 UB 复用就是 C tile 损坏的根因”；恰恰相反，关掉它没有修复，真正修复是换 C-in-GM 通路。
- 未决项（优先）：确认 A2 中 `InitBuffer(bWs_, ~1.6MB)` 在 310P 上的实际行为（断言/截断/失败），以及 `ENABLE_TRANS_COEFF`/`UNABLE_TRANS_COEFF` 的精确值（源码中未展开，2×/4× 来自偏移使用与契约推断）。

## 坏实践

- 把“4-case sanity 4/4 PASS”当成 A2 有效的证据；真正的损坏是 sporadic 的，必须用固定权重重复跑。
- 不打印 `transLength` 就按经验值（32KB）分配 workspace；本 trace 的 tiling 会给出 13 万–40 万字节。
- 在 `ASCENDC_ASSERT` 可能被裁掉的 release 构建里依赖断言兜底。
