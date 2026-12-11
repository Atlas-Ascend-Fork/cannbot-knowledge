---
type: "Runbook"
title: 310P 无 bf16 硬件 — 参考须 dtype-faithful
description: dav-m200 无 bf16 硬件，golden 的 bf16 conv 在设备抛 EZ3002；bf16 精度须用 CPU dtype-faithful 参考裁决。
tags: [task.migration, task.testing, topic.precision, topic.architecture]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: [310p]
---

# 310P 无 bf16 硬件 — 参考须 dtype-faithful

## 现象

310P L4 的四个算子（GCModule / DAModule / CrissCrossAttention / DoubleAttention）benchmark 都包含 bf16 case（GCModule 13 个、DAModule 2 个、CrissCrossAttention 16 个、DoubleAttention 若干）。直接在 device 1 上跑冻结 benchmark 的 bf16 case 时，golden 自身就崩溃：

```
Unsupported_Operator(EZ3002): Optype [TransData] of Ops kernel [AIcoreEngine] is unsupported.
...
Optype [TransData] of Ops kernel [DNN_VM_HOST_CPU_OP_STORE] is unsupported.
Reason: Transdata op, groups should be greater than 1, but now is 1.
No supported Ops kernel and engine are found for [trans_TransData_59], optype [TransData].
RuntimeError: The Inner error is reported as above. ... current working operator name is Conv2D.
```

即 bf16 的 `F.conv2d` 在 310P 上**不可执行**，不是“慢速回退”。把 golden 移到 CPU 上跑 bf16 时，另一个问题出现：CrissCrossAttention 的 `_INF` 是 fp32 常量，`cat` 后整行被提升成 fp32，CPU 上的 `bmm(bf16, fp32)` 直接报 dtype 错误：

```
RuntimeError: expected m1 and m2 to have the same dtype, but got: c10::BFloat16 != float
```

逐 dtype 的 golden 可执行性探针结果（CrissCrossAttention）：

```
--- case 0 [1, 32, 7, 7] torch.float32 ---
  device golden OK ...
  cpu golden OK ...
--- case 1 [1, 64, 5, 5] torch.float16 ---
  device golden OK ...
  cpu golden FAILED: expected m1 and m2 to have the same dtype, but got: c10::Half != float
--- case 2 [1, 64, 7, 9] torch.bfloat16 ---
  device golden FAILED: ... current working operator name is Conv2D.
  cpu golden FAILED: expected m1 and m2 to have the same dtype, but got: c10::BFloat16 != float
```

同根因的两个 500002 触发面（batch3 合并，另一条 310P 轨迹）：HaloAttention 的冻结 golden 在 device 上跑 bf16 时，图构建阶段 `TransData` 找不到 bf16 kernel，报 `No supported Ops kernel ... [trans_TransData_2][TransData] ... build op model failed, result = 500002`；ParallelPolarizedSelfAttention 的 bf16 golden 则在 `Conv2D` 处 GE build 失败（`build op model failed, result = 500002`），并且 `The process exits for this inner error, and the current working operator name is Conv2D.`——GE 失败会终止进程。两例的共同判别信号相同：bf16 张量/cast 探针本身 PASS，失败发生在 golden 的图构建阶段；差异只在触发 op（布局变换 `TransData` vs `Conv2D`）。同时必须保留反例：OutlookAttention 与 GlobalFilter 的 golden 先 `.float()` 升 fp32，bf16 例在设备上可正常跑，不能把“bf16 golden 不可执行”外推到所有算子。

## 适用场景

