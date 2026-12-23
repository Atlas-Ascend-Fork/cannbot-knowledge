---
type: "Runbook"
title: "310P FP32 精度判定：rtol 主判据、K=1 探针与 fp16 指纹"
description: "310P FP32 精度路线判定链：主判据是 rtol=2^-10（单 hi limb 必挂）、K=1 探针区分输入舍入与累加顺序、fp16 指纹/eager-parity 门判断单链是否足够、最终输出逐案引擎矩阵避免过度补偿。"
tags: [task.testing, task.debugging, topic.precision, topic.compute.elementwise.type_conversion, topic.attention]
status: stable
sources:
  - resource: https://gitcode.com/Ascend/op-plugin/blob/80fed808369177247c42095b345160a1ecee432d/docs/zh/custom_APIs/torch_npu-npu/torch_npu-npu-matmul-cubeMathType.md
    role: primary
  - resource: https://gitcode.com/Ascend/op-plugin/blob/80fed808369177247c42095b345160a1ecee432d/docs/zh/custom_APIs/torch_npu-npu/torch_npu-npu-conv-allow_hf32.md
    role: constraint
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310p"]
---

# 310P FP32 精度判定：rtol 主判据、K=1 探针与 fp16 指纹

## 现象

在 Ascend310P3 上优化 WeightedPermuteMLP 的 GEMM 时，已测到权重流式 GEMM 贴住 DRAM 带宽（90–105 GB/s），而权重是 hi+lo 两个 fp16 limb = 4 B/参数，与参考实现的 fp32 权重等量，没有字节优势。为了减半权重流量，尝试“只流 hi limb”：给 `Gemm3V2` 加 `nseg` 参数（`kExt = kc·nseg`，A 段源从 `[hi,hi,lo]` 变为 `[hi]`，B 段源从 `[hi,lo,hi]` 变为 `[hi]`），新增 `gemm3v2n1` op（不改已交付 8 个 op 的 schema），把六个 GEMM 调用点切到单 limb。这等价于 310P cube 的原生模式：fp16 操作数 + fp32 累加。

上板探针结果：`max_abs_error` 约 9.97e-4～1.07e-3，**远小于**当时以为的门限 1e-2；但 `matched_ratio` 只有 **0.763 / 0.773**，不通过（要求 ≥0.99）。起初 agent 把判据读成“max_abs ≤ 1e-2 即通过”，因此对失败感到意外。

进一步核对冻结的验证器 `records/verification_ascendc_contract.py` 后确认：生态开源精度标准对 float32 输出是**两条 AND**：

```text
① |actual-golden| <= atol + rtol*|golden|       (rtol=2^-10, atol=2^-16, matched_ratio>=0.99)
② |actual-golden| <= max(1e-2, 32*ULP(|golden|))   (绝对上限)
```

1e-2 只是第二条的绝对上限，主判据是第一条的相对容差。小幅值元素的实际允许误差只有 `1.5e-5 + 9.77e-4·|g|`，单 limb 的 ~2e-3 相对误差超限，约 24% 的元素失败。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

在 Ascend310P3 上做 torch eager 小算子组合与 CPU 高精度参考的对齐时，原生 FP32 Matmul 的输出出现稳定的约 `1e-4` 量级相对误差。FusionAttention 组合路径中的两个原始 FP32 输入用例未通过逐元素匹配，工具原始输出为：

```text
case  34: FAIL [fallback]  max_abs=1.071e-01 rel2=4.206e-03 matched=0.97021
case  44: FAIL [fallback]  max_abs=2.096e-01 rel2=4.694e-03 matched=0.91424
```

此时不能直接把误差归因于大 K 累加顺序，也不能通过把 FP32 输出改按更宽容差判定来当作修复。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

在为 310P 的 Conv2d 选择 cube 精度路线时，设计可能把精度门理解成 CPU 绝对真值门，进而在测量前引入 hi/lo 补偿链。实际工程使用 eager-parity：先分别比较候选实现和 eager 参考与 fp64 结果的误差，再判断候选误差是否落在 eager 的既有误差包络内。需要回答的是“fp16 输入舍入、fp32 累加的路线是否已经满足该门”，而不是预设它一定不足。

### 补充案例：阶段截断误差须按最终输出逐案判定

在 Ascend310P3 的 SKAttention 移植中，早期 stage bisect 测得原生 fc 有非零 `bad_frac`，于是初版对所有 fc 采用三项 limb。后续优化前没有直接接受这个局部结论，而是把 native、两种两项形式和三项形式放入完整网络，对最终 V 做逐案 eco 矩阵。结果显示：廉价 Conv 路径在全部用例上仍失败，但原生 fc 与保留 bias 的一种两项 fc 在最终输出上均通过；初版的全量三项 fc 属于过度设计。

## 适用场景

- 工程形态：kernel 直调 / 自定义 GEMM；精度验收。
- API 路径：生态开源精度标准（`verification_ascendc_contract.py` 的 `_check_accuracy_eco`、`_ECO_TOLS`）；fp16 limb 拆分 + fp32 累加。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0。
- 适用粒度：`platform_wide`（精度契约判定）。
- 路线优先级：`banned`（在 float32 输出的生态契约下，不要用单 fp16 limb 权重来换带宽）。
- 明确不适用/未验证场景：若验收契约只有绝对容差（例如 `max_abs ≤ 1e-2`）或输出 dtype 是 fp16/bf16，单 limb 可能可用；未验证。其他平台的 eco 阈值表可能不同，以真源为准。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

- 工程形态：torch eager 原生 Matmul、小算子组合实现及 NPU 对 CPU 的精度诊断；不是 AscendC kernel 直调或 ACLNN 规格结论。
- API 路径：`torch.matmul` / `@`、`torch_npu.npu.matmul.cube_math_type`，以 CPU `float64` Matmul 为参考；后续交叉验证使用组合实现中的 vector FP32 broadcast-mul + sum。
- 验证过的平台与版本：Ascend310P3（注册平台 `310p`）、CANN 9.0.0、torch 2.9.0+cpu、torch_npu 2.9.0.post2.dev20260410。
- 适用粒度：`same_operator`，仅覆盖该软件栈上的 eager FP32 Matmul 输入舍入诊断。
- 路线优先级：`recommended_fastpath`，先用 K=1 探针区分输入表示误差与累加误差，再决定是否替换计算路径。
- 不适用或未验证场景：FP32 Conv、其他 CANN/torch_npu 版本、其他芯片、具体原生 kernel 指令与累加器实现，以及 eager-parity 门下的路线合法性。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

