---
type: "Runbook"
title: DoubleAttention 重关联 convD(GD@V) 的条件
description: 1×1 convD(GD@V) 可重关联为 (Wd·GD)@V+bd，把 c²·N 降为 c²·cn；fp16/bf16 且 2·cn<N 时启用，fp32 保持原序。
tags: [task.optimization, task.migration, topic.attention, topic.performance.analysis]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T02:18:50Z'
platforms: [310p]
---
# DoubleAttention 重关联 convD(GD@V) 的条件
## 现象

DoubleAttention 的 golden 计算：

```python
A  = convA(x)                 # (b,c,N)
B  = softmax(convB(x))        # (b,cn,N)
V  = softmax(convV(x))        # (b,cn,N)
GD = bmm(A, B^T)              # (b,c,cn)
Z  = bmm(GD, V).view(b,c,h,w)
out = convD(Z)                # 1×1 conv, weight Wd (c,c), bias bd
```

在 `c` 大、空间 `N` 大而 `cn = max(1, c/8)` 很小的形状上，`convD` 的 `c²·N` 重建 GEMM 是主要成本。本会话在 fp16/bf16 上验证了代数重关联：

```
out = convD(GD @ V)
    = Wd @ (GD @ V) + bd          # convD 是 1×1，逐空间位置
    = (Wd @ GD) @ V + bd          # 矩阵结合律
```

把 `c²·N` 的重建换成 `c²·cn` 的 `Wd@GD`；采样 6/6 精度通过，全量 50/50（含重关联）。性能收益未做同 case 配对量化，本卡只保留代数条件与精度证据。

## 适用场景

- 工程形态：Kernel/主机的代数重写（host 侧用 vendor `conv2d`/`bmm` 重新组合）。
- API 路径：`at::conv2d`（1×1，无 bias）+ `at::bmm`，host 侧重关联。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：same_operator（DoubleAttention 类 attention aggregation；其他 `1×1 conv(bmm(A,B)@V)` 结构可参考）。
- 路线优先级：recommended_fastpath（fp16/bf16 且 `2·cn < N`）；fp32 保持 golden 顺序。
- 明确不适用 / 未验证场景：fp32（atol 1.53e-5 太紧）；`2·cn >= N`；convD 不是 1×1；需要与 golden 完全同序的 bit-exact 场景。

## 根因 / 机制

设 `c` 为通道数、`cn` 为中间通道数（`cn = max(1, c/8)`）、`N = H*W`。

原始顺序的乘加量：

- `GD @ V`：`c × cn × N`；
- `convD`：`c × c × N`；
- 合计 `c·cn·N + c²·N`。

重关联后：

- `Wd @ GD`：`c × c × cn`；
- `(Wd @ GD) @ V`：`c × cn × N`；
- 合计 `c²·cn + c·cn·N`。

节省 `c²·N - c²·cn = c²·(N - cn)`。当 `2·cn < N` 时，`c²·cn` 不到 `c²·N` 的一半，重关联的收益明确。

正确性条件：

- `convD` 必须是 1×1、无 padding、无 stride（逐空间位置等价于矩阵乘）；
- bias `bd` 在重关联后仍以 `+ bd.view({1,c,1,1})` 加回；
- 只对 fp16/bf16 启用：fp32 的 atol=1.53e-5 太紧，重关联改变了求和顺序，容易挂；
- bf16 走 host widen 到 fp32，但 dtype 判定用原始输入 dtype，因此 bf16 也启用。

## 解决配方

完整的 `da_pipeline` 尾部（终版；重关联默认开启，`DA_NO_REASSOC` 可关闭）：

```cpp
at::Tensor da_pipeline(const at::Tensor &x, const at::Tensor &wa, const at::Tensor &ba,
                       const at::Tensor &wb, const at::Tensor &bb, const at::Tensor &wv,
                       const at::Tensor &bv, const at::Tensor &wd, const at::Tensor &bd,
                       bool allowReassoc)
{
    const int64_t b = x.size(0), c = x.size(1), h = x.size(2), w = x.size(3);
    const int64_t N = h * w;
    const int64_t cn = std::max<int64_t>(1, c / 8);
    const bool isHalf = (x.scalar_type() == at::kHalf);

    auto A = at::conv2d(x, wa, ba).view({b, c, N});
    auto Bh = at::conv2d(x, wb, bb).view({b, cn, N});
    auto Vh = at::conv2d(x, wv, bv).view({b, cn, N});

    at::Tensor B, V;
    if (isHalf && N >= 16 && N <= 16384) {
        B = at::empty_like(Bh);
        V = at::empty_like(Vh);
        void *biP = Bh.data_ptr();
        void *viP = Vh.data_ptr();
        void *boP = B.data_ptr();
        void *voP = V.data_ptr();
        const uint32_t cores = core_num();
        EXEC_KERNEL_CMD(da_dual_softmax_f16, cores, biP, viP, boP, voP, b * cn, N);
    } else {
        B = at::softmax(Bh, 2);
        V = at::softmax(Vh, 2);
    }

    auto GD = at::bmm(A, B.transpose(1, 2));   // (b,c,cn)
    if (allowReassoc && cn * 2 < N) {
        auto WG = at::conv2d(GD.view({b, c, cn, 1}), wd);   // (b,c,cn,1), no bias
        auto Z = at::bmm(WG.view({b, c, cn}), V);           // (b,c,N)
        return Z.view({b, c, h, w}) + bd.view({1, c, 1, 1});
    }
    auto Z = at::bmm(GD, V).view({b, c, h, w});
    return at::conv2d(Z, wd, bd);
}
```

