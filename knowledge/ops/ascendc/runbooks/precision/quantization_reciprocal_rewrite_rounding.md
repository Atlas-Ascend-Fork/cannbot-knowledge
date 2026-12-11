---
type: Runbook
title: 量化结果差一位时检查除法改乘倒数的舍入变化
description: 在半整数边界分别检查 scale 和归一化链，避免浮点容差通过掩盖整数输出不等价。
tags: ["task.debugging", "topic.precision"]
status: draft
sources: []
created_at: "2026-11-11T03:06:30Z"
updated_at: "2026-12-03T11:14:35Z"
platforms: ["950"]
---

# 量化结果差一位时检查除法改乘倒数的舍入变化

## 适用场景

量化输出要求整数精确一致时，不能只用浮点中间值的容差来批准代数改写。`amax / 127` 与 `amax * (1/127)`、`x / scale` 与 `x * inv_scale` 都可能经过不同舍入，使整数舍入落在半整数边界两侧。

## 症状与记录

dav-3510 的量化工程中，曾出现 scale 误差仅约 1 ULP、浮点检查通过，但 INT8 输出有大量差一位。检查定位到 scale 和归一化的除法/倒数乘法路线差异；问题不能由放宽 scale 容差自动消除。

## 定位与处理

1. 固定同一组输入，逐层比较 amax、scale、归一化结果及最终整数值。
2. 分开试验 scale 计算的改写与归一化改写，一次只替换一层。
3. 构造归一化值靠近 `k+0.5` 的正负样本，保留目标舍入模式及饱和边界。
4. 若合同要求匹配参考除法，先恢复同样的算术与转换顺序；若采用近似路线，必须由合同明确允许并独立验收。

## 判别方法

在 Ascend950DT、CANN 9.1.0 的 FP32 按元素个数接口上，可将三路并排写入同一次发射的输出。一路用 `GetValue` 取出两个 FP32 标量，直接相除后用 `SetValue` 写回；一路运行默认向量 `Div`；另一路运行精确模式向量 `Div`。三路共用同一段向量 `CAST_RINT`，夹取到 [-127, 127] 后经过可精确表示这些整数的 FP16 转成 INT8。保存每路舍入前的 FP32 位型与设备最终码值。

另在 NPU 上用同一批 FP32 输入直接调用 `torch.div`，把原始商读回后逐位比较。参考码值由 CPU 对这些读回的商执行相同的最近偶数舍入和夹取。先查 scale 位型，再查商和最终码值；若还需判断倒数改写，另算物化为 FP32 的倒数乘法。

### 固定 32 个输入，采样 RINT 前后的两个值

在 Ascend950DT 的 AIV 核内，先用同一段编码函数把每路 FP32 商按最近偶数舍入、夹取到 [-127,127]，再经 FP16 转为 INT8。以下三段来自同一份已运行的设备源码。

```cpp
constexpr int32_t kCount = 32;
constexpr uint32_t kFloatBytes = kCount * sizeof(float);
constexpr AscendC::DivConfig kPrecise{AscendC::DivAlgo::PRECISION_0ULP_FTZ_FALSE};

__aicore__ inline void Encode(const AscendC::LocalTensor<float>& value,
    const AscendC::LocalTensor<float>& rounded, const AscendC::LocalTensor<float>& bounded,
    const AscendC::LocalTensor<half>& exactHalf, const AscendC::LocalTensor<int8_t>& encoded)
{
    AscendC::Cast(rounded, value, AscendC::RoundMode::CAST_RINT, kCount);
    AscendC::PipeBarrier<PIPE_V>();
    AscendC::Maxs(bounded, rounded, -127.0f, kCount);
    AscendC::PipeBarrier<PIPE_V>();
    AscendC::Mins(rounded, bounded, 127.0f, kCount);
    AscendC::PipeBarrier<PIPE_V>();
    AscendC::Cast(exactHalf, rounded, AscendC::RoundMode::CAST_RINT, kCount);
    AscendC::PipeBarrier<PIPE_V>();
    AscendC::Cast(encoded, exactHalf, AscendC::RoundMode::CAST_RINT, kCount);
    AscendC::PipeBarrier<PIPE_ALL>();
}
```

实测核执行 `InitSocState()` 后，在 UB 为 source、scale、scalarQuotient、normalized、rounded 和 bounded 各分配 32 个 FP32 元素，并为 exactHalf 和 encoded 各分配 32 个相应类型的元素。输入文件含 96 个 FP32 元素。下标 0–31 为 x，32–63 为 scale，64–95 为预计算的 FP32 倒数。本核只读取前两段，从 GM 以 DataCopy 分别搬入 source 和 scale，随后执行 `PipeBarrier<PIPE_ALL>()`。在这之后读取标量并把直接相除的商存到独立缓冲。片段保留了实测的流水同步。

```cpp
    AscendC::SetFlag<AscendC::HardEvent::MTE2_S>(0);
    AscendC::WaitFlag<AscendC::HardEvent::MTE2_S>(0);
    for (uint32_t i = 0; i < kCount; ++i) {
        const float numerator = source.GetValue(i);
        const float denominator = scale.GetValue(i);
        scalarQuotient.SetValue(i, numerator / denominator);
    }
    AscendC::SetFlag<AscendC::HardEvent::S_V>(0);
    AscendC::WaitFlag<AscendC::HardEvent::S_V>(0);
    AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(0);
    AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(0);
```

