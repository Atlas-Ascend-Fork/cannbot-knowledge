---
type: Runbook
title: CAST_RINT 保留 bf16 次正规；设备侧回读计数路径丢次正规（未隔离）
description: fp32→bf16 CAST_RINT 的次正规输出与 fp64 golden 逐位一致；精度报告里 out_nonzero=0 来自设备侧
  回读计数路径（bf16→fp32 cast / `!=0` 比较 / `sum` 归约中具体步骤未隔离），不是计算路径的 FTZ。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-23T06:12:54Z'
platforms:
- 310b
---

# CAST_RINT 保留 bf16 次正规；设备侧回读计数路径丢次正规（未隔离）

## 现象

`19_FusedResidualRmsNormBackward` 的 310B 迁移精度套件按路线要求加了 T6 次正规补充用例（`subnormal-tiny/tinyhalf/deep/bf16-g/mixed`）。kernel 在 phase 2 唯一一处降精度是 `Cast(ol, gf[off], RoundMode::CAST_RINT, cur)`（fp32→输出 dtype），而路线 errata 扫描把 `CAST_RINT` 列为"cast 垃圾"高危族，所以这部分本来就是重点怀疑对象。

结果出现一个自相矛盾的记录：两个深度次正规用例的精度是**逐位正确**，但辅助的次正规统计却报输出全零：

```text
subnormal-tinyhalf {'g_nonzero': 512, 'n_nonzero_finite': 512, 'out_nonzero': 0} gxm 1.0 gxmax 0.0
subnormal-deep     {'g_nonzero': 512, 'n_nonzero_finite': 512, 'out_nonzero': 0} gxm 1.0 gxmax 0.0
subnormal-tiny     {'g_nonzero': 512, 'n_nonzero_finite': 512, 'out_nonzero': 512} gxm 1.0 gxmax 0.0
```

即 `gx_max_abs = 0.000e+00`（与 fp64 golden 逐位相等）同时 `out_nonzero = 0`。该统计在测试代码里是这么算的：

```python
            "out_nonzero": int((o1.float() != 0).sum()),
```

`o1` 是设备上的 bf16 输出张量，`.float()` 是**设备侧**的 bf16→fp32 转换。

## 适用场景

- 工程形态：任意在 310B 上做 bf16 输出的 AscendC 算子精度验收（本 trace 为 torch-extension raw-launch）。
- API 路径：`Cast(dst, src, RoundMode::CAST_RINT, count)`（fp32→bf16）+ 设备侧 `Tensor.float()` 回读。
- 已验证平台：310B（Ascend310B1 / dav-m300 / DAV_3002），CANN 8.5.1。
- 粒度：精度判据与测量路径（不是 kernel 计算路径）。
- 路线优先级：`banned` = 因为一次 `out_nonzero=0` 就给 CAST_RINT 加 Compare/Select 或次正规补偿；正确的处置是换测量路径（主机副本计数）。
- 不适用：NaN/±Inf 输入（本 trace 完全没喂过，饱和行为未验证）；fp16 输出路径（本 trace fp16 只作为输入入口）。

## 根因

CAST_RINT 并没有冲掉次正规——它的 bf16 次正规输出与 fp64 golden 逐位相等；报告里的 0 来自辅助指标在设备侧回读计数路径上丢掉次正规（具体步骤未隔离，见下）。

推导：同一批用例的 `gx_max_abs = 0.000e+00` 表示测试把输出搬到主机后与 golden 比较是**逐位相等**的，所以张量里的值非零；而统计非零数的表达式 `(o1.float() != 0)` 在**设备侧**执行并记录最终结果 0（即使 `.float()` 转换后值仍非零，只要比较或归约阶段判零，最终计数也会是 0）。按 golden 链复算，tinyhalf 样本约为 5.877e-39（低于 fp32 最小正规数 1.175e-38、落在 fp32 次正规区间；bf16 次正规下界约 9.18e-41），主机侧得到 512 个非零 gx。本机 CPU torch 复核：fp32 的 5.877e-39（fp32 次正规）转 bf16 后**仍非零**，double→bf16 也非零。因此"kernel 输出为 0"与"与 golden 逐位相等"无法同时成立，现有证据只能定位到设备侧回读计数路径，未单独验证转换、比较和归约各步的结果（具体是 cast、`!=0` 比较还是 `sum` 归约丢次正规未隔离，见失效边界）。

