# 算子测试方法

- [空张量、零维标量与非空输出的区别](empty_tensor_semantics.md)：区分 rank 为零与元素数量为零，并按算子 shape 约束判断空输入的输出和计算语义。
- [CPU 标杆构建与语义对齐](cpu_reference_alignment.md)：独立、确定且数值稳定地生成标杆并核对有效区域。
- [算子测试覆盖与临时空间核对](test_coverage_and_workspace.md)：从支持范围生成等价类、边界与组合用例，并独立核算空间。