同一核接着计算两个向量输出。循环直接选择各路的商，随后调用上面的 Encode。`yValue` 和 `yCode` 分别是 `GlobalTensor<float>` 和 `GlobalTensor<int8_t>`；Host 为 `__gm__ uint8_t* output` 单独分配 480 字节的对齐 GM 空间。槽 0、1、2 的起址偏移是 0、160、320 字节。每槽保存 128 字节 FP32 和 32 字节 INT8，两类起址均按 32 字节对齐；完成上一轮搬出后再复用暂存区。

```cpp
    for (uint32_t mode = 0; mode < 3; ++mode) {
        // Mode 0 records device scalar division, mode 1 records default vector division.
        // Mode 2 is the delivered value; the injected source changes only this Div call.
        if (mode == 1) {
            AscendC::Div(normalized, source, scale, kCount);
        } else if (mode == 2) {
            AscendC::Div<float, kPrecise>(normalized, source, scale, kCount);
        }
        auto result = mode == 0 ? scalarQuotient : normalized;
        AscendC::PipeBarrier<PIPE_V>();
        Encode(result, rounded, bounded, exactHalf, encoded);
        AscendC::SetFlag<AscendC::HardEvent::V_MTE3>(0);
        AscendC::WaitFlag<AscendC::HardEvent::V_MTE3>(0);
        uint32_t pos = mode * (kFloatBytes + kCount * sizeof(int8_t));
        yValue.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(output + pos), kCount);
        yCode.SetGlobalBuffer(reinterpret_cast<__gm__ int8_t*>(output + pos + kFloatBytes), kCount);
        AscendC::DataCopy(yValue, result, kCount);
        AscendC::DataCopy(yCode, encoded, kCount);
        AscendC::SetFlag<AscendC::HardEvent::MTE3_V>(0);
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_V>(0);
    }
```

Host 等待核所在的流完成，再将 480 字节从设备拷回。以下 Python 片段可直接保存为 `read_slot.py`。依次传入设备输出文件、同输入的 32 项 NPU torch.div 原始 FP32 文件和样本下标；输出三路舍入前位型、设备 INT8、参考商和按最近偶数舍入再夹取的参考码。

```python
import struct
import sys
from pathlib import Path

device = Path(sys.argv[1]).read_bytes()
torch_fp32 = Path(sys.argv[2]).read_bytes()
i = int(sys.argv[3])
assert len(device) == 480 and len(torch_fp32) == 128 and 0 <= i < 32
ref_bits = struct.unpack_from("<I", torch_fp32, 4 * i)[0]
ref = struct.unpack_from("<f", torch_fp32, 4 * i)[0]
for slot, name in enumerate(("scalar", "default", "output")):
    bits = struct.unpack_from("<I", device, slot * 160 + 4 * i)[0]
    code = struct.unpack_from("<b", device, slot * 160 + 128 + i)[0]
    print(name, f"{bits:08x}", code, f"{ref_bits:08x}", max(-127, min(127, round(ref))))
```

十进制组触发点（下标 2）的注入版原始输出如下。每行最后两列分别是 NPU 返回的商、CPU 从该商算出的参考码。正式输出恢复精确 Div 后，`output` 行变为 `output 3f000001 1 3f000001 1`。

```text
scalar 3f000001 1 3f000001 1
default 3f000000 0 3f000001 1
output 3f000000 0 3f000001 1
```

## 修复对照

本例的目标是匹配 NPU `torch.div` 读回。两个设备诊断分支和后续 RINT 均固定，正式输出只切换直接除法的精度配置，`kPrecise` 取 `DivAlgo::PRECISION_0ULP_FTZ_FALSE`。

```diff
- AscendC::Div(normalized, source, scale, kCount);
+ AscendC::Div<float, kPrecise>(normalized, source, scale, kCount);
```

## 验证信号

每组 32 项，正常、注入默认精度、恢复精确模式三版均成功退出。两份正确版的运行制品逐字节相同。

- 十进制 scale 的半整数与相邻位型中，默认 Div 有 3 个 FP32 商各偏 1 ULP。输入 `0x3c75c290`、scale `0x3cf5c28f` 时，默认商 `0x3f000000` 恰为 0.5，设备 RINT 得 0；设备标量商、精确向量商和 NPU torch.div 都是 `0x3f000001`，两条设备路径的 INT8 均为 1。三版正式输出错码数为 0 → 1 → 0。（来源平台：950；证据等级：tool_observed）
- 夹取边缘组的默认商有 2 项各偏 1 ULP，二的幂 scale 组的各路商逐位相同，两组最终错码数均为 0 → 0 → 0。跨三组共 96 项，设备标量和精确向量的 FP32 商全部匹配 NPU torch.div 读回。（来源平台：950；证据等级：tool_observed）
- 同输入另测 FP32 乘预计算倒数，十进制组有 6 个 INT8 码值改变，与默认直接除法改变的那 1 项没有重合。这两种原因可以按错值位置区分。（来源平台：950；证据等级：artifact_verified）

## 验证边界

同时报告 scale 的误差和整数 mismatch 数，覆盖全零行、量化极值和尾块；零 scale、NaN/Inf 的处理依接口合同单独确认。不能把一次整数输出通过推广到全部值域。这组 950DT 读回只覆盖上述有限 FP32 输入和 RINT 规则。A2/V220 的标量与 MemBase Div 仍需在相应平台取同输入实测；性能收益未测。

相关：[补偿行量化](grouped_swiglu_exact_int8_compensated_row_quantization.md)涉及更完整的数值链；本卡定位直接除法精度配置及倒数改写造成的舍入差异。
