---
type: "Runbook"
title: EXEC_KERNEL_CMD 参数须为具名左值
description: EXEC_KERNEL_CMD 的 blockdim 直接进 lambda 捕获、可变参数按左值引用转发；传 core_num() 或 static_cast 临时值会编译失败。
tags: [task.migration, task.debugging, topic.compilation, topic.implementation.kernel_launch]
status: stable
sources: []
created_at: '2026-12-07T02:18:50Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: [310p]
---
# EXEC_KERNEL_CMD 参数须为具名左值
## 现象

在给 DAModule 编写 AscendC torch 扩展的 host 侧（`op_host/damodule.cpp`）并准备编译 `dm_ext` 时，`make` 以退出码 2 失败，报错同时出现三类：

```
174:.../46_DAModule/op_host/damodule.cpp:59:21: error: cannot bind non-const lvalue reference of type ‘float&’ to an rvalue of type ‘float’
183:.../46_DAModule/op_host/damodule.cpp:58:53: error: empty initializer for lambda init-capture
190:.../46_DAModule/utils/torch_kernel_helper.h:77:17: error: ‘converted_params’ is not captured
```

出错调用把 softmax 的 scale 以 `static_cast<float>(scale)` 内联传入，并把 `core_num()` 直接作为 blockdim：

```cpp
EXEC_KERNEL_CMD(dm_scaled_softmax_f32, core_num(), sP, oP, rows, rowLen,
                static_cast<float>(scale));
```

把 scale 落成局部变量后重新 `make`，`core_num()` 这一处仍报 `empty initializer for lambda init-capture`。随后给 DoubleAttention 写 host 时同一宏再次失败：`EXEC_KERNEL_CMD(da_dual_softmax_f16, cores, biP, viP, boP, voP, b * cn, N)` 报

```
cannot bind non-const lvalue reference of type ‘long int&’ to an rvalue of type ‘long int’
```

两处都是 AscendC torch 扩展工程的 host 编译期问题，与 kernel 代码无关。

同根因的第二个触发面（batch3 合并，另一条 310P 轨迹）：给 `50_HaloAttention` 写 MatmulImpl 探针 `probes/mm_probe` 时，host 把 blockDim 直接写成字面量：

```cpp
void *tP = tiling.data_ptr();
EXEC_KERNEL_CMD(mm_probe, 1, aP, bP, cP, tP, M, N, K, transB);
```

编译（`make -j32`，CANN 9.0.0 的 ascendc_library）报：

```text
/home/<user>/ported_ops/310P/L4/50_HaloAttention/probes/mm_probe/op_host/mm_probe.cpp: In lambda function:
/home/<user>/ported_ops/310P/L4/50_HaloAttention/probes/mm_probe/utils/torch_kernel_helper.h:71:46:
  error: expected '{' before ',' token
   71 |         auto acl_call = [acl_stream, blockdim, converted_params]() -> int {
```

同一坑在 `probes/sm_probe` 再次出现：`expected identifier before numeric constant`、`expected ']' before ',' token`、`expected '{' before ',' token`。

## 适用场景

- 工程形态：AscendC torch 扩展工程（host 侧用 `EXEC_KERNEL_CMD` 启动 kernel）。
- API 路径：`torch_kernel_helper.h` 的 `EXEC_KERNEL_CMD` / `ConvertTypes` 宏。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0 + torch_npu 2.9.0（与 frontmatter `platforms` 一致）。
- 适用粒度：platform_wide（约束来自宏实现，与算子无关）。
- 路线优先级：recommended_fastpath（按具名左值传参）。
- 明确不适用 / 未验证场景：未在其他 CANN 版本的 `torch_kernel_helper.h` 上验证；若后续宏改成按值转发，约束可能消失。

- 补充（batch3）：适用粒度 `operator_family`（所有使用该 helper 宏的直调算子）；不使用该宏、直接 `ACLRT_LAUNCH_KERNEL` 或自写 launch 封装的工程不适用。

## 根因

`EXEC_KERNEL_CMD` 的展开把 blockdim 直接放进 lambda 捕获列表，并把可变参数经 `ConvertTypes(Ts&... args)` 按**非 const 左值引用**转发：

```cpp
auto acl_call = [acl_stream, blockdim, converted_params]() -> int { ... };
```

由此产生两个同源编译错误：

1. `core_num()` 出现在捕获位置会被解析成“空初始化器的 init-capture”（即 `[core_num(), ...]`），clang 报 `empty initializer for lambda init-capture`，并连带报 `converted_params is not captured`。
2. `static_cast<float>(scale)`、`b * cn`、`N` 等临时值/表达式无法绑定到 `float&` / `long int&`，报 `cannot bind non-const lvalue reference ... to an rvalue`。