- 工程形态：torch eager Conv2d 的精度路线预审与上板复核。
- API 路径：`torch_npu.npu.matmul.cube_math_type`、`torch_npu.npu.conv.allow_hf32`、CPU fp64 golden、fp16 输入舍入模拟。
- 验证过的平台与版本：Ascend310P3（dav-m200，注册值 `310p`），CANN 9.0.0，torch_npu 2.9.0。
- 适用粒度：`exact_task`，仅覆盖本 Conv2d 精度门和输入分布。
- 路线优先级：`recommended_fastpath`——先检查配置并运行指纹探针，再决定是否引入补偿链。
- 不适用场景：matmul/bmm 的同结论、输入超过 fp16 有限量程，以及其他 CANN/torch_npu 组合。原 eager-parity 预审与新增 CPU eco 三段 fallback 是不同验收门，选用条件见各段。

### 补充案例：阶段截断误差须按最终输出逐案判定

- 工程形态：Torch-NPU 完整模型精度验收与引擎降级决策，尤其包含 softmax/normalization 的 attention 链。
- API 路径：逐案 engine census、最终输出 eco matched ratio、局部偏差与最终偏差的联合判别。
- 验证过的平台与 CANN 版本：Ascend310P3 + CANN 9.0.0。
- 适用粒度：`operator_family`，限先定义精确基准臂再比较完整输出的模型。
- 路线优先级：`recommended_fastpath`：先 census 后删减高精度路径。
- 不适用/未验证场景：只验证中间 tensor 而没有最终真值、不同下游链、非确定性引擎。

## 根因

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

本次 FP32 eager Matmul 对齐失败的主要误差在累加之前已经可见，其 K=1 指纹与输入被单次舍入到 FP16 相一致，而不是由大 K 累加顺序单独造成。

### 补充案例：阶段截断误差须按最终输出逐案判定

中间 stage 的 `bad_frac` 与最终 eco 结果不是同一观测量。后续 `fcs → softmax(dim=0) → weighted-sum` 可能把部分上游乘法截断扰动压到最终容差以内，因此原生 fc 可以满足最终门；但 Conv 的误差在本网络中没有被同样消除。另一个对照臂还表明，删除带 bias 的 limb 项会造成更大 logit 偏移，不能把“保留 bias 的两项形式通过”泛化为“任意两项形式都通过”。

## 判别方法

**触发**：想把 fp32 权重/激活量化到单 fp16 limb、或想用 bf16/fp16 权重换带宽，且验收用生态 float32 契约。

**契约阈值**（逐字取自工具输出）：

```python
# (rtol, atol, max_abs_error_limit)
_ECO_TOLS = {
    "float16": (2 ** -9, 2 ** -9, 1e-1),
    "bfloat16": (2 ** -6, 2 ** -6, 1e-0),
    "float32": (2 ** -10, 2 ** -16, 1e-2),
    ...
}
_ECO_MATCHED_RATIO = 0.99
_ECO_ULP_FACTOR = 32.0
```

**逐元素允许误差**：

```text
tol = 2^-16 + 2^-10·|golden| = 1.526e-5 + 9.766e-4·|golden|
```

对 |golden|≈0.5 的元素，tol ≈ 5.04e-4。fp16 的尾数是 10 位，单次量化相对误差上限约 `2^-11 = 4.883e-4`；把激活与权重都量化后，乘积的相对误差约 `2·4.883e-4 ≈ 9.77e-4`（一阶），再叠加 K 长累加的误差累积，实测相对误差约 `2e-3`。于是：

```text
单元素通过率 ≈ P(|rel_err| ≤ 4.9e-4/|g|) 的对偶
观测 matched_ratio = 0.763 与 0.773（两个不同规模的用例）
```

也就是说约 24% 的元素超过相对容差；`max_abs_error≈1e-3` 虽小于 1e-2 的绝对上限，但主判据不通过。

**CPU 预判探针**（可执行，verbatim；先用 fp16 量化模拟 cube 的“fp16×fp16 乘积 + fp32 累加”，再用正确的 eco 规则算 matched_ratio）：

```python
#!/usr/bin/env python3
"""CPU answer to: does a hi-limb-only GEMM (fp16 operands, fp32 accumulate)
pass the frozen eco precision standard?

Emulates the cube exactly: fp16 x fp16 products with fp32 accumulation is
matmul(x.half().float(), w.half().float()) in fp32, since an fp16 x fp16
product is exact in fp32.  Compares against the fp32 golden with the eco rule
(|diff| <= max(1e-2, 32*ULP(|golden|)), matched_ratio >= 0.99).
"""
import importlib.util
import json
import sys

import torch
import torch.nn.functional as F

TASK = '/home/<user>/a5_ops_slim_workspace/tasks/level4_310p_100_WeightedPermuteMLP_20261110'
REF = TASK + '/perf/100_WeightedPermuteMLP/opt_iter_29/lane3_opt29/model.py'

spec = importlib.util.spec_from_file_location('refmodel', REF)
ref = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ref)


def q16(t):
    return t.half().float()


def linear16(layer, x, quant_a=True, quant_w=True):
    xa = q16(x) if quant_a else x
    w = q16(layer.weight) if quant_w else layer.weight
    return F.linear(xa, w, layer.bias)


def forward_variant(m, layers, x, dim, seg, quant_a, quant_w):
    mlp_c, mlp_h, mlp_w, mlp_fc1, mlp_act, mlp_fc2, proj = layers
    B, H, W, C = x.shape
    S = C // seg

    c_embed = linear16(mlp_c, x, quant_a, quant_w)

    h = x.reshape(B, H, W, seg, S).permute(0, 3, 2, 1, 4).contiguous().reshape(B, seg, W, H * S)
    h = linear16(mlp_h, h, quant_a, quant_w)
    h_embed = h.reshape(B, seg, W, H, S).permute(0, 3, 2, 1, 4).contiguous().reshape(B, H, W, C)

    w = x.reshape(B, H, W, seg, S).permute(0, 3, 1, 2, 4).contiguous().reshape(B, seg, H, W * S)
    w = linear16(mlp_w, w, quant_a, quant_w)
    w_embed = w.reshape(B, seg, H, W, S).permute(0, 2, 3, 1, 4).contiguous().reshape(B, H, W, C)

    weight = (c_embed + h_embed + w_embed).permute(0, 3, 1, 2).contiguous().flatten(2).mean(dim=2)
    weight = linear16(mlp_fc1, weight, quant_a, quant_w)
    weight = F.gelu(weight)
    weight = linear16(mlp_fc2, weight, quant_a, quant_w)
    weight = weight.reshape(B, C, 3).permute(2, 0, 1).softmax(dim=0).unsqueeze(2).unsqueeze(2)

    out = c_embed * weight[0] + w_embed * weight[1] + h_embed * weight[2]
    return linear16(proj, out, quant_a, quant_w)


# exact eco rule for float32 outputs (records/verification_ascendc_contract.py):
#   (1) |d| <= atol + rtol*|golden| with rtol=2^-10, atol=2^-16, ratio >= 0.99
#   (2) |d| <= max(1e-2, 32*ULP(|golden|))            <- absolute cap only
RTOL, ATOL, ABS_CAP = 2.0 ** -10, 2.0 ** -16, 1e-2


def eco(golden, actual):
    g, a = golden.float(), actual.float()
    d = (g - a).abs()
    tol = ATOL + RTOL * g.abs()
    return {
        'matched_ratio': float((d <= tol).float().mean()),
        'cap_ok': float((d <= ABS_CAP).float().mean()),
        'max_abs_error': float(d.max()),
        'p99_rel_error': float((d / g.abs().clamp_min(1e-12)).flatten().kthvalue(int(d.numel() * 0.99)).values),
    }
```

