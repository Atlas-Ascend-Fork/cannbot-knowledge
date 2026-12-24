---
type: "Runbook"
title: mssanitizer对noinline设备函数的插桩覆盖核验
description: CANN 9.0.0、Ascend 910B场景下，noinline设备子函数可能未被mssanitizer插桩。通过完整符号与反汇编检查确认覆盖范围，并用去除noinline的独立验证构建复核结果。
tags: [task.debugging, topic.implementation]
status: stable
sources: []
created_at: '2026-12-24T00:00:00Z'
updated_at: '2026-12-24T00:00:00Z'
platforms: ["a2"]
---
# mssanitizer对noinline设备函数的插桩覆盖核验

## 现象

在Ascend 910B（dav-c220）和CANN 9.0.0上，开启`--op_debug_config=sanitizer`后，包含`__attribute__((noinline)) __aicore__`子函数的算子可能在memcheck、racecheck、synccheck或initcheck中无报错，而独立验证构建可以发现越界或同步缺陷。全绿结果只能说明工具未报告问题，不能证明每个设备函数都已插桩。

## 根因与边界

本卡记录的是该版本和平台上的实测现象。快速搜索少量大写`T`符号或截断反汇编输出不能证明全量覆盖。未内联函数是否插桩必须以完整设备文本符号、反汇编和两次构建产物对照为依据，编译器行为不应推广到其他CANN版本或架构。

## 排查步骤

1. 保留原始构建产物，并记录编译器版本、架构、sanitizer参数和所有设备目标文件。
2. 对所有全局和局部设备函数符号执行`nm`或等效符号检查，不能只筛选大写`T`，同时覆盖局部文本符号。
3. 对每个设备函数使用`llvm-objdump -d -r`检查是否存在sanitizer报告桩的调用，保存未截断输出和函数清单。
4. 使用与原构建相同的源码，去除`noinline`或启用项目约定的内联验证开关，生成独立验证包。对比两次构建中的函数符号、反汇编和工具结果。
5. 只有在缺失函数完成覆盖核对后，才把sanitizer结果作为该函数的有效证据。检测工具不报错时仍需结合真实失败用例判断。

## 规避方式

将去除`noinline`的构建作为验证路径，保留原始性能或栈帧约束构建用于正常运行。该规避方式用于提高工具覆盖，不代表应永久改变生产代码的内联策略。编译器工具链相关缺陷应单独跟踪，不能用空报告替代修复。

## 验收边界

适用于Ascend 910B、CANN 9.0.0的自定义Ascend C算子排障。未独立确认其他版本、架构或其他sanitizer工具的相同实现，使用前需按上述步骤重新核验。
