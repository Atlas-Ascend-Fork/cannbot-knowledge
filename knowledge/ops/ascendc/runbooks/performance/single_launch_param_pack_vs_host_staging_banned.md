---
type: "Runbook"
title: 单 launch 参数打包劣于 host pad 已放弃
description: 用一个 kernel 打包六个参数（cast+零填充）替代六条 host staging 链，连续四种失败签名（同 dtype 空转换全零、非对齐写出全零、尾行残留、细小向量 Pad 读错），最终 matrix-only 版虽通过但耗时不合格。
tags: [task.debugging, topic.data_movement.data_copy, topic.compilation]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopyPad_UBToGM.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/sync_control/intra_core_sync/SetFlag_WaitFlag_ISASI.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 单 launch 参数打包劣于 host pad 已放弃

## 现象

310P 上某个门控算子的 host 每次前向要做六次参数 staging：`w1`（f16）、`b1`（f32）、两个门权重 `wh/ww`（f16）、`gamma/beta`（f32），每次都是 cast + 零填充（把 `[mip,C]` 补到 `[Mp,Cp]`、把长度 `mip` 的向量补到 `Mp`）。在 case11 这种形状上，raw profile 显示这些零填充与 cast 是除 GEMM 之外的主要固定成本之一（六组 `Fill/MemSet/PadV3`）。

想法是把它们合并成一次 raw launch：新增 `op80_pack_params_310p`，一个 kernel 里读六个源、写六个对齐目标。它不做任何数学、不缓存任何值。

实现后连续四种失败签名，逐轮记录：

1. 首次构建后精度立刻失败（`case 0` `4.2817e-01`，`case 44` `4.7788e-01`）。dump 出来的打包结果 `pack_w1` **全零**——同 dtype 分支的 `convert_pack` 是空函数，而写出读的是一个从未被写过的零 staging。
2. 改成同 dtype 也显式 UB 物化后：仍全零。指向"非 32B 对齐的 `CopyOut`（带 Pad）"路径。
3. 改成"每行先在 UB 内生成完整 padded 行，再用严格 32B 对齐的普通 `DataCopy` 写出"：仍失败。逐元素看非零位置，发现**只有最后一行非零**——指纹指向"后续 `Duplicate` 覆盖了前一次尚未被 MTE3 读完的 UB staging"。
4. 每行末尾补 `MTE3_V` 对（与已有的 `MTE3_MTE2` 一起）：仍失败（`case 0` `5.5561e-01`）。继续把矩阵源改为一次性按对齐块读入 + `Gather` 成对齐行：通过 4/4，但该 kernel 自身耗时与它要替代的六条 host 链同量级，被判不合格；最后收窄到"只打包三个矩阵，细小向量继续走 host pad"，仍然不值。

最终放弃该路线，继续用 host 侧的 `toF16` + `pad_nd`。

## 适用场景

- 工程形态：kernel 直调；host staging（cast / 零填充）与 raw launch 的取舍。
- API 路径：`DataCopy` / `DataCopyPad`（`CopyOut` 带 Pad）、`Duplicate`、`Cast`、`Gather`，以及"按行拼装 padded 行"的写法。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：operator_family（小参数张量的 staging 合并）。
- 路线优先级：**banned**——在本算子这类"六组小张量、目标布局为对齐块"的场景，用 kernel 打包替代 host cast+pad 不划算。
- 明确不适用 / 未验证：大张量（例如整幅激活）的 cast 放在 kernel 内通常是必要的（host 侧 cast 会引入额外 GM 往返），本卡不否定那种用法。

## 尝试（attempt）

核心是一个通用的"读源 → 转 dtype → 写 padded 目标"kernel，节选：

```cpp
constexpr int32_t PACK_CHUNK = 4096;
constexpr event_t EV_MTE2_V = static_cast<event_t>(0);
constexpr event_t EV_V_MTE3 = static_cast<event_t>(2);
constexpr event_t EV_MTE3_V = static_cast<event_t>(3);
constexpr event_t EV_MTE3_MTE2 = static_cast<event_t>(5);

__aicore__ inline void convert_pack(LocalTensor<half> dst, LocalTensor<half> src,
                                    int32_t count) {}
__aicore__ inline void convert_pack(LocalTensor<float> dst, LocalTensor<float> src,
                                    int32_t count) {}
__aicore__ inline void convert_pack(LocalTensor<half> dst, LocalTensor<float> src,
                                    int32_t count) {
    Cast<half, float>(dst, src, RoundMode::CAST_NONE, count);
}
__aicore__ inline void convert_pack(LocalTensor<float> dst, LocalTensor<half> src,
                                    int32_t count) {
    Cast<float, half>(dst, src, RoundMode::CAST_NONE, count);
}
```

