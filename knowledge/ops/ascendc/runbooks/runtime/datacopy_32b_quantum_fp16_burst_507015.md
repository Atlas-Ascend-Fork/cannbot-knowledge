---
type: "Runbook"
title: 507015 — fp16 AddCast 32B 量子应为 16 元素
description: dm_add_cast_f16 的末块按 8 个 fp16 元素搬运只有 16B，触发 507015 burst；按 32B=16 元素修正量子并 smoke 通过；另含 fp16 LN 行拷贝 cr=4 越界 burst 的同类触发面与 host 回退。
tags: [task.migration, task.debugging, topic.data_movement.data_copy, topic.alignment]
status: stable
sources: []
created_at: '2026-12-07T02:20:02Z'
updated_at: '2026-12-07T02:20:02Z'
platforms: [310p]
---

# 507015 — fp16 AddCast 32B 量子应为 16 元素
## 现象

DAModule 的融合 cast-add kernel `dm_add_cast_f16` 在精度 smoke 中运行到第 5 个 case 左右时崩溃。设备侧日志为：

```
The error from device(1), serial number is 26, there is an error of aicore,
errorStr: The burst num of the mte command is incorrect.
[DFX_INFO]Aicore kernel execute failed, ... fault kernel_name=dm_add_cast_f16_0 ...
synchronize stream with timeout failed, runtime result = 507015
```

该 kernel 的职责是 `out = cast(a + b)`：a/b 为 fp32 `(b,c,N)`，输出按 `x.scalar_type()` 转成 fp16 或 fp32。触发崩溃的是 fp16 输出路径（`dm_add_cast_f16_0`），而同一份代码的 fp32 路径此前没有报错。

## 适用场景

- 工程形态：Kernel 直调（torch 扩展 + AscendC kernel），flat elementwise 元素级算子。
- API 路径：`DataCopy`、`Cast`、`HardEvent`，模板 kernel `DmAddCast2<T>`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：operator_family（所有按 32B 量子搬运 fp16/fp32 的 flat kernel）。
- 路线优先级：recommended_fastpath（按 dtype 计算量子）。
- 明确不适用 / 未验证场景：bf16 在本平台无硬件、未验证；64B/128B 对齐要求不同的平台未验证。

## 根因

310P 的 `DataCopy` 要求搬运 count 是 **32B 的整数倍**。原实现把 fp32 的量化常数直接复用到模板：

```cpp
template <typename T>
class DmAddCast2 {
    ...
    static constexpr int32_t kQnt = 8;   // fp32 32B quantum
};
```

fp32 下 8 × 4B = 32B，合法；fp16 下 8 × 2B = **16B**，不是 32B 的整数倍。kernel 的末块逻辑是

```cpp
const int64_t nA = total_ & ~(static_cast<int64_t>(kQnt) - 1);
...
DoChunk(total_ - kQnt, kQnt);   // idempotent overlap
```

于是 fp16 的末块以 8 个 half 发起 MTE 搬运，硬件报 `The burst num of the mte command is incorrect`（aicore exception，runtime result 507015）。

换算式：32B ÷ sizeof(half) = 32 ÷ 2 = 16 个元素；32B ÷ sizeof(float) = 8 个元素。

## 解决配方

before：

```cpp
    int64_t total_{0};
    static constexpr int32_t kQnt = 8;   // fp32 32B quantum
```

after：

```cpp
    int64_t total_{0};
    // 32B quantum: 8 fp32 elements / 16 fp16 elements
    static constexpr int32_t kQnt = (sizeof(T) == 2) ? 16 : 8;
```

`kChunk = 2048` 同时是 8 和 16 的倍数，所以只需改 `kQnt`，分块逻辑无需变动。

## 设计决策

