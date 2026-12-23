---
type: "Runbook"
title: adv_api激活在fuse核静默空返回
description: CANN9.0的Sigmoid/Tanh实现遇ASCEND_IS_AIC直接return；fuse核需基础原语展开。
tags: [task.debugging, topic.precision, topic.implementation.api_layer.high_level_api]
status: stable
sources: []
created_at: '2026-11-18T15:10:34Z'
updated_at: '2026-11-18T15:10:34Z'
platforms: [310p]
---

# adv_api激活在fuse核静默空返回

## 适用场景
- 工程形态：310P fuse-core 上执行的 AscendC 融合向量 kernel，count-form 激活。
- API 路径：adv_api `Sigmoid/Tanh` 头文件检查；基础 `Muls/Exp/Adds/Div` 替代。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200 / NpuArch 2002），CANN 9.0.0；frontmatter 仅登记 `310p`。
- 适用粒度：`platform_wide`。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：其他 adv_api 激活和其他 CANN 版本需逐个检查；不能把本结论外推到全部 API。

## 现象
在 LSTM 门控融合核中，GEMM 和搬运探针已逐项对拍，Sigmoid/Tanh 的输出却仍表现为陈旧 UB，继续修改数据布局不会改变结果。检查实际安装的 CANN 头文件后，`SigmoidImpl` 的两个入口都在计算前执行 `if ASCEND_IS_AIC { return; }`。

## 判别方法
第一步不是再改数值，而是对实际头文件做探针：定位 `sigmoid_common_impl.h`，查看 `SigmoidImpl` 的 `ASCEND_IS_AIC` 分支；本 trace 的工具输出完整显示该 early return。随后用下面两个基础原语函数做对照实现。

```cpp
__aicore__ inline void Sigm(LocalTensor<float>& dst, LocalTensor<float>& src,
                                LocalTensor<float>& t, LocalTensor<float>& one, int32_t n)
    {
        Muls(t, src, -1.0f, n);
        PipeBarrier<PIPE_V>();
        Exp(t, t, n);
        PipeBarrier<PIPE_V>();
        Adds(t, t, 1.0f, n);
        PipeBarrier<PIPE_V>();
        Div(dst, one, t, n);
        PipeBarrier<PIPE_V>();
    }

__aicore__ inline void Tnh(LocalTensor<float>& dst, LocalTensor<float>& src,
                               LocalTensor<float>& t, LocalTensor<float>& one, int32_t n)
    {
        Muls(t, src, -2.0f, n);
        PipeBarrier<PIPE_V>();
        Exp(t, t, n);
        PipeBarrier<PIPE_V>();
        Adds(t, t, 1.0f, n);
        PipeBarrier<PIPE_V>();
        Div(dst, one, t, n);
        PipeBarrier<PIPE_V>();
        Muls(dst, dst, 2.0f, n);
        PipeBarrier<PIPE_V>();
        Adds(dst, dst, -1.0f, n);
        PipeBarrier<PIPE_V>();
    }
```

## 根因
310P fuse-core 的编译宏使 `ASCEND_IS_AIC` 为真，库激活在融合核中直接返回且没有运行时错误；目的 UB 因此保留旧值。`sigmoid.h` 的外层架构包含 2002 并不意味着内层实现会在 fuse-core 执行。

## 设计决策
用 `sigmoid(x)=1/(1+exp(-x))` 和 `tanh(x)=2σ(2x)-1` 的基础原语展开，选择 `Div` 而非精度不同的 Reciprocal；不把“头文件支持 2002”当作运行时可用证明。路线为 `recommended_fastpath`。

## 系统信息
CANN 9.0.0 / Ascend310P3；实际检查文件为 `impl/adv_api/detail/activation/sigmoid/sigmoid_common_impl.h`，替代实现位于 `lstm_310p_impl.h`。

## 预防
- 融合核调用 adv_api 前检查实现体内的 `ASCEND_IS_AIC`，不只看接口架构门。
- 对陈旧 UB 输出做“调用前后同一缓冲区”判别，区分未执行与公式错误。
- 替代公式需重新做精度和非有限检查。

