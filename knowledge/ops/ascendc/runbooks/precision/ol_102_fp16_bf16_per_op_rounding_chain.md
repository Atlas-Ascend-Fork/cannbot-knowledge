---
type: Runbook
title: "fp16/bf16 复合算子须复刻逐 op 舍入链"
description: "Under CPU-truth, an fp16/bf16 multiply-accumulate kernel must round back to native dtype after each mul and each add (matching CPU); summing in fp32 throughout is MORE precise but bit-DIFFERENT and fails the bit-match — more precise != correct here."
tags: [task.debugging, topic.precision, topic.programming_model.execution_model.simt]
status: stable
sources:
  - resource: https://gitcode.com/cann/cannbot-skills/blob/bb96c9c595c7a8e96745d365291769dc48319c22/plugins-community/ascendc-port-orchestrator/kb/okf/runbooks/field-notes/precision/ol-102-fp16-bf16-per-op-rounding-chain.md
    role: primary
created_at: "2026-07-12T16:00:00Z"
updated_at: '2026-12-07T03:06:41Z'
platforms: ["310p"]
aliases: ["OL-102"]
---

# fp16/bf16 复合算子须复刻逐 op 舍入链

> 原 OKF v1 卡号：**OL-102**。
> 现象分类：precision_issue；观测置信度：single_run（单次观测）。
> 触发信号：
> - fp16/bf16 kernel does multi-step arithmetic (Σ v_c*w_c or similar) and the reference does the same op in native dtype with no fp32 promotion
> - an 'all fp32 sum, cast at end' kernel shows ~1 ULP max-abs-diff and a MARE catastrophe at value boundaries

## 现象 / 触发

Kernel performs `Σ_c v_c * w_c` (or similar reduction) where `v_c, w_c` are fp16/bf16 AND the reference does the same operation in native dtype (no fp32 promotion). A kernel that sums in fp32 and casts once at the end diverges from the CPU reference bit pattern even though it is numerically more precise.

## 适用场景

- 适用技术与问题域：AscendC 精度问题（现象分类：precision_issue）。
- 适用平台：平台待核验（draft）；本卡为单次观测沉淀（single_run），按卡内声明范围消费。（batch3 平台核验：310P 已验证，见下方 batch3 条目与《验证信号》；本行历史保留。）
- 工程形态（batch3）：B 类小算子拼接迁移的 bf16 精度裁决（CPU dtype-faithful bf16 literal 为 binding truth）。
- API 路径（batch3）：`nn.Linear`/`F.linear`（含 `torch.matmul(..., out=fp32)`）、`torch.bmm`、`F.softmax`、`Tensor.to(bf16)` 往返；device 端 310P。
- 验证过的平台与 CANN 版本（batch3）：Ascend310P3（dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2；与 frontmatter `platforms` 一致。
- 适用粒度（batch3）：`operator_family`（所有“golden 以 bf16 逐 op 落盘、候选需在无 bf16 硬件平台复现”的场景）。
- 路线优先级（batch3）：`recommended_fastpath`（fp16 载体 + 显式 bf16 舍入落点 + fp32-out 矩阵乘；代价仅多几个 elementwise cast）。
- 不适用 / 未验证场景（batch3）：fp16/fp32 例不需要 `_r`；golden 若中途融合（无逐 op bf16 落盘）需按 golden 重新枚举落点；bf16 值超出 fp16 范围时不适用。

## 根因 / 教训

PyTorch on CPU for an fp16 multiply-accumulate does:
1. fp16 a, b → cast to fp32 → multiply in fp32 → cast result BACK to fp16 (1 round).
2. fp16 sum + fp16 next → cast both to fp32 → add → cast BACK to fp16 (1 round per add).

For a 4-corner bilinear reduce: 4 mults × 1 round + 3 adds × 1 round = **7 rounding points**.

A kernel that does "sum in fp32 throughout, cast to T at end" has 1 rounding point — MORE precise but a DIFFERENT bit pattern from CPU. Under the CPU-truth standard, more precise ≠ correct.

### Correct kernel pattern — replicate the per-op round chain