两个报错是同一契约的两面：**blockdim 和所有可变参数都必须是具名左值**。

### 字面量 blockDim 的展开

宏是纯文本替换：`blockdim` 形参被实参 `1` 替换后，lambda 捕获列表变成 `[acl_stream, 1, converted_params]`。C++ 的 lambda 捕获列表只允许标识符（以及 `this`、`&`、`=` 等），数字字面量不是合法捕获项，因此报 `expected '{' before ',' token` / `expected ']' before ',' token`。错误指向 `torch_kernel_helper.h`，真正原因在调用点传了字面量。它与 `core_num()` 的 `empty initializer for lambda init-capture`、`static_cast<T>`/算术表达式的 `cannot bind non-const lvalue reference` 是同一契约的三个触发面：**blockdim 与所有标量实参都必须先落具名左值**。

## 解决配方

DAModule before（内联临时值 + 函数调用）：

```cpp
void *sP = scores.data_ptr();
void *oP = out.data_ptr();
EXEC_KERNEL_CMD(dm_scaled_softmax_f32, core_num(), sP, oP, rows, rowLen,
                static_cast<float>(scale));
```

DAModule after（先落局部变量，再传名）：

```cpp
void *sP = scores.data_ptr();
void *oP = out.data_ptr();
float kScale = static_cast<float>(scale);
const uint32_t cores = core_num();
EXEC_KERNEL_CMD(dm_scaled_softmax_f32, cores, sP, oP, rows, rowLen, kScale);
```

DoubleAttention before：

```cpp
const uint32_t cores = core_num();
EXEC_KERNEL_CMD(da_dual_softmax_f16, cores, biP, viP, boP, voP, b * cn, N);
```

DoubleAttention after：

```cpp
const uint32_t cores = core_num();
int64_t rows = b * cn;
int64_t rowLen = N;
EXEC_KERNEL_CMD(da_dual_softmax_f16, cores, biP, viP, boP, voP, rows, rowLen);
```

### 字面量 blockDim 的修复（batch3）

before（编译失败）：

```cpp
void *tP = tiling.data_ptr();
EXEC_KERNEL_CMD(mm_probe, 1, aP, bP, cP, tP, M, N, K, transB);
```

after（编译通过）：

```cpp
void *tP = tiling.data_ptr();
uint32_t blockDim = 1;
EXEC_KERNEL_CMD(mm_probe, blockDim, aP, bP, cP, tP, M, N, K, transB);
```

第二个探针的同样修复：

```cpp
// before
EXEC_KERNEL_CMD(math_probe, 1, sp, dp, nv, opv);
// after
uint32_t bd = 1;
EXEC_KERNEL_CMD(math_probe, bd, sp, dp, nv, opv);
```

**统一规则（batch2 + batch3 合并）**：凡进入 `EXEC_KERNEL_CMD` 的 blockdim 与所有标量实参，都先赋给同类型的具名左值变量；blockDim 统一用 `uint32_t` 变量。该规则同时覆盖：

- blockdim 位置的字面量（`1`）→ lambda 捕获非法；
- blockdim 位置的函数调用/临时值（`core_num()`）→ init-capture 非法；
- 可变参数位置的临时值/表达式（`static_cast<float>(scale)`、`b * cn`、`N`）→ 不能绑定非 const 左值引用。

只补字面量而遗漏非 const 左值引用（或反之）都会在下一轮 `make` 继续失败；两类必须一起按同一条规则修。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9.0。
- 相关文件：
  - `46_DAModule/op_host/damodule.cpp`（`scaled_softmax` / `add_cast2` 的启动处）
  - `46_DAModule/utils/torch_kernel_helper.h`（宏定义）
  - `46_DAModule/op_kernel/dm_kernels.cpp`
  - `47_DoubleAttention/op_host/double_attention.cpp`（`da_pipeline` 的启动处）
  - `47_DoubleAttention/op_kernel/da_kernels.cpp`
- 构建：`cmake .. -DSOC_VERSION=Ascend310P3 -DASCEND_CANN_PACKAGE_PATH=/usr/local/Ascend/cann-9.0.0 -DCMAKE_BUILD_TYPE=Release`，然后 `make -j8`。

## 设计决策

- 选择“所有启动参数先落具名局部变量”而不是改宏：`torch_kernel_helper.h` 属于工程公共基础设施，改宏会影响其他 kernel；调用侧适配成本更低。
- 没有改用裸 `aclrtlaunch_*` 接口：`EXEC_KERNEL_CMD` 已经封装了 stream、blockdim 与参数类型转换，保留它可以避免重复处理鉴权与 stream 生命周期。
- 当前方案属 recommended_fastpath：编译约束明确、修复后稳定。

