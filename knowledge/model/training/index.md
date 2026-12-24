# 模型训练

- [概念](concepts/index.md)：共 71 张知识卡，分布在 6 个子目录（frameworks、kernels、modules 等）。
- [指南](guides/index.md)：训练配方、Engram 训练接入、TorchNPU 与图编译等实践指南。

- [优化方法](optimizations/index.md)：在 950 分布式 Muon 中，以矩阵完整性决定重组通信，结合 NovaSwap 与 owner replica，保持优化器数学语义和状态归属。
- [故障处置](runbooks/index.md)：运行、编译、性能、精度和验证问题的排查方法，含 Engram Fetch 超时与后端精度对照。
- [接口参考](apis/index.md)：TorchNPU 训练注意力、分布式通信与融合优化器，包含掩码、输出、存储及执行模式约束。
