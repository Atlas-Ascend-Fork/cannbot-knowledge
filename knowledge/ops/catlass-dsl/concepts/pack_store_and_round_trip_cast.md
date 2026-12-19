---
type: Concept
title: "PACK Store 与设备侧舍入"
description: "用 StoreDist.DIST_PACK_B32 直接落窄化结果，并在设备侧完成 scale 与 f32->f16/bf16 舍入，避免 host cast 改变舍入语义。"
tags: [task.implementation, topic.precision, topic.data_movement.data_copy]
status: stable
sources:
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/examples/python/tla_dsl/dsl_tutorials/vector_simd_ops/store_pack.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py
created_at: '2026-09-23T07:00:00Z'
updated_at: '2026-09-23T07:00:00Z'
platforms: ['950']
verified:
- {by: "human:maintainer", at: '2026-09-23T07:00:00Z'}
---
# PACK Store 与设备侧舍入


## 接口与概念

`NormalStoreParams(store_dist=StoreDist.DIST_PACK_B32)` 是一种紧凑向量 store：源寄存器保持它的
输入 dtype，由 PACK 模式本身完成压缩，`DIST_PACK_B32` 取每个 `i32` lane 的低 16 位
（`DIST_PACK_B16` 取每个 `i16` lane 的低 8 位）。[^params][^example]

这正好匹配“f32 累加器 → 窄 dtype 输出”的落盘：先在寄存器里把 FP32 窄化成 FP16/BF16，再用
`DIST_PACK_B32` 直接把窄结果写进 UB，不需要额外的 deinterleave 或第二次搬运。

窄化本身由 `tla.cast` 的三个参数决定：`reg_slot`、`sat_mode`、`round_mode`。[^params]

| 参数 | 取值 | 含义 |
| --- | --- | --- |
| `reg_slot` | `ZERO` / `ONE` | 2x 宽度 cast（f32→f16、i32↬i16）落在 AVE 的 even/odd part |
| `sat_mode` | `SAT` / `NOSAT` | 溢出时饱和还是环绕；f32→bf16 必须显式给出（`UNKNOWN` 是编译期错误） |
| `round_mode` | `CAST_RINT`（默认）/ `CAST_ROUND` / `CAST_FLOOR` / `CAST_CEIL` / `CAST_TRUNC` / `CAST_ODD` / `CAST_HYBRID` | 就近舍入平局取偶（RINT，与 GEMM 一致）或平局远离零（ROUND）等；省略时为 `CAST_NONE`，f32→f16/bf16 解析为 `CAST_RINT` |

`round_mode` 省略时的默认行为（950DT 实测 267 个含平局值与 torch RNE 逐位一致）：
f32→bf16/f16 就近取偶，与矩阵乘路径一致——**不需要手工仿真 ties-to-even**。
需要显式平局远离零时才写 `CAST_ROUND`。

## 用法

低精度输出的舍入是设备侧语义，必须由设备侧完成：

```python
pack_store = tla.params.NormalStoreParams(
    store_dist=tla.params.StoreDist.DIST_PACK_B32
)
cast_zero = tla.params.CastParams(
    reg_slot=tla.params.RegSlot.ZERO,
    sat_mode=tla.params.SatMode.SAT,
    round_mode=tla.params.RoundMode.CAST_ROUND,
)

# 设备侧先乘 scale（若该输出需要），再窄化，最后 PACK store
val = tla.mul(src.load(), softmax_scale, mask=f32m)
dst.store(val.to(io_dtype, cast_zero, mask=f32m), pack_store, mask=io_all_mask)
```

把 FP32 中间量读回 host、用 Torch 做 `tensor.to(torch.float16)` 再写回，会改变舍入（Torch 与
`CAST_ROUND` 的舍入/饱和行为不同），而且引入 host 计算路径。[^params][^api]

## 代码模式

```text
L0C/UB(FP32) -> (可选 *scale) -> .to(io_dtype, CastParams) -> NormalStoreParams(DIST_PACK_B32) -> UB
```

`DIST_PACK_B32` 要求源寄存器保留输入 dtype，PACK 只做压缩不做数值转换，所以窄化必须显式写在
store 之前。[^example] 2x 宽度窄化一次只填一个 `reg_slot`，但“完整一行”需要几个 slot
取决于逻辑行宽、单 slot 的有效 lane 数和目标 dtype，不能把“2x 宽度 = 两个 slot”当成
通用规则；先按实际 API 的 lane 布局计算，再用标量/小向量验证。如何合成完整行属于布局/
去交织问题，见
[BSAG zN Cast Passthrough](../guides/operator_playbooks/sparse_attention/block_sparse_attention_grad/block_sparse_attention_grad.md)。

## 约束

- `DIST_PACK_B32` 只压缩，不转换；源寄存器必须是窄化后的结果，不能是 FP32。
- 低精度舍入必须用设备侧 `tla.cast` 的 `round_mode`/`sat_mode` 表达，不能依赖 host 侧 cast。
- `reg_slot` 的取值取决于 cast 宽度：2x 宽度只用 `ZERO`/`ONE`。
- PACK store 的 mask 用目标 dtype 的 all mask，数值 mask 单独传给窄化；两者不要混用。
- 落盘后若还要被 Cube 当操作数读取，必须重新确认 buffer 的写者/读者同步。

## 失败表现

- 输出出现 65504 之类的饱和值：`sat_mode` 与预期不符，或 host 侧 cast 把大 FP32 值按不同规则
  处理后再写回。
- 数值系统性偏移一个舍入单位：host 与设备侧舍入规则不一致，或漏乘/重复乘 `scale`。
- 输出高低 16 位互换或只写入一半：`reg_slot` 用错，或 PACK 的源不是窄化结果。
- 只有部分 lane 正确：PACK 的 mask 与窄化 mask 用了同一个变量。

## 验证方法

用一个含正负、接近上界、以及无法被 FP16/BF16 精确表示的值的小向量，对比设备侧窄化与 host
cast 的结果差异，确认舍入方向；再把同一逻辑接到真实算子的输出回写路径上，逐 lane 比较。

[^params]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py> 固定提交 `params.py` 中的 `StoreDist`、`NormalStoreParams`、`CastParams`、`RegSlot`、`SatMode` 与 `RoundMode` 定义。
[^example]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/examples/python/tla_dsl/dsl_tutorials/vector_simd_ops/store_pack.py> `dsl_tutorials/vector_simd_ops/store_pack.py` 中 `DIST_PACK_B32` 的压缩语义与用法。
[^api]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py> 固定提交 `core_api.py` 中的向量 store 与 cast 前端接口。
