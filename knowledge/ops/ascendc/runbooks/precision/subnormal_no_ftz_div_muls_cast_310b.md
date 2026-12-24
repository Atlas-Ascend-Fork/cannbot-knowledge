---
type: Runbook
title: 310B subnormal 实测：Div/Muls 路径无 FTZ
description: 在 dav-m300 上用 fp32/fp16/bf16 subnormal 输入跑 Cast/Sub/Muls/Div 路径，输出保持非零，未观察到
  flush-to-zero；subnormal 不是 CAST_RINT errata 的一部分。
tags:
- task.testing
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# 310B subnormal 实测：Div/Muls 路径无 FTZ

## 现象

AdaIN2DBackward 的 kernel 使用 `1/std`（向量 `Div`）与 `Muls`/`Mul`，输入可能含 subnormal。按 Part C 要求补了 subnormal 用例（`test_subnormal`）：

- fp32：`tiny`（1.1754944e-38）、`tiny/2`、`tiny*1e-3`、负数、0、±1、0.5 混排；两组 std（1.0 与 `tiny/2`）。
- fp16：`tiny`、`tiny/2`、最小 subnormal `5.9604645e-8`、负数、0、±1。
- bf16：`1.1754944e-38`、`5.877472e-39`、±1、0.5、0.25。

device 结果全部通过，且输出非零：

```
| 77 | sub_fp32_std1.00e+00 | [2,4,8,8] | float32  | ratio 1.000000 / max_abs 0      / lim 0.01 | True |
| 78 | sub_fp32_std5.88e-39 | [2,4,8,8] | float32  | ratio 1.000000 / max_abs 0      / lim 0.01 | True |
| 79 | sub_fp16              | [2,4,8,8] | float16  | ratio 1.000000 / max_abs 5.72e-06 / lim 0.1 | True |
| 80 | sub_bf16              | [2,4,8,8] | bfloat16 | ratio 1.000000 / max_abs 0.000244 / lim 1   | True |
```

`test_subnormal` 在 pytest 中单独 PASSED。

## 适用场景

- 工程形态：AscendC kernel 的 Part C subnormal 实证（迁移路线要求对使用 Div/Reciprocal/Sqrt/Rsqrt/Exp/Ln 的算子必做）。
- API 路径：`Cast(CAST_NONE)` 升 fp32、`Sub`/`Adds`、`Muls`/`Mul`、向量 `Div`。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1。
- 粒度：逐元素；两组标量 std（正常与 subnormal）。
- 路线优先级：recommended_fastpath（作为平台事实记录，不做预防性 FTZ 适配）。
- 不适用：使用本卡未覆盖的 API（Exp/Ln/Sqrt/Rsqrt/Reciprocal）的算子——那些需各自实测，不得外推。

## 根因

在本算子使用的 `Cast/Sub/Muls/Mul/Div` 路径上，dav_m300 不把 subnormal 输入/中间量 flush 成 0：fp16 最小 subnormal 与 fp32 tiny/2 都能产生非零输出。

机制：若硬件 FTZ，subnormal 输入在进入向量单元时会被清 0，经过 `x - mean`、`g*xc`、`1/std` 后输出应恒为 0 或与 golden 的 NaN/Inf 结构分叉；实测输出与 fp32 golden 的相对误差在容差内且非零，说明该路径保留 subnormal（至少不做输入侧 flush）。这不代表所有指令/所有 310B 子型号都不 FTZ。

## 解决配方

实现（precision 测试函数，函数级）：