```cpp
T p0 = simt_from_float<T>( simt_to_float<T>(v0) * simt_to_float<T>(w0) );  // round per mul
T p1 = simt_from_float<T>( simt_to_float<T>(v1) * simt_to_float<T>(w1) );
T p2 = simt_from_float<T>( simt_to_float<T>(v2) * simt_to_float<T>(w2) );
T p3 = simt_from_float<T>( simt_to_float<T>(v3) * simt_to_float<T>(w3) );

T s01 = simt_from_float<T>( simt_to_float<T>(p0)  + simt_to_float<T>(p1) );  // round per add
T s02 = simt_from_float<T>( simt_to_float<T>(s01) + simt_to_float<T>(p2) );
T s   = simt_from_float<T>( simt_to_float<T>(s02) + simt_to_float<T>(p3) );

out[i] = s;
```

For `T=fp32`, `simt_to_float` / `simt_from_float` are identity, so this collapses to plain fp32 — no perf penalty.

### Anti-pattern (more precise but wrong)

```cpp
// WRONG: "all fp32 sum at end"
float s = simt_to_float<T>(v0) * simt_to_float<T>(w0)
        + simt_to_float<T>(v1) * simt_to_float<T>(w1)
        + ...;  // 1 final cast — diverges from CPU per-op chain
out[i] = simt_from_float<T>(s);
```

### Empirical impact

- op#28 bf16 case 11: all-fp32-sum-at-end → max abs diff `1.5625e-2` (1 bf16 ULP at value 2.0) → MARE catastrophe; per-op rounding chain → **0.0 (bit-exact)**.
- op#1 RotaryMul stage-pilot (pure Mul/Add chain, no transcendentals), CPU-truth over 50 cases: V0 (fp32-promote + 1 final RINT cast) → 4/50; V_CDE half-mode (direct-T compute, no fp32 promote) → 41/50; + V_CD interleave (per-Mul round)… (source text truncated in the batch excerpt here).

Precision-audit (CPU-truth, 2026-04-29): VALIDATED-CPU — op#28 MultimodalRopePos kw-fix iter 2 (V2 per-op rounding fix bit-matched CPU on bf16 case 11).

## 310p 增量：bf16 golden 的每-op bf16 落点与 fp16 载体双舍入边界

### 现象

在 310P（Ascend310P3，dav-m200，无 bf16 硬件）上迁移 HaloAttention 的 bf16 例：参考是 dtype-faithful 的 CPU bf16 literal（golden 在每个 op 输出处都落一次 bf16），候选内部用 fp16 载体计算（bf16 值在本例范围内可被 fp16 精确表示）。权重对齐后仍过不了 npubench bf16 门（相对阈值 2^-7 ≈ 7.8e-3、matched ≥ 0.9）：

- 未补 bf16 舍入时：`maxdiff=9.766e-04`、`MERE=0.0174`（比较器口径 `matched=0.7834`、`MERE=0.276`）。
- 典型差异恰为 1 个 bf16 ulp（如 0.1260 vs 0.1270，差 9.77e-4 ≈ 0.75%）；另有一批接近 0 的元素绝对差 ~1e-4（超过小值门的 1.5e-5）。

### 根因

参考的数值语义是“每个 op 输出都落一次 bf16”，而 fp16 载体只在最后落 bf16。两条机制叠加：

1. **缺失舍入落点**：golden 的 `to_q`/`to_kv`、`bmm`、`softmax`、`bmm`、`to_out` 每步输出都是 bf16；fp16 载体保持更高精度不落 bf16，误差方向随机，逐元素对比时约 20% 落在 1 ulp 之外。
2. **fp16 双舍入**：即使补了落点，若 bmm/softmax 仍用 fp16 输出，数值先在 fp16（10 位尾数）舍入一次，再转 bf16（8 位尾数）——与参考“fp32 累加 → 一次 bf16 舍入”不同。

修法：**(a) 在每个 golden bf16 op 边界插入 `t.to(bf16).to(fp16)`；(b) 让 Linear/bmm/softmax 的累加与输出保持 fp32，只在边界落 bf16。**

### 解决配方