入口的 dtype 判定（终版）：

```cpp
    // Algebraic reassociation: convD(GD @ V) == (Wd . GD) @ V + bd.  Enabled for
    // fp16/bf16 when cn << N (the c*c*N reconstruction GEMM collapses to
    // c*c*cn); precision verified 6/6 sampled + full-suite rerun (SESSION_TRACE).
    // fp32 keeps the golden order (atol 1.53e-5).
    const bool allowReassoc = (dt != at::kFloat) && (std::getenv("DA_NO_REASSOC") == nullptr);
```

## 设计决策

- 选择 `at::conv2d(GD.view({b,c,cn,1}), wd)` 而不是先 `wd @ GD` 再用 `bmm`：`conv2d` 的 1×1 路径与 golden 的 `convD` 同源，避免引入第二种 GEMM 精度；这一步的输出是 `(b,c,cn,1)`，随后 `bmm` 与原始 `GD@V` 同形。
- bias 用 `+ bd.view({1,c,1,1})` 加回，而不是把 bias 塞进 `conv2d`：重关联后的 `Wd@GD` 是 per-`cn` 的，bias 只在最后按通道加一次，语义更清晰。
- 只对 fp16/bf16 启用：fp32 的 atol 1.53e-5 下，重关联的求和顺序变化会挂；本会话 也验证了 fp32 case 不需要该优化。
- 初始曾把该优化设为 `DA_REASSOC=1` opt-in：因为 fp16 精度失败时先怀疑了重关联；后续证明失败来自自研 dual-softmax，重关联 6/6 + 50/50 通过后改为默认开启、`DA_NO_REASSOC` 关闭。
- 当前方案属 recommended_fastpath（满足条件时）。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `47_DoubleAttention/op_host/double_attention.cpp`（`da_pipeline`、`double_attention_forward`）
  - `47_DoubleAttention/op_kernel/da_kernels.cpp`（dual softmax，默认不启用）
  - `47_DoubleAttention/precision/prec_run.py`
- 性能口径：标准 `msprof_profile_run.sh --quick --warm-up=3 --device=1`。

## 性能影响

- 乘加量从 `c·cn·N + c²·N` 降到 `c·cn·N + c²·cn`；当 `2·cn < N` 时节省 `c²·(N-cn)`。
- 本会话没有做“同 case 关闭/开启重关联”的配对测量，因此性能收益未量化；该优化作为代数配方保留，采用前应自行做配对测量。
- 绝对单跑性能只作为内部 provenance（manifest），不写卡正文。

## 预防

- 只对 1×1、无 padding/stride 的 `convD` 做该重关联；先确认 conv 的 shape 与属性。
- 先检查 `2·cn < N`；`cn` 接近 `N` 时重关联没有收益，反而多一次 `c²·cn` 计算。
- fp32 不要启用；fp16/bf16 启用后要跑全量精度，不要只跑采样。
- 如果精度失败，先把重关联关掉做 A/B，再定位其它 kernel；本会话 的 fp16 失败最终不是重关联。

## 验证信号

本卡来自 DoubleAttention 在 310P 上的重关联精度验证与全量精度。

- 重关联采样 6/6：case01 `[4,32,11,43]` fp16 `matched=1.000000 maxabs=1.221e-04`，case03 `[1,1024,14,141]` fp16 `matched=1.000000 maxabs=6.104e-05`，case11 `[6,1024,31,43]` fp16 `matched=1.000000 maxabs=1.221e-04`（来源平台：310p；证据等级：tool_observed）。
- 重关联全量精度 50/50、`pass=False` 计数为 0（来源平台：310p；证据等级：tool_observed）。
- 同批全量性能跑在重关联启用后完成（34 有效 case），具体单跑分数只作内部 provenance（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只对 fp16/bf16 且 `2·cn < N` 启用；fp32 保持 golden 顺序。
- 只验证了 1×1 `convD` 的重关联；3×3、带 padding/stride 的 conv 不适用。
- 重关联改变了求和顺序；更紧的容差或 bit-exact 要求下可能不可用。
- 未决项（优先项）：做“同 case 关闭/开启重关联”的配对性能测量，给出 `2·cn<N` 之外的更精确收益条件。
- 未决项：`cn` 接近 `N/2` 的边界形状未测量。

## 坏实践

- 在 fp32 上启用重关联；atol 1.53e-5 下容易挂。
- 把 fp16 精度失败先归因于重关联并长期关掉它；本会话 证明失败来自自研 dual-softmax，重关联本身 50/50 通过。
- 不做 `2·cn < N` 检查，所有 shape 都走重关联；小 `N` 时没有收益。
- 只跑采样 case 就默认开启；必须全量精度。

## 误诊

- 初次 #47 fp16 大面积失败（maxabs 最高 6.55e4）时，第一反应是重关联；关掉重关联后仍失败，随后把自研 dual-softmax 设为 opt-in 才逐位通过。重关联被误判过一次。
