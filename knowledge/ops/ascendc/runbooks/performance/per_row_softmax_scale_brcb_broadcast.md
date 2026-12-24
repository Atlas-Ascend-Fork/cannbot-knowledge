---
type: Runbook
title: 逐行标量 1/sum → Brcb 广播整块 Mul
description: softmax 的 phase2 若逐行 GetValue+Muls/Cast，每行一次标量读与向量调用在 310B 上构成固定开销；cols
  为 64 倍数时用两次 Brcb 构造 1/sum 广播向量，一次 Mul 覆盖整 chunk。
tags:
- task.optimization
- topic.implementation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# 逐行标量 1/sum → Brcb 广播整块 Mul

## 现象
15_AttentionSoftmaxWithSoftcappingAndDropout 在整 chunk 化逐元素段之后，phase2 仍是逐行：

```cpp
for (uint32_t j = 0; j < n; ++j) {
    float iv = invv.GetValue(j);          // 每行一次标量读（需 V_S）
    Muls(erow, erow, iv, cols_);          // 每行一次向量调用
    Cast(yrow, w1, CAST_RINT, cols_);     // fp16/bf16 每行再一次
}
```

在 310B 上该段每行成本近似恒定：bf16 中等规模（千行级、行宽为 64 的倍数）工作负载的整 kernel 时间仍由 phase2 逐行调用主导，相对同一纯 PyTorch 参考链仍处于落后区间；fp32 中等工作负载亦然。逐元素段已经整 chunk 化，剩下的 phase2 行循环成为新的瓶颈。

## 适用场景
- 算子形态：softmax / 行归一化，phase2 需要把每行的 `1/sum` 乘回该行所有元素。
- 关键前提：`cols`（UB 行 stride）是 64 的倍数（Brcb 以 64 元素块为单位广播）。
- 工程形态：AscendC MemBase；`invv` 已是 UB 内的 n 个 fp32 倒数（由精确 `Div` 得到）。
- 已验证平台：310B / dav-m300 / DAV_3002 + CANN 8.5.1。
- 粒度：整 chunk。
- 路线优先级：`recommended_fastpath`（cols%64==0）；cols<64 或非 64 倍数时回退逐行 `safety_fallback`。
- 不适用：行宽不固定、或 `cols%64!=0` 且无填充。

## 根因
`Duplicate` 只能广播立即数标量，不能以 `LocalTensor` 为源；把 UB 里的 n 个 `1/sum` 广播到整 chunk 的常见路径是 `Brcb`，但不是唯一路径：`BinaryRepeatParams` 的非零 `src1RepStride` 可在 `Mul` 内直接逐行广播（见 [相关卡片](../runtime/per_row_scale_broadcast_src1stride_binaryrepeat.md)，该卡为 draft/950 候选），零偏移表 `Gather` 先生成广播向量再 `Mul` 也可行（见 [相关卡片](hot_loop_getvalue_zero_offset_gather_broadcast.md)，310p 平台实证；本卡 310B 未实测）。逐行 `GetValue` 是标量从 UB 读取，必须有 `V_S` 同步，且每行一次 `Muls`/`Cast` 各带一次向量调用固定开销；行数上千后这些固定成本与整 chunk 化后的纯计算量同量级。`Brcb` 一次把 8 个 fp32 各复制成 8 个、写入 64 元素块，两次 `Brcb`（先 `invv→inv8`，再按 64-lane 段写 `bcast`）即可构造整 chunk 的 1/sum 广播张量，最后一条 `Mul` 完成缩放，调用次数从 O(行数) 降为 O(cols/64 + 1)。

## 解决配方
before（修改前的逐行版本）：

```cpp
// ReduceChunk 末尾：精确 1/sum
Duplicate(ones, 1.0f, n);
Div(invv, ones, sumv, n);

// phase2：逐行标量读 + 逐行缩放
LocalTensor<float> invv = invv_buf_.Get<float>();
for (uint32_t j = 0; j < n; ++j) {
    float iv = invv.GetValue(j);
    LocalTensor<float> erow = exp[j * cols_];
    LocalTensor<T> yrow = out[j * cols_];
    if constexpr (sizeof(T) == 4) {
        Muls(yrow.template ReinterpretCast<float>(), erow, iv, cols_);
    } else {
        LocalTensor<float> w1 = work_buf_.Get<float>();
        Muls(w1, erow, iv, cols_);
        Cast(yrow, w1, RoundMode::CAST_RINT, cols_);
    }
}
```

after（修改后的 `ScaleChunkBroadcast`，整 chunk）：

