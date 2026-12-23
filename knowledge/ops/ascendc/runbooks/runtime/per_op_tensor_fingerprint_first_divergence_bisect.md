---
type: "Runbook"
title: "逐算子张量指纹二分定位首个分叉"
description: "用 Proxy 包住 torch.ops，对每次调用后的每个张量参数记 numel/采样和/absmax/前 256 值；两个 DSO 各跑一次同一 case，按调用序找第一个分叉。"
tags: [task.debugging, topic.implementation.debugging, topic.precision]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---
# 逐算子张量指纹二分定位首个分叉

## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上，WeightedPermuteMLP 的一次 kernel 改造后出现“最难查的一类失败”：

- 全量 50 例精度：48 PASS、2 FAIL（失败的是大 C：3824 与 16384）；
- 确定性门禁：**50/50 bit-exact**（两次前向逐位一致）。

后者把“竞态”排除，说明是**确定性逻辑错**：代码每次都算错，但错得很稳定。算子由 8 个自研 op、每前向 13 次 launch 组成（acast → 3 路 GEMM → restore → meanlim → fc1 → gelu → fc2 → softmax3 → combine → proj → final），最终输出只有两个大 shape 错；此时若只看最终 `max_abs_error`，无法判断是哪个中间张量先坏。

需求：在不改 kernel、不加 dump 语句的前提下，**按调用序**找到第一个与旧版本不同的张量参数。

## 适用场景

- 工程形态：torch-extension raw-launch，模型侧用 `torch.ops.<ns>.<op>` 直调自研算子；一次前向有多次算子调用。
- API 路径：Python `torch.ops`、`torch.npu.synchronize()`、`torch.save`/`torch.load`；GPU/NPU 张量 `.detach().cpu()`。
- 验证过的平台与 CANN 版本：Ascend310P3（注册平台 `310p`）+ CANN 9.0.0 + torch_npu 2.9.0.post2.dev20260410。
- 适用粒度：`platform_wide`（调试方法本身与代际无关；已在 310P 的 NPU 路径实测）。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：有竞态/非确定性时不能用“两次运行逐位比较”定位（此时应先用重复前向判据区分竞态）；不适用于 host 侧大量 ATen 计算的算子（Proxy 只包 `torch.ops`）。

## 判别方法

1. **先用确定性门禁分流**：同一进程两次前向输出不一致 → 竞态/同步问题；一致但错 → 确定性逻辑错。本例是后者。
2. **包一层 Proxy**：在执行模型前把 `module.OPS` 替换成包装对象；每次调用原 op 后 `torch.npu.synchronize()`，然后对**每个张量实参**记录指纹。指纹键 = `<调用序号>_<op名>_<参数下标>`，调用序号即执行顺序。
3. **两个 DSO 各跑一次**：同一 case、同一输入，先加载旧 DSO 跑出 `opt29.pt`，再换新 DSO 跑出 `opt30.pt`（两次都在同一设备上顺序跑，避免并发干扰）。
4. **按调用序 diff**：按 key 排序，比较 `head` 的逐元素最大差与采样和；第一个不同的 key 就是“首个分叉”。
5. **在分叉张量上做全量 dump + 列分布**：把该张量整块存下来，按 NZ block-col 归约 `max|diff|`，看差异从哪一列/哪一段开始。

## 原始观测（本例）

第一层指纹（每个参数只存采样和/absmax/前 256 值）直接给出首个分叉：

```text
005_meanlim_4 numel= 2099200 diff_head=0.000e+00 sum -3.100880e+00 vs -2.864835e+00 absmax 1.0537e+00 vs 1.0430e+00
006_gemm3v2_0 numel= 2099200 diff_head=0.000e+00 sum -3.100880e+00 vs -2.864835e+00 absmax 1.0537e+00 vs 1.0430e+00
006_gemm3v2_13 numel= 8320 diff_head=4.449e-01 sum 1.224867e+01 vs 1.016197e+01 absmax 7.2778e-01 vs 5.2620e-01
007_gelu_0 numel= 8320 diff_head=4.449e-01 ...
```

注意 `diff_head=0.000e+00` 但 `sample_sum` 不同——前 256 个元素没变，变化在张量后段。这也解释了为什么只看输出会漏。

第二层（只 dump meanlim 的第 3/4/5 个参数全量）给出精确位置：

```text
mean torch.Size([2, 16384]) equal True
aMh torch.Size([1025, 128, 16]) equal False   aMh diff max 1.4461183547973633
aMl torch.Size([1025, 128, 16]) equal True
differing NZ block-cols: 512 first [128, 129, ...] last [..., 1023] of 1025
block-col -> real col range: 2048
```