before（纯 fp16 内部路径，只有最后落 bf16）：

```python
        fp32_out = x.dtype == torch.float32
        bf16_in = x.dtype == torch.bfloat16
        if bf16_in:
            xw = x.float().half()
        else:
            xw = x
        ...
        q = self._linear(q_inp.reshape(bL * blk2, c), to_q.weight, to_q.bias,
                          layers["wq16"], layers["bq16"], fp32_out)
        ...
        y = self._linear(xp2, to_kv.weight, to_kv.bias,
                          layers["wkv16"], layers["bkv16"], fp32_out)
        ...
        sim = torch.bmm(q, k.transpose(1, 2))
        attn = F.softmax(sim, dim=-1)
        out = torch.bmm(attn, v)
```

after（bf16 舍入落点 + fp32 累加/输出，最终版关键段，verbatim）：

```python
        bf16_in = x.dtype == torch.bfloat16
        # bf16 cases run the projections through the fp32-accumulator matmul so
        # the only rounding to bf16 is the one the golden performs (no fp16
        # double-rounding); fp16 cases keep the native fp16 path.
        fp32_out = (x.dtype == torch.float32) or bf16_in
        if bf16_in:
            xw = x.float().half()

            def _r(t):
                """bf16 dtype-faithfulness: the golden materialises every op
                output in bf16; reproduce those rounding points."""
                return t.to(torch.bfloat16).to(torch.float16)
        else:
            xw = x

            def _r(t):
                return t
```

```python
        # 每个 golden bf16 op 输出处补一次 bf16 舍入
        q = self._linear(q_inp.reshape(bL * blk2, c), to_q.weight, to_q.bias,
                          layers["wq16"], layers["bq16"], fp32_out)
        q = _r(q.reshape(bL, blk2, inner))
        ...
        y = self._linear(xp2, to_kv.weight, to_kv.bias,
                          layers["wkv16"], layers["bkv16"], fp32_out)
        yh = _r(y).reshape(b, hp, wp, 2 * inner)
        ...
        if bf16_in:
            # The golden's bf16 ops are fp32-internal and round once to bf16.
            # dav-m200 fp16 bmm/softmax would double-round through fp16, so the
            # bf16 cases use fp32-out bmm (fp32 matmul = fp16 operands + fp32
            # accumulate on 310P) and an fp32 softmax, then round to bf16.
            sim = _r(torch.bmm(q.float(), k.float().transpose(1, 2)))
            attn = _r(F.softmax(sim.float(), dim=-1))
            out = _r(torch.bmm(attn.float(), v.float()))
        else:
            sim = torch.bmm(q, k.transpose(1, 2))
            attn = F.softmax(sim, dim=-1)
            out = torch.bmm(attn, v)
        ...
        out = _r(self._linear(out.reshape(-1, inner), to_out.weight, to_out.bias,
                              layers["wout16"], layers["bout16"], fp32_out))
```

**边界 1：`torch.bmm(..., out=fp32)` 不被支持。** 实测报

```text
bmm out=fp32 FAIL expected dtype Half but got dtype Float
[ERROR] ... ERR01002 OPS invalid type
```

因此 bf16 的 bmm 采用“操作数升 fp32 再乘”：310P 的 fp32 matmul 内部是 fp16 操作数 + fp32 累加（见 [310P fp32 matmul 逐位复现卡](310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)），对 fp16 可精确表示的操作数无损，输出保持 fp32。

**边界 2：bf16 值超出 fp16 范围时 `_r` 不成立。** `_r` 依赖 bf16 值可被 fp16 精确表示（|x| ≤ 65504 且不低于 fp16 次正规范围）；超出时 `to(bf16).to(fp16)` 会溢出/丢精度，需改用 fp32 载体。

### 验证

bf16 的 matched/MERE 随修复步骤单调改善（同一 2×32×16×12 合成用例）：

| 步骤 | matched | maxabs | MERE |
|---|---|---|---|
| 权重对齐后、未补舍入 | 0.7834 | 9.766e-04 | 2.76e-01（比较器口径） |
| + bf16 舍入落点 + fp32-out Linear + fp32 softmax | 0.8672 | 9.766e-04 | 1.394e-02 |
| + fp32 bmm（操作数升 fp32） | **0.9997** | 4.883e-04 | 2.855e-05 |

