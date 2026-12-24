---
type: Runbook
title: ERR01002：设备侧 .double() golden 静默降 fp32
description: 310B 不支持 fp64，设备张量上的 .double() 被静默替换为 fp32 且仍在设备上，导致 build 期 golden 既不是
  fp64 也不是主机参考，reduction 抛 ERR01002 / device 不匹配。
tags:
- task.debugging
- topic.precision
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# ERR01002：设备侧 .double() golden 静默降 fp32

## 现象

`19_FusedResidualRmsNormBackward` 的 310B 迁移工程里，`build_and_install.sh` 的 stage-3 段在编译安装之后做一次"设备触碰验证"：加载 `dist/libfrrb_npu.so`、真跑一次 `torch.ops.npu.fused_residual_rmsnorm_backward_m300`、再用输入张量算一份 fp64 golden 比较。输入张量已经 `.npu()`，而 golden 是直接对它们调 `.double()`：

```python
g64=g.double(); n64=n.double(); w64=w.double(); r64=r.double()
gn=g64*w64
m=(gn*n64).mean(-1,keepdim=True)
gx=(r64*(gn-m*n64)).to(torch.bfloat16)
gw_ref=(g64*n64).sum((0,1)).float()
```

`build_stage3.log` 的结果是：编译与安装本身全部成功（`Built target frrb_kernels`、`Installing: .../dist/./libfrrb_npu.so`），随后 verify 段打印

```text
[W1210 17:52:47.233479035 compiler_depend.ts:164] Warning: Device do not support double dtype now, dtype cast replace with float. (function operator())
...Traceback (most recent call last):
  File "<string>", line 19, in <module>
RuntimeError: Expected all tensors to be on the same device. Expected NPU tensor, please check whether the input tensor device is correct.
[ERROR] 2026-12-10-17:53:11 (PID:197501, Device:0, RankID:-1) ERR01002 OPS invalid type
```

即 GATE-3 的 verify 失败、但 BUILD/INSTALL 通过——容易误判成 kernel 或 binding 的问题。

## 适用场景

- 工程形态：任意在 310B 设备上用 Python + torch_npu 现算参考值的 verify / pytest / 冒烟脚本（raw-launch 或 aclnn 皆同）。
- API 路径：`torch.Tensor.double()` / `torch.float64` dtype 在 NPU 张量上的行为。
- 已验证平台：310B（Ascend310B1 / dav-m300 / DAV_3002），CANN 8.5.1，PyTorch + torch_npu。
- 粒度：验证脚本（非 kernel 代码）。
- 路线优先级：`recommended_fastpath` = golden 一律在 CPU 副本上算（`.cpu().double()` 或直接在 CPU 侧构造输入副本）；`banned` = 把 `.double()` 直接作用在设备张量上求"高精度参考"。
- 不适用：主机侧（CPU）张量上的 fp64；或本来就用 fp32 golden 且明确接受 fp32 参考精度的场景。

## 根因

310B 的运行时不支持 fp64，作用在设备张量上的 `.double()` 被静默替换为 fp32 且张量继续留在设备上，于是这份"fp64 golden"既没有双精度、也不在主机侧，后续的设备侧 reduction 直接报 `ERR01002 OPS invalid type` / 设备不匹配。

机制：torch_npu 在 `compiler_depend.ts` 里对 double 做 fallback —— 只发出 "Device do not support double dtype now, dtype cast replace with float" 警告，把 cast 降成 fp32，请求本身不失败。因此脚本里 `g64/n64/w64/r64` 是**设备上的 fp32**，`.mean(-1, keepdim=True)`、`(g64*n64).sum(...)` 这些"在 fp64 上做才安全"的归约仍在设备上执行，类型不合法/设备不一致会在后续归约处失败（日志只给到行号与类型报错，具体是哪一步——`.double()` 的 cast、`mean`、还是 `sum`——未插桩确认，见失效边界）。正确做法是把要做高精度参考的张量先搬回主机再升精度。

## 解决配方

修改前（`build_and_install.sh` verify 段）：