运行后三例的 `matched_ratio` 与设备三位吻合（仿真 0.760 vs 设备 0.763）。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

先读取 `cube_math_type`。官方接口允许 `KEEP_DTYPE`、`ALLOW_FP32_DOWN_PRECISION`、`USE_FP16`、`USE_HF32` 等计算模式，因此不能仅凭输入 dtype 推断内部精度路径：

```python
import torch_npu
print(torch_npu.npu.matmul.cube_math_type)
```

再运行下面的完整探针。K=1 使每个输出元素都只有一次乘积，没有累加链；另一个大 K 探针用于确认同类误差在真实累加场景仍可观察。探针代码逐字来自本次开发记录：

```python
import torch, torch_npu
torch.npu.set_device(5)
torch.manual_seed(1)
# K=1: single product — error reveals input rounding
a = torch.randn(4096, 1); b = torch.randn(1, 4096)
ref = a.double() @ b.double()
out = (a.npu() @ b.npu()).cpu().double()
rel = ((out - ref).abs() / ref.abs()).median().item()
print(f"K=1 median rel err: {rel:.3e}  (fp16 cast would be ~2^-12={2**-12:.2e} avg, hf32 3-term ~1e-7)")
# K=4096 large accumulation
a = torch.randn(256, 4096); b = torch.randn(4096, 256)
ref = a.double() @ b.double()
out = (a.npu() @ b.npu()).cpu().double()
rel2 = ((out - ref).norm() / ref.norm()).item()
print(f"K=4096 rel2: {rel2:.3e}")
```

原始观测为：

```text
.K=1 median rel err: 2.102e-04  (fp16 cast would be ~2^-12=2.44e-04 avg, hf32 3-term ~1e-7)
K=4096 rel2: 2.944e-04
```

判读时只比较误差机制，不把探针注释里的实现猜测当规格：

1. K=1 时 `C[i,j] = a[i,0] × b[0,j]`，不存在 `Σk` 累加顺序，因此观测误差必然已经在输入表示、单次乘法或输出舍入阶段出现。
2. 探针给出的 FP16 输入舍入参考量级是 `2^-12 = 1/4096 ≈ 2.44140625×10^-4`；实测中位数为 `2.102×10^-4`，即 `2.102/2.44140625 ≈ 0.861` 倍，处于同一量级。
3. 大 K 的 `rel2 = 2.944×10^-4` 与 K=1 的输入舍入量级一致，说明不能把主要误差简单归结为“只有大 K 累加才产生”。
4. 该探针没有直接观察原生 kernel，因此结论止于“与输入单次 FP16 舍入的指纹一致”；它不能单独证明 FP32 累加器、具体指令或是否存在多项分解。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

### 现象

在 Ascend310P3 上运行 S2Attention 的原生 Torch-NPU fp32 参考时，自定义 shift 与原生参考输出逐位一致，但二者对冻结 CPU fp32 golden 都在 fp32 Linear 链上失败。`ACL_OP_SELECT_IMPL_MODE=high_precision` 被接受后失败比率不变，说明不是自定义 shift 或简单 host 配置问题。阶段 bisect 将误差定位到前后两个 GEMM，且误差不随归约维数呈累积放大，指向输入侧截断。

### 适用场景

- 工程形态：Torch-NPU eager 模型中的 fp32 `F.linear`/`nn.Linear`，与 CPU fp32 真值做 eco 精度验收。
- API 路径：`F.linear`、fp16 预舍入 limb、三次 vendor fp32 GEMM。
- 验证过的平台与 CANN 版本：Ascend310P3 + CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：`same_operator`；其它含 fp32 Linear 的模型需先做同型探针。
- 路线优先级：`safety_fallback`：三次 GEMM 是精度 fallback，不应被写成通用性能收益。
- 不适用/未验证场景：fp16/bf16 原生路径、真正需要 fp64 的任务、其它 CANN 版本。

### 根因

本候选的同输入对照与两个输入先舍入到 fp16 可表示网格的指纹一致，高精度选择开关未改变观测误差，因此修复针对输入侧表示而非调整累加器。该对照没有直接观察原生指令或累加器，不能把这一指纹升级为硬件实现规格。

令 `Q16` 为 fp16 舍入，构造 `hi=Q16(x)`、`lo=Q16(x-hi)`；对权重同样构造 `Whi`、`Wlo`。则
`x·W ≈ hi·Whi + hi·Wlo + lo·Whi`，省略的 `lo·Wlo` 是二阶小量。本 trace 的同输入对照显示，预舍入 limb 的三段 GEMM 能消除原生路径的输入舍入指纹；这只说明修复有效性，不据此断言原生硬件必然再次截断输入，也不推断其累加器精度。

### 解决配方

修复前的冻结参考 `forward`，直接调用原生模块 GEMM：

```python
    def forward(self, x):
        b, c, h, w = x.shape
        if b == 0 or c == 0 or h == 0 or w == 0:
            return x
        x = x.permute(0, 3, 2, 1).contiguous()
        if x.numel() * x.element_size() >= (1 << 30):
            return self._large_forward(x).permute(0, 3, 2, 1)
        x = self.mlp1(x)
        x1 = spatial_shift1(x[:, :, :, :c])
        x2 = spatial_shift2(x[:, :, :, c:2*c])
        x3 = x[:, :, :, 2*c:]
        x_all = torch.stack([x1, x2, x3], 1)
        B, k, W, H, C_ = x_all.shape
        x_all = x_all.view(B, k, -1, C_)
        a = x_all.float().mean(dim=(1, 2)).to(x.dtype)
        a = self.mlp3(a)
        a = F.gelu(a)
        a = self.mlp4(a).view(B, 3, C_)
        a = a.float().softmax(dim=1).to(x.dtype)
        out = (a.unsqueeze(-2) * x_all).sum(1).view(B, W, H, C_)
        out = self.mlp2(out)
        return out.permute(0, 3, 2, 1)
```

修复后的 limb 与权重准备函数如下；可执行语句逐字恢复，bias 只加一次。原 `_lin3` docstring 中关于原生输入截断、内部 cast 和 FP32 累加器的两行未证实历史断言已删除，不作为本卡的逐字机制 artifact 或硬件事实：