## 验证信号
来源为同一 LSTM 门控调试中的头文件探针与基础原语替代实验。
- 工具输出明确显示 `SigmoidImpl` 在 `ASCEND_IS_AIC` 下直接返回（来源平台：310p；证据等级：tool_observed）。
- 调用库激活时输出保持陈旧 UB 并伴随非有限扩散（来源平台：310p；证据等级：tool_observed）。

## 失效边界
本卡只覆盖实测的 Sigmoid/Tanh 与 CANN 9.0.0 fuse-core 组合。未决项：其他 adv_api 必须逐个头文件和上板确认。其他平台未验证，推断可迁移。

## 坏实践
仅因接口头文件把 2002 列入架构集合就假定实现会运行；库函数静默 return 时反复修改搬运和容差。

## 误诊
曾把不变性归因于 GM→UB 步长、队列同步和 Cast；这些独立问题修复后仍存在的不变性才由实现体 early return 统一解释。

---

## 本 trace 增量：m200 adv_api SoftMax 编译通过但静默不写

### 现象

在 Ascend310P3 上运行包含 `adv_api/activation/softmax.h` 的 AscendC Router kernel 时，构建和启动没有错误，输出 value 却呈现未初始化 UB 的“合理数值”，全量精度仅少数用例通过，部分 ID 也因输入键异常而错误。继续检查安装头文件发现，目标使用的 `SoftMax` 公共重载进入函数体后立即执行 `if ASCEND_IS_AIC { return; }`，不会调用实现体。

### 适用场景

- 工程形态：dav-m200 fuse/AIC 编译路径的 AscendC kernel 直调。
- API 路径：`adv_api::SoftMax` 及同类高层激活包装；基础 `Sub/Exp/Mul` 替代路径。
- 验证过的平台与 CANN 版本：Ascend310P3 + CANN 9.0.0。
- 适用粒度：`platform_wide`，仅限已核对该 SDK 头文件的 fuse/AIC 路径。
- 路线优先级：`recommended_fastpath`：先用头文件判别，确认守卫后走基础原语。
- 不适用/未验证场景：2201 AIV、其它 CANN 版本、未检查头文件的 SoC；这些环境未验证，推断不可直接套用。

### 判别方法

触发条件是高层激活调用可编译但目的 UB 保持旧值。对安装 SDK 执行精确头文件检索，而不是继续调 tiling：

```bash
grep -n -A18 'SoftMax(const LocalTensor<T>& dstTensor, const LocalTensor<T>& srcTensor' \
  /usr/local/Ascend/cann-9.0.0/aarch64-linux/asc/include/adv_api/activation/softmax.h
```

工具读回的完整目标重载如下，保留了真实守卫与实现调用关系：

```cpp
template <typename T, bool isReuseSource = false, bool isBasicBlock = false,
    const SoftmaxConfig& config = SOFTMAX_DEFAULT_CFG>
__aicore__ inline void SoftMax(const LocalTensor<T>& dstTensor, const LocalTensor<T>& srcTensor,
    const SoftMaxTiling& tiling, const SoftMaxShapeInfo& softmaxShapeInfo = {})
{
    if ASCEND_IS_AIC {
        return;
    }
    TRACE_START(TraceId::SoftMax);
    SoftMaxImpl<T, isReuseSource, isBasicBlock, config>(dstTensor, srcTensor, tiling, softmaxShapeInfo);
    TRACE_STOP(TraceId::SoftMax);
}
```

原始观测还包括初版全量比对的 `PASS=9`、`FAIL=41`，以及 value 的 NaN 掩码不一致和大面积 mismatch。解释：该 target 的编译路径使 `ASCEND_IS_AIC` 为真，公共包装是编译兼容的空操作，不是数值实现。

### 解决配方

不要通过改期望或忽略 value 叶来放行。用基础向量原语完成 `exp(x-max)`、行和及倒数乘法，并在标量行归约与向量运算之间显式同步。实际替换的完整 softmax 因果段如下（从终版写入快照逐字恢复）：

