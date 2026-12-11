---
type: "Runbook"
title: at::zeros 只给 kHalf 落 CPU 致 507015
description: 仅用 dtype 选项构造的半精度 pad 张量默认在 CPU，指针传给 NPU kernel 后 aicore exception；改用输入张量的 device options。
tags: [task.debugging, topic.compilation, topic.memory, topic.precision]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# at::zeros 只给 kHalf 落 CPU 致 507015

## 现象

在整改 `57_ParallelPolarizedSelfAttention` 的 LayerNorm 前置 GEMM 时，需要把 `chz`（fp32，形状 `[b, c2P]`）补零成 `[128, c2P]` 再送进 half 输入的 MatmulImpl。host 原来写：

```cpp
at::Tensor chzP = at::zeros({m16, c2P}, kF32);
chzP.narrow(0, 0, b).copy_(chz);
```

因为 GEMM 的 A 操作数必须是 fp16，于是改成：

```cpp
at::Tensor chzP = at::zeros({m16, c2P}, at::kHalf);   // GEMM A operand must be fp16
chzP.narrow(0, 0, b).copy_(chz.to(at::kHalf));
```

重新构建后运行 LayerNorm 调试脚本，device 直接报：

```text
Message info[0]:RTS_HWTS: Aicore exception, slot_id=18, stream_id=29
  Other info[0]:time=2026-11-26-12:26:47.112.433, function=process_hwts_error_exception, line=646, error code=0x26
[W1126 12:26:48.238502580 NPUStream.cpp:596] Warning: NPU warning, error code is 507015[Error]:
[Error]: The aicore execution is abnormal.
EE9999: Inner Error!
rtDeviceSynchronizeWithTimeout execution failed, reason=aicore exception
[FUNC:FuncErrorReason][FILE:error_message_manage.cc][LINE:65]
wait for compute device to finish failed, runtime result = 507015
```

改成 128 行、16 对齐、甚至改成 `at::zeros({m16, c2P}, xnH.options())` 都没有解决，直到把 device 选项带上才恢复。

## 适用场景

- 工程形态：kernel 直调，host 侧用 `at::zeros/at::empty` 构造喂给 AscendC kernel 的 pad/scratch 张量。
- API 路径：`at::zeros(shape, at::TensorOptions)` / `EXEC_KERNEL_CMD` / MatmulImpl 的 GM 操作数。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9。
- 适用粒度：operator_family（所有 host 侧构造 kernel 输入张量的直调算子）。
- 路线优先级：recommended_fastpath。
- 明确不适用/未验证场景：使用 `at::zeros_like(ref)`、`ref.options()` 或已在 device 上的张量派生时不会踩；其他 CANN 版本未验证。

## 根因

`at::zeros({m16, c2P}, at::kHalf)` 的第二个参数是 `at::TensorOptions`，这里只设置了 dtype，没有设置 device。PyTorch 的默认 device 是 CPU，所以该张量分配在主机内存；`chzP.data_ptr()` 返回的是 CPU 地址。这个指针被 `EXEC_KERNEL_CMD` 原样传给 NPU kernel，kernel 按 `__gm__ half*` 解引用 CPU 地址，触发 aicore exception（运行时的 507015 / 0x26 是设备异常的统一上报，不是“tiling 越界”之类的业务错误）。

关键区别：
- `at::zeros({...}, xnH.options())`：`xnH` 是已经在 NPU 上的 half 张量，`options()` 同时带 device 和 dtype，分配在 NPU。
- `at::zeros({...}, at::kHalf)`：只带 dtype，分配在 CPU。
- `at::zeros_like(device_tensor)`：跟随输入 device，安全。

## 解决配方

before（CPU 分配，kernel 崩）：

```cpp
at::Tensor chzP = at::zeros({m16, c2P}, at::kHalf);   // GEMM A operand must be fp16
chzP.narrow(0, 0, b).copy_(chz.to(at::kHalf));
```

after（NPU 分配，运行正常）：

```cpp
at::Tensor chzP = at::zeros({m16, c2P}, xnH.options());   // GEMM A operand must be fp16
chzP.narrow(0, 0, b).copy_(chz.to(at::kHalf));
```

其中 `xnH` 是同一次 forward 里已经在 NPU 上的 half 张量；也可以显式写 `at::TensorOptions().dtype(at::kHalf).device(x.device())`。

## 设计决策

- 选择复用已有 device 张量的 `options()`，而不是手写 `at::TensorOptions().device(...)`：少一个 device 来源，避免 `x` 与 `xnH` 的 device 不一致时再次出错。
- 没有改 kernel 侧做 CPU 指针校验：host 侧的张量分配约定应该在 host 统一保证；kernel 加校验会增加每个 kernel 的分支和复杂度。

## 预防

- 所有 host 侧新建的、要传给 kernel 的张量，一律用 `ref.options()` / `zeros_like(ref)` / 显式带 device 的 options；禁止只写 dtype。
- 看到 aicore exception 507015 且 kernel 参数里有新加的 pad/scratch 张量，先检查该张量的 `device()` 是否为 `cpu`。
- 在 host 入口加一条 `TORCH_CHECK(t.is_cuda() || t.device().type() == c10::DeviceType::PrivateUse1)` 之类的断言，成本低。

## 验证信号

来源：整改会话中对 `57_ParallelPolarizedSelfAttention` 的 LayerNorm 前置 GEMM 调试；同一 case 2（`x=(6,32,61,101)`）的 stage 对拍。

- 修复后 `preLN maxdiff` 从 16056（garbage）降到 0.00194，`chw maxdiff` 0.00179，`chw` 行 0 的前 4 个值与 golden 一致（`0.86328125/0.4228515625/0.3017578125/0.939453125` vs `0.8627077937/0.4229356945/0.3015052378/0.9403721094`），不再出现 NaN（来源平台：310p；证据等级：tool_observed）。
- 同一轮修复后设备不再报 507015，脚本正常完成（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 如果 host 构造的是纯元数据张量（shape/view/stride），不会进入 kernel 解引用，不触发本问题。
- 若 kernel 通过 `aclrtMemcpy` 显式把 host 数据拷到 device，则 CPU 张量是合法的中间态；本卡的结论只针对“把 data_ptr 直接传给 kernel”的路径。
- 未验证其他 CANN 版本对 CPU 指针传入 kernel 的具体报错形态。

## 坏实践

- `at::zeros({...}, at::kHalf)`、`at::empty({...}, at::kFloat)` 只给 dtype。
- 看到 507015 就去调 blockDim/tiling/UB 大小，而忽略新加张量的 device。

## 误诊

- 误判为“小 M GEMM 的 tiling 非法”：确实一度把 `m16` 从 16 改成 128、又改回，仍崩；真正原因是张量在 CPU。
- 误判为 `.to(at::kHalf)` 这个 ATen 转换本身触发 aicore 异常；实际转换在 NPU 上执行是正常的，问题是分配出来的 pad 张量在 CPU。