```python
def _lin3(x, whi, wlo, b):
    """Accurate fp32 linear via pre-fp16-rounded limb inputs + 3 vendor fp32 GEMMs."""
    hi = x.half().float()
    lo = (x - hi).half().float()
    y = F.linear(hi, whi, b)
    y = y + F.linear(hi, wlo)
    y = y + F.linear(lo, whi)
    return y


def _split_w(w):
    whi = w.half().float()
    wlo = (w - whi).half().float()
    return whi, wlo
```

模型内完整分发函数，非 fp32 路径仍走原生 GEMM：

```python
    def _linear(self, name, x):
        whi, wlo, b = self._w[name]
        if wlo is not None:
            return _lin3(x, whi, wlo, b)
        return F.linear(x, whi, b)
```

对照探针中的完整数学实现为：

```python
def limb3(x):
    hi = x.half().float()
    lo = (x - hi).half().float()
    return hi, lo

def lin3(x, Whi, Wlo, blo):
    # y = hi@Whi + hi@Wlo + lo@Whi (+ bias once)
    y = F.linear(x[0], Whi, blo)
    y = y + F.linear(x[0], Wlo, None)
    y = y + F.linear(x[1], Whi, None)
    return y
```

### 设计决策

选择三次 vendor GEMM，而不是手写 cube 或放宽容差：它直接消除输入量化，并保留厂商实现的计算路径。权重 limb 在 warmup/初始化阶段准备，避免热路径重复分解；激活 limb 在实际输入上计算。该路线属于精度 `safety_fallback`，本 trace 没有给出独立 limb-vs-native 的同精度性能对照，因此不声称相对速度。

### 系统信息

- 模型：`model_reference.py`、`model_new_ascendc.py`。
- 探针：`scripts/probe_impl_mode.py`、`scripts/probe_stage_bisect.py`、`scripts/probe_prerounded_gemm.py`。
- 最终验证：`records/precision_full_rev3.json`，比较器 SHA 已在 manifest 内部记录。

### 预防

- 先用“自定义输出与原生 NPU 参考逐位一致”排除自定义 kernel，再怀疑原生数值路径。
- 分别改变输入规模与归约维数，区分输入量化与累加误差。
- hi/lo 必须在 NPU 上生成并回存 fp32；不要把未预舍入的原 fp32 张量直接当作 limb。
- bias 只保留一项，避免重复加 bias。

### 失效边界

`lo·Wlo` 被省略，只在本次 fp32 eco 界内验证；极小 residual limb 可能成为 fp16 subnormal，其绝对误差界需按输入范围复核。该配方不保证 bit-exact CPU 结果，也不能用于要求完整 fp32 精确乘积的场景。未决项：对极端动态范围与 subnormal 集中输入增加独立误差上界测试，并测量 limb fallback 相对原生路线的真实成本。

### 坏实践

- 仅切换 `allow_hf32` 或实现选择开关，看到选项被接受就宣布高精度已生效。
- 只分解权重或只分解激活；两侧都被截断时仍留下显著误差。
- 通过放宽容差、修改 golden 或更换更宽松指标掩盖输入截断。

### 误诊

最初怀疑自定义 spatial shift 破坏精度。设备上“自定义输出 == 原生 ModelReference 输出”的逐位判别否定了这一方向；随后阶段 bisect 与 limb 对照才把根因收敛到原生 GEMM 输入路径。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

先读取精度配置，不要把 FP32 输入等同于固定内部实现。最新官方接口将 `cube_math_type` 分为 `KEEP_DTYPE`、`ALLOW_FP32_DOWN_PRECISION`、`USE_FP16`、`USE_HF32` 等模式；`conv.allow_hf32` 默认可开启。配置检查只能给出路线边界，不能替代实测：

```python
import torch_npu
print(torch_npu.npu.matmul.cube_math_type)
print(torch_npu.npu.conv.allow_hf32)
```

随后对同一输入和权重分别计算：

```text
g = conv2d(fp64(x), fp64(w))
s = conv2d(fp64(fp16(x)), fp64(fp16(w)), fp64(bias))
err = maxAbs(s-g)
gate = max(2*maxAbs(eager-g), 1e-3)
```

`err` 与 eager 自身误差处于同一量级且满足 `gate`，只能说明 fp16 输入舍入模拟落入当前 eager-parity 包络。它不能证明 eager 固定使用某种内部指令，也不能外推到其他算子或输入分布。fp64 累加模拟是 fp32 累加质量的上界，最终仍以实际单链上板结果为准。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

### 现象

在 Ascend310P3 上，SKAttention 的 fp32 原生 Conv2d 相对 CPU fp32 参考出现大面积超 eco 界元素。初始四臂探针在所覆盖配置中观察到 native、“仅权重 limb”和“仅激活 limb”都有显著 `bad_frac`，而完整三项 limb 在该初始探针中的 `bad_frac=0`。后续扩展探针的原始输出仍有非零项，因此零值结论不能外推到所有配置；最终采用 eco/逐案矩阵判定。

### 适用场景

- 工程形态：Torch-NPU eager fp32 `F.conv2d`/`nn.Conv2d`，与 CPU fp32 真值比对。
- API 路径：fp16 预舍入 hi/lo、三次 fp32 Conv2d、bias 单次保留。
- 验证过的平台与 CANN 版本：Ascend310P3 + CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：`same_operator`；其它卷积模型需按实际 dtype 与容差重新探针。
- 路线优先级：`safety_fallback`：三次卷积是精度 fallback，不能宣称通用性能收益。
- 不适用/未验证场景：fp16 输出卷积、fp64 精确需求、其它 CANN 版本。

### 根因

四臂对照与 Conv2d 两个输入先舍入到 fp16 网格的指纹一致：只做 `x·Whi+x·Wlo` 仍留下原始 x 的输入侧误差；只做 `xhi·W+xlo·W` 仍留下原始 W 的输入侧误差。完整形式为 `xhi·Whi + xhi·Wlo + xlo·Whi`，仅省略二阶 `xlo·Wlo`。本探针未直接观察原生指令或累加器，不把该指纹写成硬件实现规格。

### 解决配方

下面是原始任务中完整探针的核心函数，逐字保留 native、weight-only、三项和 activation-only 四个对照臂。`ref` 始终来自同一 CPU 张量，没有修改 golden：

```python
def limbs(t):
    hi = t.half().float()
    lo = (t - hi).half().float()
    return hi, lo
```

