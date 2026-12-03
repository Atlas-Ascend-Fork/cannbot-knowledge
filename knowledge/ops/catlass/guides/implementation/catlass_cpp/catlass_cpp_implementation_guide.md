---
type: Guide
title: CATLASS C++ 实现入口与参考选择
description: 按任务从官方实现参考目录定位 C++ API、示例与源码，说明优先 TLA、非 TLA 的适用条件和查证顺序。
tags:
- task.implementation
- topic.implementation.api_layer.cpp_api
status: stable
sources:
- resource: https://gitcode.com/chen-linxin4/cannbot-skills/blob/f4fc19ad7e9b5571bd33faa22a0ab5853b76d123/ops/catlass-op-develop/references/languages/catlass_cpp/implementation.md
  role: primary
- resource: https://catlass.readthedocs.io/zh-cn/latest/3_API/
  role: supporting
created_at: '2026-11-19T16:25:00Z'
updated_at: '2026-11-19T16:25:00Z'
platforms:
- a2
- a3
- '950'
---

# CATLASS C++ 实现入口与参考选择

实现阶段按当前模板已验收设计和已选 C++ 路径查证写法。本页只说明取资料和选参考的顺序，不替代设计、构建与精度证据。

## 参考定位

同目录 `references.json` 是官方实现参考目录，按当前 Stage 的实现任务与关键词定位条目，只展开相关的 API、指南、示例和源码。
`api_style` 为 `tla` 的条目优先读取；未标注时核对实际接口，不把通用指南当作某种实现风格。

在工程正式编译使用的 CATLASS checkout 中按条目路径和符号核对；路径移动时按符号查找，索引记录的来源版本不能替代工程目标版本。

## TLA 优先与非 TLA 条件

- 优先使用目标版本已提供的 TLA 接口、组件与样例。
- 只有目标版本 TLA 不能满足已确认的功能或实现约束时才考虑非 TLA 方案，记录缺口、影响和选择原因。
- 缺少 TLA 样例不表示接口不支持：继续核对 API 与源码，不据此缩小已验收支持范围。

## 实现规则分发

实现前先读 [通用开发规则](catlass_cpp_development_rules.md)，再按 `target_architecture` 读对应分册：

| target_architecture | 芯片规则 |
|---|---|
| `atlas_a2_a3` | [A2/A3 Kernel 规则](catlass_cpp_rules_atlas_a2_a3.md)：事件同步、高维切分掩码复用 |
| `ascend950` | [A5 Kernel 规则](catlass_cpp_rules_ascend950.md)：Mutex 同步、RegBase VF 封装与访存控制 |

两册只写芯片特有约定；通用规则与官方资料路由仍按本页执行。

## 查证顺序

API 条目 → API 示例 → 完整样例与同目录 README → 同版本源码；文档与样例未覆盖的组合以同版本源码为准。
官方入口按问题选择：GEMM 与 Host/Kernel 组装、BlockMmad 与 DispatchPolicy、Copy 与 Tile、EVG 与 Epilogue 扩展、Vector mask、Swizzle 与 Tiling 优化。
涉及 Ascend C 基础 API 时，在同一知识仓的 `knowledge/ops/ascendc/apis/` 按 API 名称核对目标产品与 CANN 版本约束。

## 与设计、验证的边界

实现中发现需要改变公式、数据布局、缓冲或同步且模板划分不变时，按 `design_problem` 返回 03 重新验收受影响模板设计；
只有模板集合、范围分配或选择规则变化才重新划分。参考只用于查证写法，接口拼装成功不能代替构建、定向精度与 `validate_implementation.py` 验收。
