---
type: Guide
title: CATLASS C++ Kernel 通用开发规则
description: C++ 算子 kernel 的接口组织、代码风格、参数校验、编译与评测约定；芯片特有规则见 A2/A3 与 A5 分册。
tags:
- task.implementation
- topic.implementation.api_layer.cpp_api
status: draft
sources:
- resource: https://gitcode.com/cann/cannbot-skills/pull/1802
  role: primary
created_at: '2026-11-20T02:09:51Z'
updated_at: '2026-11-20T02:09:51Z'
platforms:
- a2
- a3
- '950'
---

# CATLASS C++ Kernel 通用开发规则

适用于本工作流 C++ 实现阶段的所有 kernel；芯片特有的同步与向量化规则见 [A2/A3 规则](catlass_cpp_rules_atlas_a2_a3.md) 与 [A5 规则](catlass_cpp_rules_ascend950.md)。
规则来自算子开发评审实践，只约束本工作流，不推广为所有 C++ 项目约定；官方接口语义仍按官方资料路由核对。

## 接口与文件职责

- 对外只暴露 aclnn 接口；内部实现以 inner 命名，不把内部函数做成公共 API。
- 新增头文件承载明确业务逻辑，文件名与内容体现职责；架构选择在使用处完成，由使用处直接 include 对应头文件。
- 混合 AIC/AIV 算子入口负责公共准备，用 `if ASCEND_IS_AIC { ... } else { ... }` 分发；Cube 与 Vector 逻辑分别放在 `<op>_cube.h` 和 `<op>_vector.h`，两侧按“构造对象 → Init → Process”组织。

## 代码风格

- 所有 `if` / `else` / `for` 分支都加大括号，即使只有一条语句。
- 每个 stage 按 CopyIn、Compute、CopyOut 组织，各段用独立大括号包裹并标注；直接消费驻留数据的 stage 可以只有 Compute、CopyOut。
- kernel 内不做防御性编程：不写参数合法性兜底，不写 `if (page <= 0) { continue; }` 这类跳过。
- 5 行以内的小函数不封装，直接展开；与算子语义无关的通用函数上移到共享层并优先复用已有实现。
- 不起无意义别名：只用一次的指针别名直接用原变量。
- 局部变量按作用域声明：跨阶段复用的在共同作用域开头集中声明，依赖本轮迭代或当前分支的靠近首次使用处声明并初始化，取值固定时用 `const`。
- 固定数值常量按 `<业务含义>_<数值>` 命名，数值后缀与定义值一致。

## 参数校验与数据流

- 参数校验在 `op_host` 完成并对非法输入报错；kernel 直接使用已校验参数与接口返回值，缺省输入的路径跳过对该输入的搬运和读取。
- 优化实现按输入各维实际大小和步长确定分块、访问地址与搬运长度；入口按 dtype 和布局选择实现，分支覆盖该实现支持的全部形状。
- 逐份写回 state 时用当前项槽号与输出张量实际步长计算目标地址，槽号取自显式索引或算子约定的默认值。

## 搬运与缓冲

- 循环内的搬运先审视必要性：能合并成批量搬运或 stride 描述的不逐行搬。
- 搬运与计算分离：搬运函数只做 copy/pad，cast、转换和规约统一放到计算侧。
- 决定 buffer 复用的索引在大循环外声明并递增；放在循环内会让每轮写回同一块，双 buffer 失效。

## 编译与评测

- 编译期用 `ASCENDC_TPL_SEL` 约束模板取值与组合，只生成必要 tiling 实例，并与 Host 的 tiling key 选择逻辑保持一致。
- 显式设置 `--cce-auto-sync=off`，同步由算子代码与所用组件按既定流水控制。
- profiling 只测目标算子，输入构造在 CPU 完成，不在采集流程里跑其它算子。
- 测试脚本按用例配置显式传功能开关并让标杆按同一配置计算期望；按用例声明的形状和 dtype 构造张量；基线版本与待测版本分别按各自签名调用。