### 设计决策

- 用 fp16 作载体：bf16 的 8 位尾数在本例取值范围内可被 fp16 的 10 位尾数与指数范围精确表示，`to(bf16).to(fp16)` 是精确的“落 bf16”；直接全程 bf16 会落到软件回退路径，且 bf16 例本就不进性能门。
- Linear 用 fp32_out 而不是 fp16 输出：fp16 输出会先舍入一次再落 bf16，构成双舍入；fp32 累加结果一次性落 bf16 才与参考一致。
- softmax 用 fp32：参考的 bf16 softmax 是 fp32 内部计算后落 bf16；310P 的 fp16 softmax 内部精度更低，直接落 bf16 会在小值处产生 1 ulp 偏差。
- `_r` 在非 bf16 路径为空操作：同一份代码覆盖三种 dtype；fp16/fp32 的 `_r` 恒等，实测逐位一致。

### 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：`50_HaloAttention/model_new_ascendc.py`（`_r`/`_linear`/attention 段）、`50_HaloAttention/precision/run_precision.py`（bf16 分派与 CPU literal）、`50_HaloAttention/probes/matmul_semantics_probe.py`（Q2 bf16 回退、Q3 bmm dtype 关系）。

## 310p 备选路线：整算子用 fp16 载体、出口回铸 bf16（PPA 实例）

### 现象

ParallelPolarizedSelfAttention 的 bf16 case 在 310P 上无法走 device 原生 bf16 路径：device golden 在 Conv2D 处 GE build 失败（500002）并终止进程；候选侧也不能直接用 bf16 算子。会话采用的候选路线是：把 bf16 输入转成 fp16（权重同样转 fp16），在 fp16 内跑完整个算子，输出再转回 bf16：

```python
bf16 = x.dtype == torch.bfloat16
xc = x.to(torch.float16) if bf16 else x
out = self._op(xc, ...)
if out.dtype != x.dtype:
    out = out.to(x.dtype)
```

用 dtype-faithful CPU 参考裁决，bf16 case 7/8 的结果：

```text
case  7 PASS matched=0.9905 maxabs=6.250e-02 MERE=1.794e-03 viol=0  cpu-ref
case  8 PASS matched=0.9957 maxabs=6.250e-02 MERE=1.586e-03 viol=0  cpu-ref
```

最终该算子全量 50/50 PASS（bf16 15 个 case 全走 CPU 参考）。

### 根因与适用条件

dav-m200 没有 bf16 计算硬件路径。bf16 与 fp16 都是 16 位浮点：bf16 是 8 位指数 + 8 位尾数，fp16 是 5 位指数 + 11 位尾数。对于本算子的输入/权重（随机 normal/uniform，量级 O(1-5)），所有值都在 fp16 的指数范围内，且 bf16 的 8 位尾数可以无损装入 fp16 的 11 位尾数——因此 `x.to(torch.float16)` 是无损的，fp16 计算在这些值上等价于“用更高尾数精度做 bf16 语义的计算”；出口 `to(bfloat16)` 再把结果按 bf16 舍入，匹配标称输出 dtype。

与“device 原生 bf16”的差异只在 fp16 与 bf16 的中间舍入点不同；裁决用 CPU 的 bf16 参考 + bf16 容差（本 trace 的 matched 0.99+、viol=0）覆盖了这一点。

**与上一节的分工**：上一节 HaloAttention 的 golden 在每个 op 输出处都落 bf16，缺失落点会把 `matched` 压到 0.78，必须逐点补 `to(bf16).to(fp16)`；PPA 实例的整条 fp16 计算后只在出口回铸 bf16 就能过 bf16 门（matched 0.99+、viol=0）。两条路线按 golden 的舍入点结构与算子的数值路径选择，不要互相否定：per-op 落点是“golden 确实逐 op 落 bf16 且差异可观测”时的路线；整算子 fp16 载体是“值域落在 fp16 内、bf16 门对中间舍入不敏感”时的 fastpath。

