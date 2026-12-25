---
title: aic_obj 编译报 half 未定义：cpp 直接 include kernel_operator.h
summary: kernel 头的 __gm__ half* 处报 half 是未知类型名，编译器建议的 half2 是岔路。half 由 kernel_operator.h 包含链里的宏与 typedef 配对定义，aic_obj 编译目标下 typedef 路径可能不触发；让 dispatcher .cpp 直接包含 kernel_operator.h 即修复，不要靠传递包含。
use_when:
  - aic_obj 构建输出出现 error: unknown type name 'half'; did you mean 'half2'?
  - 报错位置在 kernel 头的 __gm__ half* reinterpret_cast 处，算子本身是 KERNEL_TYPE_AIV_ONLY
  - 既有正常构建的 kernel 模板 cpp 首行都带 kernel_operator.h，新写的这份没有
platforms: [950]
exec_model: []
scope: [toolchain, kernel]
tags: [domain/build, symptom/compile-error, mechanism/macro-expansion, technique/pin-path, tool/bisheng]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ec_43_bisheng_half_macro_undefined_in_aic_obj_compile_ta.md
---

# aic_obj 编译报 half 未定义：cpp 直接 include kernel_operator.h

## 适用条件

- Ascend 950PR（CANN 9.0.0，bisheng 版本 2026-03-21）上的单次观测；SIMD 多核类 kernel（`__global__ __aicore__` 加 class Init/Process 结构），kernel 头使用 `__gm__ half*` reinterpret_cast。
- 触发目标是 `aic_obj` 编译目标；更早构建的同类 kernel 未触发，说明与包含上下文相关，并非所有工程必现。
- 其他 CANN 与 bisheng 版本未验证；根因层的宏极性假设未经完整二分。

## 要点

**判别。** `aic_obj` 构建输出报：

```text
error: unknown type name 'half'; did you mean 'half2'?
```

位置在 kernel 头的 `__gm__ half*` reinterpret_cast 处，而算子明明是 `KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY)`，连 AIC kernel 都没有。错误建议的 half2 是岔路，不要去追。

**机制（推断，未完整二分）。** `__clang_cce_types.h` 第 19 行 `#define half __cce_half`；`__clang_cce_runtime_wrapper.h` 第 139 行先 `#undef half` 再紧跟 `typedef __cce_half half;`。aic_obj 目标下这段 typedef 路径可能没有执行（疑似受类似 `CCE_NO_HALF` 的宏极性控制），结果宏被 undef 掉了、typedef 没跟上，`half` 留成未定义标识符。

**处理。** 第一个动作就是在 `<op>_kernels.cpp`（dispatcher .cpp）顶部直接加一行，不要只靠 `#include "<op>_kernel.h"` 的传递包含：

```cpp
#include "kernel_operator.h"   // dispatcher .cpp 第 1 行
#include "<op>_kernel.h"
```

直接包含让 runtime_wrapper.h 的 typedef 在 aic_obj 目标的预处理栈里更早完成，先于 kernel.h 里的 `__gm__ half*` 使用点。既有正常构建的 kernel 模板第一行都有这个直接包含，可对照检查；按"每个 kernel .cpp 首行直接包含 kernel_operator.h"的规则自查缺失的 .cpp。

## 验证与边界

- 实测（单次观测）：某 SwiGLU 类算子初始只有传递包含，aic_obj 目标报 unknown type name；加直接包含后首轮构建通过（CANN 9.0.0）。既有 GroupNorm 模板带直接包含、一直正常，佐证上下文相关性。
- 根因只到"宏 undef 与 typedef 配对在 aic_obj 目标下脱节"的假设层，未逐行验证宏极性；换 CANN 或 bisheng 版本后若报错消失或变化，以当版包含链为准。
- 该修复只解决类型名解析，不涉及 half 的数值语义。

## 来源与关联

- 来源：ec_43_bisheng_half_macro_undefined_in_aic_obj_compile_ta.md（`ops/ascendc/runbooks/compilation/`），支持报错形态、机制假设与直接包含修复。
- bisheng 包装脚本导致的 Exec format error 见 [Exec format error 与 OSError errno 8：bisheng 包装脚本缺 shebang](bisheng-exec-format-mismatch.md)。
- 设备侧没有 libc/STL 的更大范围症状（std::min/max、floorf、INFINITY 不可用）见 [__aicore__ 没有 libstdc++ 和 libm](kernel-no-host-std-math.md)。