- 用模板 `DmAddCast2<T>` 而不是两份 kernel：fp32 路径跳过 `Cast`（逐位等价于 `a+b`），fp16 路径做一次 `Cast`；量子由 `sizeof(T)` 决定，避免维护两套常量。
- 末块采用“最后 kQnt 个元素重叠重算”而不是标量尾处理：重叠块的 `Add/Cast/DataCopy` 是幂等的，且所有 count 都是 32B 倍数；标量尾在 310P 上既慢又容易出现可见性问题。
- 当前方案属 recommended_fastpath：一个常量修正即可同时覆盖 fp16/fp32。
- 放弃的方案：把 fp16 也统一按 16 元素处理会让 fp32 的 count=16 × 4B = 64B（也是 32B 倍数，可用但浪费），因此保留按 dtype 分支。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `46_DAModule/op_kernel/dm_kernels.cpp`（`DmAddCast2<T>`、`dm_add_cast_f16`、`dm_add_cast_f32`）
  - `46_DAModule/op_host/damodule.cpp`（`add_cast2` 调用与 dtype 分支）
- 构建：`cmake .. -DSOC_VERSION=Ascend310P3` + `make -j6`，产物 `dm_ext.cpython-311-aarch64-linux-gnu.so` 复制为 `dm_kernel/_kernel*.so`。

## 完整代码

终版 `DmAddCast2<T>`（由完整写入 + 单点 `kQnt` edit 恢复；其余内容逐字取自事件流）：

```cpp
constexpr int32_t kChunk = 2048;     // flat-copy chunk for the elementwise kernel

// out = cast2(a + b), flat elementwise
template <typename T>
class DmAddCast2 {
public:
    __aicore__ inline void Init(GM_ADDR a, GM_ADDR b, GM_ADDR out, int64_t total, TPipe *pipe)
    {
        total_ = total;
        aGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(a), total);
        bGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(b), total);
        oGm_.SetGlobalBuffer(reinterpret_cast<__gm__ T *>(out), total);
        pipe_ = pipe;
        pipe_->InitBuffer(qA_, kChunk * sizeof(float));
        pipe_->InitBuffer(qB_, kChunk * sizeof(float));
        pipe_->InitBuffer(qC_, kChunk * sizeof(T));
        a_ = qA_.Get<float>();
        b_ = qB_.Get<float>();
        c_ = qC_.Get<T>();
    }

    __aicore__ inline void Process()
    {
        const int32_t blk = static_cast<int32_t>(GetBlockIdx());
        const int32_t step = static_cast<int32_t>(GetBlockNum());
        const int64_t nA = total_ & ~(static_cast<int64_t>(kQnt) - 1);
        const int64_t nFull = (nA + kChunk - 1) / kChunk;
        const int64_t nTasks = nFull + 1;   // + final overlapping kQnt block
        for (int64_t t = blk; t < nTasks; t += step) {
            if (t < nFull) {
                const int64_t off = t * kChunk;
                int64_t n = nA - off;
                if (n > kChunk) {
                    n = kChunk;
                }
                DoChunk(off, static_cast<int32_t>(n));
            } else {
                DoChunk(total_ - kQnt, kQnt);   // idempotent overlap
            }
        }
    }

private:
    __aicore__ inline void DoChunk(int64_t off, int32_t n)
    {
        SetFlag<HardEvent::V_MTE2>(0);
        WaitFlag<HardEvent::V_MTE2>(0);
        DataCopy(a_, aGm_[off], n);
        DataCopy(b_, bGm_[off], n);
        SetFlag<HardEvent::MTE2_V>(0);
        WaitFlag<HardEvent::MTE2_V>(0);
        Add(a_, a_, b_, n);
        PipeBarrier<PIPE_V>();
        if constexpr (sizeof(T) == 2) {
            Cast(c_, a_, RoundMode::CAST_NONE, n);
            PipeBarrier<PIPE_V>();
            SetFlag<HardEvent::V_MTE3>(0);
            WaitFlag<HardEvent::V_MTE3>(0);
            DataCopy(oGm_[off], c_, n);
        } else {
            SetFlag<HardEvent::V_MTE3>(0);
            WaitFlag<HardEvent::V_MTE3>(0);
            DataCopy(oGm_[off], a_, n);
        }
        SetFlag<HardEvent::MTE3_V>(0);
        WaitFlag<HardEvent::MTE3_V>(0);
    }

    GlobalTensor<float> aGm_, bGm_;
    GlobalTensor<T> oGm_;
    TBuf<TPosition::VECCALC> qA_, qB_, qC_;
    LocalTensor<float> a_, b_;
    LocalTensor<T> c_;
    TPipe *pipe_{nullptr};
    int64_t total_{0};
    // 32B quantum: 8 fp32 elements / 16 fp16 elements
    static constexpr int32_t kQnt = (sizeof(T) == 2) ? 16 : 8;
};

extern "C" __global__ __aicore__ void dm_add_cast_f16(GM_ADDR a, GM_ADDR b, GM_ADDR out,
                                                      int64_t total)
{
    TPipe pipe;
    DmAddCast2<half> kernel;
    kernel.Init(a, b, out, total, &pipe);
    kernel.Process();
}

extern "C" __global__ __aicore__ void dm_add_cast_f32(GM_ADDR a, GM_ADDR b, GM_ADDR out,
                                                      int64_t total)
{
    TPipe pipe;
    DmAddCast2<float> kernel;
    kernel.Init(a, b, out, total, &pipe);
    kernel.Process();
}
```

