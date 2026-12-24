# Engram 训练接入

- [Engram CPU SparseAdam：梯度归并、全局裁剪与容器兼容](host_sparse_optimizer_integration.md)：说明 Host 表如何积累稀疏梯度、同步副本并参与全局裁剪，以及 SparseAdam 与 CPU offload、virtual optimizer、Trainer 扩展的组合边界。
- [Engram MXFP8：FP32 权威表与量化查表副本的更新闭环](mxfp8_lookup_cache.md)：区分权威参数、MXFP8 查询数据和 scale，说明 CPU 按行量化、优化器 step 后刷新、地址稳定性以及检查点重建。
- [Engram 并行与检查点：行所有权、副本和 CP 边界](parallelism_and_checkpoint.md)：区分 EP 与 EFSDP 的表切分和复制，解释 FSDP 忽略表后的同步职责、CP 的 N-gram 历史，以及 HF 权重与 DCP 续训的不同语义。
- [Engram 融合查表的 torch.compile 接入边界](ascendc_compile_boundary.md)：解释如何用 opaque handle、custom op、每次调用的上下文与有序反向副作用保留 Host 稀疏训练语义，以及激活重算和优化器的边界。