“fp32 源逐位相同、lo limb 逐位相同、只有 hi limb 从真实列 2048 之后开始不同”——一步把范围缩到“hi limb 缓冲区尾部被覆盖”，随后核对声明偏移即找到根因（见同批“UB 半字偏移”卡）。

## 设计决策

- **采样而非全量**：第一版对每个张量算 fp64 全和，大 C 例（C=16384）的 CPU 侧计算/传输过慢；改成“等间隔采样 4096 个点 + 前 256 值”，10 分钟级完成 72 个张量。
- **按调用序号做键**：算子名会重复（每前向多次 gemm3v2、softmax3），必须带执行序号才能表达“第一次分叉”。
- **每次都 `torch.npu.synchronize()`**：保证读到的张量是该 op 完成后的值，而不是异步队列里的中间态。
- **先粗后细**：第一层只找 op；第二层只对可疑 op 的指定参数做全量 dump；第三层再按 NZ block-col 归约看列分布。避免一上来就 dump 全部大张量。
- 被放弃的候选：在 kernel 里加 `printf`/dump 到 GM（要改 kernel、重建、可能改变时序，且不确定性与性能都会变）。

## 系统信息

- 平台：Ascend310P3（dav-m200 / NpuArch=2002），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- 目录：`/tmp/dbg100/{dump_summary.py,dump_meanlim.py}`；产物 `/tmp/dbg100/{opt29.pt,opt30.pt,ml_opt29.pt,ml_opt30.pt}`。
- 前置：模型固定为 `model_new_ascendc.py`，输入为该 case 的冻结 `.pt`；两个 DSO 通过替换 `kernel/build/wpmm_ext...so` 切换。
- 说明：本 trace 未提供 subagents 目录；该脚本在主会话内编写并运行。

## 完整代码

`/tmp/dbg100/dump_summary.py`（逐字；采样版，避免大张量全和导致 CPU 侧过慢/OOM）：

```python
#!/usr/bin/env python3
"""Compact per-op tensor fingerprints for one frozen case (to diff two DSOs).

For every tensor argument after every wpmm310p call we record: numel, dtype,
fp64 sum, max |v|, and the first 256 flattened values.  That is enough to find
the first diverging intermediate without writing GBs of dumps.
"""
import importlib.util
import sys
from pathlib import Path

import torch
import torch_npu  # noqa: F401

TASK = Path('/home/<user>/a5_ops_slim_workspace/tasks/level4_310p_100_WeightedPermuteMLP_20261110')
case = int(sys.argv[1])
out = Path(sys.argv[2])
torch.npu.set_device(0)
spec = importlib.util.spec_from_file_location('wpmm_candidate', TASK / 'model_new_ascendc.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fp(a):
    n = a.numel()
    flat = a.detach().reshape(-1)
    step = max(1, n // 4096)
    s = flat[::step][:4096].float().cpu().clone()
    return {
        'numel': n,
        'dtype': str(a.dtype),
        'sample_sum': float(s.double().sum()),
        'sample_absmax': float(s.abs().max()) if s.numel() else 0.0,
        'head': s[:256],
    }


class Proxy:
    def __init__(self, ops, sink):
        self._ops = ops
        self._sink = sink
        self._n = 0

    def __getattr__(self, name):
        fn = getattr(self._ops, name)

        def wrapped(*args, **kw):
            r = fn(*args, **kw)
            torch.npu.synchronize()
            idx = self._n
            self._n += 1
            for j, a in enumerate(args):
                if torch.is_tensor(a):
                    self._sink[f'{idx:03d}_{name}_{j}'] = fp(a)
            return r

        return wrapped


sink = {}
model = module.ModelNew()
module.OPS = Proxy(module.OPS, sink)
payload = torch.load(TASK / 'inputs' / f'case_{case:03d}.pt', weights_only=True)
x_cpu, dim, seg, qb, pd = payload
x = x_cpu.to('npu:0')
with torch.no_grad():
    y = model(x, dim, seg, qb, pd)
torch.npu.synchronize()
sink['999_output'] = fp(y)
torch.save(sink, out)
print('saved', len(sink), 'fingerprints to', out, flush=True)
```

两个 DSO 的 diff（逐字）：

```python
import torch
a=torch.load('/tmp/dbg100/opt29.pt'); b=torch.load('/tmp/dbg100/opt30.pt')
keys=sorted(set(a)|set(b))
first=None
for k in keys:
    if k not in a or k not in b:
        print('MISSING', k); continue
    ha,hb=a[k]['head'],b[k]['head']
    d=(ha.float()-hb.float()).abs().max().item() if ha.numel()==hb.numel() else float('nan')
    if d>0 or a[k]['sample_sum']!=b[k]['sample_sum']:
        print(f"{k:35s} numel={a[k]['numel']:>10} diff_head={d:.3e} sum {a[k]['sample_sum']:.6e} vs {b[k]['sample_sum']:.6e} absmax {a[k]['sample_absmax']:.4e} vs {b[k]['sample_absmax']:.4e}")
        if first is None: first=k
print('---- first differing key:', first)
```