```python
g64=g.double(); n64=n.double(); w64=w.double(); r64=r.double()
gn=g64*w64
m=(gn*n64).mean(-1,keepdim=True)
gx=(r64*(gn-m*n64)).to(torch.bfloat16)
gw_ref=(g64*n64).sum((0,1)).float()
```

修改后：

```python
g64=g.cpu().double(); n64=n.cpu().double(); w64=w.cpu().double(); r64=r.cpu().double()
gn=g64*w64
m=(gn*n64).mean(-1,keepdim=True)
gx=(r64*(gn-m*n64)).to(torch.bfloat16)
gw_ref=(g64*n64).sum((0,1)).float()
```

配方（函数级）：把参考链的输入先 `.cpu()` 再升精度；设备只负责产出实际结果，比较也在主机侧做。若 verify 片段用 `python -c` 内联，注意 `PYTHONPATH` 必须追加而不是替换、且不要用 `python -I`（本工程脚本注释里已写明这两条）。

## 设计决策

- 参考值留在主机：既拿到真正的 fp64，又让参考链完全独立于被测 kernel 的运行环境（设备 dtype fallback、FTZ 等都影响不到它）。
- 不在设备上模拟 fp64（例如拆成 hi/lo 两个 fp32 做补偿求和）：对一次 elementwise verify 而言代价与复杂度都不值得。
- verify 保持"小 case 快速元素级"而不是全量 pytest：GATE-3 只需要证明 load/register/launch 与基本数值正确，全量精度另走 stage-4 会话。

## 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）；CANN 8.5.1；torch_npu（PyTorch 前端）。
- 运行方式：`ssh` 到设备机，`flock` 持设备锁后跑 `build_and_install.sh`，日志落 `build_stage3.log`。
- 相关文件：`build_and_install.sh`、`torch_binding.cpp`、`kernel/fused_residual_rmsnorm_backward_kernel.{h,cpp}`。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

1. 修复前：`build_stage3.log` 出现 `Device do not support double dtype now, dtype cast replace with float` + `RuntimeError: Expected all tensors to be on the same device` + `ERR01002 OPS invalid type`（来源平台：310b；证据等级：tool_observed）。
2. 修复后同一 `build_and_install.sh` 跑完 verify 段：`LOAD_AND_REGISTER_PASS max_abs=0.000e+00/0.000e+00/1.907e-06`、`EXIT=0`（来源平台：310b；证据等级：tool_observed）。
3. 后续合并设备会话里同样的 load/register 检查再次通过，并 `PREVALIDATE_PASS`（4 个 shape 的 `gx_max_abs` 全 0 或半个 bf16 ULP）（来源平台：310b；证据等级：tool_observed）。
4. 全量精度最终 66/66 PASS，含 fp16 入口与次正规补充用例（来源平台：310b；证据等级：tool_observed）。

## 失效边界

- 具体是哪一个设备算子抛出 `ERR01002` 没有插桩确认（日志只给到行号与类型报错），"所有 golden 都降到 fp32 且在设备上"这一层是由那条 warning 文本直接支撑的。
- 首次失败后重建时，原 verify 的持锁进程被后台 wrapper 终止，因此"改完立刻重跑同一段并转绿"是在后续那次完整 build 里才拿到的。
- 该结论只覆盖 310B 设备张量；主机张量的 fp64 不受影响。
- 未决项：如需，用逐 op 的 torch_npu 错误开关复现一次，确认是哪一步（`.double()` 的 cast、`mean`、还是 `sum`）先失败。

## 坏实践

- 对设备张量 `.double()` 求"高精度参考"，并把同时出现的 "Device do not support double dtype" 警告当成 "not fatal" 放过。
- 在 `python -c` 内联脚本里让参考链与实测张量共享同一个设备作用域，结果错误信息指向比较行而不是真正的源头行。

## 误诊

- 第一轮读日志按 "Expected all tensors to be on the same device" 去查比较表达式（`o1.cpu()` 与 `gx` 的设备），而真正的原因在更上面几行的 `.double()`：它没有把张量搬到主机，只是把 dtype 降成了 fp32。

