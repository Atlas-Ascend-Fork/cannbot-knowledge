# CATLASS 算子六阶段工作流知识

本目录提供 CATLASS 算子六阶段开发工作流使用的技术知识。`guides/` 按标杆、设计、开发和调优阶段组织，并提供跨阶段使用的接口契约。
开发阶段同时容纳 CATLASS C++ 与 DSL 的实现知识，并按语言分目录。
启动恢复和阶段跳转由 cannbot 的 `plugins-official/catlass-op-generator/AGENTS.md` 负责，
各阶段执行、产物和准出由 cannbot-skills 的 `catlass-op-*` Skill 负责。模板从设计起独立推进时复用本目录同一份知识，
模板状态、候选记录及算子整体收口规则留在工作流，不复制到知识卡。
DSL 实现资料按 `catlass-op-develop` 的语言路由读取本目录中的对应知识及官方资料。
`knowledge/ops/catlass-dsl/` 属于另一工作流，不作为本工作流的 DSL 知识入口。

- [算子知识](operators/index.md)：设计阶段按家族读取的算子特有知识，与实现语言无关。
- [分阶段技术指南](guides/index.md)：精度策略、分芯片设计规则、接口契约、C++/DSL 开发知识和优化候选。
