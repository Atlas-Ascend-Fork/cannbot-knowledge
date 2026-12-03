# CATLASS 设计阶段知识

按目标架构读取独立规则，并按数学家族读取算子特有的算法和数据流知识。设计使用公式、硬件概念和中性伪代码；具体语言接口、代码样例及编译验证在开发阶段处理。

- [任务与流水联合推导方法](task_pipeline_design.md)：联合确定任务划分、分核、tile、驻留、缓冲份数与重叠方式的通用步骤。
- [Atlas A2/A3 Stage 设计规则](stage_design_atlas_a2_a3.md)：A2/A3 的 Stage、GM（用户 workspace）中转和流水规则。
- [Ascend 950 Stage 设计规则](stage_design_ascend950.md)：Ascend 950 的 Stage、RegBase/VF、直连和片上存储规则。
