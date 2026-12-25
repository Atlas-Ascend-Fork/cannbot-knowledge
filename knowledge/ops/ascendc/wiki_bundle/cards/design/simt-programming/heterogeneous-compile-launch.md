---
title: "SIMT 算子异构编译选项、AI Core 与 AI CPU 协同构建运行要点"
summary: "构建包含 DAV_3510 AI Core SIMT 核函数的工程时，须区分异构编译目标、AI Core SIMT 编译参数与 AI CPU 协同流程，核对目标 CANN SDK 版本头文件与工具链标志，防止编译目标错配。"
use_when:
  - "独立编译或集成 SIMT 核函数时不确定 bisheng/CMake 异构编译标志与运行前置步骤"
  - "同一工程同时包含 AI Core SIMT 核与 AI CPU 路径，需要确认构建产物与加载链路"
platforms: [950]
exec_model: [simt]
scope: [toolchain, host]
tags: [domain/compute-simt, domain/build, mechanism/compile-support, tool/cmake]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/编译与运行.md"
---

# SIMT 算子异构编译选项、AI Core 与 AI CPU 协同构建运行要点

## 适用条件

适用于 Ascend 950（DAV_3510）平台上已通过算子族选型确认采用 SIMT 编程路线的 Device Kernel 设计与实现阶段。

使用前须通过内核接口查询核对当前目标 CANN SDK 版本下的 SIMT 头文件声明、修饰符和线程数约束，不将 SIMT 实现直接套用到不支持 SIMT VF 的旧架构。

## 要点

异构编译场景下算子编译与运行的速查，涵盖 AI Core SIMT 与 AI CPU 两类核函数的 bisheng 命令行 / CMake 编译方式。内容整理自 CANN 官方 Ascend C 编程指南，完整官方文档见文末。

### 异构编译

基于昇腾处理器的异构系统包含 Host CPU 与 NPU Device 两部分。应用程序通常由 Host 代码（标准 C/C++）与 Device 侧核函数（Ascend C）组成。Host 代码与核函数可编写在同一个 `.asc` 源文件中，由毕昇编译器（可执行文件 `bisheng`）编译生成可执行文件，该编译方式称为**异构编译**。异构编译场景中，Host 侧通过内核调用符 `<<<...>>>` 启动核函数：

```cpp
// main.asc：Host 代码与核函数位于同一源文件
__global__ __aicore__ void add_custom(__gm__ float* x, __gm__ float* y, __gm__ float* z)
{
    // kernel 实现
}

int main()
{
    // aclInit / aclrtSetDevice / aclrtCreateStream 等初始化
    add_custom<<<numBlocks, nullptr, stream>>>(x, y, z);
    aclrtSynchronizeStream(stream);
    // 资源释放
    return 0;
}
```

> `Kernel API 查询` 返回的调试接口说明 中 AI CPU 的 assert/printf 等调测接口仅支持通过 `<<<...>>>` 调用，即用于异构编译场景。

### AI Core SIMT 编译

> **本节面向 Ascend C 算子工程（op-kernel，`#include "kernel_operator.h"`）**。非算子工程（独立 `.asc` 异构编译）场景用 `--enable-simt`，见本节末「非算子工程场景（参考）」。

### 使能路径区分（重要）

**op-kernel 工程不要追加 `--enable-simt`**：对「SIMD 外层 + SIMT VF」的混合 kernel，该开关会选中 standalone 纯 SIMT 运行时包装（`__clang_dpp_runtime_wrapper.h`），不再定义 `__simd_callee__` / `__gm__` / `PIPE_ALL` 等 Ascend C 关键字，`kernel_operator.h` 头链编译失败（整批编译失败）。

op-kernel 工程的 SIMT 使能方式，按「所用 SIMT 头文件路径 × 构建路径」区分：

