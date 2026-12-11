---
type: "Runbook"
title: "fold 改 fp32 存储并前移 RNE 对输出中性"
description: "把 fold 改成 fp32 存储、在最终 A pack 做 fp32→fp16 RNE 后，folded stage 的 viol 归零，但最终 out 的 viol 按 draw 不变——输出中性。"
tags: [task.debugging, topic.precision, topic.compute.quantization, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# fold 改 fp32 存储并前移 RNE 对输出中性

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）的 fp32 边际诊断中，stage localizer 显示首个越界的 stage 是 `folded`（fold 的输出以 fp16 存储，maxabs 恰为 half ULP）。一个自然的修复假设是：黄金模型全程用 fp32 计算，`F.fold` 的输出也是 fp32；其后 vendor Linear 在操作数处才做 fp32→fp16 RNE。因此把自研 fold 改成“fp32 累加 + fp32 存储”，并把 fp32→fp16 RNE 移到最终投影的 A 操作数 pack 里，应该让 folded stage 的 1-ULP 翻转变成 fp32 噪声（viol=0），并让最终投影看到与黄金一致的舍入点。

实现（cycle 1）：

- fold kernel 的 `yGM_` 从 `half` 改成 `float`，去掉 `Cast(hU_, acc_, ...)`，直接 `DataCopy(yGM_, acc_)`；
- 新增 `ol_pack_rows32`：读 fp32 源，在 UB 里 `Cast(..., CAST_NONE)` 到 half 后写 NZ pack；最终投影调用 `launch_linear(..., /*srcF32=*/true)`；
- `folded` 缓冲区改成 `at::kFloat`。

构建后在 fp32 边际 case 上重跑 stage localizer：

```
  vProj    ... viol=0
  logits   ... viol=0
  attn     ... maxabs 0.0001221 viol=0
  oPatch   ... maxabs 0.001242 viol=0
  folded   matched=0.99974 maxabs=0.00433 viol=0     ← 预测命中
  out      matched=0.98891 maxabs=0.002268 viol=1207
```

folded stage 如预测变为 viol=0（fp32 差异 4.3e-3 在 fp32 cap 内），但最终 out 的 viol 数在该 draw 为 1207（此前同 case 的不同 draw 为 564–787），没有改善；case43 在该 draw 的 out viol 为 2/38。原因也解释了：最终投影本来就会把 fold 的 fp16 值作为 A 操作数（旧路径是 fold kernel cast，新路径是 pack 里 cast），两条路径的 RNE 结果相同，所以 GEMM 的输入逐位不变，输出自然不变。

## 适用场景

- 工程形态：kernel 直调 / 多 stage 算子的精度修复尝试；fold/col2im 后的最终投影。
- API 路径：AscendC fold kernel 的 `DataCopy`/`Cast`；NZ pack kernel（fp32 源 + `Cast(CAST_NONE)`）；MatmulImpl GEMM 的 A 操作数。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本算子的 fold→projection 链路）。
- 路线优先级：`banned`（把它当“消除 fp32 边际越界”的修复手段；它只改变 stage 账面，不改变最终结果）。
- 明确不适用/未验证：如果上游 oPatch/attn 的 fp32 值本身与 golden 不同（本 trace 就是），改存储层无用；只有当“存储层是唯一差异”时才有意义。

## 根因

最终投影的数学输入是 `fp16(fold_fp32)`（vendor 在其 fp32 matmul 的操作数处做 RN 舍入；见 [RN-fp16 卡](310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)）。旧路径：fold kernel 在写出时 `Cast(half)`，得到 `fp16(our_fold_fp32)`；新路径：写出 `our_fold_fp32`，在 pack 时 `Cast(half)`，得到同一个 `fp16(our_fold_fp32)`。只要 fold 的 fp32 累加结果没变，两条路径送给 GEMM 的半精度操作数就逐位相同，最终输出不变。stage localizer 里 folded 的 viol 只是“与 golden fp32 fold 的差”在 fp32 cap 下的表现，不代表下游会改善。

## 尝试实现

```cpp
// op_kernel/outlook_attention.cpp（cycle 1：fold fp32 存储）
// Init:
oGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(o));
yGM_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(y));
...
// Process:
DataCopyParams dpo;
dpo.blockCount = 1;
dpo.blockLen = static_cast<uint16_t>(c_ * sizeof(float) / 32);
dpo.srcStride = 0;
dpo.dstStride = 0;
for (int64_t t = GetBlockIdx(); t < tasks; t += GetBlockNum()) {
    Mte3ToMte2();   // previous pixel's MTE3 read of acc_ done before MTE2 rewrite
    VToMte2();      // previous pixel's vector reads of acc_/tmp_ must finish
    ...
    VToMte3();      // fp32 accumulation (V) must finish before the MTE3 store reads acc_
    // NHWC destination: one contiguous C-wide fp32 row per pixel.  The
    // golden's fold output is fp32; the fp32->fp16 RNE happens at the
    // final projection's operand pack, matching the vendor linear's
    // operand quantization point.
    const int64_t doff = ((bb * h_ + py) * w_ + px) * c_;
    DataCopy(yGM_[doff], acc_, dpo);
    PipeBarrier<PIPE_ALL>();
}
```

```cpp
// op_kernel/outlook_attention.cpp（cycle 1：fp32 源 pack）
__aicore__ inline void OlPackRowsBody(GM_ADDR srcGm, GM_ADDR dstGm, int64_t b, int64_t dataRows,
                                      int64_t rowspad, int64_t cols, int64_t srcPitch,
                                      int64_t srcBatch, bool srcF32)
{
    GlobalTensor<half> gSh;
    GlobalTensor<float> gSf;
    GlobalTensor<half> gD;
    if (srcF32) {
        gSf.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(srcGm));
    } else {
        gSh.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(srcGm));
    }
    gD.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(dstGm));
    ...
    const uint16_t srcStride =
        static_cast<uint16_t>((srcPitch - 16) * static_cast<int64_t>(srcF32 ? 4 : 2) / 32);
    ...
    p.blockLen = static_cast<uint16_t>(srcF32 ? 2 : 1);
    if (srcF32) {
        // fp32 source: RNE fp32->fp16 happens here, i.e. at the GEMM operand
        // quantization point (same point as the vendor linear).
        DataCopy(uf, gSf[sOff], p);
        SetFlag<HardEvent::MTE2_V>(0);
        WaitFlag<HardEvent::MTE2_V>(0);
        Cast(uh, uf, RoundMode::CAST_NONE, static_cast<uint32_t>(rc) * 16);
        PipeBarrier<PIPE_V>();
        SetFlag<HardEvent::V_MTE3>(0);
        WaitFlag<HardEvent::V_MTE3>(0);
    } else {
        DataCopy(uh, gSh[sOff], p);
        SetFlag<HardEvent::MTE2_MTE3>(0);
        WaitFlag<HardEvent::MTE2_MTE3>(0);
    }
    DataCopy(gD[dOff], uh, static_cast<uint32_t>(rc) * 16);
    ...
}

extern "C" __global__ __aicore__ void ol_pack_rows32(GM_ADDR src, GM_ADDR dst, int64_t b,
                                                     int64_t dataRows, int64_t rowspad,
                                                     int64_t cols, int64_t srcPitch,
                                                     int64_t srcBatch)
{
    OlPackRowsBody(src, dst, b, dataRows, rowspad, cols, srcPitch, srcBatch, true);
}
```

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），device 5。
- 文件：`op_kernel/outlook_attention.cpp`（OlFold、OlPackRowsBody、ol_pack_rows32）、`op_host/outlook_attention.cpp`（folded dtype、pack32 调用）。
- 验证：`perf/55_OutlookAttention/diag_stages_v2.py`（stage localizer）、`scripts/check55.py`。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 fold-fp32 构建：fold 改 fp32 存储 + 最终 A pack 做 RNE，跑 stage localizer 与 fp32 边际 case 的 check55。

- folded stage：`matched=0.99974 maxabs=0.00433 viol=0`，与旧路径（half 存储）的 `viol=873 maxabs 0.03125` 对比，确认存储层是旧账面的首个越界点（来源平台：310p；证据等级：tool_observed）。
- 同一构建的最终 out：`viol=1207 maxabs=0.002268`（该 draw），与旧构建的同 case 不同 draw（564–787）同一量级；check55 仍失败（来源平台：310p；证据等级：tool_observed）。
- case43 在该构建的 out viol 为 2（该 draw），仍失败（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、本算子的 fold→projection 链路验证；如果某个算子的最终 GEMM 不做操作数 RN 到 fp16（例如 fp32 GEMM），该结论可能不同。
- 该改动会增加 fold 的写出带宽与 pack 的读带宽，对性能有成本；本 trace 因输出中性而没有交付。
- 未决项：若要真正消除 fp32 边际越界，需要把 fold 的 fp32 值本身对齐到 golden（上游 oPatch/attn 的 1-ULP 差异）；本 trace 的后续尝试（softmax k2 归约、tiling 扫描）均未做到（见 [softmax k2 归约负结果卡](softmax_k2_reduction_count_ineffective.md)；tiling 扫描路线仅在草稿中作 support，未发布）。

## 坏实践

- 看到 stage localizer 的 folded viol 归零就以为修复成功；必须看最终 out 的 viol 是否变化。
- 把“存储精度”与“计算精度”混为一谈：把 half 存储改 fp32 只改变账面，不改变最终 GEMM 的操作数。
- 为了 stage 账面好看而增加带宽成本；在输出中性时不应交付。