## 预防

- 任何按元素搬运的 kernel：先算 `quantum = 32 / sizeof(T)`（fp32 8、fp16/bf16 16），再设置 chunk 与末块。
- 同一模板同时服务 fp32 与 fp16 时，不要用单一 `kQnt`；用 `sizeof(T)` 或模板特化。
- smoke 必须覆盖 fp16 case；只跑 fp32 会漏掉量子错误。
- 若 `total` 可能小于 quantum，host 侧要拒绝或走标量路径（本工程 host 有 `total >= 8` 检查，实际最小 256）。

## 验证信号

本卡来自 DAModule 在 310P 上的精度 smoke 与 kernel 修复。

- 修复前 `dm_add_cast_f16_0` 触发 aicore exception，`errorStr: The burst num of the mte command is incorrect`，`runtime result = 507015`（来源平台：310p；证据等级：tool_observed）。
- 修复后 DAModule smoke `--cases 0,1,2,12,44` 5/5 通过（含 fp16 与 bf16）（来源平台：310p；证据等级：tool_observed）。
- 随后 DAModule 全量精度 50/50、`pass=False` 计数为 0（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了 fp16/fp32；bf16 在本平台无硬件，未验证。
- `total < quantum` 时 `total_ - kQnt` 会为负；调用方必须保证 `total >= quantum`。
- 该配方适用于 32B 对齐要求；若平台的 DataCopy 粒度或对齐规则不同，需重新计算。
- 未决项：无。

## 坏实践

- 把 fp32 的 8 元素量子直接复用到 fp16 模板。
- 只跑 fp32 smoke 就认为模板对两种 dtype 都正确。
- 看到 507015 先怀疑 UB 越界或同步，而不先核对搬运 count 的单位（元素数 × sizeof(T) 是否为 32B 倍数）。

## 误诊

- 初次看到 `burst num incorrect` 容易先查 UB 地址/同步；实际是 count 单位不满足 32B 对齐，与地址无关。

## 补充触发面：fp16 LN 行拷贝 cr=4 越界 burst 与 host 回退

### 现象

GCModule 的融合 LayerNorm+ReLU kernel 换成“行式”实现后，精度 runner 逐 case 执行：fp32 case 0 `[1,64,5,7]` 已经 `matched=1.000000 maxabs=0.000e+00` 通过，紧接着 fp16 case 1 `[1,32,7,11]` 在 `gc_ln_relu_f16_0` 上崩溃：

```
The error from device(1), serial number is 25, there is an error of aicore,
errorStr: The burst num of the mte command is incorrect.
[DFX_INFO]Aicore kernel execute failed, ... fault kernel_name=gc_ln_relu_f16_0 ...
synchronize stream with timeout failed, runtime result = 507015
```

