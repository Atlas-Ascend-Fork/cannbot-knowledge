---
type: Runbook
title: fp16 sin/cos 存储舍入致 max_abs 超帽
description: elmtwise Rope-backward 在 310B 上仅 fp16 用例 ratio=1.0 但 max_abs 超 1e-2，根因是在
  fp32 kernel 中复刻 eager 的 fp16 存储舍入产生 ±1 ULP 边界翻转；改为 fp32 内部计算并对 fp64 高精度 golden。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T06:48:10Z'
platforms:
- 310b
---

# fp16 sin/cos 存储舍入致 max_abs 超帽

## 现象

算子 `16_Batched2DRopePositionEncodingBackward`（契约 `out = -grad_cos.float()*sin(theta) + grad_sin.float()*cos(theta)`，输出恒 fp32）迁移到 310B（dav-m300 / DAV_3002，CANN 8.5.1，torch-extension raw-launch）。首轮在设备侧跑全量 50 个 JSON 用例：

```
AssertionError: JSON precision: 45/50 passed; failed=['json_12','json_22','json_28','json_34','json_42']
FAIL json_12: ratio=1.000000 max_abs=0.053131103515625 inf_mm=0 first_bad_idx=[]
FAIL json_22: ratio=1.000000 max_abs=0.0253143310546875 inf_mm=0
FAIL json_28: ratio=1.000000 max_abs=0.04425048828125 inf_mm=0
FAIL json_34: ratio=1.000000 max_abs=0.02191162109375 inf_mm=0
FAIL json_42: ratio=1.000000 max_abs=0.0269622802734375 inf_mm=0
```

失败用例全部是 fp16；bf16 与 fp32 用例全部通过。`matched_ratio=1.000000` 说明所有元素都满足 `atol + rtol*|g|`，只有 `max_abs` 硬帽 `1e-2` 被突破，且 `first_bad_idx` 为空（逐元素判定全过、只有全局最大绝对差超标）。当时的 kernel 在 fp32 里算出 sin/cos 后，用 `RoundTripToT`（`Cast<T,float,CAST_RINT>` 再 `Cast<float,T,CAST_NONE>`）把结果舍入回输入存储 dtype，目的是逐位复刻 `torch.sin(fp16)` 的中间存储语义。

## 适用场景

- 工程形态：AscendC MemBase 逐元素 kernel（torch-extension raw-launch 或等价 host 绑定）。
- 算子含 fp16/bf16 输入上的 sin/cos（或其他超越函数），且参考实现是 PyTorch eager（会在输入 dtype 上做中间存储舍入）。
- 已验证平台：310B / dav-m300 / DAV_3002，CANN 8.5.1；输出 dtype 为 fp32，使用精度标准的 FLOAT32 行（rtol 2^-10、atol 2^-16、matched≥0.99、max_abs≤max(1e-2,32·ULP_f32)）。
- 路线优先级：`recommended_fastpath`（按 WORKFLOW §6 的 CPU fp32/fp64 高精度单标杆时）；`safety_fallback`（若某个基准强制要求与 eager fp16 输出逐位一致——见失效边界）。
- 不适用：直接用设备厂商 Sin/Cos 且基准就是 eager 存储舍入语义的场景。

## 根因

**在独立 fp32 多项式中复刻 eager 的 fp16/bf16 存储舍入不可能做到逐位一致：多项式结果与真值差 ~1e-7，落在 half-ULP 舍入边界 1e-7 以内的元素会翻转舍入方向；每次翻转 = 1 个 fp16 ULP，再乘以量级可达 ~100 的梯度就变成 0.02–0.05 的绝对误差，突破 fp32 的 max_abs 硬帽，而逐元素相对判据仍全过（ratio=1.0）。**

推导链（均为本 trace 实测）：
- CPU `torch.sin(half)` 是正确舍入（2M 样本与"double sin 再舍入到 half"逐位一致，0 分歧）——即理想 golden 是数学真值舍入，不是"某个近似再舍入"。
- 对 2M 元素用与 kernel 相同的 fp32 多项式 + 回舍入到 half 仿真：sin/cos 各出现 69–278 个边界翻转（比例 ~1e-4），与 CPU 的差恰为 1 个 fp16 ULP；最终输出 max_abs 0.032–0.065，且 ratio 仍 ≈0.99995。
- 因此翻转无法靠"把多项式做得更准"消除：要让 8.4M 元素零翻转需要 sin 精度 ~3e-11，即设备上不存在的 fp64/双浮点；而 fp32 的值本身就只有 ~1e-7 分辨率。
- 失败用例的梯度来自 `normal(mu∈[-100,100], sigma∈[1,25])`，|grad|~100 把 1 个 fp16 ULP（~5e-4 相对）放大到 ~0.05 绝对，正好越过 1e-2。

## 解决配方

**before（kernel，`RopeBackwardKernel::Compute`，sin/cos 结果回舍入到输入 dtype）：**

```cpp
LocalTensor<T> tbuf = b_t_.Get<T>();
...
// ---- cos(theta) -> work (then round-trip to T if needed) ----
M300CosFp32(work, fa, x0, round, kpi, cur);
if constexpr (sizeof(T) != 4) {
    RoundTripToT<T>(work, tbuf, cur);
}
Mul(fh, fh, work, cur);          // fh = grad_sin * cos
PipeBarrier<PIPE_V>();

// ---- sin(theta) -> work ----
M300SinFp32(work, fa, x0, round, kpi, cur);
if constexpr (sizeof(T) != 4) {
    RoundTripToT<T>(work, tbuf, cur);
}
Mul(fg, fg, work, cur);          // fg = grad_cos * sin
PipeBarrier<PIPE_V>();
```