这与 [subnormal/FTZ 卡](subnormal_no_ftz_div_muls_cast_310b.md) 不矛盾：那张卡说的是 kernel 计算路径（fp32 Div/Muls 与 fp32→bf16 `CAST_RINT`）无 FTZ、保留次正规；本卡说的是设备侧 bf16→**fp32 回读**计数时丢次正规，是不同方向/不同路径的转换。

## 解决配方

修改前（`test_precision.py`，`run_case` 内的次正规统计）：

```python
        rec["subnormal"] = {
            "out_nonzero": int((o1.float() != 0).sum()),
```

处置（本 trace 只完成诊断、**未改这一行**；下面是按根因应改成的形式，先在主机副本上计数）：

```python
        rec["subnormal"] = {
            "out_nonzero": int((o1.cpu().float() != 0).sum()),
```

同时保留 `gx_max_abs = 0` 这一条作为主判据：次正规是否正确，由"与 fp64 golden 的逐元素差"回答，而不是由设备侧的非零计数回答。反之，如果要在 kernel 里加 Compare/Select 纠正 CAST_RINT，也必须先有"大主机副本比较出现差"的证据——本 trace 没有。

## 设计决策

- 不引入 Compare/Select 或次正规补偿：本算子的输出域由参考链决定，加纠正会改变 bit 图样、增加向量工作量，而且没有证据显示有损失。
- 次正规行为一律在主机副本上度量：设备侧 cast 不保证保留次正规，用它做"是否 FTZ"的证据会把测量误差当成计算误差。
- 保留 T6 用例（tiny / tinyhalf / deep / bf16 grad_output / mixed）作为回归：本 trace 的 `gx_max_abs` 全 0，说明 fp32 计算路径与 CAST_RINT 输出都没有裁剪。

## 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）；CANN 8.5.1；PyTorch + torch_npu。
- 测试执行：`pytest test_precision.py`，在设备锁内一次性跑完；次正规统计写入 `*_precision_report.{md,json}`。
- 复核探针：主机 CPU torch（与设备同仓库版本的 PyTorch 前端）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

1. 深度次正规用例：`gx_matched = 1.0`、`gx_max_abs = 0.000e+00`，同时 `out_nonzero = 0`（来源平台：310b；证据等级：tool_observed）。
2. 主机 CPU torch：fp32 次正规 5.877e-39 → bf16 仍非零；double→bf16 同样非零；按同一 golden 链复算 tinyhalf 得 512 个非零 gx（来源平台：主机 CPU torch，非 310b 设备；证据等级：tool_observed）。
3. 全量 66/66 PASS，其中 subnormal 类 5/5 通过（来源平台：310b；证据等级：tool_observed）。
4. 大幅值边界用例 `large-amp` 的 `gx_max_abs = 0.000e+00`、`gx_matched = 1.0`：本算子输入域内 CAST_RINT 没有出现饱和（来源平台：310b；证据等级：tool_observed）。

## 失效边界

- 没有喂过 NaN / ±Inf，CAST_RINT 的饱和行为（NaN→0、+Inf→max）在本 trace **未验证**；本卡不能读成"CAST_RINT 不会饱和"。
- 只覆盖 bf16 输出；fp16 只作为输入 dtype 入口被测。
- 设备上是哪一步（bf16→fp32 cast、`!=0` 比较、还是 `sum` 归约）丢掉次正规没有隔离——没有做设备侧逐 op 探针，结论来自"主机副本与 golden 逐位相等"这一条。
- 未决项：复现并追踪根因到机制层——直接跑一个设备侧 bf16 次正规回读探针（读回原值到主机打印），钉死是哪一步转换冲零。
- 与其它迁移上下文的关系：同批次的其它算子曾报 CAST_RINT 饱和；本卡只声明"本算子域内无饱和、无 FTZ"，不外推到其它输入域。

## 坏实践

- 用输出张量在设备上的 cast 结果做精度套件的辅助统计（`out_nonzero` 这类指标）。
- 看到 `CAST_RINT` + 次正规 0 计数就先下"FTZ"结论，而没有用同一元素的 `gx_max_abs` 交叉验证（`gx_max_abs=0` 与"输出为 0"在数值上不可能同时成立）。

## 误诊

- 连续几步的假设都是"CAST_RINT 把次正规冲成 0"（更早还怀疑过 `.npu()` 搬运算 FTZ 了输入），两者都与 `gx_max_abs=0` 冲突；直到用主机 CPU torch 复算 golden 得到 512 个非零、并注意到统计表达式跑在设备上，才把结论翻过来。

