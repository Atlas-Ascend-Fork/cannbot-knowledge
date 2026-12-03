# CATLASS C++ 开发知识

同目录的 `references.json` 是官方实现参考目录，按任务列出 API、示例与代码符号，优先提供 TLA 参考。
JSON 只保存资料位置和用途，由开发入口直接读取，不作为 Markdown 知识卡检索。

- [CATLASS C++ 实现入口与参考选择](catlass_cpp_implementation_guide.md)：按任务定位 C++ API、示例与源码；优先 TLA，说明非 TLA 条件与查证顺序，并按目标架构分发实现规则。
- [CATLASS C++ Kernel 通用开发规则](catlass_cpp_development_rules.md)：接口与文件职责、代码风格、参数校验、搬运与缓冲、编译与评测的通用约定。
- [CATLASS C++ A2/A3 Kernel 规则](catlass_cpp_rules_atlas_a2_a3.md)：atlas_a2_a3 的事件同步与高维切分掩码复用。
- [CATLASS C++ A5 Kernel 规则](catlass_cpp_rules_ascend950.md)：ascend950 的 Mutex 同步、RegBase VF 封装与访存控制。