```python
        with torch.no_grad():
            for j, k in enumerate(kernels[:2]):  # probe first two branch convs per case
                w = state[f"convs.{j}.conv.weight"]; b = state[f"convs.{j}.conv.bias"]
                pad = k // 2
                ref = F.conv2d(x_cpu, w, b, stride=1, padding=pad)      # CPU truth
                xd, wd, bd = x_cpu.to(dev), w.to(dev), b.to(dev)
                xh, xl = limbs(xd); wh, wl = limbs(wd)
                cmp(f"k{k} native", F.conv2d(xd, wd, bd, padding=pad), ref)
                torch.npu.synchronize()
                # (a) weight-limb only: conv(x,wh)+conv(x,wl)+bias-once
                a = F.conv2d(xd, wh, None, padding=pad) + F.conv2d(xd, wl, bd, padding=pad)
                cmp(f"k{k} limb_w (2 conv)", a, ref); torch.npu.synchronize()
                # (b) 3-limb full
                b3 = (F.conv2d(xh, wh, None, padding=pad) + F.conv2d(xh, wl, None, padding=pad)
                      + F.conv2d(xl, wh, bd, padding=pad))
                cmp(f"k{k} limb_3 (3 conv)", b3, ref); torch.npu.synchronize()
                # (c) activation-limb only
                c_ = F.conv2d(xh, wd, None, padding=pad) + F.conv2d(xl, wd, bd, padding=pad)
                cmp(f"k{k} limb_x (2 conv)", c_, ref); torch.npu.synchronize()
```

完整比较函数，使用固定混合界并直接输出超标元素比例：

```python
def cmp(tag, a, b):
    a = a.cpu().double(); b = b.cpu().double()
    d = (a - b).abs()
    mixed = 1.526e-5 + 9.766e-4 * b.abs()
    bad = (d > mixed).sum().item()
    print(f"  {tag:34s} maxabs={d.max().item():.3e} bad_frac={bad / d.numel():.6f}", flush=True)
```

生产模型采用同一三项数学，但可打包为单个 module conv：`cat([xh,xh,xl])` 与 `cat([wh,wl,wh])` 的卷积恰好展开为三项之和，bias 仍只出现一次。

### 设计决策

先以四个对照臂证明两个操作数都需分解，再选择生产打包形式。weight-only 和 activation-only 不是“较弱但可用”的 fallback，它们在本探针中明确失败。三项路线属于精度 `safety_fallback`；在 Ascend310P3 上，独立路径测量显示其相对原生截断卷积约为三倍计算/转换成本，因此只在 eco 要求下采用，不作为性能优化宣传。

### 系统信息

- 探针：`scripts/probe_limb_conv.py`、`scripts/probe_stage_bisect.py`。
- 生产模型：`model_new_ascendc.py` 的 limb/packed conv 路径。
- 最终精度：`records/precision_full_rev3.json`；后续逐案引擎矩阵 `records/census_engines_v2.json`。

### 预防

- 将 native、weight-only、activation-only、完整三项放在同一输入和同一 CPU 参考下比较。
- 权重和激活都先预舍入到 fp16 网格，再转回 fp32 调用 vendor conv。
- bias 只加一次；性能打包不得改变三项展开顺序的数值语义。

### 失效边界

省略的 `xlo·Wlo` 只在本次 eco 界内可忽略；极端动态范围或要求完整 fp32 乘积时需要保留第四项或改用更高精度实现。打包 Conv 的群数、布局与权重转换成本须另行验证。未决项：对 subnormal residual 与极端权重范围建立误差上界，并评估第四项的必要性。

### 坏实践

- 因 GEMM limb 有效便只搬一种两项形式到 Conv，而不做四臂对照。
- 用 `allow_hf32` 开关替代输入分解；本 trace 的 Conv 对照中该开关未改变误差。
- 修改 CPU 参考、放宽容差或用原生 NPU 输出作为新 golden。

### 误诊

初版曾把原生 fc 的局部 `bad_frac` 与 Conv 同等处理，所有阶段一律三项化。后续最终输出普查证明 fc 可因下游归一化而满足 eco，但 Conv 不行；本卡结论只针对 Conv，不能反推每个阶段都必须三项化。

### 补充案例：阶段截断误差须按最终输出逐案判定

触发条件是“某中间 stage 有截断误差，所以全模型都必须 limb”。探针必须做到：

1. 固定同一 frozen CPU golden、同一参数和同一训练/评估模式。
2. 每个候选引擎都跑完整 forward，不只比较该 stage。
3. 每个用例分别应用 eco 门，不能用人口平均掩盖个别失败。
4. 同时保留精确引擎作为基准，检查降级是否真正省钱且语义不变。
5. 对两项形式核对 bias 是否被意外删除，避免把配置缺陷误判为 limb 阶数不足。

本任务使用的最终输出判别代码（逐字恢复）：

```python
                    g64 = golden.double(); a64 = y.double()
                    err = (a64 - g64).abs()
                    bound = ATOL + RTOL * g64.abs()
                    matched_ratio = float((err <= bound).double().mean())
                    expo = torch.floor(torch.log2(g64.abs().clamp_min(torch.finfo(torch.float64).tiny)))
                    cap = torch.clamp(torch.pow(2.0, expo - 23) * 32.0, min=1e-2)
                    cap_ok = bool((err <= cap).all())
                    entry = {"eco_pass": bool(matched_ratio >= 0.99 and cap_ok),
                             "matched_ratio": matched_ratio,
                             "max_abs": float(err.max()), "fwd_us": round(fwd_us, 1)}
```

```python
def best_cheap(engines):
    """cheapest conv engine passing 0.99 matched (E1 < E2w/E2x < E3 cost)."""
    for e in ("E1", "E2w", "E2x"):
        if engines[f"{e}|F3"]["matched_ratio"] >= 0.99:
            return e
    return "E3"

def best_fc(engines, ce):
    for e in ("F1", "F2x", "F2w"):
        if engines[f"{ce}|{e}"]["matched_ratio"] >= 0.99:
            return e
    return "F3"
```

实际执行入口：

```bash
bash scripts/device_exec.sh 3 python3 -B scripts/probe_engine_census.py \
  --cases all --out records/census_engines_v2.json
python3 -B scripts/analyze_census.py
```

## 解决配方

- **保留 hi+lo 两个 limb 的权重**（当前 3-limb 方案）：实测 `max_abs_error` 约 2.6e-5，相对容差余量约 40×；权重仍是 4 B/参数，与参考实现 fp32 等价。
- 不要用“A=hi+lo、权重只留 hi”的折中：仿真 0.83–0.85，仍 <0.99。
- 若要减字节，只能改验收契约（例如只要求绝对 1e-2）或输出 dtype；这不是 kernel 优化能解决的。
- 保留 `nseg`/`gemm3v2n1` 作为“绝对容差场景”的可复用选项，但不接入当前交付。

## 设计决策

- 把单 limb 做成新的 `gemm3v2n1` op + `nseg` 参数，而不是改已交付 op 的 schema：失败时可干净回滚，不影响生产管线。
- 上板前先用 CPU 仿真预判：fp16×fp16 乘积在 fp32 中精确，`matmul(x.half().float(), w.half().float())` 与 cube 的“fp16 乘 + fp32 累加”等价；仿真可无卡预判 matched_ratio。
- 选择在“生态 float32 契约”下判负，而不是放宽容差或改 oracle：测试侧放松不能作为解决配方。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

