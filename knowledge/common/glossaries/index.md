# 术语表

- [AscendC 存储层次与执行单元术语表](ascendc_memory_and_execution_terminology.md)：AscendC kernel 高频术语的稳定定义与检索别名——GM/L1/L0A/L0B/L0C/UB 等存储单元、AI Core 与 Cube/Vector/Scalar 执行单元、CopyIn/Compute/CopyOut 编程阶段，并给出物理存储与 TPosition 逻辑位置的边界（含 TPosition::A2 与平台 a2 的同名陷阱）。
- [UB 双义术语表：Unified Bus（灵衢互联）与 Unified Buffer（片上缓冲）](unified_bus_and_unified_buffer_terminology.md)：同一个缩写 UB 在本仓有两个互不相干的含义——950 架构与驱动材料里的 Unified Bus（灵衢 / UnifiedBus 系统互联，含 UBoE、URMA、ubcore/uburma、ub 维测域），以及 AscendC kernel 材料里的 Unified Buffer（片上矢量缓冲，容量与 tiling 预算）；给出各自的定义、检索别名与去向卡片；判定规则属推理，另卡承载。
- [AscendC SIMT 与 RegBase 术语表](ascendc_simt_and_regbase_terminology.md)：AscendC SIMT、SIMD/SIMT 混合编程与 RegBase 术语的定义和检索别名；保留来源对动态 UB 内存时机的不同表述，不把术语表扩展为性能或平台支持结论。