该 case 的 `reduction=8`、`c=32`，所以 LayerNorm 的归一化长度 `cr = c / reduction = 4`。kernel 的 `LoadRow` 会按 `padCR_` 做一次补齐行拷贝，`cr=4` 时 `padCR_=16`（fp16 的 8/16 对齐取 16），即从只有 4 个元素的行里读 16 个 half。

### 适用场景

- 工程形态：Kernel 直调（torch 扩展 + AscendC kernel），行式归一化/softmax kernel。
- API 路径：`DataCopy` 行拷贝、`ReduceSum`、`LayerNorm+ReLU` 融合 kernel。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：same_operator（GCModule 的 LN+ReLU 行式 kernel；同类行式 kernel 可参考）。
- 路线优先级：recommended_fastpath（cr 满足 32B 量子时走融合，否则回退 vendor）。
- 明确不适用 / 未验证场景：cr 大于 512（kernel 上限）未验证；其他 dtype 的量子值未验证。

### 根因

310P 的 `DataCopy` 要求 count 为 32B 的整数倍。fp16 的 32B 量子是 16 个元素，所以 `padCR_ = round_up(cr, 16)`。对 `cr=4`：

- 行本身只有 `4 × 2B = 8B`；kernel 却按 `padCR_=16` 个元素发起 `DataCopy(loadT_, gm[off], 16)`，即读取 32B，源范围越界 12 个元素；
- 输出 chunk 的 `clen = min(chunkC, cr - c0) = 4`，`DataCopy(outGm_[...], outT_, 4)` 只有 `4 × 2B = 8B`，也不是 32B 的整数倍。

两个问题在同一次执行里都违反 MTE 搬运契约，硬件以 `The burst num of the mte command is incorrect` 报 507015。fp32 的 `cr=16` 行是 `16 × 4B = 64B`，正好是 32B 倍数，所以 fp32 case 0 不会触发。

### 解决配方

before（host 无条件走融合 kernel）：

```cpp
    // ---- fused LayerNorm + ReLU (custom AscendC kernel) --------------------
    auto y = ln_relu(y1.view({b, cr}), ln_w, ln_b, isBf);                            // (b,cr)
    // ---- vendor t_w2 conv + residual add (golden parity) -------------------
    at::Tensor yn = isBf ? y.to(at::kBFloat16) : y;
    auto y2 = at::conv2d(yn.view({b, cr, 1, 1}), t_w2.contiguous(), t_b2.contiguous());
    return xc + y2;
```

after（cr 不满足 32B 量子时回退 vendor LayerNorm+ReLU）：

```cpp
    // ---- fused LayerNorm + ReLU (custom AscendC kernel) --------------------
    // The kernel bulk-copies cr-element rows, so cr must be a 32B multiple
    // (8 fp32 / 16 fp16 elements).  The few shapes with a smaller cr fall back
    // to the vendor LayerNorm+ReLU (same numbers, no fusion — documented).
    const int64_t kAlign = (dt == at::kHalf) ? 16 : 8;
    at::Tensor yn;  // (b,cr,1,1)
    if (cr % kAlign == 0) {
        auto y = ln_relu(y1.view({b, cr}), ln_w.view({cr}), ln_b.view({cr}), isBf);   // (b,cr)
        yn = (isBf ? y.to(at::kBFloat16) : y).view({b, cr, 1, 1});
    } else {
        yn = at::relu(at::layer_norm(y1, {cr, 1, 1}, ln_w, ln_b));
    }
    // ---- vendor t_w2 conv + residual add (golden parity) -------------------
    auto y2 = at::conv2d(yn, t_w2.contiguous(), t_b2.contiguous());
    return xc + y2;
```

对应的 kernel 行拷贝逻辑（终版，`cr % kAlign == 0` 时才会进入）：

