---
title: split 输入零拷贝：kernel 内按偏移取数，dtype 直传省掉前置拷贝与全量 cast
summary: wrapper 侧对 chunk 出的每一半各做 narrow 加 contiguous，会把整份输入复制一遍再进 kernel，[4096,8192] fp32 实测多出 134MB NPU 拷贝；多 dtype 算子在 wrapper 全量升 cast 到 fp32 同样放大 HBM 流量。改为传一份连续输入、kernel 内按偏移取数，DMA 按原 dtype 直传、UB 内 Cast 升 fp32 计算后 Cast 回原 dtype。
use_when:
  - forward 里能读到 a, b = x.chunk(2, dim) 之后各自 .contiguous() 或 .to(fp32)
  - kernel 还没开始跑，NPU 侧已经多出两份与输入等大的拷贝或 cast 写
  - 低精度 case 占大头、算术强度低于 1 FLOP/byte，带宽接近 HBM 上限
  - fp16 输入在核内升 fp32 计算后，沿用 fp32 的 tile 大小报 UB 溢出
platforms: [950, a2]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/data-movement, symptom/perf-regression, mechanism/bandwidth-bound, technique/ab-compare, api/DataCopy, api/CAST_RINT, api/CAST_ROUND]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_255_zero_copy_strided_split_input_access.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x3.md
---

# split 输入零拷贝：kernel 内按偏移取数，dtype 直传省掉前置拷贝与全量 cast

## 适用条件

- 识别形态：forward 里 `a, b = chunk/split/narrow(x, 2, dim)` 之后 `op(a) ⊙ b` 的融合算子（GLU 族的 SwiGLU、ReGLU、GeGLU，gate_proj 与 up_proj 的 MLP 融合同型）；或多 dtype（fp16、bf16、fp32）的 elementwise、foreach 纯访存算子。
- dtype 直传的前提：kernel 可模板化支持 T 取 fp16、bf16、fp32 且核内统一 fp32 计算；host 按 scalar_type 分发 launcher，输出用 empty_like 保原 dtype，对外签名不变；标量参数恒以 fp32 传入与计算，inf/nan 传播保持不变。
- 零拷贝偏移取数在 Ascend950PR（CANN 9.0.0）经 swi_glu 实测；dtype 直传策略按 A2 记录，来源未给单例倍数。不覆盖：单输入算子；split 之前还有 reshape、permute 等非平凡变换的，逐例评估后再用。

## 要点

**判别：wrapper 侧的整份复制与整份 cast。** pybind 侧 `narrow().contiguous()` 把 split 出的每一半各复制一份，`[4096,8192]` fp32 即 2 乘 67MB 等于 134MB，发生在 kernel 启动之前；dtype 多档算子在 wrapper 全量升 cast 到 fp32、kernel 再按 fp32 读写，HBM 流量相对原 dtype 显著放大。识别特征是前置处理里 narrow、contiguous、`.to()` 的组合，加上低精度 case 占 sum_time 大头且算术强度低。

**处理一：零拷贝偏移取数。** pybind 侧只保留一次 `contiguous()`（已连续则为空操作），不再拆 a、b 两份：

```cpp
torch::Tensor xc = x.contiguous();  // 一份连续输入，不再 narrow
// kernel 侧：同一份 GM 输入按偏移取两半
uint64_t xb = ob * 2 * block_size;
DataCopy(a_tile, xGm_[xb + offset], count);               // 前一半
DataCopy(b_tile, xGm_[xb + block_size + offset], count);  // 后一半
DataCopy(yGm_[ob * block_size + offset], y_tile, count);
```

省掉两份输入半量大小的 NPU 拷贝，同时降低 HBM 分配压力。

**处理二：dtype 直传下沉。** 把 dtype 边界从 wrapper 下沉到 kernel：DMA 按原 dtype 直传（fp16 与 bf16 为 2B），UB 内 Cast 升 fp32 计算，写回前 Cast 回原 dtype。wrapper 删除 input_dtype、compute_dtype 与全部 `.to()`，`t.reshape(-1).contiguous()` 按原 dtype 直传。舍入按 golden 口径选定：bf16 由 fp32 转回用 `CAST_RINT`（等于 RNE，与 PyTorch 一致），fp16 由 fp32 转回用 `CAST_ROUND`。tiling 的对齐元素数按 dtype 计算：`alignElements = 32 / elemBytes`，fp32 为 8，fp16 与 bf16 为 16。

**fp16 与 bf16 的 tile 不能放大。** 半精度路径核内需要 3 个 fp32 scratch（UB 占用高于 fp32 路径），tile 照搬 fp32 口径会触发 UB 临界或 Cast 的隐含 scratch 溢出；保持基线 tile 或留安全余量，容量类改动先做 UB 预算审计。

## 验证与边界

- 零拷贝实测（Ascend950PR_957b、CANN 9.0.0、swi_glu）：narrow 加 contiguous 版本 geo_mean 0.72×；kernel 侧 stride 取数后零额外拷贝，叠加多核切分与 tile=8192 后 geo_mean 1.52×（对 narrow 版本为 2.11×）。1.52× 是叠加多核与 tile 后的组合收益，不能单独归因给零拷贝。
- dtype 直传只有适用性分析，没有实测倍数：仅对低精度 case 占比高且带宽受限显著；fp32-only 算子无收益（fp32 路径流量已是最优）；核内 fp32 计算引入的 Cast 指令在带宽瓶颈算子上占比低。
- 小 shape 受启动固定开销主导，对总时长贡献小，这两项改动的优先级低。
- Ascend910_V220 上 strided GM 访问按机制可行但未验证，A3 首次上板时先跑最小用例确认。
- fp32 路径不做任何改动即位级一致；半精度路径 cast 位置变化后必须过全量精度。

## 来源与关联

- 来源：ol_255_zero_copy_strided_split_input_access.md（`ops/ascendc/optimizations/`），支持零拷贝偏移取数模板、134MB 复制实测与适用边界；disc_x3.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持 dtype 直传下沉的机制、舍入选择与 UB scratch 约束。
- 半精度算子的升精度、计算、回退链见 [低精度计算链升 fp32](../../precision/conversion-and-rounding/low-prec-chain-fp32.md)。
- 两种舍入模式的半值行为差异见 [CAST_RINT 与 CAST_ROUND 的半值舍入差异](../../precision/conversion-and-rounding/cast-rounding-rint-round.md)。