选择 K=1 作为第一探针，是因为它把“输入表示 → 单次乘法 → 输出”与“多次累加”分开，能直接否定“误差只来自累加顺序”的误诊。大 K 探针只作场景交叉验证，不用于反推微架构。后续组合实现仅对**原始输入就是 FP32** 的路径切换 vector FP32 broadcast-mul + sum；原始 FP16/BF16 输入不因为中间 `compute_dtype=float32` 就自动切换该路径，避免把可精确表示的输入重复当作未知 FP32 输入处理。

放弃的候选及原因：

- 直接归因于累加顺序：K=1 无累加链但仍出现同量级误差，解释不闭合。
- 直接放宽容差：只改变判定，不消除输入表示误差，也不能解释后续 vector FP32 路径的改善。
- 把结果写成“已证实某条原生指令或某种累加器”：本探针没有 kernel 链或累加器观测，证据不足。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

先用 CPU 指纹探针否决或批准路线，再写补偿 kernel。被放弃的候选是未读精度门就直接采用 hi/lo 三链：它同时增加 MMA 链数和中间矩阵搬运，而当前 eager-parity 门并不要求这种补偿。配置检查与实测必须同时保留；任何“eager 固定走 fp16”的硬件路由断言都超出本卡证据。

### 补充案例：阶段截断误差须按最终输出逐案判定

采用最终 V 的逐案矩阵而不是继续依赖 stage bisect。矩阵证明廉价 Conv 的降级路径全部无效，所以保留三项 Conv；同时证明原生 fc 在最终输出上通过，于是热路径选择原生 fc。运行时自校准只在 warmup 中比较实际输入的完整输出偏差，不按 case ID 建查找表。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200），8 核。
- 相关文件：`scripts/hionly_cpu_sim.py`、`kernel/op_kernel/wpmm_probe.cpp`（`Gemm3V2::Run` 的 `nseg`、`StageAv2/StageBv2`、`wpmm_gemm3v2n1`）、`model_new_ascendc.py`（六个 GEMM 调用点）、`records/verification_ascendc_contract.py`（阈值真源）。
- 验证器 SHA 校验：`scripts/precision_eco.py` 会校验契约文件 SHA256，门禁用同一标准。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

- 目标平台：Ascend310P3（dav-m200）。
- 工具链：CANN 9.0.0，torch_npu 2.9.0。
- 相关文件：`precision/run_precision.py`、`precision/conv_standard2d_precision_report.json` 和开发过程中生成的 fp16 单链上板复核记录。

### 补充案例：阶段截断误差须按最终输出逐案判定

- 探针：`scripts/probe_engine_census.py`；分析：`scripts/analyze_census.py`。
- 证据：`records/census_engines_v2.json`，完整引擎组合与逐案最终 V 指标。
- 最终模型：`model_new_ascendc.py` 的 `_dev_ok`、`_forward`、`_calibrate`。

## 完整代码

CPU 仿真已在「判别方法」内完整内联；kernel 的 `nseg` 改动（verbatim 要点）：

```cpp
    /* nseg = 3: A_cat=[hi|hi|lo], B_cat=[hi;lo;hi] -> T1+T2+T3 (bit-exact vs
     *           the fp32 CPU truth).
     * nseg = 1: A=[hi], B=[hi] -> one fp16x fp16+fp32-accumulate pass, the
     *           stock 310P cube mode; halves the streamed weight bytes. */
        const int32_t kExt = kc * nseg;
...
        for (int32_t g = 0; g < nseg; ++g) {
            const GlobalTensor<half> &src = (nseg >= 3 && g == 2) ? gL : gH;
...
        for (int32_t g = 0; g < nseg; ++g) {
            const GlobalTensor<half> &src = (nseg >= 2 && g == 1) ? gBL : gBH;
...
        body.Run(aHiN, aLoN, bHiN, bLoN, c, M, N, K, kc, rep, mt, nt, mp, 1, &pipe);
```

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

以下探针复用工程自己的 case、权重构造和 eager 误差报告，不另造参考实现或修改通过条件：

```bash
cd $HOME/conv2d_310p_rehearsal/7_ConvStandard2d && python3 - <<'EOF'
import json, sys, torch, torch.nn as nn, torch.nn.functional as F
sys.path.insert(0, 'precision')
from run_precision import make_conv, sidecar_cases, extra_cases

rep = json.load(open('precision/conv_standard2d_precision_report.json'))
eager_abs = {tuple(c['shape']) if isinstance(c['shape'],list) else c['shape']: c['eager_abs'] for c in rep['cases']}
cases_meta = rep['cases']

print(f"{'case':>4} {'K':>5} {'fp16sim_err':>12} {'eager_abs':>10} {'gate=max(2e,1e-3)':>18} {'verdict':>8}")
npass=nfail=0
for c in cases_meta:
    idx=c['case']
    a = dict(in_channels=c['ic'], out_channels=c['oc'], kernel_size=c['k'],
             stride=c['stride'], padding=c['pad'], dilation=c['dil'], groups=c['groups'], bias=c['bias'])
    torch.manual_seed(20260000 + idx)
    x = torch.randn(c['shape'], dtype=torch.float32)
    conv = make_conv(a['in_channels'],a['out_channels'],a['kernel_size'],a['stride'],a['padding'],a['dilation'],a['groups'],a['bias'])
    w = conv.weight.detach(); b = conv.bias.detach() if a['bias'] else None
    g = F.conv2d(x.double(), w.double(), b.double() if b is not None else None, a['stride'], a['padding'], a['dilation'], a['groups'])
    # fp16 single chain simulation: inputs rounded to fp16, accumulate in fp64 (upper bound of fp32-acc quality)
    s = F.conv2d(x.half().double(), w.half().double(), b.double() if b is not None else None, a['stride'], a['padding'], a['dilation'], a['groups'])
    err = (s - g).abs().max().item()
    ea = c['eager_abs']; gate = max(2*ea, 1e-3)
    K = c['ic']//c['groups']*c['k']*c['k']
    v = 'PASS' if err <= gate else 'FAIL'
    npass += v=='PASS'; nfail += v=='FAIL'
    print(f"{idx:>4} {K:>5} {err:>12.3e} {ea:>10.3e} {gate:>18.3e} {v:>8}  margin={gate/err:.2f}x")
print(f"\nfingerprint: PASS {npass} / FAIL {nfail} of {len(cases_meta)}")
EOF
```

### 补充案例：阶段截断误差须按最终输出逐案判定

最终模型中的完整偏差门与 fc 分支如下；它们直接体现“以完整输出测量决定引擎”的实现：

```python
def _dev_ok(base, cand):
    """True iff frac(|cand-base| > GAMMA*(ATOL+RTOL|base|)) <= PHI (device-side)."""
    dev = (cand - base).abs()
    bound = dev.new_full((), GAMMA * ATOL) + GAMMA * RTOL * base.abs()
    frac = (dev > bound).float().mean().item()
    return frac <= PHI
```