### 完整代码

候选侧 bf16→fp16→bf16（verbatim）：

```python
# model_new_ascendc.py
class ModelNew(nn.Module):
    def __init__(self):
        super().__init__()
        self._cache = {}
        import ppa_kernel  # noqa: F401  registers torch.ops.npu
        self._op = torch.ops.npu.parallel_polarized_attention

    def _layers(self, x):
        channel = x.shape[1]
        c2 = max(1, channel // 2)
        key = (channel, c2, x.device, x.dtype)
        if key in self._cache:
            return self._cache[key]
        rng_state = torch.get_rng_state()
        torch.manual_seed(hash(key) & 0xFFFFFFFF)
        ch_wv = nn.Conv2d(channel, c2, 1).to(device=x.device, dtype=x.dtype)
        ch_wq = nn.Conv2d(channel, 1, 1).to(device=x.device, dtype=x.dtype)
        ch_wz = nn.Conv2d(c2, channel, 1).to(device=x.device, dtype=x.dtype)
        ln = nn.LayerNorm(channel).to(device=x.device, dtype=x.dtype)
        sp_wv = nn.Conv2d(channel, c2, 1).to(device=x.device, dtype=x.dtype)
        sp_wq = nn.Conv2d(channel, c2, 1).to(device=x.device, dtype=x.dtype)
        torch.set_rng_state(rng_state)

        compute_half = x.dtype in (torch.float16, torch.bfloat16)
        cd = torch.float16 if compute_half else torch.float32
        entry = {
            "w_ch_wv": ch_wv.weight.detach().to(cd).contiguous(),
            ...
            "compute_dtype": cd,
        }
        self._cache[key] = entry
        return entry

    def forward(self, x, scale_factor=None):
        if x.numel() == 0:
            return x
        ws = self._layers(x)
        bf16 = x.dtype == torch.bfloat16
        xc = x.to(torch.float16) if bf16 else x
        out = self._op(xc,
                       ws["w_ch_wv"], ws["b_ch_wv"], ws["w_ch_wq"], ws["b_ch_wq"],
                       ws["w_ch_wz"], ws["b_ch_wz"], ws["ln_w"], ws["ln_b"],
                       ws["w_sp_wv"], ws["b_sp_wv"], ws["w_sp_wq"], ws["b_sp_wq"],
                       1 if bf16 else 0)
        if out.dtype != x.dtype:
            out = out.to(x.dtype)
        return out
```

### 设计决策

- 选择 fp16 而不是 fp32 作为模拟 dtype：fp16 的 11 位尾数 ≥ bf16 的 8 位，能无损承载 bf16 输入；同时比 fp32 快。
- 权重在 Python 侧按 dtype 缓存：`compute_half = x.dtype in (torch.float16, torch.bfloat16)`，bf16 case 的权重先按 bf16 构造（复刻 golden 权重流），再转 fp16。
- 输出统一在 op 出口按 case 标称 dtype 回铸（fp32/fp16/bf16 三态由 `out_bf16` 标志或 Python 侧 `to` 决定）。
- 没有采用“bf16 case 直接跳过”：会丢失 15/50 的覆盖；也没有采用“放宽容差”：bf16 本身有注册的容差，不需要额外放宽。

### 性能影响

- bf16 case 的 device golden 不可执行，标准脚本会把它计为 ref 失败并排除出性能 geomean；因此本路线没有 bf16 性能口径。
- 候选侧 fp16 计算与 fp16 case 同成本（参照路线：同算子 fp16 case 的 fp16 计算；来源平台：310p；未做单独性能实测，本轨迹无 profiling 数据）。

### 预防

- 先确认 `torch.npu.is_bf16_supported()`；为 False 时，bf16 case 的候选与参考都要走模拟路线。
- 模拟前检查数值范围：|v| 必须小于 fp16 上限 65504，且不能小到 fp16 subnormal 以下（约 6e-8）。
- 权重先按 bf16 构造（复刻 golden 权重流）再转 fp16，不要直接用 fp16 随机初始化。
- 输出按 case 标称 dtype 回铸，并在报告里标注哪些 case 用了模拟。