分叉张量的列分布（逐字）：

```python
import torch
a=torch.load('/tmp/dbg100/ml_opt29.pt'); b=torch.load('/tmp/dbg100/ml_opt30.pt')
k=[x for x in a if '_meanlim_3_full' in x][0]
k4=[x for x in a if '_meanlim_4_full' in x][0]
k5=[x for x in a if '_meanlim_5_full' in x][0]
mean_a, mean_b = a[k], b[k]
hi_a, hi_b = a[k4], b[k4]
lo_a, lo_b = a[k5], b[k5]
print('mean', mean_a.shape, 'equal', torch.equal(mean_a, mean_b))
print('aMh', hi_a.shape, 'equal', torch.equal(hi_a,hi_b))
print('aMl', lo_a.shape, 'equal', torch.equal(lo_a,lo_b))
d=(hi_a.float()-hi_b.float()).abs()
print('aMh diff max', d.max().item())
m16=128
nb=d.numel()//(m16*16)
db=d.reshape(nb, m16, 16).max(dim=1).values.max(dim=1).values
nzb=torch.nonzero(db>0).flatten().tolist()
print('differing NZ block-cols:', len(nzb), 'first', nzb[:5], 'last', nzb[-5:], 'of', nb)
print('block-col -> real col range: ', nzb[0]*16 if nzb else None)
```

（大张量全量 dump 版为 `dump_intermediates.py`：同样的 Proxy，但把每个张量参数整块 `.cpu().clone()` 存档；只用于已锁定 op 的二次定位。）

## 性能影响

无（诊断脚本不进入交付路径）。

## 预防

- 任何“部分 shape 精度失败但确定性全绿”的失败，先判为确定性逻辑错，直接用指纹二分，不要先猜竞态。
- 指纹必须包含“前后段”信息（采样和/absmax），只看 `head` 会漏掉后段变化（本例 `diff_head=0` 但 `sample_sum` 不同）。
- 两个 DSO 必须在同一设备、同一进程策略下顺序跑；`msprof` 之类的并发采集会引入噪声。
- 指纹只在同一 case、同一输入、同一环境（CANN/torch 版本、环境变量）下可比。

## 验证信号

问题与验证来源：一次屏障瘦身改造后出现“48/50 精度 + 50/50 bit-exact”，用逐算子张量指纹在两个 DSO 间定位首个分叉，再对 meanlim 输出做列分布分析。

- 一次运行保存 72 个张量指纹（`saved 72 fingerprints`），两个 DSO 各一份（来源平台：310p；证据等级：tool_observed）。
- 首个分叉 key 为 `005_meanlim_4`；`mean/aMl` 相等、`aMh` 不等，`aMh diff max 1.4461`，差异 block-col 从 128（真实列 2048）起（来源平台：310p；证据等级：tool_observed）。
- 据此修复后全量 50/50 精度 PASS、50/50 bit-exact（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 有竞态时两次运行本身就不一致，指纹 diff 会把大量张量报为“分叉”，失去定位意义；先用重复前向判据分流。
- 只包 `torch.ops`；host 侧 ATen 计算（`contiguous`/`permute`/`repeat_interleave` 等）不在指纹范围内，若错误发生在 host 预处理，需要另外包 `torch` 调用。
- 张量参数被原地改写（in-place）时，指纹记录的是调用后的状态；跨调用的别名关系需自己留意。
- 未验证，推断可迁移：其他平台/代际的 torch-extension raw-launch 工程；本卡只在 310P 的 NPU 路径实测。
- 未决项：把该脚本做成通用工具（自动按 op 树生成参考/候选 diff、支持多 case 批量）尚未做。

## 坏实践

- 只看最终输出 `max_abs_error` 猜根因。
- 只看 `head` 不看采样和：本例前 256 个元素完全相同，真正的差异在 2048 列之后。
- 用全量 fp64 和对每个大张量求指纹，导致脚本本身超时/OOM。
- 在可疑 op 上继续用粗指纹，而不下钻到全量 dump + 列分布。

## 误诊

- 误诊（agent_reported）：先怀疑“去屏障导致竞态”，但确定性 50/50 bit-exact 已排除。
- 误诊（agent_reported）：第一次二分“恢复 SplitLimbs 内部屏障”时，grep 漏看了失败行，误判为已修复；指纹法避免了这种“看日志漏行”的错误。