- 工程形态：Kernel 直调 / B 类算子拼接迁移，精度评测阶段。
- API 路径：冻结 benchmark 的 `Model`（`F.conv2d` / `bmm` / `_INF` 常量）、CPU 参考执行、host `to(at::kFloat)` / `to(at::kBFloat16)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu 2.9.0（与 frontmatter `platforms` 一致）。
- 适用粒度：platform_wide（310P 无 bf16 硬件；具体 op 支持面随 CANN 版本变化）。
- 路线优先级：recommended_fastpath（bf16 用 CPU dtype-faithful 参考 + host widen）。
- 明确不适用 / 未验证场景：其他有 bf16 硬件的平台不适用；bf16 的 CPU 与设备数值差异未逐位验证，只在 benchmark 容差内验证。

- 参考路径必须按 case dtype 预选：执行前从 case 定义/输入 dtype 判定 bf16 case，直接交给 CPU dtype-faithful 参考；不得用 `try/except` 在 device golden 失败后回退（GE 失败会终止进程，回退分支没有机会执行）。
- 不得外推：本卡只证明“部分 bf16 golden 在 dav-m200 上不可执行”；OutlookAttention/GlobalFilter 的 golden 先 `.float()`，bf16 例可跑。是否可执行取决于 golden 的 op 组合（尤其布局变换/`Conv2D`），要逐算子探测。

## 判别方法

1. 先按 dtype 分别跑冻结 golden：device 与 CPU 各一次，记录哪一侧可执行。
2. 设备侧报 `EZ3002`/`TransData` 时，按“硬件不支持”处理，不要重试或改 tolerance。
3. CPU 侧报 dtype mismatch 时，检查参考里是否有 fp32 常量（如 `_INF`）把整条链提升；把常量转成输入 dtype（`-inf`/`0` 值保持不变）再跑。
4. 候选侧：bf16 host widen 到 fp32 计算，在 golden 的 dtype 边界（如 residual add 前）round 回 bf16，再与 CPU bf16 golden 比较。

完整探针脚本：

```python
# cc_probe.py：逐 dtype 检查 golden 在 device / CPU 的可执行性
import importlib.util, torch, torch_npu
spec = importlib.util.spec_from_file_location("t", "/home/<user>/ascendc-kernelgen-data/npu_benchmark/level4/44_CrissCrossAttention.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
g = m.get_input_groups()
for ci in [0, 1, 2]:
    x = g[ci][0]
    print(f"--- case {ci} {list(x.shape)} {x.dtype} ---")
    try:
        md = m.Model().to("npu:0")
        with torch.no_grad(): o = md(x.to("npu:0"))
        print("  device golden OK", o.shape, o.dtype, float(o.float().abs().max()))
    except Exception as e:
        print("  device golden FAILED:", str(e)[:200])
    try:
        mc = m.Model()
        with torch.no_grad(): o = mc(x)
        print("  cpu golden OK", o.shape, o.dtype)
    except Exception as e:
        print("  cpu golden FAILED:", str(e)[:160])
```

## 补充实例：TransData 与 Conv2D 两个 500002 触发面（batch3 合并）

### 实例一：HaloAttention — TransData 图构建失败

在 310P 上给 HaloAttention 跑 bf16 精度时，先把冻结 benchmark 的 `Model` 用 bf16 输入放到 device 上，设备侧直接报图构建失败，拿不到任何参考输出：

```text
        No supported Ops kernel and engine are found for [trans_TransData_2], optype [TransData].
        Failed to select engine for [trans_TransData_2][TransData].[FUNC:operator()][FILE:engine_place.cc][LINE:152]
        RunAllSubgraphs failed, graph=online.[FUNC:RunAllSubgraphs][FILE:engine_place.cc][LINE:125]
        build graph failed, graph id:1, ret:4294967295[FUNC:BuildModelWithGraphId][FILE:ge_generator.cc][LINE:1603]
        [Build][SingleOpModel]call ge interface generator.BuildSingleOpModel failed. ge result = 4294967295[FUNC:ReportCallError][FILE:log_inner.cpp][LINE:148]
        [Build][Op]Fail to build op model[FUNC:ReportInnerError][FILE:log_inner.cpp][LINE:132]
        build op model failed, result = 500002[FUNC:ReportInnerError][FILE:log_inner.cpp][LINE:132]
```

同一平台上 bf16 张量本身可用（探针 `bf16 tensor | PASS`、`f32->bf16 PASS`），所以不是 dtype 被禁，而是 golden 前向里的布局变换（`TransData`）没有 bf16 kernel，整图构建失败。按“按 case dtype 预选 CPU 参考”的路线，bf16 例直接交给 CPU dtype-faithful literal：

```python
        t0 = time.time()
        if dtype == torch.bfloat16:
            # frozen golden cannot execute bf16 on dav-m200 (TransData unsupported):
            # binding truth = CPU dtype-faithful literal with the device-key weights
            dim_head, heads = 64, 8
            cpu_model = _cpu_literal_model(xd.shape[1], block, halo, dim_head, heads, dtype)
            with torch.no_grad():
                ref = cpu_model(x, block, halo)
        else:
            with torch.no_grad():
                ref = golden(xd, block, halo)
```

构建 CPU literal 时的连带坑：用“先 `nn.Linear(...)`（默认 fp32）再 `weight.data.copy_(bf16_weights)`”克隆权重时，`copy_` 会把 bf16 源 cast 进 fp32 目标，模型并不是 bf16，CPU `F.linear` 报 `expected m1 and m2 to have the same dtype, but got: c10::BFloat16 != float`。必须先 `.to(dtype)` 建模块再 `copy_`：

```python
# before
lin = nn.Linear(shp[1], shp[0], bias=src.bias is not None)
lin.weight.data.copy_(src.weight.detach().to("cpu", torch.float32).to(dtype))
if src.bias is not None:
    lin.bias.data.copy_(src.bias.detach().to("cpu", torch.float32).to(dtype))
# after
lin = nn.Linear(shp[1], shp[0], bias=src.bias is not None).to(dtype)
lin.weight.data.copy_(src.weight.detach().to("cpu", torch.float32).to(dtype))
if src.bias is not None:
    lin.bias.data.copy_(src.bias.detach().to("cpu", torch.float32).to(dtype))
```

（权重 seed/key 的正确取法见 [benchmark 权重 cache key 卡](benchmark_weight_cache_key_dtype_device.md)：CPU literal 必须用 NPU key 重建权重。）

### 实例二：ParallelPolarizedSelfAttention — Conv2D 图构建失败且进程退出

迁移 ParallelPolarizedSelfAttention 时，该 benchmark 有 15 个 bf16 case。用标准检查脚本跑精度时，进程只完成 6 个 PASS case 后就以 GE 错误结束：

```text
build graph failed, graph id:75, ret:4294967295[FUNC:BuildModelWithGraphId][FILE:ge_generator.cc][LINE:1603]
[Build][SingleOpModel]call ge interface generator.BuildSingleOpModel failed. ge result = 4294967295[FUNC:ReportCallError][FILE:log_inner.cpp][LINE:148]
[Build][Op]Fail to build op model[FUNC:ReportInnerError][FILE:log_inner.cpp][LINE:132]
build op model failed, result = 500002[FUNC:ReportInnerError][FILE:log_inner.cpp][LINE:132]
```

分离测试确认失败在 **golden 侧**：候选在对应 case 上能直接跑通；device golden 报

```text
device golden FAIL: RuntimeError The Inner error is reported as above. The process exits for this inner error, and the current working operator name is Conv2D.
cpu golden OK torch.Size([8, 32, 73, 53]) torch.bfloat16 2.7306020259857178
```

即 dav-m200 没有 bf16 Conv2D device kernel，golden 自己在 Conv2D 处构建失败；并且这个 GE 失败会**终止进程**，`try/except` 之后再回退到 CPU 参考并不可行。解决方式：在触碰 device 之前，先从 case 定义的 dtype 字段判定哪些 case 是 bf16，直接把这些 case 交给 dtype-faithful CPU 参考（`--cpu-ref-cases ...`），候选侧把 bf16 值转 fp16 计算、结果回铸 bf16。

CPU 参考（verbatim，复刻 golden 公式并在标称 dtype 下求值）：

```python
# scripts/cpu_ref_57.py
from __future__ import annotations
import torch
import torch.nn as nn
import torch.nn.functional as F

_CACHE = {}

def _modules(x_cpu, device):
    channel = x_cpu.shape[1]
    c2 = max(1, channel // 2)
    key = (channel, c2, device, x_cpu.dtype)
    if key in _CACHE:
        return _CACHE[key]
    rng_state = torch.get_rng_state()
    torch.manual_seed(hash(key) & 0xFFFFFFFF)
    ch_wv = nn.Conv2d(channel, c2, 1)
    ch_wq = nn.Conv2d(channel, 1, 1)
    ch_wz = nn.Conv2d(c2, channel, 1)
    ln = nn.LayerNorm(channel)
    sp_wv = nn.Conv2d(channel, c2, 1)
    sp_wq = nn.Conv2d(channel, c2, 1)
    torch.set_rng_state(rng_state)
    mods = (ch_wv, ch_wq, ch_wz, ln, sp_wv, sp_wq)
    _CACHE[key] = mods
    return mods

def reference(group, device):
    """Golden formula on CPU in the input's nominal dtype (bf16/fp16/fp32)."""
    x = group[0] if isinstance(group, (list, tuple)) else group
    if x.numel() == 0:
        return x
    b, c, h, w = x.shape
    c2 = max(1, c // 2)
    ch_wv, ch_wq, ch_wz, ln, sp_wv, sp_wq = _modules(x, device)
    dtype = x.dtype
    ch_wv = ch_wv.to(dtype); ch_wq = ch_wq.to(dtype); ch_wz = ch_wz.to(dtype)
    ln = ln.to(dtype); sp_wv = sp_wv.to(dtype); sp_wq = sp_wq.to(dtype)

    ch_wv_out = ch_wv(x).view(b, c2, -1)
    ch_wq_out = ch_wq(x).view(b, -1, 1)
    ch_wq_out = F.softmax(ch_wq_out, dim=1)
    ch_wz_out = torch.matmul(ch_wv_out, ch_wq_out).unsqueeze(-1)
    ch_wz_out = ch_wz(ch_wz_out).view(b, c, 1).permute(0, 2, 1)
    ch_weight = torch.sigmoid(ln(ch_wz_out)).permute(0, 2, 1).view(b, c, 1, 1)
    channel_out = ch_weight * x

    sp_wv_out = sp_wv(x).view(b, c2, -1)
    sp_wq_out = F.adaptive_avg_pool2d(sp_wq(x), (1, 1)).view(b, -1, 1)
    sp_wq_out = F.softmax(sp_wq_out.permute(0, 2, 1), dim=-1)
    sp_wz_out = torch.matmul(sp_wq_out, sp_wv_out).view(b, 1, h, w)
    spatial_out = torch.sigmoid(sp_wz_out) * x
    return spatial_out + channel_out
```

`check_impls.py` 的关键改动（verbatim）：

```python
    parser.add_argument("--cpu-ref", default="", help="module with reference(cpu_inputs, device) fallback")
    parser.add_argument("--cpu-ref-cases", default="", help="case indices to use the CPU reference for")
...
    cpu_ref_mod = None
    if args.cpu_ref:
        cpu_ref_mod = load_module(Path(args.cpu_ref).resolve(), "cpu_ref_impl")
    cpu_cases = {int(x) for x in args.cpu_ref_cases.split(",") if x.strip()}
...
            if cpu_ref_mod is not None and idx in cpu_cases:
                ref_out = cpu_ref_mod.reference(clone_group(groups[idx]), device)
                if isinstance(ref_out, torch.Tensor):
                    ref_out = ref_out.to(device)
                used_cpu_ref = True
```

候选侧 bf16→fp16→bf16（verbatim，来自 `model_new_ascendc.py`）：

```python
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

调用方式：

```bash
ASCEND_RT_VISIBLE_DEVICES=5 python3 scripts/check_impls.py \
  --cpu-ref scripts/cpu_ref_57.py \
  --cpu-ref-cases 6,7,8,20,21,22,23,24,25,26,37,38,39,40,41
```

### 两个触发面的合并结论

- 共同根因：dav-m200 无 bf16 device 计算路径；golden 的 bf16 图在构图阶段失败（`500002`），不是“慢速回退”。
- 触发面不同：HaloAttention 是布局变换 `TransData`；ParallelPolarizedSelfAttention 是 `Conv2D`，且失败直接终止进程。
- 处置相同：按 case dtype **预选** CPU dtype-faithful 参考；不可依赖 `try/except` 回退；候选侧在 fp16 内计算后回铸 bf16（需确认量级在 fp16 范围内）。
- 反例：OutlookAttention/GlobalFilter 的 golden 先 `.float()`，bf16 例在设备上可跑；不得外推。

## 根因

dav-m200 没有 bf16 硬件。对 conv 路径，设备侧不是“回退到慢速实现”，而是直接选不到算子（`EZ3002`/`TransData` unsupported）；对 matmul/bmm 路径，可能走软件回退，但精度与 CPU 不一致。因此：

- bf16 case 的 golden 在设备上不可执行，不能拿设备 golden 做参照；
- 把 golden 原样搬到 CPU 时，参考里的 fp32 常量（`_INF`）会触发 dtype promotion，使 `bmm` 两侧 dtype 不同；
- 只有“CPU bf16 golden + dtype-faithful 常量 + 候选侧 host widen/round”三者配合，才能得到可裁决的 bf16 结果。

## 解决配方

### 1. 精度 runner 对 bf16 走 CPU golden（GCModule / DAModule / #44 / #47 共用）

```python
        args_i = [to_dev(v) for v in groups[i]]
        is_bf = isinstance(args_i[0], torch.Tensor) and args_i[0].dtype == torch.bfloat16
        cand = ModelNew().to("npu:0").eval()
        with torch.no_grad():
            if is_bf:
                # dav-m200 has no bf16 hardware: the frozen Model's bf16 convs
                # cannot run on device (EZ3002), so the dtype-faithful golden is
                # the same frozen Model executed on CPU with bf16 semantics.
                golden = task.Model().eval()
                g = golden(*[v.cpu() if isinstance(v, torch.Tensor) else v for v in args_i])
                g = g.to("npu:0")
            else:
                golden = task.Model().to("npu:0").eval()
                g = golden(*args_i)
            c = cand(*args_i)
```

### 2. #44 的 `_INF` dtype-faithful shim（只作用于比较，不修改 frozen 文件）

```python
                golden = task.Model().eval()
                # dtype-faithful reference shim (documented): the frozen
                # golden's `_INF` builds an fp32 constant, which promotes the
                # concat to fp32 and makes `bmm(fp16/bf16, fp32)` a dtype error
                # on CPU.  `_INF` is an exact {-inf, 0} constant, so casting it
                # to the input dtype is value-preserving.  The frozen file is
                # not modified; the shim is scoped to this comparison only.
                _orig_inf = golden._INF
                _dt = args_i[0].dtype
                golden._INF = (lambda size, device, _d=_dt, _o=_orig_inf: _o(size, device).to(_d))
                g = golden(*[v.cpu() if isinstance(v, torch.Tensor) else v for v in args_i])
                g = g.to("npu:0")
```

### 3. 候选侧 host widen / round（以 GCModule 为例）

（示意：本 trace 未逐字保留 GCModule 的完整 `gcm_pipeline` widen/round 函数；本段只展示 dtype 边界的写法，复用前需按语义补齐；可执行的 host 侧完整函数见 [CANN 9.0.0 bf16 cast 卡](../performance/bf16_cast_aicpu_dispatch_to_aicore_cvt.md)。）

```cpp
    if (dt == at::kBFloat16) {
        // host widen (dav-m200 has no bf16 hardware; the golden's bf16 convs
        // cannot execute on device).  Round the transform output back to bf16
        // before the residual add, mirroring the golden's bf16 tensor boundary.
        auto xf = xc.to(at::kFloat);
        ...
        auto y2f = gcm_pipeline(xf, ...);
        auto y2b = y2f.to(at::kBFloat16).to(at::kFloat);
        return (xf + y2b).to(at::kBFloat16);
    }
```

## 设计决策

- 选择 CPU bf16 golden 而不是把候选输出当 golden：任务书明确禁止；候选与参考必须独立。
- 选择在 precision runner 内 monkeypatch `_INF`，而不是改冻结 benchmark：frozen 文件不可修改；`-inf`/`0` 常量转 dtype 是值保持的，语义不变。
- 选择 host widen + 单次 round，而不是在 kernel 内做 bf16：310P 无 bf16 硬件，kernel 内 bf16 无法执行；host widen 后所有算术在 fp32，最后一次 round 对应 golden 的 dtype 边界。
- 当前方案属 recommended_fastpath。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9.0，device 1。
- 相关文件：
  - `48_GCModule/precision/prec_run.py`、`44_CrissCrossAttention/precision/prec_run.py`、`46_DAModule/precision/prec_run.py`、`47_DoubleAttention/precision/prec_run.py`
  - `44_CrissCrossAttention/precision/structural_check.py`
  - 各算子 `model_new_ascendc.py` 的 bf16 widen/round
- 探针：`/tmp/cc_probe.py`（本卡内联）。

## 预防

- bf16 case 先确认 golden 在设备上是否可执行；`EZ3002`/`TransData` 表示不可执行，不是慢。
- CPU 参考的权重生成 cache key 不得包含 device（`cpu` vs `npu` 会生成不同权重）；本会话 中 DAModule 的两个 bf16 case 一开始 matched≈0.01 就是由此造成，固定 key 后 2/2 通过。
- 参考里的 `-inf`/`0` 常量要转成输入 dtype，避免 dtype promotion 改变整条链。
- host widen 后要在 golden 的 dtype 边界 round 回 bf16，不能只在最后输出 round 一次（中间张量 dtype 可能影响 golden 的舍入位置）。
- 不要把“bf16 精度失败”简单归因于 kernel；先分清 golden 可执行性、权重一致性、dtype promotion 三个来源。

- ParallelPolarizedSelfAttention 的 bf16 candidate 用 fp16 模拟前，先确认输入/权重/中间值量级在 fp16 范围内（|v| < 65504，且不低于 fp16 最小 subnormal 6e-8）；bf16 的指数范围约 ±3.4e38，远大于 fp16。
- 不要把“bf16 golden 不可执行”外推到所有算子：OutlookAttention/GlobalFilter 的 golden 先 `.float()`，bf16 例可跑。
- CPU literal 克隆权重时先 `.to(dtype)` 再 `copy_`；`copy_` 按目标张量 dtype 落盘，否则模型仍是 fp32。

## 验证信号

本卡来自 310P L4 四个算子的 bf16 精度评测与参考修复。

- GCModule bf16 case 在设备 golden 上抛 `EZ3002`/`TransData unsupported`，报错 operator 为 `Conv2D`（来源平台：310p；证据等级：tool_observed）。
- CrissCrossAttention case 1 fp16 CPU golden 报 `c10::Half != float`；case 2 bf16 device golden 在 `Conv2D` 失败、CPU golden 报 `c10::BFloat16 != float`（来源平台：310p；证据等级：tool_observed）。
- GCModule 用 CPU bf16 golden 后样例 9/9 通过，最终全量 50/50（bf16 maxabs ≤3.125e-02，1 ulp 量级）（来源平台：310p；证据等级：tool_observed）。
- DAModule 两个 bf16 case 修复后 2/2 通过（case 25 matched=0.999658 maxabs=6.250e-02），最终全量 50/50（来源平台：310p；证据等级：tool_observed）。
- CrissCrossAttention 与 DoubleAttention 全量精度 50/50（含 bf16 的 CPU 参考裁决）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- bf16 的 CPU golden 与真实 bf16 硬件的数值语义可能有差异；本会话 只在 benchmark 容差（rtol/atol 1.56e-2、max_abs_limit 1.0）内验证。
- 若其他 benchmark 的权重 cache key 含 device，CPU golden 会拿到不同权重；必须逐 benchmark 检查。
- 推断可迁移：其他无 bf16 硬件的 dav-m200 平台，未验证。
- 未决项：无。

- HaloAttention bf16 device golden：`No supported Ops kernel ... [trans_TransData_2][TransData]`、`build op model failed, result = 500002`；同平台 bf16 tensor/cast 探针 PASS（来源平台：310p；证据等级：tool_observed）。
- HaloAttention bf16 软件回退相对代价：同形状下 bf16 linear 比 fp16 linear 慢 **379.1×**（参照路线：fp16 linear；来源平台：310p；证据等级：tool_observed）——bf16 性能比值没有意义，应从性能门剔除。
- HaloAttention CPU literal 裁决：已跑 bf16 例 `matched=0.9970/0.9990/0.9979`、`MERE=1.1e-4–3.0e-4`，最终 15 个 bf16 例 PASS、整算子 50/50（来源平台：310p；证据等级：tool_observed）。
- ParallelPolarizedSelfAttention bf16 device golden 在 `Conv2D` 处失败：`build op model failed, result = 500002`、`The process exits for this inner error`；同 case CPU golden 输出 bf16 shape/dtype 正确（来源平台：310p；证据等级：tool_observed）。
- 预选 CPU 参考后该算子 bf16 case 7/8 PASS：matched 0.9905/0.9957、maxabs 6.25e-2、viol=0；最终全量 50/50（来源平台：310p；证据等级：tool_observed）。

## 坏实践

- 把 bf16 当成“慢速回退”而不是“不可执行”；conv 路径直接报错，matmul 路径才可能回退。
- 把候选输出当 bf16 golden，或为了让 bf16 过门而放宽容差。
- 直接修改冻结 benchmark 的 `_INF` 或阈值；正确做法是在 precision runner 内做受控 shim 并记录。
- 只 round 最终输出，不在 golden 的 dtype 边界 round 中间张量。

- 先跑 device golden，再指望 `try/except` 后回退 CPU 参考：GE 失败会让进程直接退出，回退代码没有机会执行。
- 把 bf16 case 的 device golden 失败当成候选实现的精度失败；或把“某个算子 bf16 golden 不可执行”外推到所有 bf16 算子。
- 在 CPU literal 里用 fp32 模块 + `copy_` 注入 bf16 权重，误以为模型已是 bf16。

## 误诊

- 最初把 DAModule bf16 的 matched≈0.01 当作 kernel 精度问题；实际是 CPU golden 的权重 cache key 含 `x.device`（cpu vs npu），CPU 参考与 ModelNew 用了不同权重。固定 key device 后 2/2 通过。
- 最初以为 CPU golden 能直接跑 bf16；`_INF` 的 fp32 promotion 让 `bmm` dtype 不匹配，必须做 dtype-faithful shim。

- ParallelPolarizedSelfAttention 最初的 GE build 失败（500002）发生在 `check_impls` 运行里，agent 先怀疑候选的 LayerNorm/conv/matmul 形状；直接对候选跑对应 case 全部成功，才把失败定位到 golden 的 bf16 Conv2D（证据等级：tool_observed）。
- 随后 ours vs cpu-ref 出现 matched=0.0/maxabs=8.625，一度怀疑 bf16 的 fp16 计算溢出；真正原因是 CPU 参考的权重流 key 不同（CPU/npu key 生成不同权重），不是 bf16 模拟本身（证据等级：tool_observed）。
