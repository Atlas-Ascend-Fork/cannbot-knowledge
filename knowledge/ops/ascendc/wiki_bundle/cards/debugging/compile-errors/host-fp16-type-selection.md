---
title: x86 主机 __fp16 不可用：按架构选 _Float16，编译器建议的 __bf16 是格式陷阱
summary: x86_64 上编译 host 侧 fp16 代码报 '__fp16' does not name a type; did you mean '__bf16'?。__fp16 是 ARM 类型，x86_64 用 _Float16，布局同为 IEEE 754 半精度 2 字节；照编译器建议改成 __bf16 会引入 bfloat16 格式的 golden 错误。按架构条件分支选型，落码前先跑探针确认可用。
use_when:
  - host 测试代码首次在 x86_64 编译，连锁报数十条 half_t/float16_t does not name a type
  - golden 或数据生成代码里有 using half_t = __fp16; 这类 ARM 习惯写法
  - Real 分支在 aarch64 环境编译通过，换 x86 开发机才失败
  - 手写位级转换后普通值全对，只有 inf 被写成 0x7E00 的 NaN
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/migration, domain/precision, symptom/compile-error, mechanism/platform-capability, technique/probe]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/x86_64_host_fp16_use_float16.md
---

# x86 主机 __fp16 不可用：按架构选 _Float16，编译器建议的 __bf16 是格式陷阱

## 适用条件

- 在 x86_64 开发机上编译的 ST 测试或 host 工具程序，host 代码需要 fp16 类型做数据生成、H2D/D2H 拷贝和 CPU golden 参考实现。bf16 golden 同样适用（GCC 13 内建 `__bf16`）。
- 实测环境：x86_64 Ubuntu 24.04、GCC 13.3.0（软浮点模拟），目标真机 Ascend950PR、CANN 9.1.0，两个独立工程的 ST 从编译失败修到真机用例全过。仅验证了"数据生成 + 拷贝 + 提升为 float 的 golden 累加"用途。
- 不覆盖 host 侧对 half 做密集算术的运算路径差异；MSVC 与 GCC 12 以下未验证；`-mfp16-format=ieee` 路线未尝试。

## 要点

**先判别格式，再选类型。** 报错原文 `error: '__fp16' does not name a type; did you mean '__bf16'?` 中编译器建议的 `__bf16` 是 bfloat16（1+8+7 位），与算子要求的 fp16（1+5+10 位）格式不同，照建议改会静默引入 dtype 错误的 golden。aarch64 上 `__fp16` 可用；x86_64 上等价类型是 `_Float16`（ISO/IEC TS 18661-3，GCC 12+ 支持，软件模拟，算术提升为 float，sizeof=2），两者内存布局同为 IEEE 754 半精度 2 字节，对"生成数据 + 拷贝 + golden"用途布局等价即可，NPU 侧计算不受 host 类型名影响。

**落码前先跑探针确认可用。** 同一 g++ 13.3.0 在不同环境曾观测到 `_Float16` 可用性相反的记录，探针先行：

```cpp
#include <cstdio>
int main() {
    _Float16 a = 1.5, b = 2.5, c = a + b;
    printf("_Float16: %.4f, sizeof=%zu\n", (float)c, sizeof(_Float16));
    return 0;
}
// g++ -std=c++17 test.cpp && ./a.out
// 预期输出 _Float16: 4.0000, sizeof=2；伴随 double→_Float16 转换 warning 属预期
```

探针不过时改走手写位级转换路线，且 `exp == 0xFF` 分支必须区分 `mant == 0`（inf，保持 0x7C00）与 `mant != 0`（NaN）；不区分会把 inf 写成 0x7E00 即 NaN，普通值全对而只有特殊值污染。

**按架构条件选型，不无条件抄 ARM 写法。**

```cpp
#ifdef USE_MOCK_ACLNN
using half_t = float;          // Mock：x86 上用 float 模拟
#else
#if defined(__x86_64__) || defined(__i386__)
using half_t = _Float16;       // x86_64：布局与 __fp16 一致
#else
using half_t = __fp16;         // aarch64：原生类型
#endif
#endif
```

bf16 侧用 GCC 13 内建 `__bf16`（sizeof=2，`static_cast` 与 float 双向可用，往返有损符合 8 位尾数预期）；`isnan/isinf` 不能直接对它调用，先 `static_cast<float>` 再判。golden 计算用 float 算完再落 bf16，与设备端"高精度计算加输出侧舍入"对齐。

**配套收尾两件事。** CMake 只在测试目标上抑制隐式转换警告：`target_compile_options(<target> PRIVATE -Wno-conversion)`，不污染其他目标。Mock 分支用 float 模拟 fp16 的安全性依赖算子不含舍入敏感运算（逐元素比较成立，乘加与超越函数不成立），舍入敏感算子的 Mock 需另行处理。

## 验证与边界

- 类型替换加 `-Wno-conversion` 后，两个独立工程在 x86_64 编译通过，真机用例分别 3/3、5/5 与 8/8 PASS，MERE=0.00e+00（GCC 13.3.0、CANN 9.1.0、Ascend950PR 实测）。
- `__bf16` 路线实测：`sizeof(__bf16)=2`，3.141590 转 bf16 得 3.140625，BF16 用例 golden 与 NPU 输出逐位一致。
- `_Float16` 在 x86_64 为软浮点，大数据量量化场景会慢，未做性能评估；aarch64 上 `_Float16` 推断可用未验证；更老编译器需回退手动位截断方案。
- 手写位转换的 inf/NaN 分支修复经 inf/-inf/NaN/溢出/次正规五类探针回归验证；舍入分支按 IEEE 754 默认舍入模式验证，RZ 等非默认模式未验证。
- 同一编译器出现相反可用性记录的具体触发条件未定位，换机器或换编译器小版本后先重跑探针。

## 来源与关联

- 来源：x86_64_host_fp16_use_float16.md（`ops/ascendc/runbooks/validations/`），支持类型选型、探针、bf16 路线与全部验证信号。
- 手写 fp16/fp32 位级转换的舍入实现见 [手写 fp32 与 fp16/bf16 位级转换](../../precision/conversion-and-rounding/handwritten-float-cast-rne.md)。
- 设备侧 bf16/fp16 标量的转换与运算限制见 [设备侧 bf16/fp16 标量的编译与运算限制](low-prec-scalar-cast.md)。
