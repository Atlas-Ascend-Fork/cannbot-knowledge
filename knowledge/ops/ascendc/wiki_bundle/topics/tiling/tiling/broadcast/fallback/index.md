# Broadcast 广播类参考算法

面向 asc_add、asc_mul、asc_sub 等广播计算。先确认目标芯片和 SDK 版本，随后读取 [tiling-flow.md](tiling-flow.md) 和 [tiling-fields.md](tiling-fields.md)。

[参考脚本](script/broadcast_tiling.py) 显式接收 `is_dav3510`、目标可用 `ub_size` 和 `core_num`，不探测平台、不默认 A5。A2/A3 只选 OneDim/显式 UB 候选，rank/对齐及目标 API 合法性仍需核验；A5 可按条件选择VF UB 广播/NDDMA。脚本结果是建模候选，不代替目标构建与运行验证。


C API supported_dtypes（此模型的预算子集）为 `int8_t, uint8_t, int16_t, uint16_t, half, bfloat16_t, int32_t, uint32_t, float`，接受对应常用别名。未知 dtype、complex、bool 和原生 64 位元素拒绝，不再静默按 fp16 估算。此子集不声称覆盖 NDDMA 的全部低精度类型，也不代表二元算术自动支持全部输入类型；计算链须逐原型核实。

`ub_broadcast` / `dynamic_ub` 表示显式广播的调度分支；2201 显式构造 UB 广播，3510 以 VF 广播/索引构造。`nddma_broadcast` 才使用 NDDMA 原语，具体以目标 SDK 的接口约束为准。索引/临时区用 extra_size 显式计入预算。