## 预防

- 调用 `EXEC_KERNEL_CMD` 前，把 blockdim、标量参数、`b*cn`/`N` 这类表达式全部赋给具名局部变量。
- 不要把 `core_num()`、`static_cast<T>(x)`、算术表达式直接写进宏调用。
- host 首次集成后先单独跑一次 `make`，确认编译通过再进入精度/性能阶段。
- 同一工程多个算子共用该宏时，在第一个算子上把约束修对，后续算子照抄。

- 写 `EXEC_KERNEL_CMD` 调用时，任何数字字面量（blockDim、常量 flag）都先赋给变量；`core_num()`、`static_cast<T>(x)`、算术表达式同样先落具名左值。
- 看到错误落在 `torch_kernel_helper.h` 的 lambda 捕获行（`expected '{' before ','` / `expected ']'` / `empty initializer` / `cannot bind non-const lvalue reference`），先检查调用点，而不是改 helper。
- 新算子复制 host 模板时，把 `uint32_t blockDim = ...;` 作为模板固定骨架保留。

## 验证信号

本卡来自 310P L4 迁移会话的 DAModule / DoubleAttention host 集成编译失败与修复；信号均为 `make` 的原始输出与后续构建产物。

- DAModule 修复前 `make exit=2`，报 `cannot bind non-const lvalue reference ... float&`、`empty initializer for lambda init-capture`、`converted_params is not captured`（来源平台：310p；证据等级：tool_observed）。
- DAModule 把临时值落成 `kScale`/`cores` 后 `make exit=0`，产出 `dm_ext.cpython-311-aarch64-linux-gnu.so`（来源平台：310p；证据等级：tool_observed）。
- DoubleAttention 修复前报 `cannot bind non-const lvalue reference ... long int&`；把 `b * cn`、`N` 落成 `rows`/`rowLen` 后 `make exit=0`，产出 `da_ext*.so`（来源平台：310p；证据等级：tool_observed）。

- mm_probe 修复后 `make` 完成并生成 `mm_probe_ext*.so`，探针成功启动到设备执行阶段（后续出现的是设备侧 507015，而不是编译错误）（来源平台：310p；证据等级：tool_observed）。
- sm_probe 的 `math_probe` 采用同样的变量写法后，`make -j32` 输出 `MAKE=0` 并完成构建（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了本工程自带的 `torch_kernel_helper.h`；其他框架/版本的宏可能已改为按值转发。
- 该约束只影响 host 编译；kernel 侧参数类型与语义不受影响。
- 未决项：无。

- 字面量坑只适用于 `torch_kernel_helper.h` 这种把 blockdim 放进 lambda 捕获列表的宏实现；若某版本改成在宏体内先物化变量，则该坑消失。
- 如果字面量出现在 `ConvertTypes(__VA_ARGS__)` 的可变参数里而不是 blockdim 位置，错误形态可能不同（如非 const 左值引用绑定失败）；本卡只覆盖 blockdim 位置的字面量与两类临时值。

## 坏实践

- 为少写一行把 `static_cast<float>(scale)` 内联进宏：报错信息指向宏内部的 `torch_kernel_helper.h`，容易误判为头文件版本问题。
- 只修 `static_cast` 不修 `core_num()`：第一次重建仍会以 `empty initializer for lambda init-capture` 失败，两个约束必须一起改。
- 把 `core_num()` 在 `const uint32_t cores = core_num();` 之前就写进宏，然后怀疑编译器版本。

- `EXEC_KERNEL_CMD(kernel, 1, ...)`、`EXEC_KERNEL_CMD(kernel, 256, ...)` 这类直接传数字的写法。
- 只修字面量而遗漏非 const 左值引用（或只修 `static_cast`/`core_num()` 而遗漏字面量），下一轮 `make` 继续失败。
- 看到编译错误指向共享 helper 头就修改 helper，导致其他算子需要重新构建和验证。

## 误诊

- 曾怀疑 `converted_params` 是结构化绑定或 helper 头文件版本不匹配；实际是宏的捕获列表把 `core_num()` 当成了 init-capture。宏展开后的 `[acl_stream, blockdim, converted_params]` 是判别线索。

- 容易误判为“宏参数个数不对”或“helper 头版本不匹配”。`expected '{' before ','` 与 `note: in expansion of macro` 已经指向文本替换，检查调用点即可。
- 另一处曾把 `EXEC_KERNEL_CMD` 的 host 函数写成返回 `at::Tensor` 但宏展开成 `std::function<int()>`，报 `cannot convert lambda to PROC_FUNC`；那是返回值/捕获类型问题，与本卡的字面量捕获不同。
