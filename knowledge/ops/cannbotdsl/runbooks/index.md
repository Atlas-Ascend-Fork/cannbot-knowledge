# CANNBot-DSL 诊断与处置手册

- [性能诊断与优化](performance/index.md)：覆盖 SFA 与 Attention 的寄存器复用、搬运、流水、资源约束和失败经验。

- [compilation](compilation/index.md)：共 3 张知识卡（如 CANNBot-DSL 中逻辑等价的 constexpr 条件为何仍报 FE201，如何修复并保持内层循环的成本边界？、CANNBot-DSL 如何把已有编译元数据传到私有 Vector 的 const_expr，按完整编译族选择优化或原算法回退，同时保持公开导出 ABI？、把调优实现拆到私有模块后，怎样保证 Native/AOT 路径仍可使用？）。
- [precision](precision/index.md)：共 5 张知识卡（如 用一个实现的分块 golden 评判另一个实现时，怎样区分数值路径差异与数学错误？、相同 attention 输出是否意味着 LSE 也能直接对拍？、量化 Sparse MLA 的任意页大小怎样使用精确整数向量寻址，并计入完整预处理成本？ 等）。
- [runtime](runtime/index.md)：DSL的专用72行计划要求rows==72、blocks==32且有CMP；本机实际28 Cube，所以走通用规划。本次B72两模式实测FD AIV数均为0。Flash原静态32核在本机失败，所用参考是此前审计过的可配置28核版本。资源数必须来自运行时，不能把其他核数平台专用计划或源码中的
- [validations](validations/index.md)：共 3 张知识卡（如 同名 sparse attention 怎样建立可比较的性能基线？、对比 attention 主 kernel 性能时，metadata 应怎样记录，才能避免把调度提速误报成主核提速？、历史 profiling 已有真实 kernel 时长和加载身份，能否直接作为优化候选的正式验收数据？）。