```python
        if fe == "F1":
            Z = self.fc(S)
        else:  # F3 limb-3 (bias carried by fc_lh, v1 form)
            Sh, Sl = _limbs(S)
            Z = self._limb["fc_hh"](Sh) + self._limb["fc_hl"](Sh) + self._limb["fc_lh"](Sl)
        weights = [fc_i(Z).view(x.shape[0], x.shape[1], 1, 1) for fc_i in self.fcs]
        attention_weights = F.softmax(torch.stack(weights, 0), dim=0)
        if ws == "native" or x.numel() * x.element_size() < 32:
            return (attention_weights * feats).sum(0)
        return torch.ops.ska310p.sk_weighted_sum(feats.contiguous(), attention_weights.contiguous())
```

## 性能影响

- 单 limb 的机制收益是权重流量减半；但因精度契约不通过，未进入性能配对，实际收益未验证、未兑现。
- 保留的 3-limb 路径已贴 DRAM 带宽地板（见同批“流式 GEMM 等效带宽”卡），字节不可压缩。
- 参照路线：当前 hi+lo 三 limb 路径；来源平台：310p。

## 预防

- 读精度契约时，先把“主判据”和“绝对上限”分开；`max_abs ≤ 1e-2` 不等于通过。
- 对 float32 输出，先按 `atol + rtol·|golden|` 逐元素算 matched_ratio，再决定能否降精度。
- 用 CPU 仿真预判（fp16 乘 + fp32 累加在 fp32 中精确），不要反复上板。
- 放宽容差/改 oracle 不能作为修复；若契约确实不适用，应由 owner 裁定口径，而不是自行改测试。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

- FP32 eager Matmul 对 CPU 出现约 `1e-4` 量级误差时，先跑 K=1，再检查大 K，不要先改测试期望。
- 将 `cube_math_type` 的实际值与 K=1 结果一起记录；配置变化时不能用旧指纹解释新路线。
- 路由条件应区分**原始输入 dtype** 与**中间计算 dtype**；两者混用会把不必要的精确回退扩散到 FP16/BF16 输入。
- 对 FP16/BF16 输入做精度判断时，先确认输入值能否被原 dtype 精确表示，再分析后续累加与输出舍入。
- 若结论需要精确到原生指令、FP32 累加器或多项分解，必须补原生算子下发链或专项 layout/precision 探针。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

1. 先逐字读精度门判定式，区分 eager-parity 与 CPU 绝对真值门。
2. 输入、权重、bias 和随机种子必须与既有精度报告一致，不能用新分布制造更有利指纹。
3. fp16 转换前执行 maxAbs fail-closed 检查；超过 fp16 有限量程时本探针不适用。
4. 深 K 或余量最薄的 case 必须在上板 fp16 单链上复核，不能只保留 CPU 模拟结果。
5. 将 `cube_math_type` 和 `allow_hf32` 的实际值记入实验记录，避免把配置差异误当成 kernel 改动收益。

### 补充案例：阶段截断误差须按最终输出逐案判定

- 在删除 limb 前跑最终输出 census，在增加 limb 前也跑，避免双向过度设计。
- 把 bias 是否保留列成单独配置检查项。
- pinned comparator 的失败报告路径若自身异常，可在分析探针中用同公式本地计算，但最终 shipping gate 仍必须运行原 pinned comparator，不能改其 SHA 或阈值。

## 验证信号

来源说明：以下为该会话在 Ascend310P3（device 3）上的单 limb 上板探针、CPU 仿真与契约文件读取。

- 单 limb 上板：`max_abs_error` 9.97e-4～1.07e-3，但 `matched_ratio` 0.763 / 0.773（要求 ≥0.99）（来源平台：310p；证据等级：tool_observed）。
- CPU 仿真（fp16×fp16 + fp32 累加）：一个中等规模用例：仿真 0.760、设备 0.763，三位吻合；折中“A=hi+lo、W=hi only”0.83–0.85，仍不通过（来源平台：310p；证据等级：tool_observed）。
- 契约真源：float32 `(rtol, atol, max_abs_error_limit) = (2^-10, 2^-16, 1e-2)`，`matched_ratio ≥ 0.99`，32 ULP 绝对上限（来源平台：310p；证据等级：tool_observed）。
- golden 核对：冻结 golden 与独立 CPU fp32 参考 `max_abs ≈ 2.4e-7`（约 1 个 fp32 ULP），说明 golden 是 fp32 级真值（来源平台：310p；证据等级：tool_observed）。
- 当前 3-limb 路径：`max_abs_error ≈ 2.6e-5`，相对容差余量约 40×（来源平台：310p；证据等级：tool_observed）。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

以下来自同一次 Ascend310P3 精度对齐开发中的原生探针、失败输出与修复后复测；不使用调整容差后的通过结果证明实现正确。

- K=1 原生 FP32 Matmul 对 CPU `float64` 参考的 median relative error 为 `2.102e-04`，探针同时打印的 FP16 舍入参考量级为 `2^-12≈2.44e-04`（来源平台：310p；证据等级：tool_observed）。
- K=4096 原生 FP32 Matmul 的 `rel2=2.944e-04`，与 K=1 的输入舍入误差量级一致（来源平台：310p；证据等级：tool_observed）。
- 两个原始 FP32 FusionAttention 用例在原生组合路径的 `rel2` 分别为 `4.206e-03`、`4.694e-03`，`matched` 分别为 `0.97021`、`0.91424`，均未通过（来源平台：310p；证据等级：tool_observed）。
- 仅对原始 FP32 输入改用 vector FP32 broadcast-mul + sum 后，两个用例的 attention `rel2` 分别降为 `7.479e-07`、`8.490e-06`；这是绕开原生 FP32 Matmul 后的同任务复测，不是 Conv 或其他算子的验证（来源平台：310p；证据等级：tool_observed）。

- 高精度模式下，多个 fp32 原生参考用例仍由工具报告 `matched_ratio<0.99`，证明该开关未修复失败（来源平台：310p；证据等级：tool_observed）。
- 同一探针对照中，naive native 在不同规模上均失败，而 `prerounded_3gemm` 对每个探针规模均为 `matched=1.0000 -> PASS`（来源平台：310p；证据等级：tool_observed）。
- 采用 limb GEMM 的最终模型在全部冻结用例上为 `PASS=50`、`FAIL=0`（来源平台：310p；证据等级：artifact_verified）。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

问题与验证来自同一次 310P Conv2d 路线审计：先执行上述 CPU 指纹探针，再读取开发当时生成的 fp16 单链上板复核记录。

- 探针原始汇总为 `fingerprint: PASS 32 / FAIL 0 of 32`（来源平台：310p；证据等级：tool_observed）。
- 开发当时的上板复核记录为 `32/32 PASS + det OK`，且深 K 复核与 CPU 指纹预测一致（来源平台：310p；证据等级：tool_observed）。

