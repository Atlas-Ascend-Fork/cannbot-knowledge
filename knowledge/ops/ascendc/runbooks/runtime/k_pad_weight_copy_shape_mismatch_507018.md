---
type: "Runbook"
title: "k 补齐路径 c<cP 拷贝形状错触发 507018"
description: "host 把 [c,hd] 权重拷进 [cP,hd] 目标的前 c 行时漏了行窄化，设备 ViewCopy 形状不匹配，报 507018 AICPU 异常；补 narrow(0,0,c) 后通过。"
tags: [task.debugging, topic.data_movement.data_copy, topic.precision, topic.implementation]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# k 补齐路径 c<cP 拷贝形状错触发 507018

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，把 linear 切到 C-in-GM NZ GEMM 后，所有常规 case 通过，但一个 `c` 很小、需要把 K 补零到 16 的边界 case 崩溃。全量 50-case 跑到该 case 时：

```
RuntimeError: npuSynchronizeDevice:.../NPUStream.cpp:576 NPU function error:
AclrtSynchronizeDeviceWithTimeout, error code is 507018
...
E39999 ... Kernel task happen error, retCode=0x2a, [aicpu exception].
       Aicpu kernel execute failed, ..., kernelName=ViewCopy, errorCode=0x2a.
```

即设备侧 `ViewCopy`（torch 的 `copy_`）失败。用 identity 探针在小 c 形状上复现，host 侧先报：

```
RuntimeError: The expanded size of the tensor (16) must match the existing size (8)
at non-singleton dimension 0.  Target sizes: [16, 8].  Tensor sizes: [8, 8]
```

定位到权重 builder：`cP = max(16, round_up(c,16))`，当 `c < cP`（例如 c=8 → cP=16）时，`buildWp` 生成 `[cP, Kpad]` 的 padded 权重，但拷贝时没有把目标限制在前 `c` 行：

```cpp
p.narrow(1, hh * hdP, hd).copy_(w16.narrow(1, hh * hd, hd));
// 目标 p.narrow(1,...) 仍是 [cP, hd]，源是 [c, hd] → 行数 16 vs 8
```

于是 `copy_` 的形状是 `[16, hd] ← [8, hd]`，设备 ViewCopy 触发 AICPU 异常。把目标先 `narrow(0, 0, c)` 后，形状一致，case 通过（`matched=1.0000 maxabs=0.000e+00`）。

## 适用场景

- 工程形态：kernel 直调 + host 侧权重预处理（把原权重拷进 padded 张量）。
- API 路径：`at::Tensor::narrow` + `copy_`；设备侧 ViewCopy；C-in-GM NZ GEMM 的 K 补齐路径。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（所有在 host 上构造 padded 权重/张量并 `copy_` 的算子；凡是 `padded` 尺寸大于源尺寸的场景）。
- 路线优先级：`recommended_fastpath`（一行 `narrow(0,0,c)` 即可修复，无性能代价）。
- 明确不适用/未验证：非 310P 平台同样会报 shape 错，但错误码可能不同；未验证。

## 根因

`copy_` 要求源与目标的形状逐维可广播/相等；`p.narrow(1, ...)` 只裁了列（head 块），没有裁行。当 `cP > c` 时目标的第 0 维仍是 `cP`，与源的 `c` 不等。设备侧把这次 `copy_` 编译成 AICPU 的 `ViewCopy` kernel，形状不匹配时以 `retCode=0x2a` 失败，并通过 `npuSynchronizeDevice` 以 507018 冒泡出来。表现为“kernel 精度问题”的错误码，但实际是 host 张量形状 bug。

## 解决配方

Before（c < cP 时目标未裁行）：

```cpp
auto buildWp = [&](int64_t Kpad) {
    at::Tensor p = at::zeros({cP, Kpad}, x.options().dtype(at::kHalf));
    at::Tensor w16 = wp.to(at::kHalf);
    for (int64_t hh = 0; hh < heads; ++hh) {
        p.narrow(1, hh * hdP, hd).copy_(w16.narrow(1, hh * hd, hd));
    }
    return p;
};
```

After（先把目标限制到前 c 行）：

```cpp
auto buildWp = [&](int64_t Kpad) {
    at::Tensor p = at::zeros({cP, Kpad}, x.options().dtype(at::kHalf));
    at::Tensor w16 = wp.to(at::kHalf);
    for (int64_t hh = 0; hh < heads; ++hh) {
        p.narrow(0, 0, c).narrow(1, hh * hdP, hd).copy_(w16.narrow(1, hh * hd, hd));
    }
    return p;
};
```

同一族的另外两个 builder 已经正确裁了行（`buildWv` 用 `p.narrow(0, hh*hdP, hd)`，`buildWa` 用 `p.narrow(0, 0, heads*k2*k2)`），只有 `buildWp` 的列方向拷贝漏了。

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），device 5。
- 文件：`op_host/outlook_attention.cpp` 的 `buildWp`；调用链 `cached_weight_nz` → `launch_pack_rows`。
- 相关约束：NZ pack 要求 K 是 16 的倍数，`c < 16` 时 `cP=16`，padded 权重比原权重多行/多列。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上 A6 的 K 补齐边界 case：修前崩溃、修后单 case 与全量均通过。

- 修前崩溃日志：`507018`、`aicpu exception`、`kernelName=ViewCopy`、`retCode=0x2a`（来源平台：310p；证据等级：tool_observed）。
- 修前 host 侧 shape 报错：`The expanded size of the tensor (16) must match the existing size (8) at non-singleton dimension 0`（来源平台：310p；证据等级：tool_observed）。
- 修后该 case：`case 45 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0`，与另一个原失败 case 一起 `SUMMARY 2/2 PASS`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 上验证；错误码在不同平台/版本可能不同，但 shape 不匹配的根因一致。
- 该修复只覆盖 `buildWp` 的行窄化；若未来新增其它 padded 权重 builder，需要同样检查“目标是否比源大”。
- 未决项：无（该 bug 已闭环）。相关但独立的 K 16 对齐要求（`Kpad`、零填充）不在本卡范围。

## 坏实践

- 只按“kernel 跑飞/精度坏”排查 507018；该错误码也可能来自 host 的 `copy_`（ViewCopy）形状不匹配。
- 在 padded 张量上 `copy_` 时只 `narrow` 需要写入的列，忘记把多出来的行也裁掉。
- 用 `at::zeros` 造 padded 张量后假定“多出来的行/列反正不用”；`copy_` 的形状检查会先失败。
