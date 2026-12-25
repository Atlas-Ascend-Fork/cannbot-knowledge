---
title: Ascend C 工程编译配置的静态预防规则：CMake 形态、头文件、host 特性与跨文件契约
summary: 不真实编译就能查出的一类配置错误：缺 find_package(ASC) 或 ASC 语言启用要区分宏工程与 legacy 构建形态，kernel 侧出现 host-only C++ 特性，host 与 kernel 跨文件符号缺定义，include/driver 头文件从 CANN 9.1.0 起迁移到 pkg_inc/driver。规则命中是线索，判断以实际声明与调用关系为准。
use_when:
  - CMakeLists 没写 find_package(ASC) 或 project 没启用 ASC 语言，构建配置审查时拿不准要不要补
  - __aicore__ 代码里出现 throw、new、std::vector 等 host-only C++ 特性，想在上板前排除编译风险
  - 引用 include/driver 旧路径报 fatal error: No such file or directory，要判断改不改 include 路径
platforms: [agnostic]
exec_model: []
scope: [toolchain]
tags: [domain/build, symptom/compile-error, symptom/build-failure, mechanism/compile-support, technique/guard-check, api/npu_op_package, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/debugging/compile/static_prevention_rules.md
---

# Ascend C 工程编译配置的静态预防规则：CMake 形态、头文件、host 特性与跨文件契约

## 适用条件

- 对 Ascend C 算子工程的 CMakeLists、头文件引用与 kernel 源码做构建前静态检查，目标是把一类错误在上板编译前排除。规则语义来自静态规则配置（static_rules.yaml）的整理，属于工具链层面，与板卡平台无关；版本敏感项只涉及 CANN 版本（9.0 与 9.1.0 的头文件路径差异）。
- 明确不覆盖：需要真实编译才能暴露的错误（模板匹配失败、指令支持边界）；规则引擎的正则与版本域过滤实现本身。规则命中只是预防性线索，白色名单覆盖不完全，判断以实际声明与调用关系为准。

## 要点

**CMake 三条规则各有豁免形态。** 直接按表面缺失改配置，会误伤两类合法工程。

| 检查 | 修复 | 豁免形态（不判错） |
| --- | --- | --- |
| CMakeLists 无 `find_package(ASC` | 在声明 Ascend C target 前加 `find_package(ASC REQUIRED)` | 明确采用 `ascendc.cmake` 加 `ascendc_library` 的 legacy 构建工程（如 vllm-ascend），不构成配置错误，不要诱导改造 |
| project 未启用 ASC 语言 | `project(<name> LANGUAGES ASC CXX)` 或 `enable_language(ASC)` | 经 msopgen 包宏 `npu_op_package`/`npu_op_kernel_library` 间接启用的工程合法，只查显式形态会误报 |
| 未请求 compile_commands.json | `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON` | 无，warning 级，便于诊断 |

**头文件与 kernel 源码按实际写法判定。** 使用 Ascend C kernel API 的文件须包含 `kernel_operator.h`，但按实际使用的 API 与编程模型判定：官方 Ascend 950 SIMT 示例使用 `simt_api/asc_simt.h`，合法的间接包含同样满足，只查字面 include 会误报。`__aicore__` 代码里出现 host-only C++ 特性（`throw`、`try`、`catch`、`new`、`delete`、`std::vector`、`std::map`、`typeid`、`dynamic_cast`）是编译风险，host-only 构造移出 kernel 代码，warning 级且字符串误报需人工核对。大型 switch 与分支展开可能触发编译器代码量上限，拆分大 kernel 或减少展开。

**跨文件契约断裂。** 符号（TilingData 类型、共享常量、kernel 入口符号）在 host 与 kernel 文件间被引用而工程内无定义，说明定义与使用点没有对齐；修法是对齐 tiling.h、kernel、host 三处定义或重新生成工程。外部符号前缀白名单（`ACL_`、`ASCEND`、`AICORE`、`GM_`、`DT_`、`OP_`、`FORMAT_`、`VECIN`、`VECOUT`、`VECCALC`、`DOUBLE_BUFFER` 等）不触发此规则。

**include/driver 迁移带版本条件，不能无差别重写。** `include/driver/*` 头文件从 CANN 9.1.0 起迁移到 `pkg_inc/driver/*`，9.1.0 标记废弃，官方计划 2027-06-30 之后的版本删除。9.1.0 及以上工具链引用旧路径报 `fatal error: No such file or directory` 时，先检查当前环境实际文件与编译器 include 路径，排除 SDK 安装不全或路径配置错误，确认旧路径文件确已迁移后再改 include；以 9.0 为目标的工程命中旧路径属预期，勿改。

## 验证与边界

- 规则语义整理自静态规则配置提交（all_in_one 仓 static_rules.yaml），每条规则附了豁免形态与误报来源；各规则在具体工程上的命中样例与修复效果未在本仓逐条实测。
- CMake 宏工程的间接启用形态等细节随规则引擎版本演进，使用前以来源提交为准。
- host-only 特性规则是"编译器可能不支持"的风险提示，不是确定性判错；`kernel_code_size_risk` 同为 warning 级。
- include/driver 迁移的时间表来自官方计划，之后的 CANN 版本是否按期删除未验证。

## 来源与关联

- 来源：static_prevention_rules.md（`ops/ascendc/debugging/compile/`），支持全部规则语义与豁免形态。
- kernel 侧没有 libstdc++/libm 的链接后果见 [__aicore__ 没有 libstdc++ 和 libm：std 数学函数与 libc 数学函数的替代](../../debugging/compile-errors/kernel-no-host-std-math.md)；host 侧找不到放在 op_kernel 下的头文件的 include 路径问题见 [host 编译找不到 op_kernel 下的 TilingData 头：三个 host 编译目标都要补 include 路径](../../debugging/compile-errors/host-tiling-struct-include-path.md)。
