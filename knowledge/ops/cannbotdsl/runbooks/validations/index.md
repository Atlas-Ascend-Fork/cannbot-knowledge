# validations

- [同名 sparse attention 怎样建立可比较的性能基线？](attention_comparison_boundary.md)：稀疏 attention 性能对比先取真实 NPU 语义交集，冻结输入、索引顺序、sink/LSE、精度和计时边界，区分既有失败与有效胜负。
- [对比 attention 主 kernel 性能时，metadata 应怎样记录，才能避免把调度提速误报成主核提速？](attention_main_timing_boundary.md)：主核计时排除独立 metadata producer，同时保留内部准备、读取和同步；依据实际调用和 profiling 行确认边界。
- [历史 profiling 已有真实 kernel 时长和加载身份，能否直接作为优化候选的正式验收数据？](quantized_diagnostic_evidence_boundary.md)：量化 profiling 观测需绑定输入、生成物、计时范围与精度负例；明确静态证据、设备测量和未验证部分。