```cpp
    // Load an entire cr-length row with a padded (alignE_ multiple) copy, then
    // zero every position >= cr through the mask.
    __aicore__ inline void LoadRow(LocalTensor<float> &dstF, GlobalTensor<T> &gm, int64_t off)
    {
        const int32_t padN = padCR_;
        if constexpr (sizeof(T) == 2) {
            DataCopy(loadT_, gm[off], padN);
            SetFlag<HardEvent::MTE2_V>(0);
            WaitFlag<HardEvent::MTE2_V>(0);
            Cast(dstF, loadT_, RoundMode::CAST_NONE, padN);
            PipeBarrier<PIPE_V>();
        } else {
            DataCopy(dstF, gm[off], padN);
            SetFlag<HardEvent::MTE2_V>(0);
            WaitFlag<HardEvent::MTE2_V>(0);
        }
        Mul(dstF, dstF, mask_, padN);
        PipeBarrier<PIPE_V>();
        SetFlag<HardEvent::V_MTE2>(0);
        WaitFlag<HardEvent::V_MTE2>(0);
    }
```

### 设计决策

- 选择“host 侧按 cr 对齐条件选择路线”而不是在 kernel 里做标量尾处理：`cr=4` 属于少量形状，回退 vendor 后数值完全相同（golden 本来就是 vendor layer_norm+relu），只损失一次融合；kernel 内做标量尾既慢又容易引入可见性问题。
- `kAlign` 取 fp16=16 / fp32=8，与 32B 量子一致；bf16 走 host widen 到 fp32，因此按 8 处理。
- 当前方案属 recommended_fastpath：对齐 shape 走融合，非对齐 shape 走 vendor，二者数值一致。

### 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `48_GCModule/op_kernel/gc_transform.cpp`（`GcLnRelu<T>::LoadRow/DoTask`）
  - `48_GCModule/op_host/gc_module.cpp`（`gcm_pipeline` 的 cr 分支）
  - `48_GCModule/precision/prec_run.py`
- 构建：`cmake .. -DSOC_VERSION=Ascend310P3` + `make -j8`，产物复制为 `gc_kernel/_kernel*.so`。

### 预防

- 行式 kernel 的 host 入口先检查 `cr % (32/sizeof(T)) == 0`；不满足时回退 vendor 或走标量路径。
- “补齐读”只有在补齐范围仍落在**同一张量**内才安全；跨行/跨张量尾部的 over-read 会直接触发 MTE 507015，而不是静默。
- smoke 要覆盖最小 cr（如 `c=32, reduction=8 → cr=4`），不要只测 cr 为 8/16 倍数的形状。
- 输出 chunk 的 count 也必须按 32B 量子对齐，不能只检查输入侧。

### 验证信号

本卡来自 GCModule 在 310P 上切换为 LN+ReLU 行式 kernel 后的精度 smoke 与修复。

- 修复前 `gc_ln_relu_f16_0` 触发 aicore exception，`errorStr: The burst num of the mte command is incorrect`，`runtime result = 507015`（来源平台：310p；证据等级：tool_observed）。
- 修复后 case 01 `[1,32,7,11]` fp16 `matched=1.000000 maxabs=0.000e+00 pass=True`（来源平台：310p；证据等级：tool_observed）。
- 随后 GCModule 全量精度 50/50（fp32/fp16 逐位，bf16 ≤1 ulp）（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 只覆盖“cr 小于 32B 量子”的 fp16 形状；cr 为 8/16 倍数的形状走融合路径。
- 回退路径少一次融合（两次 vendor launch），在性能上略差；数值与 golden 一致。
- 推断可迁移：其他 310P 行式归一化/softmax kernel 可套用同一对齐检查，未逐一验证。
- 未决项：无。

### 坏实践

- 在 kernel 里对 `padCR` 做无条件补齐读，假设尾部 over-read 落在 allocator block 内；当行只有 4 个元素时越界读触发 MTE 错误。
- 只在 fp32 上验证行拷贝对齐，忽略 fp16 的 32B 量子是 16 个元素。
- 用 `clen = cr - c0` 直接作为输出 DataCopy 的 count，不检查是否为 32B 倍数。

### 误诊

- 最初以为 `padCR` 的 over-read “≤60B 在 allocator block 内”是安全的；507015 表明 DataCopy 的源范围越界会直接 fault。
- 曾把 fp16 崩溃归因于 Cast 的 round mode；实际错误发生在 DataCopy 的 burst 长度。