## 验证信号

以下信号来自 310P（Ascend310P3，dav-m200）L4 迁移会话的 HaloAttention bf16 精度调试（同一合成用例 + 最终 50 例精度运行）。

- 仅补舍入落点：bf16 `maxdiff=9.766e-04`、`MERE=0.0163`（原始口径）；比较器 `matched=0.7834`（来源平台：310p；证据等级：tool_observed）。
- 加 fp32-out Linear + fp32 softmax：比较器 `matched=0.8672`、`MERE=0.0139`（来源平台：310p；证据等级：tool_observed）。
- 加 fp32 bmm（操作数升 fp32）：`matched=0.9997`、`maxabs=4.883e-04`、`MERE=2.855e-05`；同轮 fp16/fp32 仍逐位一致（来源平台：310p；证据等级：tool_observed）。
- `torch.bmm(..., out=fp32)` 不支持：`expected dtype Half but got dtype Float ... ERR01002 OPS invalid type`（来源平台：310p；证据等级：tool_observed）。
- 全量：15 个 bf16 例 `matched≥0.996`，整算子 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

增量（PPA 整算子 fp16 载体，310P）：
- bf16 case 7 PASS：`matched=0.9905`、`maxabs=6.25e-2`、`MERE=1.79e-3`、`viol=0`（来源平台：310p；证据等级：tool_observed）。
- bf16 case 8 PASS：`matched=0.9957`、`maxabs=6.25e-2`、`MERE=1.59e-3`、`viol=0`（来源平台：310p；证据等级：tool_observed）。
- 全量 50/50 PASS（bf16 15 个 case 用 CPU dtype-faithful 参考）（来源平台：310p；证据等级：tool_observed）。
- 优化版 v2 全量 50/50 PASS，worst case36 `matched=0.9685`、`viol=0`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只适用于“golden 逐 op 落 bf16”的语义；若 golden 使用融合算子（中间不落 bf16），舍入落点集合需按实际 op 重新枚举。
- 本卡不主张“fp16 载体可逐位对齐 CPU fp64”：它复现的是 golden 的逐 op bf16 落点；若参考真值是 CPU fp64（无 bf16 量化），该路线不适用。
- `_r` 依赖 bf16 值在 fp16 范围内可精确表示；|x| > 65504 或低于 fp16 次正规范围时需改载体（如 fp32）。
- bmm 的 fp32-out 形式在 310P/torch_npu 上报 ERR01002；必须走“操作数升 fp32”的替代路径。
- `platforms` 仅 `[310p]`；其他平台未验证，推断可迁移。
- 未决项（优先）：用真实 bf16 硬件平台复测同一算子，确认“复现 golden 舍入落点”的思路在原生 bf16 平台上是否仍必要。
- 整算子 fp16 载体路线只在数值处于 fp16 表示范围时成立：bf16 可表示到约 ±3.4e38，fp16 最大 65504；大值会溢出为 inf，小值会下溢。
- 整算子 fp16 载体的中间结果也可能超出 fp16 范围（例如大 channel 的累加、exp）；本算子的随机输入没有触及，其他算子需要单独评估。
- 与原生 bf16 相比，fp16 模拟的中间舍入不同；对 bf16 容差（本 trace matched 0.99+）足够，但对更严格的 bf16 语义（要求逐位）不适用。
- 未验证：其他 bf16 算子（attention matmul、softmax 等）在整算子 fp16 模拟下的误差累积。
- 未决项（PPA 路线）：确认 benchmark 之外是否存在 bf16 输入超出 fp16 范围的 case，并给出范围检查的通用探针。

## 坏实践

- 全程 fp32 累加、只在末尾 cast 一次，却声称能对齐 golden 的每-op bf16 舍入链。
- 只看最终输出 dtype，不检查中间操作数是否在 golden 的 dtype 边界上舍入。
- 用 fp16 输出再 cast 回 bf16 代替 fp32-out 路径（`torch.bmm(..., out=fp32)` 不支持，应让操作数升 fp32）。