| SIMT 头文件路径 | 直调工程（`bisheng --npu-arch=dav-xxxx -xasc`） | aclnn/registry 框架（`npu_op_package` → `ascendc_compile_kernel.py`） |
|----------------|------------------------------------------|--------------------------------------------------|
| `simt_api/*`（`device_functions.h`、`asc_vf_call` 等，直接 `#include`） | 直接 include 即可 | 直接 include 即可，**无需开关/宏** |
| AscendC `Simt::VF_CALL`（经 `kernel_operator.h`） | `-xasc` 已自动使能，**无需额外注入** | 需注入 `-D__CCE_AICORE_SUPPORT_SIMT__`，见下 |

### 非算子工程场景（参考）：独立异构编译

> 以下 `--enable-simt` / `CMAKE_ASC_ENABLE_SIMT` 仅适用于**独立异构编译**——Host 与 Device 同源 `.asc`、只 include `acl/acl.h`、CUDA 式 `threadIdx/blockIdx`、`<<<...>>>` 启动、fatbin 链接，如 asc-devkit `examples/03_simt_api/02_features/06_compile/` 样例。**不适用于 op-kernel 工程**（见上「使能路径区分」）。

#### bisheng 命令行

在 AI Core SIMD 编译命令的基础上增加 `--enable-simt` 选项：

```shell
bisheng <source_file>.asc -o <output_file> --npu-arch=dav-<npu architecture> --enable-simt
```

编译流程：Host 代码编译成 Host 二进制，SIMT 代码编译成 SIMT 二进制并链接成 Fatbin 文件，再与 Host 二进制合并生成可执行二进制。

常用编译命令汇总：

| 编译方式 | AI Core SIMT 编译命令 |
|-|-|
| 异构编译 | `bisheng <source_file>.asc -o <output_file> --npu-arch=dav-<npu architecture> --enable-simt` |
| 单独编译 | `bisheng -dc <source_file>.asc -o <output_file>.o --npu-arch=dav-<npu architecture> --enable-simt` |
| 动态库编译 | `bisheng -shared <source_file>.asc -o <output_file>.so --npu-arch=dav-<npu architecture> --enable-simt -fPIC` |
| 静态库编译 | `bisheng -lib <source_file>.asc -o <output_file>.a --npu-arch=dav-<npu architecture> --enable-simt` |

常用编译选项：

| 选项 | 是否必需 | 说明 |
|------|----------|------|
| --npu-arch | 是 | 指定 AI 处理器架构，取值 `dav-<arch-version>`，架构版本号与产品型号的对应关系见官方文档 |
| --enable-simt | 否 | SIMT 编程场景，指定 SIMT 方式编译（**仅独立异构编译场景**；op-kernel 工程勿用） |
| -c | 否 | 编译生成目标文件 |
| -dc | 否 | 编译生成 relocatable 目标文件，启用跨编译单元的设备代码链接 |
| -shared | 否 | 编译生成动态链接库 |
| -lib | 否 | 编译生成静态链接库 |
| -fPIC | 否 | 生成位置无关代码（动态库场景） |

#### CMake 方式

在 `find_package(ASC)` 前将 `CMAKE_ASC_ENABLE_SIMT` 设置为 ON 启用 SIMT 编译模式（编译命令中自动注入 `--enable-simt`）：

```cmake
set(CMAKE_ASC_ARCHITECTURES "dav-3510" CACHE STRING "NPU architecture")
set(CMAKE_ASC_ENABLE_SIMT ON)

find_package(ASC)
project(kernel_samples LANGUAGES ASC)

add_executable(demo
    add_custom.asc
)
```

### AI CPU 算子编译

AI CPU 算子需要同时包含 `.aicpu` 文件（核函数定义）与 `.asc` 文件（Host 侧通过内核调用符调用核函数）才能编译生成可执行文件。


## 验证与边界

1. 在目标 DAV_3510 环境完成编译与最小 shape 冒烟运行，检查无编译器地址空间警告、寄存器异常溢出或设备侧异常。
2. 覆盖整除、非整除尾块与空张量边界用例，核验输出精度与确定性。
3. 边界：若算子族规则连续且更适合 SIMD/RegBase 向量化，优先走向量主路径，不因存在 SIMT 接口而盲目改写。

## 来源与关联

- 原始参考：[`编译与运行.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/design/asc-harness-design-plan-simt-kernel/references/编译与运行.md)（CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](vf-declaration-launch-bound.md)。
