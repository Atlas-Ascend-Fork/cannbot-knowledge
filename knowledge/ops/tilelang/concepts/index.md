# TileLang 概念

- [TileLang-Ascend 在 A2/A3（910C）上的 tile 硬约束与编译器托管特性](a3_tile_constraints.md)：编译后端硬编码的内存规格（L0A/L0B 64KB、L1≈512KB、L0C 128KB、UB 192KB、24 核），以及 A3 无 FP8 cube、int4 仅 ascendc target、UB 32B 对齐、managed vector mask 仅 A2/A3、行归约 A3/A2 分叉等平台约束。