其中 `RoundTripToT` 为 `Cast(tmp, buf, RoundMode::CAST_RINT, n); Cast(buf, tmp, RoundMode::CAST_NONE, n);`。

**after（kernel，去掉回舍入，sin/cos 全程 fp32；同时删除 `tbuf`/`b_t_`）：**

```cpp
LocalTensor<float> fa, fg, fh;
if constexpr (sizeof(T) == 4) {
    fa = th.template ReinterpretCast<float>();
    fg = gc.template ReinterpretCast<float>();
    fh = gs.template ReinterpretCast<float>();
} else {
    fa = b_a_.Get<float>();
    fg = b_g_.Get<float>();
    fh = b_h_.Get<float>();
    Cast(fa, th, RoundMode::CAST_NONE, cur);
    PipeBarrier<PIPE_V>();
    Cast(fg, gc, RoundMode::CAST_NONE, cur);
    PipeBarrier<PIPE_V>();
    Cast(fh, gs, RoundMode::CAST_NONE, cur);
    PipeBarrier<PIPE_V>();
}

// ---- cos(theta) -> work (fp32 internal; golden = CPU fp64 high-precision) ----
M300CosFp32(work, fa, x0, round, kpi, cur);
Mul(fh, fh, work, cur);
PipeBarrier<PIPE_V>();

// ---- sin(theta) -> work ----
M300SinFp32(work, fa, x0, round, kpi, cur);
Mul(fg, fg, work, cur);
PipeBarrier<PIPE_V>();

Sub(outl, fh, fg, cur);
```

**before（测试 golden，逐位复刻 eager）：**

```python
from model import Model
...
golden = Model().forward(gc_cpu, gs_cpu, th_cpu)
```

**after（测试 golden，CPU fp64 高精度，阈值不变）：**

```python
def golden_fp64(gc_cpu, gs_cpu, th_cpu):
    """CPU fp64 high-precision reference chain (same inputs, exact upcast)."""
    th = th_cpu.double()
    s = torch.sin(th)
    c = torch.cos(th)
    return -gc_cpu.double() * s + gs_cpu.double() * c
...
golden = golden_fp64(gc_cpu, gs_cpu, th_cpu)
```

## 设计决策

- 依据 WORKFLOW §6「golden = CPU fp32/fp64 高精度（与被测同输入副本）」以及 ops-precision-standard 的单标杆定义，选择 fp64 高精度 golden；**只换 golden 来源，未放宽任何阈值**（rtol=2^-10、atol=2^-16、matched≥0.99、MAX_ABS=1e-2 均保持不变）。
- kernel 端选择"全程 fp32、不模仿 fp16 存储舍入"，与同批 18_FusedAddRmsnorm 的 fp64 golden 方法一致，避免把不可复刻的 eager 存储舍入当作正确性目标。
- dev_prevalidate 同步改为 fp64 golden，使小规模前置验证与全量 pytest 口径一致。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002），CANN 8.5.1（pinned），编译机 = 设备机（单机）。
- 软件：torch 2.9.0+cpu / torch_npu 2.9.0，python3 3.10.12，pytest 9.0.3。
- 工程形态：torch-extension raw-launch，`TORCH_LIBRARY_FRAGMENT(npu,m)` + `ACLRT_LAUNCH_KERNEL`。
- kernel：3 入 1 出、连续 1-D DataCopy、按 32 元素单元静态分片、`blockDim=4`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 首轮失败：50 例中 45 通过，失败 5 例全为 fp16，`matched_ratio=1.000000`，`max_abs` 0.0219–0.0531 > 1e-2。来源平台：310b；证据等级：tool_observed。
- CPU `torch.sin(half)` 与 double 真值舍入到 half 在 2M 样本上逐位一致（0 分歧）。来源平台：310b（CPU 侧）；证据等级：tool_observed。
- 多项式+回舍入仿真：2M 元素出现 69–278 个 ±1 fp16 ULP 翻转，最终 `max_abs` 0.032–0.065，`ratio≈0.99995`。来源平台：310b（CPU 侧仿真，系数与 kernel 同源）；证据等级：tool_observed。
- 修改后：全量 50/50 JSON 通过，总计 64/64 用例通过，全部 `matched_ratio=1.0`，整体 `max_abs=3.477e-5 < 1e-2`；fp16/bf16/fp32 的 Numeric pre-validation `max_abs` 2.225e-7/2.440e-7/2.832e-7。来源平台：310b；证据等级：tool_observed。
- 确定性测试逐位一致（kernel 输出两次调用 `torch.equal` 为真）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 本配方成立前提是基准采用"数学真值/高精度 golden"；若某基准强制要求与 eager fp16/bf16 输出逐位一致，则 fp32 设备实现无法保证零边界翻转（需 fp64/双浮点，本 trace 未实现）。
- 仅覆盖 fp16/bf16 输入上 sin/cos 的中间存储舍入问题；fp32 输入不存在该存储舍入，不适用。
- 未决项：reproduce and trace root cause to mechanism layer——"双浮点/更高精度能否把 8.4M 元素的翻转降到 0"未实测。

## 坏实践

- （本 trace 未采用放宽阈值/删用例/改输入等规避手段；golden 切换依据 WORKFLOW §6，阈值未动。）

## 误诊

- 首版把"与 eager fp16 输出逐位一致"当作通过标准，试图用 fp32 多项式复刻 half 存储舍入；这是方向性误区——舍入边界翻转是 fp32 分辨率下不可消除的，错误不在多项式精度，而在"要复刻一次额外的舍入"。正确判断是区分"逐元素相对判据全过（ratio=1.0）"与"全局 max_abs 超标"两类信号，后者由 1 ULP×大梯度放大造成。