```cpp
template <typename T>
__aicore__ inline void zero_pack_gm(GlobalTensor<T>& dst, int32_t count,
                                    LocalTensor<T>& staging) {
    for (int32_t off = 0; off < count; off += PACK_CHUNK) {
        const int32_t n = (count - off < PACK_CHUNK) ? count - off : PACK_CHUNK;
        Duplicate(staging, static_cast<T>(0), n);
        SetFlag<HardEvent::V_MTE3>(EV_V_MTE3);
        WaitFlag<HardEvent::V_MTE3>(EV_V_MTE3);
        DataCopy(dst[off], staging,
                 DataCopyParams(1, static_cast<uint16_t>(n * sizeof(T) / 32), 0, 0));
        SetFlag<HardEvent::MTE3_V>(EV_MTE3_V);
        WaitFlag<HardEvent::MTE3_V>(EV_MTE3_V);
    }
}
```

host 侧在 `!bf16 && C <= 512 && mip <= 32 && C*mip <= 4096` 时改走这个 launch，否则保留原 `pad_nd(toF32(...))` / `pad_nd(toF16(...))` 链。

## 观测（observation）

- 同 dtype 分支为空的 `convert_pack`：打包结果全零，`case 0` `4.2817e-01`、`case 44` `4.7788e-01`（来源平台：310p；证据等级：tool_observed）。
- 显式物化后：仍全零（来源平台：310p；证据等级：tool_observed）。
- 改为对齐行写出后：非零只出现在最后一行（`np.count_nonzero` 指纹）（来源平台：310p；证据等级：tool_observed）。
- 补 `MTE3_V` 对后：`case 0` `5.5561e-01`，仍失败（来源平台：310p；证据等级：tool_observed）。
- 改为整块读入 + `Gather` 成对齐行：4/4 通过，但 kernel 耗时与六条 host 链同量级，agent 判定"不合格"（来源平台：310p；证据等级：tool_observed）。
- 最终放弃该路线，host staging 保持原样，全量 50 例主精度 50/50（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 判负：在本算子的参数规模下，"一次 launch 代替六条 host 链"没有净收益；小张量的 kernel 化会被每行的 event 对与 GM 写固定开销吃掉。
- 反例边界：如果参数大到一次齐块写、无需逐行拼装，kernel 化可能是划算的（本卡未验证）。
- 三类较有把握的陷阱 + 一个仅确认现象、成因未定的"尾行残留"仍可作为一般性知识：同 dtype 转换函数不能是空实现、非对齐 `CopyOut` 带 Pad 不可靠、细小（16B 级）向量的 Pad 读会错值；另有一个"尾行残留"（UB staging 复用时 MTE3 未读完会被覆盖）只确认了现象、成因未定。
- 未决项（优先）："尾行残留"——UB staging 复用时 MTE3 未读完会被覆盖——目前只确认现象、成因未定（补 `MTE3_V` 后仍错，说明还有第二种成因，可能是逐行 `DataCopy` 的目标地址与源 staging 的交叉），未继续拆；若要重启该路线，应先写"只打包一个矩阵"的最小探针，逐行确认读数。

## 预防

- 任何"用 kernel 替代 host staging"的提案，先估一个上限：目标总字节数 / 单核带宽 + 每行的 event 对数 × 固定开销，与本算子的 host staging 实测时间对比；不划算就不要开工（本例在开工前已有 profile 显示六组 pad 是固定成本，但没算"逐行写"的 event 成本）。
- staged 小张量打包先把"同 dtype 分支"的语义写实（用 `Adds(+0)` 物化），不要留空实现占位。

## 验证信号

来源：以深 K 投影优化为基座、再合入 pool/output 优化的那个反向合并变体，对目标单例 host 固定成本的攻击；候选在独立的 `pack2_check`/`pack3_check` 目录里验证。

- 四轮失败签名与最终放弃的判定见上（每轮均有对应精度输出）（来源平台：310p；证据等级：tool_observed）。
- 放弃后主精度维持 50/50、辅助 mixed 48/50（来源平台：310p；证据等级：tool_observed）。

## 坏实践

- 先写"通用打包器"，再在它上面连打四个补丁（空转换 → 对齐写 → MTE3_V → Gather）：每轮只解决一个症状，累计四轮才得到"通过但没用"的结果；正确顺序是先做单参数最小探针确认"kernel 内 cast + 零填充"这条路本身成立。
- 把"host 侧零填充是固定成本"直接等同于"kernel 化一定更快"：小张量的逐行写出固定开销更大。