```python
def test_subnormal():
    f32 = torch.finfo(torch.float32); f16 = torch.finfo(torch.float16)
    tiny32, tiny16 = f32.tiny, f16.tiny
    vals32 = [0.0, tiny32, tiny32 / 2, tiny32 * 1e-3, -tiny32 / 2, 1.0, -1.0, 0.5]
    shp = (2, 4, 8, 8); n = 2 * 4 * 8 * 8
    go = torch.tensor((vals32 * (n // len(vals32) + 1))[:n], dtype=torch.float32).reshape(shp)
    x  = torch.tensor((vals32[::-1] * (n // len(vals32) + 1))[:n],
                      dtype=torch.float32).reshape(shp)
    w = torch.ones(4); mean = torch.zeros(2, 4, 1, 1)
    for stdv in (1.0, tiny32 / 2):
        std = torch.full((2, 4, 1, 1), stdv, dtype=torch.float32)
        assert run_case(f"sub_fp32_std{stdv:.2e}", go, x, w, mean, std)

    v16 = [0.0, tiny16, tiny16 / 2, 5.9604645e-8, -tiny16 / 2, 1.0, -1.0, 0.0]
    n16 = 2 * 4 * 8 * 8
    go16 = torch.tensor((v16 * (n16 // len(v16) + 1))[:n16],
                        dtype=torch.float16).reshape(shp)
    assert run_case("sub_fp16", go16, go16.clone(),
                    torch.ones(4, dtype=torch.float16),
                    torch.zeros(2, 4, 1, 1, dtype=torch.float16),
                    torch.ones(2, 4, 1, 1, dtype=torch.float16))

    vb = [0.0, 1.1754944e-38, 5.877472e-39, 1.0, -1.0, 0.5, 0.0, 0.25]
    gob = torch.tensor((vb * (n16 // len(vb) + 1))[:n16],
                       dtype=torch.bfloat16).reshape(shp)
    assert run_case("sub_bf16", gob, gob.clone(),
                    torch.ones(4, dtype=torch.bfloat16),
                    torch.zeros(2, 4, 1, 1, dtype=torch.bfloat16),
                    torch.ones(2, 4, 1, 1, dtype=torch.bfloat16))
```

## 设计决策

- 不做预防性 FTZ 适配：路线要求「不预设立场」，先用实测决定；本 trace 实测无 FTZ，因此 kernel 不需要额外的 subnormal 保护。
- 混合正常/极小 subnormal，而不是全 subnormal 平面：同时验证「subnormal 元素不被清零」与「正常元素不受影响」。
- 使用两组 std（1.0 与 tiny/2），覆盖「除法标量正常」与「除法标量本身 subnormal」两种路径。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）+ CANN 8.5.1。
- 形态：device pytest（raw-launch .so），golden 为 CPU fp32 参考链。
- 参考真源：迁移路线 stage 4 Part C（subnormal 条件性必测）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- `sub_fp32_std1.00e+00`：ratio 1.000000，max_abs 0。来源平台：310b；证据等级：tool_observed。
- `sub_fp32_std5.88e-39`（std 本身为 subnormal）：ratio 1.000000，max_abs 0。来源平台：310b；证据等级：tool_observed。
- `sub_fp16`：ratio 1.000000，max_abs 5.72e-06（非零输出）。来源平台：310b；证据等级：tool_observed。
- `sub_bf16`：ratio 1.000000，max_abs 0.000244（非零输出）。来源平台：310b；证据等级：tool_observed。
- pytest `test_subnormal` PASSED（最终 4 项测试全过的一部分）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：只覆盖 `Cast/Sub/Muls/Mul/Div`；`Exp/Ln/Sqrt/Rsqrt/Reciprocal` 是否 FTZ 未测，不得外推。
- 「无 FTZ」是对本算子输入域与这些 API 的实测结论，不是 310B 平台的通用保证；不同 CANN 版本/子型号需重测。
- fp32 `tiny*1e-3` 已接近下溢到 0 的边界，若再小会被舍入为 0（这是表示粒度，不是 FTZ）；用例已按路线建议避免 `tiny/1e10` 这类必然下溢的取值。
- 未验证 subnormal 在 `ReduceSum` 大树归约中的累积行为。

## 坏实践

- 未实测就假设 310B 一定 FTZ，给 kernel 加无谓的 subnormal 保护（改变数值行为、增加分支）。
- 用「全 subnormal 平面 + 极小 std」构造测试：大量元素必然下溢为 0，失败无法区分 FTZ 与表示粒度。

## 误诊

- 若 subnormal 用例输出全 0，先查 GM↔UB 搬运路径是否丢数据（DataCopyPad 长度/对齐），再按 T6 流程判定 FTZ；本 trace 的搬运路径已由非对齐用例独立验证。

