# CATLASS 注意力算子知识

设计阶段按数学家族与目标架构读取算子特有知识：语义、算法、任务与数据关系、数值边界和性能模型。
通用设计、精度与性能规则从 `knowledge/ops/catlass/guides/` 读取；语言接口与代码参考在开发阶段加载。
各卡保留来源适用范围，历史实现证据不代表其它语言或架构已经验证。

## Flash Attention

- [Flash Attention 前向计算与数据流](flash_attention_flash_attention_infer_patterns.md)：Dense Attention 的在线 softmax、mask、GQA 复用、跨块状态与精度边界。
- [Flash Attention 变体的增量计算知识](flash_attention_fa_variants_patterns.md)：分页、变长、sink、量化、两类 FFA、MLA 与 KV 分片的语义和任务变化。
- [SageAttention 分块平滑量化与归一化](flash_attention_fa_sageattention_patterns.md)：K 分块平滑、INT8 QK 补偿、FP16 PV、split 归并和量化误差边界；来源为 Ascend 950。

## 注意力反向与线性注意力

- [Dense Flash Attention 反向数据链与归约](flash_attention_grad_flash_attention_grad_patterns.md)：dense 反向的五矩阵公式、GQA 梯度所有权、变长边界、P/dS 转置复用和梯度数值路径。
- [块稀疏注意力反向：选择语义与梯度归约](block_sparse_attention_grad_block_sparse_patterns.md)：块稀疏反向的五次矩阵乘、mask/索引与变长语义、query 所有权、共享梯度及数值边界。
- [Linear Attention 单位下三角矩阵块逆](linear_attention_matrix_inverse_patterns.md)：chunk 线性注意力的对角叶子递推、两层块乘、head 共享关系及 gate 舍入边界。
- [高 GVA 线性注意力任务切分与数据排布](linear_attention_high_gva.md)：按 head 归属和读写依赖推导分组、分核、片上窗口与写回位置，以 GDN 反向 G4 到 G16 的扩展验证设计。

## 块稀疏注意力

- [块稀疏注意力的选择、布局与精度语义](sparse_attention_semantics_and_dispatch.md)：非量化 BSA 的块 mask、GQA head 映射、TND/BNSD 长度、两种精度路径及 O/LSE 边界。
- [块稀疏 mask 粒度与计算 Tile 解耦](sparse_attention_blockxy_generalization.md)：BSA 的 X/Y 块与 Q/KV Tile 分离、压缩索引映射、非连续物理块窗口及索引容量。
- [块稀疏注意力任务与在线流水](sparse_attention_scheduling_and_pipeline.md)：BSA 的 query 所有权、压缩 KV 流、S/P/局部输出生命周期、行状态代际及任务分批。
- [块稀疏注意力在线状态与舍入边界](sparse_attention_vector_epilogue_design.md)：BSA 的 P 转换、在线分母与分子、行因子代际、低精度 LSE 和 scale 预乘风险。
- [块稀疏注意力工作量与结构候选](sparse_attention_performance_hypotheses.md)：以实际保留 token 建模 BSA 工作量，比较 mask 压缩、query 分组复用和在线窗口组织。

## SparseFlashMLA

- [SparseFlashMLA 张量与长度契约](sparse_flash_mla_interface.md)：原始和压缩 KV、有效长度、分页、sink 与输出的逻辑契约及来源覆盖边界。
- [SparseFlashMLA 选择集合与数值计算](sparse_flash_mla_computation.md)：共享 KV 的窗口、压缩与索引选择，sink、概率舍入及分片合并的计算契约。
- [SparseFlashMLA 调度 metadata](sparse_flash_mla_metadata.md)：有效长度与任务分区、空 batch、分片槽位及历史 metadata 兼容格式。
- [SparseFlashMLA 数据流与片上复用](sparse_flash_mla_pipeline.md)：共享 KV、查询合并窗口、概率和输出状态的依赖，以及分块容量模型。
- [SparseFlashMLA 复用与任务成本模型](sparse_flash_mla_performance.md)：窗口查询合并、稀疏容量、sink 复用与 KV 分片的算子特有性能取舍。