- 仅限初始四臂探针所覆盖的配置：native、weight-only 和 activation-only 报告非零 `bad_frac`，完整三项在该初始探针中报告 `bad_frac=0.000000`；不得写成所有已测配置均为零（来源平台：310p；证据等级：tool_observed）。
- 采用三项卷积的最终候选在全部冻结用例上为 `PASS=50`、`FAIL=0`（来源平台：310p；证据等级：artifact_verified）。
- 后续扩展探针的原始输出包含非零 `bad_frac` 项，明确初始四臂探针的零值不覆盖所有配置（来源平台：310p；证据等级：tool_observed）。
- 后续逐案引擎矩阵再次显示 native 与两种两项 Conv 在全部用例上均未达到 eco matched 门槛，而三项路径通过（来源平台：310p；证据等级：artifact_verified）。

### 补充案例：阶段截断误差须按最终输出逐案判定

- 原始 census 产物含全部用例；逐项重算显示三种廉价 Conv 引擎的 eco 通过数均为 0，而三项 Conv 配合原生 fc 的通过数覆盖全部用例（来源平台：310p；证据等级：artifact_verified）。
- 同一产物中，保留 bias 的 `F2x` 也通过全部用例；`F2w` 全部失败。最终选择更简单的原生 fc，而非宣称所有两项 fc 都安全（来源平台：310p；证据等级：artifact_verified）。
- 采用该派发后的 shipping 候选使用 pinned comparator 得到 `PASS=50`、`FAIL=0`（来源平台：310p；证据等级：artifact_verified）。

## 失效边界

- 契约是生态 float32 行；若输出 dtype 是 fp16/bf16，阈值不同（见 `_ECO_TOLS`），单 limb 的结论不直接适用。
- 若验收只要求绝对上限（1e-2）而不看 matched_ratio，单 limb 可能通过；但本任务的冻结契约是两条 AND。
- 大幅值元素（|g| 很大）允许误差更大，单 limb 的失败集中在 |g| 较小的元素；输入分布变化会改变 matched_ratio。
- 未验证，推断可迁移：其他按生态标准验收的 fp32 输出算子；其他平台的 eco 阈值表以真源为准。
- 未决项：无（该路线在该契约下数学上不可行）。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

- 本卡不证明 FP32 Conv 内部也是 FP16，不证明 eager-parity 门下 FP16 单链必然合法，也不证明 hi/lo 路线在所有精度门下都是过度设计。
- 未直接观测原生 kernel 链、指令、累加器精度或多项分解；不能把“与 FP16 输入舍入一致”升级为确定的硬件实现规格。
- 其他 CANN、torch_npu、芯片和 dtype 组合未验证；向这些环境迁移均为“未验证，推断可迁移”，需要重跑 K=1 探针。
- K=1 使用相对误差中位数，近零参考值不适合逐项解读；应沿用中位数统计并同时保留绝对误差检查。
- 未决项优先项：复现并追根因到机制层，补采原生算子下发链、输入转换和累加器证据，再决定是否能写成精确的内部实现结论。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

- 未验证场景：matmul/bmm、其他算子族、其他平台、其他 CANN/torch_npu 版本；未验证，推断可迁移。
- fp64 累加模拟只是实际 fp32 累加的质量上界，不能替代上板数值验证。
- 输入或权重溢出 fp16 有限量程时，本路线失效，应先做范围守护或选择其他精度路线。
- 未决项：若要把结论扩展到 matmul/bmm，需在这些算子族分别重跑同样的指纹与上板探针；若要声明具体内部指令，还需补原生算子下发链证据。

### 补充案例：阶段截断误差须按最终输出逐案判定

结论绑定当前完整下游链和 eco 门，不表示 softmax 普遍能消除截断误差。更改归一化轴、加权求和方式、bias 位置或容差后必须重跑。未决项：将 census 扩展到未见过输入分布，并检查运行时偏差门与 pinned comparator 在所有失败路径上的一致性。

## 坏实践

- 只看 `max_abs_error < 1e-2` 就认为通过：忽略了 rtol 主判据，约 24% 的小幅值元素超限。
- 把“310P cube 原生就是 fp16 乘 + fp32 累加”当成“单 limb 符合契约”：契约比的是 fp32 真值，不是 cube 的原生模式。
- 反复上板试精度：CPU 仿真可在无卡情况下精确预判，省共享卡窗口。
- 用放宽容差/改期望值来“通过”：反投机取巧，不能作为解决配方。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

- 把 FP32 输出改按 HiFLOAT32 或更宽容差判定，只能让测试口径变宽，不能修复输入舍入；本卡不采用这种通过结果作为正向验证。
- 删除失败 dtype 或用例不能证明原生 Matmul 已修复，也不增加复现计数。
- 看到大 K 误差就只调整累加块大小，会漏掉 K=1 已存在的输入表示误差。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

- 把 eager-parity 误读成绝对真值门，未做测量就引入补偿链。
- 修改参考输入、放宽容差或更换测试分布来让 fp16 单链通过。
- 仅凭“eager 是 fp16-internal”的叙述，省略配置检查和实际上板精度门。

### 补充案例：阶段截断误差须按最终输出逐案判定

- 用中间层 bad_frac 直接决定全网络每个 stage 的 limb 阶数。
- 用人口平均通过率替代逐案验收，或只展示支持既定设计的引擎。
- 修改 pinned comparator、跳过失败用例、把 bias-drop 当成合法“降级”。

## 误诊

- 初版 CPU 仿真用了 `max(1e-2, 32*ULP)` 作为 tol（漏掉相对项），因此一度预测单 limb 会通过；修正为 `atol + rtol·|g|` 后与设备一致。
- 曾把“golden 可能也是 fp16”作为单 limb 失败的备选解释；用 CPU fp32 参考与 golden 对比（2.4e-7）排除了该假设。

### 补充案例：FP32 Matmul 的 K=1 输入舍入判别

- “误差只来自大 K 累加顺序”：被 K=1 的客观观测否定。
- “K=1 结果已经证明 FP32 累加器和具体内部指令”：这是超出工具观测的推断，本卡不采纳。
- “所有 FP32 输入场景都可以通过换容差解决”：调整判定不改变实际数值，且后续 vector FP32 路径的误差下降说明存在真正的计算路线差异。

### 补充案例：FP32 eager Conv 的 fp16 指纹判别

“fp16 单链尚未落地、需要重新实现”可能是过时前提。路线审计应先核对当前源码、配置和精度记录，避免重复实施并误算预期收益。

### 补充案例：阶段截断误差须按最终输出逐案判定

初版把原生 fc 的局部误差当成最终输出必然失败；后续数据推翻了这个假设。反向过度推广也同样错误：原生 fc 通过并不支持把原生 Conv 一并降级，矩阵中 Conv 仍逐案失败。