```cpp
        /* Hand-rolled FP32 softmax (adv_api SoftMax is a silent no-op on the
         * m200 fuse core). Batched: scalar max pass, vector sub/exp passes,
         * scalar sum pass, vector multiply by reciprocal. */
        for (int32_t r = 0; r < rows; ++r) {
            float rowMax = src.GetValue(r * srcK_);
            for (int32_t j = 1; j < n_; ++j) {
                const float v = src.GetValue(r * srcK_ + j);
                if (v > rowMax) {
                    rowMax = v;
                }
            }
            rowMax_.SetValue(r, rowMax);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t r = 0; r < rows; ++r) {
            Sub(expWork[r * srcK_], src[r * srcK_], rowMax_.GetValue(r), srcK_);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t r = 0; r < rows; ++r) {
            Exp(expWork[r * srcK_], expWork[r * srcK_], srcK_);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t r = 0; r < rows; ++r) {
            float rowSum = 0.0f;
            for (int32_t j = 0; j < n_; ++j) {
                rowSum += expWork.GetValue(r * srcK_ + j);
            }
            rowSum_.SetValue(r, rowSum);
        }
        PipeBarrier<PIPE_ALL>();
        for (int32_t r = 0; r < rows; ++r) {
            Mul(prob[r * srcK_], expWork[r * srcK_], 1.0f / rowSum_.GetValue(r), srcK_);
        }
        PipeBarrier<PIPE_ALL>();
```

### 设计决策

选择基础原语手搓而非继续调用高层包装，因为头文件直接证明后者在该编译路径无实现。按“标量行 max → 向量 Sub/Exp → 标量行 sum → 向量 Muls”分阶段，避免把 S↔V 可见性依赖隐含在单次调用里。当前路线是正确性优先的 fastpath；后续可向量化行归约，但必须重新验证精度和同步。

### 系统信息

- SDK：`/usr/local/Ascend/cann-9.0.0`。
- 头文件：`adv_api/activation/softmax.h`。
- kernel：`kernel/op_kernel/router.cpp`。
- 验证：冻结 CPU golden、同一候选 DSO 的全量 eco 输出比对。

### 预防

- m200 fuse/AIC 目标使用 adv_api 前，先读公共 wrapper 的函数体，不能只看 API 声明和编译结果。
- 给目的 UB 写入已知 sentinel，运行后先检查是否发生写回，可区分 no-op 与数值误差。
- 同类激活包装应逐一核对，不能由 SoftMax 的可用于否推断整个 SDK。

### 验证信号

证据来自安装头文件读取和 Ascend310P3 上的两轮全量精度比对。

- 初版工具汇总为 `PASS=9`、`FAIL=41`，value 叶出现 NaN 掩码不一致及大面积 mismatch（来源平台：310p；证据等级：tool_observed）。
- 基础原语替换并继续修复另一个独立 fp16 收缩缺陷后，同一冻结真值的全量比对为 `PASS=50`、`FAIL=0`，ID 严格相等也全部通过（来源平台：310p；证据等级：artifact_verified）。该终态不是 SoftMax 单变量的独立消融，归因还由上述头文件 no-op 守卫闭合。

### 失效边界

只对本 SDK 的 m200 fuse/AIC 编译路径成立。其它激活、其它 target 宏和其它 CANN 版本必须重新读头文件并上板探针。未决项：将手搓行归约进一步优化时，需要独立评估 S↔V 同步成本及精度，不把当前实现当性能上限。

### 坏实践

把“编译通过 + 无运行时错误”当成 API 已执行，或把 stale UB 当成普通浮点误差去放宽容差。也不能用全量终态单独证明三个同批修复中的任意一个；本卡的关键单点证据是实际 wrapper 的提前返回。

### 误诊

最初将 value 异常与 ID 异常统一归为 TopK 顺序或 tiling 错误。该假设无法解释公共 `SoftMax`  wrapper 的 `ASCEND_IS_AIC` 空返回，且会延误对输入 Cast 与尾块搬运两个独立根因的拆分。