```cpp
__aicore__ inline void ScaleChunkBroadcast(LocalTensor<T>& out, LocalTensor<float>& exp,
                                           uint32_t n, uint32_t total) {
    LocalTensor<float> invv = invv_buf_.Get<float>();
    LocalTensor<float> inv8 = inv8_buf_.Get<float>();
    LocalTensor<float> bcast = bcast_buf_.Get<float>();

    // Brcb1: inv8[8i+k] = invv[i]（每个值复制 8 份，连续）
    uint32_t r1 = (n + 7) / 8;
    Brcb(inv8, invv, static_cast<uint8_t>(r1), BrcbRepeatParams(1, 8));

    // Brcb2: 每个 64-lane 段 c，repeat i 写 64 份 invv[i]
    for (uint32_t c = 0; c < cpr_; ++c) {
        uint32_t done = 0;
        while (done < n) {
            uint32_t rep = std::min<uint32_t>(n - done, REP_LIMIT);
            Brcb(bcast[c * FP32_REP_ELEM + done * cols_], inv8[done * 8],
                 static_cast<uint8_t>(rep),
                 BrcbRepeatParams(1, static_cast<uint16_t>(cols_ / 8)));
            done += rep;
        }
    }
    if constexpr (sizeof(T) == 4) {
        Mul(out.template ReinterpretCast<float>(), exp, bcast, total);  // 一次
    } else {
        Mul(exp, exp, bcast, total);
        Cast(out, exp, RoundMode::CAST_RINT, total);                    // 整块一次
    }
}
// 调用侧：只有 cols%64==0 才走广播；否则回退逐行
if (cpr_ != 0) ScaleChunkBroadcast(out, exp, n, total); else { /* 逐行 */ }
```

## 设计决策
- `Brcb` 的两段式：第一段把 n 个倒数“×8 连续化”，第二段按行 stride（cols/8 个 block）写入每个 64-lane 段，避免逐行构造。
- `cpr_ = (cols_ % 64 == 0) ? cols_/64 : 0`，作为编译期不可知但运行期稳定的分支；cols<64 时保持逐行，避免 Brcb 粒度不匹配。
- `inv8` 缓冲多留 8 个 fp32（`(chunk_+8)*8`），防止第二段读越界。
- `V_S` 只在逐行回退分支里发；广播分支不需要标量读。

## 系统信息
- 平台：Ascend310B1（dav-m300 / DAV_3002），单核有效并行度。
- 工具链：CANN 8.5.1，torch_npu 2.9.0，aarch64。
- 参考路线：同一 310B 平台上的纯 PyTorch 原生链。
- 采集：msprof --quick Task_Duration。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 逐行 phase2 成本实测为每行固定开销：bf16 padded 中等工作负载下逐行 Muls+Cast，相对同一参考链处于落后区间。来源平台：310b；证据等级：tool_observed。
- 广播版本 prevalidate：覆盖 64 的倍数、由小到大的若干行宽与 fp32/fp16/bf16 三种 dtype 的用例全部 `max_abs ≤ 3.8e-6`、`PREVALIDATE_OK`。来源平台：310b；证据等级：tool_observed。
- 全量 pytest：`85 passed`。来源平台：310b；证据等级：tool_observed。
- 相对收益（同一 310B 平台、同一纯 PyTorch 参考链、同一算子两条实现路线）：bf16 中等工作负载下 Asc 耗时相对改造前逐行路线约降至 1/12，相对参考链的比值由落后转为领先近一个数量级。来源平台：310b；证据等级：tool_observed。

## 失效边界
- 仅在 `cols%64==0` 时启用；cols<64 或非 64 倍数仍走逐行，收益不适用。
- `Brcb` 的 8→64 复制语义依赖实现（`BRCB_BROADCAST_NUMBER=8`）；CANN 版本变化需重验 `BrcbRepeatParams` 的 dstRepStride 单位（block 数）。
- 广播缓冲多占 `chunk*cols*4B`（bcast）与 `chunk*8*4B`（inv8）；此外 [Brcb API 卡](../../apis/simd_api/basic_api/memory_vector_compute/data_padding/brcb.md) 仅对 Atlas 推理系列 AI Core (DAV_2002) 要求预留 8KB UB 作为接口临时区，且未列 310b（平台归属见 [npu_arch_2002.md](../../guides/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_2002.md) 与 [get_cur_npu_arch.md](../../apis/utils_api/platform_info/platform_ascend_c/get_cur_npu_arch.md)：Atlas 推理系列 = DAV_2002）；本卡验证平台 dav-m300/DAV_3002 是否同样要求未单独实测，UB 预算紧张时仅作保守预留假设（需实测确认）。UB 预算紧张时会压缩 chunk 大小。
- 未决项：在 cols 非 64 倍数时用 `Gather`/两段 Mul 替代的收益未测（`Gather`/两段 Mul 替代为 310p 实证；本卡 310B 未实测）。

## 坏实践
- 在 cols 已经是 64 倍数时仍逐行 `GetValue+Muls`，把 phase2 的固定开销留到最后。
- 误以为 `Duplicate` 可以接受 `LocalTensor` 源来广播行和。

## 误诊
（无）

